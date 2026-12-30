"""Runs the warden until it is stopped."""

import asyncio
import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass

import aiohttp
from aiohttp import web

from inference_warden.config import Settings
from inference_warden.coordinator.ports import Engine
from inference_warden.coordinator.turns import TurnKeeper
from inference_warden.engines.comfyui import ComfyUI
from inference_warden.engines.llamacpp import LlamaCpp
from inference_warden.engines.machine import Machine
from inference_warden.engines.ollama import Ollama
from inference_warden.engines.strata import Strata
from inference_warden.entrances.web import build_app

log = logging.getLogger("inference_warden.server")


@dataclass(frozen=True)
class ChatEngine:
    name: str
    engine: Engine
    url: str
    port: int


def chat_engines(http: aiohttp.ClientSession, settings: Settings) -> list[ChatEngine]:
    known: list[tuple[str, Callable[[aiohttp.ClientSession, str], Engine], str, int]] = [
        ("strata", Strata, settings.strata_url, settings.port),
        ("ollama", Ollama, settings.ollama_url, settings.ollama_port),
        ("llamacpp", LlamaCpp, settings.llamacpp_url, settings.llamacpp_port),
    ]
    return [ChatEngine(name, make(http, url), url, port) for name, make, url, port in known if url]


async def serve(settings: Settings) -> None:
    # auto_decompress off: replies are passed on exactly as the engine sent them.
    async with (
        aiohttp.ClientSession() as control,
        aiohttp.ClientSession(auto_decompress=False) as relay,
        contextlib.AsyncExitStack() as cleanups,
    ):
        chats = chat_engines(control, settings)
        engines = {chat.name: chat.engine for chat in chats}
        engines["comfyui"] = ComfyUI(control, settings.comfy_url)
        keeper = TurnKeeper(engines, settings, Machine().read)
        for chat in chats:
            app = build_app(keeper, relay, settings, chat.name, chat.url)
            # handler_cancellation: when a client hangs up, its place in line is given up.
            runner = web.AppRunner(app, handler_cancellation=True)
            cleanups.push_async_callback(runner.cleanup)
            await runner.setup()
            await web.TCPSite(runner, settings.host, chat.port).start()
            log.info("%s is at http://%s:%d", chat.name, settings.host, chat.port)
        await keeper.run()


def run() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    asyncio.run(serve(Settings()))
