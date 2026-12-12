import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from creatoros.db.base import Base, IdMixin, TimestampMixin


class PubState(StrEnum):
    GENERATED = "generated"
    VERIFIED = "verified"
    READY_FOR_REVIEW = "ready_for_review"
    APPROVED = "approved"
    UPLOADED_PRIVATE = "uploaded_private"
    FINAL_REVIEW = "final_review"
    PUBLISHED = "published"
    FAILED = "failed"


class Publication(IdMixin, TimestampMixin, Base):
    """A package on its way to being published. The state only moves through the transitions
    in `creatoros.publishing.workflow`, each written to the audit log."""

    __tablename__ = "publication"
    __table_args__ = (
        CheckConstraint(
            "state in ('generated','verified','ready_for_review','approved','uploaded_private',"
            "'final_review','published','failed')",
            name="state_valid",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("media_asset.id", ondelete="CASCADE"), index=True
    )
    package_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("content_package.id", ondelete="CASCADE"), unique=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )
    platform: Mapped[str] = mapped_column(String(16), default="youtube")
    state: Mapped[str] = mapped_column(String(20), default=PubState.GENERATED)
    # When the creator plans to publish. Not a platform schedule until uploaded with publishAt.
    planned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Hash of the package text and thumbnail when it was verified; an edit invalidates it.
    verified_hash: Mapped[str | None] = mapped_column(String(64))
    checks: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # For the upload step: one key per publication so a retried upload can't duplicate.
    idempotency_key: Mapped[uuid.UUID] = mapped_column(default=uuid.uuid4, unique=True)
    error: Mapped[str | None] = mapped_column(String(500))
