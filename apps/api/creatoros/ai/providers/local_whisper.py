"""Transcription with Whisper models run in the worker by faster-whisper (MIT).

Optional: install with `uv sync --extra transcription`. Models are the CTranslate2 conversions
published by Systran (MIT), downloaded once into the Hugging Face cache. Only the sizes below
can be chosen, so a configured model name can never make the worker fetch an arbitrary repo.
"""

import importlib
import logging
import os
import tempfile
import threading
import wave
from collections.abc import Callable
from functools import lru_cache
from typing import Any

import httpx

from creatoros.ai.types import TranscribedWord, TranscriptionRequest, TranscriptionResult
from creatoros.config import get_settings
from creatoros.jobs.errors import JobError

log = logging.getLogger(__name__)

MODELS = {
    "tiny": "Systran/faster-whisper-tiny",
    "base": "Systran/faster-whisper-base",
    "small": "Systran/faster-whisper-small",
    "medium": "Systran/faster-whisper-medium",
    "large-v3": "Systran/faster-whisper-large-v3",
    "large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
    "distil-large-v3": "Systran/faster-distil-whisper-large-v3",
}
_LOAD_LOCK = threading.Lock()


def _module() -> Any:
    try:
        return importlib.import_module("faster_whisper")
    except ImportError:
        raise JobError(
            "Local transcription isn't installed on the worker. Run "
            "`uv sync --extra transcription` in apps/api and restart the worker."
        ) from None


@lru_cache(maxsize=2)
def _model(name: str, device: str, compute_type: str) -> Any:
    return _module().WhisperModel(MODELS[name], device=device, compute_type=compute_type)


def load(name: str) -> tuple[Any, str]:
    """The model and the device it runs on. Prefers the GPU; falls back to the CPU."""
    if name not in MODELS:
        raise JobError(f"Unknown Whisper model {name!r}. Choose one of: {', '.join(MODELS)}.")
    wanted = get_settings().whisper_device
    with _LOAD_LOCK:
        if wanted in ("auto", "cuda"):
            try:
                return _model(name, "cuda", "float16"), "cuda"
            except Exception as exc:  # noqa: BLE001 -- any GPU/CUDA failure means: use the CPU
                if wanted == "cuda":
                    raise JobError(f"Whisper couldn't use the GPU: {exc}") from None
                log.info("whisper: GPU unavailable, using CPU (%s)", type(exc).__name__)
        return _model(name, "cpu", "int8"), "cpu"


def _read_wav(path: str) -> Any:
    """16 kHz mono 16-bit WAV (what media ingestion makes) as float32 samples.

    Passing samples, not a path, skips faster-whisper's own decoder (PyAV), whose API changed.
    """
    numpy = importlib.import_module("numpy")
    with wave.open(path, "rb") as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (16_000, 1, 2):
            raise JobError("Transcription needs 16 kHz mono 16-bit audio; reprocess the item.")
        raw = w.readframes(w.getnframes())
    return numpy.frombuffer(raw, dtype="<i2").astype("float32") / 32768.0


class LocalWhisper:
    provider_id = "faster_whisper"

    def transcribe(
        self,
        request: TranscriptionRequest,
        on_progress: Callable[[float], None] | None = None,
    ) -> TranscriptionResult:
        model, device = load(request.model)
        fd, path = tempfile.mkstemp(prefix="creatoros-asr-", suffix=".wav")
        try:
            with (
                os.fdopen(fd, "wb") as out,
                httpx.stream("GET", request.audio_url, timeout=60) as r,
            ):
                r.raise_for_status()
                for chunk in r.iter_bytes(1 << 20):
                    out.write(chunk)
            segments, info = model.transcribe(
                _read_wav(path),
                language=request.language,
                word_timestamps=True,
                vad_filter=True,  # skips silence, which also stops Whisper inventing text there
                condition_on_previous_text=False,  # limits repetition loops on long audio
            )
            duration = float(info.duration) or 1.0
            words: list[TranscribedWord] = []
            for segment in segments:  # a generator: decoding happens as we iterate
                for w in segment.words or []:
                    words.append(
                        TranscribedWord(
                            text=w.word.strip(),
                            start=round(float(w.start), 3),
                            end=round(float(w.end), 3),
                            confidence=round(float(w.probability), 3),
                        )
                    )
                if on_progress:
                    on_progress(min(1.0, float(segment.end) / duration))
        finally:
            os.unlink(path)
        return TranscriptionResult(
            language=info.language,
            duration_seconds=float(info.duration),
            words=[w for w in words if w.text],
            model=f"{request.model} ({device})",
        )
