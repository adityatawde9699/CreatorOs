"""Moment detection runs and clips: start a run, store its results, change a clip's status."""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from creatoros import audit
from creatoros.jobs import service as jobs
from creatoros.media import transcripts
from creatoros.media.service import MediaError, effective_status
from creatoros.models import (
    Clip,
    ClipStatus,
    DetectedMoment,
    DetectionStatus,
    JobStatus,
    MediaAsset,
    MediaStatus,
    MomentDetection,
    ProcessingJob,
    TranscriptStatus,
)
from creatoros.moments.settings import DetectionSettings

RELINK_IOU = 0.5  # a kept clip this similar to a new moment stands in for its candidate


def current(db: Session, asset_id: uuid.UUID) -> MomentDetection | None:
    return db.scalar(select(MomentDetection).where(MomentDetection.asset_id == asset_id))


def effective(db: Session, d: MomentDetection) -> tuple[str, str | None]:
    if d.status in (DetectionStatus.QUEUED, DetectionStatus.RUNNING) and d.job_id:
        job = db.get(ProcessingJob, d.job_id)
        if job is not None and job.status == JobStatus.FAILED:
            return DetectionStatus.FAILED, (job.error or {}).get("message") or "Failed."
        if job is not None and job.status == JobStatus.CANCELLED:
            return DetectionStatus.FAILED, "Detection was cancelled."
    return d.status, d.error


def start(
    db: Session, asset: MediaAsset, user_id: uuid.UUID, settings: DetectionSettings
) -> MomentDetection:
    if effective_status(db, asset)[0] != MediaStatus.READY:
        raise MediaError("The media item isn't ready yet.")
    t = transcripts.current(db, asset.id)
    if t is None or transcripts.effective(db, t)[0] != TranscriptStatus.READY:
        raise MediaError("Transcribe the media item first: moments are found in its transcript.")
    if not t.word_count:
        raise MediaError("The transcript has no words, so there are no moments to find.")
    d = current(db, asset.id)
    if d is not None:
        if effective(db, d)[0] in (DetectionStatus.QUEUED, DetectionStatus.RUNNING):
            raise MediaError("Moment detection is already running.")
    else:
        d = MomentDetection(workspace_id=asset.workspace_id, asset_id=asset.id)
        db.add(d)
    d.status, d.error, d.created_by = DetectionStatus.QUEUED, None, user_id
    d.settings = settings.model_dump(mode="json")
    d.finished_at = None
    db.flush()
    audit.record(
        db,
        "media.moments_requested",
        workspace_id=asset.workspace_id,
        actor_user_id=user_id,
        target_type="moment_detection",
        target_id=d.id,
        data={"use_ai": settings.use_ai, "keywords": len(settings.keywords)},
    )
    db.commit()  # before dispatch: an eager or fast worker may finish first
    job = jobs.submit(
        db,
        workspace_id=asset.workspace_id,
        kind="media.detect_moments",
        input={"detection_id": str(d.id)},
        created_by=user_id,
    )
    d.job_id = job.id
    db.commit()
    db.refresh(d)
    return d


def moments(db: Session, detection_id: uuid.UUID) -> list[DetectedMoment]:
    return list(
        db.scalars(
            select(DetectedMoment)
            .where(DetectedMoment.detection_id == detection_id)
            .order_by(DetectedMoment.rank)
        )
    )


def clips(db: Session, asset_id: uuid.UUID) -> list[Clip]:
    return list(
        db.scalars(select(Clip).where(Clip.asset_id == asset_id).order_by(Clip.start_seconds))
    )


def _iou(a0: float, a1: float, b0: float, b1: float) -> float:
    shared = max(0.0, min(a1, b1) - max(a0, b0))
    return shared / (max(a1, b1) - min(a0, b0))


def store(db: Session, d: MomentDetection, found: Sequence[DetectedMoment]) -> None:
    """Replace the run's moments. Untouched candidate clips go with them; clips the user
    favourited, rejected or approved stay, and are linked to a matching new moment."""
    old = select(DetectedMoment.id).where(DetectedMoment.detection_id == d.id)
    db.execute(delete(Clip).where(Clip.moment_id.in_(old), Clip.status == ClipStatus.CANDIDATE))
    db.execute(delete(DetectedMoment).where(DetectedMoment.detection_id == d.id))
    db.flush()
    kept = [c for c in clips(db, d.asset_id) if c.moment_id is None]
    for m in found:
        db.add(m)
        db.flush()
        similar = [(_iou(c.start_seconds, c.end_seconds, m.start_seconds, m.end_seconds), c)
                   for c in kept]  # fmt: skip
        best = max(similar, key=lambda pair: pair[0], default=None)
        match = best[1] if best and best[0] >= RELINK_IOU else None
        if match is not None:
            match.moment_id = m.id
            kept.remove(match)
            continue
        db.add(
            Clip(
                workspace_id=d.workspace_id,
                asset_id=d.asset_id,
                moment_id=m.id,
                created_by=d.created_by,
                start_seconds=m.start_seconds,
                end_seconds=m.end_seconds,
                title=m.title,
            )
        )
    d.moment_count = len(found)


def set_status(db: Session, clip: Clip, status: ClipStatus, user_id: uuid.UUID) -> Clip:
    if clip.status != status:
        previous = clip.status
        clip.status = status
        clip.status_changed_at = datetime.now(UTC)
        audit.record(
            db,
            "media.clip_status_changed",
            workspace_id=clip.workspace_id,
            actor_user_id=user_id,
            target_type="clip",
            target_id=clip.id,
            data={"from": previous, "to": status},
        )
    db.commit()
    db.refresh(clip)
    return clip
