"""The ComfyUI wrapper, loaded by path because its package needs ComfyUI."""

import asyncio
import importlib.util
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "gate", Path(__file__).parents[1] / "inference_warden" / "comfy_addon" / "gate.py"
)
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)


class Tracker:
    ended = False

    def end(self):
        self.ended = True


class Run:
    def __init__(self, prompt_id, client_id):
        self.prompt_id, self.client_id = prompt_id, client_id
        self.success, self.model_tracker = True, Tracker()


class Executor:
    def __init__(self):
        self.messages = []

    def add_message(self, run, event, data, broadcast):
        self.messages.append((event, data["exception_message"]))


async def original(self, prompt, prompt_id, extra_data, execute_outputs):
    return prompt, prompt_id, extra_data, execute_outputs


def test_runs_the_job_once_granted():
    asked = []
    wrapped = gate.make_execute_async(original, Run, ask=lambda: asked.append(1))
    assert asyncio.run(wrapped(None, "p", "id", {"a": 1}, ["9"])) == ("p", "id", {"a": 1}, ["9"])
    assert asked == [1]


def test_refused_job_fails_without_raising(caplog):
    def refuse():
        raise gate.CardRefusedError("busy")

    executor = Executor()
    wrapped = gate.make_execute_async(original, Run, ask=refuse)
    run = asyncio.run(wrapped(executor, "p", "id", {"client_id": "me"}))
    assert not run.success
    assert run.client_id == "me"
    assert run.model_tracker.ended
    assert executor.messages[0][0] == "execution_error"
    assert "busy" in caplog.text


def test_missing_warden_only_warns(caplog):
    gate.ask_for_card("http://127.0.0.1:9")
    assert "running the job without it" in caplog.text


@pytest.mark.parametrize("status", [200, 503])
def test_asks_over_http(status):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            assert self.path == "/warden/images-turn"
            self.send_response(status)
            self.end_headers()
            self.wfile.write(b"why")

        def log_message(self, *_):
            """Keep test output quiet."""

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.handle_request, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    if status == 200:
        gate.ask_for_card(url)
    else:
        with pytest.raises(gate.CardRefusedError, match="why"):
            gate.ask_for_card(url)
    server.server_close()


def test_address_file_wins(tmp_path, monkeypatch):
    monkeypatch.setattr(gate, "ADDRESS_FILE", tmp_path / "address.txt")
    monkeypatch.setenv("WARDEN_URL", "http://from-environment")
    assert gate.warden_url() == "http://from-environment"
    (tmp_path / "address.txt").write_text("http://from-setup\n")
    assert gate.warden_url() == "http://from-setup"


def test_loads_the_way_comfyui_loads_it(monkeypatch):
    execution = types.ModuleType("execution")
    execution.PromptRun = Run
    execution.PromptExecutor = type("PromptExecutor", (), {"execute_async": original})
    monkeypatch.setitem(sys.modules, "execution", execution)
    folder = Path(__file__).parents[1] / "inference_warden" / "comfy_addon"
    spec = importlib.util.spec_from_file_location(
        "addon_x", folder / "__init__.py", submodule_search_locations=[str(folder)]
    )
    addon = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "addon_x", addon)
    spec.loader.exec_module(addon)
    assert addon.NODE_CLASS_MAPPINGS == {}
    assert execution.PromptExecutor.execute_async is not original
