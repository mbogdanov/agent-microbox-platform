"""The price table: what a model call costs at Anthropic's list prices."""

import datetime as dt
import re
from pathlib import Path

import pytest
from amp_common.prices import PRICES, PRICES_OF, price_of

MILLION = 1_000_000
_DEMO = Path(__file__).parents[3] / "workers/sandbox/src/demo/cost.ts"


def cost(model: str, **tokens: int) -> float:
    price = price_of(model)
    assert price is not None
    return price.cost(**{"input_tokens": 0, "output_tokens": 0, **tokens})


def test_each_kind_of_token_has_the_published_price() -> None:
    # The worked columns of the pricing page for Claude Opus 5.6 and Claude Haiku 4.5.
    assert cost("claude-opus-5-6", input_tokens=MILLION) == pytest.approx(4.00)
    assert cost("claude-opus-5-6", output_tokens=MILLION) == pytest.approx(20.00)
    assert cost("claude-opus-5-6", cache_write_tokens=MILLION) == pytest.approx(5.00)
    assert cost("claude-opus-5-6", cache_write_1h_tokens=MILLION) == pytest.approx(8.00)
    assert cost("claude-opus-5-6", cache_read_tokens=MILLION) == pytest.approx(0.20)
    assert cost("claude-haiku-4-5", cache_read_tokens=MILLION) == pytest.approx(0.10)
    assert cost("claude-fable-5-2", cache_read_tokens=MILLION) == pytest.approx(0.20)


def test_the_whole_prompt_decides_about_the_long_context_price() -> None:
    """Claude Haiku 5.5: also what a call reads from the cache or writes to it."""
    short = {"input_tokens": 1_000, "cache_read_tokens": 90_000, "cache_write_tokens": 9_000}
    # 0.1 * (1000 + 0.1 * 90000 + 1.25 * 9000) / 1e6 = 0.002125, and five times that above.
    assert cost("claude-haiku-5-5", **short) == pytest.approx(0.002125)
    long = {**short, "input_tokens": 1_001}
    assert cost("claude-haiku-5-5", **long) == pytest.approx(0.0106255)
    assert cost("claude-haiku-5-5", output_tokens=200_000) == pytest.approx(0.1)


def test_a_model_is_found_by_its_name_with_and_without_its_date() -> None:
    assert price_of("claude-haiku-4-5-20251001") == PRICES["claude-haiku-4-5"]
    assert price_of("claude-sonnet-5-6") == PRICES["claude-sonnet-5-6"]


@pytest.mark.parametrize(
    "model", ["claude-opus-9", "claude-opus-5-6-fast", "claude-opus-5-6-1", "", "llama3.2:3b"]
)
def test_a_model_that_is_not_in_the_table_has_no_price(model: str) -> None:
    assert price_of(model) is None


def test_the_table_has_a_date() -> None:
    assert dt.date.fromisoformat(PRICES_OF) >= dt.date(2026, 12, 27)


def test_the_live_demos_prices_are_those_of_the_table() -> None:
    """The Worker is TypeScript and has its own copy for its one model."""
    source = _DEMO.read_text(encoding="utf-8")
    haiku = PRICES["claude-haiku-5-5"]
    assert haiku.long_context is not None

    def pair(name: str) -> tuple[float, ...]:
        found = re.search(rf"{name}: Prices = {{ input: ([\d.]+), output: ([\d.]+) }}", source)
        assert found is not None
        return tuple(map(float, found.groups()))

    assert pair("STANDARD") == (haiku.input_usd_per_mtok, haiku.output_usd_per_mtok)
    assert pair("LONG_CONTEXT") == (
        haiku.long_context.input_usd_per_mtok,
        haiku.long_context.output_usd_per_mtok,
    )
