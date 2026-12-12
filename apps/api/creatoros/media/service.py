"""Media items: create from a verified media file, reprocess, remove."""

import contextlib
import uuid

from botocore.exceptions import ClientError
from sqlalchemy import select
from sqlalchemy.orm import Session

from creatoros import audit, storage
from creatoros.jobs import messages as job_messages
from creatoros.jobs import service as jobs
from creatoros.models import (
    FilePurpose,
    FileStatus,
    JobStatus,
    MediaAsset,
    MediaDerivative,
    MediaStatus,
    ProcessingJob,
    StoredFile,
)


class MediaError(Exception):
    """Client-correctable problem; the message is shown to the user."""


def _submit(db: Session, asset: MediaAsset, user_id: uuid.UUID, *, force: bool) -> None:
    job = jobs.submit(
        db,
        workspace_id=asset.workspace_id,
        kind="media.ingest",
        input={"asset_id": str(asset.id), "force": force},
        created_by=user_id,
        idempotency_key=None if force else f"media.ingest:{asset.id}",
    )
    asset.ingest_job_id = job.id


def create(
    db: Session, *, workspace_id: uuid.UUID, user_id: uuid.UUID, file: StoredFile
) -> MediaAsset:
    """Register a verified media file and queue its processing (idempotent per file)."""
    existing = db.scalar(
        select(MediaAsset).where(
            MediaAsset.workspace_id == workspace_id, MediaAsset.file_id == file.id
        )
    )
    if existing is not None:
        return existing
    if file.purpose != FilePurpose.MEDIA:
        raise MediaError("Only video and audio files can be added as media.")
    if file.status != FileStatus.VERIFIED:
        raise MediaError("The file has not been verified yet.")
    asset = MediaAsset(
        workspace_id=workspace_id,
        file_id=file.id,
        created_by=user_id,
        title=file.filename,
        warnings=[],
    )
    db.add(asset)
    db.flush()
    audit.record(
        db,
        "media.created",
        workspace_id=workspace_id,
        actor_user_id=user_id,
        target_type="media_asset",
        target_id=asset.id,
        data={"filename": file.filename},
    )
    _submit(db, asset, user_id, force=False)
    db.commit()
    return asset


def reprocess(db: Session, asset: MediaAsset, user_id: uuid.UUID) -> MediaAsset:
    if effective_status(db, asset)[0] in (MediaStatus.QUEUED, MediaStatus.PROCESSING):
        raise MediaError("This media item is already being processed.")
    asset.status = MediaStatus.QUEUED
    asset.error = None
    db.commit()  # before dispatch: an eager or fast worker may finish first
    _submit(db, asset, user_id, force=True)
    db.commit()
    db.refresh(asset)
    return asset


def derivatives(db: Session, asset_id: uuid.UUID) -> dict[str, MediaDerivative]:
    rows = db.scalars(select(MediaDerivative).where(MediaDerivative.asset_id == asset_id))
    return {d.kind: d for d in rows}


def remove(db: Session, asset: MediaAsset, user_id: uuid.UUID) -> None:
    """Delete the item and its derived files. The original file is kept."""
    if effective_status(db, asset)[0] == MediaStatus.PROCESSING:
        raise MediaError("Cancel processing before removing this media item.")
    for d in derivatives(db, asset.id).values():
        with contextlib.suppress(ClientError):
            storage.delete(d.storage_key)
    audit.record(
        db,
        "media.deleted",
        workspace_id=asset.workspace_id,
        actor_user_id=user_id,
        target_type="media_asset",
        target_id=asset.id,
        data={"title": asset.title},
    )
    db.delete(asset)
    db.commit()


def effective_status(db: Session, asset: MediaAsset) -> tuple[str, str | None]:
    """The item's status, accounting for a processing job that failed or was cancelled."""
    if asset.status in (MediaStatus.QUEUED, MediaStatus.PROCESSING) and asset.ingest_job_id:
        job = db.get(ProcessingJob, asset.ingest_job_id)
        if job is not None and job.status == JobStatus.FAILED:
            return MediaStatus.FAILED, job_messages.error_message(job, "Processing failed.")
        if job is not None and job.status == JobStatus.CANCELLED:
            return MediaStatus.FAILED, "Processing was cancelled."
    return asset.status, asset.error
