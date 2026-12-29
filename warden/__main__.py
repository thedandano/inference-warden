"""Starts the warden."""

import asyncio
import logging

import aiohttp
from aiohttp import web

from warden.comfy import ComfyUI
from warden.config import Settings
from warden.machine import Machine
from warden.proxy import build_app
from warden.strata import Strata
from warden.turns import TurnKeeper


async def serve(settings: Settings) -> None:
    # auto_decompress off: replies are passed on exactly as the engine sent them.
    async with (
        aiohttp.ClientSession() as control,
        aiohttp.ClientSession(auto_decompress=False) as relay,
    ):
        keeper = TurnKeeper(
            Strata(control, settings.engine_url),
            ComfyUI(control, settings.comfy_url),
            settings,
            Machine(settings.disk).read,
        )
        await keeper.start()
        # handler_cancellation: when a client hangs up, the engine stops generating for it.
        runner = web.AppRunner(
            build_app(keeper, relay, settings.engine_url), handler_cancellation=True
        )
        await runner.setup()
        try:
            await web.TCPSite(runner, settings.host, settings.port).start()
            await asyncio.Event().wait()
        finally:
            await runner.cleanup()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    asyncio.run(serve(Settings()))


if __name__ == "__main__":
    main()
