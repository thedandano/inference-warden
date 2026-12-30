"""Runs the line: lets work in, and moves the card between engines."""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Callable, Mapping
from time import monotonic
from typing import Any

from inference_warden.config import Settings
from inference_warden.coordinator.ports import (
    Engine,
    EngineError,
    EngineUnreachableError,
    KeepsChats,
    Reading,
    TurnRefusedError,
)
from inference_warden.coordinator.sessions import SessionStore
from inference_warden.rules.line import Admit, Line, SwitchTo, Ticket, Workload

log = logging.getLogger("inference_warden.turns")
MINUTE_S = 60


class Place:
    """One piece of work's place in line."""

    def __init__(self, answer: asyncio.Future[None], limit_s: float) -> None:
        self._answer = answer
        self._limit_s = limit_s
        self._gives_up_at = monotonic() + limit_s

    async def wait(self, at_most_s: float | None = None) -> bool:
        """Wait for the card. False means it is not our turn yet."""
        left = self._gives_up_at - monotonic()
        await asyncio.wait({self._answer}, timeout=left if at_most_s is None else at_most_s)
        if self._answer.done():
            self._answer.result()
            return True
        if monotonic() >= self._gives_up_at:
            raise TurnRefusedError(
                f"the graphics card was still busy after {self._limit_s / MINUTE_S:.0f} minutes"
            )
        return False


class TurnKeeper:
    def __init__(
        self, engines: Mapping[str, Engine], settings: Settings, read: Callable[[], Reading]
    ) -> None:
        self._engines = engines
        self._settings = settings
        self._read = read
        self._line = Line(settings.patience_s)
        self._answers: dict[Ticket, asyncio.Future[None]] = {}
        self._changed = asyncio.Event()
        self._switching_to: str | None = None
        self._sessions = {
            name: SessionStore(name, engine, settings, read)
            for name, engine in engines.items()
            if isinstance(engine, KeepsChats)
        }

    @contextlib.asynccontextmanager
    async def line_up(
        self, engine: str, limit_s: float, model: str | None = None
    ) -> AsyncIterator[Place]:
        """Join the line. The card is ours from a successful wait() until this block ends."""
        ticket = Ticket(engine, monotonic(), model)
        answer = asyncio.get_running_loop().create_future()
        self._answers[ticket] = answer
        self._line.join(ticket)
        self._changed.set()
        try:
            yield Place(answer, limit_s)
        finally:
            del self._answers[ticket]
            self._line.leave(ticket)
            answer.cancel()
            self._changed.set()

    async def run(self) -> None:
        """Keep the line moving until cancelled. Only this task ever moves the card."""
        await self._find_holder()
        while True:
            self._changed.clear()
            look_again = await self._step()
            with contextlib.suppress(TimeoutError):  # the timeout is the signal to look again
                async with asyncio.timeout(self._settings.poll_s if look_again else None):
                    await self._changed.wait()

    def status(self) -> dict[str, Any]:
        now = monotonic()
        return {
            "holder": self._line.holder,
            "switching_to": self._switching_to,
            "running": len(self._line.running),
            "waiting": [
                {"engine": t.engine, "seconds": round(now - t.arrived)} for t in self._line.waiting
            ],
            "saved_chats": [name for name, store in self._sessions.items() if store.pending],
        }

    async def _find_holder(self) -> None:
        busy, loaded = None, None
        for name, engine in self._engines.items():
            try:
                if (await engine.workload()).running:
                    busy = name
                elif name in self._sessions and await engine.is_loaded():
                    loaded = loaded or name
            except EngineError as e:
                log.warning("%s", e)
        # With both, the busy one may only be waiting for its turn. "Nobody" is the safe answer:
        # whoever is next then gets the card only after the other one has been put away.
        holder = None if busy and loaded else busy or loaded
        for name, store in self._sessions.items():
            store.recover(keep_newest=name != holder)
        self._line.give_card_to(holder, monotonic())
        log.info("Started; the card is with: %s", holder or "nobody")

    async def _step(self) -> bool:
        """Take the next decision. True means: look again soon, even if nothing happens here."""
        workload = Workload()
        if self._line.holder and self._line.could_switch:
            workload = await self._ask_workload(self._line.holder)
        decision = self._line.decide(monotonic(), workload)
        match decision:
            case Admit(tickets):
                for ticket in tickets:
                    self._line.start(ticket)
                    self._answers[ticket].set_result(None)
                return False
            case SwitchTo(ticket):
                await self._switch(ticket)
                self._changed.set()  # decide again at once
                return False
        return decision.look_again

    async def _ask_workload(self, name: str) -> Workload:
        try:
            return await self._engines[name].workload()
        except EngineUnreachableError as e:
            log.warning("%s; treating the card as given back", e)
            return Workload()
        except EngineError as e:
            log.warning("%s; assuming it is still working", e)
            return Workload(running=len(self._line.waiting) + 1)

    async def _switch(self, ticket: Ticket) -> None:
        name, before, started = ticket.engine, self._read(), monotonic()
        previous = self._line.holder
        self._switching_to = name
        try:
            await self._put_others_away(name)
            self._line.give_card_to(None, monotonic())
            await self._bring_back(ticket)
        except EngineError as e:
            log.warning("The card could not be given to %s: %s", name, e)
            self._refuse(name, str(e))
            return
        except Exception as e:  # any surprise must not stop the line for everyone else
            log.exception("The card could not be given to %s", name)
            self._refuse(name, f"unexpected problem: {e!r}")
            return
        finally:
            self._switching_to = None
        self._line.give_card_to(name, monotonic())
        after = self._read()
        log.info(
            "Swap %s -> %s took %.1f s; disk writes +%.2f GB, of which swap +%.2f GB",
            previous or "nobody",
            name,
            monotonic() - started,
            after.disk_written_gb - before.disk_written_gb,
            after.swapped_out_gb - before.swapped_out_gb,
        )

    def _refuse(self, engine: str, reason: str) -> None:
        for ticket in self._line.waiting_for(engine):
            self._line.leave(ticket)
            self._answers[ticket].set_exception(TurnRefusedError(reason))

    async def _put_others_away(self, name: str) -> None:
        for other, engine in self._engines.items():
            if other != name:
                await self._put_away(other, engine)

    async def _put_away(self, name: str, engine: Engine) -> None:
        sessions = self._sessions.get(name)
        try:
            if not await engine.is_loaded():
                return
            if sessions:
                await sessions.save()
            await engine.unload()
        except EngineUnreachableError as e:
            level = logging.WARNING if name == self._line.holder else logging.DEBUG
            log.log(level, "%s; it is not using the card", e)
        except EngineError:
            if sessions:
                sessions.discard()
            raise

    async def _bring_back(self, ticket: Ticket) -> None:
        engine, sessions = self._engines[ticket.engine], self._sessions.get(ticket.engine)
        if sessions and await engine.is_loaded():
            log.warning("%s was already loaded; keeping it as it is", ticket.engine)
            sessions.discard()
            return
        await self._wait_for_clear_card()
        await engine.load(ticket.model)
        if sessions:
            await sessions.restore()

    async def _wait_for_clear_card(self) -> None:
        deadline = monotonic() + self._settings.vram_release_timeout_s
        while (used := self._read().vram_used_gb) >= self._settings.idle_vram_gb:
            if monotonic() > deadline:
                log.warning("%.1f GB of the card is still in use; going ahead beside it", used)
                return
            await asyncio.sleep(self._settings.poll_s)
