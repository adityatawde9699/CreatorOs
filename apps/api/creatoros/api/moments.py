import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from creatoros.ai.catalog import get_spec
from creatoros.api.common import get_owned
from creatoros.auth.deps import WRITE_ROLES, CurrentPrincipal, Principal, TenantDb, require_role
from creatoros.media.service import MediaError
from creatoros.models import Clip, ClipStatus, DetectedMoment, MediaAsset, MomentDetection
from creatoros.moments import service
from creatoros.moments.settings import DetectionSettings

router = APIRouter(tags=["moments"])
Writer = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]


class SignalState(BaseModel):
    state: Literal["used", "unavailable"]
    note: str
    weight: float | None = None


class SignalScore(BaseModel):
    value: float
    weight: float
    contribution: float
    detail: str


class ClipOut(BaseModel):
    id: uuid.UUID
    moment_id: uuid.UUID | None
    status: ClipStatus
    start_seconds: float
    end_seconds: float
    title: str | None
    status_changed_at: datetime | None


class MomentOut(BaseModel):
    id: uuid.UUID
    rank: int
    start_seconds: float
    end_seconds: float
    score: float
    signals: dict[str, SignalScore]
    excerpt: str
    title: str | None
    category: str | None
    reason: str | None
    clip: ClipOut | None


class DetectionOut(BaseModel):
    id: uuid.UUID
    status: str
    error: str | None
    settings: DetectionSettings
    signals: dict[str, SignalState]
    candidate_count: int
    moment_count: int
    provider: str | None
    provider_name: str | None
    data_destination: str | None
    model: str | None
    prompt_ref: str | None
    job_id: uuid.UUID | None
    created_at: datetime
    finished_at: datetime | None


class MomentsPage(DetectionOut):
    moments: list[MomentOut]
    earlier_clips: list[ClipOut]  # kept from an earlier run, with no matching moment now


class ClipUpdate(BaseModel):
    status: ClipStatus


def _clip(c: Clip) -> ClipOut:
    return ClipOut(
        id=c.id,
        moment_id=c.moment_id,
        status=ClipStatus(c.status),
        start_seconds=c.start_seconds,
        end_seconds=c.end_seconds,
        title=c.title,
        status_changed_at=c.status_changed_at,
    )


def _out(
    db: TenantDb, d: MomentDetection, cls: type[DetectionOut] = DetectionOut, **extra: Any
) -> Any:
    st, error = service.effective(db, d)
    spec = get_spec(d.provider) if d.provider else None
    return cls(
        id=d.id,
        status=st,
        error=error,
        settings=DetectionSettings.model_validate(d.settings),
        signals={k: SignalState(**v) for k, v in (d.signals or {}).items()},
        candidate_count=d.candidate_count,
        moment_count=d.moment_count,
        provider=d.provider,
        provider_name=spec.name if spec else None,
        data_destination=spec.data_destination if spec else None,
        model=d.model,
        prompt_ref=d.prompt_ref,
        job_id=d.job_id,
        created_at=d.created_at,
        finished_at=d.finished_at,
        **extra,
    )


def _moment(m: DetectedMoment, clip: Clip | None) -> MomentOut:
    return MomentOut(
        id=m.id,
        rank=m.rank,
        start_seconds=m.start_seconds,
        end_seconds=m.end_seconds,
        score=m.score,
        signals={k: SignalScore(**v) for k, v in m.signals.items()},
        excerpt=m.excerpt,
        title=m.title,
        category=m.category,
        reason=m.reason,
        clip=_clip(clip) if clip else None,
    )


@router.post("/media/{media_id}/moments", status_code=status.HTTP_202_ACCEPTED)
def detect(
    media_id: uuid.UUID, body: DetectionSettings, principal: Writer, db: TenantDb
) -> DetectionOut:
    """Find and rank clip-worthy moments in the item's transcript and audio (a job)."""
    asset = get_owned(db, MediaAsset, media_id, principal)
    try:
        d = service.start(db, asset, principal.user_id, body)
    except MediaError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    out: DetectionOut = _out(db, d)
    return out


@router.get("/media/{media_id}/moments")
def get_moments(media_id: uuid.UUID, principal: CurrentPrincipal, db: TenantDb) -> MomentsPage:
    """The latest detection run with its ranked moments and each moment's clip."""
    asset = get_owned(db, MediaAsset, media_id, principal)
    d = service.current(db, asset.id)
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No moments have been detected yet")
    every = service.clips(db, asset.id)
    by_moment = {c.moment_id: c for c in every if c.moment_id}
    page: MomentsPage = _out(
        db,
        d,
        MomentsPage,
        moments=[_moment(m, by_moment.get(m.id)) for m in service.moments(db, d.id)],
        earlier_clips=[_clip(c) for c in every if c.moment_id is None],
    )
    return page


@router.patch("/clips/{clip_id}")
def update_clip(clip_id: uuid.UUID, body: ClipUpdate, principal: Writer, db: TenantDb) -> ClipOut:
    """Favourite, reject, approve, or return a clip to the candidates."""
    clip = get_owned(db, Clip, clip_id, principal)
    return _clip(service.set_status(db, clip, body.status, principal.user_id))
