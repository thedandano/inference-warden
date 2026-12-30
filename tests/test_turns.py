"""Failures and races in the hand-over."""

import asyncio

import pytest

from inference_warden.coordinator.ports import EngineError
from inference_warden.coordinator.turns import Holder
from tests.fakes import World


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def run(work):
    return asyncio.run(asyncio.wait_for(work, timeout=5))


def test_failed_unload_refuses_the_job_and_keeps_chat(world):
    async def story():
        world.engine.failing = {"unload"}
        with pytest.raises(EngineError, match="unload failed"):
            await world.keeper.images_turn()
        assert world.keeper.holder is Holder.CHAT
        assert world.saved_files() == []
        await world.chat()

    run(story())


@pytest.mark.parametrize("broken", ["save", "restore"])
def test_losing_the_saved_chat_is_logged_but_chat_continues(world, broken, caplog):
    async def story():
        world.engine.failing = {broken}
        await world.start_job()
        world.finish_job()
        await world.chat()

    run(story())
    assert f"{broken} failed" in caplog.text
    assert "read" in caplog.text
    assert world.saved_files() == []


def test_failed_load_keeps_the_saved_chat_for_the_next_try(world):
    async def story():
        await world.start_job()
        world.finish_job()
        world.engine.failing = {"load"}
        with pytest.raises(EngineError, match="load failed"):
            await world.chat()
        assert len(world.saved_files()) == 1
        world.engine.failing = set()
        await world.chat()
        assert world.engine.did("restore") == 1

    run(story())


def test_endless_reply_refuses_the_job(world):
    async def story():
        async with world.keeper.chat_turn():
            with pytest.raises(EngineError, match="still running"):
                await world.keeper.images_turn()
        assert world.engine.loaded

    run(story())


def test_strata_not_running_leaves_the_card_free(world, caplog):
    async def story():
        world.engine.running = False
        await world.keeper.images_turn()
        assert world.keeper.holder is Holder.IMAGES

    run(story())
    assert "already free" in caplog.text


def test_job_that_slips_in_while_clearing_goes_first(world):
    async def story():
        await world.start_job()
        world.finish_job()
        late_jobs = []

        def slip_in():
            if not late_jobs:
                world.images.jobs += 1
                late_jobs.append(asyncio.create_task(world.keeper.images_turn()))

        world.images.on_free = slip_in
        chat = asyncio.create_task(world.chat())
        await asyncio.sleep(0.02)
        assert late_jobs[0].done(), "deadlock: the job waits for a chat that waits for the job"
        assert not chat.done()
        assert not world.engine.loaded
        world.finish_job()
        await chat

    run(story())


def test_client_that_hangs_up_does_not_block_the_next_job(world):
    async def story():
        await world.start_job()
        chat = asyncio.create_task(world.chat())
        await asyncio.sleep(0.01)
        chat.cancel()
        with pytest.raises(asyncio.CancelledError):
            await chat
        world.finish_job()
        await asyncio.sleep(0.02)
        assert world.keeper.holder is Holder.CHAT
        assert world.keeper.replies_running == 0
        await world.start_job()

    run(story())


def test_stuck_card_is_reported_and_chat_continues(world, caplog):
    async def story():
        await world.start_job()
        world.finish_job()
        world.images.on_free = lambda: setattr(world.images, "jobs", 0)
        world.images.free_memory = _ignored
        async with world.keeper.chat_turn():
            assert world.engine.loaded

    run(story())
    assert "still in use" in caplog.text


async def _ignored():
    await asyncio.sleep(0)


def test_model_loaded_by_someone_else_is_kept(world, caplog):
    async def story():
        await world.start_job()
        world.finish_job()
        world.engine.loaded = True
        await world.chat()
        assert world.engine.did("load") == 0

    run(story())
    assert "without asking" in caplog.text
    assert world.saved_files() == []


@pytest.mark.parametrize(("loaded", "kept"), [(True, []), (False, ["warden-2.bin"])])
def test_restart_keeps_only_an_unfinished_swap(world, loaded, kept):
    (world.dir / "warden-1.bin").write_bytes(b"older")
    (world.dir / "warden-2.bin").write_bytes(b"newer")
    (world.dir / "mine.bin").write_bytes(b"not the warden's")
    world.engine.loaded = loaded

    run(world.keeper.start())

    assert world.saved_files() == kept
    assert (world.dir / "mine.bin").exists()
    assert world.keeper.holder is (Holder.CHAT if loaded else Holder.IMAGES)


def test_start_without_strata(world, caplog):
    world.engine.running = False
    run(world.keeper.start())
    assert world.keeper.holder is Holder.CHAT
    assert "not running" in caplog.text
