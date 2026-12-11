import contextlib
import os
import secrets
import tempfile
import uuid
import wave
from typing import Any

from pydantic import BaseModel

from creatoros import storage
from creatoros.ai.gateway import AIGateway
from creatoros.ai.types import ChatMessage
from creatoros.jobs.context import JobContext
from creatoros.jobs.errors import JobError
from creatoros.jobs.registry import job_handler
from creatoros.prompts import load_prompt


class ProviderCheck(BaseModel):
    ok: bool
    echo: str


def _money(value: Any) -> str | None:
    return None if value is None else f"{value:.6f}"


# Long enough for a first local-model download; remote checks time out on their own.
@job_handler("ai.provider_test", queue="ai", max_retries=2, soft_time_limit_seconds=3600)
def provider_test(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    """Make one small real call through a provider config: proves key, model and output
    parsing work end to end. Costs a few tokens, which are recorded like any other call."""
    config_id = uuid.UUID(str(params["config_id"]))
    capability = params.get("capability")
    gateway = AIGateway(ctx.db, ctx.workspace_id, job_id=ctx.job_id, config_id=config_id)
    ctx.progress(0.1, step="calling provider")
    if capability == "llm":
        prompt = load_prompt("provider_check", "v1")
        word = secrets.token_hex(4)
        gen = gateway.generate(
            operation="provider_test",
            prompt=prompt,
            messages=[ChatMessage(role="user", content=prompt.render(word=word))],
            output=ProviderCheck,
            max_tokens=2048,
        )
        assert gen.parsed is not None
        if not gen.parsed.ok or gen.parsed.echo != word:
            raise JobError("The model answered, but did not follow the structured-output check.")
        return {
            "capability": "llm",
            "model": gen.result.model,
            "input_tokens": gen.result.total("input_tokens"),
            "output_tokens": gen.result.total("output_tokens"),
            "cost_usd_estimate": _money(gen.cost_usd),
            "served_by_fallback": gen.result.served_by_fallback,
            "prompt": prompt.ref,
        }
    if capability == "embedding":
        emb = gateway.embed(operation="provider_test", texts=["CreatorOS connectivity check"])
        vectors = emb.result.vectors
        if not vectors or not vectors[0]:
            raise JobError("The provider returned no embedding.")
        return {
            "capability": "embedding",
            "model": emb.result.model,
            "dimensions": len(vectors[0]),
            "cost_usd_estimate": _money(emb.cost_usd),
        }
    if capability == "transcription":
        return _transcription(ctx, gateway)
    raise JobError(f"Provider tests are not available for {capability!r} yet.")


def _transcription(ctx: JobContext, gateway: AIGateway) -> dict[str, Any]:
    """Transcribe one second of generated audio: proves the model loads and runs.

    The first test of a local model also downloads it, which can take minutes.
    """
    fd, path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    key = f"ws/{ctx.workspace_id}/scratch/provider-test-{ctx.job_id}.wav"
    try:
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16_000)
            w.writeframes(b"\x00\x00" * 16_000)
        storage.put_file(key, path, "audio/wav")
        result = gateway.transcribe(
            operation="provider_test",
            audio_url=storage.presign_get(key, "test.wav"),
            duration_seconds=1.0,
        )
    finally:
        os.unlink(path)
        with contextlib.suppress(Exception):
            storage.delete(key)
    return {
        "capability": "transcription",
        "model": result.result.model,
        "words": len(result.result.words),
        "note": "The test audio is one second of silence, so no words are expected.",
        "cost_usd_estimate": _money(result.cost_usd),
    }
