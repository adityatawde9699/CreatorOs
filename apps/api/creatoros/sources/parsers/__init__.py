from creatoros.files.policy import DOCX
from creatoros.sources.parsers.docx import DocxParser
from creatoros.sources.parsers.pdf import PdfParser
from creatoros.sources.parsers.text import MarkdownParser, PlainTextParser
from creatoros.sources.parsers.types import Block, DocumentParser, ParsedDocument, ParseError

_PARSERS: dict[str, DocumentParser] = {
    "application/pdf": PdfParser(),
    DOCX: DocxParser(),
    "text/plain": PlainTextParser(),
    "text/markdown": MarkdownParser(),
}


def parser_for(content_type: str) -> DocumentParser:
    try:
        return _PARSERS[content_type]
    except KeyError:
        raise ParseError(f"No parser for {content_type}") from None


__all__ = ["Block", "DocumentParser", "ParseError", "ParsedDocument", "parser_for"]
