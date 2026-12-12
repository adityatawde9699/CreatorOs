import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from creatoros.db.base import Base, IdMixin, TimestampMixin


class FrameSet(IdMixin, TimestampMixin, Base):
    """The latest run of candidate-frame picking for a video (one per media item)."""

    __tablename__ = "thumbnail_frame_set"
    __table_args__ = (
        UniqueConstraint("asset_id"),
        CheckConstraint("status in ('queued','running','ready','failed')", name="status_valid"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("media_asset.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(16), default="queued")
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("processing_job.id", ondelete="SET NULL")
    )
    error: Mapped[str | None] = mapped_column(String(500))
    samples: Mapped[int] = mapped_column(Integer, default=0)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ThumbnailFrame(IdMixin, TimestampMixin, Base):
    """A candidate frame, with the measurements behind its score."""

    __tablename__ = "thumbnail_frame"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("thumbnail_frame_set.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("media_asset.id", ondelete="CASCADE"))
    rank: Mapped[int] = mapped_column(Integer)
    t: Mapped[float] = mapped_column(Float)
    storage_key: Mapped[str] = mapped_column(String(255))
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    score: Mapped[float] = mapped_column(Float)
    # sharpness, sharp_rank, brightness, face_share, face_score, face_box [x, y, w, h] shares
    measures: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class Thumbnail(IdMixin, TimestampMixin, Base):
    """A designed thumbnail: a frame plus a text layer, rendered to a 1280x720 PNG and checked."""

    __tablename__ = "thumbnail"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("media_asset.id", ondelete="CASCADE"), index=True
    )
    frame_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("thumbnail_frame.id", ondelete="SET NULL")
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )
    name: Mapped[str] = mapped_column(String(80))
    design: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # A copy of the frame, so the thumbnail survives picking frames again.
    frame_key: Mapped[str] = mapped_column(String(255))
    face_box: Mapped[list[float] | None] = mapped_column(JSONB)
    storage_key: Mapped[str | None] = mapped_column(String(255))
    checks: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
