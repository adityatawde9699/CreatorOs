import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from creatoros.api.common import get_owned
from creatoros.auth.deps import WRITE_ROLES, CurrentPrincipal, Principal, TenantDb, require_role
from creatoros.media.service import MediaError
from creatoros.models import Clip, MetadataStatus
from creatoros.render import metadata, metadata_service

router = APIRouter(tags=["renders"])
Writer = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]


class MetadataOut(BaseModel):
    id: uuid.UUID
    clip_id: uuid.UUID
    status: MetadataStatus
    error: str | None
    title: str | None
    description: str | None
    hashtags: list[str]
    start_seconds: float | None  # the span it was written for
    end_seconds: float | None
    provider: str | None
    model: str | None
    prompt_ref: str | None
    edited_at: datetime | None  # changed by a person after the AI draft
    job_id: uuid.UUID | None
    finished_at: datetime | None


class MetadataUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=metadata.TITLE_CHARS)
    description: str = Field(min_length=1, max_length=metadata.DESCRIPTION_CHARS * 2)
    hashtags: list[Annotated[str, Field(min_length=1, max_length=40)]] = Field(max_length=10)


def _out(db: TenantDb, row: object) -> MetadataOut:
    st, error = metadata_service.effective(db, row)  # type: ignore[arg-type]
    out = MetadataOut.model_validate(row, from_attributes=True)
    out.status, out.error = MetadataStatus(st), error
    return out


@router.post("/clips/{clip_id}/metadata", status_code=status.HTTP_202_ACCEPTED)
def draft_metadata(clip_id: uuid.UUID, principal: Writer, db: TenantDb) -> MetadataOut:
    """Draft a title, description and hashtags from this clip's transcript only (AI, a job)."""
    clip = get_owned(db, Clip, clip_id, principal)
    try:
        row = metadata_service.start(db, clip, principal.user_id)
    except MediaError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return _out(db, row)


@router.get("/clips/{clip_id}/metadata")
def get_metadata(clip_id: uuid.UUID, principal: CurrentPrincipal, db: TenantDb) -> MetadataOut:
    clip = get_owned(db, Clip, clip_id, principal)
    row = metadata_service.current(db, clip.id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No title or description yet.")
    return _out(db, row)


@router.put("/clips/{clip_id}/metadata")
def edit_metadata(
    clip_id: uuid.UUID, body: MetadataUpdate, principal: Writer, db: TenantDb
) -> MetadataOut:
    """Save the user's own title, description and hashtags."""
    clip = get_owned(db, Clip, clip_id, principal)
    try:
        row = metadata_service.edit(
            db, clip, principal.user_id, body.title, body.description, body.hashtags
        )
    except MediaError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return _out(db, row)
