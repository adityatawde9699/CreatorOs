"""Export a draft as Markdown, plain text or DOCX.

Citation markers ("[C4]", "[C4, C12]") become reference numbers in order of first use ("[1]",
"[1, 2]"). With `references`, a numbered list follows: document title, page, and the exact
source quote. Without it, the markers are removed.
"""

import io
import re
from dataclasses import dataclass
from typing import Literal

from docx import Document
from docx.shared import Pt
from docx.text.paragraph import Paragraph

from creatoros.content import citations
from creatoros.models.claims import ExtractedClaim

Format = Literal["markdown", "text", "docx"]
MEDIA_TYPES = {
    "markdown": "text/markdown; charset=utf-8",
    "text": "text/plain; charset=utf-8",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
EXTENSIONS = {"markdown": "md", "text": "txt", "docx": "docx"}

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$")
_INLINE = re.compile(r"\*\*(.+?)\*\*|__(.+?)__|\*(.+?)\*|_(.+?)_|`(.+?)`")


@dataclass
class Reference:
    number: int
    claim_number: int
    document_title: str
    page: int | None
    quote: str

    def text(self) -> str:
        where = self.document_title + (f", p. {self.page}" if self.page else "")
        return f"{where}. “{self.quote}”"


def renumber(
    body: str, claims: dict[int, ExtractedClaim], titles: dict[str, str], references: bool
) -> tuple[str, list[Reference]]:
    """The body with markers renumbered (or removed), and the references in order."""
    order: dict[int, int] = {}
    refs: list[Reference] = []
    out, last = [], 0
    for start, end, numbers in citations.markers(body):
        out.append(body[last:start])
        last = end
        known = [n for n in dict.fromkeys(numbers) if n in claims]
        for n in known:
            if n not in order:
                order[n] = len(order) + 1
                c = claims[n]
                refs.append(
                    Reference(order[n], n, titles.get(str(c.document_id), ""), c.page, c.quote)
                )
        if references and known:
            out.append("[" + ", ".join(str(order[n]) for n in known) + "]")
        elif out and out[-1].endswith(" "):
            out[-1] = out[-1][:-1]  # "trees cool cities [C1]." -> "trees cool cities."
    out.append(body[last:])
    return "".join(out), refs if references else []


def markdown(body: str, refs: list[Reference]) -> str:
    if not refs:
        return body.strip() + "\n"
    lines = [body.strip(), "", "## References", ""]
    lines += [f"{r.number}. {r.text()}" for r in refs]
    return "\n".join(lines) + "\n"


def plain(body: str, refs: list[Reference]) -> str:
    lines = []
    for line in body.strip().splitlines():
        heading = _HEADING.match(line)
        if heading:
            line = heading.group(2).upper() if len(heading.group(1)) == 1 else heading.group(2)
        bullet = _BULLET.match(line)
        if bullet:
            line = "- " + bullet.group(1)
        lines.append(_strip_inline(line))
    if refs:
        lines += ["", "References", ""] + [f"{r.number}. {r.text()}" for r in refs]
    return "\n".join(lines).strip() + "\n"


def docx(body: str, refs: list[Reference]) -> bytes:
    doc = Document()
    doc.styles["Normal"].font.size = Pt(11)
    paragraph: list[str] = []

    def flush() -> None:
        if paragraph:
            _runs(doc.add_paragraph(), " ".join(paragraph))
            paragraph.clear()

    for line in body.strip().splitlines():
        heading = _HEADING.match(line)
        bullet = _BULLET.match(line)
        if not line.strip():
            flush()
        elif heading:
            flush()
            level = len(heading.group(1))
            doc.add_heading(_strip_inline(heading.group(2)), level=0 if level == 1 else level - 1)
        elif bullet:
            flush()
            _runs(doc.add_paragraph(style="List Bullet"), bullet.group(1))
        else:
            paragraph.append(line.strip())
    flush()
    if refs:
        doc.add_heading("References", level=1)
        for r in refs:
            doc.add_paragraph(f"{r.number}. {r.text()}")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _strip_inline(text: str) -> str:
    return _INLINE.sub(lambda m: next(g for g in m.groups() if g is not None), text)


def _runs(p: Paragraph, text: str) -> None:
    """Add text to a DOCX paragraph, keeping **bold** and *italic*."""
    last = 0
    for m in _INLINE.finditer(text):
        p.add_run(text[last : m.start()])
        run = p.add_run(next(g for g in m.groups() if g is not None))
        run.bold = bool(m.group(1) or m.group(2))
        run.italic = bool(m.group(3) or m.group(4))
        last = m.end()
    p.add_run(text[last:])
