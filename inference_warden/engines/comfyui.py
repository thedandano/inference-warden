"""Asks ComfyUI about its queue, and tells it to let go of the card."""

from typing import Any

import aiohttp

from inference_warden.coordinator.ports import EngineError, EngineUnreachableError
from inference_warden.rules.line import Workload

CALL_TIMEOUT = aiohttp.ClientTimeout(total=30, connect=5)


class ComfyUI:
    def __init__(self, http: aiohttp.ClientSession, base_url: str) -> None:
        self._http = http
        self._base = base_url.rstrip("/")

    async def is_loaded(self) -> bool:
        await self.workload()  # raises when it is not running
        return True  # it does not say, and being told to free an empty card does no harm

    async def workload(self) -> Workload:
        queue = await self._call("GET", "/queue")
        return Workload(len(queue["queue_running"]), len(queue["queue_pending"]))

    async def unload(self) -> None:
        # Ignored while a job waits for its turn; the add-on frees the card itself in that case.
        await self._call("POST", "/free", {"unload_models": True, "free_memory": True})

    async def load(self, model: str | None) -> None:
        """Nothing to do: ComfyUI loads what each job needs."""

    async def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        url = self._base + path
        try:
            async with self._http.request(method, url, json=body, timeout=CALL_TIMEOUT) as reply:
                reply.raise_for_status()
                return await reply.json() if method == "GET" else None
        except aiohttp.ClientConnectorError as e:
            raise EngineUnreachableError(f"ComfyUI is not running at {self._base}: {e}") from e
        except (aiohttp.ClientError, TimeoutError) as e:
            raise EngineError(f"ComfyUI did not complete {path}: {e!r}") from e
