"""Candidate spans, each signal's value, the weighted score and the final selection, all in
code. Every signal records why it scored what it did."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from creatoros.moments.features import Sentence
from creatoros.moments.settings import DetectionSettings

QA_MIN_ANSWER_WORDS = 20
QA_MIN_ANSWER_SECONDS = 6.0
PAUSE_FLOOR, PAUSE_FULL = 0.3, 1.5  # seconds of silence before the opening line
RATE_FULL = 0.4  # a 40 % change of pace counts in full
MAX_OVERLAP = 0.2  # selected moments may share at most this much of the shorter one
LEAD_IN, TAIL = 0.25, 0.4  # padding around the words, kept inside the neighbouring pauses
LOUDNESS_ONLY = {"energy"}


@dataclass(frozen=True)
class Pick:
    """A span the language model rated, by sentence index (an AI estimate)."""

    first: int
    last: int
    strength: float  # 1.0 strong, 0.6 moderate
    category: str
    title: str
    reason: str


@dataclass
class Candidate:
    first: int
    last: int
    start: float
    end: float
    signals: dict[str, dict[str, Any]] = field(default_factory=dict)
    score: float = 0.0
    pick: Pick | None = None

    @property
    def duration(self) -> float:
        return self.end - self.start


def candidates(items: Sequence[Sentence], s: DetectionSettings) -> list[Candidate]:
    """Every run of whole sentences between the minimum and maximum length."""
    out: list[Candidate] = []
    for i, first in enumerate(items):
        for j in range(i, len(items)):
            length = items[j].end - first.start
            if length > s.max_seconds:
                break
            if length >= s.min_seconds:
                out.append(Candidate(i, j, first.start, items[j].end))
    return out


def _clamp(x: float) -> float:
    return max(0.0, min(1.0, x))


def _clock(seconds: float) -> str:
    m, sec = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def _set(c: Candidate, name: str, value: float, detail: str) -> None:
    c.signals[name] = {"value": round(_clamp(value), 4), "detail": detail}


def energy(c: Candidate, items: Sequence[Sentence], s: DetectionSettings) -> None:
    """The loudest spike above the speaker's recent level, after enough setup."""
    eligible = [x for x in items[c.first : c.last + 1] if x.peak_time >= c.start + s.setup_seconds]
    best = max(eligible, key=lambda x: x.peak_rise_db, default=None)
    if best is None or best.peak_rise_db <= 0:
        _set(c, "energy", 0, "No rise in loudness after the opening.")
        return
    _set(
        c,
        "energy",
        best.peak_rise_db / s.energy_threshold_db,
        f"{best.peak_rise_db:+.1f} dB above the speaker's recent level at {_clock(best.peak_time)}",
    )


def emphasis(c: Candidate, items: Sequence[Sentence], typical: float | None) -> None:
    """A pause before the opening line, and a change of pace from the speaker's usual."""
    gap = items[c.first].gap_before
    pause = 0.0 if gap == float("inf") else _clamp((gap - PAUSE_FLOOR) / (PAUSE_FULL - PAUSE_FLOOR))
    parts = []
    if pause > 0:
        parts.append(f"{gap:.1f} s pause before it starts")
    pace = 0.0
    span = items[c.first : c.last + 1]
    talking = sum(x.duration for x in span)
    if typical and talking > 0:
        rate = sum(x.word_count for x in span) / talking
        change = rate / typical - 1
        pace = _clamp(abs(change) / RATE_FULL)
        if abs(change) >= 0.1:
            pace_word = "faster" if change > 0 else "slower"
            parts.append(f"speaks {abs(change):.0%} {pace_word} than usual")
    _set(c, "emphasis", (pause + pace) / 2, "; ".join(parts) or "Even pace, no pause before it.")


def qa(c: Candidate, items: Sequence[Sentence]) -> None:
    """A question followed, inside the span, by a substantive answer."""
    for k in range(c.first, c.last):
        q = items[k]
        if not q.question:
            continue
        answer = items[k + 1 : c.last + 1]
        words = sum(x.word_count for x in answer)
        seconds = answer[-1].end - answer[0].start
        if words >= QA_MIN_ANSWER_WORDS and seconds >= QA_MIN_ANSWER_SECONDS:
            opening = k - c.first <= 1
            quote = q.text if len(q.text) <= 120 else q.text[:117] + "…"
            _set(
                c,
                "qa",
                1.0 if opening else 0.6,
                f'Asks "{quote}" and answers it in {words} words',
            )
            return
    _set(c, "qa", 0, "No question answered inside it.")


def keywords(c: Candidate, items: Sequence[Sentence]) -> None:
    span = items[c.first : c.last + 1]
    exact = sorted(set().union(*(x.keywords for x in span)))
    near = sorted(set().union(*(x.fuzzy for x in span)) - set(exact))
    if exact:
        _set(c, "keywords", 1.0, "Mentions " + ", ".join(f'"{k}"' for k in exact))
    elif near:
        _set(c, "keywords", 0.7, "Mentions something close to " + ", ".join(f'"{k}"' for k in near))
    else:
        _set(c, "keywords", 0, "None of your keywords.")


def topic(c: Candidate, boundaries: set[int]) -> None:
    """Self-contained: starts where a topic starts and doesn't run into the next one."""
    crosses = any(b in boundaries for b in range(c.first + 2, c.last + 1))
    if crosses:
        _set(c, "topic", 0, "Runs across a change of topic.")
    elif c.first in boundaries or c.first + 1 in boundaries:
        _set(c, "topic", 1.0, "Starts where a new topic starts and stays on it.")
    else:
        _set(c, "topic", 0.5, "Stays on one topic.")


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def content(c: Candidate, picks: Sequence[Pick], items: Sequence[Sentence]) -> None:
    """How well the span matches a span the model rated (an AI estimate)."""
    best, best_value = None, 0.0
    for p in picks:
        p0, p1 = items[p.first].start, items[p.last].end
        shared = _overlap(c.start, c.end, p0, p1)
        iou = shared / (max(c.end, p1) - min(c.start, p0))
        if p.strength * iou > best_value:
            best, best_value = p, p.strength * iou
    if best is None:
        _set(c, "content", 0, "The model didn't pick this part.")
        return
    c.pick = best
    _set(c, "content", best_value, f"AI estimate ({best.category}): {best.reason}")


def score(c: Candidate, weights: dict[str, float], available: Sequence[str]) -> None:
    """Weighted mean over the signals that were measured. Stores each contribution."""
    total = sum(weights[n] for n in available)
    value = 0.0
    for name in available:
        sig = c.signals[name]
        sig["weight"] = weights[name]
        sig["contribution"] = round(weights[name] * sig["value"] / total, 4) if total else 0.0
        value += sig["contribution"]
    c.score = round(value, 4)


def loudness_only(c: Candidate) -> bool:
    """True when nothing but loudness supports the span (never enough on its own)."""
    driving = {n for n, sig in c.signals.items() if sig["value"] > 0 and n != "topic"}
    return driving <= LOUDNESS_ONLY


def select(found: Sequence[Candidate], limit: int) -> list[Candidate]:
    """Highest scores first, skipping spans that mostly repeat one already chosen."""
    chosen: list[Candidate] = []
    ranked = sorted(found, key=lambda c: (-c.score, c.duration, c.start))
    for c in ranked:
        if c.score <= 0 or loudness_only(c):
            continue
        if all(
            _overlap(c.start, c.end, o.start, o.end) <= MAX_OVERLAP * min(c.duration, o.duration)
            for o in chosen
        ):
            chosen.append(c)
            if len(chosen) == limit:
                break
    return chosen


def bounds(c: Candidate, items: Sequence[Sentence], duration: float | None) -> tuple[float, float]:
    """The clip's span: its words plus a little lead-in and tail, kept inside the pauses
    on either side so it never clips a neighbouring word."""
    before = items[c.first - 1].end if c.first > 0 else 0.0
    after = items[c.last + 1].start if c.last + 1 < len(items) else (duration or c.end + TAIL)
    start = max(before, c.start - LEAD_IN, 0.0)
    end = min(after, c.end + TAIL)
    if duration:
        end = min(end, duration)
    return round(start, 3), round(max(end, start + 0.1), 3)
