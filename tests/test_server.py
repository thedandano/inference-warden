"""The whole warden, wired the way it really runs, with no engine running."""

import asyncio
import socket

import aiohttp

from inference_warden.app import server
from inference_warden.config import Settings
from inference_warden.coordinator.ports import Reading

NOBODY = "http://127.0.0.1:9"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_each_engine_gets_its_own_port_and_all_share_one_line(tmp_path, monkeypatch):
    monkeypatch.setattr(server.Machine, "read", lambda self: Reading(1.0, 20.0, 0.0, 0.0))
    settings = Settings(
        _env_file=None,
        session_dir=tmp_path,
        port=free_port(),
        ollama_port=free_port(),
        strata_url=NOBODY,
        ollama_url=NOBODY,
        llamacpp_url="",
        comfy_url=NOBODY,
    )

    async def story():
        serving = asyncio.create_task(server.serve(settings))
        async with aiohttp.ClientSession() as http:
            for port, name in ((settings.port, "Strata"), (settings.ollama_port, "ollama")):
                url = f"http://127.0.0.1:{port}"
                for _ in range(200):
                    try:
                        await http.get(url + "/warden/status")
                        break
                    except aiohttp.ClientConnectorError:
                        await asyncio.sleep(0.01)
                reply = await http.post(url + "/v1/chat/completions", json={})
                assert reply.status == 503, name
        assert not serving.done()
        serving.cancel()

    asyncio.run(asyncio.wait_for(story(), timeout=10))
