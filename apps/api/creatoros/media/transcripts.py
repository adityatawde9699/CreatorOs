"""Transcripts: start (re)transcription, read, correct and export."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from creatoros import audit
from creatoros.jobs import messages as job_messages
from creatoros.jobs import service as jobs
from creatoros.media import transcript as logic
from creatoros.media.service import MediaError, derivatives, effective_status
from creatoros.models import (
    JobStatus,
    MediaAsset,
    MediaStatus,
    ProcessingJob,
    Transcript,
    TranscriptSegment,
    TranscriptStatus,
)

MAX_SEGMENT_TEXT = 2000


def current(db: Session, asset_id: uuid.UUID) -> Transcript | None:
    return db.scalar(select(Transcript).where(Transcript.asset_id == asset_id))


def effective(db: Session, t: Transcript) -> tuple[str, str | None]:
    if t.status in (TranscriptStatus.QUEUED, TranscriptStatus.PROCESSING) and t.job_id:
        job = db.get(ProcessingJob, t.job_id)
        if job is not None and job.status == JobStatus.FAILED:
            return TranscriptStatus.FAILED, job_messages.error_message(job, "Failed.")
        if job is not None and job.status == JobStatus.CANCELLED:
            return TranscriptStatus.FAILED, "Transcription was cancelled."
    return t.status, t.error


def start(
    db: Session,
    asset: MediaAsset,
    user_id: uuid.UUID,
    *,
    language: str | None,
    replace_edits: bool,
) -> Transcript:
    if effective_status(db, asset)[0] != MediaStatus.READY:
        raise MediaError("The media item isn't ready yet.")
    if "audio" not in derivatives(db, asset.id):
        raise MediaError("This media item has no audio to transcribe.")
    t = current(db, asset.id)
    if t is not None:
        if effective(db, t)[0] in (TranscriptStatus.QUEUED, TranscriptStatus.PROCESSING):
            raise MediaError("A transcription is already running.")
        if t.edited_at is not None and not replace_edits:
            raise MediaError(
                "This transcript has manual corrections. Transcribing again replaces them; "
                "confirm to continue."
            )
    else:
        t = Transcript(workspace_id=asset.workspace_id, asset_id=asset.id)
        db.add(t)
    t.status, t.error, t.created_by = TranscriptStatus.QUEUED, None, user_id
    t.requested_language = language
    db.flush()
    audit.record(
        db,
        "media.transcription_requested",
        workspace_id=asset.workspace_id,
        actor_user_id=user_id,
        target_type="transcript",
        target_id=t.id,
        data={"language": language, "replaced_edits": bool(t.edited_at)},
    )
    db.commit()  # before dispatch: an eager or fast worker may finish first
    job = jobs.submit(
        db,
        workspace_id=asset.workspace_id,
        kind="media.transcribe",
        input={"transcript_id": str(t.id)},
        created_by=user_id,
    )
    t.job_id = job.id
    db.commit()
    db.refresh(t)
    return t


def segments(db: Session, transcript_id: uuid.UUID) -> list[TranscriptSegment]:
    return list(
        db.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.transcript_id == transcript_id)
            .order_by(TranscriptSegment.ordinal)
        )
    )


def store(db: Session, t: Transcript, parts: list[logic.Segment]) -> None:
    """Replace the transcript's segments (re-runnable)."""
    db.execute(delete(TranscriptSegment).where(TranscriptSegment.transcript_id == t.id))
    db.add_all(
        TranscriptSegment(
            workspace_id=t.workspace_id,
            transcript_id=t.id,
            ordinal=i,
            start_seconds=p.start,
            end_seconds=p.end,
            speaker=p.speaker,
            text=p.text,
            words=p.words,
        )
        for i, p in enumerate(parts)
    )
    t.segment_count = len(parts)
    t.word_count = sum(len(p.words) for p in parts)
    t.edited_at = None


def correct(
    db: Session,
    t: Transcript,
    seg: TranscriptSegment,
    user_id: uuid.UUID,
    *,
    text: str | None,
    speaker: str | None,
    set_speaker: bool,
) -> TranscriptSegment:
    """Change a segment's words and/or speaker. Unchanged words keep their timing."""
    if text is not None:
        cleaned = " ".join(text.split())
        if not cleaned:
            raise MediaError("A segment can't be empty.")
        if len(cleaned) > MAX_SEGMENT_TEXT:
            raise MediaError(f"A segment can be at most {MAX_SEGMENT_TEXT} characters.")
        if cleaned != seg.text:
            if seg.original_text is None:
                seg.original_text = seg.text
            words = logic.realign(seg.words, cleaned)
            t.word_count += len(words) - len(seg.words)
            seg.words, seg.text = words, logic.join(words)
            seg.start_seconds = min(seg.start_seconds, words[0]["s"])
            seg.end_seconds = max(seg.end_seconds, words[-1]["e"])
            seg.edited = True
    if set_speaker:
        seg.speaker = (speaker or "").strip()[:64] or None
        seg.edited = True
    t.edited_at = datetime.now(UTC)
    audit.record(
        db,
        "media.transcript_edited",
        workspace_id=t.workspace_id,
        actor_user_id=user_id,
        target_type="transcript_segment",
        target_id=seg.id,
    )
    db.commit()
    return seg
