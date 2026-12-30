"""Talks to Ollama. It has no way to save a chat, so chats are read again after a swap."""

import asyncio

import aiohttp

from inference_warden.coordinator.ports import EngineError
from inference_warden.engines.http import Caller
from inference_warden.rules.line import Workload

# Asking for an unload waits for a reply that is still being written.
TIMEOUT_S = 300
GONE_TIMEOUT_S = 30.0
LOOK_AGAIN_S = 0.2


class Ollama:
    def __init__(self, http: aiohttp.ClientSession, base_url: str) -> None:
        self._api = Caller("Ollama", http, base_url, TIMEOUT_S)

    async def is_loaded(self) -> bool:
        return bool(await self._loaded_models())

    async def workload(self) -> Workload:
        return Workload()

    async def unload(self) -> None:
        for model in await self._loaded_models():
            await self._api.post("/api/generate", {"model": model, "keep_alive": 0})
        try:
            async with asyncio.timeout(GONE_TIMEOUT_S):
                while await self.is_loaded():  # it answers before the memory is free
                    await asyncio.sleep(LOOK_AGAIN_S)
        except TimeoutError as e:
            raise EngineError(
                f"Ollama still had a model loaded after {GONE_TIMEOUT_S:.0f} s"
            ) from e

    async def load(self, model: str | None) -> None:
        """Nothing to do: Ollama loads the model each request names."""

    async def _loaded_models(self) -> list[str]:
        return [m["model"] for m in (await self._api.get("/api/ps"))["models"]]
