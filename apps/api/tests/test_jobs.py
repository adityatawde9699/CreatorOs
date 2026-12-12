import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, text

from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.jobs import maintenance, service
from creatoros.jobs import service as job_service
from creatoros.jobs.context import JobContext
from creatoros.jobs.errors import JobError
from creatoros.jobs.registry import job_handler
from creatoros.jobs.runner import execute_job
from creatoros.main import app
from creatoros.models import ProcessingJob
from tests.helpers import Account, signup

ATTEMPTS: dict[str, int] = {}


@job_handler("test.flaky", queue="system", max_retries=2)
def _flaky(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    key = params["key"]
    ATTEMPTS[key] = ATTEMPTS.get(key, 0) + 1
    if ATTEMPTS[key] <= params["fail_times"]:
        raise ConnectionError("upstream unavailable")
    return {"attempts": ATTEMPTS[key]}


@job_handler("test.slow", queue="system", max_retries=1)
@job_handler("test.slow_resumable", queue="system", max_retries=1, resumable=True)
def _slow(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    raise SoftTimeLimitExceeded()


@job_handler("test.broken", queue="system")
def _broken(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    if params.get("user_error"):
        raise JobError("The document has no text layer.")
    raise ValueError("secret-ish internal detail")


@pytest.fixture
def acct() -> Account:
    return signup(TestClient(app), "jobs@example.com")


@pytest.fixture
def db(acct: Account) -> Iterator[Any]:
    with get_sessionmaker()() as session:
        set_tenant(session, uuid.UUID(acct.workspace_id))
        yield session


@pytest.fixture
def no_dispatch(monkeypatch: pytest.MonkeyPatch) -> list[uuid.UUID]:
    """Record dispatches instead of running jobs, so tests drive execution explicitly."""
    sent: list[uuid.UUID] = []

    def fake(job_id: uuid.UUID, workspace_id: uuid.UUID, kind: str) -> bool:
        sent.append(job_id)
        return True

    monkeypatch.setattr(job_service, "dispatch", fake)
    monkeypatch.setattr(maintenance, "dispatch", fake)
    return sent


def _submit(db: Any, acct: Account, kind: str, params: dict[str, Any], **kw: Any) -> ProcessingJob:
    return service.submit(
        db, workspace_id=uuid.UUID(acct.workspace_id), kind=kind, input=params, **kw
    )


def _reload(db: Any, job_id: uuid.UUID) -> ProcessingJob:
    db.expire_all()
    job = db.get(ProcessingJob, job_id)
    assert job is not None
    return job


def _wait(predicate: Callable[[], bool], timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.1)
    raise AssertionError("condition not met in time")


def test_job_runs_with_progress_and_resource_usage(acct: Account, db: Any) -> None:
    job = _submit(db, acct, "diagnostics.sleep", {"seconds": 0.05, "steps": 5})
    job = _reload(db, job.id)
    assert job.status == "succeeded" and job.progress == 1.0
    assert job.step == "step 5/5"
    assert job.output == {"slept_seconds": 0.05}
    assert job.resource_usage and job.resource_usage["wall_seconds"] >= 0.05
    assert job.started_at and job.finished_at and job.finished_at >= job.started_at


def test_idempotency_key_returns_the_same_job(acct: Account, db: Any) -> None:
    a = _submit(db, acct, "diagnostics.sleep", {"seconds": 0.01}, idempotency_key="k1")
    b = _submit(db, acct, "diagnostics.sleep", {"seconds": 0.01}, idempotency_key="k1")
    assert a.id == b.id
    assert db.scalar(select(func.count()).select_from(ProcessingJob)) == 1


def test_duplicate_delivery_runs_once(acct: Account, db: Any, no_dispatch: list[uuid.UUID]) -> None:
    job = _submit(db, acct, "diagnostics.sleep", {"seconds": 0.3, "steps": 3})
    wid = uuid.UUID(acct.workspace_id)
    results: list[str] = []
    threads = [
        threading.Thread(target=lambda: results.append(execute_job(job.id, wid))) for _ in range(3)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["skipped", "skipped", "succeeded"]


def test_unknown_kind_and_unserialisable_input_are_refused(acct: Account, db: Any) -> None:
    with pytest.raises(ValueError, match="unknown job kind"):
        _submit(db, acct, "nope", {})
    with pytest.raises(TypeError):
        _submit(db, acct, "diagnostics.sleep", {"blob": object()})


def test_transient_errors_retry_with_backoff_then_succeed(
    acct: Account, db: Any, owner_engine: Engine, no_dispatch: list[uuid.UUID]
) -> None:
    key = str(uuid.uuid4())
    job = _submit(db, acct, "test.flaky", {"key": key, "fail_times": 1})
    wid = uuid.UUID(acct.workspace_id)

    assert execute_job(job.id, wid) == "queued"
    job = _reload(db, job.id)
    assert job.retry_count == 1 and job.error == {"type": "ConnectionError", "retryable": True}
    assert job.next_attempt_at and job.next_attempt_at > datetime.now(UTC) + timedelta(seconds=20)
    assert job.dispatched_at is None

    # Not due yet: neither direct delivery nor maintenance runs it.
    assert execute_job(job.id, wid) == "skipped"
    assert maintenance.run_maintenance().get("dispatch", 0) == 0

    with owner_engine.begin() as conn:  # fast-forward the backoff
        conn.execute(
            text(
                "update processing_job set next_attempt_at = now() - interval '1 second'"
                " where id = :id"
            ),
            {"id": job.id},
        )
    no_dispatch.clear()
    assert maintenance.run_maintenance()["dispatch"] == 1
    assert no_dispatch == [job.id]
    assert execute_job(job.id, wid) == "succeeded"
    assert _reload(db, job.id).output == {"attempts": 2}


def test_retries_are_bounded(
    acct: Account, db: Any, owner_engine: Engine, no_dispatch: Any
) -> None:
    key = str(uuid.uuid4())
    job = _submit(db, acct, "test.flaky", {"key": key, "fail_times": 99})
    wid = uuid.UUID(acct.workspace_id)
    for _ in range(3):  # first attempt + max_retries (2)
        with owner_engine.begin() as conn:
            conn.execute(
                text("update processing_job set next_attempt_at = null where id = :id"),
                {"id": job.id},
            )
        execute_job(job.id, wid)
    job = _reload(db, job.id)
    assert job.status == "failed" and job.retry_count == 2
    assert job.error and job.error["message"] == "Failed after retries."


def test_user_errors_are_shown_but_internal_errors_are_not(acct: Account, db: Any) -> None:
    user = _reload(db, _submit(db, acct, "test.broken", {"user_error": True}).id)
    assert user.status == "failed"
    assert user.error == {"type": "JobError", "message": "The document has no text layer."}

    internal = _reload(db, _submit(db, acct, "test.broken", {}).id)
    assert internal.status == "failed" and internal.retry_count == 0
    assert internal.error and "secret" not in str(internal.error)
    assert internal.error["type"] == "ValueError"


def test_failed_dispatch_is_recovered_by_maintenance(
    acct: Account, db: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broker_down(*_: Any, **__: Any) -> None:
        raise ConnectionError("redis unreachable")

    from creatoros.jobs import celery_app

    monkeypatch.setattr(celery_app.run_job, "apply_async", broker_down)
    job = _submit(db, acct, "diagnostics.sleep", {"seconds": 0.01})
    job = _reload(db, job.id)
    assert job.status == "queued" and job.dispatched_at is None  # not lost, just undelivered

    monkeypatch.undo()
    assert maintenance.run_maintenance()["dispatch"] == 1  # broker back: runs (eager in tests)
    assert _reload(db, job.id).status == "succeeded"


def test_cancel_queued_job(acct: Account, db: Any, no_dispatch: Any) -> None:
    job = _submit(db, acct, "diagnostics.sleep", {"seconds": 1})
    r = acct.client.post(f"/jobs/{job.id}/cancel", headers=acct.headers)
    assert r.json()["status"] == "cancelled"
    assert execute_job(job.id, uuid.UUID(acct.workspace_id)) == "skipped"
    again = acct.client.post(f"/jobs/{job.id}/cancel", headers=acct.headers)
    assert again.status_code == 409


def test_cancel_running_job_stops_it(acct: Account, db: Any, no_dispatch: Any) -> None:
    job = _submit(db, acct, "diagnostics.sleep", {"seconds": 20, "steps": 200})
    result: list[str] = []
    worker = threading.Thread(
        target=lambda: result.append(execute_job(job.id, uuid.UUID(acct.workspace_id)))
    )
    worker.start()
    _wait(lambda: _reload(db, job.id).progress > 0)
    assert acct.client.post(f"/jobs/{job.id}/cancel", headers=acct.headers).status_code == 200
    worker.join(timeout=5)
    assert result == ["cancelled"]
    job = _reload(db, job.id)
    assert job.status == "cancelled" and job.progress < 0.5


def test_retry_endpoint_reruns_a_failed_job(acct: Account, db: Any) -> None:
    key = str(uuid.uuid4())
    job = _submit(db, acct, "test.flaky", {"key": key, "fail_times": 0})
    assert _reload(db, job.id).status == "succeeded"
    assert acct.client.post(f"/jobs/{job.id}/retry", headers=acct.headers).status_code == 409

    broken = _submit(db, acct, "test.broken", {"user_error": True})
    r = acct.client.post(f"/jobs/{broken.id}/retry", headers=acct.headers)
    assert r.status_code == 200
    assert _reload(db, broken.id).status == "failed"  # ran again (eager), failed again


def test_list_and_sse_events(acct: Account, db: Any) -> None:
    job = _submit(db, acct, "diagnostics.sleep", {"seconds": 0.01})
    listed = acct.client.get("/jobs?status=succeeded", headers=acct.headers).json()
    assert [j["id"] for j in listed] == [str(job.id)]
    with acct.client.stream("GET", f"/jobs/{job.id}/events", headers=acct.headers) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        body = "".join(r.iter_text())
    assert body.count("event: job") == 1 and '"status":"succeeded"' in body


def test_login_rate_limit(acct: Account) -> None:
    client = TestClient(app)
    codes = [
        client.post(
            "/auth/login", json={"email": acct.email, "password": "wrong-password"}
        ).status_code
        for _ in range(11)
    ]
    assert codes[:10] == [401] * 10 and codes[10] == 429


# --- Crash recovery with a real Celery worker process ---

API_DIR = Path(__file__).resolve().parents[1]


def _start_worker(log: Path) -> subprocess.Popen[bytes]:
    env = {**os.environ, "CREATOROS_CELERY_EAGER": "false"}
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "celery",
            "-A",
            "creatoros.jobs.celery_app",
            "worker",
            "-Q",
            "system",
            "--pool",
            "solo",
            "--concurrency",
            "1",
            "-l",
            "info",
        ],
        cwd=API_DIR,
        env=env,
        stdout=log.open("ab"),
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )


def _send_to_broker(job_id: uuid.UUID, workspace_id: uuid.UUID, kind: str) -> bool:
    from creatoros.jobs.celery_app import celery_app

    celery_app.send_task(
        "creatoros.run_job", args=[str(job_id), str(workspace_id)], queue="system"
    )  # send_task always goes through the broker, even in eager mode
    return True


def test_job_survives_worker_crash(
    acct: Account, db: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(job_service, "dispatch", _send_to_broker)
    monkeypatch.setattr(maintenance, "dispatch", _send_to_broker)
    log = tmp_path / "worker.log"
    first = _start_worker(log)
    second = None
    try:
        job = _submit(db, acct, "diagnostics.sleep", {"seconds": 6, "steps": 60})
        _wait(lambda: _reload(db, job.id).progress >= 0.1, timeout=30)
        os.killpg(first.pid, signal.SIGKILL)  # hard crash mid-job: no cleanup runs
        first.wait()
        assert _reload(db, job.id).status == "running"  # the DB still thinks it runs

        time.sleep(1.5)  # heartbeats (every 0.2s) have stopped
        result = maintenance.run_maintenance(stale_seconds=1)
        assert result == {"recovered_queued": 1, "dispatch": 1}
        recovered = _reload(db, job.id)
        assert recovered.status == "queued" and recovered.retry_count == 1

        second = _start_worker(log)
        _wait(lambda: _reload(db, job.id).status == "succeeded", timeout=40)
        assert _reload(db, job.id).retry_count == 1
    finally:
        for proc in (first, second):
            if proc and proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=10)


def test_a_time_limit_retries_only_resumable_jobs(
    acct: Account, db: Any, owner_engine: Engine, no_dispatch: Any
) -> None:
    wid = uuid.UUID(acct.workspace_id)
    plain = _submit(db, acct, "test.slow", {})
    assert execute_job(plain.id, wid) == "failed"
    assert _reload(db, plain.id).error == {
        "type": "Timeout",
        "message": "The job exceeded its time limit.",
    }

    resumable = _submit(db, acct, "test.slow_resumable", {})
    assert execute_job(resumable.id, wid) == "queued"
    job = _reload(db, resumable.id)
    assert job.retry_count == 1 and job.error == {"type": "Timeout", "retryable": True}
    with owner_engine.begin() as conn:
        conn.execute(
            text("update processing_job set next_attempt_at = null where id = :id"),
            {"id": job.id},
        )
    assert execute_job(resumable.id, wid) == "failed"  # still bounded by max_retries
    assert _reload(db, resumable.id).error["message"] == "Failed after retries."


def test_stored_error_messages_use_current_wording() -> None:
    from creatoros.jobs import messages

    old = "No llm provider is configured. Add one in Settings > AI providers."
    assert messages.current_wording(old) == (
        "No language model provider is configured. Add one under Manage > AI providers."
    )
    assert messages.error_payload({"message": old, "code": "x"}) == {
        "message": messages.current_wording(old),
        "code": "x",
    }
    assert messages.error_payload(None) is None
