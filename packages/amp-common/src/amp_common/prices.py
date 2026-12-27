"""What a Claude model call costs: AMP's one price table.

Anthropic's list prices in US dollars per million tokens, as of :data:`PRICES_OF`, from
:data:`PRICES_SOURCE`. A price change there needs a change here, and of the date. The cost of
a run (``docs/run-interface.md``, Usage) and the evals' cost ceilings are computed with it.
What it leaves out is in ``docs/limits.md``, Cost of a run.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass

#: The day on which the prices below were read from their source.
PRICES_OF = "2026-12-27"
PRICES_SOURCE = "https://platform.claude.com/docs/en/about-claude/pricing"

#: A cache write costs this many times the input price: for five minutes, and for one hour.
_CACHE_WRITE_FACTOR = 1.25
_CACHE_WRITE_1H_FACTOR = 2.0
_PER = 1_000_000
#: A model can answer with the date of its snapshot behind its name.
_SNAPSHOT = re.compile(r"-20\d{6}\Z")


@dataclass(frozen=True)
class LongContext:
    """A higher rate for prompts above ``above_input_tokens``."""

    above_input_tokens: int
    input_usd_per_mtok: float
    output_usd_per_mtok: float


@dataclass(frozen=True)
class Price:
    """USD per million input and output tokens."""

    input_usd_per_mtok: float
    output_usd_per_mtok: float
    long_context: LongContext | None = None
    #: A token read from the cache costs this part of an input token.
    cache_read_factor: float = 0.1

    def cost(
        self,
        input_tokens: int,
        output_tokens: int,
        *,
        cache_write_tokens: int = 0,
        cache_write_1h_tokens: int = 0,
        cache_read_tokens: int = 0,
    ) -> float:
        """What one call costs. ``cache_write_tokens`` are those written for five minutes. The
        four kinds of input do not overlap; together they are the prompt."""
        prompt = input_tokens + cache_write_tokens + cache_write_1h_tokens + cache_read_tokens
        rate_in, rate_out = self.input_usd_per_mtok, self.output_usd_per_mtok
        long = self.long_context
        if long is not None and prompt > long.above_input_tokens:
            rate_in, rate_out = long.input_usd_per_mtok, long.output_usd_per_mtok
        as_input = (
            input_tokens
            + cache_write_tokens * _CACHE_WRITE_FACTOR
            + cache_write_1h_tokens * _CACHE_WRITE_1H_FACTOR
            + cache_read_tokens * self.cache_read_factor
        )
        return (as_input * rate_in + output_tokens * rate_out) / _PER


PRICES: Mapping[str, Price] = {
    "claude-fable-5-2": Price(8.00, 40.00, cache_read_factor=0.025),
    "claude-mythos-5-2": Price(8.00, 40.00, cache_read_factor=0.025),
    "claude-fable-5-1": Price(10.00, 50.00, cache_read_factor=0.025),
    "claude-mythos-5-1": Price(10.00, 50.00, cache_read_factor=0.025),
    "claude-fable-5": Price(10.00, 50.00),
    "claude-mythos-5": Price(10.00, 50.00),
    "claude-opus-5-6": Price(4.00, 20.00, cache_read_factor=0.05),
    "claude-opus-5-5": Price(4.00, 20.00, cache_read_factor=0.05),
    "claude-opus-5": Price(5.00, 25.00),
    "claude-opus-4-8": Price(5.00, 25.00),
    "claude-opus-4-7": Price(5.00, 25.00),
    "claude-opus-4-6": Price(5.00, 25.00),
    "claude-opus-4-5": Price(5.00, 25.00),
    "claude-sonnet-5-6": Price(2.00, 10.00, cache_read_factor=0.05),
    "claude-sonnet-5-5": Price(2.00, 10.00, cache_read_factor=0.05),
    "claude-sonnet-5": Price(2.00, 10.00),
    "claude-sonnet-4-6": Price(3.00, 15.00),
    "claude-haiku-5-5": Price(0.10, 0.50, LongContext(100_000, 0.50, 2.50)),
    "claude-haiku-4-5": Price(1.00, 5.00),
}


def price_of(model: str) -> Price | None:
    """The price of the model that an answer names; None: the table does not have it."""
    return PRICES.get(model) or PRICES.get(_SNAPSHOT.sub("", model))
