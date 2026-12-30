"""What the coordinator needs from the outside world. Engines plug in here."""

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from inference_warden.rules.line import Workload

GB = 1e9


class EngineError(RuntimeError):
    """The engine refused or failed a request; the message says which and why."""


class EngineUnreachableError(EngineError):
    """Nothing answers at the engine's address."""


class TurnRefusedError(RuntimeError):
    """The card could not be given to this piece of work; the message says why."""


@dataclass(frozen=True)
class Reading:
    vram_used_gb: float
    ram_available_gb: float
    disk_written_gb: float
    swapped_out_gb: float


class Engine(Protocol):
    """Anything that uses the graphics card."""

    async def is_loaded(self) -> bool | None:
        """Whether a model is on the card. None means the engine does not say."""

    async def workload(self) -> Workload:
        """What is in its own queue. Engines that only work through the warden have none."""

    async def unload(self) -> None: ...

    async def load(self, model: str | None) -> None:
        """Get ready for work. `model` is the one the waiting request names, if any."""


@runtime_checkable
class KeepsChats(Protocol):
    """An engine that can save the active conversation and restore it later."""

    bytes_per_token: int
    """How much memory a saved conversation needs, estimated on the high side."""

    async def active_tokens(self) -> int: ...

    async def save(self, filename: str) -> int:
        """Save the active conversation and return the file size in bytes."""

    async def restore(self, filename: str) -> int:
        """Restore a saved conversation and return its token count."""
