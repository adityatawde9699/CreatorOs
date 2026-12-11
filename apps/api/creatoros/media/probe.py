"""ffprobe: read a media file's streams and decide whether we can work with it."""

import json
import subprocess
from dataclasses import dataclass, field, replace
from fractions import Fraction
from typing import Any

PROBE_TIMEOUT_SECONDS = 120
# Attached pictures (cover art in MP3/M4A) are video streams that are not video.
_COVER_ART = "attached_pic"


class ProbeError(Exception):
    """The file can't be read as media; the message is shown to the user."""


@dataclass(frozen=True)
class Probe:
    kind: str  # video | audio
    duration_seconds: float
    container: str
    width: int | None = None  # as displayed (rotation applied)
    height: int | None = None
    frame_rate: float | None = None
    video_codec: str | None = None
    rotation: int = 0
    audio_codec: str | None = None
    sample_rate: int | None = None
    channels: int | None = None
    bit_rate: int | None = None
    warnings: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)


def run_ffprobe(path: str) -> dict[str, Any]:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        path,
    ]
    try:
        out = subprocess.run(  # noqa: S603 -- argument list, no shell; path is ours
            cmd, capture_output=True, timeout=PROBE_TIMEOUT_SECONDS, check=False, text=True
        )
    except subprocess.TimeoutExpired:
        raise ProbeError("Reading the file took too long.") from None
    if out.returncode != 0:
        raise ProbeError("This file could not be read as video or audio.")
    try:
        data: dict[str, Any] = json.loads(out.stdout)
    except json.JSONDecodeError:
        raise ProbeError("This file could not be read as video or audio.") from None
    return data


def _rate(value: str | None) -> float | None:
    try:
        r = Fraction(value) if value else None
    except (ValueError, ZeroDivisionError):
        return None
    return round(float(r), 3) if r else None


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _rotation(stream: dict[str, Any]) -> int:
    for side in stream.get("side_data_list") or []:
        if "rotation" in side:
            return round(float(side["rotation"])) % 360
    tag = (stream.get("tags") or {}).get("rotate")
    return int(tag) % 360 if tag and str(tag).lstrip("-").isdigit() else 0


def _trim(data: dict[str, Any]) -> dict[str, Any]:
    """Keep what's useful for support and later steps; drop tags that may hold personal data."""
    keep_stream = (
        "index",
        "codec_type",
        "codec_name",
        "profile",
        "width",
        "height",
        "pix_fmt",
        "r_frame_rate",
        "avg_frame_rate",
        "sample_rate",
        "channels",
        "channel_layout",
        "bit_rate",
        "duration",
        "disposition",
    )
    fmt = data.get("format") or {}
    return {
        "format": {k: fmt.get(k) for k in ("format_name", "duration", "bit_rate", "nb_streams")},
        "streams": [{k: s.get(k) for k in keep_stream if k in s} for s in data.get("streams", [])],
    }


def interpret(data: dict[str, Any], *, max_duration_seconds: float) -> Probe:
    """Turn ffprobe JSON into a Probe, or explain why the file can't be used."""
    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    video = [
        s
        for s in streams
        if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get(_COVER_ART)
    ]
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    if not video and not audio:
        raise ProbeError("The file has no video or audio stream.")
    durations = [
        float(x)
        for x in [fmt.get("duration")] + [s.get("duration") for s in streams]
        if x not in (None, "N/A")
    ]
    duration = max(durations) if durations else 0.0
    if duration <= 0:
        raise ProbeError("The file's duration could not be read.")
    if duration > max_duration_seconds:
        hours = max_duration_seconds / 3600
        raise ProbeError(f"The file is longer than the {hours:g}-hour limit.")
    warnings: list[str] = []
    if len(video) > 1:
        warnings.append(f"{len(video)} video streams; the first is used.")
    if len(audio) > 1:
        warnings.append(f"{len(audio)} audio streams; the first is used.")
    if video and not audio:
        warnings.append("No audio stream: transcription and audio signals are unavailable.")
    a = audio[0] if audio else {}
    base = Probe(
        kind="audio",
        duration_seconds=round(duration, 3),
        container=str(fmt.get("format_name") or "")[:64],
        audio_codec=a.get("codec_name"),
        sample_rate=_int(a.get("sample_rate")),
        channels=_int(a.get("channels")),
        bit_rate=_int(fmt.get("bit_rate")),
        warnings=warnings,
        raw=_trim(data),
    )
    if not video:
        return base
    v = video[0]
    width, height = _int(v.get("width")), _int(v.get("height"))
    if not width or not height:
        raise ProbeError("The video's frame size could not be read.")
    rotation = _rotation(v)
    if rotation in (90, 270):
        width, height = height, width
    return replace(
        base,
        kind="video",
        width=width,
        height=height,
        rotation=rotation,
        frame_rate=_rate(v.get("avg_frame_rate")) or _rate(v.get("r_frame_rate")),
        video_codec=v.get("codec_name"),
    )


def probe(path: str, *, max_duration_seconds: float) -> Probe:
    return interpret(run_ffprobe(path), max_duration_seconds=max_duration_seconds)
