"""Pick candidate thumbnail frames from a video: sample, measure, score, keep the best."""

import tempfile
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete

from creatoros import storage
from creatoros.jobs.context import JobContext
from creatoros.jobs.errors import JobError
from creatoros.jobs.registry import job_handler
from creatoros.models import FrameSet, MediaAsset, StoredFile, ThumbnailFrame
from creatoros.render import faces
from creatoros.thumbnails import frames

SOURCE_LINK_SECONDS = 3 * 3600


@job_handler("media.thumbnail_frames", queue="media", max_retries=2, soft_time_limit_seconds=1800)
def pick_frames(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    import cv2

    row = ctx.db.get(FrameSet, uuid.UUID(params["set_id"]))
    if row is None:
        raise JobError("This frame set no longer exists.")
    asset = ctx.db.get_one(MediaAsset, row.asset_id)
    if not asset.width or not asset.height or not asset.duration_seconds:
        raise JobError("The video's size or length is unknown.")
    original = ctx.db.get_one(StoredFile, asset.file_id)
    src = storage.presign_get(original.storage_key, "source", expires_in=SOURCE_LINK_SECONDS)
    duration = asset.duration_seconds
    size = frames.size_for(asset.width, asset.height)
    fps, planned = frames.sample_plan(duration)
    row.status = "running"
    ctx.db.commit()

    detector = faces.Detector(size)
    measured: list[frames.Scored] = []
    for i, img in enumerate(faces.frames(frames.command(src, duration, size), size, 30)):
        t = round((i + 0.5) / fps, 2)
        measured.append(frames.measure(img.copy(), t, detector))
        if i % 10 == 0:
            ctx.progress(0.05 + 0.75 * min(1.0, (i + 1) / planned), "measuring frames")
    if not measured:
        raise JobError("No frames could be read from the video.")
    frames.score(measured)
    best = frames.pick(measured, duration)

    ctx.progress(0.85, "storing the best frames")
    ctx.db.execute(delete(ThumbnailFrame).where(ThumbnailFrame.set_id == row.id))
    with tempfile.TemporaryDirectory(prefix="frames-") as tmp:
        for rank, s in enumerate(best):
            key = storage.derived_key(row.workspace_id, asset.id, f"frames/{rank:02d}.jpg")
            path = f"{tmp}/{rank}.jpg"
            cv2.imwrite(path, s.frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
            storage.put_file(key, path, "image/jpeg")
            ctx.db.add(
                ThumbnailFrame(
                    workspace_id=row.workspace_id,
                    set_id=row.id,
                    asset_id=asset.id,
                    rank=rank,
                    t=s.t,
                    storage_key=key,
                    width=size[0],
                    height=size[1],
                    score=s.score,
                    measures={
                        "sharpness": round(s.sharpness, 1),
                        "sharp_rank": round(s.sharp_rank, 3),
                        "brightness": round(s.brightness, 1),
                        "face_share": round(s.face_share, 3),
                        "face_score": round(s.face_score, 3),
                        "face_box": [round(v, 4) for v in s.face_box] if s.face_box else None,
                    },
                )
            )
    row = ctx.db.get_one(FrameSet, row.id)
    row.status, row.error, row.samples = "ready", None, len(measured)
    row.finished_at = datetime.now(UTC)
    ctx.db.commit()
    return {"samples": len(measured), "kept": len(best)}
