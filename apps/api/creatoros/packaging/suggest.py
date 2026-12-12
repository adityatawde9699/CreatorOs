"""Turn a model's packaging draft into something grounded in the transcript: numbers it states,
quotes that exist, chapters at real segment starts, tags made of the video's own words."""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from creatoros.packaging import limits
from creatoros.prompts import Prompt, load_prompt
from creatoros.render.metadata import GENERIC_TAGS, unsupported_numbers

TITLES = 5
MAX_CHAPTERS = 12
MAX_TAGS = 15
DESCRIPTION_CHARS = 1500  # a draft; the YouTube limit is 5,000
TRANSCRIPT_CHARS = 60_000  # longer transcripts are cut, and the UI says so
DIMENSIONS = ("relevance", "clarity", "specificity", "curiosity", "audience_fit", "delivery")


def suggest_prompt() -> Prompt:
    return load_prompt("package_suggest", "v1")


def rubric_prompt() -> Prompt:
    return load_prompt("title_rubric", "v1")


class DraftChapter(BaseModel):
    segment: int
    title: str = Field(max_length=200)


class Draft(BaseModel):
    titles: list[str] = Field(max_length=TITLES * 2)
    chapters: list[DraftChapter] = Field(max_length=MAX_CHAPTERS * 2)
    description: str = Field(max_length=DESCRIPTION_CHARS * 3)
    tags: list[str] = Field(max_length=MAX_TAGS * 2)


class Rating(BaseModel):
    n: int
    relevance: int = Field(ge=1, le=5)
    clarity: int = Field(ge=1, le=5)
    specificity: int = Field(ge=1, le=5)
    curiosity: int = Field(ge=1, le=5)
    audience_fit: int = Field(ge=1, le=5)
    delivery: int = Field(ge=1, le=5)
    quote: str | None = Field(default=None, max_length=600)


class Ratings(BaseModel):
    ratings: list[Rating] = Field(max_length=TITLES * 2)


@dataclass(frozen=True)
class Segment:
    start: float
    text: str


def listing(segments: Sequence[Segment]) -> tuple[str, bool]:
    """The transcript as numbered segments for the model; True when it had to be cut."""
    lines: list[str] = []
    used = 0
    for i, s in enumerate(segments):
        line = f"[{i} @ {limits.timestamp(s.start)}] {s.text.strip()}"
        if used + len(line) > TRANSCRIPT_CHARS:
            return "\n".join(lines), True
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines), False


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub("[\u2018\u2019'`]", "'", text)  # curly and straight apostrophes
    return " ".join(re.findall(r"[^\W_]+(?:'[^\W_]+)?|\d+", text))


def quote_found(quote: str, transcript: str) -> bool:
    q = _norm(quote)
    return len(q.split()) >= 3 and q in _norm(transcript)


@dataclass
class TitleOption:
    title: str
    scores: dict[str, int] = field(default_factory=dict)
    overall: float | None = None  # mean of the six ratings, computed here
    quote: str | None = None
    problems: list[str] = field(default_factory=list)

    @property
    def misleading(self) -> bool:
        return any(p.startswith("Not delivered") for p in self.problems)


def clean_title(text: str) -> str:
    t = " ".join(text.split()).strip(" \"'“”")
    return t.replace("<", "").replace(">", "")


def titles(draft: Draft, transcript: str) -> list[TitleOption]:
    out: list[TitleOption] = []
    seen: set[str] = set()
    for raw in draft.titles:
        t = clean_title(raw)
        if not t or t.casefold() in seen:
            continue
        seen.add(t.casefold())
        opt = TitleOption(t)
        if len(t) > limits.TITLE_MAX:
            opt.problems.append(f"Too long: {len(t)} of {limits.TITLE_MAX} characters.")
        if bad := unsupported_numbers(t, transcript):
            opt.problems.append(f"Not delivered: the transcript never says {', '.join(bad)}.")
        out.append(opt)
    return out[:TITLES]


def rate(options: list[TitleOption], ratings: Ratings, transcript: str) -> None:
    """Attach the model's ratings (an AI estimate) and check each title's quoted evidence."""
    by_n = {r.n: r for r in ratings.ratings}
    for i, opt in enumerate(options, 1):
        r = by_n.get(i)
        if r is None:
            opt.problems.append("Not rated by the model.")
            continue
        opt.scores = {d: getattr(r, d) for d in DIMENSIONS}
        opt.overall = round(sum(opt.scores.values()) / len(DIMENSIONS), 2)
        if r.quote and quote_found(r.quote, transcript):
            opt.quote = " ".join(r.quote.split())
        elif r.quote:
            opt.problems.append("Not delivered: the quoted passage isn't in the transcript.")
        else:
            opt.problems.append("Not delivered: no passage in the transcript delivers this title.")


def chapters(
    draft: Draft, segments: Sequence[Segment], duration: float
) -> tuple[list[limits.Chapter], list[str]]:
    """Chapters at the start of real segments. The first is moved to 0:00; chapters that would
    be shorter than YouTube's minimum are merged into the one before."""
    picked: dict[int, str] = {}
    for c in draft.chapters:
        title = " ".join(c.title.split()).strip(" .-")[:80]
        if 0 <= c.segment < len(segments) and title and c.segment not in picked:
            picked[c.segment] = title
    if not picked:
        return [], []
    ordered = sorted(picked.items())
    out = [limits.Chapter(0.0, ordered[0][1])]
    for idx, title in ordered[1:]:
        start = round(segments[idx].start, 2)
        if start - out[-1].start >= limits.CHAPTER_MIN_SECONDS:
            out.append(limits.Chapter(start, title))
    if out and duration - out[-1].start < limits.CHAPTER_MIN_SECONDS and len(out) > 1:
        out.pop()
    return out[:MAX_CHAPTERS], limits.chapter_problems(out[:MAX_CHAPTERS], duration)


def tags(raw: Sequence[str], transcript: str) -> list[str]:
    """Topic phrases whose words all occur in the transcript; generic tags dropped; within
    YouTube's character budget."""
    words = set(_norm(transcript).split())
    out: list[str] = []
    for t in raw:
        tag = " ".join(t.replace("#", " ").split()).strip(" ,.")[: limits.TAG_MAX]
        norm = _norm(tag)
        if not norm or norm.replace(" ", "") in GENERIC_TAGS or len(norm) < 2:
            continue
        if not all(w in words for w in norm.split()):
            continue
        if norm in {_norm(x) for x in out}:
            continue
        if limits.tags_length([*out, tag]) > limits.TAGS_TOTAL_MAX:
            break
        out.append(tag)
    return out[:MAX_TAGS]


def description(text: str, transcript: str) -> tuple[str, list[str]]:
    d = text.strip().replace("<", "").replace(">", "")[:DESCRIPTION_CHARS]
    problems = []
    if bad := unsupported_numbers(d, transcript):
        problems.append(f"Mentions numbers the transcript doesn't say: {', '.join(bad)}.")
    return d, problems
