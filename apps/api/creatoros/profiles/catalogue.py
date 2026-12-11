"""The fields of the creator, brand and audience profiles. Fixed in code so every value is
validated and later features (packaging, recommendations) can rely on the keys."""

import re
from dataclasses import dataclass, field
from typing import Literal

Kind = Literal["text", "long_text", "list", "choice", "choices", "colours", "image"]

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    kind: Kind
    help: str = ""
    max_chars: int = 120  # per item for lists
    max_items: int = 1
    choices: tuple[str, ...] = field(default=())


@dataclass(frozen=True)
class Profile:
    id: Literal["creator", "brand", "audience"]
    name: str
    help: str
    fields: tuple[Field, ...]


PLATFORMS = (
    "YouTube",
    "YouTube Shorts",
    "TikTok",
    "Instagram",
    "LinkedIn",
    "X",
    "Podcast",
    "Newsletter",
    "Blog",
)

PROFILES: tuple[Profile, ...] = (
    Profile(
        "creator",
        "Creator",
        "Who makes the content and how they sound.",
        (
            Field("display_name", "Name you publish under", "text", max_chars=80),
            Field("niche", "Niche", "text", "One line: what the channel is about."),
            Field("topics", "Topics you cover", "list", max_chars=60, max_items=12),
            Field("avoid_topics", "Topics you won't cover", "list", max_chars=60, max_items=12),
            Field(
                "voice",
                "How you sound",
                "long_text",
                "Tone, phrases you use or avoid, how formal you are.",
                max_chars=600,
            ),
            Field("expertise", "Your background", "long_text", max_chars=600),
            Field("languages", "Languages", "list", max_chars=40, max_items=6),
            Field("platforms", "Where you publish", "choices", choices=PLATFORMS, max_items=9),
            Field("cadence", "How often you publish", "text", "For example: 1 video a week.", 80),
        ),
    ),
    Profile(
        "brand",
        "Brand",
        "How packaging should look. Used for thumbnails and captions.",
        (
            Field(
                "colours",
                "Brand colours",
                "colours",
                "Hex colours, main colour first.",
                max_chars=7,
                max_items=8,
            ),
            Field("heading_font", "Heading font", "text", max_chars=60),
            Field("body_font", "Body font", "text", max_chars=60),
            Field("logo", "Logo", "image", "An image uploaded under Files."),
            Field("tagline", "Tagline", "text"),
            Field("visual_style", "Visual style", "long_text", max_chars=400),
        ),
    ),
    Profile(
        "audience",
        "Audience",
        "Who watches. Mark anything you haven't checked as a guess.",
        (
            Field("description", "Who they are", "long_text", max_chars=600),
            Field("age_range", "Age range", "text", max_chars=40),
            Field("regions", "Where they are", "list", max_chars=60, max_items=10),
            Field("interests", "Interests", "list", max_chars=60, max_items=15),
            Field(
                "knowledge_level",
                "How much they already know",
                "choice",
                choices=("Beginner", "Intermediate", "Expert", "Mixed"),
            ),
            Field("wants", "What they come for", "long_text", max_chars=600),
            Field("pain_points", "Problems they have", "list", max_chars=120, max_items=10),
        ),
    ),
)


class ValueError_(ValueError):
    pass


def field_of(profile: str, key: str) -> Field:
    for p in PROFILES:
        if p.id == profile:
            for f in p.fields:
                if f.key == key:
                    return f
    raise ValueError_(f"Unknown profile field {profile}.{key}.")


def clean(f: Field, value: object) -> object:
    """Validate and normalise a value for a field; raises ValueError_ with a readable message."""
    if f.kind in ("text", "long_text", "choice", "image"):
        if not isinstance(value, str) or not value.strip():
            raise ValueError_(f"{f.label}: enter a value.")
        text = " ".join(value.split()) if f.kind != "long_text" else value.strip()
        if len(text) > f.max_chars and f.kind != "image":
            raise ValueError_(f"{f.label}: at most {f.max_chars} characters.")
        if f.kind == "choice" and text not in f.choices:
            raise ValueError_(f"{f.label}: choose one of {', '.join(f.choices)}.")
        return text
    if not isinstance(value, list) or not value:
        raise ValueError_(f"{f.label}: add at least one item.")
    items: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError_(f"{f.label}: items can't be empty.")
        text = " ".join(item.split())
        if len(text) > f.max_chars:
            raise ValueError_(f"{f.label}: each item at most {f.max_chars} characters.")
        if f.kind == "colours":
            if not HEX.match(text):
                raise ValueError_(f"{f.label}: {text!r} is not a colour like #1A2B3C.")
            text = text.upper()
        if f.kind == "choices" and text not in f.choices:
            raise ValueError_(f"{f.label}: {text!r} is not one of the options.")
        if text.casefold() not in {i.casefold() for i in items}:
            items.append(text)
    if len(items) > f.max_items:
        raise ValueError_(f"{f.label}: at most {f.max_items} items.")
    return items
