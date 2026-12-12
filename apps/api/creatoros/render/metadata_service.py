"""A clip's title, description and hashtags: start an AI draft, read it, or save the user's own."""

import re
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from creatoros import audit
from creatoros.jobs import messages as job_messages
from creatoros.jobs import service as jobs
from creatoros.media import transcripts
from creatoros.media.service import MediaError
from creatoros.models import (
    Clip,
    ClipMetadata,
    JobStatus,
    MetadataStatus,
    ProcessingJob,
    TranscriptStatus,
)

_TAG = re.compile(r"[^\W_]+", re.UNICODE)


def current(db: Session, clip_id: uuid.UUID) -> ClipMetadata | None:
    return db.scalar(select(ClipMetadata).where(ClipMetadata.clip_id == clip_id))


def effective(db: Session, row: ClipMetadata) -> tuple[str, str | None]:
    if row.status in (MetadataStatus.QUEUED, MetadataStatus.RUNNING) and row.job_id:
        job = db.get(ProcessingJob, row.job_id)
        if job is not None and job.status == JobStatus.FAILED:
            return MetadataStatus.FAILED, job_messages.error_message(job, "Failed.")
        if job is not None and job.status == JobStatus.CANCELLED:
            return MetadataStatus.FAILED, "Cancelled."
    return row.status, row.error


def _row(db: Session, clip: Clip, user_id: uuid.UUID) -> ClipMetadata:
    row = current(db, clip.id)
    if row is None:
        row = ClipMetadata(workspace_id=clip.workspace_id, clip_id=clip.id, created_by=user_id)
        db.add(row)
    return row


def start(db: Session, clip: Clip, user_id: uuid.UUID) -> ClipMetadata:
    t = transcripts.current(db, clip.asset_id)
    if t is None or transcripts.effective(db, t)[0] != TranscriptStatus.READY:
        raise MediaError(
            "Transcribe the media item first: the draft is written from the clip's words."
        )
    existing = current(db, clip.id)
    if existing is not None and effective(db, existing)[0] in (
        MetadataStatus.QUEUED,
        MetadataStatus.RUNNING,
    ):
        raise MediaError("A draft is already being written.")
    row = _row(db, clip, user_id)
    row.status, row.error, row.finished_at = MetadataStatus.QUEUED, None, None
    db.flush()
    audit.record(
        db,
        "media.clip_metadata_requested",
        workspace_id=clip.workspace_id,
        actor_user_id=user_id,
        target_type="clip",
        target_id=clip.id,
    )
    db.commit()
    job = jobs.submit(
        db,
        workspace_id=clip.workspace_id,
        kind="clip.metadata",
        input={"metadata_id": str(row.id)},
        created_by=user_id,
    )
    row.job_id = job.id
    db.commit()
    db.refresh(row)
    return row


def edit(
    db: Session,
    clip: Clip,
    user_id: uuid.UUID,
    title: str,
    description: str,
    hashtags: list[str],
) -> ClipMetadata:
    row = _row(db, clip, user_id)
    if effective(db, row)[0] in (MetadataStatus.QUEUED, MetadataStatus.RUNNING):
        raise MediaError("Wait for the draft to finish before editing it.")
    tags: list[str] = []
    for raw in hashtags:
        tag = "".join(_TAG.findall(raw))
        if tag and tag.lower() not in {t.lower() for t in tags}:
            tags.append(tag)
    row.title = " ".join(title.split())
    row.description = " ".join(description.split())
    row.hashtags = tags
    row.status, row.error = MetadataStatus.READY, None
    row.edited_at = datetime.now(UTC)
    if row.start_seconds is None:
        row.start_seconds, row.end_seconds = clip.start_seconds, clip.end_seconds
    audit.record(
        db,
        "media.clip_metadata_edited",
        workspace_id=clip.workspace_id,
        actor_user_id=user_id,
        target_type="clip",
        target_id=clip.id,
    )
    db.commit()
    db.refresh(row)
    return row
