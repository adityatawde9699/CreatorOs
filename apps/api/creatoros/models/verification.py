"""Verification of generated content: each sentence's atomic claims judged against evidence."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from creatoros.db.base import Base, IdMixin, TimestampMixin
from creatoros.models.content import RunStatus

# Strictest last. Code checks may move a verdict towards the end of this list, never back.
VERDICTS = ("supported", "partially_supported", "unable_to_verify", "unsupported", "contradicted")


def _in(column: str, values: tuple[str, ...], name: str) -> CheckConstraint:
    listed = ",".join(f"'{v}'" for v in values)
    return CheckConstraint(f"{column} in ({listed})", name=name)


class VerificationRun(IdMixin, TimestampMixin, Base):
    """One verification pass over one generated draft."""

    __tablename__ = "verification_run"
    __table_args__ = (_in("status", tuple(RunStatus), "verification_status_valid"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("content_project.id", ondelete="CASCADE"), index=True
    )
    content_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("generated_content.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(16), default=RunStatus.QUEUED)
    # [{"index", "start", "end", "status": "pending" | "checked" | "no_claims" | "question"}]
    sentences: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    sentences_done: Mapped[int] = mapped_column(Integer, default=0)  # resume point
    counts: Mapped[dict[str, int]] = mapped_column(JSONB, default=dict)  # verdict -> claims
    overridden: Mapped[int] = mapped_column(Integer, default=0)  # verdicts made stricter by code
    search_mode: Mapped[str | None] = mapped_column(String(16))  # hybrid | fulltext
    provider: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(128))
    prompt_ref: Mapped[str | None] = mapped_column(String(128))
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("processing_job.id", ondelete="SET NULL")
    )
    error: Mapped[str | None] = mapped_column(String(500))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )


class VerifiedClaim(IdMixin, TimestampMixin, Base):
    """An atomic claim taken from one sentence of a draft, with its verdict and evidence."""

    __tablename__ = "verified_claim"
    __table_args__ = (
        _in("verdict", VERDICTS, "verdict_valid"),
        CheckConstraint(
            "judge_verdict is null or judge_verdict in "
            "('supported','partially_supported','unable_to_verify','unsupported','contradicted')",
            name="judge_verdict_valid",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("verification_run.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    sentence_index: Mapped[int] = mapped_column(Integer)
    sentence_start: Mapped[int] = mapped_column(Integer)  # offsets into the draft's body
    sentence_end: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    # null when the model was not asked (no evidence to judge against)
    judge_verdict: Mapped[str | None] = mapped_column(String(24))
    verdict: Mapped[str] = mapped_column(String(24))  # after code checks
    rationale: Mapped[str] = mapped_column(Text, default="")
    # Every evidence item shown to the judge for this sentence:
    # [{"id": "E1", "kind": "claim" | "passage", "claim_number", "claim_id", "chunk_id",
    #   "document_id", "document_title", "page", "quote", "context"}]
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    evidence_ids: Mapped[list[str]] = mapped_column(JSONB, default=list)  # the ones the judge cited
    # [{"kind", "detail", "effect": "none" | "partially_supported" | "unsupported"}]
    checks: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
