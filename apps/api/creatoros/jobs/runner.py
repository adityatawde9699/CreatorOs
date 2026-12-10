"""Executes one job attempt. Safe under duplicate delivery: only one worker can claim a job."""

import logging
import random
import resource
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import botocore.exceptions
import redis.exceptions
import sqlalchemy.exc
from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import update

from creatoros.config import get_settings
from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.jobs.context import JobContext
from creatoros.jobs.errors import JobCancelledError, JobError, RetryableJobError
from creatoros.jobs.heartbeat import Heartbeat
from creatoros.jobs.registry import get_kind
from creatoros.models import JobStatus, ProcessingJob

log = logging.getLogger(__name__)

TRANSIENT_ERRORS: tuple[type[BaseException], ...] = (
    RetryableJobError,
    ConnectionError,
    TimeoutError,
    sqlalchemy.exc.OperationalError,
    botocore.exceptions.EndpointConnectionError,
    botocore.exceptions.ConnectionClosedError,
    botocore.exceptions.ReadTimeoutError,
    redis.exceptions.ConnectionError,
)


def backoff_seconds(retry_count: int) -> float:
    s = get_settings()
    delay = min(s.job_retry_max_seconds, s.job_retry_base_seconds * (2**retry_count))
    return float(delay * random.uniform(0.8, 1.2))  # noqa: S311 - jitter, not crypto


def execute_job(job_id: uuid.UUID, workspace_id: uuid.UUID) -> str:
    """Run one attempt. Returns the resulting status, or 'skipped' if the job wasn't claimable."""
    settings = get_settings()
    with get_sessionmaker()() as db:
        set_tenant(db, workspace_id)
        now = datetime.now(UTC)
        claimed = db.execute(
            update(ProcessingJob)
            .where(
                ProcessingJob.id == job_id,
                ProcessingJob.status == JobStatus.QUEUED,
                ProcessingJob.cancel_requested.is_(False),
                (ProcessingJob.next_attempt_at.is_(None)) | (ProcessingJob.next_attempt_at <= now),
            )
            .values(
                status=JobStatus.RUNNING,
                started_at=now,
                heartbeat_at=now,
                step=None,
                progress=0.0,
                error=None,
            )
            .returning(ProcessingJob.kind, ProcessingJob.input)
        ).one_or_none()
        db.commit()
        if claimed is None:
            return "skipped"  # duplicate delivery, not yet due, cancelled, or not in this workspace
        kind_name, job_input = claimed

        ctx = JobContext(db, job_id, workspace_id)
        heartbeat = Heartbeat(
            job_id, workspace_id, settings.job_heartbeat_seconds, ctx.cancel_event
        )
        heartbeat.start()
        started = time.monotonic()
        cpu_before = resource.getrusage(resource.RUSAGE_SELF)
        try:
            output = get_kind(kind_name).handler(ctx, job_input)
            db.commit()
            outcome: dict[str, Any] = {"status": JobStatus.SUCCEEDED, "output": output}
        except JobCancelledError:
            db.rollback()
            outcome = {"status": JobStatus.CANCELLED}
        except SoftTimeLimitExceeded:
            db.rollback()
            if get_kind(kind_name).resumable:
                # Progress is committed; the next attempt continues where this one stopped.
                outcome = {"retry": True, "error": {"type": "Timeout", "retryable": True}}
            else:
                outcome = _failed("Timeout", "The job exceeded its time limit.")
        except JobError as exc:
            db.rollback()
            outcome = _failed(type(exc).__name__, str(exc))
        except TRANSIENT_ERRORS as exc:
            db.rollback()
            log.warning("job %s transient failure", job_id, exc_info=True)
            outcome = {"retry": True, "error": {"type": type(exc).__name__, "retryable": True}}
        except Exception as exc:  # recorded, never silently dropped
            db.rollback()
            log.exception("job %s failed unexpectedly", job_id)
            outcome = _failed(
                type(exc).__name__, "Unexpected error. Details are in the server logs."
            )
        finally:
            heartbeat.stop()

    cpu_after = resource.getrusage(resource.RUSAGE_SELF)
    usage = {
        "wall_seconds": round(time.monotonic() - started, 3),
        "cpu_seconds": round(
            (cpu_after.ru_utime + cpu_after.ru_stime) - (cpu_before.ru_utime + cpu_before.ru_stime),
            3,
        ),
        "max_rss_kb": cpu_after.ru_maxrss,
    }
    return _finish(job_id, workspace_id, outcome, usage)


def _failed(error_type: str, message: str) -> dict[str, Any]:
    return {"status": JobStatus.FAILED, "error": {"type": error_type, "message": message}}


def _finish(
    job_id: uuid.UUID, workspace_id: uuid.UUID, outcome: dict[str, Any], usage: dict[str, Any]
) -> str:
    now = datetime.now(UTC)
    with get_sessionmaker()() as db:
        set_tenant(db, workspace_id)
        job = db.get(ProcessingJob, job_id, with_for_update=True)
        assert job is not None
        job.resource_usage = usage
        job.heartbeat_at = now
        if job.cancel_requested and outcome.get("status") != JobStatus.SUCCEEDED:
            job.status = JobStatus.CANCELLED
            job.finished_at = now
        elif outcome.get("retry"):
            if job.retry_count < job.max_retries:
                job.status = JobStatus.QUEUED
                job.next_attempt_at = now + timedelta(seconds=backoff_seconds(job.retry_count))
                job.retry_count += 1
                job.dispatched_at = None  # maintenance dispatches it when due
                job.error = outcome["error"]
            else:
                job.status = JobStatus.FAILED
                job.error = {**outcome["error"], "message": "Failed after retries."}
                job.finished_at = now
        else:
            job.status = outcome["status"]
            job.output = outcome.get("output")
            job.error = outcome.get("error")
            job.finished_at = now
            if job.status == JobStatus.SUCCEEDED:
                job.progress = 1.0
        status = job.status
        db.commit()
    return status
