"""Waveform peaks from a 16 kHz mono WAV, in the audiowaveform JSON format (8-bit)."""

import array
import sys
import wave
from typing import Any

PEAKS_PER_SECOND = 20
_READ_FRAMES = 1 << 16


def peaks(path: str, *, per_second: int = PEAKS_PER_SECOND) -> dict[str, Any]:
    """Min/max per bucket, scaled to -128..127. Streams the file; memory stays small."""
    with wave.open(path, "rb") as w:
        if w.getsampwidth() != 2 or w.getnchannels() != 1:
            raise ValueError("expected 16-bit mono PCM")
        rate = w.getframerate()
        bucket = max(1, rate // per_second)
        data: list[int] = []
        pending = array.array("h")
        while True:
            raw = w.readframes(_READ_FRAMES)
            if not raw:
                break
            chunk = array.array("h")
            chunk.frombytes(raw)
            if sys.byteorder == "big":
                chunk.byteswap()
            pending.extend(chunk)
            usable = len(pending) - len(pending) % bucket
            for i in range(0, usable, bucket):
                part = pending[i : i + bucket]
                data += (min(part) >> 8, max(part) >> 8)
            del pending[:usable]
        if pending:
            data += (min(pending) >> 8, max(pending) >> 8)
    return {
        "version": 1,
        "channels": 1,
        "sample_rate": rate,
        "samples_per_pixel": bucket,
        "bits": 8,
        "length": len(data) // 2,
        "data": data,
    }
