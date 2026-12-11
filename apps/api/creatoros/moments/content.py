"""The model-facing half of moment detection: show the transcript in blocks with line ids and
ask which stretches would stand alone. Ids are validated; nothing else the model says
becomes a number."""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

from creatoros.ai.errors import ProviderOutputError
from creatoros.ai.gateway import AIGateway
from creatoros.ai.types import ChatMessage
from creatoros.moments.features import Sentence
from creatoros.moments.scoring import Pick
from creatoros.moments.settings import DetectionSettings
from creatoros.prompts import Prompt, load_prompt

log = logging.getLogger(__name__)
PROMPT_NAME, PROMPT_VERSION = "moment_ranking", "v1"
BLOCK_SECONDS = 240.0  # transcript shown per request
OVERLAP_SECONDS = 45.0  # so a stretch on a block edge is seen whole at least once
PER_BLOCK = 3
MAX_OUTPUT_TOKENS = 1500
STRENGTH = {"strong": 1.0, "moderate": 0.6}


class Choice(BaseModel):
    start: str
    end: str
    category: Literal["insight", "story", "humour", "hook"]
    strength: Literal["strong", "moderate"]
    title: str = Field(max_length=200)
    reason: str = Field(max_length=1000)


class Choices(BaseModel):
    moments: list[Choice]


def prompt() -> Prompt:
    return load_prompt(PROMPT_NAME, PROMPT_VERSION)


def blocks(items: Sequence[Sentence]) -> list[list[Sentence]]:
    """Overlapping stretches of about four minutes."""
    out: list[list[Sentence]] = []
    i = 0
    while i < len(items):
        block = [items[i]]
        j = i + 1
        while j < len(items) and items[j].end - items[i].start <= BLOCK_SECONDS:
            block.append(items[j])
            j += 1
        out.append(block)
        if j >= len(items):
            break
        # next block starts OVERLAP_SECONDS before this one ends, but always moves forward
        back = j
        while back - 1 > i + 1 and items[j - 1].end - items[back - 1].start < OVERLAP_SECONDS:
            back -= 1
        i = back
    return out


def _clock(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def render(block: Sequence[Sentence]) -> str:
    lines = [f'<line id="L{s.index}" t="{_clock(s.start)}">{s.text}</line>' for s in block]
    return "<transcript>\n" + "\n".join(lines) + "\n</transcript>"


def validate(
    choices: Sequence[Choice], block: Sequence[Sentence], s: DetectionSettings
) -> list[Pick]:
    """Keep choices whose ids are in the block, in order, and roughly the right length."""
    by_id = {f"L{x.index}": x for x in block}
    out: list[Pick] = []
    for c in choices:
        first, last = by_id.get(c.start.strip()), by_id.get(c.end.strip())
        if first is None or last is None or last.index < first.index:
            continue
        length = last.end - first.start
        if not (s.min_seconds * 0.5 <= length <= s.max_seconds * 1.5):
            continue
        out.append(
            Pick(
                first.index,
                last.index,
                STRENGTH[c.strength],
                c.category,
                " ".join(c.title.split())[:200],
                " ".join(c.reason.split())[:1000],
            )
        )
    return out


@dataclass
class Ranking:
    picks: list[Pick]
    blocks: int
    failed: int


def rank(
    gateway: AIGateway,
    items: Sequence[Sentence],
    s: DetectionSettings,
    on_block: Callable[[int, int], None],
) -> Ranking:
    p = prompt()
    system = p.render(
        per_block=str(PER_BLOCK),
        min_seconds=f"{s.min_seconds:g}",
        max_seconds=f"{s.max_seconds:g}",
    )
    parts = blocks(items)
    picks: list[Pick] = []
    failed = 0
    for n, block in enumerate(parts):
        try:
            done = gateway.generate(
                operation="media.moments",
                system=system,
                prompt=p,
                messages=[ChatMessage(role="user", content=render(block))],
                output=Choices,
                max_tokens=MAX_OUTPUT_TOKENS,
                temperature=0,
                cache=True,
            )
        except ProviderOutputError as exc:
            log.warning("moment ranking block unreadable: %s", exc)
            failed += 1
        else:
            assert done.parsed is not None
            picks.extend(validate(done.parsed.moments, block, s))
        on_block(n + 1, len(parts))
    return Ranking(picks, len(parts), failed)
