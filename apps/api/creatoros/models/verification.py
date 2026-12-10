"""Verification of generated content: each sentence's atomic claims judged against evidence."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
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


DECISIONS = ("pending", "accepted", "rejected")
ACTIONS = ("rewrite", "remove")


class ContentCorrection(IdMixin, TimestampMixin, Base):
    """Proposed fixes for the sentences a verification run found unsupported or contradicted.
    Nothing changes the draft until a person accepts proposals and applies them, which writes
    a new version of the draft."""

    __tablename__ = "content_correction"
    __table_args__ = (_in("status", tuple(RunStatus), "correction_status_valid"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("content_project.id", ondelete="CASCADE"), index=True
    )
    content_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("generated_content.id", ondelete="CASCADE"), index=True
    )
    verification_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("verification_run.id", ondelete="CASCADE")
    )
    status: Mapped[str] = mapped_column(String(16), default=RunStatus.QUEUED)
    sentences_total: Mapped[int] = mapped_column(Integer, default=0)  # sentences to correct
    # Set when a person asked to rewrite these sentences; otherwise every failing sentence.
    sentence_indices: Mapped[list[int] | None] = mapped_column(JSONB)
    provider: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(128))
    prompt_ref: Mapped[str | None] = mapped_column(String(128))
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("processing_job.id", ondelete="SET NULL")
    )
    error: Mapped[str | None] = mapped_column(String(500))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The draft version written when accepted proposals were applied (once).
    applied_content_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("generated_content.id", ondelete="SET NULL")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )


class CorrectionProposal(IdMixin, TimestampMixin, Base):
    """One sentence's proposed fix, re-verified, awaiting a person's decision."""

    __tablename__ = "correction_proposal"
    __table_args__ = (
        _in("action", ACTIONS, "action_valid"),
        _in("decision", DECISIONS, "decision_valid"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    correction_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("content_correction.id", ondelete="CASCADE"), index=True
    )
    sentence_index: Mapped[int] = mapped_column(Integer)
    sentence_start: Mapped[int] = mapped_column(Integer)  # offsets into the original body
    sentence_end: Mapped[int] = mapped_column(Integer)
    original: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(String(16))
    proposed: Mapped[str] = mapped_column(Text, default="")  # empty when removing
    # Why it was proposed: [{"text", "verdict", "rationale", "checks"}] from verification
    problems: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # Every rewrite tried, in order: [{"sentence", "explanation", "claims": [...], "checks": [...],
    #   "passed": bool}]; at most two rounds.
    attempts: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    explanation: Mapped[str] = mapped_column(Text, default="")
    decision: Mapped[str] = mapped_column(String(16), default="pending")
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )


class ClaimReview(IdMixin, TimestampMixin, Base):
    """A person's own verdict on a verified claim: accepting the shown verdict, or correcting it.
    One per person per claim; two people's reviews of the same claims give agreement (kappa)."""

    __tablename__ = "claim_review"
    __table_args__ = (
        _in("verdict", VERDICTS, "review_verdict_valid"),
        UniqueConstraint("verified_claim_id", "user_id", name="uq_claim_review_claim_user"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    verified_claim_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("verified_claim.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_account.id", ondelete="CASCADE"))
    verdict: Mapped[str] = mapped_column(String(24))
    note: Mapped[str] = mapped_column(Text, default="")
