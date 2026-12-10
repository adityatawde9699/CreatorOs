"""Run systems A, B and C on every paper of a manifest, then verify every output the same way.

Everything goes through the product's own API and jobs, in this process: the API is called with
a test client and jobs run inline (Celery eager), so one command needs only Postgres, the object
store and a configured model. Each paper gets its own project in the eval account's workspace,
where people then label the claims of each output with the review controls in the draft view.

System C is the full pipeline: claims, plan, write, verify, then correct. For the eval, every
correction proposal is accepted (the product never does this: a person decides there), and the
corrected version is verified again; that is C's final output.
"""

import json
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from creatoros.ai.gateway import AIGateway
from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.eval import baselines
from creatoros.eval.manifest import Manifest, Paper
from creatoros.jobs import service as jobs
from creatoros.models import ProcessingJob
from creatoros.models.content import ContentProject, GeneratedContent

SYSTEMS = ("A", "B", "C")


class EvalError(RuntimeError):
    pass


class Api:
    """The product API, signed in as the eval account. A run can outlast an access token, so a
    401 signs in again and retries once."""

    def __init__(self, client: TestClient, email: str, password: str) -> None:
        self.client = client
        self._login = {"email": email, "password": password}
        self.headers: dict[str, str] = {}
        self._sign_in()
        me = self.call("GET", "/me")
        self.workspace_id = uuid.UUID(me["current_workspace_id"])
        self.user_id = uuid.UUID(me["user"]["id"])

    def _sign_in(self) -> None:
        r = self.client.post("/auth/login", json=self._login)
        if r.status_code != 200:
            raise EvalError(f"Could not sign in as {self._login['email']}: {r.text}")
        self.headers = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def call(self, method: str, url: str, expect: int = 200, **kw: Any) -> Any:
        r = self.client.request(method, url, headers=self.headers, **kw)
        if r.status_code == 401:
            self._sign_in()
            r = self.client.request(method, url, headers=self.headers, **kw)
        if r.status_code != expect:
            raise EvalError(f"{method} {url} returned {r.status_code}: {r.text[:500]}")
        return r.json() if r.content else None


def run(
    manifest: Manifest,
    root: Path,
    client: TestClient,
    email: str,
    password: str,
    formats: list[str],
    out: Path,
    log: Any = print,
) -> dict[str, Any]:
    api = Api(client, email, password)
    model = api.call("GET", "/providers/settings")
    results: dict[str, Any] = {
        "manifest": manifest.name,
        "started_at": datetime.now(UTC).isoformat(),
        "workspace_id": str(api.workspace_id),
        "formats": formats,
        "papers": {},
    }
    if not model.get("ai_enabled"):
        raise EvalError("AI is not enabled for the eval workspace.")
    out.mkdir(parents=True, exist_ok=True)
    for paper in manifest.papers:
        log(f"[{paper.id}] {paper.title}")
        results["papers"][paper.id] = _paper(api, paper, root, formats, log)
        (out / "results.json").write_text(json.dumps(results, indent=1))
    results["finished_at"] = datetime.now(UTC).isoformat()
    (out / "results.json").write_text(json.dumps(results, indent=1))
    return results


def _paper(api: Api, paper: Paper, root: Path, formats: list[str], log: Any) -> dict[str, Any]:
    document = _source(api, root / paper.file)
    claims = api.call("POST", f"/sources/{document}/claims/extract", expect=202)
    log(f"  claims: {_wait_job(api, claims['job_id'])}")
    project = api.call(
        "POST",
        "/projects",
        expect=201,
        json={"title": paper.title, "brief": paper.brief, "audience": "general"},
    )
    pid = project["id"]
    api.call("POST", f"/projects/{pid}/sources", json={"document_id": document})
    api.call("POST", f"/projects/{pid}/plans", expect=202)
    plan = api.call("GET", f"/projects/{pid}")["plans"][0]
    if plan["status"] != "ready":
        raise EvalError(f"The plan for {paper.id} failed: {plan.get('error')}")
    record: dict[str, Any] = {"document_id": document, "project_id": pid, "systems": {}}
    for system in SYSTEMS:
        record["systems"][system] = {}
        for fmt in formats:
            started = time.monotonic()
            entry = _output(api, system, pid, plan["id"], document, fmt, paper.key_findings)
            entry["seconds"] = round(time.monotonic() - started, 1)
            record["systems"][system][fmt] = entry
            log(f"  {system} {fmt}: {entry['final_counts']} in {entry['seconds']} s")
    return record


def _output(
    api: Api, system: str, pid: str, plan_id: str, document: str, fmt: str, findings: list[str]
) -> dict[str, Any]:
    entry: dict[str, Any] = {"jobs": []}
    if system == "C":
        item = api.call(
            "POST",
            f"/projects/{pid}/contents",
            expect=202,
            json={"plan_id": plan_id, "format": fmt},
        )
        entry["jobs"].append(item["job_id"])
        content_id = item["id"]
    else:
        content_id, extra = _baseline(api, system, pid, plan_id, document, fmt)
        entry |= extra
        entry["jobs"].append(extra["job_id"])
    entry["generated_id"] = content_id
    run = _verify(api, pid, content_id)
    entry["jobs"].append(run["job_id"])
    entry["first_counts"] = run["counts"]
    if system == "C" and _fails(run):
        content_id, more = _correct(api, pid, content_id, run["id"])
        entry["jobs"] += more
        run = _verify(api, pid, content_id)
        entry["jobs"].append(run["job_id"])
    entry |= {"final_id": content_id, "verification_id": run["id"], "final_counts": run["counts"]}
    entry["coverage"] = _coverage(api, content_id, findings)
    return entry


def _coverage(api: Api, content_id: str, findings: list[str]) -> list[dict[str, Any]]:
    """Which key findings the output conveys (an AI estimate, labelled as one in the report)."""
    with get_sessionmaker()() as db:
        set_tenant(db, api.workspace_id)
        item = db.get(GeneratedContent, uuid.UUID(content_id))
        if item is None or not item.body:
            return []
        gateway = AIGateway(db, api.workspace_id)
        found = baselines.coverage(gateway, item.body, findings)
        db.commit()  # the usage record
        return [c.model_dump() for c in found]


def _baseline(
    api: Api, system: str, pid: str, plan_id: str, document: str, fmt: str
) -> tuple[str, dict[str, Any]]:
    with get_sessionmaker()() as db:
        set_tenant(db, api.workspace_id)
        project = db.get(ContentProject, uuid.UUID(pid))
        assert project is not None
        job = jobs.submit(
            db,
            workspace_id=api.workspace_id,
            kind="eval.generate",
            input={
                "system": system,
                "project_id": pid,
                "plan_id": plan_id,
                "document_id": document,
                "format": fmt,
            },
            created_by=api.user_id,
        )
        db.expire_all()
        done = db.get(ProcessingJob, job.id)
        if done is None or done.status != "succeeded" or not done.output:
            raise EvalError(f"System {system} failed: {done.error if done else 'no job'}")
        return done.output["content_id"], {
            "job_id": str(job.id),
            "input_cut": done.output["input_cut"],
            "passages": done.output["passages"],
            "prompt_ref": baselines.prompt(system).ref,
        }


def _verify(api: Api, pid: str, content_id: str) -> dict[str, Any]:
    base = f"/projects/{pid}/contents/{content_id}/verifications"
    api.call("POST", base, expect=202)
    run: dict[str, Any] = api.call("GET", base)["run"]
    if run["status"] != "ready":
        raise EvalError(f"Verification of {content_id} failed: {run.get('error')}")
    return run


def _fails(run: dict[str, Any]) -> bool:
    counts = run["counts"]
    return bool(counts.get("unsupported") or counts.get("contradicted") or run["sentences_flagged"])


def _correct(api: Api, pid: str, content_id: str, run_id: str) -> tuple[str, list[str]]:
    base = f"/projects/{pid}/contents/{content_id}/corrections"
    fix = api.call("POST", base, expect=202, json={"verification_id": run_id})
    page = api.call("GET", base)
    if page["correction"]["status"] != "ready":
        raise EvalError(f"Correction of {content_id} failed: {page['correction'].get('error')}")
    for p in page["proposals"]:
        api.call(
            "PATCH",
            f"/projects/{pid}/corrections/{fix['id']}/proposals/{p['id']}",
            json={"decision": "accepted"},
        )
    applied = api.call("POST", f"/projects/{pid}/corrections/{fix['id']}/apply", expect=201)
    return applied["id"], [fix["job_id"]]


def _source(api: Api, path: Path) -> str:
    data = path.read_bytes()
    created = api.call(
        "POST",
        "/files/uploads",
        expect=201,
        json={"filename": path.name, "size_bytes": len(data), "purpose": "document"},
    )
    if created["upload"]["method"] != "single":
        raise EvalError(f"{path.name} is too large for a single upload.")
    put = httpx.put(created["upload"]["url"], content=data, headers=created["upload"]["headers"])
    if put.status_code != 200:
        raise EvalError(f"Uploading {path.name} failed: {put.status_code}")
    fid = created["file"]["id"]
    api.call("POST", f"/files/{fid}/complete", json={})
    source = api.call("POST", "/sources", expect=201, json={"file_id": fid})
    done = api.call("GET", f"/sources/{source['id']}")
    if done["status"] != "ready":
        raise EvalError(f"{path.name} could not be read: {done.get('error')}")
    return str(source["id"])


def _wait_job(api: Api, job_id: str) -> str:
    job = api.call("GET", f"/jobs/{job_id}")
    if job["status"] != "succeeded":
        raise EvalError(f"Job {job_id} ended {job['status']}: {job.get('error')}")
    return str(job["status"])
