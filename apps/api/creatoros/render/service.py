"""Clip renders: start one, list, and remove."""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from creatoros import audit, storage
from creatoros.config import get_settings
from creatoros.files.service import storage_used
from creatoros.jobs import messages as job_messages
from creatoros.jobs import service as jobs
from creatoros.media.service import MediaError, effective_status
from creatoros.models import (
    Clip,
    ClipRender,
    ClipStatus,
    JobStatus,
    MediaAsset,
    MediaStatus,
    ProcessingJob,
    RenderStatus,
)
from creatoros.render.settings import VIDEO_TEMPLATES, RenderSettings

MAX_ACTIVE_PER_CLIP = 3


def effective(db: Session, r: ClipRender) -> tuple[str, str | None]:
    if r.status in (RenderStatus.QUEUED, RenderStatus.RENDERING) and r.job_id:
        job = db.get(ProcessingJob, r.job_id)
        if job is not None and job.status == JobStatus.FAILED:
            return RenderStatus.FAILED, job_messages.error_message(job, "Failed.")
        if job is not None and job.status == JobStatus.CANCELLED:
            return RenderStatus.FAILED, "The render was cancelled."
    return r.status, r.error


def renders(db: Session, clip_id: uuid.UUID) -> list[ClipRender]:
    return list(
        db.scalars(
            select(ClipRender)
            .where(ClipRender.clip_id == clip_id)
            .order_by(ClipRender.created_at.desc())
        )
    )


def start(db: Session, clip: Clip, user_id: uuid.UUID, settings: RenderSettings) -> ClipRender:
    asset = db.get_one(MediaAsset, clip.asset_id)
    if effective_status(db, asset)[0] != MediaStatus.READY:
        raise MediaError("The media item isn't ready.")
    if clip.status == ClipStatus.REJECTED:
        raise MediaError("This clip was rejected. Change its status to render it.")
    if asset.audio_codec is None:
        raise MediaError("This media item has no audio, so its loudness can't be normalised.")
    if asset.kind != "video" and settings.template in VIDEO_TEMPLATES:
        raise MediaError("This item is audio only: use the waveform template.")
    active = [
        r
        for r in renders(db, clip.id)
        if effective(db, r)[0] in (RenderStatus.QUEUED, RenderStatus.RENDERING)
    ]
    if len(active) >= MAX_ACTIVE_PER_CLIP:
        raise MediaError(f"This clip already has {len(active)} renders in progress.")
    if storage_used(db, clip.workspace_id) >= get_settings().max_workspace_storage_bytes:
        raise MediaError("Workspace storage limit reached.")
    r = ClipRender(
        workspace_id=clip.workspace_id,
        clip_id=clip.id,
        asset_id=clip.asset_id,
        created_by=user_id,
        settings=settings.model_dump(mode="json"),
        start_seconds=clip.start_seconds,
        end_seconds=clip.end_seconds,
    )
    db.add(r)
    db.flush()
    audit.record(
        db,
        "media.render_requested",
        workspace_id=clip.workspace_id,
        actor_user_id=user_id,
        target_type="clip_render",
        target_id=r.id,
        data={"template": settings.template, "captions": settings.captions},
    )
    db.commit()  # before dispatch: an eager or fast worker may finish first
    job = jobs.submit(
        db,
        workspace_id=clip.workspace_id,
        kind="clip.render",
        input={"render_id": str(r.id)},
        created_by=user_id,
    )
    r.job_id = job.id
    db.commit()
    db.refresh(r)
    return r


def remove(db: Session, r: ClipRender, user_id: uuid.UUID) -> None:
    if effective(db, r)[0] in (RenderStatus.QUEUED, RenderStatus.RENDERING):
        raise MediaError("Cancel the render's job before removing it.")
    if r.storage_key:
        storage.delete(r.storage_key)
    if r.poster_key:
        storage.delete(r.poster_key)
    audit.record(
        db,
        "media.render_removed",
        workspace_id=r.workspace_id,
        actor_user_id=user_id,
        target_type="clip_render",
        target_id=r.id,
    )
    db.delete(r)
    db.commit()
