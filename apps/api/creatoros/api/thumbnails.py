import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from creatoros import storage
from creatoros.api.common import get_owned
from creatoros.auth.deps import WRITE_ROLES, CurrentPrincipal, Principal, TenantDb, require_role
from creatoros.media.service import MediaError
from creatoros.models import MediaAsset, Thumbnail
from creatoros.thumbnails import design, frames, service

router = APIRouter(tags=["thumbnails"])
Writer = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]
LINK_SECONDS = 3600


class _Out(BaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class FrameOut(_Out):
    id: uuid.UUID
    rank: int
    t: float
    score: float  # computed in code from the measures below
    measures: dict[str, Any]
    url: str


class FrameSetOut(_Out):
    status: str
    error: str | None
    samples: int
    weights: dict[str, float]
    frames: list[FrameOut]
    job_id: uuid.UUID | None
    finished_at: datetime | None


class CheckOut(_Out):
    id: str
    ok: bool
    detail: str


class ThumbnailIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    frame_id: uuid.UUID | None = None
    design: design.Design


class ThumbnailOut(_Out):
    id: uuid.UUID
    name: str
    frame_id: uuid.UUID | None
    design: design.Design
    checks: list[CheckOut]
    url: str | None  # the rendered 1280x720 PNG
    frame_url: str  # the frame it was made from, for editing
    updated_at: datetime


class ThumbnailList(_Out):
    thumbnails: list[ThumbnailOut]


def _set_out(db: TenantDb, row: object | None) -> FrameSetOut:
    if row is None:
        return FrameSetOut(
            status="none",
            error=None,
            samples=0,
            weights=frames.WEIGHTS,
            frames=[],
            job_id=None,
            finished_at=None,
        )
    st, error = service.effective(db, row)  # type: ignore[arg-type]
    items = service.frames(db, row.id) if st == "ready" else []  # type: ignore[attr-defined]
    return FrameSetOut(
        status=st,
        error=error,
        samples=row.samples,  # type: ignore[attr-defined]
        weights=frames.WEIGHTS,
        frames=[
            FrameOut(
                id=f.id,
                rank=f.rank,
                t=f.t,
                score=f.score,
                measures=f.measures,
                url=storage.presign_get(
                    f.storage_key, "frame.jpg", inline=True, expires_in=LINK_SECONDS
                ),
            )
            for f in items
        ],
        job_id=row.job_id,  # type: ignore[attr-defined]
        finished_at=row.finished_at,  # type: ignore[attr-defined]
    )


def _thumb_out(t: Thumbnail) -> ThumbnailOut:
    return ThumbnailOut(
        id=t.id,
        name=t.name,
        frame_id=t.frame_id,
        design=design.Design.model_validate(t.design),
        checks=[CheckOut(**c) for c in t.checks],
        url=storage.presign_get(
            t.storage_key, f"{t.name}.png", inline=True, expires_in=LINK_SECONDS
        )
        if t.storage_key
        else None,
        frame_url=storage.presign_get(
            t.frame_key, "frame.jpg", inline=True, expires_in=LINK_SECONDS
        ),
        updated_at=t.updated_at,
    )


@router.post("/media/{media_id}/thumbnail-frames", status_code=status.HTTP_202_ACCEPTED)
def pick_frames(media_id: uuid.UUID, principal: Writer, db: TenantDb) -> FrameSetOut:
    """Sample the video and keep the best candidate frames, scored in code (a job)."""
    asset = get_owned(db, MediaAsset, media_id, principal)
    try:
        row = service.start_frames(db, asset, principal.user_id)
    except MediaError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return _set_out(db, row)


@router.get("/media/{media_id}/thumbnail-frames")
def get_frames(media_id: uuid.UUID, principal: CurrentPrincipal, db: TenantDb) -> FrameSetOut:
    asset = get_owned(db, MediaAsset, media_id, principal)
    return _set_out(db, service.current_set(db, asset.id))


@router.get("/media/{media_id}/thumbnails")
def list_thumbnails(
    media_id: uuid.UUID, principal: CurrentPrincipal, db: TenantDb
) -> ThumbnailList:
    asset = get_owned(db, MediaAsset, media_id, principal)
    return ThumbnailList(thumbnails=[_thumb_out(t) for t in service.thumbnails(db, asset.id)])


def _save(
    db: TenantDb,
    principal: Principal,
    asset: MediaAsset,
    body: ThumbnailIn,
    thumb: Thumbnail | None,
) -> ThumbnailOut:
    try:
        t = service.save(
            db,
            asset,
            principal.user_id,
            thumb=thumb,
            name=body.name,
            frame_id=body.frame_id,
            d=body.design,
        )
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Frame not found.") from None
    except MediaError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    return _thumb_out(t)


@router.post("/media/{media_id}/thumbnails", status_code=status.HTTP_201_CREATED)
def create_thumbnail(
    media_id: uuid.UUID, body: ThumbnailIn, principal: Writer, db: TenantDb
) -> ThumbnailOut:
    """Render a frame plus text at 1280x720 and check it (contrast, letter size, subject)."""
    asset = get_owned(db, MediaAsset, media_id, principal)
    return _save(db, principal, asset, body, None)


@router.put("/thumbnails/{thumbnail_id}")
def update_thumbnail(
    thumbnail_id: uuid.UUID, body: ThumbnailIn, principal: Writer, db: TenantDb
) -> ThumbnailOut:
    t = get_owned(db, Thumbnail, thumbnail_id, principal)
    return _save(db, principal, db.get_one(MediaAsset, t.asset_id), body, t)


@router.delete("/thumbnails/{thumbnail_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_thumbnail(thumbnail_id: uuid.UUID, principal: Writer, db: TenantDb) -> None:
    service.remove(db, get_owned(db, Thumbnail, thumbnail_id, principal), principal.user_id)
