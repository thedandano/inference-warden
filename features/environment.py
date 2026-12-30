"""Gives each scenario its own event loop, folder and moving line."""

import asyncio
import tempfile
from pathlib import Path

from tests.fakes import World


def before_scenario(context, scenario):
    context.folder = tempfile.TemporaryDirectory()
    context.loop = asyncio.new_event_loop()
    context.world = World(Path(context.folder.name))
    context.keeping = context.loop.create_task(context.world.keeper.run())
    context.jobs = []
    context.loop.run_until_complete(asyncio.sleep(0.005))  # let it find out who has the card


def after_scenario(context, scenario):
    assert not context.keeping.done(), "the line stopped moving"
    left_over = asyncio.all_tasks(context.loop)
    for task in left_over:
        task.cancel()
    context.loop.run_until_complete(asyncio.gather(*left_over, return_exceptions=True))
    context.loop.close()
    context.folder.cleanup()
