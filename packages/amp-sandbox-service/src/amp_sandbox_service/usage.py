"""What a run used and what that cost (``docs/run-interface.md``, Usage).

The tokens come from the run log's ``usage`` entries, which the PII service takes from the
model's answers, not from the agent. Each call is priced by itself with AMP's price table
(:mod:`amp_common.prices`), because a long prompt can have a higher price. Whether the model
costs anything at all is not in its answers: the mock model answers with the name of the model
it was asked for. That comes from the key proxy's upstream.

A cost that is not known is None, never 0, and a sum that can lack something says so.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field

from amp_common.prices import PRICES_OF, price_of

#: The key proxy's upstreams, by whether they charge nothing. One that is not here is unknown.
_FREE_OF_CHARGE = {"mock": True, "ollama": True, "anthropic": False}
_TOKENS = (
    "input_tokens",
    "output_tokens",
    "cache_write_tokens",
    "cache_write_1h_tokens",
    "cache_read_tokens",
)
#: To this many digits: a cost is a sum of floats.
_DIGITS = 10

GAPS = "the run's model traffic was not recorded completely: see the gaps in its log"
CUT_OFF = "an answer of the model ended early or did not say all that it used"
NOT_STORED = "the run's model traffic was not collected whole"


@dataclass
class _Model:
    tokens: dict[str, int] = field(default_factory=lambda: dict.fromkeys(_TOKENS, 0))
    #: At list prices; None: the model has none.
    cost_usd: float | None = 0.0


class Usage:
    """The tally of one run's calls."""

    def __init__(self) -> None:
        self._models: dict[str | None, _Model] = {}
        self._incomplete: str | None = None

    def add(self, entry: Mapping[str, object]) -> None:
        """Take in a ``usage`` entry of the run log."""
        if entry.get("complete") is not True:
            self.lacks(CUT_OFF)
        tokens = {name: _count(entry.get(name)) for name in _TOKENS}
        named = entry.get("model")
        name = named if isinstance(named, str) else None
        if name is None and not any(tokens.values()):
            return
        model = self._models.setdefault(name, _Model())
        for kind, count in tokens.items():
            model.tokens[kind] += count
        cost = _cost(name, tokens)
        model.cost_usd = None if cost is None or model.cost_usd is None else model.cost_usd + cost

    def lacks(self, reason: str) -> None:
        """Say that the run can have used more than this."""
        self._incomplete = self._incomplete or reason

    def report(self, upstream: str | None) -> dict[str, object]:
        """The run's ``usage``; ``upstream``: the key proxy's for the whole run, if known."""
        free = None if upstream is None else _FREE_OF_CHARGE.get(upstream)

        def charged(cost: float | None) -> float | None:
            if free:
                return 0.0
            return None if free is None or cost is None else round(cost, _DIGITS)

        # A model that is not named comes last.
        models = sorted(self._models.items(), key=lambda item: (item[0] is None, item[0] or ""))
        costs = [model.cost_usd for _, model in models]
        known = [cost for cost in costs if cost is not None]
        if models:
            total = charged(sum(known) if len(known) == len(costs) else None)
        else:
            # Nothing was used, whoever would have answered, unless that is not known.
            total = 0.0 if free or self._incomplete is None else None
        return {
            "models": [
                {"model": name, **model.tokens, "cost_usd": charged(model.cost_usd)}
                for name, model in models
            ],
            "cost_usd": total,
            "free_of_charge": free,
            "prices_of": PRICES_OF,
            "incomplete": self._incomplete,
        }


def _count(value: object) -> int:
    return value if type(value) is int and value > 0 else 0


def _cost(model: str | None, tokens: Mapping[str, int]) -> float | None:
    price = None if model is None else price_of(model)
    if price is None:
        return None
    one_hour = min(tokens["cache_write_1h_tokens"], tokens["cache_write_tokens"])
    return price.cost(
        tokens["input_tokens"],
        tokens["output_tokens"],
        cache_write_tokens=tokens["cache_write_tokens"] - one_hour,
        cache_write_1h_tokens=one_hour,
        cache_read_tokens=tokens["cache_read_tokens"],
    )
