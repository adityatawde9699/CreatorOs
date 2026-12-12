import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy import select

from creatoros.api.common import get_owned
from creatoros.auth.deps import WRITE_ROLES, CurrentPrincipal, Principal, TenantDb, require_role
from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.jobs import messages as job_messages
from creatoros.jobs import service
from creatoros.models import JobStatus, ProcessingJob

router = APIRouter(prefix="/jobs", tags=["jobs"])
Writer = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]

SSE_POLL_SECONDS = 1.0
SSE_MAX_SECONDS = 600  # clients reconnect after this


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    kind: str
    queue: str
    status: str
    step: str | None
    progress: float
    output: dict[str, Any] | None
    error: dict[str, Any] | None
    retry_count: int
    max_retries: int
    cancel_requested: bool
    parent_job_id: uuid.UUID | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    next_attempt_at: datetime | None
    resource_usage: dict[str, Any] | None

    @field_validator("error")
    @classmethod
    def _current_wording(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        return job_messages.error_payload(v)


@router.get("")
def list_jobs(
    principal: CurrentPrincipal,
    db: TenantDb,
    job_status: Annotated[JobStatus | None, Query(alias="status")] = None,
    kind: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[JobOut]:
    q = select(ProcessingJob).where(ProcessingJob.workspace_id == principal.workspace_id)
    if job_status:
        q = q.where(ProcessingJob.status == job_status)
    if kind:
        q = q.where(ProcessingJob.kind == kind)
    rows = db.scalars(q.order_by(ProcessingJob.created_at.desc()).limit(limit))
    return [JobOut.model_validate(j) for j in rows]


@router.get("/{job_id}")
def get_job(job_id: uuid.UUID, principal: CurrentPrincipal, db: TenantDb) -> JobOut:
    return JobOut.model_validate(get_owned(db, ProcessingJob, job_id, principal))


@router.post("/{job_id}/cancel")
def cancel_job(job_id: uuid.UUID, principal: Writer, db: TenantDb) -> JobOut:
    job = get_owned(db, ProcessingJob, job_id, principal)
    try:
        return JobOut.model_validate(service.cancel(db, job))
    except service.JobStateError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None


@router.post("/{job_id}/retry")
def retry_job(job_id: uuid.UUID, principal: Writer, db: TenantDb) -> JobOut:
    job = get_owned(db, ProcessingJob, job_id, principal)
    try:
        return JobOut.model_validate(service.retry(db, job))
    except service.JobStateError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None


def _snapshot(job_id: uuid.UUID, workspace_id: uuid.UUID) -> JobOut | None:
    with get_sessionmaker()() as db:
        set_tenant(db, workspace_id)
        job = db.get(ProcessingJob, job_id)
        return JobOut.model_validate(job) if job else None


@router.get("/{job_id}/events")
async def job_events(
    job_id: uuid.UUID, principal: CurrentPrincipal, db: TenantDb
) -> StreamingResponse:
    """Server-sent events with the job's state; ends when the job reaches a terminal state."""
    get_owned(db, ProcessingJob, job_id, principal)
    db.close()  # don't hold a pooled connection for the stream's lifetime

    async def stream() -> AsyncIterator[str]:
        last = None
        loop = asyncio.get_running_loop()
        deadline = loop.time() + SSE_MAX_SECONDS
        while loop.time() < deadline:
            job = await asyncio.to_thread(_snapshot, job_id, principal.workspace_id)
            if job is None:
                yield "event: gone\ndata: {}\n\n"
                return
            payload = job.model_dump_json()
            if payload != last:
                yield f"event: job\ndata: {payload}\n\n"
                last = payload
            if job.status in service.TERMINAL:
                return
            await asyncio.sleep(SSE_POLL_SECONDS)
        yield f"event: timeout\ndata: {json.dumps({'reconnect': True})}\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
