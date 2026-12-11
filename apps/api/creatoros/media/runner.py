"""Run FFmpeg with progress, cancellation and a time limit."""

import logging
import re
import subprocess
import tempfile
import time
from collections.abc import Callable

log = logging.getLogger(__name__)
_URL = re.compile(r"\b(?:https?|s3)://\S+")


def redact(text: str) -> str:
    """Remove URLs (signed links carry credentials) from FFmpeg output before it's logged."""
    return _URL.sub("<url>", text)


class FFmpegError(Exception):
    """FFmpeg failed; the message is safe to show (no paths or raw output)."""


def run(
    cmd: list[str],
    *,
    duration: float,
    on_progress: Callable[[float], None] | None = None,
    timeout_seconds: float,
) -> None:
    """Run `cmd`, calling `on_progress(0..1)` as output time advances.

    `on_progress` may raise (for example on cancellation): FFmpeg is then killed and the
    exception propagates.
    """
    with tempfile.TemporaryFile() as err:
        # Argument list, no shell; commands come from creatoros.media.commands.
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, text=True)  # noqa: S603
        deadline = time.monotonic() + timeout_seconds
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                if time.monotonic() > deadline:
                    raise FFmpegError("Processing took too long and was stopped.")
                key, _, value = line.strip().partition("=")
                if key == "out_time_us" and on_progress and duration > 0 and value.isdigit():
                    on_progress(min(1.0, int(value) / 1e6 / duration))
            code = proc.wait(timeout=max(1.0, deadline - time.monotonic()))
        except BaseException:
            proc.kill()
            proc.wait()
            raise
        if code != 0:
            err.seek(0)
            tail = redact(err.read()[-2000:].decode("utf-8", "replace"))
            log.warning("ffmpeg failed", extra={"returncode": code, "stderr_tail": tail})
            raise FFmpegError(f"FFmpeg could not process the file (exit code {code}).")
