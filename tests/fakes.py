"""In-memory stand-ins for Strata, ComfyUI and the PC."""

import asyncio
from pathlib import Path

from inference_warden.config import Settings
from inference_warden.engines import EngineError, EngineUnreachableError
from inference_warden.machine import Reading
from inference_warden.turns import TurnKeeper

CHAT_VRAM = 16.0
IMAGE_VRAM = 12.0
IDLE_VRAM = 1.0


class FakeEngine:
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

    async def active_tokens(self) -> int:
        return self.tokens

    async def save(self, filename: str) -> int:
        (self.dir / filename).write_bytes(b"chat")
        await self._call("save")
        return 4

    async def unload(self) -> None:
        await self._call("unload")
        self.loaded, self.tokens = False, 0

    async def load(self) -> None:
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
        self.jobs = 0
        self.holds_memory = False
        self.on_free = lambda: None

    async def is_busy(self) -> bool:
        await asyncio.sleep(0)
        return self.jobs > 0

    async def free_memory(self) -> None:
        self.on_free()
        if self.jobs == 0:  # the real one also ignores this while a job runs
            self.holds_memory = False


class World:
    """Everything one test needs, wired together."""

    def __init__(self, session_dir: Path) -> None:
        self.dir = session_dir
        self.ram_available_gb = 9.0
        self.settings = Settings(
            _env_file=None,
            session_dir=session_dir,
            poll_s=0.001,
            vram_release_timeout_s=0.05,
            reply_timeout_s=0.05,
        )
        self.engine = FakeEngine(session_dir)
        self.images = FakeImages()
        self.keeper = TurnKeeper(self.engine, self.images, self.settings, self.read)

    def read(self) -> Reading:
        used = IDLE_VRAM
        used += CHAT_VRAM if self.engine.loaded else 0
        used += IMAGE_VRAM if self.images.holds_memory else 0
        return Reading(used, self.ram_available_gb, 0.0, 0.0)

    def saved_files(self) -> list[str]:
        return sorted(f.name for f in self.dir.glob("warden-*.bin"))

    async def start_job(self) -> None:
        self.images.jobs += 1
        await self.keeper.images_turn()
        assert not self.engine.loaded, "two engines on the card"
        self.images.holds_memory = True

    def finish_job(self) -> None:
        self.images.jobs -= 1

    async def chat(self) -> None:
        async with self.keeper.chat_turn():
            assert self.engine.loaded, "chat ran without its model"
            assert not self.images.holds_memory, "two engines on the card"
