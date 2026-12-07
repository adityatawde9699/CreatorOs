import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from creatoros import audit
from creatoros.api.schemas import WorkspaceCreate, WorkspaceOut, WorkspaceUpdate
from creatoros.auth import service
from creatoros.auth.deps import CurrentPrincipal, Principal, require_role
from creatoros.db.session import get_db, set_tenant
from creatoros.models import Role, Workspace

router = APIRouter(prefix="/workspaces", tags=["workspaces"])
Db = Annotated[Session, Depends(get_db)]
_NOT_FOUND = HTTPException(status.HTTP_404_NOT_FOUND, "Workspace not found")


@router.get("")
def list_workspaces(principal: CurrentPrincipal, db: Db) -> list[WorkspaceOut]:
    return [
        WorkspaceOut(id=w.id, name=w.name, role=m.role)
        for m, w in service.list_memberships(db, principal.user_id)
    ]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_workspace(body: WorkspaceCreate, principal: CurrentPrincipal, db: Db) -> WorkspaceOut:
    workspace = service.create_workspace(db, principal.user_id, body.name)
    db.commit()
    return WorkspaceOut(id=workspace.id, name=workspace.name, role=Role.OWNER)


@router.get("/{workspace_id}")
def get_workspace(workspace_id: uuid.UUID, principal: CurrentPrincipal, db: Db) -> WorkspaceOut:
    membership = service.get_membership(db, principal.user_id, workspace_id)
    workspace = db.get(Workspace, workspace_id) if membership else None
    if membership is None or workspace is None:
        raise _NOT_FOUND  # same response whether it doesn't exist or isn't yours
    return WorkspaceOut(id=workspace.id, name=workspace.name, role=membership.role)


@router.patch("/{workspace_id}")
def rename_workspace(
    workspace_id: uuid.UUID,
    body: WorkspaceUpdate,
    principal: Annotated[Principal, Depends(require_role(Role.OWNER))],
    db: Db,
) -> WorkspaceOut:
    # Owner role is checked for the token's workspace; the target must be that same workspace.
    if workspace_id != principal.workspace_id:
        raise _NOT_FOUND
    workspace = db.get(Workspace, workspace_id)
    if workspace is None:
        raise _NOT_FOUND
    workspace.name = body.name
    set_tenant(db, workspace_id)
    audit.record(
        db, "workspace.renamed", workspace_id=workspace_id, actor_user_id=principal.user_id
    )
    db.commit()
    return WorkspaceOut(id=workspace.id, name=workspace.name, role=Role.OWNER)
