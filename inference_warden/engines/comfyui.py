"""Asks ComfyUI about its queue, and tells it to let go of the card."""

import aiohttp

from inference_warden.engines.http import Caller
from inference_warden.rules.line import Workload

TIMEOUT_S = 30


class ComfyUI:
    def __init__(self, http: aiohttp.ClientSession, base_url: str) -> None:
        self._api = Caller("ComfyUI", http, base_url, TIMEOUT_S)

    async def is_loaded(self) -> None:
        """It does not say. Being told to free an empty card does no harm."""

    async def workload(self) -> Workload:
        queue = await self._api.get("/queue")
        return Workload(len(queue["queue_running"]), len(queue["queue_pending"]))

    async def unload(self) -> None:
        # Ignored while a job waits for its turn; the add-on frees the card itself in that case.
        await self._api.post("/free", {"unload_models": True, "free_memory": True})

    async def load(self, model: str | None) -> None:
        """Nothing to do: ComfyUI loads what each job needs."""
