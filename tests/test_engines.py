"""Every chat engine against a small server that behaves like the real one."""

import asyncio
import contextlib

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from inference_warden.coordinator.ports import EngineError, EngineUnreachableError, KeepsChats
from inference_warden.engines import llamacpp, ollama
from inference_warden.engines.llamacpp import LlamaCpp
from inference_warden.engines.ollama import Ollama
from inference_warden.engines.strata import Strata
from inference_warden.rules.line import Workload

MODEL = "a/b model"


class Pretend:
    """The state of one pretend engine, and what it was asked to do."""

    def __init__(self):
        self.loaded = True
        self.asked = []
        self.looks_before_change = 2

    def slow(self):
        """True until the server has been looked at a few times, like a real load or unload."""
        self.looks_before_change -= 1
        return self.looks_before_change >= 0


def strata_routes(it):
    async def status(_):
        return web.json_response({"loaded": it.loaded})

    async def change(request):
        it.loaded = request.path == "/load"
        return web.json_response({})

    async def slots(_):
        return web.json_response([{"id": 0, "n_prompt_tokens": 30_000 if it.loaded else 0}])

    async def session(request):
        it.asked.append((request.query["action"], (await request.json())["filename"]))
        return web.json_response({"n_written": 5, "n_restored": 30_000})

    return [
        web.get("/v1/status", status),
        web.post("/load", change),
        web.post("/unload", change),
        web.get("/slots", slots),
        web.post("/slots/0", session),
    ]


def ollama_routes(it):
    async def ps(_):
        if it.asked and not it.slow():
            it.loaded = False
        return web.json_response({"models": [{"model": MODEL}] if it.loaded else []})

    async def generate(request):
        it.asked.append(await request.json())
        return web.json_response({"done": True})

    return [web.get("/api/ps", ps), web.post("/api/generate", generate)]


def llamacpp_routes(it):
    it.state = "loaded"

    async def models(_):
        if it.state == "loading" and not it.slow():
            it.state = "loaded"
        others = [{"id": "other", "status": {"value": "downloaded"}}]
        return web.json_response({"data": [{"id": MODEL, "status": {"value": it.state}}, *others]})

    async def change(request):
        assert (await request.json())["model"] == MODEL
        it.state = "loading" if request.path == "/models/load" else "unloaded"
        return web.json_response({"success": True})

    async def slots(request):
        assert request.query["model"] == MODEL
        return web.json_response(
            [
                {"id": 0, "id_task": 4, "n_prompt_tokens": 100},
                {"id": 1, "id_task": 9, "n_prompt_tokens": 30_000},
                {"id": 2, "id_task": -1},
            ]
        )

    async def session(request):
        body = await request.json()
        assert body["model"] == MODEL
        assert request.match_info["slot"] == "1", "the slot that worked last"
        it.asked.append((request.query["action"], body["filename"]))
        return web.json_response({"n_written": 5, "n_restored": 30_000})

    return [
        web.get("/models", models),
        web.post("/models/load", change),
        web.post("/models/unload", change),
        web.get("/slots", slots),
        web.post("/slots/{slot}", session),
    ]


ALL = {
    "strata": (Strata, strata_routes),
    "ollama": (Ollama, ollama_routes),
    "llamacpp": (LlamaCpp, llamacpp_routes),
}
KEEPERS = ["strata", "llamacpp"]


@pytest.fixture(autouse=True)
def no_dawdling(monkeypatch):
    for module in (ollama, llamacpp):
        monkeypatch.setattr(module, "LOOK_AGAIN_S", 0.001)


@contextlib.asynccontextmanager
async def engine(name):
    make, routes = ALL[name]
    it = Pretend()
    app = web.Application()
    app.add_routes(routes(it))
    async with TestServer(app) as server, aiohttp.ClientSession() as http:
        yield make(http, str(server.make_url(""))), it


def run(story):
    asyncio.run(asyncio.wait_for(story(), timeout=5))


@pytest.mark.parametrize("name", ALL)
def test_unloading_leaves_nothing_on_the_card(name):
    async def story():
        async with engine(name) as (it, _):
            assert await it.is_loaded()
            await it.unload()
            assert await it.is_loaded() is False
            assert await it.workload() == Workload()

    run(story)


@pytest.mark.parametrize("name", ALL)
def test_not_running_is_told_apart_from_failing(name):
    async def story():
        async with aiohttp.ClientSession() as http:
            with pytest.raises(EngineUnreachableError, match="not running"):
                await ALL[name][0](http, "http://127.0.0.1:9").is_loaded()

        async with TestServer(web.Application()) as empty, aiohttp.ClientSession() as http:
            with pytest.raises(EngineError, match="404"):
                await ALL[name][0](http, str(empty.make_url(""))).is_loaded()

    run(story)


@pytest.mark.parametrize("name", ALL)
def test_loading_after_a_restart_never_fails(name):
    async def story():
        async with engine(name) as (it, _):
            await it.unload()
            await it.load(MODEL)

    run(story)


@pytest.mark.parametrize("name", KEEPERS)
def test_a_chat_survives_a_swap(name):
    async def story():
        async with engine(name) as (it, server):
            assert isinstance(it, KeepsChats)
            assert await it.active_tokens() == 30_000
            assert await it.save("a.bin") == 5
            await it.unload()
            await it.load(MODEL)
            assert await it.is_loaded()
            assert await it.restore("a.bin") == 30_000
            assert server.asked == [("save", "a.bin"), ("restore", "a.bin")]

    run(story)


def test_ollama_does_not_claim_to_keep_chats():
    assert not isinstance(Ollama(None, ""), KeepsChats)


def test_ollama_that_keeps_its_model_is_reported(monkeypatch):
    monkeypatch.setattr(ollama, "GONE_TIMEOUT_S", 0.02)

    async def story():
        async with engine("ollama") as (it, server):
            server.looks_before_change = 10**6
            with pytest.raises(EngineError, match="still had a model"):
                await it.unload()

    run(story)


def test_llamacpp_does_not_load_the_old_model_for_another_ones_request():
    async def story():
        async with engine("llamacpp") as (it, server):
            await it.active_tokens()
            await it.save("a.bin")
            await it.unload()
            await it.load("other")
            assert server.state == "unloaded"
            with pytest.raises(EngineError, match="another model"):
                await it.restore("a.bin")

    run(story)


def test_llamacpp_after_a_warden_restart_says_why_the_chat_is_lost():
    async def story():
        async with engine("llamacpp") as (it, _):
            with pytest.raises(EngineError, match="no longer knows"):
                await it.restore("a.bin")

    run(story)


def test_llamacpp_that_fails_to_load_is_reported():
    async def story():
        async with engine("llamacpp") as (it, server):
            await it.active_tokens()
            await it.unload()
            it._api.post = lambda path, body: asyncio.sleep(0)
            with pytest.raises(EngineError, match="could not load"):
                await it.load(MODEL)
            assert server.state == "unloaded"

    run(story)


def test_llamacpp_with_one_fixed_model_says_how_to_start_it():
    async def models(_):
        return web.json_response({"data": [{"id": "fixed"}]})

    async def story():
        app = web.Application()
        app.add_routes([web.get("/models", models)])
        async with TestServer(app) as server, aiohttp.ClientSession() as http:
            with pytest.raises(EngineError, match="--models-dir"):
                await LlamaCpp(http, str(server.make_url(""))).unload()

    run(story)
