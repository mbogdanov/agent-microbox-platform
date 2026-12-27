"""The real-model eval's cost meter: spend from usage, and a hard ceiling per run.

Every model call of a run goes through one :class:`CostMeter`. Before a call goes out,
:meth:`CostMeter.reserve` adds the call's worst case to what the run has spent so far,
from the usage of the calls before it; if that would pass the ceiling, the call does not
go out and the run stops (:class:`CostCeilingReached`). After the call,
:meth:`CostMeter.charge` adds its cost from the usage the response reports.

The worst case of a call:

- **input**: twice the UTF-8 bytes of the request as JSON, plus 2048 tokens. A token is
  at least one byte of text, so the bytes bound the tokens; the factor two covers what
  the PII service adds (a pseudonym such as ``[[PERSON_k7m2qx]]`` is longer than most
  names), and the constant covers the tool-use system prompt the API adds.
- **output**: ``max_tokens``, which also bounds thinking.

So a run spends at most the ceiling, as long as the prices in :data:`PRICING` hold.
"""

import json
from collections.abc import Mapping
from typing import Any

from amp_common.prices import PRICES, Price

__all__ = ["PRICING", "CostCeilingReached", "CostMeter", "Price"]

_BYTES_FACTOR = 2
_INPUT_OVERHEAD_TOKENS = 2048

#: The models that an eval may call, with their prices from AMP's table. A model joins with its
#: name here: one without a price is not called.
PRICING: Mapping[str, Price] = {
    model: PRICES[model] for model in ("claude-haiku-5-5", "claude-sonnet-5-5")
}


class CostCeilingReached(Exception):  # noqa: N818 - a stop, not an error
    """The next call could pass the run's cost ceiling, so it was not made."""

    def __init__(self, model: str, spent_usd: float, worst_case_usd: float, ceiling_usd: float):
        super().__init__(
            f"a {model} call could cost up to ${worst_case_usd:.4f}; with ${spent_usd:.4f} "
            f"spent that would pass the cost ceiling of ${ceiling_usd:.2f}"
        )
        self.model = model
        self.spent_usd = spent_usd
        self.worst_case_usd = worst_case_usd
        self.ceiling_usd = ceiling_usd


def input_token_bound(request: Mapping[str, Any]) -> int:
    """The most input tokens ``request`` can be billed for (see the module docstring)."""
    encoded = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode()
    return _BYTES_FACTOR * len(encoded) + _INPUT_OVERHEAD_TOKENS


class CostMeter:
    """What a run has spent, and whether its next call may still go out."""

    def __init__(self, *, ceiling_usd: float, pricing: Mapping[str, Price] = PRICING) -> None:
        if ceiling_usd < 0:
            raise ValueError(f"the cost ceiling must not be negative: {ceiling_usd}")
        self.ceiling_usd = ceiling_usd
        self._pricing = dict(pricing)
        self._by_model: dict[str, float] = {}

    @property
    def spent_usd(self) -> float:
        return sum(self._by_model.values())

    def by_model_usd(self) -> dict[str, float]:
        return dict(self._by_model)

    def price(self, model: str) -> Price:
        """The price of ``model``. Raises KeyError: a model without a price is not called."""
        return self._pricing[model]

    def reserve(self, model: str, *, request: Mapping[str, Any], max_tokens: int) -> None:
        """Raise :class:`CostCeilingReached` unless the call's worst case fits the ceiling."""
        worst = self.price(model).cost(input_token_bound(request), max_tokens)
        spent = self.spent_usd
        if spent + worst > self.ceiling_usd:
            raise CostCeilingReached(model, spent, worst, self.ceiling_usd)

    def charge(self, model: str, input_tokens: int, output_tokens: int) -> float:
        """Add a call's cost from its reported usage; returns that cost."""
        cost = self.price(model).cost(input_tokens, output_tokens)
        self._by_model[model] = self._by_model.get(model, 0.0) + cost
        return cost
