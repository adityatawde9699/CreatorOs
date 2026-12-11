"""Small real media files made with FFmpeg: test pattern + tone, in each advertised format."""

import subprocess
from pathlib import Path

_VIDEO = ["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25",
          "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000"]  # fmt: skip
_AUDIO = ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100"]

FORMATS: dict[str, list[str]] = {
    "clip.mp4": [*_VIDEO, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac"],
    "clip.mov": [*_VIDEO, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac"],
    "clip.mkv": [*_VIDEO, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "libopus"],
    "clip.webm": [*_VIDEO, "-c:v", "libvpx-vp9", "-deadline", "realtime", "-c:a", "libopus"],
    "tone.mp3": [*_AUDIO, "-c:a", "libmp3lame"],
    "tone.wav": [*_AUDIO, "-c:a", "pcm_s16le"],
    "tone.m4a": [*_AUDIO, "-c:a", "aac"],
}


def make(directory: Path, name: str, seconds: float = 6.0) -> Path:
    out = directory / name
    if not out.exists():
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
               *FORMATS[name], "-t", f"{seconds:g}", str(out)]  # fmt: skip
        subprocess.run(cmd, check=True)  # noqa: S603
    return out


def make_rotated(directory: Path, seconds: float = 4.0) -> Path:
    """A landscape-encoded MP4 marked rotated 90°, as phones record portrait video."""
    src = make(directory, "clip.mp4", seconds)
    out = directory / "rotated.mp4"
    if not out.exists():
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-display_rotation", "90",
               "-i", str(src), "-c", "copy", str(out)]  # fmt: skip
        subprocess.run(cmd, check=True)  # noqa: S603
    return out
