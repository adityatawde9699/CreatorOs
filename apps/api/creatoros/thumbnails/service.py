"""Thumbnails for a video: pick candidate frames (a job), then design, render and check
thumbnails (rendering takes a fraction of a second, so it happens in the request)."""

import io
import os
import tempfile
import uuid

from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from creatoros import audit, storage
from creatoros.jobs import messages as job_messages
from creatoros.jobs import service as jobs
from creatoros.media.service import MediaError
from creatoros.models import (
    FrameSet,
    JobStatus,
    MediaAsset,
    MediaStatus,
    ProcessingJob,
    Thumbnail,
    ThumbnailFrame,
)
from creatoros.thumbnails import design

MAX_THUMBNAILS = 12  # per media item
ACTIVE = ("queued", "running")


def current_set(db: Session, asset_id: uuid.UUID) -> FrameSet | None:
    return db.scalar(select(FrameSet).where(FrameSet.asset_id == asset_id))


def effective(db: Session, row: FrameSet) -> tuple[str, str | None]:
    if row.status in ACTIVE and row.job_id:
        job = db.get(ProcessingJob, row.job_id)
        if job is not None and job.status == JobStatus.FAILED:
            return "failed", job_messages.error_message(job, "Failed.")
        if job is not None and job.status == JobStatus.CANCELLED:
            return "failed", "Cancelled."
    return row.status, row.error


def frames(db: Session, set_id: uuid.UUID) -> list[ThumbnailFrame]:
    return list(
        db.scalars(
            select(ThumbnailFrame)
            .where(ThumbnailFrame.set_id == set_id)
            .order_by(ThumbnailFrame.rank)
        )
    )


def start_frames(db: Session, asset: MediaAsset, user_id: uuid.UUID) -> FrameSet:
    if asset.status != MediaStatus.READY:
        raise MediaError("The media item isn't ready yet.")
    if asset.kind != "video":
        raise MediaError("Thumbnails are picked from video frames; this item is audio only.")
    row = current_set(db, asset.id)
    if row is not None and effective(db, row)[0] in ACTIVE:
        raise MediaError("Frames are already being picked.")
    if row is None:
        row = FrameSet(workspace_id=asset.workspace_id, asset_id=asset.id)
        db.add(row)
    row.status, row.error, row.finished_at = "queued", None, None
    db.flush()
    audit.record(
        db,
        "media.thumbnail_frames_requested",
        workspace_id=asset.workspace_id,
        actor_user_id=user_id,
        target_type="media_asset",
        target_id=asset.id,
    )
    db.commit()
    job = jobs.submit(
        db,
        workspace_id=asset.workspace_id,
        kind="media.thumbnail_frames",
        input={"set_id": str(row.id)},
        created_by=user_id,
    )
    row.job_id = job.id
    db.commit()
    return row


def thumbnails(db: Session, asset_id: uuid.UUID) -> list[Thumbnail]:
    return list(
        db.scalars(
            select(Thumbnail).where(Thumbnail.asset_id == asset_id).order_by(Thumbnail.created_at)
        )
    )


def _load(key: str) -> Image.Image:
    with tempfile.TemporaryDirectory(prefix="thumb-") as tmp:
        path = os.path.join(tmp, "frame.jpg")
        storage.download_file(key, path)
        with Image.open(path) as img:
            return img.convert("RGB")


def _put_image(key: str, img: Image.Image, fmt: str, content_type: str) -> None:
    buf = io.BytesIO()
    img.save(buf, fmt, **({"quality": 92} if fmt == "JPEG" else {"optimize": True}))
    with tempfile.NamedTemporaryFile(suffix="." + fmt.lower()) as tmp:
        tmp.write(buf.getvalue())
        tmp.flush()
        storage.put_file(key, tmp.name, content_type)


def save(
    db: Session,
    asset: MediaAsset,
    user_id: uuid.UUID,
    *,
    thumb: Thumbnail | None,
    name: str,
    frame_id: uuid.UUID | None,
    d: design.Design,
) -> Thumbnail:
    if thumb is None:
        if frame_id is None:
            raise MediaError("Choose a frame for the thumbnail.")
        if len(thumbnails(db, asset.id)) >= MAX_THUMBNAILS:
            raise MediaError(f"At most {MAX_THUMBNAILS} thumbnails per media item.")
    frame_img: Image.Image
    face_box: list[float] | None
    if frame_id is not None and (thumb is None or thumb.frame_id != frame_id):
        frame = db.scalar(
            select(ThumbnailFrame).where(
                ThumbnailFrame.id == frame_id, ThumbnailFrame.asset_id == asset.id
            )
        )
        if frame is None:
            raise LookupError("Frame not found.")
        frame_img = _load(frame.storage_key)
        face_box = frame.measures.get("face_box")
        new_frame = True
    else:
        assert thumb is not None
        frame_img, face_box, new_frame = _load(thumb.frame_key), thumb.face_box, False
    if thumb is None:
        # Its id names the stored files, so it is flushed first with what is known now.
        thumb = Thumbnail(
            workspace_id=asset.workspace_id,
            asset_id=asset.id,
            created_by=user_id,
            name=name.strip()[:80],
            design=d.model_dump(),
            frame_key="",
        )
        db.add(thumb)
        db.flush()
    base = storage.derived_key(asset.workspace_id, asset.id, f"thumbnails/{thumb.id}")
    if new_frame:
        _put_image(f"{base}-frame.jpg", frame_img, "JPEG", "image/jpeg")
        thumb.frame_id, thumb.frame_key, thumb.face_box = frame_id, f"{base}-frame.jpg", face_box
    box = tuple(face_box) if face_box else None
    out = design.render(frame_img, d, box)  # type: ignore[arg-type]
    _put_image(f"{base}.png", out.image, "PNG", "image/png")
    thumb.name, thumb.design, thumb.storage_key = name.strip()[:80], d.model_dump(), f"{base}.png"
    thumb.checks = [{"id": c.id, "ok": c.ok, "detail": c.detail} for c in out.checks]
    audit.record(
        db,
        "media.thumbnail_saved",
        workspace_id=asset.workspace_id,
        actor_user_id=user_id,
        target_type="thumbnail",
        target_id=thumb.id,
    )
    db.commit()
    return thumb


def remove(db: Session, thumb: Thumbnail, user_id: uuid.UUID) -> None:
    for key in (thumb.storage_key, thumb.frame_key):
        if key:
            storage.delete(key)
    audit.record(
        db,
        "media.thumbnail_removed",
        workspace_id=thumb.workspace_id,
        actor_user_id=user_id,
        target_type="thumbnail",
        target_id=thumb.id,
    )
    db.delete(thumb)
    db.commit()
