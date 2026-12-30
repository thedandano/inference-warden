"""In-memory stand-ins for Strata, ComfyUI and the PC."""

import asyncio
import contextlib
from pathlib import Path

from inference_warden.config import Settings
from inference_warden.coordinator.ports import EngineError, EngineUnreachableError, Reading
from inference_warden.coordinator.turns import TurnKeeper
from inference_warden.rules.line import Workload

CHAT_VRAM = 16.0
IMAGE_VRAM = 12.0
IDLE_VRAM = 1.0


class FakeEngine:
    bytes_per_token = 20_000

    def __init__(self, session_dir: Path) -> None:
        self.dir = session_dir
        self.loaded = True
        self.tokens = 36_000
        self.calls: list[str] = []
        self.failing: set[str] = set()
        self.running = True

    async def _call(self, name: str) -> None:
        await asyncio.sleep(0)
        if not self.running:
            raise EngineUnreachableError("Strata is not running")
        self.calls.append(name)
        if name in self.failing:
            raise EngineError(f"{name} failed")

    async def is_loaded(self) -> bool:
        await self._call("is_loaded")
        return self.loaded

    async def workload(self) -> Workload:
        return Workload()

    async def active_tokens(self) -> int:
        return self.tokens

    async def save(self, filename: str) -> int:
        (self.dir / filename).write_bytes(b"chat")
        await self._call("save")
        return 4

    async def unload(self) -> None:
        await self._call("unload")
        self.loaded, self.tokens = False, 0

    async def load(self, model: str | None) -> None:
        await self._call("load")
        self.loaded = True

    async def restore(self, filename: str) -> int:
        await self._call("restore")
        assert (self.dir / filename).exists()
        self.tokens = 36_000
        return self.tokens

    def did(self, name: str) -> int:
        return self.calls.count(name)


class FakeImages:
    def __init__(self) -> None:
        self.at_gate = 0  # jobs that started and wait for the card
        self.working = 0
        self.queued = 0
        self.holds_memory = False
        self.stuck = False
        self.failing = False

    async def is_loaded(self) -> None:
        """ComfyUI does not say."""

    async def workload(self) -> Workload:
        await asyncio.sleep(0)
        if self.failing:
            raise EngineError("ComfyUI is confused")
        return Workload(self.at_gate + self.working, self.queued)

    async def unload(self) -> None:
        await asyncio.sleep(0)
        if not (self.at_gate or self.working or self.stuck):  # the real one ignores this too
            self.holds_memory = False

    async def load(self, model: str | None) -> None:
        await asyncio.sleep(0)


class FakeOllama:
    """Loads its model when a request arrives, and cannot save chats."""

    def __init__(self) -> None:
        self.loaded = False

    async def is_loaded(self) -> bool:
        await asyncio.sleep(0)
        return self.loaded

    async def workload(self) -> Workload:
        return Workload()

    async def unload(self) -> None:
        await asyncio.sleep(0)
        self.loaded = False

    async def load(self, model: str | None) -> None:
        """It waits for the request."""


class World:
    """Everything one test needs, wired together."""

    def __init__(self, session_dir: Path) -> None:
        self.dir = session_dir
        self.ram_available_gb = 9.0
        self.settings = Settings(
            _env_file=None, session_dir=session_dir, poll_s=0.001, vram_release_timeout_s=0.05
        )
        self.engine = FakeEngine(session_dir)
        self.images = FakeImages()
        self.ollama = FakeOllama()
        self.keeper = TurnKeeper(
            {"strata": self.engine, "ollama": self.ollama, "comfyui": self.images},
            self.settings,
            self.read,
        )
        self.order: list[str] = []

    @contextlib.asynccontextmanager
    async def open(self):
        keeping = asyncio.create_task(self.keeper.run())
        await asyncio.sleep(0.005)  # let it find out who has the card
        try:
            yield self
        finally:
            assert not keeping.done(), "the line stopped moving"
            keeping.cancel()

    @property
    def holder(self) -> str | None:
        return self.keeper.status()["holder"]

    def patience(self, seconds: float) -> None:
        self.keeper._line._patience_s = seconds

    def read(self) -> Reading:
        used = IDLE_VRAM
        used += CHAT_VRAM if self.engine.loaded else 0
        used += CHAT_VRAM if self.ollama.loaded else 0
        used += IMAGE_VRAM if self.images.holds_memory else 0
        return Reading(used, self.ram_available_gb, 0.0, 0.0)

    def saved_files(self) -> list[str]:
        return sorted(f.name for f in self.dir.glob("warden-*.bin"))

    async def job(self, finish: asyncio.Event | None = None, limit_s: float = 5) -> None:
        """An image job the way ComfyUI and the add-on run it together."""
        images = self.images
        images.at_gate += 1
        try:
            async with self.keeper.line_up("comfyui", limit_s) as place:
                if not await place.wait(0.005):
                    images.holds_memory = False  # the add-on frees the card when told to wait
                    await place.wait()
                images.at_gate -= 1
                images.working += 1
                try:
                    assert not (self.engine.loaded or self.ollama.loaded), "two engines on the card"
                    images.holds_memory = True
                    self.order.append("image")
                    if finish:
                        await finish.wait()
                finally:
                    images.working -= 1
                    images.at_gate += 1
        finally:
            images.at_gate -= 1

    async def chat(self, finish: asyncio.Event | None = None, limit_s: float = 5) -> None:
        async with self.keeper.line_up("strata", limit_s) as place:
            await place.wait()
            assert not (self.images.holds_memory or self.ollama.loaded), "two engines on the card"
            self.order.append("chat")
            if finish:
                await finish.wait()

    async def ask_ollama(self) -> None:
        async with self.keeper.line_up("ollama", 5) as place:
            await place.wait()
            assert not (self.images.holds_memory or self.engine.loaded), "two engines on the card"
            self.ollama.loaded = True
            self.order.append("ollama")
