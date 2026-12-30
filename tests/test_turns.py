"""Failures and races while the card changes hands."""

import asyncio

import pytest

from inference_warden.coordinator.ports import TurnRefusedError
from tests.fakes import World

MOMENT_S = 0.03


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def run(world, story):
    async def whole():
        async with world.open():
            await story()

    asyncio.run(asyncio.wait_for(whole(), timeout=5))


def test_failed_unload_refuses_the_job_and_keeps_chat(world):
    async def story():
        world.engine.failing = {"unload"}
        with pytest.raises(TurnRefusedError, match="unload failed"):
            await world.job()
        assert world.holder == "strata"
        assert world.saved_files() == []
        assert world.engine.did("unload") == 1
        await world.chat()

    run(world, story)


@pytest.mark.parametrize("broken", ["save", "restore"])
def test_losing_the_saved_chat_is_logged_but_chat_continues(world, broken, caplog):
    async def story():
        world.engine.failing = {broken}
        await world.job()
        await world.chat()

    run(world, story)
    assert f"{broken} failed" in caplog.text
    assert "read" in caplog.text
    assert world.saved_files() == []


def test_failed_load_keeps_the_saved_chat_for_the_next_try(world):
    async def story():
        await world.job()
        world.engine.failing = {"load"}
        with pytest.raises(TurnRefusedError, match="load failed"):
            await world.chat()
        assert world.holder is None
        assert len(world.saved_files()) == 1
        world.engine.failing = set()
        await world.chat()
        assert world.engine.did("restore") == 1

    run(world, story)


def test_a_surprise_refuses_the_work_but_the_line_keeps_moving(world, caplog):
    async def explode(model):
        raise KeyError("loaded")

    async def story():
        await world.job()
        world.engine.load = explode
        with pytest.raises(TurnRefusedError, match="unexpected problem"):
            await world.chat()
        del world.engine.load
        await world.chat()

    run(world, story)
    assert "KeyError" in caplog.text


@pytest.mark.parametrize(("busy", "waiting"), [("chat", "job"), ("job", "chat")])
def test_waiting_has_a_limit_on_both_sides(world, busy, waiting):
    async def story():
        finish = asyncio.Event()
        working = asyncio.create_task(getattr(world, busy)(finish))
        await asyncio.sleep(MOMENT_S)
        with pytest.raises(TurnRefusedError, match="still busy"):
            await getattr(world, waiting)(limit_s=0.02)
        assert world.keeper.status()["waiting"] == []
        finish.set()
        await working

    run(world, story)


@pytest.mark.parametrize(("busy", "waiting"), [("chat", "job"), ("job", "chat")])
def test_a_long_wait_gets_the_card_between_two_pieces_of_work(world, busy, waiting):
    async def story():
        first_done, second_done = asyncio.Event(), asyncio.Event()
        first = asyncio.create_task(getattr(world, busy)(first_done))
        await asyncio.sleep(MOMENT_S)
        world.patience(0)
        other = asyncio.create_task(getattr(world, waiting)())
        await asyncio.sleep(MOMENT_S)
        second = asyncio.create_task(getattr(world, busy)(second_done))
        await asyncio.sleep(MOMENT_S)
        assert not other.done()
        first_done.set()
        await asyncio.gather(first, other)
        second_done.set()
        await second

    run(world, story)
    names = {"chat": "chat", "job": "image"}
    assert world.order == [names[busy], names[waiting], names[busy]]


def test_queued_images_finish_first_when_nobody_waited_long(world):
    async def story():
        await world.job()
        world.images.queued = 1
        chat = asyncio.create_task(world.chat())
        await asyncio.sleep(MOMENT_S)
        assert not chat.done()
        world.images.queued = 0
        await world.job()
        await chat

    run(world, story)
    assert world.order == ["image", "image", "chat"]
    assert world.engine.did("load") == 1


def test_confused_comfyui_counts_as_working(world, caplog):
    async def story():
        await world.job()
        world.images.failing = True
        chat = asyncio.create_task(world.chat())
        await asyncio.sleep(MOMENT_S)
        assert not chat.done()
        world.images.failing = False
        await chat

    run(world, story)
    assert "assuming it is still working" in caplog.text


def test_strata_not_running_leaves_the_card_free(world, caplog):
    async def story():
        await world.chat()
        world.engine.running = world.engine.loaded = False
        await world.job()
        assert world.holder == "comfyui"

    run(world, story)
    assert "not using the card" in caplog.text


@pytest.mark.parametrize("moment", ["in line", "during the swap"])
def test_hanging_up_gives_up_the_place(world, moment):
    async def story():
        finish = asyncio.Event()
        job = asyncio.create_task(world.job(finish))
        await asyncio.sleep(MOMENT_S)
        chat = asyncio.create_task(world.chat())
        await asyncio.sleep(MOMENT_S)
        if moment == "during the swap":
            finish.set()
            while world.keeper.status()["switching_to"] is None:
                await asyncio.sleep(0)
        chat.cancel()
        with pytest.raises(asyncio.CancelledError):
            await chat
        finish.set()
        await job
        await asyncio.sleep(MOMENT_S)
        status = world.keeper.status()
        assert (status["running"], status["waiting"]) == (0, [])
        assert world.engine.did("load") == (moment == "during the swap")
        await world.job()

    run(world, story)


def test_stuck_card_is_reported_and_chat_continues(world, caplog):
    async def story():
        await world.job()
        world.images.stuck = True
        async with world.keeper.line_up("strata", 5) as place:
            await place.wait()
            assert world.engine.loaded

    run(world, story)
    assert "still in use" in caplog.text


def test_model_loaded_by_someone_else_is_kept(world, caplog):
    async def story():
        await world.job()
        world.engine.loaded = True
        await world.chat()
        assert world.engine.did("load") == 0

    run(world, story)
    assert "already loaded" in caplog.text
    assert world.saved_files() == []


@pytest.mark.parametrize(("loaded", "kept"), [(True, []), (False, ["warden-strata-2.bin"])])
def test_restart_keeps_only_an_unfinished_swap(world, loaded, kept):
    for name in ("warden-strata-1.bin", "warden-strata-2.bin", "mine.bin"):
        (world.dir / name).write_bytes(b"chat")
    world.engine.loaded = loaded

    async def story():
        await asyncio.sleep(MOMENT_S)
        assert world.holder == ("strata" if loaded else None)

    run(world, story)
    assert world.saved_files() == kept
    assert (world.dir / "mine.bin").exists()


def test_restart_in_the_middle_of_a_job(world):
    world.engine.loaded = False
    world.images.working = 1

    async def story():
        chat = asyncio.create_task(world.chat())
        await asyncio.sleep(MOMENT_S)
        assert world.holder == "comfyui"
        assert not chat.done()
        world.images.working = 0
        await chat

    run(world, story)


def test_a_job_that_waits_during_a_restart_does_not_have_the_card(world):
    world.images.at_gate = 1

    async def story():
        await asyncio.sleep(MOMENT_S)
        assert world.holder is None
        world.images.at_gate = 0
        await world.job()  # fails if Strata is still on the card

    run(world, story)


def test_start_without_strata(world, caplog):
    world.engine.running = False

    async def story():
        with pytest.raises(TurnRefusedError, match="not running"):
            await world.chat()

    run(world, story)
    assert "not running" in caplog.text


def test_status_shows_the_line(world):
    async def story():
        finish = asyncio.Event()
        job = asyncio.create_task(world.job(finish))
        await asyncio.sleep(MOMENT_S)
        chat = asyncio.create_task(world.chat())
        await asyncio.sleep(MOMENT_S)
        assert world.keeper.status() == {
            "holder": "comfyui",
            "switching_to": None,
            "running": 1,
            "waiting": [{"engine": "strata", "seconds": 0}],
            "saved_chats": ["strata"],
        }
        finish.set()
        await asyncio.gather(job, chat)

    run(world, story)
