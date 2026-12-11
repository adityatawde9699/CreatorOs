"""Media evaluation metrics, computed in code: word error rate, span overlap, and moment
precision/recall against human-marked spans. No model produces a number here."""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

_TOKEN = re.compile(r"[^\W_]+(?:'[^\W_]+)*", re.UNICODE)
_APOSTROPHE = "\u2019"  # right single quotation mark, as typed by many keyboards


def normalise(text: str) -> list[str]:
    """Words for WER: case-folded, accents kept, punctuation dropped, apostrophes unified."""
    text = unicodedata.normalize("NFKC", text).replace(_APOSTROPHE, "'")
    return [t.casefold() for t in _TOKEN.findall(text)]


@dataclass(frozen=True)
class WordErrors:
    substitutions: int
    deletions: int
    insertions: int
    reference_words: int

    @property
    def errors(self) -> int:
        return self.substitutions + self.deletions + self.insertions

    @property
    def wer(self) -> float | None:
        return self.errors / self.reference_words if self.reference_words else None


def word_errors(reference: str, hypothesis: str) -> WordErrors:
    """Levenshtein alignment over words: the reference is the corrected text."""
    ref, hyp = normalise(reference), normalise(hypothesis)
    # rows: (cost, subs, dels, ins) for each prefix of hyp
    prev = [(j, 0, 0, j) for j in range(len(hyp) + 1)]
    for i in range(1, len(ref) + 1):
        cur = [(i, 0, i, 0)]
        for j in range(1, len(hyp) + 1):
            if ref[i - 1] == hyp[j - 1]:
                cur.append(prev[j - 1])
                continue
            s, d, n = prev[j - 1], prev[j], cur[j - 1]
            best = min(
                (s[0] + 1, s[1] + 1, s[2], s[3]),
                (d[0] + 1, d[1], d[2] + 1, d[3]),
                (n[0] + 1, n[1], n[2], n[3] + 1),
            )
            cur.append(best)
        prev = cur
    _, subs, dels, ins = prev[-1]
    return WordErrors(subs, dels, ins, len(ref))


def add(parts: Sequence[WordErrors]) -> WordErrors:
    return WordErrors(
        sum(p.substitutions for p in parts),
        sum(p.deletions for p in parts),
        sum(p.insertions for p in parts),
        sum(p.reference_words for p in parts),
    )


Span = tuple[float, float]


def iou(a: Span, b: Span) -> float:
    inter = max(0.0, min(a[1], b[1]) - max(a[0], b[0]))
    union = max(a[1], b[1]) - min(a[0], b[0])
    return inter / union if union > 0 else 0.0


@dataclass(frozen=True)
class Matching:
    threshold: float
    detected: int
    marked: int
    matched: int
    pairs: tuple[tuple[int, int, float], ...]  # (detected index, marked index, IoU)

    @property
    def precision(self) -> float | None:
        return self.matched / self.detected if self.detected else None

    @property
    def recall(self) -> float | None:
        return self.matched / self.marked if self.marked else None

    @property
    def f1(self) -> float | None:
        p, r = self.precision, self.recall
        if p is None or r is None or p + r == 0:
            return None if p is None or r is None else 0.0
        return 2 * p * r / (p + r)

    @property
    def mean_iou(self) -> float | None:
        return sum(x[2] for x in self.pairs) / len(self.pairs) if self.pairs else None


def match(detected: Sequence[Span], marked: Sequence[Span], threshold: float = 0.5) -> Matching:
    """One-to-one matching, highest IoU first; a pair counts when IoU >= threshold."""
    candidates = sorted(
        (
            (iou(d, m), i, j)
            for i, d in enumerate(detected)
            for j, m in enumerate(marked)
            if iou(d, m) >= threshold
        ),
        reverse=True,
    )
    used_d: set[int] = set()
    used_m: set[int] = set()
    pairs: list[tuple[int, int, float]] = []
    for score, i, j in candidates:
        if i in used_d or j in used_m:
            continue
        used_d.add(i)
        used_m.add(j)
        pairs.append((i, j, round(score, 4)))
    return Matching(threshold, len(detected), len(marked), len(pairs), tuple(sorted(pairs)))
