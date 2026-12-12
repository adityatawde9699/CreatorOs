import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    Boolean,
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


class SuggestionStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    READY = "ready"
    FAILED = "failed"


class PackageSuggestion(IdMixin, TimestampMixin, Base):
    """The latest AI packaging draft for a media item: title options with an AI-estimate rubric
    and their transcript evidence, chapters at segment starts, a description and tags."""

    __tablename__ = "package_suggestion"
    __table_args__ = (
        UniqueConstraint("asset_id"),
        CheckConstraint("status in ('queued','running','ready','failed')", name="status_valid"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("media_asset.id", ondelete="CASCADE"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(16), default=SuggestionStatus.QUEUED)
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("processing_job.id", ondelete="SET NULL")
    )
    error: Mapped[str | None] = mapped_column(String(500))
    provider: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(120))
    prompt_refs: Mapped[list[str]] = mapped_column(JSONB, default=list)
    titles: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    chapters: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    chapter_problems: Mapped[list[str]] = mapped_column(JSONB, default=list)
    description: Mapped[str | None] = mapped_column(Text)
    description_problems: Mapped[list[str]] = mapped_column(JSONB, default=list)
    tags: Mapped[list[str]] = mapped_column(JSONB, default=list)
    truncated: Mapped[bool] = mapped_column(Boolean, default=False)  # transcript was cut
    segments_used: Mapped[int] = mapped_column(Integer, default=0)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ContentPackage(IdMixin, TimestampMixin, Base):
    """A complete set of text a video would be published with. Several per media item, to
    compare; at most one is chosen."""

    __tablename__ = "content_package"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("media_asset.id", ondelete="CASCADE"), index=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )
    name: Mapped[str] = mapped_column(String(80))
    title: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list[str]] = mapped_column(JSONB, default=list)
    chapters: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    chosen: Mapped[bool] = mapped_column(Boolean, default=False)
    # The suggested title option it started from (index into the suggestion), if any.
    from_option: Mapped[int | None] = mapped_column(Integer)
    thumbnail_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("thumbnail.id", ondelete="SET NULL")
    )
