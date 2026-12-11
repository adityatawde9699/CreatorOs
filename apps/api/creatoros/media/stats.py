"""How well the media pipeline did on one item, from stored rows: word error rate against the
user's corrections, clip decisions, render speed, AI cost and time to approved clips.
Every number here is counted or measured in code, and each comes with its n."""

from collections import Counter
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from creatoros.media import evaluation, transcripts
from creatoros.models import (
    Clip,
    ClipMetadata,
    ClipRender,
    ClipStatus,
    MediaAsset,
    MomentDetection,
    ProcessingJob,
    RenderStatus,
    UsageRecord,
)

MILESTONES = (1, 3, 5)  # time to the 1st, 3rd and 5th approved clip


class _Out(BaseModel):
    # Defaults are for building the result; every field is always present in the response.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class TranscriptStats(_Out):
    segments: int = 0
    edited_segments: int = 0
    untracked_edits: int = 0  # edited before original text was kept; left out
    reference_words: int = 0  # corrected words in tracked edited + unedited segments
    substitutions: int = 0
    deletions: int = 0
    insertions: int = 0
    wer: float | None = None  # unedited segments counted as correct
    edited_reference_words: int = 0
    edited_wer: float | None = None  # only segments a person changed


class ClipStats(_Out):
    total: int = 0
    by_status: dict[str, int] = Field(default_factory=dict)
    decided: int = 0  # approved + rejected
    acceptance_rate: float | None = None
    rejection_rate: float | None = None
    adjusted: int = 0  # trimmed or merged by a person


class RenderStats(_Out):
    ready: int = 0
    failed: int = 0
    output_seconds: float = 0.0
    render_seconds: float = 0.0  # job start to finish, ready renders
    seconds_per_output_minute: float | None = None


class CostStats(_Out):
    ai_calls: int = 0
    unpriced_calls: int = 0  # local models or models without a price
    ai_cost_usd: Decimal = Decimal(0)
    per_approved_clip_usd: Decimal | None = None


class TimingStats(_Out):
    added_at: datetime | None = None
    approved: int = 0
    to_approved_seconds: dict[int, float] = Field(default_factory=dict)  # n → seconds


class MediaStats(_Out):
    transcript: TranscriptStats
    clips: ClipStats
    renders: RenderStats
    cost: CostStats
    timing: TimingStats


def _transcript(db: Session, asset: MediaAsset) -> TranscriptStats:
    out = TranscriptStats()
    t = transcripts.current(db, asset.id)
    if t is None:
        return out
    all_parts: list[evaluation.WordErrors] = []
    edited_parts: list[evaluation.WordErrors] = []
    for seg in transcripts.segments(db, t.id):
        out.segments += 1
        if seg.edited:
            out.edited_segments += 1
        if seg.original_text is None:
            if seg.edited and seg.text:
                out.untracked_edits += 1
                continue
            all_parts.append(evaluation.word_errors(seg.text, seg.text))
            continue
        errors = evaluation.word_errors(seg.text, seg.original_text)
        all_parts.append(errors)
        edited_parts.append(errors)
    total, edited = evaluation.add(all_parts), evaluation.add(edited_parts)
    out.reference_words, out.wer = total.reference_words, total.wer
    out.substitutions, out.deletions, out.insertions = (
        total.substitutions,
        total.deletions,
        total.insertions,
    )
    out.edited_reference_words, out.edited_wer = edited.reference_words, edited.wer
    return out


def _clips(clips: list[Clip]) -> ClipStats:
    counts = Counter(c.status for c in clips)
    approved, rejected = counts[ClipStatus.APPROVED], counts[ClipStatus.REJECTED]
    decided = approved + rejected
    return ClipStats(
        total=len(clips),
        by_status={s.value: counts[s] for s in ClipStatus},
        decided=decided,
        acceptance_rate=approved / decided if decided else None,
        rejection_rate=rejected / decided if decided else None,
        adjusted=sum(c.adjusted_at is not None for c in clips),
    )


def _renders(db: Session, asset: MediaAsset) -> tuple[RenderStats, list[ClipRender]]:
    rows = list(db.scalars(select(ClipRender).where(ClipRender.asset_id == asset.id)))
    out = RenderStats(
        ready=sum(r.status == RenderStatus.READY for r in rows),
        failed=sum(r.status == RenderStatus.FAILED for r in rows),
    )
    for r in rows:
        if r.status != RenderStatus.READY or r.job_id is None:
            continue
        job = db.get(ProcessingJob, r.job_id)
        if job is None or job.started_at is None or job.finished_at is None:
            continue
        out.output_seconds += r.end_seconds - r.start_seconds
        out.render_seconds += (job.finished_at - job.started_at).total_seconds()
    if out.output_seconds > 0:
        out.seconds_per_output_minute = out.render_seconds / (out.output_seconds / 60)
    out.output_seconds, out.render_seconds = (
        round(out.output_seconds, 3),
        round(out.render_seconds, 3),
    )
    return out, rows


def compute(db: Session, asset: MediaAsset) -> MediaStats:
    clips = list(db.scalars(select(Clip).where(Clip.asset_id == asset.id)))
    renders, render_rows = _renders(db, asset)

    job_ids = {asset.ingest_job_id} if asset.ingest_job_id else set()
    t = transcripts.current(db, asset.id)
    if t is not None and t.job_id:
        job_ids.add(t.job_id)
    d = db.scalar(select(MomentDetection).where(MomentDetection.asset_id == asset.id))
    if d is not None and d.job_id:
        job_ids.add(d.job_id)
    job_ids |= {r.job_id for r in render_rows if r.job_id}
    clip_ids = [c.id for c in clips]
    if clip_ids:
        job_ids |= {
            j
            for j in db.scalars(
                select(ClipMetadata.job_id).where(ClipMetadata.clip_id.in_(clip_ids))
            )
            if j
        }
    usage = (
        list(db.scalars(select(UsageRecord).where(UsageRecord.job_id.in_(job_ids))))
        if job_ids
        else []
    )
    approved_at = sorted(
        c.status_changed_at
        for c in clips
        if c.status == ClipStatus.APPROVED and c.status_changed_at is not None
    )
    cost = CostStats(
        ai_calls=len(usage),
        unpriced_calls=sum(u.cost_usd_estimate is None for u in usage),
        ai_cost_usd=sum((u.cost_usd_estimate or Decimal(0) for u in usage), Decimal(0)),
    )
    if approved_at:
        cost.per_approved_clip_usd = (cost.ai_cost_usd / len(approved_at)).quantize(
            Decimal("0.000001")
        )
    timing = TimingStats(added_at=asset.created_at, approved=len(approved_at))
    for n in MILESTONES:
        if len(approved_at) >= n:
            timing.to_approved_seconds[n] = round(
                (approved_at[n - 1] - asset.created_at).total_seconds(), 1
            )
    return MediaStats(
        transcript=_transcript(db, asset),
        clips=_clips(clips),
        renders=renders,
        cost=cost,
        timing=timing,
    )
