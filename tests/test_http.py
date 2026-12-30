"""The real web layer against small fake Strata and ComfyUI servers."""

import asyncio
import contextlib

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from inference_warden.config import Settings
from inference_warden.coordinator.ports import EngineError, EngineUnreachableError, Reading
from inference_warden.coordinator.turns import TurnKeeper
from inference_warden.engines.comfyui import ComfyUI
from inference_warden.engines.strata import Strata
from inference_warden.entrances.web import build_app

NOBODY = "http://127.0.0.1:9"


class Servers:
    def __init__(self):
        self.loaded = True
        self.calls = []
        self.queue = {"queue_running": [], "queue_pending": []}
        self.fail_unload = False
        self.hung_up = asyncio.Event()

    def strata(self):
        app = web.Application()
        app.router.add_get("/v1/status", self._status)
        app.router.add_get("/slots", self._slots)
        app.router.add_post("/slots/0", self._session)
        app.router.add_post("/unload", self._unload)
        app.router.add_post("/load", self._load)
        app.router.add_post("/v1/chat/completions", self._chat)
        app.router.add_post("/v1/messages", self._endless)
        return app

    def comfy(self):
        app = web.Application()
        app.router.add_get("/queue", self._queue)
        app.router.add_post("/free", self._free)
        return app

    async def _queue(self, _):
        return web.json_response(self.queue)

    async def _free(self, _):
        return web.json_response({})

    async def _status(self, _):
        return web.json_response({"loaded": self.loaded})

    async def _slots(self, _):
        return web.json_response([{"id": 0, "n_prompt_tokens": 36_000}])

    async def _session(self, request):
        self.calls.append(request.query["action"])
        return web.json_response({"n_written": 5, "n_restored": 36_000})

    async def _unload(self, _):
        if self.fail_unload:
            return web.json_response({"status": "busy"}, status=409)
        self.calls.append("unload")
        self.loaded = False
        return web.json_response({"status": "unloaded"})

    async def _load(self, _):
        self.calls.append("load")
        self.loaded = True
        return web.json_response({"status": "loaded"})

    async def _chat(self, request):
        assert (await request.json())["messages"] == "hello"
        assert request.headers["Authorization"] == "Bearer test"
        reply = web.StreamResponse(headers={"Content-Type": "text/event-stream", "X-Engine": "s"})
        await reply.prepare(request)
        for part in (b"data: one\n\n", b"data: two\n\n"):
            await reply.write(part)
        return reply

    async def _endless(self, request):
        reply = web.StreamResponse()
        await reply.prepare(request)
        try:
            while True:
                await reply.write(b"x")
                await asyncio.sleep(0.005)
        finally:
            self.hung_up.set()


@contextlib.asynccontextmanager
async def running(tmp_path):
    servers = Servers()
    async with (
        TestServer(servers.strata()) as strata,
        TestServer(servers.comfy()) as comfy,
        aiohttp.ClientSession() as http,
    ):
        settings = Settings(_env_file=None, session_dir=tmp_path, poll_s=0.001)
        engine_url = str(strata.make_url(""))
        keeper = TurnKeeper(
            Strata(http, engine_url),
            ComfyUI(http, str(comfy.make_url(""))),
            settings,
            lambda: Reading(1.0, 20.0, 0.0, 0.0),
        )
        app = build_app(keeper, http, engine_url)
        async with TestServer(app) as warden:
            yield servers, http, str(warden.make_url("")).rstrip("/")


def run(work):
    asyncio.run(asyncio.wait_for(work, timeout=10))


async def chat(http, url):
    headers = {"Authorization": "Bearer test"}
    return await http.post(
        url + "/v1/chat/completions", json={"messages": "hello"}, headers=headers
    )


def test_full_swap_and_back(tmp_path):
    async def story():
        async with running(tmp_path) as (servers, http, url):
            granted = await http.post(url + "/warden/images-turn")
            assert await granted.json() == {"granted": True}
            state = await (await http.get(url + "/warden/status")).json()
            assert state["holder"] == "images"
            assert state["saved_conversation"].startswith("warden-")

            reply = await chat(http, url)

            assert await reply.text() == "data: one\n\ndata: two\n\n"
            assert reply.headers["X-Engine"] == "s"
            assert servers.calls == ["save", "unload", "load", "restore"]

    run(story())


def test_reading_status_does_not_load_the_model(tmp_path):
    async def story():
        async with running(tmp_path) as (servers, http, url):
            await http.post(url + "/warden/images-turn")
            assert await (await http.get(url + "/v1/status")).json() == {"loaded": False}
            assert "load" not in servers.calls

    run(story())


def test_refused_job_gets_the_reason(tmp_path):
    async def story():
        async with running(tmp_path) as (servers, http, url):
            servers.fail_unload = True
            refused = await http.post(url + "/warden/images-turn")
            assert refused.status == 503
            assert "409" in (await refused.json())["error"]["message"]

    run(story())


def test_hanging_up_stops_the_engine(tmp_path):
    async def story():
        async with running(tmp_path) as (servers, http, url):
            reply = await http.post(url + "/v1/messages", json={})
            await reply.content.read(1)
            reply.close()
            await asyncio.wait_for(servers.hung_up.wait(), 5)

    run(story())


def test_dead_servers_are_reported(caplog):
    async def story():
        async with aiohttp.ClientSession() as http:
            with pytest.raises(EngineUnreachableError, match="not running"):
                await Strata(http, NOBODY).load()
            comfy = ComfyUI(http, NOBODY)
            assert await comfy.is_busy() is False
            with pytest.raises(EngineError, match="free its memory"):
                await comfy.free_memory()

    run(story())
    assert "ComfyUI is not running" in caplog.text
