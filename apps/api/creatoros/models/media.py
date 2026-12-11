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


class MediaStatus(StrEnum):
    QUEUED = "queued"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"


class DerivativeKind(StrEnum):
    PROXY = "proxy"  # 720p H.264/AAC MP4 (video) or AAC M4A (audio) for playback in the browser
    AUDIO = "audio"  # 16 kHz mono 16-bit WAV for transcription and audio analysis
    WAVEFORM = "waveform"  # JSON min/max peaks
    SPRITE = "sprite"  # JPEG grid of thumbnails for scrubbing
    POSTER = "poster"  # one JPEG frame


class MediaAsset(IdMixin, TimestampMixin, Base):
    """A verified video or audio file, probed with ffprobe. The original is never modified."""

    __tablename__ = "media_asset"
    __table_args__ = (
        UniqueConstraint("workspace_id", "file_id"),
        CheckConstraint("status in ('queued','processing','ready','failed')", name="status_valid"),
        CheckConstraint("kind is null or kind in ('video','audio')", name="kind_valid"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    # RESTRICT: clips and transcripts must keep pointing at the real original.
    file_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stored_file.id", ondelete="RESTRICT"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )
    title: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(16), default=MediaStatus.QUEUED)
    kind: Mapped[str | None] = mapped_column(String(8))
    duration_seconds: Mapped[float | None] = mapped_column(Float)
    container: Mapped[str | None] = mapped_column(String(64))
    width: Mapped[int | None] = mapped_column(Integer)  # as displayed (rotation applied)
    height: Mapped[int | None] = mapped_column(Integer)
    frame_rate: Mapped[float | None] = mapped_column(Float)
    video_codec: Mapped[str | None] = mapped_column(String(32))
    audio_codec: Mapped[str | None] = mapped_column(String(32))
    sample_rate: Mapped[int | None] = mapped_column(Integer)
    channels: Mapped[int | None] = mapped_column(Integer)
    bit_rate: Mapped[int | None] = mapped_column(BigInteger)
    probe: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # trimmed ffprobe output
    warnings: Mapped[list[str]] = mapped_column(JSONB, default=list)
    error: Mapped[str | None] = mapped_column(String(500))
    ingest_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("processing_job.id", ondelete="SET NULL")
    )
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MediaDerivative(IdMixin, TimestampMixin, Base):
    """A file made from the original by FFmpeg, verified with ffprobe, in object storage."""

    __tablename__ = "media_derivative"
    __table_args__ = (
        UniqueConstraint("asset_id", "kind"),
        CheckConstraint(
            "kind in ('proxy','audio','waveform','sprite','poster')", name="kind_valid"
        ),
        CheckConstraint("size_bytes > 0", name="size_positive"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("media_asset.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(16))
    storage_key: Mapped[str] = mapped_column(String(255), unique=True)
    content_type: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    meta: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # what ffprobe confirmed


class TranscriptStatus(StrEnum):
    QUEUED = "queued"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"


class Transcript(IdMixin, TimestampMixin, Base):
    """The words spoken in a media item, with timing. One per item; re-running replaces it."""

    __tablename__ = "transcript"
    __table_args__ = (
        UniqueConstraint("asset_id"),
        CheckConstraint("status in ('queued','processing','ready','failed')", name="status_valid"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("media_asset.id", ondelete="CASCADE"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(16), default=TranscriptStatus.QUEUED)
    requested_language: Mapped[str | None] = mapped_column(String(16))
    language: Mapped[str | None] = mapped_column(String(16))
    provider: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(128))
    diarized: Mapped[bool] = mapped_column(default=False)
    duration_seconds: Mapped[float | None] = mapped_column(Float)
    word_count: Mapped[int] = mapped_column(Integer, default=0)
    segment_count: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(String(500))
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("processing_job.id", ondelete="SET NULL")
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TranscriptSegment(IdMixin, Base):
    """A stretch of speech (one speaker, roughly a sentence). `words` keep their own timing:
    [{"w": text, "s": start, "e": end, "p": confidence or null, "x": true if edited}]."""

    __tablename__ = "transcript_segment"
    __table_args__ = (UniqueConstraint("transcript_id", "ordinal"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    transcript_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("transcript.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    start_seconds: Mapped[float] = mapped_column(Float)
    end_seconds: Mapped[float] = mapped_column(Float)
    speaker: Mapped[str | None] = mapped_column(String(64))
    text: Mapped[str] = mapped_column(Text)
    words: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    edited: Mapped[bool] = mapped_column(default=False)
    # The model's text before the first person's edit, kept for word error rate (2f).
    original_text: Mapped[str | None] = mapped_column(Text)
