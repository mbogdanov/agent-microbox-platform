"""What `amp run` and `amp follow` say about a run's tokens and cost, on answers of the run
interface (`docs/run-interface.md`, Usage)."""

import io
import json
from typing import Any

import pytest
from amp_cli.main import main
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.testclient import TestClient

RUN_ID = "20261227T100000Z-0123456789abcdef"
TOKENS = {
    "input_tokens": 12_000,
    "output_tokens": 340,
    "cache_write_tokens": 5_600,
    "cache_write_1h_tokens": 0,
    "cache_read_tokens": 7_800,
}
SHOWN = "12,000 input, 340 output, 5,600 cache write, 7,800 cache read"
OPUS = {"model": "claude-opus-5-6", **TOKENS, "cost_usd": 0.08436}
USAGE = {
    "models": [OPUS],
    "cost_usd": 0.08436,
    "free_of_charge": False,
    "prices_of": "2026-12-27",
    "incomplete": None,
}
AT = "at the list prices of 2026-12-27"


def said(command: list[str], run: dict[str, Any], *log: dict[str, Any]) -> tuple[str, str]:
    """What the command prints for this ended run, on stdout and on stderr."""
    ended: dict[str, Any] = {
        **{"run_id": RUN_ID, "status": "succeeded", "exit_code": 0, "error": None, "checks": []},
        **run,
    }
    lines = "".join(json.dumps(entry) + "\n" for entry in log)

    async def read_log(request: Request) -> Response:
        return Response(lines if request.query_params.get("from") == "1" else "")

    async def answer(request: Request) -> Response:
        if request.method == "POST":
            return JSONResponse({"run_id": RUN_ID, "status": "running"}, 202)
        if request.url.path.endswith("/upstream"):
            return JSONResponse({"name": "mock", "leaving": None})
        return JSONResponse(ended)

    app = Starlette(
        routes=[
            Route(f"/v1/runs/{RUN_ID}/log", read_log),
            Route("/{path:path}", answer, methods=["GET", "POST"]),
        ]
    )
    out, err = io.StringIO(), io.StringIO()
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert main(command, client=client, out=out, err=err) == 0, err.getvalue()
    return out.getvalue(), err.getvalue()


FOLLOW = ["follow", RUN_ID]
RUN = [
    *("run", "--agent", "scripted", "--workspace", "/repository", "--base", "1" * 40),
    *("--task", "true"),
]


@pytest.mark.parametrize("command", [RUN, FOLLOW], ids=["run", "follow"])
def test_an_ended_run_is_shown_with_its_tokens_per_model_and_its_cost(command: list[str]) -> None:
    haiku = {**OPUS, "model": "claude-haiku-5-5", "cost_usd": 0.0021}
    usage = {**USAGE, "models": [haiku, OPUS], "cost_usd": 0.08646}
    _, err = said(command, {"usage": usage})

    assert err.splitlines()[-3:] == [
        f"amp: tokens of claude-haiku-5-5: {SHOWN} ($0.0021)",
        f"amp: tokens of claude-opus-5-6: {SHOWN} ($0.0844)",
        f"amp: cost: $0.0865 {AT}",
    ]


@pytest.mark.parametrize(
    ("change", "last"),
    [
        ({"cost_usd": 0.00002}, f"amp: cost: less than $0.0001 {AT}"),
        ({"cost_usd": 0, "free_of_charge": True}, "amp: cost: free of charge"),
        (
            {"models": [{**OPUS, "model": "claude-opus-9", "cost_usd": None}], "cost_usd": None},
            "amp: cost: unknown, there is no price for claude-opus-9",
        ),
        (
            {"models": [{**OPUS, "model": None, "cost_usd": None}], "cost_usd": None},
            "amp: cost: unknown, there is no price for a model that was not named",
        ),
        (
            {
                "models": [{**OPUS, "cost_usd": None}],
                "cost_usd": None,
                "free_of_charge": None,
            },
            "amp: cost: unknown, because it is not known which model upstream answered",
        ),
        ({"incomplete": "a gap"}, f"amp: cost: at least $0.0844 {AT}: a gap"),
        (
            {"incomplete": "a gap", "cost_usd": 0, "free_of_charge": True},
            "amp: cost: free of charge; the tokens can be more: a gap",
        ),
        (
            {
                "models": [{**OPUS, "model": "claude-opus-9", "cost_usd": None}],
                "cost_usd": None,
                "incomplete": "a gap",
            },
            "amp: cost: unknown, there is no price for claude-opus-9;"
            " the tokens can be more: a gap",
        ),
        ({"models": [], "cost_usd": 0}, "amp: cost: none, the run made no model call"),
        (
            {"models": [], "cost_usd": None, "incomplete": "a gap"},
            "amp: cost: unknown: a gap",
        ),
    ],
)
def test_a_cost_is_said_as_what_it_is(change: dict[str, Any], last: str) -> None:
    _, err = said(FOLLOW, {"usage": {**USAGE, **change}})

    assert err.splitlines()[-1] == last


def test_a_service_that_reports_no_usage_yet_is_no_error() -> None:
    _, err = said(FOLLOW, {})

    assert err == f"amp: run {RUN_ID}: succeeded\n"


def test_the_name_of_a_model_cannot_act_on_the_terminal() -> None:
    evil = {**OPUS, "model": "\x1b[2Jm\nok", "cost_usd": None}
    _, err = said(FOLLOW, {"usage": {**USAGE, "models": [evil], "cost_usd": None}})

    assert all(c.isprintable() or c == "\n" for c in err)
    assert len(err.splitlines()) == 3


def test_amp_follow_shows_what_each_call_used() -> None:
    entry = {"sequence": 1, "ts": "2026-12-27T10:00:00.000Z", "type": "usage", "model_call": 1}
    whole = {**entry, "model": "claude-opus-5-6", **TOKENS, "complete": True}
    cut = {**entry, "sequence": 2, **TOKENS, "complete": False}
    out, _ = said(FOLLOW, {}, whole, cut)

    assert out == (
        "    1  2026-12-27T10:00:00.000Z usage\n"
        f"       claude-opus-5-6: {SHOWN}\n"
        "    2  2026-12-27T10:00:00.000Z usage incomplete\n"
        f"       model not named: {SHOWN}\n"
    )
