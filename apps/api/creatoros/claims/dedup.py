"""Near-duplicate detection between accepted claims of one extraction, in document order.

Deterministic so reruns agree: two claims are duplicates when their statements share most
content words (Jaccard >= THRESHOLD) and state the same numbers, or when they quote the same
span and still share at least half their words (one sentence can hold two different claims).
The earlier claim is kept; the later points at it.
"""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

THRESHOLD = 0.8
SAME_SPAN_THRESHOLD = 0.5
_STOP = frozenset(
    [
        "a",
        "an",
        "the",
        "of",
        "in",
        "on",
        "at",
        "to",
        "for",
        "from",
        "by",
        "with",
        "and",
        "or",
        "but",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "that",
        "this",
        "these",
        "those",
        "it",
        "its",
        "as",
        "than",
        "then",
        "which",
        "who",
        "whom",
        "whose",
    ]
)
_WORD = re.compile(r"[\w%]+")


@dataclass(frozen=True)
class Item:
    key: uuid.UUID
    statement: str
    values: frozenset[Decimal]
    span: tuple[int, int] | None


def _words(text: str) -> frozenset[str]:
    return frozenset(w for w in _WORD.findall(text.lower()) if w not in _STOP)


def find_duplicates(items: Sequence[Item]) -> dict[uuid.UUID, uuid.UUID]:
    """Map each duplicate's key to the key of the earlier claim it repeats."""
    kept: list[tuple[Item, frozenset[str]]] = []
    duplicates: dict[uuid.UUID, uuid.UUID] = {}
    for item in items:
        words = _words(item.statement)
        original = next((k for k, kw in kept if _same(item, words, k, kw)), None)
        if original is None:
            kept.append((item, words))
        else:
            duplicates[item.key] = original.key
    return duplicates


def _same(a: Item, a_words: frozenset[str], b: Item, b_words: frozenset[str]) -> bool:
    if not a_words or not b_words:
        return False
    overlap = len(a_words & b_words) / len(a_words | b_words)
    if a.span is not None and a.span == b.span and overlap >= SAME_SPAN_THRESHOLD:
        return True
    return a.values == b.values and overlap >= THRESHOLD
