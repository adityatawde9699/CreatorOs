import uuid
from enum import StrEnum
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from creatoros.db.base import Base, IdMixin, TimestampMixin


class Provenance(StrEnum):
    USER_PROVIDED = "user_provided"  # the creator told us
    OBSERVED = "observed"  # seen in their content (e.g. topics of imported videos)
    MEASURED = "measured"  # computed from platform data, with its numbers
    HYPOTHESIS = "hypothesis"  # a guess, never shown as fact


class ProfileAttribute(IdMixin, TimestampMixin, Base):
    """One attribute of a workspace's creator, brand or audience profile, with where it came
    from. The allowed profiles and keys are defined in `creatoros.profiles.catalogue`."""

    __tablename__ = "profile_attribute"
    __table_args__ = (
        UniqueConstraint("workspace_id", "profile", "key"),
        CheckConstraint("profile in ('creator','brand','audience')", name="profile_valid"),
        CheckConstraint(
            "provenance in ('user_provided','observed','measured','hypothesis')",
            name="provenance_valid",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    profile: Mapped[str] = mapped_column(String(16))
    key: Mapped[str] = mapped_column(String(40))
    value: Mapped[Any] = mapped_column(JSONB)
    provenance: Mapped[str] = mapped_column(String(16))
    # Why we believe it: the person's note, or for measured values the numbers and sample size.
    note: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )
