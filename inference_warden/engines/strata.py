"""Talks to Strata's load, unload and session endpoints."""

import aiohttp

from inference_warden.engines.http import Caller
from inference_warden.rules.line import Workload

UNLOAD_WAIT_S = 300
# Loading a large model is slow, and Strata reports its own failures, so allow plenty of time.
TIMEOUT_S = 900


class Strata:
    # Measured on Qwen4-35B-A3B with int8 storage: 562 MB for 36,257 tokens, rounded up.
    bytes_per_token = 20_000

    def __init__(self, http: aiohttp.ClientSession, base_url: str) -> None:
        self._api = Caller("Strata", http, base_url, TIMEOUT_S)

    async def is_loaded(self) -> bool:
        return bool((await self._api.get("/v1/status"))["loaded"])

    async def workload(self) -> Workload:
        return Workload()

    async def unload(self) -> None:
        await self._api.post(f"/unload?wait={UNLOAD_WAIT_S}", {})

    async def load(self, model: str | None) -> None:
        await self._api.post("/load", {})

    async def active_tokens(self) -> int:
        slots = await self._api.get("/slots")
        return int(slots[0].get("n_prompt_tokens") or 0) if slots else 0

    async def save(self, filename: str) -> int:
        saved = await self._api.post("/slots/0?action=save", {"filename": filename})
        return int(saved["n_written"])

    async def restore(self, filename: str) -> int:
        restored = await self._api.post("/slots/0?action=restore", {"filename": filename})
        return int(restored["n_restored"])
