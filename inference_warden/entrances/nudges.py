"""Small pieces of reply that carry no words, sent while a request waits for its turn.

Apps give up after a long silence. An empty piece of reply restarts their clock; a bare comment
only keeps the connection open, so it is used where no harmless piece exists.
"""

import json
import time
from dataclasses import dataclass
from typing import Any

EVENT_STREAM = "text/event-stream"


@dataclass(frozen=True)
class Asked:
    """The parts of a request that decide how it waits."""

    path: str
    model: str | None
    streamed: bool


def read_request(path: str, body: bytes) -> Asked:
    try:
        fields = json.loads(body)
    except ValueError:  # the engine will explain what is wrong with it
        fields = None
    if not isinstance(fields, dict):
        fields = {}
    model = fields.get("model")
    return Asked(path, model if isinstance(model, str) else None, fields.get("stream") is True)


def still_waiting(asked: Asked) -> bytes:
    match asked.path:
        case "/v1/chat/completions":
            delta = {"index": 0, "delta": {"role": "assistant", "content": ""}}
            return _event(_chunk(asked, "chat.completion.chunk", delta))
        case "/v1/completions":
            return _event(_chunk(asked, "text_completion", {"index": 0, "text": ""}))
        case "/v1/messages":
            return b"event: ping\n" + _event({"type": "ping"})
    return b": waiting for the graphics card\n\n"


def failed(asked: Asked, message: str) -> bytes:
    error = {"type": "server_error", "message": f"Inference Warden: {message}"}
    if asked.path == "/v1/messages":
        return b"event: error\n" + _event({"type": "error", "error": error | {"type": "api_error"}})
    return _event({"error": error})


def _chunk(asked: Asked, kind: str, choice: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": "inference-warden-waiting",
        "object": kind,
        "created": int(time.time()),
        "model": asked.model or "",
        "choices": [choice | {"finish_reason": None}],
    }


def _event(fields: dict[str, Any]) -> bytes:
    return b"data: " + json.dumps(fields).encode() + b"\n\n"
