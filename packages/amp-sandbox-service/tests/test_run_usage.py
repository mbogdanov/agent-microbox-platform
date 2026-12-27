"""What a run used and what that cost, read through the run interface
(``docs/run-interface.md``, Usage)."""

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from amp_sandbox_service.app import create_app
from amp_sandbox_service.run_log import Entry, Page
from amp_sandbox_service.storage import InMemoryObjectStore
from starlette.testclient import TestClient

from .conftest import AGENTS_TOML
from .test_factory_state import Box, FullStore, Held, Microbox, Unreachable, ended, mount, started
from .test_run_interface import code, names, table

HAIKU, OPUS = "claude-haiku-5-5", "claude-opus-5-6"
#: The day of the prices that the expected costs below are computed with.
PRICES_OF = "2026-12-27"


def used(model: str | None, tokens: tuple[int, int, int, int, int], **fields: Any) -> Entry:
    """The entry of a call: its input, output, cache write (all, and for one hour) and cache read
    tokens."""
    names = ("input", "output", "cache_write", "cache_write_1h", "cache_read")
    counts = {f"{name}_tokens": count for name, count in zip(names, tokens, strict=True)}
    named = {} if model is None else {"model": model}
    entry = {"ts": "2026-12-27T00:00:00Z", "type": "usage", "model_call": 1, "complete": True}
    return {**entry, **counts, **named, **fields}


def row(model: str | None, tokens: tuple[int, int, int, int, int], cost: Any) -> dict[str, Any]:
    entry = used(model, tokens)
    counts = {name: value for name, value in entry.items() if name.endswith("_tokens")}
    return {"model": model, **counts, "cost_usd": cost}


GAP: Entry = {"ts": "2026-12-27T00:00:00Z", "type": "gap", "source": "model_traffic", "text": "?"}


class Calls:
    """A model path with these entries for every run."""

    def __init__(self, *entries: Entry) -> None:
        self.entries = entries

    def read(self, run_id: str, stream: str | None, after: int) -> Page:
        return Page("s", after, self.entries[after:], 0, "ended")

    def forget(self, run_id: str) -> None:
        pass


Usage = Callable[..., dict[str, Any]]


@pytest.fixture
def client_with(tmp_path: Path) -> Callable[..., TestClient]:
    def make(source: Any, upstream: str | None = "anthropic", **options: Any) -> TestClient:
        agents_file = tmp_path / "agents.toml"
        agents_file.write_text(AGENTS_TOML)
        app = create_app(
            agents_file=agents_file,
            store=options.pop("store", None) or InMemoryObjectStore(),
            backend=options.pop("backend", None) or Microbox(Box(), **options),
            run_log=source,
            upstream_dir=None if upstream is None else mount(tmp_path / "upstream", name=upstream),
        )
        return TestClient(app, base_url="http://127.0.0.1")

    return make


@pytest.fixture
def usage_of(client_with: Callable[..., TestClient], body: dict[str, object]) -> Usage:
    """``usage_of(entry, ...)``: what a run reports whose model calls left these entries."""

    def run(*entries: Entry, source: Any = None, task: str = "true", **options: Any) -> Any:
        with client_with(source or Calls(*entries), **options) as client:
            return ended(client, started(client, {**body, "task": task}))["usage"]

    return run


@pytest.fixture
def body(workspace: tuple[str, str]) -> dict[str, object]:
    repository, commit = workspace
    return {
        "agent": "claude-code",
        "workspace_repository": repository,
        "base_commit": commit,
        "task": "true",
    }


def test_a_run_reports_its_tokens_per_model_and_what_they_cost(usage_of: Usage) -> None:
    usage = usage_of(
        used(OPUS, (1_000, 2_000, 3_000, 1_000, 100_000)),
        used(HAIKU, (10_000, 1_000, 0, 0, 0)),
        used(OPUS, (500, 100, 0, 0, 0)),
    )

    # Opus 5.6: $4 and $20 per million, a cache write at 1.25 times (one hour: 2 times) and a
    # read at 0.05 times the input price. First call: 0.004 + 0.04 + 0.01 + 0.008 + 0.02.
    # Second: 0.002 + 0.002. Haiku 5.5: 0.001 + 0.0005.
    assert usage == {
        "models": [
            row(HAIKU, (10_000, 1_000, 0, 0, 0), 0.0015),
            row(OPUS, (1_500, 2_100, 3_000, 1_000, 100_000), 0.086),
        ],
        "cost_usd": 0.0875,
        "free_of_charge": False,
        "prices_of": PRICES_OF,
        "incomplete": None,
    }


def test_the_long_context_price_goes_by_the_call_not_by_the_run(usage_of: Usage) -> None:
    short = used(HAIKU, (60_000, 0, 0, 0, 0))
    assert usage_of(short, short)["cost_usd"] == 0.012
    # The same tokens in one call are above 100,000, where Haiku 5.5 costs five times as much.
    assert usage_of(used(HAIKU, (120_000, 0, 0, 0, 0)))["cost_usd"] == 0.06


@pytest.mark.parametrize("model", ["claude-opus-9", None], ids=["not-in-the-table", "not-named"])
def test_a_model_without_a_known_price_has_tokens_and_no_cost(
    model: str | None, usage_of: Usage
) -> None:
    usage = usage_of(used(model, (1_000, 1, 0, 0, 0)), used(HAIKU, (10_000, 0, 0, 0, 0)))

    assert sorted(usage["models"], key=str) == sorted(
        [row(HAIKU, (10_000, 0, 0, 0, 0), 0.001), row(model, (1_000, 1, 0, 0, 0), None)], key=str
    )
    assert (usage["cost_usd"], usage["free_of_charge"]) == (None, False)


@pytest.mark.parametrize("upstream", ["mock", "ollama"])
@pytest.mark.parametrize("model", [HAIKU, "llama3.2:3b"])
def test_a_run_on_a_model_that_charges_nothing_says_so(
    upstream: str, model: str, usage_of: Usage
) -> None:
    """The mock model answers with the name it is asked for, so the name does not tell."""
    usage = usage_of(used(model, (10, 20, 0, 0, 0)), upstream=upstream)

    assert usage["models"] == [row(model, (10, 20, 0, 0, 0), 0)]
    assert (usage["cost_usd"], usage["free_of_charge"]) == (0, True)


@pytest.mark.parametrize("upstream", [None, "something-new"])
def test_the_cost_is_unknown_when_it_is_unknown_who_answered(
    upstream: str | None, usage_of: Usage
) -> None:
    usage = usage_of(used(HAIKU, (10, 20, 0, 0, 0)), upstream=upstream)

    assert usage["models"] == [row(HAIKU, (10, 20, 0, 0, 0), None)]
    assert (usage["cost_usd"], usage["free_of_charge"]) == (None, None)


def test_a_switch_to_real_claude_during_the_run_does_not_leave_it_free_of_charge(
    client_with: Callable[..., TestClient], body: dict[str, object], tmp_path: Path
) -> None:
    backend = Held()
    source = Calls(used(HAIKU, (10, 20, 0, 0, 0)))
    with client_with(source, upstream="mock", backend=backend) as client:
        run_id = started(client, body)
        assert backend.reached.wait(30)
        assert client.get(f"/v1/runs/{run_id}").json()["usage"] is None, "not before its end"
        mount(tmp_path / "upstream", name="anthropic")
        backend.go.set()
        usage = ended(client, run_id)["usage"]

    assert (usage["cost_usd"], usage["free_of_charge"]) == (None, None)


def test_a_run_without_a_model_call_cost_nothing(usage_of: Usage) -> None:
    usage = usage_of()

    assert (usage["models"], usage["cost_usd"], usage["incomplete"]) == ([], 0, None)


@pytest.mark.parametrize(
    ("task", "end"),
    [("exit 3", None), ("sleep 30", "stop"), ("sleep 30", "kill"), ("sleep 30", "limit")],
    ids=["failed", "stopped", "killed", "limit-reached"],
)
def test_a_run_that_did_not_succeed_reports_what_it_had_used(
    task: str,
    end: str | None,
    client_with: Callable[..., TestClient],
    body: dict[str, object],
) -> None:
    source = Calls(used(HAIKU, (10_000, 0, 0, 0, 0)))
    limit = {"wall_clock_limit_s": 1} if end == "limit" else {}
    with client_with(source, **limit) as client:
        run_id = started(client, {**body, "task": task})
        if end in ("stop", "kill"):
            deadline = time.monotonic() + 30
            while not client.get(f"/v1/runs/{run_id}/log").text:
                assert time.monotonic() < deadline
                time.sleep(0.02)
            client.post(f"/v1/runs/{run_id}/stop" if end == "stop" else "/v1/kill")
        run = ended(client, run_id)

    expected = {None: "agent_failed", "stop": "stopped", "kill": "killed", "limit": "limit_reached"}
    assert run["status"] == expected[end]
    assert run["usage"]["models"] == [row(HAIKU, (10_000, 0, 0, 0, 0), 0.001)]
    assert (run["usage"]["cost_usd"], run["usage"]["incomplete"]) == (0.001, None)


def test_a_run_that_is_stopped_before_its_turn_used_nothing(
    client_with: Callable[..., TestClient], body: dict[str, object]
) -> None:
    backend = Held()
    with client_with(Calls(used(HAIKU, (10, 0, 0, 0, 0))), backend=backend) as client:
        # As many as the service runs at once, and one more.
        first, second, waiting = (started(client, body) for _ in range(3))
        client.post(f"/v1/runs/{waiting}/stop")
        usage = client.get(f"/v1/runs/{waiting}").json()["usage"]
        backend.go.set()
        ended(client, first)
        ended(client, second)

    assert (usage["models"], usage["cost_usd"], usage["incomplete"]) == ([], 0, None)


@pytest.mark.parametrize(
    "missing",
    [GAP, used(HAIKU, (0, 0, 0, 0, 0), complete=False)],
    ids=["gap", "answer-cut-off"],
)
def test_a_cost_that_can_lack_something_says_so(missing: Entry, usage_of: Usage) -> None:
    usage = usage_of(used(HAIKU, (10_000, 0, 0, 0, 0)), missing)

    assert usage["cost_usd"] == 0.001
    assert usage["incomplete"]


@pytest.mark.parametrize(
    "options",
    [
        {"source": Unreachable()},
        {"source": Calls(used(HAIKU, (10_000, 0, 0, 0, 0))), "store": FullStore()},
        {"source": Calls(used(None, (0, 0, 0, 0, 0), complete=False))},
    ],
    ids=["unreachable", "not-stored", "nothing-reported"],
)
def test_a_run_of_which_no_usage_is_known_does_not_say_that_it_cost_nothing(
    options: dict[str, Any], usage_of: Usage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("amp_sandbox_service.run_log.DRAIN_S", 0.2)
    usage = usage_of(**options)

    assert (usage["models"], usage["cost_usd"]) == ([], None)
    assert usage["incomplete"]


def test_a_gap_in_the_process_starts_takes_nothing_from_the_cost(usage_of: Usage) -> None:
    gap = {**GAP, "source": "process_starts"}
    assert usage_of(used(HAIKU, (10_000, 0, 0, 0, 0)), gap)["incomplete"] is None


def test_every_field_is_documented(usage_of: Usage) -> None:
    usage = usage_of(used(HAIKU, (1, 0, 0, 0, 0)))

    rows = {code(row["In `usage`"]): names(row["Meaning"]) for row in table("Usage")}
    assert set(usage) == set(rows)
    [model] = usage["models"]
    assert set(model) == set(rows["models"])
