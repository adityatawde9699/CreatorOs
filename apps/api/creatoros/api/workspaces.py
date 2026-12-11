import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr
from sqlalchemy.orm import Session

from creatoros import audit
from creatoros.api.schemas import WorkspaceCreate, WorkspaceOut, WorkspaceUpdate
from creatoros.auth import service
from creatoros.auth.deps import CurrentPrincipal, Principal, require_role
from creatoros.db.session import get_db, set_tenant
from creatoros.models import Membership, Role, User, Workspace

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


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    display_name: str
    role: str
    added_at: datetime


class MemberIn(BaseModel):
    email: EmailStr
    role: Literal["editor", "viewer"] = "editor"


class MemberUpdate(BaseModel):
    role: Literal["owner", "editor", "viewer"]


def _member_out(m: Membership, u: User) -> MemberOut:
    return MemberOut(
        user_id=u.id, email=u.email, display_name=u.display_name, role=m.role, added_at=m.created_at
    )


def _own(workspace_id: uuid.UUID, principal: Principal) -> None:
    # Roles are checked for the token's workspace; the target must be that same workspace.
    if workspace_id != principal.workspace_id:
        raise _NOT_FOUND


@router.get("/{workspace_id}/members")
def list_members(workspace_id: uuid.UUID, principal: CurrentPrincipal, db: Db) -> list[MemberOut]:
    """Everyone in the workspace, for any of its members."""
    _own(workspace_id, principal)
    return [_member_out(m, u) for m, u in service.list_members(db, workspace_id)]


@router.post("/{workspace_id}/members", status_code=status.HTTP_201_CREATED)
def add_member(
    workspace_id: uuid.UUID,
    body: MemberIn,
    principal: Annotated[Principal, Depends(require_role(Role.OWNER))],
    db: Db,
) -> MemberOut:
    """Add someone who already has an account, by email. No message is sent to them."""
    _own(workspace_id, principal)
    try:
        membership = service.add_member(db, workspace_id, body.email, Role(body.role))
    except service.MemberError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    set_tenant(db, workspace_id)
    audit.record(
        db,
        "workspace.member_added",
        workspace_id=workspace_id,
        actor_user_id=principal.user_id,
        target_type="user_account",
        target_id=membership.user_id,
        data={"role": body.role},
    )
    db.commit()
    user = db.get(User, membership.user_id)
    assert user is not None
    return _member_out(membership, user)


@router.patch("/{workspace_id}/members/{user_id}")
def change_member_role(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    body: MemberUpdate,
    principal: Annotated[Principal, Depends(require_role(Role.OWNER))],
    db: Db,
) -> MemberOut:
    _own(workspace_id, principal)
    try:
        membership = service.change_member(db, workspace_id, user_id, Role(body.role))
    except service.MemberError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    assert membership is not None
    set_tenant(db, workspace_id)
    audit.record(
        db,
        "workspace.member_role_changed",
        workspace_id=workspace_id,
        actor_user_id=principal.user_id,
        target_type="user_account",
        target_id=user_id,
        data={"role": body.role},
    )
    db.commit()
    user = db.get(User, user_id)
    assert user is not None
    return _member_out(membership, user)


@router.delete("/{workspace_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    principal: Annotated[Principal, Depends(require_role(Role.OWNER))],
    db: Db,
) -> None:
    """Remove a member; it takes effect on their next request."""
    _own(workspace_id, principal)
    try:
        service.change_member(db, workspace_id, user_id, None)
    except service.MemberError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    set_tenant(db, workspace_id)
    audit.record(
        db,
        "workspace.member_removed",
        workspace_id=workspace_id,
        actor_user_id=principal.user_id,
        target_type="user_account",
        target_id=user_id,
    )
    db.commit()
