import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, Numeric, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from creatoros.db.base import Base, IdMixin


class ModelPrice(IdMixin, Base):
    """Price per million tokens for a provider model, effective from a date.

    Global (not per workspace) and read-only for the app role; set by operators.
    Missing rows mean "price unknown": costs are reported as unknown, never guessed.
    """

    __tablename__ = "model_price"
    __table_args__ = (UniqueConstraint("provider", "model", "effective_from"),)

    provider: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(128))
    input_usd_per_mtok: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    output_usd_per_mtok: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    cache_read_usd_per_mtok: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    cache_write_usd_per_mtok: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    # Optional higher rate when the prompt exceeds a size (e.g. long-context pricing).
    long_context_threshold_tokens: Mapped[int | None] = mapped_column(Integer)
    long_context_input_usd_per_mtok: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    long_context_output_usd_per_mtok: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(String(255))


class AIResponseCache(IdMixin, Base):
    """Cached provider responses for deterministic, repeatable requests. Per workspace (RLS)."""

    __tablename__ = "ai_response_cache"
    __table_args__ = (UniqueConstraint("workspace_id", "cache_key"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    cache_key: Mapped[str] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(128))
    response: Mapped[dict[str, Any]] = mapped_column(JSONB)
    hit_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
