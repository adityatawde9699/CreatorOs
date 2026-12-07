import time
from typing import Any

from creatoros.jobs.context import JobContext
from creatoros.jobs.errors import JobError
from creatoros.jobs.registry import job_handler


@job_handler("diagnostics.sleep", queue="system", max_retries=1, soft_time_limit_seconds=120)
def sleep(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    """Operational check of the job pipeline: sleeps in steps, reporting progress."""
    seconds = float(params.get("seconds", 1))
    steps = int(params.get("steps", 10))
    if not 0 < seconds <= 60 or not 0 < steps <= 1000:
        raise JobError("seconds must be in (0, 60] and steps in (0, 1000]")
    for i in range(steps):
        time.sleep(seconds / steps)
        ctx.progress((i + 1) / steps, step=f"step {i + 1}/{steps}")
    return {"slept_seconds": seconds}
