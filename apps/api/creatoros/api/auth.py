from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from creatoros import ratelimit
from creatoros.api.schemas import (
    LoginRequest,
    MeResponse,
    SignupRequest,
    SwitchWorkspaceRequest,
    TokenResponse,
    UserOut,
    WorkspaceOut,
)
from creatoros.auth import service
from creatoros.auth.deps import CurrentPrincipal
from creatoros.config import get_settings
from creatoros.db.session import get_db
from creatoros.models import User

router = APIRouter(prefix="/auth", tags=["auth"])
me_router = APIRouter(tags=["auth"])

REFRESH_COOKIE = "creatoros_refresh"
Db = Annotated[Session, Depends(get_db)]
RefreshCookie = Annotated[str | None, Cookie(alias=REFRESH_COOKIE)]

_INVALID = HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid credentials")


def _respond(response: Response, session_tokens: service.SessionTokens) -> TokenResponse:
    settings = get_settings()
    response.set_cookie(
        REFRESH_COOKIE,
        session_tokens.refresh_token,
        max_age=settings.refresh_token_ttl_seconds,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        path="/auth",
    )
    response.headers["Cache-Control"] = "no-store"
    return TokenResponse(
        access_token=session_tokens.access_token,
        expires_in=settings.access_token_ttl_seconds,
        workspace_id=session_tokens.workspace_id,
        role=session_tokens.role,
    )


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.post("/signup", status_code=status.HTTP_201_CREATED)
def signup(body: SignupRequest, response: Response, db: Db) -> TokenResponse:
    try:
        user, workspace = service.signup(
            db,
            email=body.email,
            password=body.password,
            display_name=body.display_name,
            workspace_name=body.workspace_name,
        )
    except service.EmailTakenError:
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email exists") from None
    membership = service.get_membership(db, user.id, workspace.id)
    assert membership is not None
    tokens = service.issue_session(db, membership)
    db.commit()
    return _respond(response, tokens)


@router.post("/login")
def login(body: LoginRequest, request: Request, response: Response, db: Db) -> TokenResponse:
    if not ratelimit.login_allowed(body.email, _client_ip(request)):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "Too many login attempts. Try again later."
        )
    try:
        user = service.authenticate(
            db, email=body.email, password=body.password, ip=_client_ip(request)
        )
        tokens = service.issue_session(db, service.default_membership(db, user.id))
    except service.AuthError:
        raise _INVALID from None
    db.commit()
    return _respond(response, tokens)


@router.post("/refresh")
def refresh(response: Response, db: Db, refresh_token: RefreshCookie = None) -> TokenResponse:
    if not refresh_token:
        raise _INVALID
    try:
        tokens = service.rotate_refresh(db, refresh_token)
    except service.AuthError:
        response.delete_cookie(REFRESH_COOKIE, path="/auth")
        raise _INVALID from None
    db.commit()
    return _respond(response, tokens)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response, db: Db, refresh_token: RefreshCookie = None) -> None:
    if refresh_token:
        service.revoke_refresh(db, refresh_token)
        db.commit()
    response.delete_cookie(REFRESH_COOKIE, path="/auth")


@router.post("/switch-workspace")
def switch_workspace(
    body: SwitchWorkspaceRequest, principal: CurrentPrincipal, response: Response, db: Db
) -> TokenResponse:
    membership = service.get_membership(db, principal.user_id, body.workspace_id)
    if membership is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workspace not found")
    tokens = service.issue_session(db, membership)
    db.commit()
    return _respond(response, tokens)


@me_router.get("/me")
def me(principal: CurrentPrincipal, db: Db) -> MeResponse:
    user = db.get(User, principal.user_id)
    assert user is not None  # get_principal verified the active membership
    return MeResponse(
        user=UserOut.model_validate(user),
        current_workspace_id=principal.workspace_id,
        workspaces=[
            WorkspaceOut(id=w.id, name=w.name, role=m.role)
            for m, w in service.list_memberships(db, principal.user_id)
        ],
    )
