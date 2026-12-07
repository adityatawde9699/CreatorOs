"""What every document parser produces: an ordered list of structural blocks."""

from dataclasses import dataclass, field
from typing import Literal, Protocol

BlockKind = Literal["heading", "paragraph", "table"]


@dataclass(frozen=True)
class Block:
    kind: BlockKind
    text: str
    level: int = 0  # headings only: 1 is the top level
    page_start: int | None = None  # 1-based; None for formats without pages
    page_end: int | None = None


@dataclass
class ParsedDocument:
    blocks: list[Block]
    page_count: int | None = None
    title: str | None = None
    warnings: list[str] = field(default_factory=list)
    needs_ocr: bool = False  # scanned pages with no text layer: never silently "parsed" as empty


class ParseError(Exception):
    """The file could not be parsed (corrupt, encrypted, not really this format)."""


class DocumentParser(Protocol):
    name: str
    version: str

    def parse(self, path: str) -> ParsedDocument: ...
