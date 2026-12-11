import math
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from botocore.exceptions import ClientError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from creatoros import audit, storage
from creatoros.config import get_settings
from creatoros.db.base import uuid7
from creatoros.files import policy
from creatoros.jobs import service as jobs
from creatoros.models import (
    ClipRender,
    FilePurpose,
    FileStatus,
    MediaAsset,
    MediaDerivative,
    SourceDocument,
    StoredFile,
)

MAX_PARTS = 10_000  # S3 limit


class FileInUseError(Exception):
    pass


class UploadError(Exception):
    """Client-correctable upload problem; message is shown to the user."""


@dataclass(frozen=True)
class SingleUpload:
    url: str
    headers: dict[str, str]


@dataclass(frozen=True)
class MultipartUpload:
    part_size: int
    part_count: int


def storage_used(db: Session, workspace_id: uuid.UUID) -> int:
    """Bytes the workspace stores: uploads, derived media files and renders."""
    used = db.scalar(
        select(func.coalesce(func.sum(StoredFile.size_bytes), 0)).where(
            StoredFile.workspace_id == workspace_id,
            StoredFile.status.not_in([FileStatus.REJECTED, FileStatus.ABORTED]),
        )
    )
    derived = db.scalar(
        select(func.coalesce(func.sum(MediaDerivative.size_bytes), 0)).where(
            MediaDerivative.workspace_id == workspace_id
        )
    )
    renders = db.scalar(
        select(func.coalesce(func.sum(ClipRender.size_bytes), 0)).where(
            ClipRender.workspace_id == workspace_id
        )
    )
    return int(used or 0) + int(derived or 0) + int(renders or 0)


def create_upload(
    db: Session,
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    filename: str,
    size_bytes: int,
    purpose: FilePurpose,
    declared_content_type: str,
) -> tuple[StoredFile, SingleUpload | MultipartUpload]:
    settings = get_settings()
    name = policy.sanitize_filename(filename)
    content_type = policy.content_type_for(purpose, name)
    if content_type is None:
        allowed = ", ".join(sorted(policy.EXTENSIONS[purpose]))
        raise UploadError(f"Unsupported file type for {purpose}. Allowed: {allowed}")
    if size_bytes <= 0:
        raise UploadError("File is empty")
    if size_bytes > policy.max_bytes(purpose):
        raise UploadError(f"File exceeds the {policy.max_bytes(purpose)} byte limit for {purpose}")
    if storage_used(db, workspace_id) + size_bytes > settings.max_workspace_storage_bytes:
        raise UploadError("Workspace storage limit reached")

    file_id = uuid7()
    file = StoredFile(
        id=file_id,
        workspace_id=workspace_id,
        created_by=user_id,
        purpose=purpose,
        filename=name,
        declared_content_type=declared_content_type[:127],
        size_bytes=size_bytes,
        storage_key=storage.object_key(workspace_id, file_id),
    )
    instructions: SingleUpload | MultipartUpload
    if size_bytes > settings.multipart_threshold_bytes:
        part_size = max(settings.multipart_min_part_bytes, math.ceil(size_bytes / MAX_PARTS))
        file.multipart_upload_id = storage.create_multipart(file.storage_key, content_type)
        file.part_size_bytes = part_size
        instructions = MultipartUpload(part_size, math.ceil(size_bytes / part_size))
    else:
        url = storage.presign_put(file.storage_key, content_type, size_bytes)
        instructions = SingleUpload(url, {"Content-Type": content_type})
    db.add(file)
    db.commit()
    return file, instructions


def part_count(file: StoredFile) -> int:
    assert file.part_size_bytes
    return math.ceil(file.size_bytes / file.part_size_bytes)


def presign_parts(file: StoredFile, part_numbers: list[int]) -> list[tuple[int, str]]:
    if file.status != FileStatus.PENDING or not file.multipart_upload_id:
        raise UploadError("This upload is not an open multipart upload")
    total = part_count(file)
    bad = [n for n in part_numbers if not 1 <= n <= total]
    if bad:
        raise UploadError(f"Part numbers must be between 1 and {total}")
    upload_id = file.multipart_upload_id
    return [(n, storage.presign_part(file.storage_key, upload_id, n)) for n in part_numbers]


def complete(
    db: Session, file: StoredFile, user_id: uuid.UUID, parts: list[tuple[int, str]] | None
) -> StoredFile:
    if file.status != FileStatus.PENDING:
        raise UploadError(f"Upload is already {file.status}")
    if file.multipart_upload_id:
        if not parts or sorted(n for n, _ in parts) != list(range(1, part_count(file) + 1)):
            raise UploadError("All parts must be listed exactly once")
        try:
            storage.complete_multipart(file.storage_key, file.multipart_upload_id, parts)
        except ClientError:
            raise UploadError("The storage service rejected the parts; re-upload them") from None
        file.multipart_upload_id = None
    if storage.head(file.storage_key) is None:
        raise UploadError("No data has been uploaded yet")
    file.status = FileStatus.UPLOADED
    file.completed_at = datetime.now(UTC)
    db.commit()
    job = jobs.submit(
        db,
        workspace_id=file.workspace_id,
        kind="file.inspect",
        input={"file_id": str(file.id)},
        created_by=user_id,
        idempotency_key=f"file.inspect:{file.id}",
    )
    db.refresh(file)
    file.inspect_job_id = job.id
    db.commit()
    return file


def abort(db: Session, file: StoredFile) -> StoredFile:
    if file.status != FileStatus.PENDING:
        raise UploadError(f"Upload is already {file.status}")
    if file.multipart_upload_id:
        storage.abort_multipart(file.storage_key, file.multipart_upload_id)
        file.multipart_upload_id = None
    else:
        storage.delete(file.storage_key)  # in case bytes arrived without completion
    file.status = FileStatus.ABORTED
    db.commit()
    return file


def delete(db: Session, file: StoredFile, user_id: uuid.UUID) -> None:
    """Delete stored bytes and the record. Only call on an explicit user request."""
    if db.scalar(select(SourceDocument.id).where(SourceDocument.file_id == file.id).limit(1)):
        raise FileInUseError("This file is used by a source. Remove the source first.")
    if db.scalar(select(MediaAsset.id).where(MediaAsset.file_id == file.id).limit(1)):
        raise FileInUseError("This file is used by a media item. Remove the media item first.")
    if file.multipart_upload_id:
        storage.abort_multipart(file.storage_key, file.multipart_upload_id)
    storage.delete(file.storage_key)
    audit.record(
        db,
        "file.deleted",
        workspace_id=file.workspace_id,
        actor_user_id=user_id,
        target_type="stored_file",
        target_id=file.id,
        data={"filename": file.filename, "size_bytes": file.size_bytes},
    )
    db.delete(file)
    db.commit()
