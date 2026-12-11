import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from creatoros.ai.catalog import get_spec
from creatoros.api.common import get_owned
from creatoros.auth.deps import WRITE_ROLES, CurrentPrincipal, Principal, TenantDb, require_role
from creatoros.media import transcript as logic
from creatoros.media import transcripts as service
from creatoros.media.service import MediaError
from creatoros.models import MediaAsset, Transcript, TranscriptSegment

router = APIRouter(prefix="/media", tags=["transcripts"])
Writer = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]


class TranscriptOut(BaseModel):
    id: uuid.UUID
    status: str
    error: str | None
    language: str | None
    requested_language: str | None
    provider: str | None
    provider_name: str | None
    data_destination: str | None
    model: str | None
    diarized: bool
    duration_seconds: float | None
    word_count: int
    segment_count: int
    job_id: uuid.UUID | None
    finished_at: datetime | None
    edited_at: datetime | None


class WordOut(BaseModel):
    w: str
    s: float
    e: float
    p: float | None = None
    x: bool = False


class SegmentOut(BaseModel):
    id: uuid.UUID
    ordinal: int
    start_seconds: float
    end_seconds: float
    speaker: str | None
    text: str
    words: list[WordOut]
    edited: bool


class TranscriptPage(TranscriptOut):
    segments: list[SegmentOut]


class TranscribeIn(BaseModel):
    language: str | None = Field(default=None, pattern=r"^[a-z]{2,3}$")  # None: detect
    replace_edits: bool = False


class SegmentEdit(BaseModel):
    text: str | None = Field(default=None, max_length=service.MAX_SEGMENT_TEXT * 2)
    speaker: str | None = Field(default=None, max_length=64)
    set_speaker: bool = False  # speaker may be set to null, so say when it's meant


def _out(
    db: TenantDb, t: Transcript, cls: type[TranscriptOut] = TranscriptOut, **extra: Any
) -> Any:
    st, error = service.effective(db, t)
    spec = get_spec(t.provider) if t.provider else None
    return cls(
        id=t.id,
        status=st,
        error=error,
        language=t.language,
        requested_language=t.requested_language,
        provider=t.provider,
        provider_name=spec.name if spec else None,
        data_destination=spec.data_destination if spec else None,
        model=t.model,
        diarized=t.diarized,
        duration_seconds=t.duration_seconds,
        word_count=t.word_count,
        segment_count=t.segment_count,
        job_id=t.job_id,
        finished_at=t.finished_at,
        edited_at=t.edited_at,
        **extra,
    )


def _seg(s: TranscriptSegment) -> SegmentOut:
    return SegmentOut(
        id=s.id,
        ordinal=s.ordinal,
        start_seconds=s.start_seconds,
        end_seconds=s.end_seconds,
        speaker=s.speaker,
        text=s.text,
        words=[WordOut(**w) for w in s.words],
        edited=s.edited,
    )


def _transcript(
    db: TenantDb, media_id: uuid.UUID, principal: Principal
) -> tuple[MediaAsset, Transcript]:
    asset = get_owned(db, MediaAsset, media_id, principal)
    t = service.current(db, asset.id)
    if t is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This media item has no transcript yet")
    return asset, t


@router.post("/{media_id}/transcript", status_code=status.HTTP_202_ACCEPTED)
def transcribe(
    media_id: uuid.UUID, body: TranscribeIn, principal: Writer, db: TenantDb
) -> TranscriptOut:
    """Transcribe the item's speech with the workspace's transcription provider (a job)."""
    asset = get_owned(db, MediaAsset, media_id, principal)
    try:
        t = service.start(
            db, asset, principal.user_id, language=body.language, replace_edits=body.replace_edits
        )
    except MediaError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    out: TranscriptOut = _out(db, t)
    return out


@router.get("/{media_id}/transcript")
def get_transcript(
    media_id: uuid.UUID,
    principal: CurrentPrincipal,
    db: TenantDb,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=5000)] = 5000,
) -> TranscriptPage:
    _, t = _transcript(db, media_id, principal)
    rows = db.scalars(
        select(TranscriptSegment)
        .where(TranscriptSegment.transcript_id == t.id)
        .order_by(TranscriptSegment.ordinal)
        .offset(offset)
        .limit(limit)
    )
    page: TranscriptPage = _out(db, t, TranscriptPage, segments=[_seg(s) for s in rows])
    return page


@router.patch("/{media_id}/transcript/segments/{segment_id}")
def edit_segment(
    media_id: uuid.UUID,
    segment_id: uuid.UUID,
    body: SegmentEdit,
    principal: Writer,
    db: TenantDb,
) -> SegmentOut:
    """Correct a segment's words or speaker; unchanged words keep their timing."""
    _, t = _transcript(db, media_id, principal)
    seg = get_owned(db, TranscriptSegment, segment_id, principal)
    if seg.transcript_id != t.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    if service.effective(db, t)[0] != "ready":
        raise HTTPException(status.HTTP_409_CONFLICT, "The transcript is being replaced.")
    try:
        seg = service.correct(
            db,
            t,
            seg,
            principal.user_id,
            text=body.text,
            speaker=body.speaker,
            set_speaker=body.set_speaker,
        )
    except MediaError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    return _seg(seg)


_EXPORT = {
    "srt": ("application/x-subrip", logic.srt),
    "vtt": ("text/vtt", logic.vtt),
    "txt": ("text/plain", logic.plain),
}


@router.get("/{media_id}/transcript/export")
def export_transcript(
    media_id: uuid.UUID,
    principal: CurrentPrincipal,
    db: TenantDb,
    format: Literal["srt", "vtt", "txt"] = "srt",
) -> Response:
    asset, t = _transcript(db, media_id, principal)
    if service.effective(db, t)[0] != "ready":
        raise HTTPException(status.HTTP_409_CONFLICT, "The transcript isn't ready.")
    media_type, render = _EXPORT[format]
    rows = [(s.start_seconds, s.end_seconds, s.speaker, s.text) for s in service.segments(db, t.id)]
    stem = "".join(c if c.isalnum() or c in "-_ " else "_" for c in asset.title.rsplit(".", 1)[0])
    return Response(
        render(rows),
        media_type=f"{media_type}; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{stem.strip() or "transcript"}.{format}"'
        },
    )
