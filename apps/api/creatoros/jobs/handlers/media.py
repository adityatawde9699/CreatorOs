"""Media processing: probe the original, then make and verify each derived file.

Each derived file is committed as soon as it's stored, so a retry or a crash resumes with the
next one. No database transaction is held open while FFmpeg runs.
"""

import json
import os
import tempfile
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from creatoros import storage
from creatoros.config import get_settings
from creatoros.jobs.context import JobContext
from creatoros.jobs.errors import JobError
from creatoros.jobs.registry import job_handler
from creatoros.media import commands, runner, waveform
from creatoros.media.probe import Probe, ProbeError, probe, run_ffprobe
from creatoros.media.runner import FFmpegError
from creatoros.media.service import derivatives
from creatoros.models import (
    DerivativeKind,
    MediaAsset,
    MediaDerivative,
    MediaStatus,
    StoredFile,
)

# Share of the progress bar for each step, in order.
_STEPS: list[tuple[str, float]] = [
    ("downloading", 0.10),
    (DerivativeKind.AUDIO, 0.15),
    (DerivativeKind.WAVEFORM, 0.05),
    (DerivativeKind.PROXY, 0.55),
    (DerivativeKind.SPRITE, 0.10),
    (DerivativeKind.POSTER, 0.05),
]
_FILES: dict[str, tuple[str, str]] = {
    DerivativeKind.PROXY: ("proxy.mp4", "video/mp4"),
    DerivativeKind.AUDIO: ("audio.wav", "audio/wav"),
    DerivativeKind.WAVEFORM: ("waveform.json", "application/json"),
    DerivativeKind.SPRITE: ("sprite.jpg", "image/jpeg"),
    DerivativeKind.POSTER: ("poster.jpg", "image/jpeg"),
}
_AUDIO_PROXY = ("proxy.m4a", "audio/mp4")
PROGRESS_EVERY_SECONDS = 2.0


class VerifyError(FFmpegError):
    pass


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= max(0.5, 0.01 * b)


def _needs(p: Probe) -> list[str]:
    has_audio = p.audio_codec is not None
    kinds: list[str] = []
    if has_audio:
        kinds += [DerivativeKind.AUDIO, DerivativeKind.WAVEFORM]
    kinds.append(DerivativeKind.PROXY)
    if p.kind == "video":
        kinds += [DerivativeKind.SPRITE, DerivativeKind.POSTER]
    return kinds


def _apply_probe(asset: MediaAsset, p: Probe) -> None:
    asset.kind = p.kind
    asset.duration_seconds = p.duration_seconds
    asset.container = p.container
    asset.width, asset.height, asset.frame_rate = p.width, p.height, p.frame_rate
    asset.video_codec, asset.audio_codec = p.video_codec, p.audio_codec
    asset.sample_rate, asset.channels, asset.bit_rate = p.sample_rate, p.channels, p.bit_rate
    asset.probe = p.raw
    asset.warnings = list(p.warnings)


def _verify(kind: str, path: str, src: Probe, extra: dict[str, Any]) -> dict[str, Any]:
    """Check the output with ffprobe (or by reading it); return what was confirmed."""
    if kind == DerivativeKind.WAVEFORM:
        expected = src.duration_seconds * waveform.PEAKS_PER_SECOND
        length = int(extra["length"])
        if abs(length - expected) > max(2, 0.01 * expected):
            raise VerifyError("The waveform does not match the audio's length.")
        return {"length": length, "peaks_per_second": waveform.PEAKS_PER_SECOND}
    data = run_ffprobe(path)
    streams = data.get("streams") or []
    first = streams[0] if streams else {}
    if kind in (DerivativeKind.SPRITE, DerivativeKind.POSTER):
        w, h = int(first.get("width") or 0), int(first.get("height") or 0)
        if first.get("codec_name") != "mjpeg" or (w, h) != (extra["width"], extra["height"]):
            raise VerifyError(f"The {kind} image is not the expected size.")
        return {
            "width": w,
            "height": h,
            **{k: v for k, v in extra.items() if k not in ("width", "height")},
        }
    duration = float((data.get("format") or {}).get("duration") or 0)
    if not _close(duration, src.duration_seconds):
        raise VerifyError(f"The {kind} file's duration does not match the original.")
    codecs = {s.get("codec_type"): s for s in streams}
    a = codecs.get("audio") or {}
    if kind == DerivativeKind.AUDIO:
        if (a.get("codec_name"), int(a.get("sample_rate") or 0), a.get("channels")) != (
            "pcm_s16le",
            commands.WAV_RATE,
            1,
        ):
            raise VerifyError("The audio file is not 16 kHz mono PCM.")
        return {"duration_seconds": duration, "sample_rate": commands.WAV_RATE, "channels": 1}
    # proxy
    meta: dict[str, Any] = {"duration_seconds": duration}
    if src.audio_codec is not None:
        if a.get("codec_name") != "aac":
            raise VerifyError("The playback copy has no AAC audio.")
        meta["audio_codec"] = "aac"
    if src.kind == "video":
        v = codecs.get("video") or {}
        assert src.width and src.height
        want = commands.fit(src.width, src.height, short_side=commands.PROXY_SHORT_SIDE)
        got = (int(v.get("width") or 0), int(v.get("height") or 0))
        if v.get("codec_name") != "h264" or got != want:
            raise VerifyError("The playback copy is not H.264 at the expected size.")
        meta.update(video_codec="h264", width=got[0], height=got[1])
    return meta


class _Progress:
    """Maps a step's 0..1 onto the job's bar; throttled; checks cancellation."""

    def __init__(self, ctx: JobContext) -> None:
        self.ctx, self.last = ctx, 0.0

    def step(self, name: str) -> Callable[[float], None]:
        names = [n for n, _ in _STEPS]
        start = sum(share for _, share in _STEPS[: names.index(name)])
        share = dict(_STEPS)[name]
        self.ctx.progress(start, step=str(name))
        self.last = time.monotonic()

        def report(fraction: float) -> None:
            if time.monotonic() - self.last >= PROGRESS_EVERY_SECONDS:
                self.ctx.progress(start + share * fraction)
                self.last = time.monotonic()
            else:
                self.ctx.check_cancelled()

        return report


def _ffmpeg(cmd: list[str], src: Probe, report: Callable[[float], None]) -> None:
    runner.run(
        cmd,
        duration=src.duration_seconds,
        on_progress=report,
        timeout_seconds=max(600.0, src.duration_seconds * 3),
    )


def _make(
    kind: str, tmp: str, original: str, src: Probe, report: Callable[[float], None]
) -> tuple[str, dict[str, Any]]:
    """Produce one derived file in `tmp`; return its path and what to verify against."""
    name, _ = (
        _AUDIO_PROXY if (kind == DerivativeKind.PROXY and src.kind == "audio") else _FILES[kind]
    )
    out = os.path.join(tmp, name)
    proxy = os.path.join(tmp, _FILES[DerivativeKind.PROXY][0])
    extra: dict[str, Any] = {}
    if kind == DerivativeKind.AUDIO:
        _ffmpeg(commands.wav(original, out), src, report)
    elif kind == DerivativeKind.WAVEFORM:
        peaks = waveform.peaks(os.path.join(tmp, _FILES[DerivativeKind.AUDIO][0]))
        with open(out, "w") as f:
            json.dump(peaks, f, separators=(",", ":"))
        extra = {"length": peaks["length"]}
    elif kind == DerivativeKind.PROXY:
        _ffmpeg(commands.proxy(original, out, src), src, report)
    elif kind == DerivativeKind.SPRITE:
        assert src.width and src.height
        layout = commands.sprite_layout(src.duration_seconds, src.width, src.height)
        _ffmpeg(commands.sprite(proxy, out, layout), src, report)
        extra = {
            "width": layout.columns * layout.cell_width,
            "height": layout.rows * layout.cell_height,
            "interval": layout.interval,
            "count": layout.count,
            "columns": layout.columns,
            "rows": layout.rows,
            "cell_width": layout.cell_width,
            "cell_height": layout.cell_height,
        }
    else:  # poster, from the proxy
        assert src.width and src.height
        w, h = commands.fit(src.width, src.height, short_side=commands.PROXY_SHORT_SIDE)
        small = Probe(
            kind="video", duration_seconds=src.duration_seconds, container="", width=w, height=h
        )
        cmd = commands.poster(proxy, out, small)
        pw, ph = commands.fit_long(w, h, long_side=min(commands.POSTER_LONG_SIDE, max(w, h)))
        _ffmpeg(cmd, src, report)
        extra = {
            "width": pw,
            "height": ph,
            "time_seconds": commands.poster_time(src.duration_seconds),
        }
    return out, extra


@job_handler(
    "media.ingest", queue="media", max_retries=2, soft_time_limit_seconds=4 * 3600, resumable=True
)
def ingest_media(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    """Idempotent: finished items are returned as-is unless `force` is set."""
    asset = ctx.db.get(MediaAsset, uuid.UUID(params["asset_id"]))
    if asset is None:
        raise JobError("Media item not found")
    if asset.status == MediaStatus.READY and not params.get("force"):
        return {"status": asset.status}
    file = ctx.db.get(StoredFile, asset.file_id)
    if file is None:
        raise JobError("The media item's file no longer exists")
    asset_id, workspace_id, file_key = asset.id, asset.workspace_id, file.storage_key
    if params.get("force"):
        for d in derivatives(ctx.db, asset_id).values():
            ctx.db.delete(d)
    asset.status, asset.error = MediaStatus.PROCESSING, None
    ctx.db.commit()

    progress = _Progress(ctx)
    with tempfile.TemporaryDirectory(prefix="creatoros-media-") as tmp:
        report = progress.step("downloading")
        original = os.path.join(tmp, "original")
        storage.download_file(file_key, original)
        report(1.0)
        try:
            src = probe(original, max_duration_seconds=get_settings().max_media_duration_seconds)
        except ProbeError as exc:
            return _fail(ctx, asset_id, str(exc))
        asset = ctx.db.get_one(MediaAsset, asset_id)
        _apply_probe(asset, src)
        done = derivatives(ctx.db, asset_id)
        ctx.db.commit()

        made: dict[str, Any] = {}
        for kind in _needs(src):
            if kind in done:
                continue
            # Some steps read an earlier output; when resuming, fetch it from storage.
            reads: dict[str, str] = {
                DerivativeKind.WAVEFORM: DerivativeKind.AUDIO,
                DerivativeKind.SPRITE: DerivativeKind.PROXY,
                DerivativeKind.POSTER: DerivativeKind.PROXY,
            }
            needs_local = reads.get(kind)
            if needs_local and needs_local in done:
                local = os.path.join(tmp, _FILES[needs_local][0])
                if not os.path.exists(local):
                    storage.download_file(done[needs_local].storage_key, local)
            report = progress.step(kind)
            try:
                path, extra = _make(kind, tmp, original, src, report)
                meta = _verify(kind, path, src, extra)
            except FFmpegError as exc:
                return _fail(ctx, asset_id, str(exc))
            name, content_type = (
                _AUDIO_PROXY
                if (kind == DerivativeKind.PROXY and src.kind == "audio")
                else _FILES[kind]
            )
            key = storage.derived_key(workspace_id, asset_id, name)
            storage.put_file(key, path, content_type)
            ctx.db.add(
                MediaDerivative(
                    workspace_id=workspace_id,
                    asset_id=asset_id,
                    kind=kind,
                    storage_key=key,
                    content_type=content_type,
                    size_bytes=os.path.getsize(path),
                    meta=meta,
                )
            )
            ctx.db.commit()
            done = derivatives(ctx.db, asset_id)
            made[kind] = meta

    asset = ctx.db.get_one(MediaAsset, asset_id)
    asset.status, asset.ready_at = MediaStatus.READY, datetime.now(UTC)
    ctx.db.commit()
    ctx.progress(1.0, step="ready")
    return {
        "status": MediaStatus.READY,
        "kind": src.kind,
        "duration_seconds": src.duration_seconds,
        "made": sorted(made),
    }


def _fail(ctx: JobContext, asset_id: uuid.UUID, message: str) -> dict[str, Any]:
    ctx.db.rollback()
    asset = ctx.db.get_one(MediaAsset, asset_id)
    asset.status, asset.error = MediaStatus.FAILED, message[:500]
    ctx.db.commit()
    return {"status": MediaStatus.FAILED, "error": asset.error}
