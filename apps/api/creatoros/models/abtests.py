import uuid
from datetime import date
from typing import Any

from sqlalchemy import CheckConstraint, Date, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from creatoros.db.base import Base, IdMixin, TimestampMixin


class AbTest(IdMixin, TimestampMixin, Base):
    """A YouTube Studio title/thumbnail test, recorded by the user (the API doesn't expose
    tests). Variants point at packages; results are what Studio showed, entered by hand."""

    __tablename__ = "ab_test"
    __table_args__ = (
        CheckConstraint("kind in ('title','thumbnail','both')", name="kind_valid"),
        CheckConstraint(
            "outcome is null or outcome in ('winner','performed_same','inconclusive')",
            name="outcome_valid",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("media_asset.id", ondelete="CASCADE"), index=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )
    kind: Mapped[str] = mapped_column(String(16))
    # [{"package_id": ..., "title": snapshot, "thumbnail_id": ...}] in the order uploaded
    variants: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    started_on: Mapped[date] = mapped_column(Date)
    ended_on: Mapped[date | None] = mapped_column(Date)
    outcome: Mapped[str | None] = mapped_column(String(16))
    winner: Mapped[int | None] = mapped_column(Integer)  # index into variants
    watch_time_shares: Mapped[list[float] | None] = mapped_column(JSONB)  # % as Studio showed
    notes: Mapped[str | None] = mapped_column(Text)
