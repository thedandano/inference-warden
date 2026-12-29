"""Gives each scenario its own event loop and folder."""

import asyncio
import tempfile
from pathlib import Path

from tests.fakes import World


def before_scenario(context, scenario):
    context.folder = tempfile.TemporaryDirectory()
    context.loop = asyncio.new_event_loop()
    # Built inside the loop's lifetime; asyncio.Lock binds to the loop on first use.
    context.world = World(Path(context.folder.name))
    context.replied = False


def after_scenario(context, scenario):
    context.loop.close()
    context.folder.cleanup()
