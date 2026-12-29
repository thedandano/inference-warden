"""The wrapper around ComfyUI's job runner. Imports nothing from ComfyUI, so it can be tested."""

import asyncio
import logging
import os
import urllib.error
import urllib.request
from pathlib import Path

log = logging.getLogger("inference_warden")
ADDRESS_FILE = Path(__file__).with_name("address.txt")  # written by "inference-warden setup"


def warden_url():
    if ADDRESS_FILE.exists():
        return ADDRESS_FILE.read_text().strip()
    return os.environ.get("WARDEN_URL", "http://127.0.0.1:8090")


# Longer than the warden's own limits, so the warden's reason is what the user sees.
TIMEOUT_S = 1800


class CardRefusedError(RuntimeError):
    """The warden could not free the card."""


def ask_for_card(base_url=None):
    base_url = base_url or warden_url()
    request = urllib.request.Request(base_url + "/warden/images-turn", data=b"", method="POST")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S):  # nosec B310
            return
    except urllib.error.HTTPError as e:
        raise CardRefusedError(e.read().decode(errors="replace")) from e
    except (urllib.error.URLError, OSError) as e:
        log.warning("Inference Warden is not answering (%s); running the job without it", e)


def make_execute_async(orig, prompt_run, ask=ask_for_card):
    async def execute_async(self, prompt, prompt_id, extra_data=None, execute_outputs=()):
        extra_data = extra_data or {}
        try:
            await asyncio.to_thread(ask)
        except CardRefusedError as e:
            log.error("Job %s did not run: the graphics card could not be freed: %s", prompt_id, e)
            return _failed_run(self, prompt_run(prompt_id, extra_data.get("client_id")), e)
        return await orig(self, prompt, prompt_id, extra_data, list(execute_outputs))

    return execute_async


def _failed_run(executor, run, error):
    # Returned, not raised: an exception here would stop ComfyUI's job loop for good.
    run.success = False
    run.model_tracker.end()
    details = {
        "prompt_id": run.prompt_id,
        "node_id": None,
        "node_type": None,
        "executed": [],
        "exception_message": "The chat model could not be moved off the graphics card. "
        "Wait for the current reply to finish, then try again.",
        "exception_type": type(error).__name__,
        "traceback": [str(error)],
        "current_inputs": {},
        "current_outputs": [],
    }
    executor.add_message(run, "execution_error", details, broadcast=False)
    return run
