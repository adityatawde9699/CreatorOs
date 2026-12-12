"""A still frame of a finished render, shown in place of the video until it is played."""

import logging
import os
import subprocess
import tempfile
import uuid

from creatoros import storage

log = logging.getLogger(__name__)

WIDTH, HEIGHT = 270, 480  # a quarter of 1080x1920
TIMEOUT_SECONDS = 60


def frame_time(length: float) -> float:
    """One second in, so captions and the first word are on screen; earlier for tiny clips."""
    return round(min(1.0, max(0.0, length / 2)), 3)


def command(src: str, dst: str, length: float) -> list[str]:
    return [
        "ffmpeg",
        "-hide_banner",
        "-nostdin",
        "-y",
        "-loglevel",
        "error",
        "-ss",
        f"{frame_time(length):g}",
        "-i",
        src,
        "-frames:v",
        "1",
        "-vf",
        f"scale={WIDTH}:{HEIGHT}",
        "-q:v",
        "4",
        dst,
    ]


def key_for(workspace_id: uuid.UUID, asset_id: uuid.UUID, render_id: uuid.UUID) -> str:
    return storage.derived_key(workspace_id, asset_id, f"renders/{render_id}.jpg")


def make(
    src: str, length: float, workspace_id: uuid.UUID, asset_id: uuid.UUID, render_id: uuid.UUID
) -> str | None:
    """Extract and store the poster; returns its key, or None if FFmpeg could not make one
    (the render itself is still valid, the UI then shows a plain frame)."""
    with tempfile.TemporaryDirectory(prefix="poster-") as tmp:
        out = os.path.join(tmp, "poster.jpg")
        cmd = command(src, out, length)
        try:
            # argument list, no shell; both paths are ours
            subprocess.run(cmd, check=True, capture_output=True, timeout=TIMEOUT_SECONDS)  # noqa: S603
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            log.warning("render poster failed for %s: %s", render_id, type(exc).__name__)
            return None
        if not os.path.exists(out) or os.path.getsize(out) == 0:
            return None
        key = key_for(workspace_id, asset_id, render_id)
        storage.put_file(key, out, "image/jpeg")
        return key
