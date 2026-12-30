"""Talks to llama.cpp's llama-server in the mode where it manages several models.

Without that mode it cannot unload its model, so the warden could never free the card.
"""

import asyncio
from dataclasses import dataclass
from urllib.parse import quote

import aiohttp

from inference_warden.coordinator.ports import EngineError
from inference_warden.engines.http import Caller
from inference_warden.rules.line import Workload

TIMEOUT_S = 300
LOAD_TIMEOUT_S = 900.0
LOOK_AGAIN_S = 0.2
ON_THE_CARD = {"loading", "loaded", "sleeping"}


@dataclass(frozen=True)
class Spot:
    """Where the active chat lives: which model, and which of its slots."""

    model: str
    slot: int


class LlamaCpp:
    # Measured on Qwen3-0.6B: 115 KB per token. Large models with compact storage use less.
    bytes_per_token = 120_000

    def __init__(self, http: aiohttp.ClientSession, base_url: str) -> None:
        self._api = Caller("llama.cpp", http, base_url, TIMEOUT_S)
        self._saved: Spot | None = None
        self._ready_model: str | None = None

    async def is_loaded(self) -> bool:
        return bool(await self._on_the_card())

    async def workload(self) -> Workload:
        return Workload()

    async def unload(self) -> None:
        for model in await self._on_the_card():
            await self._api.post("/models/unload?wait=1", {"model": model})

    async def load(self, model: str | None) -> None:
        """Load the saved chat's model if the request wants it. Others load by themselves."""
        self._ready_model = None
        if self._saved is None or model != self._saved.model:
            return
        await self._api.post("/models/load", {"model": model})
        try:
            async with asyncio.timeout(LOAD_TIMEOUT_S):
                while (state := (await self._states()).get(model)) != "loaded":
                    if state not in ON_THE_CARD:
                        raise EngineError(f"llama.cpp could not load {model}")
                    await asyncio.sleep(LOOK_AGAIN_S)
        except TimeoutError as e:
            raise EngineError(f"llama.cpp was still loading {model}") from e
        self._ready_model = model

    async def active_tokens(self) -> int:
        """Also remembers where the active chat is: the slot that worked last."""
        self._saved = None
        latest, tokens = -1, 0
        for model, state in (await self._states()).items():
            if state != "loaded":
                continue
            for slot in await self._api.get(f"/slots?model={quote(model, safe='')}"):
                if slot.get("id_task", -1) > latest:
                    latest, tokens = slot["id_task"], int(slot.get("n_prompt_tokens") or 0)
                    self._saved = Spot(model, slot["id"])
        return tokens

    async def save(self, filename: str) -> int:
        return int((await self._slot_action("save", filename))["n_written"])

    async def restore(self, filename: str) -> int:
        if self._saved and self._ready_model != self._saved.model:
            raise EngineError(f"the request is for another model than {self._saved.model}")
        return int((await self._slot_action("restore", filename))["n_restored"])

    async def _slot_action(self, action: str, filename: str) -> dict[str, int]:
        if self._saved is None:
            raise EngineError("the warden no longer knows which llama.cpp model the chat used")
        body = {"model": self._saved.model, "filename": filename}
        answer: dict[str, int] = await self._api.post(
            f"/slots/{self._saved.slot}?action={action}", body
        )
        return answer

    async def _on_the_card(self) -> list[str]:
        return [m for m, state in (await self._states()).items() if state in ON_THE_CARD]

    async def _states(self) -> dict[str, str]:
        models = (await self._api.get("/models"))["data"]
        if any("status" not in m for m in models):
            raise EngineError(
                "llama-server was started with one fixed model, so it cannot free the card. "
                "Start it with --models-dir or --models-preset instead of --model"
            )
        return {m["id"]: m["status"]["value"] for m in models}
