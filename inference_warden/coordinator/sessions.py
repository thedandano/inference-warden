"""Keeps at most one saved conversation per engine, and decides if saving is worth it."""

import logging
from collections.abc import Callable
from pathlib import Path
from time import time_ns

from inference_warden.config import Settings
from inference_warden.coordinator.ports import GB, EngineError, KeepsChats, Reading

log = logging.getLogger("inference_warden.sessions")
# Measured on Qwen4-35B-A3B with int8 storage: 562 MB for 36,257 tokens, rounded up.
BYTES_PER_TOKEN = 20_000


class SessionStore:
    def __init__(
        self, name: str, engine: KeepsChats, settings: Settings, read: Callable[[], Reading]
    ) -> None:
        self._prefix = f"warden-{name}-"
        self._engine = engine
        self._settings = settings
        self._read = read
        self.pending: str | None = None

    def recover(self, *, keep_newest: bool) -> None:
        """After a restart, keep the newest file only if its conversation is still unloaded."""
        files = sorted(self._files(), key=lambda f: f.stat().st_mtime)
        self.pending = files[-1].name if files and keep_newest else None
        self._delete_all_but(self.pending)

    async def save(self) -> None:
        self._delete_all_but(None)
        self.pending = None
        try:
            tokens = await self._engine.active_tokens()
            if not self._worth_saving(tokens):
                return
            filename = f"{self._prefix}{time_ns()}.bin"
            size = await self._engine.save(filename)
        except EngineError as e:
            log.warning("The conversation was not saved (%s); it will be read again later", e)
            self._delete_all_but(None)
            return
        self.pending = filename
        log.info("Saved %d tokens to memory (%.2f GB)", tokens, size / GB)

    async def restore(self) -> None:
        if self.pending is None:
            return
        try:
            tokens = await self._engine.restore(self.pending)
            log.info("Restored %d tokens", tokens)
        except EngineError as e:
            log.warning("The conversation was not restored (%s); it will be read again", e)
        finally:
            self.discard()

    def discard(self) -> None:
        self.pending = None
        self._delete_all_but(None)

    def _worth_saving(self, tokens: int) -> bool:
        if tokens < self._settings.min_tokens_to_save:
            log.info("Not saving: %d tokens are quick to read again", tokens)
            return False
        left = self._read().ram_available_gb - tokens * BYTES_PER_TOKEN / GB
        if left < self._settings.ram_margin_gb:
            log.warning(
                "Not saving %d tokens: only %.1f GB of memory would be left, and Linux could "
                "write it to disk; the conversation will be read again",
                tokens,
                left,
            )
            return False
        return True

    def _files(self) -> list[Path]:
        return list(self._settings.session_dir.glob(f"{self._prefix}*.bin"))

    def _delete_all_but(self, keep: str | None) -> None:
        for file in self._files():
            if file.name != keep:
                file.unlink(missing_ok=True)
                log.info("Deleted saved conversation %s", file.name)
