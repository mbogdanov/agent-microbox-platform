"""The evidence of AMP's proof run on its own repository (docs/evidence/own-repository/, #64).

It comes from the maintainer's machine and not from CI, which ADR-0006 allows for this one run
under conditions. What a file can show of them is checked here; that the maintainer read every
file first, it cannot.
"""

import gzip
import json
import re
from pathlib import Path
from typing import Any, cast

import pytest
from amp_common.keys import ANTHROPIC_KEY_SHAPE

ROOT = Path(__file__).resolve().parents[3]
FOLDER = ROOT / "docs" / "evidence" / "own-repository"
RUN = "20261226T181149Z-7cfdf6867e665788"
#: What stands in the log where Claude Code's own prompt was.
LEFT_OUT = "[left out of the evidence:"


def _records(text: str) -> list[dict[str, Any]]:
    return [cast(dict[str, Any], json.loads(line)) for line in text.splitlines()]


@pytest.fixture(scope="module")
def log() -> list[dict[str, Any]]:
    return _records(gzip.decompress((FOLDER / "log.jsonl.gz").read_bytes()).decode("utf-8"))


@pytest.mark.parametrize(
    "path",
    [
        "README.md",
        "docs/evidence/README.md",
        "docs/evidence/own-repository/README.md",
        "docs/own-repository.md",
    ],
)
def test_whoever_shows_the_result_says_where_it_was_made(path: str) -> None:
    lines = (ROOT / path).read_text(encoding="utf-8").splitlines()
    shown = [line for line in lines if "maintainer's machine, not in CI" in line]
    assert shown, path
    for line in shown:
        assert "2026-12-26" in line
        assert "3119a86" in line
        assert "claude-sonnet-5-5" in line


def test_no_file_holds_a_key_the_unpacked_log_included() -> None:
    for file in FOLDER.iterdir():
        content = file.read_bytes()
        if file.suffix == ".gz":
            content = gzip.decompress(content)
        assert re.search(ANTHROPIC_KEY_SHAPE.encode(), content) is None, file.name


def test_the_log_is_whole_but_for_claude_codes_own_prompt(log: list[dict[str, Any]]) -> None:
    assert [record["sequence"] for record in log] == list(range(1, len(log) + 1))
    assert not [record for record in log if record["type"] == "gap"]
    assert sum(record["type"] == "process_start" for record in log) > 0
    marked = [record for record in log if str(record.get("text", "")).startswith(LEFT_OUT)]
    assert [(record["type"], record["sequence"]) for record in marked] == [
        ("system_prompt", 1015),
        ("system_prompt", 1016),
        ("system_prompt", 1020),
    ]
    budget = [
        record
        for record in log
        if record["type"] == "system_prompt" and "USD budget: $" in record["text"]
    ]
    assert len(budget) == 13


def test_the_compressed_log_carries_no_file_name_and_no_time() -> None:
    header = (FOLDER / "log.jsonl.gz").read_bytes()[:8]
    assert header == b"\x1f\x8b\x08\x00\x00\x00\x00\x00"


def test_every_file_is_of_the_same_run_and_its_checks_passed(log: list[dict[str, Any]]) -> None:
    checks = _records((FOLDER / "checks.jsonl").read_text(encoding="utf-8"))
    events = _records((FOLDER / "events.jsonl").read_text(encoding="utf-8"))
    summary = json.loads((FOLDER / "summary.json").read_text(encoding="utf-8"))
    state = json.loads((FOLDER / "factory-state.json").read_text(encoding="utf-8"))
    assert {record["run_id"] for record in (*checks, *events, summary, state, *log)} == {RUN}
    assert [check["result"] for check in checks] == ["passed"] * 7
    assert summary["status"] == "succeeded"
    assert state["state"]["models"]["value"] == ["claude-sonnet-5-5"]
    assert state["state"]["model_upstream"]["value"] == "anthropic"
