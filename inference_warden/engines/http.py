"""One way of calling an engine, so failures read the same for all of them."""

from typing import Any

import aiohttp

from inference_warden.coordinator.ports import EngineError, EngineUnreachableError

HTTP_ERROR = 400


class Caller:
    def __init__(
        self, name: str, http: aiohttp.ClientSession, base_url: str, timeout_s: float
    ) -> None:
        self._name = name
        self._http = http
        self._base = base_url.rstrip("/")
        self._timeout = aiohttp.ClientTimeout(total=timeout_s, connect=5)

    async def get(self, path: str) -> Any:
        return await self._call("GET", path, None)

    async def post(self, path: str, body: dict[str, Any]) -> Any:
        return await self._call("POST", path, body)

    async def _call(self, method: str, path: str, body: dict[str, Any] | None) -> Any:
        url = self._base + path
        try:
            async with self._http.request(method, url, json=body, timeout=self._timeout) as reply:
                if reply.status >= HTTP_ERROR:
                    raise EngineError(
                        f"{self._name} answered {reply.status} to {path}: {await reply.text()}"
                    )
                # ComfyUI answers some calls with an empty page.
                return await reply.json() if reply.content_type == "application/json" else None
        except aiohttp.ClientConnectorError as e:
            raise EngineUnreachableError(f"{self._name} is not running at {self._base}: {e}") from e
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            raise EngineError(f"{self._name} did not complete {path}: {e!r}") from e
