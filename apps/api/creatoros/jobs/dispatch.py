import logging
import uuid

from creatoros.jobs.registry import get_kind

log = logging.getLogger(__name__)


def dispatch(job_id: uuid.UUID, workspace_id: uuid.UUID, kind: str) -> bool:
    """Send a wake-up to the job's queue. False if the broker is unreachable (retried later)."""
    from creatoros.jobs.celery_app import run_job

    k = get_kind(kind)
    try:
        run_job.apply_async(
            args=[str(job_id), str(workspace_id)],
            queue=k.queue,
            soft_time_limit=k.soft_time_limit_seconds,
            time_limit=k.soft_time_limit_seconds + 30,
        )
    except Exception:  # job stays queued; maintenance re-dispatches it
        log.warning("dispatch failed for job %s", job_id, exc_info=True)
        return False
    return True
