"""Which files each purpose accepts, and content sniffing.

Sniffing checks the bytes match the claimed family. It is not full validation: documents are
validated by their parser (Phase 1) and media by ffprobe (Phase 2).
"""

import codecs
import re
import unicodedata

import filetype

from creatoros.config import get_settings
from creatoros.models import FilePurpose

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

# extension -> canonical content type
EXTENSIONS: dict[FilePurpose, dict[str, str]] = {
    FilePurpose.DOCUMENT: {
        ".pdf": "application/pdf",
        ".docx": DOCX,
        ".txt": "text/plain",
        ".md": "text/markdown",
        ".markdown": "text/markdown",
    },
    FilePurpose.MEDIA: {
        ".mp4": "video/mp4",
        ".m4v": "video/mp4",
        ".mov": "video/quicktime",
        ".mkv": "video/x-matroska",
        ".webm": "video/webm",
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
        ".m4a": "audio/mp4",
    },
    FilePurpose.IMAGE: {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
    },
}

_ISO_BMFF = {"video/mp4", "video/x-m4v", "video/quicktime", "audio/mp4", "audio/x-m4a"}
_MATROSKA = {"video/x-matroska", "video/webm"}
# canonical type -> types the sniffer may legitimately report for it
ACCEPTED_SNIFF: dict[str, set[str]] = {
    "application/pdf": {"application/pdf"},
    DOCX: {DOCX, "application/zip"},  # sniffer can't always see the docx marker; parser verifies
    "video/mp4": _ISO_BMFF,
    "video/quicktime": _ISO_BMFF,
    "audio/mp4": _ISO_BMFF,
    "video/x-matroska": _MATROSKA,
    "video/webm": _MATROSKA,
    "audio/mpeg": {"audio/mpeg"},
    "audio/wav": {"audio/x-wav", "audio/wav"},
    "image/png": {"image/png"},
    "image/jpeg": {"image/jpeg"},
    "image/webp": {"image/webp"},
}
TEXT_TYPES = {"text/plain", "text/markdown"}
SNIFF_BYTES = 64 * 1024


def max_bytes(purpose: FilePurpose) -> int:
    s = get_settings()
    return {
        FilePurpose.DOCUMENT: s.max_document_bytes,
        FilePurpose.MEDIA: s.max_media_bytes,
        FilePurpose.IMAGE: s.max_image_bytes,
    }[purpose]


def sanitize_filename(name: str) -> str:
    name = re.split(r"[\\/]", name)[-1]
    name = "".join(
        c for c in unicodedata.normalize("NFC", name) if unicodedata.category(c)[0] != "C"
    )
    name = name.strip().strip(".")
    if len(name) > 255:
        stem, dot, ext = name.rpartition(".")
        name = (stem[: 255 - len(ext) - 1] + dot + ext) if dot and len(ext) < 16 else name[:255]
    return name or "file"


def extension(name: str) -> str:
    _, dot, ext = name.rpartition(".")
    return f".{ext.lower()}" if dot else ""


def content_type_for(purpose: FilePurpose, filename: str) -> str | None:
    return EXTENSIONS[purpose].get(extension(filename))


def sniff(canonical_type: str, head: bytes) -> tuple[bool, str | None]:
    """Return (acceptable, detected_type) for the first bytes of a file."""
    if canonical_type in TEXT_TYPES:
        return _looks_like_utf8_text(head), canonical_type if _looks_like_utf8_text(head) else None
    kind = filetype.guess(head)
    detected = kind.mime if kind else None
    return detected in ACCEPTED_SNIFF.get(canonical_type, set()), detected


def _looks_like_utf8_text(head: bytes) -> bool:
    if b"\x00" in head:
        return False
    try:
        # Incremental decode: the sample may end mid-character.
        codecs.getincrementaldecoder("utf-8-sig")().decode(head, final=False)
    except UnicodeDecodeError:
        return False
    return True
