import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from creatoros.db.base import Base, IdMixin, TimestampMixin


class DetectionStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    READY = "ready"
    FAILED = "failed"


class ClipStatus(StrEnum):
    CANDIDATE = "candidate"
    FAVOURITE = "favourite"
    REJECTED = "rejected"
    APPROVED = "approved"


class MomentDetection(IdMixin, TimestampMixin, Base):
    """One run of moment detection over a media item's transcript and audio. One per item;
    detecting again replaces its moments (clips the user has acted on are kept)."""

    __tablename__ = "moment_detection"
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
    status: Mapped[str] = mapped_column(String(16), default=DetectionStatus.QUEUED)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # Per signal: {"state": "used" | "unavailable", "note": why, "weight": w}
    signals: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    candidate_count: Mapped[int] = mapped_column(Integer, default=0)
    moment_count: Mapped[int] = mapped_column(Integer, default=0)
    provider: Mapped[str | None] = mapped_column(String(64))  # the model that ranked content
    model: Mapped[str | None] = mapped_column(String(128))
    prompt_ref: Mapped[str | None] = mapped_column(String(128))
    error: Mapped[str | None] = mapped_column(String(500))
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("processing_job.id", ondelete="SET NULL")
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DetectedMoment(IdMixin, Base):
    """A ranked stretch of the item. `signals` holds every signal's value, weight and
    contribution, so the score can always be explained: {name: {value, weight,
    contribution, detail}}."""

    __tablename__ = "detected_moment"
    __table_args__ = (
        UniqueConstraint("detection_id", "rank"),
        CheckConstraint("end_seconds > start_seconds", name="span_positive"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    detection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("moment_detection.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("media_asset.id", ondelete="CASCADE"), index=True
    )
    rank: Mapped[int] = mapped_column(Integer)
    start_seconds: Mapped[float] = mapped_column(Float)
    end_seconds: Mapped[float] = mapped_column(Float)
    score: Mapped[float] = mapped_column(Float)  # 0..1, weighted sum of the signals
    signals: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    excerpt: Mapped[str] = mapped_column(Text)  # the transcript words inside the span
    # From the language model, when it ranked content (an AI estimate, labelled as such).
    title: Mapped[str | None] = mapped_column(String(200))
    category: Mapped[str | None] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(String(1000))


class Clip(IdMixin, TimestampMixin, Base):
    """A span of a media item the user may turn into a short video. Starts as a candidate
    from a detected moment; keeps its own span so it outlives re-detection."""

    __tablename__ = "clip"
    __table_args__ = (
        CheckConstraint(
            "status in ('candidate','favourite','rejected','approved')", name="status_valid"
        ),
        CheckConstraint("end_seconds > start_seconds", name="span_positive"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("media_asset.id", ondelete="CASCADE"), index=True
    )
    moment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("detected_moment.id", ondelete="SET NULL"), unique=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(16), default=ClipStatus.CANDIDATE)
    start_seconds: Mapped[float] = mapped_column(Float)
    end_seconds: Mapped[float] = mapped_column(Float)
    title: Mapped[str | None] = mapped_column(String(200))
    status_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set when the user trims or merges it: such a clip is kept when moments are detected again.
    adjusted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RenderStatus(StrEnum):
    QUEUED = "queued"
    RENDERING = "rendering"
    READY = "ready"
    FAILED = "failed"


class ClipRender(IdMixin, TimestampMixin, Base):
    """A vertical MP4 made from a clip. Keeps the span and settings it was made with, so it
    stays explainable after the clip is trimmed again. `meta` holds what ffprobe and the
    loudness check confirmed about the file."""

    __tablename__ = "clip_render"
    __table_args__ = (
        CheckConstraint("status in ('queued','rendering','ready','failed')", name="status_valid"),
        CheckConstraint("end_seconds > start_seconds", name="span_positive"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    clip_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clip.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("media_asset.id", ondelete="CASCADE"), index=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(16), default=RenderStatus.QUEUED)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    start_seconds: Mapped[float] = mapped_column(Float)
    end_seconds: Mapped[float] = mapped_column(Float)
    storage_key: Mapped[str | None] = mapped_column(String(255), unique=True)
    poster_key: Mapped[str | None] = mapped_column(String(255))  # a still of the output
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    meta: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    error: Mapped[str | None] = mapped_column(String(500))
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("processing_job.id", ondelete="SET NULL")
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MetadataStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    READY = "ready"
    FAILED = "failed"


class ClipMetadata(IdMixin, TimestampMixin, Base):
    """A clip's title, description and hashtags: an AI draft written from that clip's
    transcript only (numbers and hashtags checked in code), or the user's own edit."""

    __tablename__ = "clip_metadata"
    __table_args__ = (
        CheckConstraint("status in ('queued','running','ready','failed')", name="status_valid"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    clip_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clip.id", ondelete="CASCADE"), unique=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(16), default=MetadataStatus.QUEUED)
    title: Mapped[str | None] = mapped_column(String(300))
    description: Mapped[str | None] = mapped_column(String(1000))
    hashtags: Mapped[list[str]] = mapped_column(JSONB, default=list)
    start_seconds: Mapped[float | None] = mapped_column(Float)
    end_seconds: Mapped[float | None] = mapped_column(Float)
    provider: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(128))
    prompt_ref: Mapped[str | None] = mapped_column(String(128))
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(String(500))
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("processing_job.id", ondelete="SET NULL")
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
