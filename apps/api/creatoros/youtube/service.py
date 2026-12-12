"""A workspace's YouTube connection: finish the OAuth flow, hand out fresh access tokens,
start syncs, and disconnect."""

import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from creatoros import audit
from creatoros.ai.crypto import decrypt_secret, encrypt_secret
from creatoros.channels.importer import channel_for
from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.jobs import service as jobs
from creatoros.models import (
    Channel,
    ChannelConnection,
    ConnectionStatus,
    JobStatus,
    Membership,
    MetricSource,
    PerformanceSnapshot,
    ProcessingJob,
    Role,
    Video,
    Workspace,
)
from creatoros.youtube import oauth
from creatoros.youtube.client import YouTube, YouTubeBusyError, YouTubeError

log = logging.getLogger(__name__)
SYNC_EVERY = timedelta(hours=20)  # the scheduler looks hourly


class ConnectionProblem(ValueError):
    pass


def connection(db: Session, workspace_id: uuid.UUID) -> ChannelConnection | None:
    return db.scalar(
        select(ChannelConnection).where(ChannelConnection.workspace_id == workspace_id)
    )


def complete(state: str, code: str, browser: str | None) -> None:
    """Redeem the callback. Raises OAuthError with a short code for the web app."""
    pending = oauth.take_state(state, browser)
    with get_sessionmaker()() as db:
        set_tenant(db, pending.workspace_id)
        role = db.scalar(
            select(Membership.role).where(
                Membership.workspace_id == pending.workspace_id,
                Membership.user_id == pending.user_id,
            )
        )
        if role != Role.OWNER:
            raise oauth.OAuthError("not_owner")
        db.rollback()
        tokens = oauth.exchange(code, pending.verifier)
        assert tokens.refresh_token is not None
        try:
            info = YouTube(lambda _: tokens.access_token).channel()
        except YouTubeBusyError:
            oauth.revoke(tokens.refresh_token)
            raise oauth.GoogleUnavailableError from None
        except YouTubeError as exc:
            oauth.revoke(tokens.refresh_token)
            log.warning("YouTube channel lookup failed: %s", exc)
            code_ = "no_channel" if "no YouTube channel" in str(exc) else "api_refused"
            raise oauth.OAuthError(code_) from None
        ch = channel_for(db, pending.workspace_id)
        if ch.external_id not in (None, info.id):
            # Not revoked: revoking would also cut off this Google account's other grants.
            raise oauth.OAuthError("other_channel")
        now = datetime.now(UTC)
        ch.external_id, ch.title = info.id, info.title[:200]
        conn = connection(db, pending.workspace_id)
        if conn is None:
            conn = ChannelConnection(workspace_id=pending.workspace_id, channel_id=ch.id)
            db.add(conn)
        conn.connected_by, conn.connected_at = pending.user_id, now
        conn.status = ConnectionStatus.ACTIVE
        conn.encrypted_refresh_token = encrypt_secret(tokens.refresh_token)
        conn.encrypted_access_token = encrypt_secret(tokens.access_token)
        conn.access_expires_at = now + timedelta(seconds=tokens.expires_in)
        db.flush()
        audit.record(
            db,
            "channel.connected",
            workspace_id=pending.workspace_id,
            actor_user_id=pending.user_id,
            target_type="channel",
            target_id=ch.id,
            data={"youtube_channel": info.id},
        )
        db.commit()
        start_sync(db, conn, pending.user_id)


def access_token(db: Session, conn_id: uuid.UUID, force: bool = False) -> str:
    """A valid access token, refreshed under a row lock. A refused refresh token marks the
    connection as needing a reconnect; it is not retried."""
    conn = db.scalar(
        select(ChannelConnection)
        .where(ChannelConnection.id == conn_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if conn is None or conn.status != ConnectionStatus.ACTIVE:
        db.rollback()
        raise oauth.ReconnectNeededError
    now = datetime.now(UTC)
    fresh = conn.access_expires_at and conn.access_expires_at > now + timedelta(minutes=2)
    if fresh and conn.encrypted_access_token and not force:
        token = decrypt_secret(conn.encrypted_access_token)
        db.commit()
        return token
    try:
        t = oauth.refresh(decrypt_secret(conn.encrypted_refresh_token))
    except oauth.ReconnectNeededError:
        conn.status, conn.encrypted_access_token = ConnectionStatus.RECONNECT, None
        db.commit()
        raise
    except oauth.OAuthError:
        db.rollback()
        raise
    conn.encrypted_access_token = encrypt_secret(t.access_token)
    conn.access_expires_at = now + timedelta(seconds=t.expires_in)
    if t.refresh_token:
        conn.encrypted_refresh_token = encrypt_secret(t.refresh_token)
    db.commit()
    return t.access_token


def running_sync(db: Session, conn: ChannelConnection) -> ProcessingJob | None:
    job = db.get(ProcessingJob, conn.sync_job_id) if conn.sync_job_id else None
    return job if job and job.status in (JobStatus.QUEUED, JobStatus.RUNNING) else None


def start_sync(db: Session, conn: ChannelConnection, user_id: uuid.UUID | None) -> ProcessingJob:
    if conn.status != ConnectionStatus.ACTIVE:
        raise ConnectionProblem("Reconnect YouTube first.")
    if job := running_sync(db, conn):
        return job
    job = jobs.submit(
        db,
        workspace_id=conn.workspace_id,
        kind="channel.sync",
        input={"connection_id": str(conn.id)},
        created_by=user_id,
    )
    conn.sync_job_id = job.id
    db.commit()
    return job


def start_due_syncs() -> int:
    """Called by the scheduler: sync every active connection not synced recently."""
    started = 0
    with get_sessionmaker()() as db:
        workspaces = list(db.scalars(select(Workspace.id)))
    for ws in workspaces:
        with get_sessionmaker()() as db:
            set_tenant(db, ws)
            conn = connection(db, ws)
            if conn is None or conn.status != ConnectionStatus.ACTIVE or running_sync(db, conn):
                continue
            last = db.get(ProcessingJob, conn.sync_job_id) if conn.sync_job_id else None
            tried = max(
                filter(None, (conn.last_synced_at, last.created_at if last else None)), default=None
            )
            if tried is None or tried < datetime.now(UTC) - SYNC_EVERY:
                start_sync(db, conn, None)
                started += 1
    return started


def drop_api_values(db: Session, video_ids: list[uuid.UUID]) -> None:
    """Delete what YouTube's API gave us for these videos; videos that also have imported
    values stay, with only those."""
    if not video_ids:
        return
    db.execute(
        delete(PerformanceSnapshot).where(
            PerformanceSnapshot.video_id.in_(video_ids),
            PerformanceSnapshot.source == MetricSource.API,
        )
    )
    kept = select(PerformanceSnapshot.video_id)
    db.execute(delete(Video).where(Video.id.in_(video_ids), Video.id.not_in(kept)))


def disconnect(db: Session, conn: ChannelConnection, user_id: uuid.UUID) -> bool:
    """Revoke at Google, delete the tokens and everything read from the API. Returns whether
    Google confirmed the revocation; the local copy is deleted either way."""
    if job := running_sync(db, conn):
        jobs.cancel(db, job)
    revoked = oauth.revoke(decrypt_secret(conn.encrypted_refresh_token))
    db.refresh(conn, with_for_update=True)  # wait for a batch the sync is saving right now
    ch = db.get_one(Channel, conn.channel_id)
    ids = list(
        db.scalars(
            select(Video.id).where(Video.channel_id == ch.id, Video.api_synced_through.is_not(None))
        )
    )
    drop_api_values(db, ids)
    for v in db.scalars(select(Video).where(Video.channel_id == ch.id)):
        v.api_synced_through = None
    ch.external_id, ch.title = None, "YouTube channel"
    audit.record(
        db,
        "channel.disconnected",
        workspace_id=conn.workspace_id,
        actor_user_id=user_id,
        target_type="channel",
        target_id=ch.id,
        data={"revoked_at_google": revoked},
    )
    db.delete(conn)
    db.commit()
    return revoked
