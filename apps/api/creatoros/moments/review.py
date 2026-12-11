"""Clip edits in code: snapping a trimmed span to word boundaries, and merging spans."""

import bisect
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from creatoros.moments.scoring import LEAD_IN, TAIL

MIN_CLIP_SECONDS = 1.0
MAX_CLIP_SECONDS = 600.0


@dataclass(frozen=True)
class Word:
    start: float
    end: float


def words_of(segments: Sequence[Any]) -> list[Word]:
    """Every timed word in transcript order (segments with a `words` list)."""
    out = [Word(float(w["s"]), float(w["e"])) for seg in segments for w in seg.words]
    out.sort(key=lambda w: w.start)
    return out


def snap(
    words: Sequence[Word], start: float, end: float, duration: float | None
) -> tuple[float, float]:
    """Move a span's edges to the nearest word start and word end, then add the same lead-in
    and tail as detection, kept inside the pauses so no neighbouring word is cut."""
    limit = duration if duration else max(end, words[-1].end if words else end)
    start, end = max(0.0, min(start, limit)), max(0.0, min(end, limit))
    if not words:
        return round(start, 3), round(end, 3)
    starts = [w.start for w in words]
    first = _nearest(starts, start)
    ends = [w.end for w in words]
    last = max(first, _nearest(ends, end))
    before = words[first - 1].end if first > 0 else 0.0
    after = words[last + 1].start if last + 1 < len(words) else limit
    s = max(before, words[first].start - LEAD_IN, 0.0)
    e = min(max(after, words[last].end), words[last].end + TAIL, limit)
    return round(s, 3), round(max(e, s + 0.1), 3)


def _nearest(values: list[float], target: float) -> int:
    i = bisect.bisect_left(values, target)
    if i == 0:
        return 0
    if i == len(values):
        return len(values) - 1
    return i if values[i] - target < target - values[i - 1] else i - 1


def check_length(start: float, end: float) -> str | None:
    length = end - start
    if length < MIN_CLIP_SECONDS:
        return f"A clip must be at least {MIN_CLIP_SECONDS:g} second long."
    if length > MAX_CLIP_SECONDS:
        return f"A clip can be at most {MAX_CLIP_SECONDS / 60:g} minutes long."
    return None
