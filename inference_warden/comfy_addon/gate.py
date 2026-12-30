"""The wrapper around ComfyUI's job runner. Imports nothing from ComfyUI, so it can be tested."""

import asyncio
import http.client
import logging
import os
from pathlib import Path
from urllib.parse import urlsplit

log = logging.getLogger("inference_warden")
ADDRESS_FILE = Path(__file__).with_name("address.txt")  # written by "inference-warden setup"
# Longer than the warden's own limit, so the warden's reason is what the user sees.
TIMEOUT_S = 2 * 3600
LOOK_AGAIN_S = 0.2


class CardRefusedError(RuntimeError):
    """The warden could not free the card."""


class Turn:
    """The card is ours for as long as the connection to the warden stays open."""

    def __init__(self, *open_things):
        self._open_things = open_things

    def close(self):
        for thing in self._open_things:
            thing.close()


def warden_url():
    if ADDRESS_FILE.exists():
        return ADDRESS_FILE.read_text().strip()
    return os.environ.get("WARDEN_URL", "http://127.0.0.1:8090")


def ask_for_card(told_to_wait, base_url=None):
    """Block until the card is ours. Calls `told_to_wait` if someone else goes first."""
    connection = http.client.HTTPConnection(
        urlsplit(base_url or warden_url()).netloc, timeout=TIMEOUT_S
    )
    try:
        connection.request("POST", "/warden/turns/comfyui", body=b"")
        reply = connection.getresponse()
        turn = Turn(reply, connection)
        if _granted(reply, told_to_wait):
            return turn
        turn.close()
        reason = "it stopped before answering"
    except (http.client.HTTPException, OSError) as e:
        connection.close()
        reason = e
    except CardRefusedError:
        connection.close()
        raise
    log.warning("Inference Warden is not answering (%s); running the job without it", reason)
    return Turn()


def _granted(reply, told_to_wait):
    if reply.status != http.client.OK:
        raise CardRefusedError(reply.read().decode(errors="replace"))
    for line in reply:
        word, _, reason = line.decode(errors="replace").strip().partition(" ")
        if word == "granted":
            return True
        if word == "refused":
            raise CardRefusedError(reason)
        told_to_wait()
    return False


def make_execute_async(orig, prompt_run, free_card, ask=ask_for_card):
    async def execute_async(self, prompt, prompt_id, extra_data=None, execute_outputs=()):
        extra_data = extra_data or {}
        try:
            turn = await _take_turn(self, free_card, ask)
        except CardRefusedError as e:
            log.error("Job %s did not run: %s", prompt_id, e)
            return _failed_run(self, prompt_run(prompt_id, extra_data.get("client_id")), e)
        try:
            return await orig(self, prompt, prompt_id, extra_data, list(execute_outputs))
        finally:
            turn.close()

    return execute_async


async def _take_turn(executor, free_card, ask):
    loop, waiting = asyncio.get_running_loop(), asyncio.Event()

    async def free_when_told():
        # ComfyUI ignores requests to free memory while a job waits here, so it is done here.
        await waiting.wait()
        while executor.runs:  # another job is still using its models
            await asyncio.sleep(LOOK_AGAIN_S)
        try:
            free_card(executor)
        except Exception:  # raising here would stop ComfyUI's job loop for good
            log.exception("ComfyUI could not free the card; the chat model may not fit")

    freeing = asyncio.create_task(free_when_told())
    try:
        return await asyncio.to_thread(ask, lambda: loop.call_soon_threadsafe(waiting.set))
    finally:
        freeing.cancel()


def _failed_run(executor, run, error):
    # Returned, not raised: an exception here would stop ComfyUI's job loop for good.
    run.success = False
    run.model_tracker.end()
    details = {
        "prompt_id": run.prompt_id,
        "node_id": None,
        "node_type": None,
        "executed": [],
        "exception_message": f"The graphics card was not free for this job: {error}",
        "exception_type": type(error).__name__,
        "traceback": [str(error)],
        "current_inputs": {},
        "current_outputs": [],
    }
    executor.add_message(run, "execution_error", details, broadcast=False)
    return run
