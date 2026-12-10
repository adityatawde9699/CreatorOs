"""Split a draft into sentences with their offsets and citation markers."""

import re
from dataclasses import dataclass

from creatoros.content import citations

_HEADING = re.compile(r"^\s*#{1,6}\s")
_LIST_MARKER = re.compile(r"^\s*(?:\d+[.)]|[-*+])\s+")
_BOUNDARY = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[*])|\n+")
# Script cues and labels that carry no claim: "[Music]", "Host:", "Slide 3".
_CUE = re.compile(r"^\s*(?:\[[^\]C][^\]]*\]|\(?[A-Z][\w ]{0,20}\)?:\s*$|slide \d+\W*$)", re.I)


@dataclass(frozen=True)
class Sentence:
    index: int
    start: int
    end: int
    text: str  # as written, markers included
    cited: tuple[int, ...]  # claim numbers in its markers, in order

    @property
    def plain(self) -> str:
        """The sentence without markers, list bullets or Markdown emphasis."""
        bare = citations.MARKER_GROUP.sub("", self.text)
        bare = _LIST_MARKER.sub("", bare).replace("**", "").replace("__", "")
        return re.sub(r"\s+([.,;:!?])", r"\1", re.sub(r"\s+", " ", bare)).strip()

    @property
    def is_question(self) -> bool:
        return self.plain.endswith("?")


def split(body: str) -> list[Sentence]:
    """Sentences in order. Headings, cues and blank lines are not sentences."""
    out: list[Sentence] = []
    pos = 0
    for part in _BOUNDARY.split(body):
        start = body.find(part, pos) if part else pos
        pos = start + len(part)
        text = part.strip()
        if not text or _HEADING.match(text) or _CUE.match(text):
            continue
        if not re.search(r"[A-Za-z]{2}", citations.MARKER_GROUP.sub("", text)):
            continue
        lead = len(part) - len(part.lstrip())
        cited = tuple(n for _s, _e, nums in citations.markers(text) for n in nums)
        out.append(Sentence(len(out), start + lead, start + lead + len(text), text, cited))
    return out
