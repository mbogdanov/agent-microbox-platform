"""PII detection: Presidio's analyzer with spaCy models for German and English.

Each text is analysed in one language, chosen by :func:`guess_language`: running both
models on every text doubles the false positives (the German model tags English
sentences such as "Say hello." as a person). The recognizers are built explicitly, not
taken from Presidio's default registry, so that the set is known and no recognizer
reaches the network (Presidio's e-mail recognizer validates domains with ``tldextract``,
which by default downloads the public suffix list; here it uses the bundled snapshot).
"""

import re
import threading
from bisect import bisect
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any, Protocol

from presidio_analyzer import AnalyzerEngine, EntityRecognizer, RecognizerRegistry
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_analyzer.predefined_recognizers import (
    CreditCardRecognizer,
    EmailRecognizer,
    IbanRecognizer,
    IpRecognizer,
    PhoneRecognizer,
    SpacyRecognizer,
)
from spacy.lang.de.stop_words import STOP_WORDS as GERMAN_STOP_WORDS
from spacy.lang.en.stop_words import STOP_WORDS as ENGLISH_STOP_WORDS
from spacy.tokens import Doc
from tldextract import TLDExtract

from amp_pii_service.models import model_dir, pinned_models
from amp_pii_service.turns import Steps, finish

LANGUAGES = ("en", "de")

#: What the service pseudonymizes by default. Left out on purpose: LOCATION (city names
#: are rarely identifying alone, and the small models tag many ordinary words as places),
#: ORGANIZATION, DATE_TIME, NRP and URL (code and prompts are full of them).
DEFAULT_ENTITIES = (
    "PERSON",
    "EMAIL_ADDRESS",
    "PHONE_NUMBER",
    "IBAN_CODE",
    "CREDIT_CARD",
    "IP_ADDRESS",
)
DEFAULT_SCORE_THRESHOLD = 0.35

#: A longer text is analysed in parts of this many characters: the analyzer's time grows with
#: the square of the length, and nobody else has a turn before it is done.
WINDOW = 4_000
#: What the analyzer sees of the text on either side of a part. No personal value is longer
#: (an e-mail address has at most 320 characters), so each is seen whole at least once.
MARGIN = 500
#: How many characters without a space spaCy's tokenizer gets at once.
MAX_RUN = 500
#: With the space after it: spaCy keeps one space with the word before it.
_LONG_RUN = re.compile(rf"\S{{{MAX_RUN + 1},}} ?")
#: A piece of such a run: it does not end within a word, unless the word alone is too long.
_RUN_PIECE = re.compile(rf"(?:\S{{1,{MAX_RUN}}}(?:(?<!\w)|(?!\w))|\S{{1,{MAX_RUN}}}) ?")
_WORD = re.compile(r"\S+")

_PHONE_CONTEXT = ["phone", "number", "telephone", "cell", "mobile", "call", "tel", "telefon"]
_PHONE_CONTEXT_DE = ["telefon", "tel", "handy", "mobil", "nummer", "rufnummer", "anrufen"]
_ONLY_GERMAN = frozenset(GERMAN_STOP_WORDS) - frozenset(ENGLISH_STOP_WORDS)
_ONLY_ENGLISH = frozenset(ENGLISH_STOP_WORDS) - frozenset(GERMAN_STOP_WORDS)


@dataclass(frozen=True)
class Finding:
    """One detected value: where it is in the text, its entity type and the language used."""

    start: int
    end: int
    entity_type: str
    language: str
    score: float


class Detector(Protocol):
    """Finds PII in a text. Findings never overlap and are sorted by position."""

    def detect(self, text: str) -> list[Finding]: ...

    def scan(self, text: str) -> Steps[list[Finding]]:
        """:meth:`detect` in steps. A detector that takes long for a long text has more than
        this one."""
        yield
        return self.detect(text)


def guess_language(text: str) -> str:
    """``de`` if the text has more German-only than English-only stop words, else ``en``.

    Stop words are spaCy's own lists, so this needs no language-identification model.
    It is deterministic, and English wins ties (texts without stop words, such as names).
    """
    return finish(_guess_language(text))


def _guess_language(text: str) -> Steps[str]:
    german = english = 0
    for count, match in enumerate(_WORD.finditer(text), start=1):
        if count % 1000 == 0:
            yield
        word = match.group().strip(".,;:!?()[]{}\"'").lower()
        german += word in _ONLY_GERMAN
        english += word in _ONLY_ENGLISH
    return "de" if german > english else "en"


class _PiecewiseTokenizer:
    """spaCy's tokenizer, for texts with very long runs without a space too.

    spaCy takes the punctuation around such a run off one by one and looks at all the rest each
    time: 5,000 times ``=`` took 5 s. So a longer run than :data:`MAX_RUN` is cut, between
    words where there are any. Only what spaCy makes of the text depends on it (names, and the words
    around a value); the patterns of the other recognizers see it whole.
    """

    def __init__(self, tokenizer: Any) -> None:
        self._tokenizer = tokenizer

    def __call__(self, text: str) -> Doc:
        cuts = [
            piece.end()
            for run in _LONG_RUN.finditer(text)
            for piece in _RUN_PIECE.finditer(text, run.start(), run.end())
        ]
        if not cuts:
            return self._tokenizer(text)
        words: list[str] = []
        spaces: list[bool] = []
        for start, end in pairwise([0, *cuts, len(text)]):
            for token in self._tokenizer(text[start:end]):
                words.append(token.text)
                spaces.append(bool(token.whitespace_))
        return Doc(self._tokenizer.vocab, words=words, spaces=spaces)


class _OfflineEmailRecognizer(EmailRecognizer):
    """Presidio's e-mail recognizer, validating domains against the bundled suffix list."""

    _extract = TLDExtract(cache_dir=None, suffix_list_urls=())

    def validate_result(self, pattern_text: str) -> bool:
        return self._extract(pattern_text).fqdn != ""


def _recognizers(language: str) -> list[EntityRecognizer]:
    phone_context = _PHONE_CONTEXT_DE if language == "de" else _PHONE_CONTEXT
    return [
        SpacyRecognizer(supported_language=language, supported_entities=["PERSON"]),
        _OfflineEmailRecognizer(supported_language=language),
        PhoneRecognizer(supported_language=language, context=phone_context),
        IbanRecognizer(supported_language=language),
        CreditCardRecognizer(supported_language=language),
        IpRecognizer(supported_language=language),
    ]


def resolve_overlaps(findings: Sequence[Finding]) -> list[Finding]:
    """Keep non-overlapping findings: the higher score wins, then the longer span."""
    kept: list[Finding] = []  # sorted by position
    for finding in sorted(findings, key=lambda f: (-f.score, -(f.end - f.start), f.start)):
        index = bisect(kept, finding.start, key=lambda f: f.start)
        if index > 0 and kept[index - 1].end > finding.start:
            continue
        if index < len(kept) and kept[index].start < finding.end:
            continue
        kept.insert(index, finding)
    return kept


def _windows(length: int) -> Iterator[tuple[int, int]]:
    """Where a text of ``length`` is cut: into parts of :data:`WINDOW`, without gaps."""
    for start in range(0, max(length, 1), WINDOW):
        yield start, min(start + WINDOW, length)


class PresidioDetector:
    """Presidio with the pinned spaCy models for German and English, limited to ``entities``.

    The models are loaded from ``models_dir``, where ``amp-pii-models install`` put them
    (see :mod:`amp_pii_service.models`). Loading takes a few seconds, so build one
    detector per process. Calls are serialised: spaCy pipelines are not documented as
    thread-safe.
    """

    def __init__(
        self,
        models_dir: Path,
        entities: Collection[str] = DEFAULT_ENTITIES,
        score_threshold: float = DEFAULT_SCORE_THRESHOLD,
    ) -> None:
        paths = {pin.language: model_dir(models_dir, pin) for pin in pinned_models()}
        missing = [str(paths[language]) for language in LANGUAGES if not paths[language].is_dir()]
        if missing:
            raise FileNotFoundError(f"spaCy models not installed: {', '.join(missing)}")
        provider = NlpEngineProvider(
            nlp_configuration={
                "nlp_engine_name": "spacy",
                "models": [
                    {"lang_code": language, "model_name": str(paths[language])}
                    for language in LANGUAGES
                ],
            }
        )
        engine: Any = provider.create_engine()
        for pipeline in engine.nlp.values():
            pipeline.tokenizer = _PiecewiseTokenizer(pipeline.tokenizer)
        registry = RecognizerRegistry(
            recognizers=[r for language in LANGUAGES for r in _recognizers(language)],
            supported_languages=list(LANGUAGES),
        )
        self._analyzer = AnalyzerEngine(
            nlp_engine=engine,
            registry=registry,
            supported_languages=list(LANGUAGES),
        )
        self._entities = list(entities)
        self._threshold = score_threshold
        self._lock = threading.Lock()

    def detect(self, text: str) -> list[Finding]:
        return finish(self.scan(text))

    def scan(self, text: str) -> Steps[list[Finding]]:
        if not text.strip():
            return []
        language = yield from _guess_language(text)
        findings: set[Finding] = set()
        for start, end in _windows(len(text)):
            offset = max(0, start - MARGIN)
            findings.update(
                finding
                for finding in self._analyze(text[offset : end + MARGIN], offset, language)
                # What is in the margin only is another window's to find, with more around it.
                if finding.start < end and finding.end > start
            )
            yield
        return resolve_overlaps(list(findings))

    def _analyze(self, text: str, offset: int, language: str) -> Iterator[Finding]:
        """What is found in ``text``, which begins at ``offset`` of the whole."""
        with self._lock:
            results = self._analyzer.analyze(
                text,
                language=language,
                entities=self._entities,
                score_threshold=self._threshold,
            )
        for r in results:
            if r.end > r.start:
                yield Finding(offset + r.start, offset + r.end, r.entity_type, language, r.score)
