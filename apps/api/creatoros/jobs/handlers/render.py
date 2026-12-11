"""Render a clip as a vertical MP4: set the loudness, encode with the layout and captions,
check the result with ffprobe and a loudness measurement, then store it."""

import logging
import os
import subprocess
import tempfile
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from creatoros import storage
from creatoros.jobs.context import JobContext
from creatoros.jobs.errors import JobError
from creatoros.jobs.registry import job_handler
from creatoros.media import runner, transcripts
from creatoros.media.probe import ProbeError, run_ffprobe
from creatoros.media.runner import FFmpegError
from creatoros.models import ClipRender, MediaAsset, RenderStatus, StoredFile, TranscriptStatus
from creatoros.render import captions, graph, verify
from creatoros.render.settings import RenderSettings

log = logging.getLogger(__name__)
SOURCE_LINK_SECONDS = 3 * 3600
PROGRESS_EVERY_SECONDS = 2.0
GAIN_PASSES = 4


def _ffmpeg(cmd: list[str], timeout: float) -> str:
    """Run a measuring command; return its stderr (where ebur128 reports)."""
    try:
        # Argument list, no shell; commands come from creatoros.render.graph.
        done = subprocess.run(  # noqa: S603
            cmd, capture_output=True, text=True, timeout=timeout, check=False
        )
    except subprocess.TimeoutExpired:
        raise JobError("Measuring the clip's loudness took too long.") from None
    if done.returncode != 0:
        log.warning(
            "ffmpeg measure failed", extra={"stderr_tail": runner.redact(done.stderr[-1500:])}
        )
        raise JobError(f"FFmpeg could not read the clip (exit code {done.returncode}).")
    return done.stderr


def _words(ctx: JobContext, asset_id: uuid.UUID) -> list[dict[str, Any]]:
    t = transcripts.current(ctx.db, asset_id)
    if t is None or transcripts.effective(ctx.db, t)[0] != TranscriptStatus.READY:
        return []
    return [w for seg in transcripts.segments(ctx.db, t.id) for w in seg.words]


def _gain(ctx: JobContext, src: str, start: float, length: float) -> float:
    """The gain that brings the clip to the target loudness after limiting: measure, correct,
    and measure again (limiting loud parts lowers the result, so one step isn't always enough)."""
    gain = 0.0
    for _ in range(GAIN_PASSES):
        ctx.check_cancelled()
        err = _ffmpeg(graph.measure_command(src, start, length, gain), timeout=600 + length * 2)
        step = graph.next_gain(gain, graph.parse_ebur128(err)[0])
        if step is None:
            return gain
        gain = step
    return gain  # still off: the output check below reports how far


@job_handler("clip.render", queue="media", max_retries=2, soft_time_limit_seconds=3600)
def render_clip(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    r = ctx.db.get(ClipRender, uuid.UUID(params["render_id"]))
    if r is None:
        raise JobError("This render no longer exists.")
    if r.status == RenderStatus.READY:
        return {"status": r.status}
    asset = ctx.db.get_one(MediaAsset, r.asset_id)
    original = ctx.db.get_one(StoredFile, asset.file_id)
    settings = RenderSettings.model_validate(r.settings)
    start, end = r.start_seconds, r.end_seconds
    length = round(end - start, 3)
    words = captions.clip_words(_words(ctx, r.asset_id), start, end) if settings.captions else []
    render_id, workspace_id, asset_id = r.id, r.workspace_id, r.asset_id
    # FFmpeg reads only the part it needs from the original through a short-lived link.
    src = storage.presign_get(original.storage_key, "source", expires_in=SOURCE_LINK_SECONDS)
    r.status = RenderStatus.RENDERING
    ctx.db.commit()  # nothing held open while FFmpeg runs

    with tempfile.TemporaryDirectory(prefix="creatoros-render-") as tmp:
        ctx.progress(0.02, step="measuring loudness")
        try:
            gain = _gain(ctx, src, start, length)
        except ValueError as exc:
            raise JobError(f"The clip's loudness couldn't be set: {exc}.") from None
        ass = None
        if words:
            ass = os.path.join(tmp, "captions.ass")
            with open(ass, "w", encoding="utf-8") as f:
                f.write(captions.document(words, position=settings.caption_position))

        ctx.progress(0.1, step="rendering")
        out = os.path.join(tmp, "render.mp4")
        last = [time.monotonic()]

        def report(fraction: float) -> None:
            if time.monotonic() - last[0] >= PROGRESS_EVERY_SECONDS:
                last[0] = time.monotonic()
                ctx.progress(0.1 + 0.8 * fraction)
            else:
                ctx.check_cancelled()

        cmd = graph.render_command(src, out, settings, start, length, ass_path=ass, gain_db=gain)
        try:
            runner.run(cmd, duration=length, on_progress=report, timeout_seconds=600 + length * 20)
        except FFmpegError as exc:
            raise JobError(str(exc)) from None

        ctx.progress(0.92, step="checking the render")
        try:
            data = run_ffprobe(out)
        except ProbeError as exc:
            raise JobError(str(exc)) from None
        loudness = graph.parse_ebur128(_ffmpeg(graph.loudness_command(out), timeout=600))
        try:
            meta = verify.check(data, loudness, length)
        except verify.RenderCheckError as exc:
            raise JobError(str(exc)) from None
        meta["faststart"] = verify.moov_before_mdat(out)
        if not meta["faststart"]:
            raise JobError("The render isn't set up to start playing before it fully loads.")
        meta["caption_words"] = len(words)
        size = os.path.getsize(out)

        ctx.progress(0.96, step="storing")
        key = storage.derived_key(workspace_id, asset_id, f"renders/{render_id}.mp4")
        storage.put_file(key, out, "video/mp4")

    r = ctx.db.get_one(ClipRender, render_id)
    r.storage_key, r.size_bytes, r.meta = key, size, meta
    r.status, r.error = RenderStatus.READY, None
    r.finished_at = datetime.now(UTC)
    ctx.db.commit()
    return {"status": r.status, "bytes": size, **meta}
