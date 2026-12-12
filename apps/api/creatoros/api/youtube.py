import logging
import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Cookie, Depends, HTTPException, Query, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select

from creatoros.auth.deps import CurrentPrincipal, Principal, TenantDb, require_role
from creatoros.config import get_settings
from creatoros.jobs import messages as job_messages
from creatoros.models import Channel, JobStatus, ProcessingJob, Role, Video
from creatoros.youtube import oauth, service

router = APIRouter(tags=["youtube"])
Owner = Annotated[Principal, Depends(require_role(Role.OWNER))]
COOKIE = "creatoros_youtube_oauth"
log = logging.getLogger(__name__)


class _Out(BaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class ConnectionOut(_Out):
    configured: bool  # the operator has set a Google OAuth client
    status: Literal["none", "active", "reconnect"]
    channel_title: str | None
    connected_at: datetime | None
    last_synced_at: datetime | None
    videos: int  # public videos read from YouTube
    sync_job_id: uuid.UUID | None  # a running sync
    sync_error: str | None  # why the last sync failed


class StartOut(_Out):
    url: str


class DisconnectOut(_Out):
    revoked_at_google: bool


@router.get("/channel/connection")
def get_connection(principal: CurrentPrincipal, db: TenantDb) -> ConnectionOut:
    conn = service.connection(db, principal.workspace_id)
    if conn is None:
        return ConnectionOut(
            configured=oauth.configured(),
            status="none",
            channel_title=None,
            connected_at=None,
            last_synced_at=None,
            videos=0,
            sync_job_id=None,
            sync_error=None,
        )
    running = service.running_sync(db, conn)
    last = db.get(ProcessingJob, conn.sync_job_id) if conn.sync_job_id else None
    failed = last if last and last.status == JobStatus.FAILED else None
    return ConnectionOut(
        configured=oauth.configured(),
        status=conn.status,  # type: ignore[arg-type]
        channel_title=db.get_one(Channel, conn.channel_id).title,
        connected_at=conn.connected_at,
        last_synced_at=conn.last_synced_at,
        videos=db.scalar(
            select(func.count())
            .select_from(Video)
            .where(Video.channel_id == conn.channel_id, Video.api_synced_through.is_not(None))
        )
        or 0,
        sync_job_id=running.id if running else None,
        sync_error=job_messages.error_message(failed, "The last sync failed.") if failed else None,
    )


@router.post("/channel/connection/start")
def start_connection(principal: Owner, response: Response) -> StartOut:
    """Begin connecting (owners only): returns Google's consent page and ties the flow to this
    browser with an HttpOnly cookie."""
    if not oauth.configured():
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This server has no Google OAuth client set up."
        )
    url, browser = oauth.start(principal.workspace_id, principal.user_id)
    response.set_cookie(
        COOKIE,
        browser,
        max_age=oauth.STATE_SECONDS,
        httponly=True,
        secure=get_settings().cookie_secure,
        samesite="lax",
        path="/youtube/oauth",
    )
    response.headers["Cache-Control"] = "no-store"
    return StartOut(url=url)


@router.get("/youtube/oauth/callback", include_in_schema=False)
def oauth_callback(
    state: Annotated[str, Query(max_length=200)] = "",
    code: Annotated[str, Query(max_length=2000)] = "",
    error: Annotated[str, Query(max_length=200)] = "",
    browser: Annotated[str | None, Cookie(alias=COOKIE)] = None,
) -> RedirectResponse:
    """Where Google sends the browser back. Always returns to the Channel page with a fixed
    result word, never with anything Google or the caller supplied."""
    result = "connected"
    try:
        if error or not code:
            if state:
                oauth.take_state(state, browser)
            result = "denied" if error == "access_denied" else "refused"
        else:
            service.complete(state, code, browser)
    except oauth.OAuthError as exc:
        result = exc.code
    out = RedirectResponse(
        f"{get_settings().web_origin}/channel?youtube={result}", status.HTTP_303_SEE_OTHER
    )
    out.delete_cookie(COOKIE, path="/youtube/oauth")
    out.headers["Cache-Control"] = "no-store"
    out.headers["Referrer-Policy"] = "no-referrer"
    return out


@router.post("/channel/connection/sync", status_code=status.HTTP_202_ACCEPTED)
def sync_now(principal: Owner, db: TenantDb) -> ConnectionOut:
    conn = service.connection(db, principal.workspace_id)
    if conn is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "YouTube isn't connected.")
    try:
        service.start_sync(db, conn, principal.user_id)
    except service.ConnectionProblem as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return get_connection(principal, db)


@router.delete("/channel/connection")
def disconnect(principal: Owner, db: TenantDb) -> DisconnectOut:
    """Revoke access at Google and delete the tokens and all data read from YouTube's API."""
    conn = service.connection(db, principal.workspace_id)
    if conn is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "YouTube isn't connected.")
    return DisconnectOut(revoked_at_google=service.disconnect(db, conn, principal.user_id))
