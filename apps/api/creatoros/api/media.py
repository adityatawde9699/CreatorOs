import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from creatoros import audit, storage
from creatoros.api.common import get_owned
from creatoros.auth.deps import WRITE_ROLES, CurrentPrincipal, Principal, TenantDb, require_role
from creatoros.config import get_settings
from creatoros.media import service
from creatoros.models import MediaAsset, MediaDerivative, StoredFile

router = APIRouter(prefix="/media", tags=["media"])
Writer = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]
Kind = Literal["proxy", "audio", "waveform", "sprite", "poster"]


class MediaOut(BaseModel):
    id: uuid.UUID
    file_id: uuid.UUID
    title: str
    status: str
    error: str | None
    kind: str | None
    duration_seconds: float | None
    width: int | None
    height: int | None
    frame_rate: float | None
    video_codec: str | None
    audio_codec: str | None
    sample_rate: int | None
    channels: int | None
    container: str | None
    size_bytes: int
    warnings: list[str]
    ingest_job_id: uuid.UUID | None
    poster_url: str | None
    created_at: datetime
    ready_at: datetime | None


class DerivativeOut(BaseModel):
    kind: str
    content_type: str
    size_bytes: int
    meta: dict[str, Any]


class MediaDetail(MediaOut):
    derivatives: list[DerivativeOut]


class MediaCreate(BaseModel):
    file_id: uuid.UUID


class MediaUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=500)


class DerivativeUrl(BaseModel):
    url: str
    content_type: str
    expires_in_seconds: int


def _ttl(d: MediaDerivative) -> int:
    s = get_settings()
    return s.playback_ttl_seconds if d.kind == "proxy" else s.download_ttl_seconds


def _url(d: MediaDerivative, asset: MediaAsset) -> str:
    name = f"{asset.title.rsplit('.', 1)[0]}-{d.storage_key.rsplit('/', 1)[-1]}"
    return storage.presign_get(d.storage_key, name, inline=True, expires_in=_ttl(d))


def _out(db: TenantDb, asset: MediaAsset, cls: type[MediaOut] = MediaOut, **extra: Any) -> Any:
    st, error = service.effective_status(db, asset)
    file = db.get(StoredFile, asset.file_id)
    poster = db.scalar(
        select(MediaDerivative).where(
            MediaDerivative.asset_id == asset.id, MediaDerivative.kind == "poster"
        )
    )
    return cls(
        id=asset.id,
        file_id=asset.file_id,
        title=asset.title,
        status=st,
        error=error,
        kind=asset.kind,
        duration_seconds=asset.duration_seconds,
        width=asset.width,
        height=asset.height,
        frame_rate=asset.frame_rate,
        video_codec=asset.video_codec,
        audio_codec=asset.audio_codec,
        sample_rate=asset.sample_rate,
        channels=asset.channels,
        container=asset.container,
        size_bytes=file.size_bytes if file else 0,
        warnings=asset.warnings or [],
        ingest_job_id=asset.ingest_job_id,
        poster_url=_url(poster, asset) if poster else None,
        created_at=asset.created_at,
        ready_at=asset.ready_at,
        **extra,
    )


@router.get("")
def list_media(
    principal: CurrentPrincipal,
    db: TenantDb,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[MediaOut]:
    rows = db.scalars(
        select(MediaAsset)
        .where(MediaAsset.workspace_id == principal.workspace_id)
        .order_by(MediaAsset.created_at.desc())
        .limit(limit)
    )
    out: list[MediaOut] = [_out(db, a) for a in rows]
    return out


@router.post("", status_code=status.HTTP_201_CREATED)
def create_media(body: MediaCreate, principal: Writer, db: TenantDb) -> MediaOut:
    """Add a verified video or audio file; processing starts as a job."""
    file = get_owned(db, StoredFile, body.file_id, principal)
    try:
        asset = service.create(
            db, workspace_id=principal.workspace_id, user_id=principal.user_id, file=file
        )
    except service.MediaError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    out: MediaOut = _out(db, asset)
    return out


@router.get("/{media_id}")
def get_media(media_id: uuid.UUID, principal: CurrentPrincipal, db: TenantDb) -> MediaDetail:
    asset = get_owned(db, MediaAsset, media_id, principal)
    ds = sorted(service.derivatives(db, asset.id).values(), key=lambda d: d.kind)
    detail: MediaDetail = _out(
        db,
        asset,
        MediaDetail,
        derivatives=[
            DerivativeOut(
                kind=d.kind, content_type=d.content_type, size_bytes=d.size_bytes, meta=d.meta
            )
            for d in ds
        ],
    )
    return detail


@router.patch("/{media_id}")
def rename_media(
    media_id: uuid.UUID, body: MediaUpdate, principal: Writer, db: TenantDb
) -> MediaOut:
    asset = get_owned(db, MediaAsset, media_id, principal)
    asset.title = body.title.strip()
    audit.record(
        db,
        "media.renamed",
        workspace_id=asset.workspace_id,
        actor_user_id=principal.user_id,
        target_type="media_asset",
        target_id=asset.id,
    )
    db.commit()
    out: MediaOut = _out(db, asset)
    return out


@router.post("/{media_id}/reprocess", status_code=status.HTTP_202_ACCEPTED)
def reprocess_media(media_id: uuid.UUID, principal: Writer, db: TenantDb) -> MediaOut:
    """Make every derived file again from the original."""
    asset = get_owned(db, MediaAsset, media_id, principal)
    try:
        asset = service.reprocess(db, asset, principal.user_id)
    except service.MediaError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    out: MediaOut = _out(db, asset)
    return out


@router.delete("/{media_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_media(media_id: uuid.UUID, principal: Writer, db: TenantDb) -> None:
    """Remove the item and its derived files; the original file stays in Files."""
    asset = get_owned(db, MediaAsset, media_id, principal)
    try:
        service.remove(db, asset, principal.user_id)
    except service.MediaError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None


@router.get("/{media_id}/derivatives/{kind}")
def derivative_url(
    media_id: uuid.UUID, kind: Kind, principal: CurrentPrincipal, db: TenantDb
) -> DerivativeUrl:
    """A short-lived URL for a derived file (playback copy, waveform, thumbnails, WAV)."""
    asset = get_owned(db, MediaAsset, media_id, principal)
    d = service.derivatives(db, asset.id).get(kind)
    if d is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not available for this media item")
    return DerivativeUrl(
        url=_url(d, asset),
        content_type=d.content_type,
        expires_in_seconds=_ttl(d),
    )
