"""What an ended run used and what that cost, on the terminal (``docs/run-interface.md``,
Usage)."""

from collections.abc import Mapping
from typing import Any, TextIO, cast

from amp_cli.follow import harmless, tokens


def show_usage(run: Mapping[str, object], err: TextIO) -> None:
    """One line for each model that the ended ``run`` used, and one for the cost. None for the
    run of a service that does not report it."""
    usage = run.get("usage")
    if not isinstance(usage, dict):
        return
    usage = cast(dict[str, Any], usage)
    for model in usage["models"]:
        cost = "" if not model["cost_usd"] else f" ({_dollars(model['cost_usd'])})"
        _say(f"tokens of {_name(model)}: {tokens(model)}{cost}", err)
    _say(f"cost: {_cost(usage)}", err)


def _cost(usage: dict[str, Any]) -> str:
    models, cost, incomplete = usage["models"], usage["cost_usd"], usage["incomplete"]
    more = "" if incomplete is None else f"; the tokens can be more: {incomplete}"
    if usage["free_of_charge"]:
        return f"free of charge{more}"
    if not models:
        return "none, the run made no model call" if cost == 0 else f"unknown: {incomplete}"
    if cost is None:
        if usage["free_of_charge"] is None:
            return f"unknown, because it is not known which model upstream answered{more}"
        unpriced = [_name(model) for model in models if model["cost_usd"] is None]
        return f"unknown, there is no price for {', '.join(unpriced)}{more}"
    said = f"{_dollars(cost)} at the list prices of {usage['prices_of']}"
    return said if incomplete is None else f"at least {said}: {incomplete}"


def _dollars(cost: float) -> str:
    return "less than $0.0001" if 0 < cost < 0.0001 else f"${cost:.4f}"


def _name(model: dict[str, Any]) -> str:
    return "a model that was not named" if model["model"] is None else str(model["model"])


def _say(line: str, err: TextIO) -> None:
    print(f"amp: {harmless(line, breaks=False)}", file=err)
