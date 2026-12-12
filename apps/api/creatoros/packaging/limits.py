"""YouTube's documented limits for a video's text (see docs/integrations/youtube.md)."""

from collections.abc import Sequence
from dataclasses import dataclass

TITLE_MAX = 100
DESCRIPTION_MAX = 5000
TAGS_TOTAL_MAX = 500
TAG_MAX = 100
CHAPTER_MIN_SECONDS = 10
CHAPTERS_MIN = 3
FORBIDDEN = ("<", ">")


@dataclass(frozen=True)
class Chapter:
    start: float  # seconds
    title: str


def timestamp(seconds: float) -> str:
    """0:00, 12:34 or 1:02:03, the forms YouTube's own examples use."""
    s = int(seconds)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def tags_length(tags: Sequence[str]) -> int:
    """Characters YouTube counts: a space between tags, and quotes around tags with spaces."""
    if not tags:
        return 0
    return sum(len(t) + (2 if " " in t else 0) for t in tags) + len(tags) - 1


def text_problems(title: str, description: str, tags: Sequence[str]) -> list[str]:
    out: list[str] = []
    if not title.strip():
        out.append("The title is empty.")
    if len(title) > TITLE_MAX:
        out.append(f"The title is {len(title)} characters; YouTube allows {TITLE_MAX}.")
    if len(description) > DESCRIPTION_MAX:
        out.append(
            f"The description is {len(description)} characters; YouTube allows {DESCRIPTION_MAX}."
        )
    for name, value in (("title", title), ("description", description), ("tags", " ".join(tags))):
        if any(c in value for c in FORBIDDEN):
            out.append(f"The {name} contains < or >, which YouTube doesn't accept.")
    if (n := tags_length(tags)) > TAGS_TOTAL_MAX:
        out.append(
            f"Tags take {n} characters as YouTube counts them; the limit is {TAGS_TOTAL_MAX}."
        )
    if long := [t for t in tags if len(t) > TAG_MAX]:
        out.append(f"{len(long)} tag(s) are over {TAG_MAX} characters and would be dropped.")
    return out


def chapter_problems(chapters: Sequence[Chapter], duration: float) -> list[str]:
    """Why YouTube would not show these chapters, if it wouldn't. Empty means valid."""
    if not chapters:
        return []
    out: list[str] = []
    if chapters[0].start != 0:
        out.append("The first chapter must start at 0:00.")
    if len(chapters) < CHAPTERS_MIN:
        out.append(f"YouTube needs at least {CHAPTERS_MIN} chapters.")
    starts = [c.start for c in chapters]
    if starts != sorted(starts) or len(set(starts)) != len(starts):
        out.append("Chapter times must go up.")
    ends = [*starts[1:], duration]
    short = [
        c for c, end in zip(chapters, ends, strict=True) if end - c.start < CHAPTER_MIN_SECONDS
    ]
    if short:
        out.append(
            f"{len(short)} chapter(s) are shorter than {CHAPTER_MIN_SECONDS} seconds: "
            + ", ".join(timestamp(c.start) for c in short)
            + "."
        )
    if any(not c.title.strip() for c in chapters):
        out.append("Every chapter needs a title.")
    if any(c.start > duration for c in chapters):
        out.append("A chapter starts after the end of the video.")
    return out


def chapters_text(chapters: Sequence[Chapter]) -> str:
    return "\n".join(f"{timestamp(c.start)} {c.title}" for c in chapters)
