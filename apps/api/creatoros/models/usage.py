import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    Numeric,
    String,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from creatoros.db.base import Base, IdMixin, TimestampMixin


class UsageRecord(IdMixin, Base):
    """One row per external provider call or metered processing operation."""

    __tablename__ = "usage_record"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("processing_job.id", ondelete="SET NULL")
    )
    capability: Mapped[str] = mapped_column(
        String(32)
    )  # llm, embedding, transcription, image, media, storage
    provider: Mapped[str] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(128))
    operation: Mapped[str] = mapped_column(String(64))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    units: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    unit_type: Mapped[str | None] = mapped_column(String(32))  # e.g. audio_seconds, images, bytes
    cost_usd_estimate: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    cache_hit: Mapped[bool] = mapped_column(default=False)
    cached_input_tokens: Mapped[int | None] = mapped_column(Integer)
    cache_write_tokens: Mapped[int | None] = mapped_column(Integer)
    succeeded: Mapped[bool] = mapped_column(default=True, server_default="true")
    error_type: Mapped[str | None] = mapped_column(String(64))
    provider_request_id: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class ProviderConfig(IdMixin, TimestampMixin, Base):
    __tablename__ = "provider_config"
    __table_args__ = (
        CheckConstraint(
            "capability in ('llm','embedding','transcription','image')", name="capability_valid"
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    capability: Mapped[str] = mapped_column(String(32))
    provider: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(128))
    label: Mapped[str | None] = mapped_column(String(120))
    # Required for OpenAI-compatible endpoints; validated against SSRF rules on save and use.
    base_url: Mapped[str | None] = mapped_column(String(512))
    # Workspace-supplied API key, envelope-encrypted; null means use the platform key.
    encrypted_api_key: Mapped[bytes | None] = mapped_column(LargeBinary)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    is_default: Mapped[bool] = mapped_column(default=False)
    enabled: Mapped[bool] = mapped_column(default=True)
