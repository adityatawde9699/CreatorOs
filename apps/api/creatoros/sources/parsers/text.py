"""Plain text and Markdown. Markdown ATX headings (`#`) and pipe tables keep their structure."""

import re

from creatoros.sources.parsers.types import Block, ParsedDocument, ParseError

_ATX = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE = re.compile(r"^(```|~~~)")
_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8-sig") as f:
            return f.read()
    except UnicodeDecodeError as exc:
        raise ParseError("The file is not valid UTF-8 text.") from exc


def _paragraphs(text: str) -> list[Block]:
    return [
        Block("paragraph", " ".join(part.split()))
        for part in re.split(r"\n\s*\n", text)
        if part.strip()
    ]


class PlainTextParser:
    name = "text"
    version = "1"

    def parse(self, path: str) -> ParsedDocument:
        return ParsedDocument(blocks=_paragraphs(_read(path)))


class MarkdownParser:
    name = "markdown"
    version = "1"

    def parse(self, path: str) -> ParsedDocument:
        blocks: list[Block] = []
        buffer: list[str] = []
        table: list[str] = []
        in_fence = False

        def flush() -> None:
            if buffer:
                blocks.extend(_paragraphs("\n".join(buffer)))
                buffer.clear()
            if table:
                blocks.append(Block("table", "\n".join(row.strip() for row in table)))
                table.clear()

        for line in _read(path).splitlines():
            if _FENCE.match(line.strip()):
                in_fence = not in_fence
                continue  # code is kept as text; fences themselves are dropped
            heading = None if in_fence else _ATX.match(line)
            if heading:
                flush()
                blocks.append(
                    Block("heading", heading.group(2).strip(), level=len(heading.group(1)))
                )
            elif not in_fence and _TABLE_ROW.match(line):
                if buffer:
                    flush()
                table.append(line)
            else:
                if table:
                    flush()
                buffer.append(line)
        flush()
        title = next((b.text for b in blocks if b.kind == "heading" and b.level == 1), None)
        return ParsedDocument(blocks=blocks, title=title)
