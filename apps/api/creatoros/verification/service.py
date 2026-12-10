"""Start verification runs and read their results."""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from creatoros.jobs import service as jobs
from creatoros.models import JobStatus, ProcessingJob
from creatoros.models.content import GeneratedContent, RunStatus
from creatoros.models.verification import VerificationRun

ACTIVE = (RunStatus.QUEUED, RunStatus.RUNNING)


class VerificationError(Exception):
    """A request that can't be met in the content's current state (HTTP 409)."""


def runs(db: Session, item: GeneratedContent) -> list[VerificationRun]:
    return list(
        db.scalars(
            select(VerificationRun)
            .where(VerificationRun.content_id == item.id)
            .order_by(VerificationRun.created_at.desc())
        )
    )


def start(db: Session, item: GeneratedContent, user_id: uuid.UUID) -> VerificationRun:
    if item.status != RunStatus.READY or not item.body:
        raise VerificationError("The draft isn't ready yet.")
    previous = runs(db, item)
    if previous and previous[0].status in ACTIVE and not _job_ended(db, previous[0]):
        raise VerificationError("This draft is already being verified.")
    run = VerificationRun(
        workspace_id=item.workspace_id,
        project_id=item.project_id,
        content_id=item.id,
        status=RunStatus.QUEUED,
        created_by=user_id,
    )
    db.add(run)
    db.commit()
    job = jobs.submit(
        db,
        workspace_id=item.workspace_id,
        kind="content.verify",
        input={"run_id": str(run.id)},
        created_by=user_id,
    )
    run.job_id = job.id
    db.commit()
    db.refresh(run)
    return run


def _job_ended(db: Session, run: VerificationRun) -> bool:
    job = db.get(ProcessingJob, run.job_id) if run.job_id else None
    return job is not None and job.status in (JobStatus.FAILED, JobStatus.CANCELLED)
