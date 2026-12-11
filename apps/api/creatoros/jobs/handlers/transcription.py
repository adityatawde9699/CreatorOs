"""Transcription of a media item's speech audio through the workspace's provider."""

import uuid
from datetime import UTC, datetime
from typing import Any

from creatoros import storage
from creatoros.ai.errors import ProviderNotConfiguredError
from creatoros.ai.gateway import AIGateway
from creatoros.jobs.context import JobContext
from creatoros.jobs.errors import JobError
from creatoros.jobs.registry import job_handler
from creatoros.media import transcript as logic
from creatoros.media.service import derivatives
from creatoros.media.transcripts import store
from creatoros.models import MediaAsset, Transcript, TranscriptStatus

PROGRESS_EVERY = 0.02


@job_handler("media.transcribe", queue="ai", max_retries=1, soft_time_limit_seconds=6 * 3600)
def transcribe(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    t = ctx.db.get(Transcript, uuid.UUID(params["transcript_id"]))
    if t is None:
        raise JobError("Transcript not found")
    asset = ctx.db.get(MediaAsset, t.asset_id)
    audio = derivatives(ctx.db, t.asset_id).get("audio")
    if asset is None or audio is None:
        raise JobError("The media item's speech audio is missing; reprocess the item.")
    transcript_id, workspace_id = t.id, t.workspace_id
    duration = asset.duration_seconds or 0.0
    language = t.requested_language
    # Long enough to cover a slow download; the URL only reaches the provider.
    url = storage.presign_get(
        audio.storage_key, "audio.wav", expires_in=int(max(3600, duration * 2))
    )
    t.status = TranscriptStatus.PROCESSING
    ctx.db.commit()  # nothing held open while the model runs

    ctx.progress(0.02, step="transcribing")
    last = [0.0]

    def report(fraction: float) -> None:
        if fraction - last[0] >= PROGRESS_EVERY:
            last[0] = fraction
            ctx.progress(0.02 + 0.93 * fraction)
        else:
            ctx.check_cancelled()

    gateway = AIGateway(ctx.db, workspace_id, job_id=ctx.job_id)
    try:
        done = gateway.transcribe(
            operation="media.transcribe",
            audio_url=url,
            duration_seconds=duration,
            language=language,
            on_progress=report,
        )
    except ProviderNotConfiguredError as exc:
        raise JobError(str(exc)) from None
    result = done.result

    ctx.progress(0.96, step="saving")
    parts = logic.segment(result.words)
    t = ctx.db.get_one(Transcript, transcript_id)
    store(ctx.db, t, parts)
    t.status = TranscriptStatus.READY
    t.language, t.provider, t.model = result.language, done.provider.spec.id, result.model
    t.diarized, t.duration_seconds = result.diarized, result.duration_seconds
    t.finished_at = datetime.now(UTC)
    ctx.db.commit()
    return {
        "status": t.status,
        "language": t.language,
        "words": t.word_count,
        "segments": t.segment_count,
        "model": t.model,
    }
