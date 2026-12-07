"""Word documents: headings from paragraph styles (Title, Heading 1-9), tables as Markdown."""

import re
import zipfile

import docx
from docx.document import Document as DocxDocument
from docx.opc.exceptions import PackageNotFoundError
from docx.table import Table
from docx.text.paragraph import Paragraph
from lxml.etree import XMLSyntaxError

from creatoros.sources.parsers.tables import to_markdown
from creatoros.sources.parsers.types import Block, ParsedDocument, ParseError

_HEADING_STYLE = re.compile(r"^heading\s*(\d)$", re.IGNORECASE)


def _heading_level(paragraph: Paragraph) -> int | None:
    style = paragraph.style
    while style is not None:  # custom styles often inherit from "Heading N"
        name = (style.name or "").strip()
        if name.lower() == "title":
            return 1
        match = _HEADING_STYLE.match(name)
        if match:
            return int(match.group(1)) + 1  # Title is level 1, so Heading 1 is level 2
        style = style.base_style
    return None


class DocxParser:
    name = "python-docx"
    version = "1"

    def parse(self, path: str) -> ParsedDocument:
        try:
            document: DocxDocument = docx.Document(path)
        except (
            zipfile.BadZipFile,
            PackageNotFoundError,
            XMLSyntaxError,
            KeyError,
            ValueError,
        ) as exc:
            raise ParseError("The file is not a readable Word document.") from exc
        blocks: list[Block] = []
        title = (document.core_properties.title or "").strip() or None
        for item in document.iter_inner_content():
            if isinstance(item, Table):
                rows = [[" ".join(cell.text.split()) for cell in row.cells] for row in item.rows]
                markdown = to_markdown(rows)
                if markdown:
                    blocks.append(Block("table", markdown))
                continue
            text = " ".join(item.text.split())
            if not text:
                continue
            level = _heading_level(item)
            blocks.append(
                Block("heading", text, level=level) if level else Block("paragraph", text)
            )
        if title is None:
            title = next((b.text for b in blocks if b.kind == "heading"), None)
        # A Title-styled heading is only level 1 if present; shift levels so the top one is 1.
        levels = sorted({b.level for b in blocks if b.kind == "heading"})
        if levels and levels[0] > 1:
            shift = levels[0] - 1
            blocks = [
                Block(b.kind, b.text, b.level - shift) if b.kind == "heading" else b for b in blocks
            ]
        return ParsedDocument(blocks=blocks, title=title)
