import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from creatoros.db.base import Base, IdMixin, TimestampMixin


class MetricSource(StrEnum):
    API = "api"  # read from a platform API
    USER_IMPORT = "user_import"  # from a file the user exported and mapped


class ImportStatus(StrEnum):
    MAPPING = "mapping"  # uploaded, waiting for the user to map columns
    IMPORTED = "imported"


class Channel(IdMixin, TimestampMixin, Base):
    """The workspace's channel on a platform. One per platform per workspace."""

    __tablename__ = "channel"
    __table_args__ = (
        UniqueConstraint("workspace_id", "platform"),
        CheckConstraint("platform in ('youtube')", name="platform_valid"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    platform: Mapped[str] = mapped_column(String(16), default="youtube")
    external_id: Mapped[str | None] = mapped_column(String(64))  # set once connected by API
    title: Mapped[str] = mapped_column(String(200))
    label_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("processing_job.id", ondelete="SET NULL")
    )


class ConnectionStatus(StrEnum):
    ACTIVE = "active"
    RECONNECT = "reconnect"  # Google no longer accepts the refresh token


class ChannelConnection(IdMixin, TimestampMixin, Base):
    """Read-only access to the workspace's YouTube channel. Tokens are encrypted and never
    returned by the API; disconnecting revokes them and deletes this row."""

    __tablename__ = "channel_connection"
    __table_args__ = (
        UniqueConstraint("channel_id"),
        CheckConstraint("status in ('active','reconnect')", name="status_valid"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    channel_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("channel.id", ondelete="CASCADE"))
    connected_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(16), default=ConnectionStatus.ACTIVE)
    encrypted_refresh_token: Mapped[bytes] = mapped_column(LargeBinary)
    encrypted_access_token: Mapped[bytes | None] = mapped_column(LargeBinary)
    access_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    connected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sync_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("processing_job.id", ondelete="SET NULL")
    )


class Video(IdMixin, TimestampMixin, Base):
    """A published video in the channel's catalogue."""

    __tablename__ = "channel_video"
    __table_args__ = (
        UniqueConstraint("channel_id", "external_id", name="uq_channel_video_external_id"),
        UniqueConstraint("channel_id", "match_key", name="uq_channel_video_match_key"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    channel_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("channel.id", ondelete="CASCADE"))
    external_id: Mapped[str | None] = mapped_column(String(64))  # the platform's video id
    # How imports find this video again: "id:<external id>" or "title:<casefolded title>".
    match_key: Mapped[str] = mapped_column(String(320))
    title: Mapped[str | None] = mapped_column(String(300))
    published_at: Mapped[date | None] = mapped_column(Date)
    duration_seconds: Mapped[float | None] = mapped_column(Float)
    # Labels for comparisons. Source "user" (set by a person) or "ai" (suggested from the title;
    # never overwrites a person's label).
    topic: Mapped[str | None] = mapped_column(String(60))
    topic_source: Mapped[str | None] = mapped_column(String(8))
    format: Mapped[str | None] = mapped_column(String(40))
    format_source: Mapped[str | None] = mapped_column(String(8))
    labels_model: Mapped[str | None] = mapped_column(String(120))  # model behind AI labels
    # The last Pacific day asked for in an API sync; the next one restarts a little before it.
    api_synced_through: Mapped[date | None] = mapped_column(Date)


class ChannelImport(IdMixin, TimestampMixin, Base):
    """A file of metrics the user exported (e.g. from YouTube Studio) and mapped to our
    metrics. Deleting it removes the values it brought in."""

    __tablename__ = "channel_import"
    __table_args__ = (CheckConstraint("status in ('mapping','imported')", name="status_valid"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    channel_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("channel.id", ondelete="CASCADE"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )
    filename: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16), default=ImportStatus.MAPPING)
    content: Mapped[str] = mapped_column(Text)  # the CSV text, kept so mapping can be redone
    headers: Mapped[list[str]] = mapped_column(JSONB, default=list)
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    mapping: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    period_start: Mapped[date | None] = mapped_column(Date)  # for files of totals
    period_end: Mapped[date | None] = mapped_column(Date)
    videos_matched: Mapped[int] = mapped_column(Integer, default=0)
    values_imported: Mapped[int] = mapped_column(Integer, default=0)
    # Rows or cells left out, with why: [{"row": 3, "reason": "..."}] (first 50)
    skipped: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    skipped_count: Mapped[int] = mapped_column(Integer, default=0)
    imported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PerformanceSnapshot(IdMixin, TimestampMixin, Base):
    """One metric of one video over a period: a single day for daily data, or the period a
    file of totals covers. Always labelled with where it came from."""

    __tablename__ = "performance_snapshot"
    __table_args__ = (
        UniqueConstraint("video_id", "metric", "period_start", "period_end", "source"),
        CheckConstraint("source in ('api','user_import')", name="source_valid"),
        CheckConstraint("period_end >= period_start", name="period_valid"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    video_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("channel_video.id", ondelete="CASCADE"), index=True
    )
    metric: Mapped[str] = mapped_column(String(40))
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    value: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(16))
    import_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("channel_import.id", ondelete="CASCADE"), index=True
    )
