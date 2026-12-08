"""Parsers, structure and chunking, on documents with known answers (no database)."""

from pathlib import Path

import pytest

from creatoros.files.policy import DOCX
from creatoros.sources import chunking, structure
from creatoros.sources.parsers import Block, ParsedDocument, ParseError, parser_for
from tests import doc_fixtures as F

pytestmark = pytest.mark.no_db


def parse(tmp_path: Path, name: str, data: bytes, content_type: str) -> ParsedDocument:
    return parser_for(content_type).parse(F.write(tmp_path, name, data))


@pytest.fixture
def paper(tmp_path: Path) -> ParsedDocument:
    return parse(tmp_path, "paper.pdf", F.two_column_pdf(), "application/pdf")


def test_pdf_headings_and_levels(paper: ParsedDocument) -> None:
    headings = [(b.level, b.text, b.page_start) for b in paper.blocks if b.kind == "heading"]
    assert headings == [
        (1, "Urban Heat and Night-time Temperatures", 1),
        (2, "Abstract", 1),
        (2, "1 Introduction", 1),
        (3, "1.1 Study area", 1),
        (2, "2 Results", 1),
        (2, "3 Discussion", 2),
        (3, "3.1 Limitations", 2),
    ]
    assert paper.title == "Urban Heat and Night-time Temperatures"
    assert paper.page_count == 2 and not paper.needs_ocr
    assert paper.warnings == [
        "2 short fragments without words (figure labels, axis ticks, equation pieces) left out."
    ]


def test_pdf_drops_figure_labels_but_keeps_data_rows(paper: ParsedDocument) -> None:
    texts = [b.text for b in paper.blocks]
    assert "Sensor 24.9 22.5 2.4" in texts
    assert "T T ... T" not in texts and "1 2 N" not in texts


def test_pdf_reads_columns_in_order_and_drops_running_text(paper: ParsedDocument) -> None:
    text = "\n".join(b.text for b in paper.blocks)
    # Left column is read before the right column, never interleaved line by line.
    assert text.index("1 Introduction") < text.index("1.1 Study area") < text.index("2 Results")
    assert "Earlier measurements were taken only at airports" in text  # de-hyphenated
    assert "Journal of Reproducible Tests" not in text  # running header
    assert not any(b.text.strip().isdigit() for b in paper.blocks)  # page numbers


def test_pdf_ruled_table_becomes_markdown(paper: ParsedDocument) -> None:
    tables = [b for b in paper.blocks if b.kind == "table"]
    assert [t.text for t in tables] == [
        "| District | Mean night temperature |\n|---|---|\n| Dense | 24.9 |\n| Park | 22.5 |"
    ]
    assert tables[0].page_start == 1


def test_scanned_pdf_needs_ocr_rather_than_parsing_as_empty(tmp_path: Path) -> None:
    doc = parse(tmp_path, "scan.pdf", F.scanned_pdf(), "application/pdf")
    assert doc.needs_ocr and doc.blocks == []
    assert "OCR" in doc.warnings[0]


@pytest.mark.parametrize(
    ("data", "content_type"),
    [
        (F.encrypted_pdf(), "application/pdf"),
        (b"%PDF-1.4\nthis is not really a pdf", "application/pdf"),
        (b"PK\x03\x04 not a zip", DOCX),
        (b"\xff\xfe\x00broken", "text/plain"),
    ],
    ids=["encrypted", "corrupt-pdf", "corrupt-docx", "not-utf8"],
)
def test_unreadable_files_raise_parse_error(tmp_path: Path, data: bytes, content_type: str) -> None:
    with pytest.raises(ParseError):
        parse(tmp_path, "bad", data, content_type)


def test_docx_headings_from_styles_including_inherited(tmp_path: Path) -> None:
    doc = parse(tmp_path, "guide.docx", F.sample_docx(), DOCX)
    assert doc.title == "Field Guide to Soil Moisture"
    assert [(b.kind, b.level, b.text) for b in doc.blocks] == [
        ("heading", 1, "Field Guide to Soil Moisture"),
        ("paragraph", 0, "A short guide for volunteers."),
        ("heading", 2, "Measuring"),
        ("paragraph", 0, "Insert the probe ten centimetres deep. Read the value after a minute."),
        ("heading", 3, "Calibration"),
        ("paragraph", 0, "Calibrate each probe weekly."),
        ("heading", 3, "Storage"),  # custom style based on Heading 2
        ("paragraph", 0, "Keep probes dry."),
        ("table", 0, "| Soil | Moisture % |\n|---|---|\n| Clay | 38 |"),
    ]


def test_markdown_structure(tmp_path: Path) -> None:
    md = (
        "# Guide\n\nIntro line one\nline two.\n\n## Steps\n\n```\n# not a heading\n```\n\n"
        "| a | b |\n|---|---|\n| 1 | 2 |\n\nAfter the table.\n"
    )
    doc = parse(tmp_path, "g.md", md.encode(), "text/markdown")
    assert [(b.kind, b.level, b.text) for b in doc.blocks] == [
        ("heading", 1, "Guide"),
        ("paragraph", 0, "Intro line one line two."),
        ("heading", 2, "Steps"),
        ("paragraph", 0, "# not a heading"),
        ("table", 0, "| a | b |\n|---|---|\n| 1 | 2 |"),
        ("paragraph", 0, "After the table."),
    ]
    assert doc.title == "Guide"


def test_plain_text_paragraphs(tmp_path: Path) -> None:
    doc = parse(tmp_path, "n.txt", "﻿First  para\nwraps.\n\n\nSecond.".encode(), "text/plain")
    assert [b.text for b in doc.blocks] == ["First para wraps.", "Second."]


# --- structure ---


def test_structure_offsets_pages_and_sections(paper: ParsedDocument) -> None:
    doc = structure.build(paper)
    by_heading = {s.heading: s for s in doc.sections}
    assert doc.text[: len("Urban Heat")] == "Urban Heat"
    # The title is the document's name, not part of every heading path.
    assert by_heading["1.1 Study area"].path == ["1 Introduction", "1.1 Study area"]
    assert by_heading["3.1 Limitations"].path == ["3 Discussion", "3.1 Limitations"]
    assert by_heading["3 Discussion"].page_start == 2
    assert doc.page_offsets is not None and len(doc.page_offsets) == 2
    assert doc.page_at(doc.text.index("Tree cover reduced the night-time")) == 2
    assert doc.page_at(doc.text.index("Cities trap heat")) == 1
    for s in doc.sections:  # sections tile the text in order
        assert doc.text[s.start : s.end].startswith(s.heading or "")
    assert doc.sections[-1].end == len(doc.text)


def test_sentence_broken_across_columns_is_rejoined(paper: ParsedDocument) -> None:
    doc = structure.build(paper)
    assert (
        "The survey covered 1,200 households across three cities in the northern region" in doc.text
    )


def test_structure_for_unpaged_documents() -> None:
    parsed = ParsedDocument(
        blocks=[Block("paragraph", "Preface."), Block("heading", "A", 1), Block("paragraph", "x.")]
    )
    doc = structure.build(parsed)
    assert doc.page_offsets is None and doc.page_at(3) is None
    assert [(s.heading, s.path) for s in doc.sections] == [(None, []), ("A", ["A"])]


def test_two_top_level_headings_are_not_a_title() -> None:
    parsed = ParsedDocument(
        blocks=[Block("heading", "One", 1), Block("paragraph", "a."), Block("heading", "Two", 1)]
    )
    assert [s.path for s in structure.build(parsed).sections] == [["One"], ["Two"]]


# --- chunking ---


def test_sentence_splitting_respects_abbreviations() -> None:
    text = "Smith et al. found a 2.4 degree rise. See Fig. 2 for e.g. details. J. Doe agreed! Ok."
    spans = chunking.sentence_spans(text, 0, len(text))
    assert [text[a:b] for a, b in spans] == [
        "Smith et al. found a 2.4 degree rise.",
        "See Fig. 2 for e.g. details.",
        "J. Doe agreed!",
        "Ok.",
    ]


def _long_section(sentences: int) -> ParsedDocument:
    body = " ".join(
        f"Sentence number {i} reports a measured value of {i}.5 units." for i in range(sentences)
    )
    return ParsedDocument(
        blocks=[
            Block("heading", "Methods", 1),
            Block("paragraph", body),
            Block("table", "| a | b |\n|---|---|\n| 1 | 2 |"),
            Block("heading", "Results", 1),
            Block("paragraph", "Short result."),
        ]
    )


def test_chunks_are_exact_slices_within_sections_and_sized() -> None:
    doc = structure.build(_long_section(300))
    chunks = chunking.chunk(doc)
    sections = {s.ordinal: s for s in doc.sections}
    for c in chunks:
        s = sections[c.section]
        assert s.body_start <= c.start < c.end <= s.end  # never crosses a section
        assert c.tokens == chunking.estimate_tokens(doc.text[c.start : c.end])
        assert c.tokens <= chunking.MAX_TOKENS
        if c.kind == "text":  # chunks end on sentence boundaries
            assert doc.text[c.end - 1] == "."
    text_chunks = [
        c for c in chunks if c.kind == "text" and sections[c.section].heading == "Methods"
    ]
    assert len(text_chunks) > 3
    assert all(c.tokens >= chunking.MIN_TOKENS for c in text_chunks)
    assert [c.kind for c in chunks][-2:] == ["table", "text"]  # table on its own, then Results
    assert doc.text[chunks[-1].start : chunks[-1].end] == "Short result."


def test_an_overlong_sentence_is_split_at_whitespace() -> None:
    words = " ".join(["word"] * 2000) + "."
    doc = structure.build(ParsedDocument(blocks=[Block("paragraph", words)]))
    chunks = chunking.chunk(doc)
    assert len(chunks) >= 3
    assert all(c.tokens <= chunking.MAX_TOKENS for c in chunks)
    assert "".join(doc.text[c.start : c.end] + " " for c in chunks).strip() == words


def test_real_layout_chunks_carry_pages(paper: ParsedDocument) -> None:
    doc = structure.build(paper)
    chunks = chunking.chunk(doc)
    table = next(c for c in chunks if c.kind == "table")
    assert doc.text[table.start : table.end].startswith("| District |")
    assert doc.page_at(table.start) == 1
    assert {doc.page_at(c.start) for c in chunks} == {1, 2}


def test_pdf_lines_rejoin_spaced_decimals_and_hyphenated_compounds() -> None:
    from creatoros.sources.parsers import pdf

    assert pdf._join(["Training took 3 . 5 days on", "8 GPUs, scoring 41 . 0 BLEU."]) == (
        "Training took 3.5 days on 8 GPUs, scoring 41.0 BLEU."
    )
    assert pdf._join(["outperforms the Berkeley-", "Parser even on"]) == (
        "outperforms the Berkeley-Parser even on"
    )
    assert pdf._join(["a hyphen-", "ated word, items 3. 5 and 2 .5"]) == (
        "a hyphenated word, items 3. 5 and 2 .5"  # only " . " between digits is joined
    )
