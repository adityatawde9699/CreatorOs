"""Draft a video's packaging from its transcript, then rate the titles (an AI estimate) and
check every promise against the transcript in code."""

import uuid
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from creatoros.ai.errors import AIDisabledError, BudgetExceededError, ProviderNotConfiguredError
from creatoros.ai.gateway import AIGateway
from creatoros.ai.types import ChatMessage
from creatoros.jobs.context import JobContext
from creatoros.jobs.errors import JobError
from creatoros.jobs.registry import job_handler
from creatoros.media import transcripts
from creatoros.models import MediaAsset, PackageSuggestion, SuggestionStatus, TranscriptStatus
from creatoros.packaging import limits, service, suggest

MIN_WORDS = 40


@job_handler("media.package_suggest", queue="ai", max_retries=2, soft_time_limit_seconds=1800)
def package_suggest(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    row = ctx.db.get(PackageSuggestion, uuid.UUID(params["suggestion_id"]))
    if row is None:
        raise JobError("This draft no longer exists.")
    asset = ctx.db.get_one(MediaAsset, row.asset_id)
    t = transcripts.current(ctx.db, asset.id)
    if t is None or transcripts.effective(ctx.db, t)[0] != TranscriptStatus.READY:
        raise JobError("The media item has no finished transcript.")
    segments = [
        suggest.Segment(s.start_seconds, s.text) for s in transcripts.segments(ctx.db, t.id)
    ]
    listing, truncated = suggest.listing(segments)
    transcript = " ".join(s.text for s in segments)
    if len(transcript.split()) < MIN_WORDS:
        raise JobError("The transcript is too short to package.")
    row.status = SuggestionStatus.RUNNING
    ctx.db.commit()

    profile, audience = service.profile_lines(ctx.db, row.workspace_id)
    gateway = AIGateway(ctx.db, row.workspace_id, job_id=ctx.job_id)
    p1, p2 = suggest.suggest_prompt(), suggest.rubric_prompt()
    try:
        provider = gateway.resolve("llm")
        ctx.progress(0.1, "drafting titles, chapters and description")
        draft = gateway.generate(
            operation="media.package_suggest",
            system=p1.render(
                profile=profile,
                titles=str(suggest.TITLES),
                title_chars=str(limits.TITLE_MAX),
                max_chapters=str(suggest.MAX_CHAPTERS),
                description_chars=str(suggest.DESCRIPTION_CHARS),
                tags=str(suggest.MAX_TAGS),
            ),
            prompt=p1,
            messages=[ChatMessage(role="user", content=f"<transcript>\n{listing}\n</transcript>")],
            output=suggest.Draft,
            max_tokens=2500,
            temperature=0.4,
            cache=True,
        ).parsed
        assert draft is not None
        options = suggest.titles(draft, transcript)
        if not options:
            raise JobError("The model returned no usable titles.")
        ctx.check_cancelled()
        ctx.progress(0.6, "rating titles against the transcript")
        numbered = "\n".join(f"{i}. {o.title}" for i, o in enumerate(options, 1))
        ratings = gateway.generate(
            operation="media.title_rubric",
            system=p2.render(audience=audience),
            prompt=p2,
            messages=[
                ChatMessage(
                    role="user",
                    content=f"<transcript>\n{listing}\n</transcript>\n<titles>\n{numbered}\n</titles>",
                )
            ],
            output=suggest.Ratings,
            max_tokens=1500,
            temperature=0.0,
            cache=True,
        ).parsed
        assert ratings is not None
    except (AIDisabledError, ProviderNotConfiguredError, BudgetExceededError) as exc:
        raise JobError(str(exc)) from None

    suggest.rate(options, ratings, transcript)
    chapters, chapter_problems = suggest.chapters(draft, segments, asset.duration_seconds or 0)
    description, description_problems = suggest.description(draft.description, transcript)

    row = ctx.db.get_one(PackageSuggestion, row.id)
    row.titles = [{**asdict(o), "misleading": o.misleading} for o in options]
    row.chapters = [{"start": c.start, "title": c.title} for c in chapters]
    row.chapter_problems = chapter_problems
    row.description, row.description_problems = description, description_problems
    row.tags = suggest.tags(draft.tags, transcript)
    row.truncated, row.segments_used = truncated, listing.count("\n") + 1
    row.provider, row.model = provider.spec.id, provider.model
    row.prompt_refs = [p1.ref, p2.ref]
    row.status, row.error, row.finished_at = SuggestionStatus.READY, None, datetime.now(UTC)
    ctx.db.commit()
    return {"titles": len(options), "chapters": len(chapters), "tags": len(row.tags)}
