"""A clip's title, description and hashtags, written by the model from that clip's transcript
only, then checked in code: numbers must appear in the transcript, hashtags must be made of its
words, and generic tags are dropped."""

import re
from collections.abc import Sequence

from pydantic import BaseModel, Field

from creatoros.prompts import Prompt, load_prompt

PROMPT_NAME, PROMPT_VERSION = "clip_metadata", "v1"
TITLE_WORDS = 10
TITLE_CHARS = 100
DESCRIPTION_CHARS = 300
MAX_HASHTAGS = 5
MAX_OUTPUT_TOKENS = 600
GENERIC_TAGS = {
    "viral",
    "fyp",
    "foryou",
    "foryoupage",
    "trending",
    "explore",
    "shorts",
    "reels",
    "tiktok",
    "video",
    "clip",
    "podcast",
    "subscribe",
    "follow",
    "like",
}

_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_CAMEL = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+")


class Draft(BaseModel):
    title: str = Field(max_length=300)
    description: str = Field(max_length=1500)
    hashtags: list[str] = Field(max_length=20)


class MetadataError(Exception):
    """The model's draft broke a rule that can't be repaired; the message is safe to show."""


def prompt() -> Prompt:
    return load_prompt(PROMPT_NAME, PROMPT_VERSION)


def transcript_text(words: Sequence[dict[str, object]], start: float, end: float) -> str:
    return " ".join(
        str(w["w"]).strip()
        for w in words
        if float(w["e"]) > start and float(w["s"]) < end  # type: ignore[arg-type]
    ).strip()


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in _NUMBER.findall(text)}


def unsupported_numbers(text: str, source: str) -> list[str]:
    """Numbers in `text` that the transcript never says (as digits)."""
    known = _numbers(source)
    return sorted(n for n in _numbers(text) if n not in known)


def _tag_words(tag: str) -> list[str]:
    parts = _CAMEL.findall(tag) if not tag.islower() else [tag]
    return [p.lower() for p in parts if p]


def hashtags(tags: Sequence[str], source: str) -> list[str]:
    """Keep tags whose words all occur in the transcript (a tag may join two words, as in
    `UrbanHeat`); drop generic ones and duplicates; at most MAX_HASHTAGS."""
    vocab = {w.lower() for w in _WORD.findall(source)}
    out: list[str] = []
    seen: set[str] = set()
    for raw in tags:
        tag = "".join(_WORD.findall(raw.lstrip("#")))
        key = tag.lower()
        if not tag or key in GENERIC_TAGS or key in seen or len(tag) > 40:
            continue
        words = _tag_words(tag)
        ok = all(w in vocab for w in words) or key in vocab
        if ok and len(words) <= 3:
            out.append(tag)
            seen.add(key)
        if len(out) == MAX_HASHTAGS:
            break
    return out


def clean(draft: Draft, source: str) -> Draft:
    """Apply the checks. Unsupported numbers can't be fixed by trimming, so they fail."""
    title = " ".join(draft.title.split()).strip(" \"'")
    description = " ".join(draft.description.split())
    if not title or not description:
        raise MetadataError("The model returned an empty title or description.")
    words = title.split()
    if len(words) > TITLE_WORDS:
        title = " ".join(words[:TITLE_WORDS])
    title = title[:TITLE_CHARS]
    if len(description) > DESCRIPTION_CHARS:
        cut = description[:DESCRIPTION_CHARS]
        description = cut[: cut.rfind(" ")] if " " in cut else cut
    bad = unsupported_numbers(f"{title} {description}", source)
    if bad:
        raise MetadataError(
            "The draft used numbers the clip never says: " + ", ".join(bad[:5]) + "."
        )
    return Draft(title=title, description=description, hashtags=hashtags(draft.hashtags, source))
