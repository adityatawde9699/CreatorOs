"""What a finished render must be, checked from ffprobe output and a loudness measurement.
Nothing is kept unless every check passes."""

from typing import Any

from creatoros.render.captions import HEIGHT, WIDTH
from creatoros.render.graph import AUDIO_RATE, TARGET_LUFS

LOUDNESS_TOLERANCE = 1.0  # LU around the -14 LUFS target
MAX_TRUE_PEAK = -1.0  # dBTP; the limiter ceiling is -2 dBFS


class RenderCheckError(Exception):
    """The output isn't what was asked for; the message is safe to show."""


def check(data: dict[str, Any], loudness: tuple[float, float], expected: float) -> dict[str, Any]:
    """`data` is ffprobe JSON; `loudness` is (integrated LUFS, true peak dBTP)."""
    streams = data.get("streams") or []
    video: dict[str, Any] = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio: dict[str, Any] = next((s for s in streams if s.get("codec_type") == "audio"), {})
    fmt = data.get("format") or {}
    size = (int(video.get("width") or 0), int(video.get("height") or 0))
    if video.get("codec_name") != "h264" or size != (WIDTH, HEIGHT):
        raise RenderCheckError(f"The render isn't {WIDTH}x{HEIGHT} H.264.")
    if video.get("pix_fmt") != "yuv420p":
        raise RenderCheckError("The render's pixel format isn't yuv420p.")
    rate = int(audio.get("sample_rate") or 0)
    if audio.get("codec_name") != "aac" or rate != AUDIO_RATE or audio.get("channels") != 2:
        raise RenderCheckError("The render's audio isn't 48 kHz stereo AAC.")
    duration = float(fmt.get("duration") or 0)
    if abs(duration - expected) > max(0.2, 0.01 * expected):
        raise RenderCheckError(f"The render lasts {duration:.2f} s instead of {expected:.2f} s.")
    integrated, peak = loudness
    if abs(integrated - TARGET_LUFS) > LOUDNESS_TOLERANCE:
        raise RenderCheckError(
            f"The render's loudness is {integrated:.1f} LUFS instead of {TARGET_LUFS:g}."
        )
    if peak > MAX_TRUE_PEAK:
        raise RenderCheckError(f"The render peaks at {peak:.1f} dBTP, above {MAX_TRUE_PEAK:g}.")
    return {
        "width": WIDTH,
        "height": HEIGHT,
        "video_codec": "h264",
        "profile": video.get("profile"),
        "frame_rate": video.get("avg_frame_rate"),
        "audio_codec": "aac",
        "sample_rate": rate,
        "channels": 2,
        "duration_seconds": round(duration, 3),
        "loudness_lufs": integrated,
        "true_peak_dbtp": peak,
        "faststart": None,  # filled in by the job from the file's atom order
    }


def moov_before_mdat(path: str) -> bool:
    """`+faststart`: the index (moov) comes before the media data (mdat), so playback can
    start before the whole file has downloaded."""
    with open(path, "rb") as f:
        offset = 0
        while True:
            f.seek(offset)
            header = f.read(16)
            if len(header) < 8:
                return False
            size = int.from_bytes(header[:4], "big")
            kind = header[4:8]
            if kind == b"moov":
                return True
            if kind == b"mdat":
                return False
            if size == 1:
                size = int.from_bytes(header[8:16], "big")
            if size < 8:
                return False
            offset += size
