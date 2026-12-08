import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from creatoros.db.base import Base, IdMixin, TimestampMixin


class ExtractionStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class ClaimStatus(StrEnum):
    ACCEPTED = "accepted"  # passed the quote and number guardrails
    REJECTED = "rejected"  # failed a guardrail; kept so the rejection is visible and measurable
    DUPLICATE = "duplicate"  # accepted, but repeats an earlier claim


CLAIM_TYPES = ("finding", "statistic", "definition", "causal", "limitation")


class ClaimExtraction(IdMixin, TimestampMixin, Base):
    """One run of claim extraction over a source with one model and prompt version.

    Passages are processed in order and `next_ordinal` is committed after each batch, so a
    retried or recovered job resumes where it stopped. Runs are kept, so different models or
    prompt versions can be compared on the same source.
    """

    __tablename__ = "claim_extraction"
    __table_args__ = (
        CheckConstraint("status in ('queued','running','completed','failed')", name="status_valid"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("source_document.id", ondelete="CASCADE"), index=True
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("processing_job.id", ondelete="SET NULL")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(16), default=ExtractionStatus.QUEUED)
    provider: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(128))
    prompt_ref: Mapped[str] = mapped_column(String(128))
    next_ordinal: Mapped[int] = mapped_column(Integer, default=0)
    chunks_total: Mapped[int] = mapped_column(Integer, default=0)
    chunks_done: Mapped[int] = mapped_column(Integer, default=0)
    chunks_skipped: Mapped[int] = mapped_column(Integer, default=0)  # e.g. reference lists
    chunks_failed: Mapped[int] = mapped_column(Integer, default=0)  # unreadable model output
    accepted_count: Mapped[int] = mapped_column(Integer, default=0)
    rejected_count: Mapped[int] = mapped_column(Integer, default=0)
    duplicate_count: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(String(500))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ExtractedClaim(IdMixin, TimestampMixin, Base):
    """A claim found in a source. `start_char`/`end_char` locate its supporting quote in
    `source_document.text`; they are set only when code found the quote verbatim."""

    __tablename__ = "extracted_claim"
    __table_args__ = (
        CheckConstraint("status in ('accepted','rejected','duplicate')", name="status_valid"),
        CheckConstraint(
            "claim_type in ('finding','statistic','definition','causal','limitation')",
            name="type_valid",
        ),
        CheckConstraint("confidence in ('low','medium','high')", name="confidence_valid"),
        CheckConstraint(
            "status = 'rejected' or (start_char is not null and end_char > start_char)",
            name="accepted_has_span",
        ),
        Index("ix_extracted_claim_extraction_order", "extraction_id", "ordinal"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    extraction_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("claim_extraction.id", ondelete="CASCADE")
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("source_document.id", ondelete="CASCADE"), index=True
    )
    # Null only for a rejected claim that cited a passage the model was not given.
    chunk_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("evidence_chunk.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)  # order of discovery within the extraction
    status: Mapped[str] = mapped_column(String(16))
    rejection_reason: Mapped[str | None] = mapped_column(String(32))
    duplicate_of_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("extracted_claim.id", ondelete="SET NULL")
    )
    claim_type: Mapped[str] = mapped_column(String(16))
    statement: Mapped[str] = mapped_column(Text)
    subject: Mapped[str] = mapped_column(Text)
    quote: Mapped[str] = mapped_column(Text)  # as the model gave it
    start_char: Mapped[int | None] = mapped_column(Integer)
    end_char: Mapped[int | None] = mapped_column(Integer)
    page: Mapped[int | None] = mapped_column(Integer)
    value: Mapped[str | None] = mapped_column(String(64))  # read from the quote by code
    unit: Mapped[str | None] = mapped_column(String(32))
    numbers: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)  # in the quote
    qualifiers: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    confidence: Mapped[str] = mapped_column(String(8))  # the model's own estimate
