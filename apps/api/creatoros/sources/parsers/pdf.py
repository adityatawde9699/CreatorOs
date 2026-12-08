"""PDF parsing with pdfplumber (MIT).

Layout is reconstructed from word positions and fonts:
- two-column pages are detected by a consistent vertical gutter and read column by column;
- running headers, footers and page numbers that repeat across pages are dropped;
- headings are lines set larger than the body text, or short bold / numbered / all-caps lines;
- ruled tables become Markdown tables;
- pages with images but no text layer are reported as needing OCR, never silently empty.
"""

import itertools
import re
import statistics
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import pdfplumber
from pdfminer.pdfdocument import PDFPasswordIncorrect
from pdfplumber.utils.exceptions import PdfminerException

from creatoros.sources.parsers.tables import to_markdown
from creatoros.sources.parsers.types import Block, ParsedDocument, ParseError

MARGIN = 0.07  # top/bottom fraction of the page where running headers and footers live
WORD_GAP_RATIO = 0.15  # a gap wider than this fraction of the font size separates words
MIN_GUTTER = 9.0  # points; narrower gaps are word spacing, not a column gutter
LIGATURES = str.maketrans(
    {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st"}
)
# "Medi" is the bold weight in URW/Nimbus fonts (common in LaTeX papers); "Medium" is not bold.
_BOLD = re.compile(r"bold|black|heavy|semibold|demi|medi(?!um)|[-,]bd\b", re.IGNORECASE)
_NUMBERED = re.compile(r"^(\d+(?:\.\d+)*)\.?\s+\S")
_ROMAN = re.compile(r"^[IVX]+\.\s+\S")
_PROSE_WORD = re.compile(r"[a-z]{4,}")  # real sentences always contain some
_DATA = re.compile(r"\d+\.\d+|\d{2,}")  # numbers in unruled table rows: evidence, keep them
_CID = re.compile(r"\(cid:\d+\)")  # a glyph pdfminer could not map to a character
# Wide digit spacing makes pdfplumber emit "3 . 5" for 3.5; a dot spaced on both sides between
# digits is never prose, so it is re-joined (claim checks compare numbers exactly).
_SPACED_DECIMAL = re.compile(r"(?<=\d) \. (?=\d)")
_PAGE_NUMBER = re.compile(r"^(page\s+)?\d+(\s+(of|/)\s+\d+)?$", re.IGNORECASE)


@dataclass
class Line:
    page: int
    top: float
    x0: float
    x1: float
    size: float
    bold: bool
    text: str
    column: int = 0  # 0 full width, 1 left, 2 right
    table: str | None = None  # Markdown, when this "line" stands for a whole table
    in_margin: bool = False
    page_width: float = 0.0


@dataclass
class _Page:
    number: int
    lines: list[Line] = field(default_factory=list)
    scanned: bool = False


def _words_to_line(page: int, words: list[dict[str, Any]], height: float, width: float) -> Line:
    words = sorted(words, key=lambda w: w["x0"])
    sizes = [float(w["size"]) for w in words]
    top = min(float(w["top"]) for w in words)
    return Line(
        page=page,
        top=top,
        x0=float(words[0]["x0"]),
        x1=max(float(w["x1"]) for w in words),
        size=statistics.median(sizes),
        bold=all(_BOLD.search(str(w.get("fontname", ""))) for w in words),
        text=" ".join(str(w["text"]) for w in words).translate(LIGATURES),
        in_margin=top < height * MARGIN or top > height * (1 - MARGIN),
        page_width=width,
    )


def _rows(words: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Group words into visual rows by their vertical position."""
    rows: list[list[dict[str, Any]]] = []
    for w in sorted(words, key=lambda w: (float(w["top"]), float(w["x0"]))):
        if rows and abs(float(w["top"]) - float(rows[-1][0]["top"])) <= 2.5:
            rows[-1].append(w)
        else:
            rows.append([w])
    return rows


def _find_gutter(rows: list[list[dict[str, Any]]], width: float) -> float | None:
    """x of a column gutter in the middle of the page, if the page has two text columns.

    A gutter is a position that many rows leave empty, with text on both sides separated by
    more than word spacing, or only to its right; rows that a word crosses count against it.
    Full-width rows (titles, abstracts, wide tables) are then handled one by one in
    `_split_row`.
    """
    if len(rows) < 4:
        return None
    scores: list[tuple[float, int, int]] = []  # (x, split rows, crossing rows)
    for step in range(int(width * 0.3), int(width * 0.7), 2):
        x = float(step)
        split = crossing = 0
        for row in rows:
            left = [w["x1"] for w in row if w["x1"] < x]
            right = [w["x0"] for w in row if w["x0"] > x]
            if len(left) + len(right) != len(row):
                crossing += 1  # a word crosses x
            elif left and right:
                split += min(right) - max(left) >= MIN_GUTTER
            elif right:
                split += 1  # a row that starts right of the middle: right-column text
        scores.append((x, split, crossing))
    # The gutter is the widest band of positions that the fewest rows cross.
    fewest = min(c for _, _, c in scores)
    runs: list[list[tuple[float, int, int]]] = []
    for item in scores:
        if item[2] == fewest:
            if runs and item[0] - runs[-1][-1][0] <= 2:
                runs[-1].append(item)
            else:
                runs.append([item])
    middle = width / 2
    widest = max(runs, key=lambda r: (len(r), -abs(r[len(r) // 2][0] - middle)))
    x, split, crossing = widest[len(widest) // 2]
    # Single-column pages have almost no gutter rows and many crossing rows.
    return x if split >= max(3, len(rows) * 0.15) and 2 * split >= crossing else None


def _split_row(row: list[dict[str, Any]], gutter: float) -> list[tuple[int, list[dict[str, Any]]]]:
    left = [w for w in row if w["x1"] < gutter]
    right = [w for w in row if w["x0"] > gutter]
    if len(left) + len(right) < len(row):
        return [(0, row)]  # a word crosses the gutter: a full-width line
    if left and right:
        gap = min(w["x0"] for w in right) - max(w["x1"] for w in left)
        if gap < MIN_GUTTER:
            return [(0, row)]
    return [(c, ws) for c, ws in ((1, left), (2, right)) if ws]


def _reading_order(lines: list[Line]) -> list[Line]:
    """Full-width lines in place; runs of column lines as left column, then right column."""
    ordered: list[Line] = []
    run: list[Line] = []
    for line in sorted(lines, key=lambda ln: (ln.top, ln.x0)):
        if line.column == 0:
            ordered += sorted(run, key=lambda ln: (ln.column, ln.top))
            run = []
            ordered.append(line)
        else:
            run.append(line)
    return ordered + sorted(run, key=lambda ln: (ln.column, ln.top))


def _is_real_table(rows: list[list[str | None]]) -> bool:
    """Ruled figures and boxes also look like tables; real ones have rows, columns and text."""
    if len(rows) < 2 or max((len(r) for r in rows), default=0) < 2:
        return False
    cells = [c for r in rows for c in r]
    return sum(bool((c or "").strip()) for c in cells) >= len(cells) * 0.5


def _page_lines(page: Any, number: int) -> _Page:
    height, width = float(page.height), float(page.width)
    tables = [(t, rows) for t in page.find_tables() if _is_real_table(rows := t.extract())]
    boxes = [t.bbox for t, _ in tables]

    def in_table(w: dict[str, Any]) -> bool:
        cx, cy = (w["x0"] + w["x1"]) / 2, (w["top"] + w["bottom"]) / 2
        return any(x0 <= cx <= x1 and top <= cy <= bottom for x0, top, x1, bottom in boxes)

    words = [
        w
        for w in page.extract_words(
            extra_attrs=["size", "fontname"],
            keep_blank_chars=False,
            x_tolerance_ratio=WORD_GAP_RATIO,
        )
        if w.get("upright", True) and not in_table(w)  # rotated text: margin stamps, labels
    ]
    result = _Page(number)
    if not words and not tables:
        image_area = sum(
            max(0.0, float(i["x1"]) - float(i["x0"]))
            * max(0.0, float(i["bottom"]) - float(i["top"]))
            for i in page.images
        )
        result.scanned = image_area > 0.3 * width * height
        return result

    rows = _rows(words)
    body_rows = [r for r in rows if height * MARGIN <= r[0]["top"] <= height * (1 - MARGIN)]
    gutter = _find_gutter(body_rows, width)
    for row in rows:
        parts = _split_row(row, gutter) if gutter is not None else [(0, row)]
        for column, ws in parts:
            line = _words_to_line(number, ws, height, width)
            line.column = column
            result.lines.append(line)
    for table, table_rows in tables:
        markdown = to_markdown(table_rows)
        if not markdown:
            continue
        x0, top, x1, _ = table.bbox
        column = 0
        if gutter is not None and x1 < gutter:
            column = 1
        elif gutter is not None and x0 > gutter:
            column = 2
        result.lines.append(
            Line(number, float(top), float(x0), float(x1), 0.0, False, "", column, markdown)
        )
    result.lines = _reading_order(result.lines)
    return result


def _strip_running_text(pages: list[_Page]) -> None:
    """Drop margin lines that repeat on many pages (running heads, footers) and page numbers."""

    def key(line: Line) -> str:
        return re.sub(r"\d+", "#", line.text.lower()).strip()

    counts = Counter(key(ln) for p in pages for ln in p.lines if ln.in_margin and ln.table is None)
    threshold = max(2, int(len(pages) * 0.4))
    for p in pages:
        p.lines = [
            ln
            for ln in p.lines
            if ln.table is not None
            or not ln.in_margin
            or (counts[key(ln)] < threshold and not _PAGE_NUMBER.match(ln.text.strip()))
        ]


def _body_size(pages: list[_Page]) -> float:
    weights: Counter[float] = Counter()
    for p in pages:
        for ln in p.lines:
            if ln.table is None:
                weights[round(ln.size * 2) / 2] += len(ln.text)
    return weights.most_common(1)[0][0] if weights else 10.0


Edges = dict[int, tuple[float, float]]


def _column_edges(pages: list[_Page], body: float) -> Edges:
    """Most common left and right edge of body text in each column (0 full width, 1, 2)."""
    lefts: dict[int, Counter[int]] = {}
    rights: dict[int, Counter[int]] = {}
    for p in pages:
        for ln in p.lines:
            if ln.table is None and abs(ln.size - body) < 0.6:
                lefts.setdefault(ln.column, Counter())[round(ln.x0)] += 1
                rights.setdefault(ln.column, Counter())[round(ln.x1)] += 1
    return {
        col: (float(lefts[col].most_common(1)[0][0]), float(rights[col].most_common(1)[0][0]))
        for col in lefts
    }


def _aligned(line: Line, edges: Edges) -> bool:
    """Starts at a column's left edge or is centred in it (figure labels are neither)."""
    if line.column not in edges:
        return True
    left, right = edges[line.column]
    middle = line.page_width / 2 if line.column == 0 else (left + right) / 2
    centred = abs((line.x0 + line.x1) / 2 - middle) <= 8
    return abs(line.x0 - left) <= 4 or centred


def _is_heading(line: Line, body: float, edges: Edges) -> bool:
    text = line.text.strip()
    words = text.split()
    if line.table is not None or not any(c.isalpha() for c in text) or len(text) > 160:
        return False
    if _PAGE_NUMBER.match(text) or not _aligned(line, edges):
        return False
    if line.size >= body * 1.15 and len(words) <= 20:
        return True
    if line.size < body - 0.6:
        return False
    numbered = bool(_NUMBERED.match(text) or _ROMAN.match(text))
    if line.bold and len(words) <= 12 and not text.endswith((".", ",", ";")):
        return True
    if numbered and line.bold:
        return True
    letters = [c for c in text if c.isalpha()]
    return 1 <= len(words) <= 6 and len(letters) >= 4 and text.upper() == text


def _heading_levels(headings: list[Line]) -> dict[int, int]:
    """Map id(line) -> level: larger type ranks higher; numbering depth refines the level."""
    styles = sorted(
        {(round(h.size * 2) / 2, h.bold) for h in headings}, key=lambda s: (-s[0], not s[1])
    )
    rank = {s: i + 1 for i, s in enumerate(styles)}
    levels: dict[int, int] = {}
    numbered_base: int | None = None
    for h in headings:
        r = rank[(round(h.size * 2) / 2, h.bold)]
        match = _NUMBERED.match(h.text.strip())
        if match:
            depth = match.group(1).count(".") + 1
            if numbered_base is None:
                numbered_base = r - (depth - 1)
            levels[id(h)] = max(1, numbered_base + depth - 1)
        else:
            levels[id(h)] = r
    used = sorted(set(levels.values()))
    compact = {lvl: i + 1 for i, lvl in enumerate(used)}
    return {k: compact[v] for k, v in levels.items()}


def _join(lines: list[str]) -> str:
    text = ""
    for line in lines:
        line = _SPACED_DECIMAL.sub(".", line.strip())
        if not text:
            text = line
        elif re.search(r"[A-Za-z]-$", text) and line[:1].islower():
            text = text[:-1] + line  # re-join a word hyphenated across lines
        elif re.search(r"[A-Za-z]-$", text) and line[:1].isalnum():
            text += line  # a compound broken at its hyphen: "Berkeley-" + "Parser"
        else:
            text += " " + line
    return text


def _blocks(pages: list[_Page]) -> list[Block]:
    body = _body_size(pages)
    all_lines = [ln for p in pages for ln in p.lines]
    edges = _column_edges(pages, body)
    candidates = [ln for ln in all_lines if _is_heading(ln, body, edges)]
    repeats = Counter(ln.text.strip().lower() for ln in candidates)
    headings = [ln for ln in candidates if repeats[ln.text.strip().lower()] < 3]  # figure labels
    heading_ids = {id(h) for h in headings}
    levels = _heading_levels(headings)
    gaps = [
        b.top - a.top
        for a, b in itertools.pairwise(all_lines)
        if a.page == b.page and a.column == b.column and 0 < b.top - a.top < body * 3
    ]
    spacing = statistics.median(gaps) if gaps else body * 1.2

    blocks: list[Block] = []
    para: list[Line] = []

    def flush() -> None:
        if para:
            blocks.append(
                Block(
                    "paragraph",
                    _join([ln.text for ln in para]),
                    page_start=para[0].page,
                    page_end=para[-1].page,
                )
            )
            para.clear()

    previous: Line | None = None
    for line in all_lines:
        if line.table is not None:
            flush()
            blocks.append(Block("table", line.table, page_start=line.page, page_end=line.page))
        elif id(line) in heading_ids:
            flush()
            last = blocks[-1] if blocks else None
            same_heading = (
                last is not None
                and last.kind == "heading"
                and previous is not None
                and id(previous) in heading_ids
                and previous.page == line.page
                and abs(previous.size - line.size) < 0.6
                and 0 < line.top - previous.top < line.size * 2
            )
            if same_heading and last is not None:  # a heading wrapped onto a second line
                blocks[-1] = Block(
                    "heading", f"{last.text} {line.text}", last.level, last.page_start, line.page
                )
            else:
                blocks.append(
                    Block("heading", line.text.strip(), levels[id(line)], line.page, line.page)
                )
        else:
            if para and previous is not None:
                new_column = previous.page != line.page or previous.column != line.column
                gap = line.top - previous.top
                if not new_column and (
                    gap > spacing * 1.45 or gap < 0 or abs(line.size - previous.size) > 1.0
                ):
                    flush()
                elif (
                    not new_column
                    and line.x0 > para[0].x0 + 8
                    and previous.text.rstrip().endswith((".", ":", "?", "!"))
                ):
                    flush()  # first-line indent after a finished sentence
                elif new_column:
                    flush()  # the structure step re-joins sentences broken across columns
            para.append(line)
        previous = line
    flush()
    return blocks


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


class PdfParser:
    name = "pdfplumber"
    version = "1"

    def parse(self, path: str) -> ParsedDocument:
        try:
            pdf = pdfplumber.open(path)
        except (PdfminerException, PDFPasswordIncorrect) as exc:
            raise ParseError(
                "The PDF could not be opened (damaged or password-protected)."
            ) from exc
        with pdf:
            try:
                pages = [_page_lines(page, i + 1) for i, page in enumerate(pdf.pages)]
            except PdfminerException as exc:
                raise ParseError("The PDF could not be read.") from exc
            info = pdf.metadata or {}
        _strip_running_text(pages)
        blocks, undecoded, fragments = [], 0, 0
        for b in _blocks(pages):
            if (
                b.kind == "paragraph"
                and len(b.text.split()) <= 25
                and not _PROSE_WORD.search(b.text)
                and not _DATA.search(b.text)
            ):
                fragments += 1  # figure labels and stray symbols ("T T ... T", "1 2 N")
                continue
            text, n = _CID.subn("", b.text)
            undecoded += n
            if n:
                b = Block(
                    b.kind,
                    " ".join(text.split()) if b.kind != "table" else text,
                    b.level,
                    b.page_start,
                    b.page_end,
                )
            if b.text.strip():
                blocks.append(b)
        doc = ParsedDocument(blocks=blocks, page_count=len(pages))
        if fragments:
            doc.warnings.append(
                _count(fragments, "short fragment", "short fragments")
                + " without words (figure labels, axis ticks, equation pieces) left out."
            )
        if undecoded:
            doc.warnings.append(
                _count(undecoded, "character", "characters")
                + " in fonts without a text mapping left out (often maths symbols)."
            )
        title = str(info.get("Title") or "").strip()
        first_page = [b for b in doc.blocks if b.kind == "heading" and b.page_start == 1]
        largest = min(first_page, key=lambda b: b.level, default=None)
        doc.title = title or (largest.text if largest else None)
        scanned = [p.number for p in pages if p.scanned]
        empty = [p.number for p in pages if not p.lines and not p.scanned]
        if scanned and len(scanned) >= max(1, len(pages) // 2) and not any(p.lines for p in pages):
            doc.needs_ocr = True
            doc.warnings.append("This PDF has no text layer (it looks scanned). It needs OCR.")
        elif scanned:
            doc.warnings.append(
                "Pages with no text layer (scanned images) were skipped: "
                + ", ".join(map(str, scanned))
            )
        if empty and not doc.needs_ocr:
            doc.warnings.append("Blank pages: " + ", ".join(map(str, empty)))
        if not doc.blocks and not doc.needs_ocr:
            doc.warnings.append("No text was found in this PDF.")
        return doc
