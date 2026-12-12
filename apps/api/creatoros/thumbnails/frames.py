"""Candidate thumbnail frames from a video, scored in code: sharpness (variance of the
Laplacian), exposure, and the largest face's size and detection confidence."""

import math
from dataclasses import dataclass

import numpy as np

from creatoros.render import faces

WIDTH = 1280
MAX_SAMPLES = 120
KEEP = 12
WEIGHTS = {"sharpness": 0.45, "face": 0.35, "exposure": 0.20}
GOOD_FACE_SHARE = 0.22  # a face this wide (of the frame) or more counts fully


@dataclass
class Scored:
    t: float
    frame: np.ndarray  # BGR, WIDTH wide
    sharpness: float  # raw variance of the Laplacian
    brightness: float  # mean luma 0-255
    face_share: float  # largest face width / frame width, 0 if none
    face_score: float  # its detector confidence
    face_box: list[float] | None = None  # [x, y, w, h] as shares of the frame
    sharp_rank: float = 0.0  # 0-1, rank within this video
    score: float = 0.0


def sample_plan(duration: float) -> tuple[float, int]:
    """(frames per second, how many) so a whole video is covered by at most MAX_SAMPLES."""
    n = max(1, min(MAX_SAMPLES, math.floor(duration)))
    return n / max(duration, 1e-6), n


def command(src: str, duration: float, size: tuple[int, int]) -> list[str]:
    fps, _ = sample_plan(duration)
    w, h = size
    return [
        "ffmpeg",
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        "-i",
        src,
        "-map",
        "0:v:0",
        "-an",
        "-vf",
        f"fps={fps:.6f},scale={w}:{h}",
        "-pix_fmt",
        "bgr24",
        "-f",
        "rawvideo",
        "pipe:1",
    ]


def size_for(width: int, height: int) -> tuple[int, int]:
    return WIDTH, max(2, round(WIDTH * height / width / 2) * 2)


def measure(frame: np.ndarray, t: float, detector: faces.Detector) -> Scored:
    import cv2

    grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    small = cv2.resize(grey, (640, max(2, round(640 * grey.shape[0] / grey.shape[1]))))
    sharp = float(cv2.Laplacian(small, cv2.CV_64F).var())
    found = detector(frame)
    best = max(found, key=lambda f: f.size, default=None)
    box = None
    if best is not None:
        h, w = grey.shape
        fh = best.size * w / h  # faces are about as tall as wide, in pixels
        box = [best.cx - best.size / 2, best.cy - fh / 2, best.size, fh]
    return Scored(
        t=t,
        frame=frame,
        sharpness=sharp,
        brightness=float(grey.mean()),
        face_share=best.size if best else 0.0,
        face_score=best.score if best else 0.0,
        face_box=box,
    )


def exposure(brightness: float) -> float:
    """1 for mid-tones, falling to 0 for near-black or blown-out frames."""
    if brightness < 30 or brightness > 230:
        return 0.0
    return max(0.0, 1 - abs(brightness - 125) / 105)


def score(items: list[Scored]) -> None:
    order = sorted(range(len(items)), key=lambda i: items[i].sharpness)
    for rank, i in enumerate(order):
        items[i].sharp_rank = rank / max(1, len(items) - 1)
    for s in items:
        face = min(1.0, s.face_share / GOOD_FACE_SHARE) * s.face_score
        s.score = round(
            WEIGHTS["sharpness"] * s.sharp_rank
            + WEIGHTS["face"] * face
            + WEIGHTS["exposure"] * exposure(s.brightness),
            4,
        )


def pick(items: list[Scored], duration: float, keep: int = KEEP) -> list[Scored]:
    """Best first, at least a few seconds apart so the choices differ."""
    gap = max(2.0, duration / (keep * 3))
    chosen: list[Scored] = []
    for s in sorted(items, key=lambda x: -x.score):
        if all(abs(s.t - c.t) >= gap for c in chosen):
            chosen.append(s)
        if len(chosen) == keep:
            break
    return chosen
