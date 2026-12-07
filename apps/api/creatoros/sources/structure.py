"""Turns parsed blocks into one normalised text with sections and page offsets.

Everything downstream (chunks, claims, quotes) points into this text by character offsets, so
`text[start:end]` is always the exact passage.
"""

import re
from bisect import bisect_right
from dataclasses import dataclass, field

from creatoros.sources.parsers.types import Block, ParsedDocument

SEPARATOR = "\n\n"
_SENTENCE_END = re.compile(r"[.!?:;][\"'”’)\]]*$")  # noqa: RUF001


@dataclass
class Segment:
    kind: str  # paragraph | table
    start: int
    end: int


@dataclass
class Section:
    ordinal: int
    level: int  # 0 for text before the first heading
    heading: str | None
    path: list[str]
    parent: int | None
    start: int  # heading start (or body start)
    end: int  # where the next heading begins
    body_start: int
    segments: list[Segment] = field(default_factory=list)
    page_start: int | None = None
    page_end: int | None = None


@dataclass
class StructuredDocument:
    text: str
    sections: list[Section]
    page_offsets: list[int] | None  # page_offsets[i] = offset where page i+1 starts

    def page_at(self, offset: int) -> int | None:
        if self.page_offsets is None:
            return None
        return max(1, bisect_right(self.page_offsets, offset))


def _continues(previous: Block, block: Block) -> bool:
    """A paragraph broken by a column or page break, mid-sentence."""
    return (
        previous.kind == block.kind == "paragraph"
        and not _SENTENCE_END.search(previous.text)
        and block.text[:1].islower()
    )


def build(parsed: ParsedDocument) -> StructuredDocument:
    blocks = parsed.blocks
    headings = [b for b in blocks if b.kind == "heading"]
    # A single top-level heading at the start is the document title, not a parent of everything.
    # Only blocks on its own page may precede it (nothing may, in unpaged text).
    title_block: Block | None = None
    if headings:
        top = min(h.level for h in headings)
        tops = [h for h in headings if h.level == top]
        candidate = tops[0]
        before = blocks[: next(i for i, b in enumerate(blocks) if b is candidate)]
        first_page = candidate.page_start is not None and all(
            b.page_start == candidate.page_start for b in before
        )
        if len(tops) == 1 and (not before or first_page):
            title_block = candidate

    paged = parsed.page_count is not None
    page_offsets: list[int] = []
    text = ""
    sections: list[Section] = []
    stack: list[Section] = []
    previous: Block | None = None

    def mark_page(page: int | None, offset: int) -> None:
        if paged and page is not None:
            while len(page_offsets) < page:
                page_offsets.append(offset)

    def open_section(level: int, heading: str | None, start: int, body_start: int) -> Section:
        while stack and stack[-1].level >= level:
            stack.pop()
        parent = stack[-1] if stack else None
        path = ([*parent.path] if parent else []) + ([heading] if heading else [])
        section = Section(
            ordinal=len(sections),
            level=level,
            heading=heading,
            path=path,
            parent=parent.ordinal if parent else None,
            start=start,
            end=start,
            body_start=body_start,
        )
        sections.append(section)
        if heading is not None:
            stack.append(section)
        return section

    current: Section | None = None
    for block in blocks:
        if block.kind == "heading":
            if text:
                text += SEPARATOR
            start = len(text)
            mark_page(block.page_start, start)
            text += block.text
            if block is title_block:
                current = open_section(0, block.text, start, len(text) + len(SEPARATOR))
                current.path = []  # the title is not part of every passage's heading path
                stack.clear()
            else:
                current = open_section(block.level, block.text, start, len(text) + len(SEPARATOR))
            previous = block
            continue
        if current is None:
            current = open_section(0, None, len(text), len(text))
        if previous is not None and _continues(previous, block) and current.segments:
            mark_page(block.page_start, len(text) + 1)
            text += " " + block.text
            current.segments[-1].end = len(text)
        else:
            if text:
                text += SEPARATOR
            start = len(text)
            mark_page(block.page_start, start)
            text += block.text
            current.segments.append(Segment(block.kind, start, len(text)))
        previous = block

    for i, section in enumerate(sections):
        section.end = sections[i + 1].start if i + 1 < len(sections) else len(text)
        section.body_start = min(section.body_start, section.end)
    if paged:
        mark_page(parsed.page_count, len(text))
    doc = StructuredDocument(
        text=text, sections=sections, page_offsets=page_offsets if paged else None
    )
    for section in sections:
        section.page_start = doc.page_at(section.start)
        section.page_end = doc.page_at(max(section.start, section.end - 1))
    return doc
