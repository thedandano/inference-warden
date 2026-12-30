"""Decides who holds the graphics card.

Taking the card for images happens when a job starts. Giving it back happens only when a chat
request arrives, so a run of image jobs costs one swap instead of one per image.
"""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Callable, Coroutine
from enum import StrEnum
from time import monotonic
from typing import Any

from inference_warden.config import Settings
from inference_warden.coordinator.ports import (
    Engine,
    EngineError,
    EngineUnreachableError,
    ImageServer,
    Reading,
)
from inference_warden.coordinator.sessions import SessionStore

log = logging.getLogger("inference_warden.turns")


class Holder(StrEnum):
    CHAT = "chat"
    IMAGES = "images"
    SWAPPING = "swapping"


class TurnKeeper:
    def __init__(
        self,
        engine: Engine,
        images: ImageServer,
        settings: Settings,
        read: Callable[[], Reading],
    ) -> None:
        self._engine = engine
        self._images = images
        self._settings = settings
        self._read = read
        self.sessions = SessionStore(engine, settings, read)
        self.holder = Holder.CHAT
        self.replies_running = 0
        self._image_grants = 0
        self._door = asyncio.Lock()
        self._quiet = asyncio.Event()
        self._quiet.set()

    async def start(self) -> None:
        try:
            loaded = await self._engine.is_loaded()
        except EngineError as e:
            log.warning("%s; assuming it will start with its model loaded", e)
            loaded = True
        self.holder = Holder.CHAT if loaded else Holder.IMAGES
        self.sessions.recover(swap_unfinished=not loaded)
        log.info("Started; the card is with: %s", self.holder)

    @contextlib.asynccontextmanager
    async def chat_turn(self) -> AsyncIterator[None]:
        # The swap runs as its own task: a client hanging up must not stop it halfway.
        entering = asyncio.create_task(self._enter_chat())
        try:
            await asyncio.shield(entering)
        except asyncio.CancelledError:
            entering.add_done_callback(self._leave_if_entered)
            raise
        try:
            yield
        finally:
            self._leave_chat()

    async def images_turn(self) -> None:
        if self.holder is Holder.IMAGES:  # must not wait: a returning chat waits for this job
            self._image_grants += 1
            return
        await asyncio.shield(asyncio.create_task(self._enter_images()))

    async def _enter_chat(self) -> None:
        async with self._door:
            if self.holder is not Holder.CHAT:
                await self._give_card_to_chat()
            self.replies_running += 1
            self._quiet.clear()

    def _leave_chat(self) -> None:
        self.replies_running -= 1
        if self.replies_running == 0:
            self._quiet.set()

    def _leave_if_entered(self, entering: asyncio.Task[None]) -> None:
        if entering.cancelled():
            return
        error = entering.exception()
        if error is None:
            self._leave_chat()
        else:
            log.warning("A swap failed after its client had left: %s", error)

    async def _enter_images(self) -> None:
        async with self._door:
            if self.holder is Holder.CHAT:
                await self._give_card_to_images()
            self._image_grants += 1

    async def _give_card_to_images(self) -> None:
        try:
            async with asyncio.timeout(self._settings.reply_timeout_s):
                await self._quiet.wait()
        except TimeoutError as e:
            raise EngineError(
                f"a chat reply was still running after {self._settings.reply_timeout_s:.0f} s"
            ) from e
        await self._swap("chat -> images", self._put_chat_away(), on_failure=Holder.CHAT)
        self.holder = Holder.IMAGES

    async def _put_chat_away(self) -> None:
        try:
            if not await self._engine.is_loaded():
                return
            await self.sessions.save()
            await self._engine.unload()
        except EngineUnreachableError as e:
            log.warning("%s; the card is already free", e)
        except EngineError:
            self.sessions.discard()
            raise

    async def _give_card_to_chat(self) -> None:
        await self._wait_for_images()
        await self._swap("images -> chat", self._bring_chat_back(), on_failure=Holder.IMAGES)
        self.holder = Holder.CHAT

    async def _bring_chat_back(self) -> None:
        if await self._engine.is_loaded():
            log.warning("The model was loaded without asking the warden; keeping it as it is")
            self.sessions.discard()
            return
        await self._engine.load()
        await self.sessions.restore()

    async def _wait_for_images(self) -> None:
        while True:
            grants = self._image_grants
            if await self._images.is_busy():
                await asyncio.sleep(self._settings.poll_s)
                continue
            await self._clear_card(grants)
            if grants == self._image_grants:  # no job slipped in while the card was being cleared
                return

    async def _clear_card(self, grants: int) -> None:
        if self._card_is_clear():
            return
        try:
            await self._images.free_memory()
        except EngineError as e:
            log.warning("%s", e)
        deadline = monotonic() + self._settings.vram_release_timeout_s
        while not self._card_is_clear() and grants == self._image_grants:
            if monotonic() > deadline:
                log.warning(
                    "%.1f GB of the card is still in use; loading the model beside it",
                    self._read().vram_used_gb,
                )
                return
            await asyncio.sleep(self._settings.poll_s)

    def _card_is_clear(self) -> bool:
        return self._read().vram_used_gb < self._settings.idle_vram_gb

    async def _swap(self, name: str, work: Coroutine[Any, Any, None], on_failure: Holder) -> None:
        before, started = self._read(), monotonic()
        self.holder = Holder.SWAPPING
        try:
            await work
        except BaseException:
            self.holder = on_failure
            raise
        after = self._read()
        log.info(
            "Swap %s took %.1f s; disk writes +%.2f GB, of which swap +%.2f GB",
            name,
            monotonic() - started,
            after.disk_written_gb - before.disk_written_gb,
            after.swapped_out_gb - before.swapped_out_gb,
        )
