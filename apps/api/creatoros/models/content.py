import uuid
from enum import StrEnum
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from creatoros.db.base import Base, IdMixin, TimestampMixin

AUDIENCES = ("general", "school", "undergraduate", "expert")
TONES = ("neutral", "conversational", "formal", "enthusiastic")
COMPLEXITIES = ("simple", "moderate", "advanced")
FORMATS = (
    "article",
    "youtube_script",
    "shorts_script",
    "linkedin_post",
    "instagram_caption",
    "podcast_script",
    "presentation_outline",
)


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    READY = "ready"
    FAILED = "failed"


def _in(column: str, values: tuple[str, ...], name: str) -> CheckConstraint:
    listed = ",".join(f"'{v}'" for v in values)
    return CheckConstraint(f"{column} in ({listed})", name=name)


class ContentProject(IdMixin, TimestampMixin, Base):
    """A piece of work: sources in, one shared claim set, a plan, and content in many formats."""

    __tablename__ = "content_project"
    __table_args__ = (
        _in("audience", AUDIENCES, "audience_valid"),
        _in("tone", TONES, "tone_valid"),
        _in("complexity", COMPLEXITIES, "complexity_valid"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )
    title: Mapped[str] = mapped_column(String(200))
    brief: Mapped[str] = mapped_column(Text, default="")  # what the content should achieve
    audience: Mapped[str] = mapped_column(String(16), default="general")
    tone: Mapped[str] = mapped_column(String(16), default="neutral")
    complexity: Mapped[str] = mapped_column(String(16), default="moderate")
    language: Mapped[str] = mapped_column(String(16), default="en")  # BCP 47


class ProjectSource(IdMixin, TimestampMixin, Base):
    """A source used by a project, pinned to the claim extraction run its claims come from."""

    __tablename__ = "project_source"
    __table_args__ = (UniqueConstraint("project_id", "document_id"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("content_project.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("source_document.id", ondelete="CASCADE")
    )
    extraction_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("claim_extraction.id", ondelete="SET NULL")
    )


class ProjectClaim(IdMixin, Base):
    """The project's frozen claim set. `number` is the citation id ([C12]) shared by every
    format, so the same fact carries the same marker everywhere."""

    __tablename__ = "project_claim"
    __table_args__ = (
        UniqueConstraint("project_id", "number", name="uq_project_claim_number"),
        UniqueConstraint("project_id", "claim_id", name="uq_project_claim_claim"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("content_project.id", ondelete="CASCADE"), index=True
    )
    claim_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("extracted_claim.id", ondelete="CASCADE")
    )
    number: Mapped[int] = mapped_column(Integer)


class ContentPlan(IdMixin, TimestampMixin, Base):
    """An outline whose sections list the claim numbers each may use. Versioned: a new plan
    (generated or edited) never changes content generated from an earlier one."""

    __tablename__ = "content_plan"
    __table_args__ = (
        UniqueConstraint("project_id", "version"),
        _in("status", tuple(RunStatus), "status_valid"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("content_project.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default=RunStatus.QUEUED)
    # [{"heading": str, "purpose": str, "claims": [int, ...]}]
    outline: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    problems: Mapped[list[str]] = mapped_column(JSONB, default=list)  # found by code checks
    edited: Mapped[bool] = mapped_column(Boolean, default=False)  # written or changed by a person
    provider: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(128))
    prompt_ref: Mapped[str | None] = mapped_column(String(128))
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("processing_job.id", ondelete="SET NULL")
    )
    error: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )


class GeneratedContent(IdMixin, TimestampMixin, Base):
    """One format written from one plan version. Regenerating adds a version (the plan's
    `content_variant`), so earlier drafts stay comparable."""

    __tablename__ = "generated_content"
    __table_args__ = (
        UniqueConstraint("plan_id", "format", "version"),
        _in("format", FORMATS, "format_valid"),
        _in("status", tuple(RunStatus), "status_valid"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("content_project.id", ondelete="CASCADE"), index=True
    )
    plan_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("content_plan.id", ondelete="CASCADE"))
    format: Mapped[str] = mapped_column(String(32))
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default=RunStatus.QUEUED)
    body: Mapped[str | None] = mapped_column(Text)  # Markdown with [C12] markers
    # [{"marker": "C12", "number": 12, "claim_id": uuid}] in order of first use
    citations: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    problems: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    word_count: Mapped[int | None] = mapped_column(Integer)
    provider: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(128))
    prompt_ref: Mapped[str | None] = mapped_column(String(128))
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("processing_job.id", ondelete="SET NULL")
    )
    error: Mapped[str | None] = mapped_column(String(500))
    # A version written by applying accepted corrections to another version.
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("generated_content.id", ondelete="SET NULL")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )
