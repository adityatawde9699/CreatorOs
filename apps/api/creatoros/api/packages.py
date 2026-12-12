import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from creatoros import storage
from creatoros.api.common import get_owned
from creatoros.auth.deps import WRITE_ROLES, CurrentPrincipal, Principal, TenantDb, require_role
from creatoros.media.service import MediaError
from creatoros.models import ContentPackage, MediaAsset, SuggestionStatus, Thumbnail
from creatoros.packaging import limits, service

router = APIRouter(tags=["packages"])
Writer = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]


class _Out(BaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class ChapterIO(BaseModel):
    start: float = Field(ge=0)
    title: str = Field(max_length=100)


class TitleOptionOut(_Out):
    title: str
    scores: dict[str, int]  # 1-5 per rubric dimension: an AI estimate, not a prediction
    overall: float | None  # mean of the scores, computed in code
    quote: str | None  # the transcript passage that delivers the title, found in code
    problems: list[str]
    misleading: bool


class SuggestionOut(_Out):
    id: uuid.UUID
    status: SuggestionStatus
    error: str | None
    titles: list[TitleOptionOut]
    chapters: list[ChapterIO]
    chapter_problems: list[str]
    description: str | None
    description_problems: list[str]
    tags: list[str]
    truncated: bool
    segments_used: int
    provider: str | None
    model: str | None
    prompt_refs: list[str]
    job_id: uuid.UUID | None
    finished_at: datetime | None


class PackageIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=limits.DESCRIPTION_MAX * 2)
    tags: list[Annotated[str, Field(max_length=200)]] = Field(default_factory=list, max_length=60)
    chapters: list[ChapterIO] = Field(default_factory=list, max_length=60)
    from_option: int | None = Field(default=None, ge=0, le=20)
    thumbnail_id: uuid.UUID | None = None


class PackageOut(_Out):
    id: uuid.UUID
    name: str
    title: str
    description: str
    tags: list[str]
    tags_length: int  # as YouTube counts it
    chapters: list[ChapterIO]
    chapter_problems: list[str]  # why YouTube would not show these chapters, if any
    chapters_text: str  # the timestamps as they go in the description
    chosen: bool
    from_option: int | None
    thumbnail_id: uuid.UUID | None
    thumbnail_url: str | None  # the rendered thumbnail, if one is attached
    created_at: datetime
    updated_at: datetime


class PackageList(_Out):
    packages: list[PackageOut]
    limits: dict[str, int]


def _suggestion_out(db: TenantDb, row: object) -> SuggestionOut:
    st, error = service.effective(db, row)  # type: ignore[arg-type]
    out = SuggestionOut.model_validate(row, from_attributes=True)
    out.status, out.error = SuggestionStatus(st), error
    return out


def _package_out(db: TenantDb, p: ContentPackage, duration: float) -> PackageOut:
    chapters = service.chapters_of(p.chapters)
    thumb = db.get(Thumbnail, p.thumbnail_id) if p.thumbnail_id else None
    thumb_url = (
        storage.presign_get(thumb.storage_key, "thumbnail.png", inline=True, expires_in=3600)
        if thumb and thumb.storage_key
        else None
    )
    return PackageOut(
        id=p.id,
        name=p.name,
        title=p.title,
        description=p.description,
        tags=p.tags,
        tags_length=limits.tags_length(p.tags),
        chapters=[ChapterIO(start=c.start, title=c.title) for c in chapters],
        chapter_problems=limits.chapter_problems(chapters, duration),
        chapters_text=limits.chapters_text(chapters),
        chosen=p.chosen,
        from_option=p.from_option,
        thumbnail_id=p.thumbnail_id,
        thumbnail_url=thumb_url,
        created_at=p.created_at,
        updated_at=p.updated_at,
    )


def _limits() -> dict[str, int]:
    return {
        "title": limits.TITLE_MAX,
        "description": limits.DESCRIPTION_MAX,
        "tags_total": limits.TAGS_TOTAL_MAX,
        "chapter_min_seconds": limits.CHAPTER_MIN_SECONDS,
        "chapters_min": limits.CHAPTERS_MIN,
    }


@router.post("/media/{media_id}/package-suggestions", status_code=status.HTTP_202_ACCEPTED)
def suggest_package(media_id: uuid.UUID, principal: Writer, db: TenantDb) -> SuggestionOut:
    """Draft titles (rated as an AI estimate), chapters, a description and tags from the
    transcript, checked against it in code (a job)."""
    asset = get_owned(db, MediaAsset, media_id, principal)
    try:
        row = service.start(db, asset, principal.user_id)
    except MediaError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return _suggestion_out(db, row)


@router.get("/media/{media_id}/package-suggestions")
def get_package_suggestion(
    media_id: uuid.UUID, principal: CurrentPrincipal, db: TenantDb
) -> SuggestionOut:
    asset = get_owned(db, MediaAsset, media_id, principal)
    row = service.current(db, asset.id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No packaging draft yet.")
    return _suggestion_out(db, row)


@router.get("/media/{media_id}/packages")
def list_packages(media_id: uuid.UUID, principal: CurrentPrincipal, db: TenantDb) -> PackageList:
    asset = get_owned(db, MediaAsset, media_id, principal)
    duration = asset.duration_seconds or 0
    return PackageList(
        packages=[_package_out(db, p, duration) for p in service.packages(db, asset.id)],
        limits=_limits(),
    )


def _save(
    db: TenantDb,
    principal: Principal,
    asset: MediaAsset,
    body: PackageIn,
    package: ContentPackage | None,
) -> PackageOut:
    try:
        p, _ = service.save(
            db,
            asset,
            principal.user_id,
            package=package,
            name=body.name,
            title=body.title,
            description=body.description,
            tags=body.tags,
            chapters=[limits.Chapter(c.start, c.title) for c in body.chapters],
            from_option=body.from_option,
            thumbnail_id=body.thumbnail_id,
        )
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Thumbnail not found.") from None
    except MediaError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    return _package_out(db, p, asset.duration_seconds or 0)


@router.post("/media/{media_id}/packages", status_code=status.HTTP_201_CREATED)
def create_package(
    media_id: uuid.UUID, body: PackageIn, principal: Writer, db: TenantDb
) -> PackageOut:
    """Save a package. Over-limit text is refused; chapter problems come back as warnings."""
    asset = get_owned(db, MediaAsset, media_id, principal)
    return _save(db, principal, asset, body, None)


@router.put("/packages/{package_id}")
def update_package(
    package_id: uuid.UUID, body: PackageIn, principal: Writer, db: TenantDb
) -> PackageOut:
    p = get_owned(db, ContentPackage, package_id, principal)
    asset = db.get_one(MediaAsset, p.asset_id)
    return _save(db, principal, asset, body, p)


@router.post("/packages/{package_id}/choose")
def choose_package(package_id: uuid.UUID, principal: Writer, db: TenantDb) -> PackageOut:
    """Mark this package as the one to use; the others stay as alternatives."""
    p = get_owned(db, ContentPackage, package_id, principal)
    service.choose(db, p, principal.user_id)
    return _package_out(db, p, db.get_one(MediaAsset, p.asset_id).duration_seconds or 0)


@router.delete("/packages/{package_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_package(package_id: uuid.UUID, principal: Writer, db: TenantDb) -> None:
    service.remove(db, get_owned(db, ContentPackage, package_id, principal), principal.user_id)
