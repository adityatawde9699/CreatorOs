"""The metrics an import can map, and deterministic parsing of the values in exported files."""

import math
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

Unit = Literal["count", "hours", "seconds", "percent"]


@dataclass(frozen=True)
class Metric:
    key: str
    label: str
    unit: Unit
    # Header words that suggest this metric. Only a suggestion: the user confirms every mapping,
    # because YouTube does not document its export's column names.
    hints: tuple[str, ...]
    # Values that are sums over videos can be added up; rates and averages can't.
    additive: bool = True


METRICS: tuple[Metric, ...] = (
    Metric("views", "Views", "count", ("views",)),
    Metric("watch_time_hours", "Watch time (hours)", "hours", ("watch time",)),
    Metric(
        "average_view_duration_seconds",
        "Average view duration",
        "seconds",
        ("average view duration",),
        additive=False,
    ),
    Metric(
        "average_percentage_viewed",
        "Average percentage viewed",
        "percent",
        ("average percentage viewed",),
        additive=False,
    ),
    Metric("impressions", "Thumbnail impressions", "count", ("impressions",)),
    Metric(
        "impressions_ctr_percent",
        "Impressions click-through rate",
        "percent",
        ("click-through", "ctr"),
        additive=False,
    ),
    Metric("subscribers_gained", "Subscribers gained", "count", ("subscribers gained",)),
    Metric("subscribers_net", "Subscribers (net)", "count", ("subscribers",)),
    Metric("likes", "Likes", "count", ("likes",)),
    Metric("comments", "Comments", "count", ("comments",)),
    Metric("shares", "Shares", "count", ("shares",)),
)
BY_KEY = {m.key: m for m in METRICS}

# Columns that describe the video rather than measure it.
FIELDS = {
    "video_id": ("content", "video id", "video"),
    "title": ("video title", "title"),
    "published": ("publish", "published"),
    "duration": ("duration", "length"),
    "date": ("date", "day"),
}

MISSING = {"", "-", "\u2014", "\u2013", "n/a", "na"}  # dashes: em, en


class ParseError(ValueError):
    pass


def number(text: str, unit: Unit) -> float | None:
    """A value from an exported cell; None for an empty cell (never read as zero)."""
    t = text.strip().replace("\u00a0", " ")  # no-break space
    if t.casefold() in MISSING:
        return None
    if unit == "seconds" and ":" in t:
        return duration(t)
    t = t.replace(",", "").replace(" ", "")
    if unit == "percent":
        t = t.removesuffix("%")
    try:
        v = float(t)
    except ValueError:
        raise ParseError(f"{text!r} is not a number") from None
    if not math.isfinite(v):
        raise ParseError(f"{text!r} is not a number")
    if v < 0 and unit != "count":
        raise ParseError(f"{text!r} can't be negative")
    if unit == "percent" and v > 100:
        raise ParseError(f"{text!r} is more than 100%")
    return v


def duration(text: str) -> float | None:
    """Seconds from "1:02:03", "2:03" or a plain number of seconds."""
    t = text.strip()
    if t.casefold() in MISSING:
        return None
    if not re.fullmatch(r"\d+(:\d{1,2}){0,2}(\.\d+)?", t):
        raise ParseError(f"{text!r} is not a duration")
    total = 0.0
    for part in t.split(":"):
        total = total * 60 + float(part)
    return total


DATE_FORMATS = ("%Y-%m-%d", "%b %d, %Y", "%d %b %Y", "%B %d, %Y", "%d %B %Y", "%Y/%m/%d")


def day(text: str) -> date | None:
    """A calendar date in one of the unambiguous formats; refuses 03/04/2026-style dates."""
    t = " ".join(text.strip().split())
    if t.casefold() in MISSING:
        return None
    t = re.sub(r"T.*$", "", t)  # ISO timestamps: the date part
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            continue
    raise ParseError(f"{text!r} is not a date like 2026-12-03 or Dec 3, 2026")


def suggest(headers: list[str]) -> dict[str, str]:
    """A starting mapping from header words: field or metric key -> header. The user reviews it;
    longer hints win so "Subscribers gained" isn't taken as net subscribers."""
    out: dict[str, str] = {}
    taken: set[str] = set()
    hints = [(h, key) for key, hs in FIELDS.items() for h in hs] + [
        (h, m.key) for m in METRICS for h in m.hints
    ]
    for hint, key in sorted(hints, key=lambda x: -len(x[0])):
        if key in out:
            continue
        for header in headers:
            if header not in taken and hint in header.casefold():
                out[key] = header
                taken.add(header)
                break
    return out
