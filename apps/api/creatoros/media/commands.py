"""FFmpeg command lines for derived assets. Pure functions, tested as argument lists.

Every command reads one input, writes one output, never touches the original, and reports
progress on stdout (`-progress pipe:1`).
"""

import math
from dataclasses import dataclass

from creatoros.media.probe import Probe

PROXY_SHORT_SIDE = 720
PROXY_MAX_FPS = 30
KEYFRAME_SECONDS = 2  # keyframes this often in the proxy, so seeking and sprites are cheap
SPRITE_MAX_FRAMES = 100
SPRITE_COLUMNS = 10
SPRITE_LONG_SIDE = 160
POSTER_LONG_SIDE = 640
WAV_RATE = 16_000

_BASE = [
    "ffmpeg",
    "-hide_banner",
    "-nostdin",
    "-y",
    "-loglevel",
    "error",
    "-progress",
    "pipe:1",
    "-nostats",
]


def _even(n: float) -> int:
    # Round down (never past the source), after removing float noise such as 1279.9999.
    return max(2, int(round(n, 6)) // 2 * 2)


def fit(width: int, height: int, *, short_side: int) -> tuple[int, int]:
    """Scale so the short side is at most `short_side`, keeping aspect; even numbers for H.264."""
    scale = min(1.0, short_side / min(width, height))
    return _even(width * scale), _even(height * scale)


def fit_long(width: int, height: int, *, long_side: int) -> tuple[int, int]:
    scale = long_side / max(width, height)
    return _even(width * scale), _even(height * scale)


def proxy(src: str, dst: str, p: Probe) -> list[str]:
    """Browser playback copy: 720p H.264 + AAC MP4 (or AAC M4A for audio), fast start."""
    if p.kind == "audio":
        return [
            *_BASE,
            "-i",
            src,
            "-map",
            "0:a:0",
            "-vn",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            "-f",
            "mp4",
            dst,
        ]
    assert p.width and p.height
    w, h = fit(p.width, p.height, short_side=PROXY_SHORT_SIDE)
    return [
        *_BASE,
        "-i",
        src,
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-vf",
        f"scale={w}:{h}:flags=bicubic,setsar=1",
        "-fpsmax",
        str(PROXY_MAX_FPS),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "26",
        "-pix_fmt",
        "yuv420p",
        "-force_key_frames",
        f"expr:gte(t,n_forced*{KEYFRAME_SECONDS})",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ac",
        "2",
        "-movflags",
        "+faststart",
        "-f",
        "mp4",
        dst,
    ]


def wav(src: str, dst: str) -> list[str]:
    """16 kHz mono 16-bit PCM: what speech models and the audio signals read."""
    return [
        *_BASE,
        "-i",
        src,
        "-map",
        "0:a:0",
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(WAV_RATE),
        "-c:a",
        "pcm_s16le",
        "-f",
        "wav",
        dst,
    ]


@dataclass(frozen=True)
class SpriteLayout:
    interval: float  # seconds between thumbnails
    count: int
    columns: int
    rows: int
    cell_width: int
    cell_height: int


def sprite_layout(duration: float, width: int, height: int) -> SpriteLayout:
    interval = max(1.0, math.ceil(duration / SPRITE_MAX_FRAMES))
    count = max(1, min(SPRITE_MAX_FRAMES, math.ceil(duration / interval)))
    columns = min(SPRITE_COLUMNS, count)
    cw, ch = fit_long(width, height, long_side=SPRITE_LONG_SIDE)
    return SpriteLayout(interval, count, columns, math.ceil(count / columns), cw, ch)


def sprite(src: str, dst: str, layout: SpriteLayout) -> list[str]:
    """A JPEG grid of thumbnails, one every `interval` seconds, read from keyframes only."""
    l = layout  # noqa: E741
    vf = f"fps=1/{l.interval:g},scale={l.cell_width}:{l.cell_height},tile={l.columns}x{l.rows}"
    # Decoding only keyframes is much faster; the proxy has one every KEYFRAME_SECONDS.
    skip = ["-skip_frame", "nokey"] if l.interval >= KEYFRAME_SECONDS else []
    return [
        *_BASE,
        *skip,
        "-i",
        src,
        "-map",
        "0:v:0",
        "-an",
        "-vf",
        vf,
        "-frames:v",
        "1",
        "-q:v",
        "4",
        "-f",
        "image2",
        dst,
    ]


def poster_time(duration: float) -> float:
    return round(min(duration * 0.1, 10.0), 3)


def poster(src: str, dst: str, p: Probe) -> list[str]:
    assert p.width and p.height
    w, h = fit_long(p.width, p.height, long_side=min(POSTER_LONG_SIDE, max(p.width, p.height)))
    return [
        *_BASE,
        "-ss",
        f"{poster_time(p.duration_seconds):g}",
        "-i",
        src,
        "-map",
        "0:v:0",
        "-an",
        "-vf",
        f"scale={w}:{h}",
        "-frames:v",
        "1",
        "-q:v",
        "3",
        "-f",
        "image2",
        dst,
    ]
