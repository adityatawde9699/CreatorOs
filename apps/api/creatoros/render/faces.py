"""Follow a talking head: find faces in sampled frames, keep to one person, and turn their
position into a smooth horizontal camera path for the 9:16 crop.

Detection uses OpenCV's YuNet model (MIT, bundled in `models/`). The path is computed in code:
gaps are filled, a dead zone ignores small head movements, the path is smoothed forwards and
backwards (no lag), and panning speed is capped.
"""

import math
import subprocess
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

SAMPLE_FPS = 6
SAMPLE_WIDTH = 640
MIN_SCORE = 0.7
MIN_FACE_SHARE = 0.1  # below this share of samples with a face, fall back to a centre crop
LONG_GAP_SECONDS = 1.5  # no face for longer than this (b-roll, slides): return to the centre
DEAD_ZONE = 0.08  # of the crop width: head movement inside this doesn't move the camera
SMOOTH_SECONDS = 0.5  # time constant of the forwards-backwards smoothing
MAX_PAN = 0.6  # crop widths per second
SWITCH_DISTANCE = 0.2  # of the frame width: a face further than this is someone else
CUT_DIFF = 30.0  # mean change of a 32x18 greyscale thumbnail (0-255) that marks a cut
THUMB = (32, 18)
MODEL = Path(__file__).parent / "models" / "face_detection_yunet_2023mar.onnx"


@dataclass(frozen=True)
class Face:
    cx: float  # centre, as a fraction of the frame width
    cy: float
    size: float  # face width, as a fraction of the frame width
    score: float


def sample_size(width: int, height: int) -> tuple[int, int]:
    h = max(2, round(SAMPLE_WIDTH * height / width / 2) * 2)
    return SAMPLE_WIDTH, h


def sample_command(src: str, start: float, duration: float, size: tuple[int, int]) -> list[str]:
    """Raw BGR frames, SAMPLE_FPS per second, scaled to `size`, on stdout."""
    w, h = size
    return [
        "ffmpeg",
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        "-ss",
        f"{start:.3f}",
        "-t",
        f"{duration:.3f}",
        "-i",
        src,
        "-map",
        "0:v:0",
        "-an",
        "-vf",
        f"fps={SAMPLE_FPS},scale={w}:{h}",
        "-pix_fmt",
        "bgr24",
        "-f",
        "rawvideo",
        "pipe:1",
    ]


def frames(cmd: list[str], size: tuple[int, int], timeout: float) -> Iterator[np.ndarray]:
    w, h = size
    need = w * h * 3
    # Argument list, no shell; built by sample_command.
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)  # noqa: S603
    assert proc.stdout is not None
    try:
        while True:
            buf = proc.stdout.read(need)
            if len(buf) < need:
                break
            yield np.frombuffer(buf, np.uint8).reshape(h, w, 3)
    finally:
        proc.kill()
        proc.wait(timeout=timeout)


@dataclass(frozen=True)
class Sample:
    faces: list[Face]
    cut: bool  # the picture changed completely since the previous sample (a new shot)


class Detector:
    def __init__(self, size: tuple[int, int]) -> None:
        import cv2  # imported here: only face renders need it

        self.cv2 = cv2
        self.width = size[0]
        self.net = cv2.FaceDetectorYN.create(str(MODEL), "", size, MIN_SCORE, 0.3, 50)
        self.previous: np.ndarray | None = None

    def sample(self, frame: np.ndarray) -> Sample:
        cv2 = self.cv2
        grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        thumb = cv2.resize(grey, THUMB, interpolation=cv2.INTER_AREA).astype(np.float32)
        cut = self.previous is not None and float(np.abs(thumb - self.previous).mean()) >= CUT_DIFF
        self.previous = thumb
        return Sample(self(frame), cut)

    def __call__(self, frame: np.ndarray) -> list[Face]:
        _, found = self.net.detect(frame)
        if found is None:
            return []
        h = frame.shape[0]
        return [
            Face((x + w / 2) / self.width, (y + fh / 2) / h, w / self.width, float(score))
            for x, y, w, fh, *_, score in found.tolist()
        ]


def track(samples: Sequence[Sample]) -> list[float | None]:
    """One person's horizontal centre per sample. Start with the biggest face; then keep the
    face nearest the last position; move to someone else only after losing the person for
    a second or at a cut."""
    out: list[float | None] = []
    last: float | None = None
    lost = 0
    for sample in samples:
        faces = sample.faces
        if sample.cut:
            last = None
        if not faces:
            out.append(None)
            lost += 1
            continue
        if last is None or lost >= SAMPLE_FPS:
            pick = max(faces, key=lambda f: f.size * f.score)
        else:
            prev = last
            near = [f for f in faces if abs(f.cx - prev) <= SWITCH_DISTANCE]
            if not near:
                out.append(None)
                lost += 1
                continue
            pick = min(near, key=lambda f: abs(f.cx - prev))
        last, lost = pick.cx, 0
        out.append(pick.cx)
    return out


def fill(points: Sequence[float | None]) -> list[float]:
    """Linear interpolation across gaps; before the first and after the last known value,
    hold that value."""
    known = [(i, p) for i, p in enumerate(points) if p is not None]
    if not known:
        return [0.5] * len(points)
    out: list[float] = []
    k = 0  # index into `known` of the last known point at or before i
    for i in range(len(points)):
        while k + 1 < len(known) and known[k + 1][0] <= i:
            k += 1
        i0, p0 = known[k]
        if i <= i0 or k + 1 == len(known):  # before the first, on a point, or after the last
            out.append(p0)
            continue
        i1, p1 = known[k + 1]
        out.append(p0 + (p1 - p0) * (i - i0) / (i1 - i0))
    return out


def centre_long_gaps(points: Sequence[float | None], longest: int) -> list[float | None]:
    """Gaps longer than `longest` samples are usually cut-aways: aim for the frame centre
    there (the smoothing makes the move gradual). Shorter gaps are left to interpolation."""
    out = list(points)
    i = 0
    while i < len(out):
        if out[i] is not None:
            i += 1
            continue
        j = i
        while j < len(out) and out[j] is None:
            j += 1
        if j - i > longest:
            out[i:j] = [0.5] * (j - i)
        i = j
    return out


def dead_zone(points: Sequence[float], zone: float) -> list[float]:
    cam = points[0]
    out = []
    for p in points:
        if p - cam > zone:
            cam = p - zone
        elif cam - p > zone:
            cam = p + zone
        out.append(cam)
    return out


def smooth(points: Sequence[float], rate: float, seconds: float) -> list[float]:
    """Exponential smoothing run forwards then backwards, so the path doesn't lag."""
    a = 1 - math.exp(-1 / (rate * seconds))
    fwd = list(points)
    for i in range(1, len(fwd)):
        fwd[i] = fwd[i - 1] + a * (fwd[i] - fwd[i - 1])
    for i in range(len(fwd) - 2, -1, -1):
        fwd[i] = fwd[i + 1] + a * (fwd[i] - fwd[i + 1])
    return fwd


def limit_speed(points: Sequence[float], max_step: float) -> list[float]:
    out = [points[0]]
    for p in points[1:]:
        step = max(-max_step, min(max_step, p - out[-1]))
        out.append(out[-1] + step)
    return out


@dataclass(frozen=True)
class CameraPath:
    xs: list[int]  # crop left edge in source pixels, one per output frame
    crop_width: int
    crop_height: int
    samples: int
    with_face: int
    fallback: bool
    cuts: int


def shots(cuts: Sequence[bool]) -> list[tuple[int, int]]:
    """[start, end) sample ranges between cuts; a dissolve (several cuts in a row) becomes
    one boundary."""
    starts = [0] + [i for i, c in enumerate(cuts) if c and i > 0 and not cuts[i - 1]]
    return [(a, b) for a, b in zip(starts, [*starts[1:], len(cuts)], strict=True) if b > a]


def _shot_path(centres: Sequence[float | None], share: float) -> list[float]:
    if all(c is None for c in centres):
        return [0.5] * len(centres)  # no face in this shot (b-roll, slides): centre
    path = fill(centre_long_gaps(centres, round(LONG_GAP_SECONDS * SAMPLE_FPS)))
    path = dead_zone(path, DEAD_ZONE * share)
    path = smooth(path, SAMPLE_FPS, SMOOTH_SECONDS)
    return limit_speed(path, MAX_PAN * share / SAMPLE_FPS)


def camera_path(
    centres: Sequence[float | None],
    cuts: Sequence[bool],
    *,
    source: tuple[int, int],
    duration: float,
    out_fps: int,
) -> CameraPath:
    """Crop positions for every output frame from per-sample face centres. Each shot gets its
    own smoothed path; the crop jumps at cuts instead of panning across them."""
    iw, ih = source
    cw = min(iw, int(ih * 9 / 16) // 2 * 2)
    ch = min(ih, int(cw * 16 / 9) // 2 * 2)
    span = iw - cw
    frames_out = max(1, math.ceil(duration * out_fps))
    seen = sum(c is not None for c in centres)
    fallback = not centres or seen / len(centres) < MIN_FACE_SHARE
    if fallback or span <= 0:
        return CameraPath([span // 2] * frames_out, cw, ch, len(centres), seen, fallback, 0)
    share = cw / iw  # crop width as a fraction of the frame
    path: list[float] = []
    shot_of: list[int] = []
    parts = shots(cuts)
    for n, (a, b) in enumerate(parts):
        path += _shot_path(centres[a:b], share)
        shot_of += [n] * (b - a)
    xs: list[int] = []
    for n in range(frames_out):
        pos = n / out_fps * SAMPLE_FPS  # position in samples
        i = min(len(path) - 1, int(pos))
        j = min(len(path) - 1, i + 1)
        c = path[i] if shot_of[j] != shot_of[i] else path[i] + (path[j] - path[i]) * (pos - i)
        xs.append(int(max(0, min(span, round(c * iw - cw / 2)))))
    return CameraPath(xs, cw, ch, len(centres), seen, False, len(parts) - 1)


def sendcmd(path: CameraPath, out_fps: int) -> str:
    """FFmpeg sendcmd script that moves the crop on every output frame where it changes."""
    lines = []
    last = None
    for n, x in enumerate(path.xs):
        if x != last:
            lines.append(f"{n / out_fps:.4f} crop x {x};")
            last = x
    return "\n".join(lines) + "\n"
