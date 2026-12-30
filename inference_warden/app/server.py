"""Runs the warden until it is stopped."""

import asyncio
import logging

import aiohttp
from aiohttp import web

from inference_warden.config import Settings
from inference_warden.coordinator.ports import Engine
from inference_warden.coordinator.turns import TurnKeeper
from inference_warden.engines.comfyui import ComfyUI
from inference_warden.engines.machine import Machine
from inference_warden.engines.strata import Strata
from inference_warden.entrances.web import build_app


async def serve(settings: Settings) -> None:
    # auto_decompress off: replies are passed on exactly as the engine sent them.
    async with (
        aiohttp.ClientSession() as control,
        aiohttp.ClientSession(auto_decompress=False) as relay,
    ):
        engines: dict[str, Engine] = {
            "strata": Strata(control, settings.engine_url),
            "comfyui": ComfyUI(control, settings.comfy_url),
        }
        keeper = TurnKeeper(engines, settings, Machine().read)
        app = build_app(keeper, relay, settings, "strata", settings.engine_url)
        # handler_cancellation: when a client hangs up, its place in line is given up.
        runner = web.AppRunner(app, handler_cancellation=True)
        await runner.setup()
        try:
            await web.TCPSite(runner, settings.host, settings.port).start()
            await keeper.run()
        finally:
            await runner.cleanup()


def run() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    asyncio.run(serve(Settings()))
