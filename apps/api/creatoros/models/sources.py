import uuid
from enum import StrEnum
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    Computed,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from creatoros.db.base import Base, IdMixin, TimestampMixin


class SourceStatus(StrEnum):
    QUEUED = "queued"
    PROCESSING = "processing"
    READY = "ready"
    NEEDS_OCR = "needs_ocr"  # scanned: no text layer, nothing to index until OCR exists
    FAILED = "failed"


class SourceDocument(IdMixin, TimestampMixin, Base):
    """A verified document file turned into searchable text, sections and evidence chunks."""

    __tablename__ = "source_document"
    __table_args__ = (
        UniqueConstraint("workspace_id", "file_id"),
        CheckConstraint(
            "status in ('queued','processing','ready','needs_ocr','failed')", name="status_valid"
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    # RESTRICT: evidence must keep pointing at a real file; remove the source first.
    file_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stored_file.id", ondelete="RESTRICT"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )
    title: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(16), default=SourceStatus.QUEUED)
    content_type: Mapped[str] = mapped_column(String(127))
    sha256: Mapped[str | None] = mapped_column(String(64))
    parser: Mapped[str | None] = mapped_column(String(64))  # name/version that produced the text
    text: Mapped[str | None] = mapped_column(Text)
    page_count: Mapped[int | None] = mapped_column(Integer)
    page_offsets: Mapped[list[int] | None] = mapped_column(ARRAY(Integer))
    section_count: Mapped[int] = mapped_column(Integer, default=0)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    warnings: Mapped[list[str]] = mapped_column(JSONB, default=list)
    error: Mapped[str | None] = mapped_column(String(500))
    ingest_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("processing_job.id", ondelete="SET NULL")
    )
    embed_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("processing_job.id", ondelete="SET NULL")
    )


class SourceSection(IdMixin, Base):
    __tablename__ = "source_section"
    __table_args__ = (UniqueConstraint("document_id", "ordinal"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("source_document.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("source_section.id", ondelete="CASCADE")
    )
    level: Mapped[int] = mapped_column(Integer)
    heading: Mapped[str | None] = mapped_column(Text)
    heading_path: Mapped[list[str]] = mapped_column(ARRAY(Text))
    start_char: Mapped[int] = mapped_column(Integer)
    end_char: Mapped[int] = mapped_column(Integer)
    page_start: Mapped[int | None] = mapped_column(Integer)
    page_end: Mapped[int | None] = mapped_column(Integer)


class EvidenceChunk(IdMixin, Base):
    """A passage that evidence can cite: always exactly `document.text[start_char:end_char]`."""

    __tablename__ = "evidence_chunk"
    __table_args__ = (
        UniqueConstraint("document_id", "ordinal"),
        CheckConstraint("end_char > start_char", name="span_valid"),
        CheckConstraint("kind in ('text','table')", name="kind_valid"),
        Index("ix_evidence_chunk_tsv", "tsv", postgresql_using="gin"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("source_document.id", ondelete="CASCADE"), index=True
    )
    section_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("source_section.id", ondelete="CASCADE")
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(8))
    text: Mapped[str] = mapped_column(Text)
    section_path: Mapped[str] = mapped_column(Text)  # headings joined with PATH_SEPARATOR
    start_char: Mapped[int] = mapped_column(Integer)
    end_char: Mapped[int] = mapped_column(Integer)
    page_start: Mapped[int | None] = mapped_column(Integer)
    page_end: Mapped[int | None] = mapped_column(Integer)
    token_estimate: Mapped[int] = mapped_column(Integer)
    content_hash: Mapped[str] = mapped_column(String(64))
    tsv: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(
            "setweight(to_tsvector('english', coalesce(section_path, '')), 'B') || "
            "setweight(to_tsvector('english', text), 'A')",
            persisted=True,
        ),
    )


class ChunkEmbedding(IdMixin, TimestampMixin, Base):
    """One vector per chunk per embedding model; switching models never overwrites old vectors.

    The column has no fixed dimension so any provider's model fits; searches only compare
    vectors from the same provider, model and dimension.
    """

    __tablename__ = "chunk_embedding"
    __table_args__ = (UniqueConstraint("chunk_id", "provider", "model", "dimensions"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    chunk_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evidence_chunk.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("source_document.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(128))
    dimensions: Mapped[int] = mapped_column(Integer)
    embedding: Mapped[list[float]] = mapped_column(Vector())
