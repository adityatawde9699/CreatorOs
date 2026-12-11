"""Moment detection: measure the audio and transcript in code, optionally ask the language
model and the embedding model, then score, select and store ranked moments."""

import os
import tempfile
import uuid
from datetime import UTC, datetime
from typing import Any

from creatoros import storage
from creatoros.ai.errors import AIDisabledError, BudgetExceededError, ProviderNotConfiguredError
from creatoros.ai.gateway import AIGateway
from creatoros.jobs.context import JobContext
from creatoros.jobs.errors import JobError
from creatoros.jobs.registry import job_handler
from creatoros.media import transcripts
from creatoros.media.service import derivatives
from creatoros.models import DetectedMoment, DetectionStatus, MediaAsset, MomentDetection
from creatoros.moments import content, features, scoring, topics
from creatoros.moments import service as moments
from creatoros.moments.settings import NOT_BUILT, SIGNALS, DetectionSettings
from creatoros.sources.service import embedding_provider

EMBED_BATCH = 64
_UNAVAILABLE_AI = (AIDisabledError, ProviderNotConfiguredError, BudgetExceededError)


def _note(state: str, note: str) -> dict[str, str]:
    return {"state": state, "note": note}


@job_handler("media.detect_moments", queue="ai", max_retries=1, soft_time_limit_seconds=7200)
def detect_moments(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    d = ctx.db.get(MomentDetection, uuid.UUID(params["detection_id"]))
    if d is None:
        raise JobError("This detection no longer exists.")
    asset = ctx.db.get(MediaAsset, d.asset_id)
    t = transcripts.current(ctx.db, d.asset_id)
    audio = derivatives(ctx.db, d.asset_id).get("audio")
    if asset is None or t is None or audio is None:
        raise JobError("The media item, its transcript or its speech audio is missing.")
    settings = DetectionSettings.model_validate(d.settings)
    items = features.sentences(transcripts.segments(ctx.db, t.id))
    duration, audio_key, workspace_id = asset.duration_seconds, audio.storage_key, d.workspace_id
    d.status = DetectionStatus.RUNNING
    ctx.db.commit()
    used: dict[str, dict[str, str]] = {}

    # Loudness, from the 16 kHz speech audio, measured by FFmpeg.
    ctx.progress(0.02, step="measuring loudness")
    with tempfile.TemporaryDirectory(prefix="creatoros-moments-") as tmp:
        wav = os.path.join(tmp, "audio.wav")
        storage.download_file(audio_key, wav)
        try:
            frames = features.measure_loudness(wav, timeout_seconds=max(600.0, (duration or 0) / 2))
        except RuntimeError as exc:
            raise JobError(str(exc)) from None
    if frames:
        features.mark_energy(items, features.rises(frames))
        used["energy"] = _note("used", "Loudness against the speaker's last 30 s of speech.")
    else:
        used["energy"] = _note("unavailable", "The audio had no measurable loudness.")

    typical = features.typical_rate(items)
    used["emphasis"] = (
        _note("used", "Pauses before a stretch and changes of pace. Pitch isn't measured yet.")
        if typical
        else _note("unavailable", "Too little speech to know the speaker's usual pace.")
    )
    used["qa"] = _note("used", "Questions followed by an answer of 20+ words.")
    if settings.keywords:
        features.mark_keywords(items, settings.keywords)
        used["keywords"] = _note("used", "Exact and near matches of your keywords.")
    else:
        used["keywords"] = _note("unavailable", "No keywords were given.")
    ctx.progress(0.1, step="looking for topic changes")

    gateway = AIGateway(ctx.db, workspace_id, job_id=ctx.job_id)
    boundaries: set[int] = set()
    used["topic"] = _note("unavailable", "AI was turned off for this run.")
    if settings.use_ai:
        groups = topics.windows(items)
        if embedding_provider(ctx.db, workspace_id) is None:
            used["topic"] = _note("unavailable", "No embedding model is configured.")
        elif len(groups) < 4:
            used["topic"] = _note("unavailable", "The recording is too short to compare topics.")
        else:
            texts = [" ".join(items[i].text for i in g) for g in groups]
            vectors: list[list[float]] = []
            try:
                for k in range(0, len(texts), EMBED_BATCH):
                    ctx.check_cancelled()
                    got = gateway.embed(operation="media.moments", texts=texts[k : k + EMBED_BATCH])
                    vectors.extend(list(v) for v in got.result.vectors)
            except _UNAVAILABLE_AI as exc:
                used["topic"] = _note("unavailable", str(exc))
            else:
                if len(vectors) != len(groups):
                    raise JobError("The embedding provider returned the wrong number of vectors.")
                boundaries = topics.boundaries(groups, vectors)
                used["topic"] = _note(
                    "used", f"{len(boundaries)} topic changes found between 30 s stretches."
                )

    ctx.progress(0.2, step="ranking content")
    picks: list[scoring.Pick] = []
    used["content"] = _note("unavailable", "AI was turned off for this run.")
    if settings.use_ai:
        try:
            provider = gateway.resolve("llm")
            ranking = content.rank(
                gateway,
                items,
                settings,
                lambda n, total: ctx.progress(0.2 + 0.7 * n / total),
            )
        except _UNAVAILABLE_AI as exc:
            used["content"] = _note("unavailable", str(exc))
        else:
            picks = ranking.picks
            d = ctx.db.get_one(MomentDetection, d.id)
            d.provider, d.model = provider.spec.id, provider.model
            d.prompt_ref = content.prompt().ref
            if ranking.failed == ranking.blocks:
                used["content"] = _note(
                    "unavailable", "The model's answers couldn't be read for any part."
                )
            else:
                skipped = (
                    f" {ranking.failed} of {ranking.blocks} parts couldn't be read."
                    if ranking.failed
                    else ""
                )
                used["content"] = _note(
                    "used",
                    f"{provider.spec.name} {provider.model} rated {len(picks)} stretches in "
                    f"{ranking.blocks} parts of the transcript.{skipped}",
                )

    ctx.progress(0.92, step="scoring")
    weights = settings.weights.model_dump()
    available = [n for n in SIGNALS if used[n]["state"] == "used"]
    found = scoring.candidates(items, settings)
    for c in found:
        if "energy" in available:
            scoring.energy(c, items, settings)
        if "emphasis" in available:
            scoring.emphasis(c, items, typical)
        scoring.qa(c, items)
        if "keywords" in available:
            scoring.keywords(c, items)
        if "topic" in available:
            scoring.topic(c, boundaries)
        if "content" in available:
            scoring.content(c, picks, items)
        scoring.score(c, weights, available)
    chosen = scoring.select(found, settings.max_moments)

    d = ctx.db.get_one(MomentDetection, d.id)
    rows = []
    for rank, c in enumerate(chosen, 1):
        start, end = scoring.bounds(c, items, duration)
        rows.append(
            DetectedMoment(
                workspace_id=workspace_id,
                detection_id=d.id,
                asset_id=d.asset_id,
                rank=rank,
                start_seconds=start,
                end_seconds=end,
                score=c.score,
                signals=c.signals,
                excerpt=" ".join(items[i].text for i in range(c.first, c.last + 1)),
                title=c.pick.title if c.pick else None,
                category=c.pick.category if c.pick else None,
                reason=c.pick.reason if c.pick else None,
            )
        )
    moments.store(ctx.db, d, rows)
    d.signals = {
        **{n: {**used[n], "weight": weights[n]} for n in SIGNALS},
        **{n: _note("unavailable", why) for n, why in NOT_BUILT.items()},
    }
    d.candidate_count = len(found)
    d.status = DetectionStatus.READY
    d.finished_at = datetime.now(UTC)
    ctx.db.commit()
    return {
        "status": d.status,
        "moments": d.moment_count,
        "candidates": d.candidate_count,
        "signals": available,
        "model": d.model,
    }
