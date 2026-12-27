"""One session's large request does not hold up the others.

The service, the callers and the clock share this process, so the times are compared with
bounds that are far from both what they are and what they were when the others had to wait.
"""

import asyncio
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
import pytest
from amp_pii_service.app import PII_DETECTIONS_HEADER, session_key
from amp_pii_service.detection import WINDOW
from amp_pii_service.mapping import InMemoryMappingStore
from amp_pii_service.testing import FORWARDER, Recorder, ServePii, forwarder_headers


def ask(url: str, run_id: str, text: str) -> httpx.Response:
    body: dict[str, Any] = {
        "model": "claude-haiku-5-5",
        "max_tokens": 16,
        "messages": [{"role": "user", "content": text}],
    }
    return httpx.post(
        f"{url}/v1/messages", headers=forwarder_headers(run_id), json=body, timeout=120
    )


def times_while(large: Callable[[], httpx.Response], small: Callable[[], object]) -> list[float]:
    """How long each call of ``small`` took, made one after the other while ``large`` runs;
    then how long ``large`` took."""
    times: list[float] = []
    with ThreadPoolExecutor(max_workers=1) as pool:
        began = time.monotonic()
        running = pool.submit(large)
        time.sleep(0.2)  # until it is under way
        while not running.done():
            start = time.monotonic()
            small()
            times.append(time.monotonic() - start)
        assert running.result().status_code == 200
        return [*times, time.monotonic() - began]


def test_another_session_is_answered_while_a_large_request_is_scanned(
    serve_pii: ServePii, echo_upstream: tuple[str, Recorder]
) -> None:
    upstream, received = echo_upstream
    addresses = [f"person{i}@example{i % 97}.com" for i in range(3000)]
    text = "\n".join(f"Contact {address} for the order." for address in addresses)
    with serve_pii(upstream) as pii:
        *others, large = times_while(
            lambda: ask(pii, "run-large", text), lambda: ask(pii, "run-small", "Say hello.")
        )

    assert max(others) < large / 3
    seen = received.text()
    assert not [address for address in addresses if address in seen]


def test_another_session_is_answered_while_a_long_run_of_punctuation_is_scanned(
    serve_pii: ServePii, echo_upstream: tuple[str, Recorder]
) -> None:
    upstream, _ = echo_upstream
    with serve_pii(upstream) as pii:
        *others, large = times_while(
            lambda: ask(pii, "run-large", "=" * 100_000),
            lambda: ask(pii, "run-small", "Say hello."),
        )

    assert max(others) < large / 3


@pytest.mark.parametrize("run", ["=" * 600, '{"a":[1,"b"]},' * 40, "x" * 600])
def test_values_in_and_around_a_long_run_without_spaces_are_replaced(
    run: str, serve_pii: ServePii, echo_upstream: tuple[str, Recorder]
) -> None:
    upstream, received = echo_upstream
    text = (
        f"My colleague Erika Mustermann wrote {run},erika@example.com,{run} yesterday. "
        "Please tell Jonas Weber about it."
    )
    with serve_pii(upstream) as pii:
        answer = ask(pii, "run-long", text)

    assert answer.json()["content"][0]["text"] == f"You said: {text}"
    seen = received.text()
    values = ("Erika Mustermann", "Jonas Weber", "erika@example.com")
    assert not [value for value in values if value in seen]


def test_a_name_right_after_a_long_run_is_replaced(
    serve_pii: ServePii, echo_upstream: tuple[str, Recorder]
) -> None:
    # The run ends within the name, so the space in the name follows the last piece of the run.
    upstream, received = echo_upstream
    with serve_pii(upstream) as pii:
        ask(pii, "run-glued", f"{'-' * 600}Anna Becker came today.")

    seen = received.text()
    assert not [name for name in ("Anna", "Becker") if name in seen]


def test_replacing_the_values_a_session_knows_does_not_block_the_event_loop(
    serve_pii: ServePii, echo_upstream: tuple[str, Recorder]
) -> None:
    upstream, _ = echo_upstream
    known = {f"person{i}@example{i % 97}.com": "EMAIL_ADDRESS" for i in range(8000)}
    store = InMemoryMappingStore(ttl_seconds=3600)
    asyncio.run(store.pseudonymize(session_key(FORWARDER, "run-large"), known))
    text = "The build is done and nothing failed. " * 1500
    with serve_pii(upstream, store=store) as pii:
        # Not served, so the answer needs the event loop and nothing else.
        *others, _ = times_while(
            lambda: ask(pii, "run-large", text), lambda: httpx.get(f"{pii}/", timeout=120)
        )

    assert max(others) < 1


def test_a_value_where_a_long_text_is_cut_is_replaced(
    serve_pii: ServePii, echo_upstream: tuple[str, Recorder]
) -> None:
    upstream, received = echo_upstream
    text = ""
    values: list[str] = []
    for part in range(1, 13):
        # Each lies across the end of a part, or begins or ends there.
        value = f"erika{part}.mustermann{part}@example.com"
        start = part * WINDOW - (part - 1) * len(value) // 11
        text += "word " * WINDOW
        text = f"{text[: start - 1]} {value} "
        values.append(value)
    with serve_pii(upstream) as pii:
        answer = ask(pii, "run-long", text)

    assert answer.json()["content"][0]["text"] == f"You said: {text}"
    seen = received.text()
    assert not [value for value in values if value in seen or value.split("@")[0] in seen]
    assert answer.headers[PII_DETECTIONS_HEADER] == str(len(values))
