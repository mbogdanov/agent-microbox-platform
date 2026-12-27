"""What a model call used, in the run log: from the answer of the model, whatever becomes of
the call (``docs/run-interface.md``, Usage)."""

import contextlib
import json
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from typing import Any

import httpx
import pytest
from amp_conformance import serve_asgi
from amp_pii_service import run_log_store
from amp_pii_service.run_log_store import InMemoryRunLogStore, Line
from amp_pii_service.testing import ServePii, forwarder_headers
from amp_pii_service.testing.run_log import MODEL, RUN, Agent, entries, read, text, wait_until

STREAMED = pytest.mark.parametrize("stream", [False, True], ids=["whole", "streamed"])
#: As the Messages API reports it: the cache tokens are not among the input tokens.
USAGE = {
    "input_tokens": 12,
    "cache_creation_input_tokens": 700,
    "cache_creation": {"ephemeral_5m_input_tokens": 500, "ephemeral_1h_input_tokens": 200},
    "cache_read_input_tokens": 3000,
}
USED = {
    "type": "usage",
    "model_call": 1,
    "model": MODEL,
    "input_tokens": 12,
    "output_tokens": 34,
    "cache_write_tokens": 700,
    "cache_write_1h_tokens": 200,
    "cache_read_tokens": 3000,
    "complete": True,
}


def event(kind: str, **data: Any) -> bytes:
    return f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n".encode()


def start(usage: dict[str, Any]) -> bytes:
    message: dict[str, Any] = {
        "type": "message",
        "role": "assistant",
        "model": MODEL,
        "content": [],
    }
    return event("message_start", message={**message, "usage": usage})


STREAM = [
    start({**USAGE, "output_tokens": 1}),
    event("content_block_start", index=0, content_block=text("")),
    event("content_block_delta", index=0, delta={"type": "text_delta", "text": "Hi."}),
    event("content_block_stop", index=0),
    event("message_delta", delta={"stop_reason": "end_turn"}, usage={"output_tokens": 34}),
    event("message_stop"),
]
MESSAGE = {
    **{"type": "message", "role": "assistant", "model": MODEL, "content": [text("Hi.")]},
    "usage": {**USAGE, "output_tokens": 34},
}


@contextmanager
def answering(*pieces: bytes, status: int = 200, hangs: bool = False) -> Generator[str]:
    """A model that answers with these pieces, and then, if it ``hangs``, with nothing more."""

    async def app(scope: Any, receive: Any, send: Any) -> None:
        kind = b"text/event-stream" if pieces[0].startswith(b"event:") else b"application/json"
        headers = [(b"content-type", kind)]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        for piece in pieces:
            await send({"type": "http.response.body", "body": piece, "more_body": True})
        while hangs and (await receive())["type"] != "http.disconnect":
            pass
        await send({"type": "http.response.body", "body": b""})

    with serve_asgi(app) as url:
        yield url


def sent(pii: str, *, stream: bool) -> httpx.Response:
    agent = Agent(pii, stream=stream)
    agent.messages = [{"role": "user", "content": "Go."}]
    return agent.send()


@STREAMED
def test_an_answered_call_says_at_its_end_what_it_used(stream: bool, serve_pii: ServePii) -> None:
    answer = STREAM if stream else [json.dumps(MESSAGE).encode()]
    with answering(*answer) as upstream, serve_pii(upstream) as pii:
        assert sent(pii, stream=stream).status_code == 200
        logged = entries(pii)

    assert [e["type"] for e in logged][-2:] == ["model_message", "usage"]
    assert logged[-1] == USED


def test_a_cache_write_of_unknown_duration_counts_as_the_dearer_one(serve_pii: ServePii) -> None:
    usage = {"input_tokens": 1, "output_tokens": 2, "cache_creation_input_tokens": 700}
    answer = json.dumps({**MESSAGE, "usage": usage}).encode()
    with answering(answer) as upstream, serve_pii(upstream) as pii:
        sent(pii, stream=False)
        [used] = entries(pii, "usage")

    assert (used["cache_write_tokens"], used["cache_write_1h_tokens"]) == (700, 700)


def test_a_count_that_a_later_event_leaves_out_or_nulls_is_kept(serve_pii: ServePii) -> None:
    last = {"output_tokens": 34, "cache_read_input_tokens": None}
    end = event("message_delta", delta={"stop_reason": "end_turn"}, usage=last)
    with answering(*STREAM[:4], end, STREAM[5]) as upstream, serve_pii(upstream) as pii:
        sent(pii, stream=True)
        assert entries(pii, "usage") == [USED]


def test_a_streamed_answer_that_names_no_model_keeps_its_tokens(serve_pii: ServePii) -> None:
    unnamed = event("message_start", message={"usage": {**USAGE, "output_tokens": 1}})
    with answering(unnamed, *STREAM[1:]) as upstream, serve_pii(upstream) as pii:
        sent(pii, stream=True)
        [used] = entries(pii, "usage")

    assert used == {name: value for name, value in USED.items() if name != "model"}


class _LosingUsage(InMemoryRunLogStore):
    """Stores everything but what a call used."""

    async def append(self, run_id: str, lines: Sequence[Line], **options: Any) -> list[bool]:
        if any('"usage"' in line.text for line in lines):
            raise ConnectionError("out of memory")
        return await super().append(run_id, lines, **options)


@STREAMED
def test_a_call_whose_usage_cannot_be_stored_stays_open(stream: bool, serve_pii: ServePii) -> None:
    """So the sandbox service writes a gap when the run ends, and the cost is incomplete."""
    answer = STREAM if stream else [json.dumps(MESSAGE).encode()]
    with answering(*answer) as upstream, serve_pii(upstream, run_log=_LosingUsage()) as pii:
        with contextlib.suppress(httpx.HTTPError):
            sent(pii, stream=stream)
        page = read(pii)

    assert "usage" not in [e["type"] for e in page["entries"]]
    assert page["open_calls"] == 1


def test_a_call_that_the_agent_hangs_up_on_says_what_it_had_used(serve_pii: ServePii) -> None:
    """So it is when a run is stopped or killed while the model answers."""
    body: dict[str, Any] = {"model": MODEL, "max_tokens": 9, "stream": True, "messages": []}
    with answering(*STREAM[:3], hangs=True) as upstream, serve_pii(upstream) as pii:
        with httpx.stream(
            "POST", f"{pii}/v1/messages", json=body, headers=forwarder_headers(RUN), timeout=30
        ) as answer:
            assert any("message_start" in line for line in answer.iter_lines())
        assert wait_until(lambda: read(pii)["open_calls"] == 0)
        used = entries(pii, "usage")

    assert used == [{**USED, "output_tokens": 1, "complete": False}]


def test_an_answer_that_breaks_off_is_no_complete_usage(serve_pii: ServePii) -> None:
    broken = event("error", error={"type": "overloaded_error", "message": "Overloaded"})
    with answering(*STREAM[:3], broken) as upstream, serve_pii(upstream) as pii:
        sent(pii, stream=True)
        assert entries(pii, "usage") == [{**USED, "output_tokens": 1, "complete": False}]


@pytest.mark.parametrize("answer", [b"<html>", json.dumps({**MESSAGE, "usage": None}).encode()])
def test_an_answer_without_its_usage_is_not_taken_for_a_free_one(
    answer: bytes, serve_pii: ServePii
) -> None:
    with answering(answer) as upstream, serve_pii(upstream) as pii:
        sent(pii, stream=False)
        [used] = entries(pii, "usage")

    assert used["complete"] is False
    assert (used["input_tokens"], used["output_tokens"]) == (0, 0)


def test_a_call_whose_answer_is_lost_on_the_way_is_not_taken_for_a_free_one(
    serve_pii: ServePii,
) -> None:
    async def dying(scope: Any, receive: Any, send: Any) -> None:
        """Announces more than it sends, so that the answer breaks off."""
        headers = [(b"content-type", b"application/json"), (b"content-length", b"999")]
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        await send({"type": "http.response.body", "body": b"{"})

    with serve_asgi(dying) as upstream, serve_pii(upstream) as pii:
        assert sent(pii, stream=False).status_code == 502
        [used] = entries(pii, "usage")

    assert used["complete"] is False
    assert "model" not in used


def test_a_call_that_the_model_never_worked_on_used_nothing(serve_pii: ServePii) -> None:
    error = json.dumps({"type": "error", "error": {"type": "overloaded_error", "message": "x"}})
    with answering(error.encode(), status=529) as upstream, serve_pii(upstream) as pii:
        assert sent(pii, stream=False).status_code == 529
        refused = Agent(pii)
        refused.messages = [{"role": "user", "content": [{"type": "image", "source": {}}]}]
        assert refused.send().status_code == 400
        assert entries(pii, "usage") == []
    with serve_pii("http://127.0.0.1:9") as pii:
        assert sent(pii, stream=False).status_code == 502
        assert entries(pii, "usage") == []


@STREAMED
def test_a_call_whose_answer_the_full_log_refuses_says_what_it_used(
    stream: bool, serve_pii: ServePii, monkeypatch: pytest.MonkeyPatch
) -> None:
    long = "x" * 600_000  # more than a call reserves for its answer
    whole = {**MESSAGE, "content": [text(long)]}
    piece = event("content_block_delta", index=0, delta={"type": "text_delta", "text": long})
    answer = [*STREAM[:2], piece, *STREAM[3:]] if stream else [json.dumps(whole).encode()]
    with answering(*answer) as upstream, serve_pii(upstream) as pii:
        monkeypatch.setattr(run_log_store, "MAX_PENDING_BYTES", 560_000)
        sent(pii, stream=stream)
        logged = entries(pii)
        still_open = read(pii)["open_calls"]

    assert logged[-1]["type"] == "usage"
    assert (logged[-1]["input_tokens"], logged[-1]["cache_read_tokens"]) == (12, 3000)
    assert still_open == 0
    assert "model_error" in [e["type"] for e in logged]
