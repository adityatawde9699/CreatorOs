import re
import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel

from creatoros import storage
from creatoros.api.common import get_owned
from creatoros.auth.deps import WRITE_ROLES, CurrentPrincipal, Principal, TenantDb, require_role
from creatoros.config import get_settings
from creatoros.media.service import MediaError
from creatoros.models import Clip, ClipRender, MediaAsset, RenderStatus
from creatoros.render import service
from creatoros.render.settings import TEMPLATE_NAMES, RenderSettings

router = APIRouter(tags=["renders"])
Writer = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]


class RenderOut(BaseModel):
    id: uuid.UUID
    clip_id: uuid.UUID
    status: RenderStatus
    error: str | None
    settings: RenderSettings
    start_seconds: float
    end_seconds: float
    size_bytes: int | None
    poster_url: str | None  # a short-lived link to a still of the output
    meta: dict[str, Any]  # what ffprobe and the loudness check confirmed
    job_id: uuid.UUID | None
    created_at: datetime
    finished_at: datetime | None


class Template(BaseModel):
    id: str
    name: str


class RenderList(BaseModel):
    renders: list[RenderOut]
    templates: list[Template]


class RenderUrl(BaseModel):
    url: str
    expires_in_seconds: int


POSTER_LINK_SECONDS = 3600


def _out(db: TenantDb, r: ClipRender) -> RenderOut:
    st, error = service.effective(db, r)
    return RenderOut(
        id=r.id,
        clip_id=r.clip_id,
        status=RenderStatus(st),
        error=error,
        settings=RenderSettings.model_validate(r.settings),
        start_seconds=r.start_seconds,
        end_seconds=r.end_seconds,
        size_bytes=r.size_bytes,
        poster_url=(
            storage.presign_get(
                r.poster_key, "poster.jpg", inline=True, expires_in=POSTER_LINK_SECONDS
            )
            if r.poster_key and st == RenderStatus.READY
            else None
        ),
        meta=r.meta or {},
        job_id=r.job_id,
        created_at=r.created_at,
        finished_at=r.finished_at,
    )


@router.post("/clips/{clip_id}/renders", status_code=status.HTTP_202_ACCEPTED)
def create_render(
    clip_id: uuid.UUID, body: RenderSettings, principal: Writer, db: TenantDb
) -> RenderOut:
    """Render the clip as a 1080x1920 MP4 with captions and normalised loudness (a job)."""
    clip = get_owned(db, Clip, clip_id, principal)
    try:
        r = service.start(db, clip, principal.user_id, body)
    except MediaError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return _out(db, r)


@router.get("/clips/{clip_id}/renders")
def list_renders(clip_id: uuid.UUID, principal: CurrentPrincipal, db: TenantDb) -> RenderList:
    clip = get_owned(db, Clip, clip_id, principal)
    return RenderList(
        renders=[_out(db, r) for r in service.renders(db, clip.id)],
        templates=[Template(id=k, name=v) for k, v in TEMPLATE_NAMES.items()],
    )


@router.get("/renders/{render_id}/url")
def render_url(render_id: uuid.UUID, principal: CurrentPrincipal, db: TenantDb) -> RenderUrl:
    """A short-lived link to play or download a finished render."""
    r = get_owned(db, ClipRender, render_id, principal)
    if r.status != RenderStatus.READY or not r.storage_key:
        raise HTTPException(status.HTTP_409_CONFLICT, "This render isn't ready.")
    asset = db.get_one(MediaAsset, r.asset_id)
    stem = re.sub(r"[^\w\- ]+", "", asset.title.rsplit(".", 1)[0]).strip()[:80] or "clip"
    ttl = get_settings().download_ttl_seconds
    name = f"{stem}-{int(r.start_seconds)}s-vertical.mp4"
    return RenderUrl(
        url=storage.presign_get(r.storage_key, name, inline=True, expires_in=ttl),
        expires_in_seconds=ttl,
    )


@router.delete("/renders/{render_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_render(render_id: uuid.UUID, principal: Writer, db: TenantDb) -> Response:
    r = get_owned(db, ClipRender, render_id, principal)
    try:
        service.remove(db, r, principal.user_id)
    except MediaError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)
