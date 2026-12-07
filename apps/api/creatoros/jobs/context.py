import threading
import uuid
from datetime import UTC, datetime

from sqlalchemy import update
from sqlalchemy.orm import Session

from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.jobs.errors import JobCancelledError
from creatoros.models import ProcessingJob


class JobContext:
    """What a handler gets: a tenant-scoped session, progress reporting and cancellation checks."""

    def __init__(self, db: Session, job_id: uuid.UUID, workspace_id: uuid.UUID) -> None:
        self.db = db
        self.job_id = job_id
        self.workspace_id = workspace_id
        self.cancel_event = threading.Event()

    def progress(self, fraction: float, step: str | None = None) -> None:
        """Record progress (0..1) in its own transaction so it is visible immediately."""
        self.check_cancelled()
        values: dict[str, object] = {
            "progress": max(0.0, min(1.0, fraction)),
            "heartbeat_at": datetime.now(UTC),
        }
        if step is not None:
            values["step"] = step
        with get_sessionmaker()() as s:
            set_tenant(s, self.workspace_id)
            s.execute(update(ProcessingJob).where(ProcessingJob.id == self.job_id).values(**values))
            s.commit()

    def check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise JobCancelledError
