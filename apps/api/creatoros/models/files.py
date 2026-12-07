import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from creatoros.db.base import Base, IdMixin, TimestampMixin


class FileStatus(StrEnum):
    PENDING = "pending"  # URL issued, bytes not confirmed
    UPLOADED = "uploaded"  # client reported completion; inspection queued
    VERIFIED = "verified"  # content checked against the purpose's allowlist
    REJECTED = "rejected"  # failed inspection; stored bytes deleted
    ABORTED = "aborted"


class FilePurpose(StrEnum):
    DOCUMENT = "document"
    MEDIA = "media"
    IMAGE = "image"


class StoredFile(IdMixin, TimestampMixin, Base):
    """A file in object storage. Bytes never live in the database."""

    __tablename__ = "stored_file"
    __table_args__ = (
        CheckConstraint(
            "status in ('pending','uploaded','verified','rejected','aborted')", name="status_valid"
        ),
        CheckConstraint("purpose in ('document','media','image')", name="purpose_valid"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspace.id", ondelete="CASCADE"), index=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id", ondelete="SET NULL")
    )
    purpose: Mapped[str] = mapped_column(String(16))
    filename: Mapped[str] = mapped_column(String(255))  # display only, sanitised
    declared_content_type: Mapped[str] = mapped_column(String(127))
    detected_content_type: Mapped[str | None] = mapped_column(String(127))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    storage_key: Mapped[str] = mapped_column(String(255), unique=True)
    multipart_upload_id: Mapped[str | None] = mapped_column(String(255))
    part_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    sha256: Mapped[str | None] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default=FileStatus.PENDING)
    rejection_reason: Mapped[str | None] = mapped_column(String(255))
    inspect_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("processing_job.id", ondelete="SET NULL")
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
