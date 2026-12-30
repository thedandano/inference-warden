"""What the coordinator needs from the outside world. Engines plug in here."""

from dataclasses import dataclass
from typing import Protocol

GB = 1e9


class EngineError(RuntimeError):
    """The engine refused or failed a request; the message says which and why."""


class EngineUnreachableError(EngineError):
    """Nothing answers at the engine's address."""


class Engine(Protocol):
    async def is_loaded(self) -> bool: ...

    async def active_tokens(self) -> int: ...

    async def save(self, filename: str) -> int:
        """Save the active conversation and return the file size in bytes."""

    async def unload(self) -> None: ...

    async def load(self) -> None: ...

    async def restore(self, filename: str) -> int:
        """Restore a saved conversation and return its token count."""


class ImageServer(Protocol):
    async def is_busy(self) -> bool: ...

    async def free_memory(self) -> None: ...


@dataclass(frozen=True)
class Reading:
    vram_used_gb: float
    ram_available_gb: float
    disk_written_gb: float
    swapped_out_gb: float
