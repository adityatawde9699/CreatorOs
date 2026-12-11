"""Write a clip's title, description and hashtags from that clip's transcript only."""

import uuid
from datetime import UTC, datetime
from typing import Any

from creatoros.ai.errors import AIDisabledError, BudgetExceededError, ProviderNotConfiguredError
from creatoros.ai.gateway import AIGateway
from creatoros.ai.types import ChatMessage
from creatoros.jobs.context import JobContext
from creatoros.jobs.errors import JobError
from creatoros.jobs.registry import job_handler
from creatoros.media import transcripts
from creatoros.models import Clip, ClipMetadata, MetadataStatus, TranscriptStatus
from creatoros.render import metadata

MIN_WORDS = 8
ATTEMPTS = 2  # one retry, told which numbers it invented


def _source(ctx: JobContext, clip: Clip) -> tuple[str, str]:
    t = transcripts.current(ctx.db, clip.asset_id)
    if t is None or transcripts.effective(ctx.db, t)[0] != TranscriptStatus.READY:
        raise JobError("The media item has no finished transcript.")
    words = [w for seg in transcripts.segments(ctx.db, t.id) for w in seg.words]
    return (
        metadata.transcript_text(words, clip.start_seconds, clip.end_seconds),
        t.language or "the transcript's language",
    )


@job_handler("clip.metadata", queue="ai", max_retries=2, soft_time_limit_seconds=900)
def write_metadata(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    row = ctx.db.get(ClipMetadata, uuid.UUID(params["metadata_id"]))
    if row is None:
        raise JobError("This draft no longer exists.")
    clip = ctx.db.get_one(Clip, row.clip_id)
    text, language = _source(ctx, clip)
    if len(text.split()) < MIN_WORDS:
        raise JobError("The clip has too little speech to describe.")
    row.status, row.start_seconds, row.end_seconds = (
        MetadataStatus.RUNNING,
        clip.start_seconds,
        clip.end_seconds,
    )
    ctx.db.commit()

    gateway = AIGateway(ctx.db, row.workspace_id, job_id=ctx.job_id)
    p = metadata.prompt()
    system = p.render(
        title_words=str(metadata.TITLE_WORDS),
        description_chars=str(metadata.DESCRIPTION_CHARS),
        hashtags=str(metadata.MAX_HASHTAGS),
        language=language,
    )
    messages = [ChatMessage(role="user", content=f"<transcript>\n{text}\n</transcript>")]
    try:
        provider = gateway.resolve("llm")
        draft: metadata.Draft | None = None
        problem = ""
        for _ in range(ATTEMPTS):
            ctx.check_cancelled()
            done = gateway.generate(
                operation="media.clip_metadata",
                system=system,
                prompt=p,
                messages=messages,
                output=metadata.Draft,
                max_tokens=metadata.MAX_OUTPUT_TOKENS,
                temperature=0.3,
                cache=True,
            )
            assert done.parsed is not None
            try:
                draft = metadata.clean(done.parsed, text)
                break
            except metadata.MetadataError as exc:
                problem = str(exc)
                messages = [
                    *messages,
                    ChatMessage(role="assistant", content=done.result.text),
                    ChatMessage(
                        role="user",
                        content=f"{problem} Write it again using only numbers the transcript says.",
                    ),
                ]
    except (AIDisabledError, ProviderNotConfiguredError, BudgetExceededError) as exc:
        raise JobError(str(exc)) from None
    if draft is None:
        raise JobError(problem)

    row = ctx.db.get_one(ClipMetadata, row.id)
    row.title, row.description, row.hashtags = draft.title, draft.description, draft.hashtags
    row.provider, row.model, row.prompt_ref = provider.spec.id, provider.model, p.ref
    row.status, row.error, row.edited_at = MetadataStatus.READY, None, None
    row.finished_at = datetime.now(UTC)
    ctx.db.commit()
    return {"status": row.status, "hashtags": len(draft.hashtags)}
