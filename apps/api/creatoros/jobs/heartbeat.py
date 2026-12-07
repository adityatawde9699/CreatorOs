import logging
import threading
import uuid
from datetime import UTC, datetime

from sqlalchemy import select, update

from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.models import ProcessingJob

log = logging.getLogger(__name__)


class Heartbeat(threading.Thread):
    """Proves the worker is alive while a handler runs, and relays cancellation requests.

    If the worker process dies, heartbeats stop and the maintenance task recovers the job.
    """

    def __init__(
        self,
        job_id: uuid.UUID,
        workspace_id: uuid.UUID,
        interval: float,
        cancel_event: threading.Event,
    ) -> None:
        super().__init__(daemon=True, name=f"heartbeat-{job_id}")
        self.job_id = job_id
        self.workspace_id = workspace_id
        self.interval = interval
        self.cancel_event = cancel_event
        self._stop_event = threading.Event()

    def run(self) -> None:
        while not self._stop_event.wait(self.interval):
            try:
                with get_sessionmaker()() as s:
                    set_tenant(s, self.workspace_id)
                    s.execute(
                        update(ProcessingJob)
                        .where(ProcessingJob.id == self.job_id)
                        .values(heartbeat_at=datetime.now(UTC))
                    )
                    cancel = s.scalar(
                        select(ProcessingJob.cancel_requested).where(
                            ProcessingJob.id == self.job_id
                        )
                    )
                    s.commit()
                if cancel:
                    self.cancel_event.set()
            except Exception:  # a missed beat must never kill the job
                log.warning("heartbeat failed for job %s", self.job_id, exc_info=True)

    def stop(self) -> None:
        self._stop_event.set()
        self.join(timeout=self.interval + 1)
