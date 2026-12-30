"""The real web layer against small fake Strata and ComfyUI servers."""

import asyncio
import contextlib
import json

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
        self.chat_status = 200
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
        if self.chat_status != 200:
            return web.Response(status=self.chat_status, text="too long")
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
async def running(tmp_path, **changes):
    servers = Servers()
    async with (
        TestServer(servers.strata()) as strata,
        TestServer(servers.comfy()) as comfy,
        aiohttp.ClientSession() as http,
    ):
        settings = Settings(_env_file=None, session_dir=tmp_path, poll_s=0.001, **changes)
        engine_url = str(strata.make_url(""))
        keeper = TurnKeeper(
            {
                "strata": Strata(http, engine_url),
                "comfyui": ComfyUI(http, str(comfy.make_url(""))),
            },
            settings,
            lambda: Reading(1.0, 20.0, 0.0, 0.0),
        )
        keeping = asyncio.create_task(keeper.run())
        app = build_app(keeper, http, settings, "strata", engine_url)
        async with TestServer(app) as warden:
            yield servers, http, str(warden.make_url("")).rstrip("/")
        keeping.cancel()


@contextlib.asynccontextmanager
async def image_job(http, url):
    """Holds the card the way the ComfyUI add-on does."""
    async with http.post(url + "/warden/turns/comfyui") as turn:
        line = await turn.content.readline()
        if line == b"wait\n":
            line = await turn.content.readline()
        assert line == b"granted\n"
        yield


def run(work):
    asyncio.run(asyncio.wait_for(work, timeout=10))


async def chat(http, url, **fields):
    headers = {"Authorization": "Bearer test"}
    return await http.post(
        url + "/v1/chat/completions", json={"messages": "hello"} | fields, headers=headers
    )


async def status(http, url):
    return await (await http.get(url + "/warden/status")).json()


def test_full_swap_and_back(tmp_path):
    async def story():
        async with running(tmp_path) as (servers, http, url):
            async with image_job(http, url):
                state = await status(http, url)
                assert (state["holder"], state["running"]) == ("comfyui", 1)
                assert state["saved_chats"] == ["strata"]

            reply = await chat(http, url)

            assert await reply.text() == "data: one\n\ndata: two\n\n"
            assert reply.headers["X-Engine"] == "s"
            assert servers.calls == ["save", "unload", "load", "restore"]

    run(story())


def test_streamed_reply_is_nudged_while_it_waits(tmp_path):
    async def story():
        async with running(tmp_path, nudge_every_s=0.02) as (_, http, url):
            async with image_job(http, url):
                reply = await chat(http, url, stream=True, model="m")
                assert reply.status == 200
                events = [await reply.content.readuntil(b"\n\n") for _ in range(3)]
            for event in events:
                piece = json.loads(event.removeprefix(b"data: "))
                assert piece["model"] == "m"
                assert piece["choices"][0]["delta"]["content"] == ""
                assert piece["choices"][0]["finish_reason"] is None
            assert (await reply.text()).endswith("data: one\n\ndata: two\n\n")

    run(story())


def test_plain_reply_is_not_nudged(tmp_path):
    async def story():
        async with running(tmp_path, nudge_every_s=0.01) as (_, http, url):
            async with image_job(http, url):
                waiting = asyncio.create_task(chat(http, url))
                await asyncio.sleep(0.05)
                assert not waiting.done()
            assert await (await waiting).text() == "data: one\n\ndata: two\n\n"

    run(story())


def test_engine_error_after_a_nudge_arrives_inside_the_reply(tmp_path):
    async def story():
        async with running(tmp_path, nudge_every_s=0.02) as (servers, http, url):
            servers.chat_status = 400
            async with image_job(http, url):
                reply = await chat(http, url, stream=True)
            last = (await reply.text()).strip().split("\n\n")[-1]
            assert "400: too long" in json.loads(last.removeprefix("data: "))["error"]["message"]

    run(story())


@pytest.mark.parametrize("streamed", [True, False])
def test_waiting_too_long_is_explained(tmp_path, streamed):
    async def story():
        limits = {"wait_s": 0.05, "streamed_wait_s": 0.05, "nudge_every_s": 0.02}
        async with running(tmp_path, **limits) as (_, http, url), image_job(http, url):
            reply = await chat(http, url, stream=streamed)
            assert reply.status == (200 if streamed else 503)
            assert "still busy" in await reply.text()

    run(story())


def test_dropped_job_gives_the_card_back(tmp_path):
    async def story():
        async with running(tmp_path) as (_, http, url):
            async with image_job(http, url):
                pass
            while (await status(http, url))["running"]:
                await asyncio.sleep(0.005)

    run(story())


def test_old_addon_is_told_to_update(tmp_path):
    async def story():
        async with running(tmp_path) as (_, http, url):
            reply = await http.post(url + "/warden/images-turn")
            assert reply.status == 503
            assert "out of date" in await reply.text()

    run(story())


def test_reading_status_does_not_load_the_model(tmp_path):
    async def story():
        async with running(tmp_path) as (servers, http, url), image_job(http, url):
            assert await (await http.get(url + "/v1/status")).json() == {"loaded": False}
            assert "load" not in servers.calls

    run(story())


def test_refused_job_gets_the_reason(tmp_path):
    async def story():
        async with running(tmp_path) as (servers, http, url):
            servers.fail_unload = True
            answer = await (await http.post(url + "/warden/turns/comfyui")).text()
            assert answer.startswith("refused")
            assert "409" in answer

    run(story())


def test_hanging_up_stops_the_engine(tmp_path):
    async def story():
        async with running(tmp_path) as (servers, http, url):
            reply = await http.post(url + "/v1/messages", json={})
            await reply.content.read(1)
            reply.close()
            await asyncio.wait_for(servers.hung_up.wait(), 5)

    run(story())


def test_dead_servers_are_reported():
    async def story():
        async with aiohttp.ClientSession() as http:
            for call in (Strata(http, NOBODY).load(None), ComfyUI(http, NOBODY).is_loaded()):
                with pytest.raises(EngineUnreachableError, match="not running"):
                    await call

    run(story())


def test_broken_comfyui_is_reported(tmp_path):
    async def story():
        async with running(tmp_path) as (_, http, url):
            with pytest.raises(EngineError, match="did not complete /free"):
                await ComfyUI(http, url + "/nothing-here").unload()

    run(story())
