import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import or_, select

from creatoros import audit
from creatoros.api.common import get_owned
from creatoros.auth.deps import WRITE_ROLES, CurrentPrincipal, Principal, TenantDb, require_role
from creatoros.models import ContentPackage, MediaAsset, Publication, PubState
from creatoros.publishing import workflow

router = APIRouter(tags=["publishing"])
Writer = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]


class _Out(BaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class PublicationOut(_Out):
    id: uuid.UUID
    asset_id: uuid.UUID
    media_title: str
    package_id: uuid.UUID
    package_name: str
    title: str
    state: PubState
    next: list[PubState]  # transitions allowed from here
    platform_steps: list[PubState]  # steps that need the YouTube connection
    planned_at: datetime | None
    checks: list[dict[str, Any]]
    approved_at: datetime | None
    error: str | None
    updated_at: datetime


class PublicationList(_Out):
    publications: list[PublicationOut]
    youtube_connected: bool


class TransitionIn(BaseModel):
    to: PubState


class PlanIn(BaseModel):
    planned_at: datetime | None


def _out(db: TenantDb, pub: Publication) -> PublicationOut:
    p = db.get_one(ContentPackage, pub.package_id)
    asset = db.get_one(MediaAsset, pub.asset_id)
    return PublicationOut(
        id=pub.id,
        asset_id=pub.asset_id,
        media_title=asset.title,
        package_id=p.id,
        package_name=p.name,
        title=p.title,
        state=PubState(pub.state),
        next=[PubState(s) for s in workflow.NEXT.get(pub.state, ())],
        platform_steps=[PubState(s) for s in workflow.PLATFORM],
        planned_at=pub.planned_at,
        checks=pub.checks,
        approved_at=pub.approved_at,
        error=pub.error,
        updated_at=pub.updated_at,
    )


@router.post("/packages/{package_id}/publication", status_code=status.HTTP_201_CREATED)
def start_publication(package_id: uuid.UUID, principal: Writer, db: TenantDb) -> PublicationOut:
    """Put a package into the approval workflow (one publication per package)."""
    p = get_owned(db, ContentPackage, package_id, principal)
    existing = db.scalar(select(Publication).where(Publication.package_id == p.id))
    if existing is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This package is already in the workflow.")
    pub = Publication(
        workspace_id=p.workspace_id,
        asset_id=p.asset_id,
        package_id=p.id,
        created_by=principal.user_id,
        state=PubState.GENERATED,
    )
    db.add(pub)
    db.flush()
    audit.record(
        db,
        "publication.created",
        workspace_id=p.workspace_id,
        actor_user_id=principal.user_id,
        target_type="publication",
        target_id=pub.id,
    )
    db.commit()
    return _out(db, pub)


@router.get("/publications")
def list_publications(
    principal: CurrentPrincipal,
    db: TenantDb,
    month: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}$")] = None,
) -> PublicationList:
    """Everything in the workflow; with `month`, those planned in that month plus unplanned."""
    q = select(Publication).order_by(Publication.planned_at.nulls_last(), Publication.created_at)
    if month:
        y, m = map(int, month.split("-"))
        start = datetime(y, m, 1, tzinfo=UTC)
        end = (start + timedelta(days=32)).replace(day=1)
        q = q.where(
            or_(
                Publication.planned_at.is_(None),
                (Publication.planned_at >= start) & (Publication.planned_at < end),
            )
        )
    pubs = [workflow.refresh(db, p) for p in db.scalars(q)]
    return PublicationList(publications=[_out(db, p) for p in pubs], youtube_connected=False)


@router.get("/publications/{publication_id}")
def get_publication(
    publication_id: uuid.UUID, principal: CurrentPrincipal, db: TenantDb
) -> PublicationOut:
    pub = get_owned(db, Publication, publication_id, principal)
    return _out(db, workflow.refresh(db, pub))


@router.post("/publications/{publication_id}/transition")
def transition(
    publication_id: uuid.UUID, body: TransitionIn, principal: Writer, db: TenantDb
) -> PublicationOut:
    """Move one step. Verification runs the checks; approval records who approved and when;
    upload and publish steps refuse until YouTube is connected."""
    pub = get_owned(db, Publication, publication_id, principal)
    try:
        workflow.transition(db, pub, body.to, principal.user_id)
    except workflow.WorkflowError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return _out(db, pub)


@router.put("/publications/{publication_id}")
def plan_publication(
    publication_id: uuid.UUID, body: PlanIn, principal: Writer, db: TenantDb
) -> PublicationOut:
    """Set or clear the date the creator plans to publish (a plan, not a platform schedule)."""
    pub = get_owned(db, Publication, publication_id, principal)
    if body.planned_at is not None:
        when = body.planned_at if body.planned_at.tzinfo else body.planned_at.replace(tzinfo=UTC)
        if when < datetime.now(UTC) - timedelta(minutes=5):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Plan a date in the future.")
        pub.planned_at = when
    else:
        pub.planned_at = None
    audit.record(
        db,
        "publication.planned",
        workspace_id=pub.workspace_id,
        actor_user_id=principal.user_id,
        target_type="publication",
        target_id=pub.id,
        data={"planned_at": pub.planned_at.isoformat() if pub.planned_at else None},
    )
    db.commit()
    return _out(db, pub)


@router.delete("/publications/{publication_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_publication(publication_id: uuid.UUID, principal: Writer, db: TenantDb) -> None:
    pub = get_owned(db, Publication, publication_id, principal)
    if pub.state in workflow.PLATFORM:
        raise HTTPException(status.HTTP_409_CONFLICT, "It's on the platform; remove it there.")
    audit.record(
        db,
        "publication.removed",
        workspace_id=pub.workspace_id,
        actor_user_id=principal.user_id,
        target_type="publication",
        target_id=pub.id,
    )
    db.delete(pub)
    db.commit()
