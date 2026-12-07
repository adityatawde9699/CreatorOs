import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from creatoros.jobs.dispatch import dispatch
from creatoros.jobs.registry import get_kind
from creatoros.models import JobStatus, ProcessingJob

TERMINAL = (JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED)


class JobStateError(Exception):
    pass


def submit(
    db: Session,
    *,
    workspace_id: uuid.UUID,
    kind: str,
    input: dict[str, Any],
    created_by: uuid.UUID | None = None,
    idempotency_key: str | None = None,
    parent_job_id: uuid.UUID | None = None,
) -> ProcessingJob:
    """Create (or return the existing idempotent) job and dispatch it.

    Commits the session: a worker must be able to see the row before the message arrives.
    """
    k = get_kind(kind)
    json.dumps(input)  # inputs are references and parameters, never file bytes
    if idempotency_key:
        existing = _by_key(db, workspace_id, idempotency_key)
        if existing is not None:
            return existing
    job = ProcessingJob(
        workspace_id=workspace_id,
        created_by=created_by,
        parent_job_id=parent_job_id,
        kind=kind,
        queue=k.queue,
        input=input,
        idempotency_key=idempotency_key,
        max_retries=k.max_retries,
        dispatched_at=datetime.now(UTC),
    )
    try:
        with db.begin_nested():
            db.add(job)
    except IntegrityError:
        existing = _by_key(db, workspace_id, idempotency_key or "")
        if existing is None:
            raise
        return existing
    db.commit()
    if not dispatch(job.id, workspace_id, kind):
        db.execute(
            update(ProcessingJob).where(ProcessingJob.id == job.id).values(dispatched_at=None)
        )
        db.commit()
    db.refresh(job)
    return job


def _by_key(db: Session, workspace_id: uuid.UUID, key: str) -> ProcessingJob | None:
    return db.scalar(
        select(ProcessingJob).where(
            ProcessingJob.workspace_id == workspace_id, ProcessingJob.idempotency_key == key
        )
    )


def cancel(db: Session, job: ProcessingJob) -> ProcessingJob:
    if job.status in TERMINAL:
        raise JobStateError(f"Job is already {job.status}")
    if job.status == JobStatus.QUEUED:
        job.status = JobStatus.CANCELLED
        job.finished_at = datetime.now(UTC)
    job.cancel_requested = True  # a running handler stops at its next checkpoint
    db.commit()
    return job


def retry(db: Session, job: ProcessingJob) -> ProcessingJob:
    if job.status not in (JobStatus.FAILED, JobStatus.CANCELLED):
        raise JobStateError("Only failed or cancelled jobs can be retried")
    job.status = JobStatus.QUEUED
    job.retry_count = 0
    job.error = None
    job.output = None
    job.progress = 0.0
    job.step = None
    job.cancel_requested = False
    job.finished_at = None
    job.next_attempt_at = None
    job.dispatched_at = datetime.now(UTC)
    db.commit()
    if not dispatch(job.id, job.workspace_id, job.kind):
        job.dispatched_at = None
        db.commit()
    db.refresh(job)
    return job
