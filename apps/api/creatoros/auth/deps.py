import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from creatoros.auth import service, tokens
from creatoros.db.session import get_db, set_tenant
from creatoros.models import Role

_bearer = HTTPBearer(auto_error=False)

_UNAUTHORIZED = HTTPException(
    status.HTTP_401_UNAUTHORIZED, "Not authenticated", headers={"WWW-Authenticate": "Bearer"}
)


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    workspace_id: uuid.UUID
    role: Role


def get_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    db: Annotated[Session, Depends(get_db)],
) -> Principal:
    if credentials is None:
        raise _UNAUTHORIZED
    try:
        claims = tokens.decode_access_token(credentials.credentials)
    except tokens.InvalidTokenError:
        raise _UNAUTHORIZED from None
    # Re-check membership on every request so removals and deactivation take effect immediately.
    membership = service.get_membership(db, claims.user_id, claims.workspace_id)
    if membership is None:
        raise _UNAUTHORIZED
    return Principal(claims.user_id, claims.workspace_id, Role(membership.role))


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]


def get_tenant_db(
    principal: CurrentPrincipal, db: Annotated[Session, Depends(get_db)]
) -> Iterator[Session]:
    """Session whose queries on tenant tables are restricted to the caller's workspace by RLS."""
    set_tenant(db, principal.workspace_id)
    yield db


TenantDb = Annotated[Session, Depends(get_tenant_db)]


def require_role(*allowed: Role) -> Callable[[Principal], Principal]:
    def check(principal: CurrentPrincipal) -> Principal:
        if principal.role not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Insufficient role")
        return principal

    return check


WRITE_ROLES = (Role.OWNER, Role.EDITOR)
