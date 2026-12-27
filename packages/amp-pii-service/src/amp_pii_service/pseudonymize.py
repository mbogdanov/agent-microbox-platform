"""Pseudonymize a request and re-identify a response for one session.

A request is pseudonymized in two passes over every text that may carry PII:

1. Each detected value is replaced at the position the detector found it.
2. Every value the session already knows (from this or an earlier request) is replaced
   wherever else it occurs as a whole word, even where the detector missed it this time:
   a name found in the system prompt is also replaced in a tool result without context.

Text that already is a pseudonym is never pseudonymized again.
"""

from collections import deque
from collections.abc import Mapping, Sequence
from typing import Any

from amp_pii_service.detection import Detector, Finding
from amp_pii_service.known_values import KnownValues
from amp_pii_service.mapping import MappingStore
from amp_pii_service.messages import rewrite_request, rewrite_response
from amp_pii_service.pseudonyms import PATTERN
from amp_pii_service.turns import Steps, Turns


def _collect(body: dict[str, Any], allow_unscanned_media: bool) -> list[str]:
    texts: list[str] = []

    def keep(text: str) -> str:
        texts.append(text)
        return text

    rewrite_request(body, keep, allow_unscanned_media=allow_unscanned_media)
    return texts


def _replace(
    text: str, findings: Sequence[Finding], forward: Mapping[str, str], known: KnownValues
) -> Steps[str]:
    existing = deque(match.span() for match in PATTERN.finditer(text))
    pieces: list[str] = []
    position = 0
    for finding in findings:
        yield
        while existing and existing[0][1] <= finding.start:
            existing.popleft()
        if existing and existing[0][0] < finding.end:
            continue
        pieces.append(text[position : finding.start])
        pieces.append(forward[text[finding.start : finding.end]])
        position = finding.end
    pieces.append(text[position:])
    replaced = "".join(pieces)
    # Second pass, outside pseudonyms only.
    result: list[str] = []
    position = 0
    for pseudonym in PATTERN.finditer(replaced):
        yield
        result.append((yield from known.replace(replaced[position : pseudonym.start()])))
        result.append(pseudonym.group())
        position = pseudonym.end()
    result.append((yield from known.replace(replaced[position:])))
    return "".join(result)


async def pseudonymize_request(
    body: dict[str, Any],
    session: str,
    detector: Detector,
    store: MappingStore,
    turns: Turns,
    *,
    allow_unscanned_media: bool = False,
) -> tuple[dict[str, Any], list[Finding]]:
    """The request with PII replaced by the session's pseudonyms, and what was detected.

    Raises :class:`amp_pii_service.messages.UnsupportedContentError` for content that cannot
    be scanned, unscanned media included unless ``allow_unscanned_media``. What takes the CPU
    for long waits for the session's turn in ``turns``.
    """
    texts = sorted(set(_collect(body, allow_unscanned_media)))

    def detect_all() -> Steps[tuple[dict[str, list[Finding]], dict[str, str]]]:
        detected: dict[str, list[Finding]] = {}
        values: dict[str, str] = {}
        for text in texts:
            detected[text] = yield from detector.scan(text)
            values.update((text[f.start : f.end], f.entity_type) for f in detected[text])
            yield
        return detected, values

    detected, values = await turns.run(session, detect_all())
    forward = await store.pseudonymize(session, values)

    def replace_all() -> Steps[dict[str, str]]:
        known = yield from KnownValues.of(forward)
        replaced: dict[str, str] = {}
        for text in texts:
            replaced[text] = yield from _replace(text, detected[text], forward, known)
            yield
        return replaced

    replaced = await turns.run(session, replace_all())
    findings = [finding for found in detected.values() for finding in found]
    rewritten = rewrite_request(
        body, lambda text: replaced[text], allow_unscanned_media=allow_unscanned_media
    )
    return rewritten, findings


async def reidentify_response(
    body: dict[str, Any], session: str, store: MappingStore
) -> dict[str, Any]:
    """The response with every pseudonym the session knows replaced by its value."""
    found: set[str] = set()

    def collect(text: str) -> str:
        found.update(match.group(0) for match in PATTERN.finditer(text))
        return text

    rewrite_response(body, collect)
    values = await store.reidentify(session, found)
    if not values:
        return body
    return rewrite_response(
        body, lambda text: PATTERN.sub(lambda m: values.get(m.group(0), m.group(0)), text)
    )
