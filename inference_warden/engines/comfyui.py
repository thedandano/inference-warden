"""Asks ComfyUI whether it is working, and tells it to let go of the card."""

import logging

import aiohttp

from inference_warden.coordinator.ports import EngineError

log = logging.getLogger("inference_warden.comfy")
CALL_TIMEOUT = aiohttp.ClientTimeout(total=30, connect=5)


class ComfyUI:
    def __init__(self, http: aiohttp.ClientSession, base_url: str) -> None:
        self._http = http
        self._base = base_url.rstrip("/")

    async def is_busy(self) -> bool:
        try:
            async with self._http.get(self._base + "/queue", timeout=CALL_TIMEOUT) as reply:
                reply.raise_for_status()
                queue = await reply.json()
        except aiohttp.ClientConnectorError as e:
            log.warning("ComfyUI is not running (%s); treating the card as given back", e)
            return False
        except (aiohttp.ClientError, TimeoutError) as e:
            log.warning("ComfyUI did not answer (%r); assuming it is still working", e)
            return True
        return bool(queue["queue_running"] or queue["queue_pending"])

    async def free_memory(self) -> None:
        body = {"unload_models": True, "free_memory": True}
        try:
            async with self._http.post(
                self._base + "/free", json=body, timeout=CALL_TIMEOUT
            ) as reply:
                reply.raise_for_status()
        except (aiohttp.ClientError, TimeoutError) as e:
            raise EngineError(f"ComfyUI could not be told to free its memory: {e!r}") from e
