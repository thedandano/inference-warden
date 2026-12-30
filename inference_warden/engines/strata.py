"""Talks to Strata's load, unload and session endpoints."""

from typing import Any

import aiohttp

from inference_warden.coordinator.ports import EngineError, EngineUnreachableError
from inference_warden.rules.line import Workload

HTTP_ERROR = 400
UNLOAD_WAIT_S = 300
# Loading a large model is slow, and Strata reports its own failures, so allow plenty of time.
CALL_TIMEOUT = aiohttp.ClientTimeout(total=900, connect=5)


class Strata:
    def __init__(self, http: aiohttp.ClientSession, base_url: str) -> None:
        self._http = http
        self._base = base_url.rstrip("/")

    async def is_loaded(self) -> bool:
        return bool((await self._call("GET", "/v1/status"))["loaded"])

    async def workload(self) -> Workload:
        return Workload()

    async def active_tokens(self) -> int:
        slots = await self._call("GET", "/slots")
        return int(slots[0].get("n_prompt_tokens") or 0) if slots else 0

    async def save(self, filename: str) -> int:
        saved = await self._call("POST", "/slots/0?action=save", {"filename": filename})
        return int(saved["n_written"])

    async def unload(self) -> None:
        await self._call("POST", f"/unload?wait={UNLOAD_WAIT_S}", {})

    async def load(self, model: str | None) -> None:
        await self._call("POST", "/load", {})

    async def restore(self, filename: str) -> int:
        restored = await self._call("POST", "/slots/0?action=restore", {"filename": filename})
        return int(restored["n_restored"])

    async def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        url = self._base + path
        try:
            async with self._http.request(method, url, json=body, timeout=CALL_TIMEOUT) as reply:
                if reply.status >= HTTP_ERROR:
                    raise EngineError(
                        f"Strata answered {reply.status} to {path}: {await reply.text()}"
                    )
                return await reply.json()
        except aiohttp.ClientConnectorError as e:
            raise EngineUnreachableError(f"Strata is not running at {self._base}: {e}") from e
        except (aiohttp.ClientError, TimeoutError) as e:
            raise EngineError(f"Strata did not complete {path}: {e!r}") from e
