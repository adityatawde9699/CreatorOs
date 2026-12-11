"""Measurements in code: sentences from the transcript, loudness from the audio, and what
each sentence says about energy, pace, questions and keywords."""

import difflib
import math
import re
import statistics
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

FRAME_SECONDS = 0.1  # ebur128 reports momentary loudness every 100 ms
SILENCE_LUFS = -60.0  # quieter frames are not speech and don't shape the baseline
BASELINE_SECONDS = 30.0  # the "speaker's recent level": median of the last 30 s of speech
_MIN_BASELINE_FRAMES = 50
FUZZY_RATIO = 0.85


@dataclass
class Sentence:
    """One transcript segment (roughly a sentence, split at pauses)."""

    index: int
    start: float
    end: float
    text: str
    word_count: int
    gap_before: float  # silence since the previous segment ended
    peak_rise_db: float = 0.0  # loudest moment above the recent baseline
    peak_time: float = 0.0
    question: bool = False
    keywords: set[str] = field(default_factory=set)  # exact matches
    fuzzy: set[str] = field(default_factory=set)  # near matches only

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


def sentences(rows: Sequence[Any]) -> list[Sentence]:
    """From transcript segments (anything with start_seconds, end_seconds, text, words)."""
    out: list[Sentence] = []
    previous_end: float | None = None
    for row in rows:
        if not row.words:
            continue
        gap = math.inf if previous_end is None else max(0.0, row.start_seconds - previous_end)
        text = " ".join(row.text.split())
        out.append(
            Sentence(
                index=len(out),
                start=row.start_seconds,
                end=row.end_seconds,
                text=text,
                word_count=len(row.words),
                gap_before=gap,
                question=text.rstrip("\"')]").endswith("?"),
            )
        )
        previous_end = row.end_seconds
    return out


# --- loudness -----------------------------------------------------------------------------


def loudness_command(wav_path: str) -> list[str]:
    return [
        "ffmpeg",
        "-hide_banner",
        "-nostats",
        "-loglevel",
        "error",
        "-i",
        wav_path,
        "-af",
        "ebur128=metadata=1,ametadata=mode=print:key=lavfi.r128.M:file=-",
        "-f",
        "null",
        "-",
    ]


def parse_loudness(lines: Sequence[str]) -> list[float]:
    """Momentary loudness (LUFS) per 100 ms frame from ametadata's print output."""
    out: list[float] = []
    for line in lines:
        if line.startswith("lavfi.r128.M="):
            try:
                out.append(float(line.split("=", 1)[1]))
            except ValueError:
                out.append(-120.0)
    return out


def measure_loudness(wav_path: str, *, timeout_seconds: float) -> list[float]:
    # Argument list, no shell; the path is a temporary file this process created.
    done = subprocess.run(  # noqa: S603
        loudness_command(wav_path),
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
        check=False,
    )
    if done.returncode != 0:
        raise RuntimeError(f"FFmpeg could not measure loudness (exit code {done.returncode}).")
    return parse_loudness(done.stdout.splitlines())


def rises(frames: Sequence[float]) -> list[float]:
    """Each frame's loudness above the median of the preceding 30 s of speech (dB).

    The baseline is recomputed once a second. Silent frames get no rise.
    """
    per_second = round(1 / FRAME_SECONDS)
    history = round(BASELINE_SECONDS / FRAME_SECONDS)
    speech = [f for f in frames if f > SILENCE_LUFS]
    overall = statistics.median(speech) if speech else SILENCE_LUFS
    out: list[float] = []
    baseline = overall
    for i, value in enumerate(frames):
        if i % per_second == 0:
            recent = [f for f in frames[max(0, i - history) : i] if f > SILENCE_LUFS]
            baseline = statistics.median(recent) if len(recent) >= _MIN_BASELINE_FRAMES else overall
        out.append(value - baseline if value > SILENCE_LUFS else 0.0)
    return out


def mark_energy(items: list[Sentence], rise: Sequence[float]) -> None:
    for s in items:
        a = max(0, int(s.start / FRAME_SECONDS))
        b = min(len(rise), math.ceil(s.end / FRAME_SECONDS))
        if a >= b:
            continue
        k = max(range(a, b), key=lambda i: rise[i])
        s.peak_rise_db, s.peak_time = round(rise[k], 2), round(k * FRAME_SECONDS, 2)


# --- pace ---------------------------------------------------------------------------------


def typical_rate(items: Sequence[Sentence]) -> float | None:
    """Median words per second over sentences long enough to measure."""
    rates = [s.word_count / s.duration for s in items if s.word_count >= 3 and s.duration > 0.5]
    return statistics.median(rates) if rates else None


# --- keywords -----------------------------------------------------------------------------


def _tokens(text: str) -> list[str]:
    return [t for t in (re.sub(r"[^\w']", "", w.lower()) for w in text.split()) if t]


def mark_keywords(items: list[Sentence], keywords: Sequence[str]) -> None:
    """Exact (whole words, any case) and fuzzy (similar spelling) matches per sentence."""
    wanted = [(k, _tokens(k)) for k in keywords]
    for s in items:
        tokens = _tokens(s.text)
        for keyword, kt in wanted:
            n = len(kt)
            if not n or len(tokens) < n:
                continue
            grams = [" ".join(tokens[i : i + n]) for i in range(len(tokens) - n + 1)]
            phrase = " ".join(kt)
            if phrase in grams:
                s.keywords.add(keyword)
            elif len(phrase) >= 4 and any(
                difflib.SequenceMatcher(a=phrase, b=g).ratio() >= FUZZY_RATIO for g in grams
            ):
                s.fuzzy.add(keyword)
