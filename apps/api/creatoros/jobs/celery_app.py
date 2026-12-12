import uuid

from celery import Celery

from creatoros.config import get_settings
from creatoros.jobs.registry import QUEUES
from creatoros.logs import quiet_http_clients

quiet_http_clients()

settings = get_settings()

celery_app = Celery("creatoros", broker=settings.redis_url)
celery_app.conf.update(
    # The database is the source of truth: messages are acked on receipt and a lost message or
    # dead worker is recovered by the maintenance task, not by broker redelivery.
    task_acks_late=False,
    worker_prefetch_multiplier=1,
    task_ignore_result=True,
    task_default_queue="system",
    task_create_missing_queues=True,
    broker_connection_retry_on_startup=True,
    task_always_eager=settings.celery_eager,
    task_eager_propagates=True,
    worker_hijack_root_logger=False,
    beat_schedule={
        "job-maintenance": {
            "task": "creatoros.maintenance",
            "schedule": settings.job_maintenance_interval_seconds,
            "options": {"queue": "system", "expires": settings.job_maintenance_interval_seconds},
        },
        "youtube-sync": {
            "task": "creatoros.youtube_sync",
            "schedule": 3600.0,
            "options": {"queue": "system", "expires": 3600},
        },
    },
)
assert set(QUEUES) >= {"system"}


@celery_app.task(name="creatoros.run_job")
def run_job(job_id: str, workspace_id: str) -> str:
    from creatoros.jobs.runner import execute_job

    return execute_job(uuid.UUID(job_id), uuid.UUID(workspace_id))


@celery_app.task(name="creatoros.maintenance")
def maintenance() -> dict[str, int]:
    from creatoros.jobs.maintenance import run_maintenance

    return run_maintenance()


@celery_app.task(name="creatoros.youtube_sync")
def youtube_sync() -> int:
    from creatoros.youtube.service import start_due_syncs

    return start_due_syncs()
