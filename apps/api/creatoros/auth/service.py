"""Account, session and workspace-membership operations. HTTP-free; routers call these."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from creatoros import audit
from creatoros.auth import passwords, tokens
from creatoros.config import get_settings
from creatoros.db.base import uuid7
from creatoros.db.session import set_tenant
from creatoros.models import Membership, RefreshToken, Role, User, Workspace


class AuthError(Exception):
    """Authentication failed. Messages are generic on purpose."""


class EmailTakenError(Exception):
    pass


@dataclass(frozen=True)
class SessionTokens:
    access_token: str
    refresh_token: str
    workspace_id: uuid.UUID
    role: str


def normalize_email(email: str) -> str:
    return email.strip().lower()


def signup(
    db: Session, *, email: str, password: str, display_name: str, workspace_name: str
) -> tuple[User, Workspace]:
    email = normalize_email(email)
    if db.scalar(select(User.id).where(User.email == email)) is not None:
        raise EmailTakenError
    user = User(
        email=email, password_hash=passwords.hash_password(password), display_name=display_name
    )
    workspace = Workspace(name=workspace_name)
    db.add_all([user, workspace])
    try:
        db.flush()
    except IntegrityError:  # concurrent signup with the same email
        db.rollback()
        raise EmailTakenError from None
    db.add(Membership(workspace_id=workspace.id, user_id=user.id, role=Role.OWNER))
    set_tenant(db, workspace.id)
    audit.record(db, "auth.signup", workspace_id=workspace.id, actor_user_id=user.id)
    return user, workspace


def authenticate(db: Session, *, email: str, password: str, ip: str | None = None) -> User:
    email = normalize_email(email)
    user = db.scalar(select(User).where(User.email == email))
    ok = passwords.verify_password(user.password_hash if user else None, password)
    if not user or not ok or not user.is_active:
        audit.record(
            db,
            "auth.login_failed",
            actor_user_id=user.id if user else None,
            data={"email": email},
            ip=ip,
        )
        db.commit()
        raise AuthError("invalid credentials")
    if passwords.needs_rehash(user.password_hash):
        user.password_hash = passwords.hash_password(password)
    audit.record(db, "auth.login", actor_user_id=user.id, ip=ip)
    return user


def get_membership(db: Session, user_id: uuid.UUID, workspace_id: uuid.UUID) -> Membership | None:
    return db.scalar(
        select(Membership)
        .join(User, User.id == Membership.user_id)
        .where(
            Membership.user_id == user_id,
            Membership.workspace_id == workspace_id,
            User.is_active.is_(True),
        )
    )


def default_membership(db: Session, user_id: uuid.UUID) -> Membership:
    membership = db.scalar(
        select(Membership)
        .where(Membership.user_id == user_id)
        .order_by(Membership.created_at)
        .limit(1)
    )
    if membership is None:
        raise AuthError("user has no workspace")
    return membership


def issue_session(
    db: Session, membership: Membership, *, family_id: uuid.UUID | None = None
) -> SessionTokens:
    settings = get_settings()
    raw, token_hash = tokens.new_refresh_token()
    now = datetime.now(UTC)
    db.add(
        RefreshToken(
            user_id=membership.user_id,
            workspace_id=membership.workspace_id,
            family_id=family_id or uuid7(),
            token_hash=token_hash,
            created_at=now,
            expires_at=now + timedelta(seconds=settings.refresh_token_ttl_seconds),
        )
    )
    access = tokens.create_access_token(
        membership.user_id, membership.workspace_id, membership.role
    )
    return SessionTokens(access, raw, membership.workspace_id, membership.role)


def rotate_refresh(db: Session, raw: str) -> SessionTokens:
    """Exchange a refresh token for a new pair. Reusing a rotated token revokes the whole family."""
    now = datetime.now(UTC)
    stored = db.scalar(
        select(RefreshToken)
        .where(RefreshToken.token_hash == tokens.hash_refresh_token(raw))
        .with_for_update()
    )
    if stored is None:
        raise AuthError("invalid refresh token")
    if stored.revoked_at is not None:
        _revoke_family(db, stored.family_id, now)
        audit.record(db, "auth.refresh_reuse_detected", actor_user_id=stored.user_id)
        db.commit()
        raise AuthError("invalid refresh token")
    if stored.expires_at <= now:
        raise AuthError("invalid refresh token")
    membership = get_membership(db, stored.user_id, stored.workspace_id)
    if membership is None:
        _revoke_family(db, stored.family_id, now)
        db.commit()
        raise AuthError("invalid refresh token")
    stored.revoked_at = now
    return issue_session(db, membership, family_id=stored.family_id)


def revoke_refresh(db: Session, raw: str) -> None:
    stored = db.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == tokens.hash_refresh_token(raw))
    )
    if stored is not None:
        _revoke_family(db, stored.family_id, datetime.now(UTC))


def _revoke_family(db: Session, family_id: uuid.UUID, now: datetime) -> None:
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )


def create_workspace(db: Session, user_id: uuid.UUID, name: str) -> Workspace:
    workspace = Workspace(name=name)
    db.add(workspace)
    db.flush()
    db.add(Membership(workspace_id=workspace.id, user_id=user_id, role=Role.OWNER))
    set_tenant(db, workspace.id)
    audit.record(db, "workspace.created", workspace_id=workspace.id, actor_user_id=user_id)
    return workspace


def list_memberships(db: Session, user_id: uuid.UUID) -> list[tuple[Membership, Workspace]]:
    rows = db.execute(
        select(Membership, Workspace)
        .join(Workspace, Workspace.id == Membership.workspace_id)
        .where(Membership.user_id == user_id)
        .order_by(Membership.created_at)
    )
    return [(m, w) for m, w in rows]


class MemberError(Exception):
    pass


def list_members(db: Session, workspace_id: uuid.UUID) -> list[tuple[Membership, User]]:
    return list(
        db.execute(
            select(Membership, User)
            .join(User, User.id == Membership.user_id)
            .where(Membership.workspace_id == workspace_id)
            .order_by(Membership.created_at)
        ).tuples()
    )


def add_member(db: Session, workspace_id: uuid.UUID, email: str, role: Role) -> Membership:
    """Add an existing account to a workspace. The person signs up first; nothing is sent."""
    user = db.scalar(select(User).where(User.email == normalize_email(email)))
    if user is None or not user.is_active:
        raise MemberError("No active account has that email. Ask them to sign up first.")
    if get_membership(db, user.id, workspace_id) is not None:
        raise MemberError("They are already a member of this workspace.")
    membership = Membership(workspace_id=workspace_id, user_id=user.id, role=role)
    db.add(membership)
    db.flush()
    return membership


def change_member(
    db: Session, workspace_id: uuid.UUID, user_id: uuid.UUID, role: Role | None
) -> Membership | None:
    """Set a member's role, or remove them (None). A workspace always keeps an owner."""
    membership = get_membership(db, user_id, workspace_id)
    if membership is None:
        raise MemberError("Not a member of this workspace.")
    if membership.role == Role.OWNER and role != Role.OWNER:
        owners = db.scalar(
            select(func.count(Membership.id)).where(
                Membership.workspace_id == workspace_id, Membership.role == Role.OWNER
            )
        )
        if (owners or 0) <= 1:
            raise MemberError("A workspace needs at least one owner.")
    if role is None:
        db.delete(membership)
        db.flush()
        return None
    membership.role = role
    db.flush()
    return membership
