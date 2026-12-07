"""Structure-aware chunking: within one section, pack whole sentences into ~300-800 tokens.

Chunks never cross a section boundary, tables are chunked on their own, and every chunk is an
exact slice of the document text (`text[start:end]`).
"""

import re
from dataclasses import dataclass

from creatoros.sources.structure import Section, StructuredDocument

TARGET_TOKENS = 500
MAX_TOKENS = 800
MIN_TOKENS = 300

# Abbreviations after which a period does not end a sentence.
_ABBREVIATIONS = {
    "al",
    "e.g",
    "i.e",
    "etc",
    "fig",
    "figs",
    "eq",
    "eqs",
    "ref",
    "refs",
    "no",
    "nos",
    "vol",
    "pp",
    "p",
    "vs",
    "dr",
    "mr",
    "mrs",
    "ms",
    "prof",
    "st",
    "approx",
    "cf",
    "ca",
    "sec",
    "ch",
    "tab",
    "u.s",
    "u.k",
    "jan",
    "feb",
    "mar",
    "apr",
    "jun",
    "jul",
    "aug",
    "sep",
    "sept",
    "oct",
    "nov",
    "dec",
    "inc",
    "ltd",
    "co",
    "corp",
    "jr",
    "sr",
    "resp",
    "est",
    "min",
    "max",
}
_BOUNDARY = re.compile(r"[.!?][\"'”’)\]]*\s+(?=[\"'“‘(\[]?[A-Z0-9])")  # noqa: RUF001


def estimate_tokens(text: str) -> int:
    """Deterministic estimate (about 4 characters per token for English prose)."""
    return max(1, round(len(text) / 4))


@dataclass(frozen=True)
class Chunk:
    section: int
    kind: str  # text | table
    start: int
    end: int
    tokens: int


def sentence_spans(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Sentence boundaries within text[start:end], as absolute offsets."""
    spans: list[tuple[int, int]] = []
    cursor = start
    for match in _BOUNDARY.finditer(text, start, end):
        before = text[cursor : match.start() + 1]
        word = re.search(r"([A-Za-z][A-Za-z.]*)\.$", before)
        if word and (word.group(1).lower() in _ABBREVIATIONS or len(word.group(1)) == 1):
            continue  # "et al.", "Fig.", an initial like "J."
        stop = match.end()
        while stop > cursor and text[stop - 1].isspace():
            stop -= 1
        spans.append((cursor, stop))
        cursor = match.end()
    if cursor < end:
        spans.append((cursor, end))
    return [(a, b) for a, b in spans if text[a:b].strip()]


def _split_long(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Break a single over-long span at whitespace so each piece fits MAX_TOKENS."""
    pieces: list[tuple[int, int]] = []
    limit = MAX_TOKENS * 4
    while end - start > limit:
        cut = text.rfind(" ", start, start + limit)
        if cut <= start:
            cut = start + limit
        pieces.append((start, cut))
        start = cut + 1 if text[cut : cut + 1] == " " else cut
    pieces.append((start, end))
    return pieces


def _units(doc: StructuredDocument, section: Section) -> list[tuple[str, int, int]]:
    units: list[tuple[str, int, int]] = []
    for seg in section.segments:
        if seg.kind == "table":
            rows = [m.span() for m in re.finditer(r"[^\n]+", doc.text[seg.start : seg.end])]
            if estimate_tokens(doc.text[seg.start : seg.end]) <= MAX_TOKENS:
                units.append(("table", seg.start, seg.end))
            else:
                units += [("table", seg.start + a, seg.start + b) for a, b in rows]
            continue
        for a, b in sentence_spans(doc.text, seg.start, seg.end):
            units += [("text", x, y) for x, y in _split_long(doc.text, a, b)]
    return units


def _emit(doc: StructuredDocument, section: Section, units: list[tuple[str, int, int]]) -> Chunk:
    start, end = units[0][1], units[-1][2]
    return Chunk(section.ordinal, units[0][0], start, end, estimate_tokens(doc.text[start:end]))


def chunk(doc: StructuredDocument) -> list[Chunk]:
    chunks: list[Chunk] = []
    for section in doc.sections:
        first_in_section = len(chunks)
        current: list[tuple[str, int, int]] = []
        for kind, a, b in _units(doc, section):
            if current:
                size = estimate_tokens(doc.text[current[0][1] : current[-1][2]])
                grown = estimate_tokens(doc.text[current[0][1] : b])
                if kind != current[0][0] or grown > MAX_TOKENS or size >= TARGET_TOKENS:
                    chunks.append(_emit(doc, section, current))
                    current = []
            current.append((kind, a, b))
        if current:
            chunks.append(_emit(doc, section, current))
        # Fold a short final text chunk into the previous one when it still fits.
        if len(chunks) - first_in_section >= 2:
            last, prev = chunks[-1], chunks[-2]
            merged = estimate_tokens(doc.text[prev.start : last.end])
            small = last.tokens < MIN_TOKENS and merged <= MAX_TOKENS
            if last.kind == prev.kind == "text" and small:
                chunks[-2:] = [Chunk(section.ordinal, "text", prev.start, last.end, merged)]
    return chunks
