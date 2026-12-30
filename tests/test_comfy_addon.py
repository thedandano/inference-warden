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
        self.runs = []

    def add_message(self, run, event, data, broadcast):
        self.messages.append((event, data["exception_message"]))


async def original(self, prompt, prompt_id, extra_data, execute_outputs):
    return prompt, prompt_id, extra_data, execute_outputs


class FakeTurn:
    closed = False

    def close(self):
        self.closed = True


def wrap(ask, free=lambda executor: None, orig=original):
    return gate.make_execute_async(orig, Run, free, ask=ask)


def test_runs_the_job_then_gives_the_card_back():
    turn = FakeTurn()

    async def job(*args):
        assert not turn.closed
        return await original(*args)

    wrapped = wrap(lambda told_to_wait: turn, orig=job)
    done = asyncio.run(wrapped(Executor(), "p", "id", {"a": 1}, ["9"]))
    assert done == ("p", "id", {"a": 1}, ["9"])
    assert turn.closed


def test_failing_job_gives_the_card_back():
    turn = FakeTurn()

    async def job(*args):
        raise RuntimeError("bad node")

    with pytest.raises(RuntimeError, match="bad node"):
        asyncio.run(wrap(lambda told_to_wait: turn, orig=job)(Executor(), "p", "id"))
    assert turn.closed


def test_frees_the_card_when_told_to_wait():
    freed = threading.Event()

    def ask(told_to_wait):
        told_to_wait()
        assert freed.wait(5)
        return FakeTurn()

    asyncio.run(wrap(ask, free=lambda executor: freed.set())(Executor(), "p", "id"))


def test_waits_for_the_job_beside_it_before_freeing(monkeypatch):
    monkeypatch.setattr(gate, "LOOK_AGAIN_S", 0.001)
    executor, freed = Executor(), threading.Event()
    executor.runs = ["another job"]

    def free(executor):
        assert executor.runs == []
        freed.set()

    def ask(told_to_wait):
        told_to_wait()
        assert not freed.wait(0.05)
        executor.runs = []
        assert freed.wait(5)
        return FakeTurn()

    asyncio.run(wrap(ask, free=free)(executor, "p", "id"))


def test_failing_to_free_is_logged_and_the_job_still_runs(caplog):
    tried = threading.Event()

    def free(executor):
        tried.set()
        raise RuntimeError("no luck")

    def ask(told_to_wait):
        told_to_wait()
        assert tried.wait(5)
        return FakeTurn()

    assert asyncio.run(wrap(ask, free=free)(Executor(), "p", "id"))[0] == "p"
    assert "no luck" in caplog.text


def test_refused_job_fails_without_raising(caplog):
    def refuse(told_to_wait):
        raise gate.CardRefusedError("busy")

    executor = Executor()
    run = asyncio.run(wrap(refuse)(executor, "p", "id", {"client_id": "me"}))
    assert not run.success
    assert run.client_id == "me"
    assert run.model_tracker.ended
    assert executor.messages == [
        ("execution_error", "The graphics card was not free for this job: busy")
    ]
    assert "busy" in caplog.text


def test_missing_warden_only_warns(caplog):
    gate.ask_for_card(lambda: None, "http://127.0.0.1:9").close()
    assert "running the job without it" in caplog.text


def ask_server(status, answer, told_to_wait=lambda: None):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            assert self.path == "/warden/turns/comfyui"
            self.send_response(status)
            self.end_headers()
            self.wfile.write(answer)

        def log_message(self, *_):
            """Keep test output quiet."""

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.handle_request, daemon=True).start()
    try:
        return gate.ask_for_card(told_to_wait, f"http://127.0.0.1:{server.server_port}")
    finally:
        server.server_close()


def test_waits_then_gets_the_card():
    waited = []
    ask_server(200, b"wait\ngranted\n", lambda: waited.append(1)).close()
    assert waited == [1]


@pytest.mark.parametrize(
    ("status", "answer"), [(200, b"wait\nrefused too busy\n"), (503, b"too busy")]
)
def test_refusals_carry_the_reason(status, answer):
    with pytest.raises(gate.CardRefusedError, match="^too busy$"):
        ask_server(status, answer)


def test_warden_that_stops_while_we_wait_only_warns(caplog):
    ask_server(200, b"wait\n").close()
    assert "stopped before answering" in caplog.text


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
    steps = []
    management = types.ModuleType("comfy.model_management")
    management.unload_all_models = lambda: steps.append("unload")
    management.soft_empty_cache = lambda: steps.append("empty")
    comfy = types.ModuleType("comfy")
    comfy.model_management = management
    monkeypatch.setitem(sys.modules, "comfy", comfy)
    monkeypatch.setitem(sys.modules, "comfy.model_management", management)
    folder = Path(__file__).parents[1] / "inference_warden" / "comfy_addon"
    spec = importlib.util.spec_from_file_location(
        "addon_x", folder / "__init__.py", submodule_search_locations=[str(folder)]
    )
    addon = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "addon_x", addon)
    spec.loader.exec_module(addon)
    assert addon.NODE_CLASS_MAPPINGS == {}
    assert execution.PromptExecutor.execute_async is not original
    addon.free_card(types.SimpleNamespace(reset=lambda: steps.append("reset")))
    assert steps == ["unload", "reset", "empty"]
