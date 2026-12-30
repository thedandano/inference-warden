"""What waiting apps receive."""

import json

import pytest

from inference_warden.entrances.nudges import (
    Asked,
    content_type,
    failed,
    read_request,
    still_waiting,
)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (b'{"model": "m", "stream": true}', Asked("/x", "m", True)),
        (b'{"model": 5}', Asked("/x", None, False)),
        (b"[1]", Asked("/x", None, False)),
        (b"not json", Asked("/x", None, False)),
    ],
)
def test_reading_requests(body, expected):
    assert read_request("/x", body) == expected


def test_completions_get_an_empty_text():
    event = still_waiting(Asked("/v1/completions", None, True))
    assert json.loads(event.removeprefix(b"data: "))["choices"][0]["text"] == ""


def test_messages_get_their_own_ping_and_error():
    asked = Asked("/v1/messages", None, True)
    assert still_waiting(asked) == b'event: ping\ndata: {"type": "ping"}\n\n'
    assert failed(asked, "why").startswith(b"event: error\n")


def test_other_formats_get_a_comment():
    assert still_waiting(Asked("/v1/responses", None, True)).startswith(b":")


def test_ollama_streams_unless_told_otherwise():
    assert read_request("/api/chat", b'{"model": "m"}').streamed
    assert not read_request("/api/chat", b'{"stream": false}').streamed


@pytest.mark.parametrize(
    ("path", "empty"),
    [
        ("/api/chat", {"message": {"role": "assistant", "content": ""}}),
        ("/api/generate", {"response": ""}),
    ],
)
def test_ollama_gets_lines_in_its_own_dialect(path, empty):
    asked = Asked(path, "m", True)
    assert content_type(asked) == "application/x-ndjson"
    piece = json.loads(still_waiting(asked))
    assert piece["done"] is False
    assert piece | empty == piece
    assert "why" in json.loads(failed(asked, "why"))["error"]
