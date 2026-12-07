import logging
import uuid
from collections import Counter

from sqlalchemy import text, update

from creatoros.config import get_settings
from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.jobs.dispatch import dispatch
from creatoros.models import ProcessingJob

log = logging.getLogger(__name__)


def run_maintenance(
    stale_seconds: float | None = None, redispatch_seconds: float | None = None, batch: int = 500
) -> dict[str, int]:
    """Recover jobs from dead workers and (re)dispatch queued jobs that are due.

    Uses a narrowly scoped SECURITY DEFINER function: the app role cannot read other
    workspaces' jobs, but this one function may update job scheduling state across workspaces.
    """
    s = get_settings()
    with get_sessionmaker()() as db:
        rows = db.execute(
            text(
                "select out_job_id, out_workspace_id, out_kind, out_action "
                "from creatoros_job_maintenance("
                "make_interval(secs => :stale), make_interval(secs => :redispatch), :batch)"
            ),
            {
                "stale": stale_seconds if stale_seconds is not None else s.job_stale_seconds,
                "redispatch": (
                    redispatch_seconds
                    if redispatch_seconds is not None
                    else s.job_redispatch_seconds
                ),
                "batch": batch,
            },
        ).all()
        db.commit()

    counts: Counter[str] = Counter()
    for job_id, workspace_id, kind, action in rows:
        counts[action] += 1
        if action == "dispatch" and not dispatch(job_id, workspace_id, kind):
            _clear_dispatch(job_id, workspace_id)
            counts["dispatch_failed"] += 1
    if rows:
        log.info("job maintenance: %s", dict(counts))
    return dict(counts)


def _clear_dispatch(job_id: uuid.UUID, workspace_id: uuid.UUID) -> None:
    with get_sessionmaker()() as db:
        set_tenant(db, workspace_id)
        db.execute(
            update(ProcessingJob).where(ProcessingJob.id == job_id).values(dispatched_at=None)
        )
        db.commit()
