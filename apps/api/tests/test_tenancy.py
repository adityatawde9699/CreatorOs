"""Tenant isolation, enforced at two layers: the API (404 for other workspaces) and Postgres RLS."""

import re
import uuid
from dataclasses import dataclass
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.main import app
from creatoros.models import (
    TENANT_TABLES,
    AbTest,
    ChannelImport,
    Clip,
    ClipMetadata,
    ClipRender,
    ContentCorrection,
    ContentPackage,
    ContentPlan,
    ContentProject,
    CorrectionProposal,
    FrameSet,
    GeneratedContent,
    MediaAsset,
    MediaDerivative,
    PerformanceSnapshot,
    ProcessingJob,
    ProviderConfig,
    Publication,
    SourceDocument,
    StoredFile,
    Thumbnail,
    Transcript,
    TranscriptSegment,
    VerificationRun,
    VerifiedClaim,
    Video,
)
from tests.helpers import Account, signup


@dataclass(frozen=True)
class Case:
    method: str
    path: str  # placeholders: {workspace}, {file}, {job}, {config}, {source} -> victim's ids
    body: dict[str, object] | None = None


# Every OpenAPI path with an id parameter must be listed here or in EXEMPT; a meta-test enforces it.
CROSS_TENANT_CASES: list[Case] = [
    Case("GET", "/workspaces/{workspace}"),
    Case("PATCH", "/workspaces/{workspace}", {"name": "pwned"}),
    Case("GET", "/workspaces/{workspace}/members"),
    Case("POST", "/workspaces/{workspace}/members", {"email": "mallory@example.com"}),
    Case("PATCH", "/workspaces/{workspace}/members/{user}", {"role": "viewer"}),
    Case("DELETE", "/workspaces/{workspace}/members/{user}"),
    Case("POST", "/auth/switch-workspace", {"workspace_id": "{workspace}"}),
    Case("PUT", "/profiles", {"profile": "brand", "attributes": {"logo": {"value": "{file}"}}}),
    Case("GET", "/channel/imports/{import}"),
    Case(
        "POST",
        "/channel/imports/{import}/apply",
        {
            "mapping": {"video_id": "Video", "metrics": {"views": "Views"}},
            "period_start": "2026-01-01",
            "period_end": "2026-01-31",
        },
    ),
    Case("DELETE", "/channel/imports/{import}"),
    Case("PATCH", "/channel/videos/{video}", {"topic": "pwned", "fields": ["topic"]}),
    Case("POST", "/media/{media}/package-suggestions"),
    Case("GET", "/media/{media}/package-suggestions"),
    Case("GET", "/media/{media}/packages"),
    Case("POST", "/media/{media}/packages", {"name": "x", "title": "pwned"}),
    Case("PUT", "/packages/{package}", {"name": "x", "title": "pwned"}),
    Case("POST", "/packages/{package}/choose"),
    Case("DELETE", "/packages/{package}"),
    Case("POST", "/media/{media}/thumbnail-frames"),
    Case("GET", "/media/{media}/thumbnail-frames"),
    Case("GET", "/media/{media}/thumbnails"),
    Case(
        "POST", "/media/{media}/thumbnails", {"name": "x", "frame_id": "{thumbnail}", "design": {}}
    ),
    Case("PUT", "/thumbnails/{thumbnail}", {"name": "pwned", "design": {}}),
    Case("DELETE", "/thumbnails/{thumbnail}"),
    Case("GET", "/media/{media}/ab-tests"),
    Case(
        "POST",
        "/media/{media}/ab-tests",
        {"kind": "title", "package_ids": ["{package}", "{package}"], "started_on": "2026-11-01"},
    ),
    Case(
        "PUT",
        "/ab-tests/{abtest}",
        {"kind": "title", "package_ids": ["{package}", "{package}"], "started_on": "2026-11-01"},
    ),
    Case("DELETE", "/ab-tests/{abtest}"),
    Case("POST", "/packages/{package}/publication"),
    Case("GET", "/publications/{publication}"),
    Case("PUT", "/publications/{publication}", {"planned_at": None}),
    Case("POST", "/publications/{publication}/transition", {"to": "verified"}),
    Case("DELETE", "/publications/{publication}"),
    Case("GET", "/files/{file}"),
    Case("GET", "/files/{file}/download"),
    Case("POST", "/files/{file}/parts", {"part_numbers": [1]}),
    Case("POST", "/files/{file}/complete", {}),
    Case("POST", "/files/{file}/abort"),
    Case("DELETE", "/files/{file}"),
    Case("GET", "/jobs/{job}"),
    Case("GET", "/jobs/{job}/events"),
    Case("POST", "/jobs/{job}/cancel"),
    Case("POST", "/jobs/{job}/retry"),
    Case("PATCH", "/providers/configs/{config}", {"model": "pwned", "api_key": "attacker"}),
    Case("DELETE", "/providers/configs/{config}"),
    Case("POST", "/providers/configs/{config}/test"),
    Case("GET", "/sources/{source}"),
    Case("POST", "/media", {"file_id": "{file}"}),
    Case("GET", "/media/{media}"),
    Case("PATCH", "/media/{media}", {"title": "pwned"}),
    Case("POST", "/media/{media}/reprocess"),
    Case("DELETE", "/media/{media}"),
    Case("GET", "/media/{media}/derivatives/{dkind}"),
    Case("POST", "/media/{media}/transcript", {}),
    Case("GET", "/media/{media}/transcript"),
    Case("GET", "/media/{media}/transcript/export"),
    Case("PATCH", "/media/{media}/transcript/segments/{segment}", {"text": "pwned"}),
    Case("POST", "/media/{media}/moments", {}),
    Case("GET", "/media/{media}/moments"),
    Case("PATCH", "/clips/{clip}", {"status": "rejected"}),
    Case("POST", "/clips/merge", {"clip_ids": ["{clip}", "{clip}"]}),
    Case("POST", "/clips/{clip}/renders", {"template": "audio"}),
    Case("GET", "/clips/{clip}/renders", None),
    Case("GET", "/renders/{render}/url", None),
    Case("DELETE", "/renders/{render}", None),
    Case("POST", "/clips/{clip}/metadata", None),
    Case("GET", "/media/{media}/stats", None),
    Case("GET", "/clips/{clip}/metadata", None),
    Case("PUT", "/clips/{clip}/metadata", {"title": "x", "description": "y", "hashtags": []}),
    Case("GET", "/sources/{source}/chunks"),
    Case("POST", "/sources/{source}/reingest"),
    Case("POST", "/sources/{source}/embed"),
    Case("DELETE", "/sources/{source}"),
    Case("GET", "/sources/{source}/claims"),
    Case("POST", "/sources/{source}/claims/extract"),
    Case("GET", "/projects/{project}"),
    Case("PATCH", "/projects/{project}", {"title": "Stolen"}),
    Case("DELETE", "/projects/{project}"),
    Case("POST", "/projects/{project}/sources", {"document_id": "{source}"}),
    Case("DELETE", "/projects/{project}/sources/{source}"),
    Case("GET", "/projects/{project}/claims"),
    Case("POST", "/projects/{project}/plans"),
    Case(
        "POST",
        "/projects/{project}/plans/edited",
        {"outline": [{"heading": "x", "purpose": "", "claims": [1]}]},
    ),
    Case("POST", "/projects/{project}/contents", {"plan_id": "{plan}", "format": "article"}),
    Case("GET", "/projects/{project}/contents/{content}"),
    Case("POST", "/projects/{project}/contents/{content}/verifications"),
    Case("GET", "/projects/{project}/contents/{content}/verifications"),
    Case(
        "POST", "/projects/{project}/contents/{content}/corrections", {"verification_id": "{run}"}
    ),
    Case("GET", "/projects/{project}/contents/{content}/corrections"),
    Case(
        "PATCH",
        "/projects/{project}/corrections/{correction}/proposals/{proposal}",
        {"decision": "rejected"},
    ),
    Case("POST", "/projects/{project}/corrections/{correction}/apply"),
    Case("GET", "/projects/{project}/consistency"),
    Case("GET", "/projects/{project}/contents/{content}/export"),
    Case(
        "POST",
        "/projects/{project}/contents/{content}/edits",
        {"edits": [{"start": 0, "end": 6, "text": "Public"}]},
    ),
    Case(
        "PUT",
        "/projects/{project}/verifications/{run}/claims/{claim}/review",
        {"verdict": "supported"},
    ),
    # Ids in request bodies are checked too.
    Case("POST", "/sources", {"file_id": "{file}"}),
    Case("POST", "/sources/search", {"query": "secret", "document_ids": ["{source}"]}),
]
EXEMPT: set[tuple[str, str]] = set()


@dataclass
class Victim:
    account: Account
    ids: dict[str, str]


@pytest.fixture
def tenants() -> tuple[Account, Account]:
    return (
        signup(TestClient(app), "alice@example.com", "Alice"),
        signup(TestClient(app), "mallory@example.com", "Mallory"),
    )


@pytest.fixture
def victim(tenants: tuple[Account, Account]) -> Victim:
    alice, _ = tenants
    r = alice.client.post(
        "/files/uploads",
        json={"filename": "paper.pdf", "size_bytes": 1000, "purpose": "document"},
        headers=alice.headers,
    )
    assert r.status_code == 201, r.text
    with get_sessionmaker()() as db:
        from creatoros.jobs import service

        set_tenant(db, uuid.UUID(alice.workspace_id))
        job = service.submit(
            db,
            workspace_id=uuid.UUID(alice.workspace_id),
            kind="diagnostics.sleep",
            input={"seconds": 0.01, "steps": 1},
        )
    cfg = alice.client.post(
        "/providers/configs",
        json={
            "capability": "llm",
            "provider": "anthropic",
            "model": "claude-opus-5-5",
            "api_key": "sk-ant-victim-key",
        },
        headers=alice.headers,
    )
    assert cfg.status_code == 201, cfg.text
    file_id = r.json()["file"]["id"]
    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(alice.workspace_id))
        source = SourceDocument(
            workspace_id=uuid.UUID(alice.workspace_id),
            file_id=uuid.UUID(file_id),
            title="Secret paper",
            content_type="application/pdf",
            status="ready",
            warnings=[],
        )
        db.add(source)
        db.flush()
        media = MediaAsset(
            workspace_id=uuid.UUID(alice.workspace_id),
            file_id=uuid.UUID(file_id),
            title="Secret interview",
            status="ready",
            kind="video",
            warnings=[],
        )
        db.add(media)
        db.flush()
        transcript = Transcript(
            workspace_id=media.workspace_id, asset_id=media.id, status="ready", word_count=1
        )
        db.add(transcript)
        db.flush()
        segment = TranscriptSegment(
            workspace_id=media.workspace_id,
            transcript_id=transcript.id,
            ordinal=0,
            start_seconds=0.0,
            end_seconds=1.0,
            text="secret",
            words=[{"w": "secret", "s": 0.0, "e": 1.0, "p": 0.9}],
        )
        db.add(segment)
        clip = Clip(
            workspace_id=media.workspace_id,
            asset_id=media.id,
            start_seconds=0.0,
            end_seconds=1.0,
        )
        db.add(clip)
        db.flush()
        render = ClipRender(
            workspace_id=media.workspace_id,
            clip_id=clip.id,
            asset_id=media.id,
            status="ready",
            start_seconds=0.0,
            end_seconds=1.0,
            storage_key=f"ws/{alice.workspace_id}/media/{media.id}/renders/x.mp4",
            size_bytes=1,
        )
        db.add(render)
        db.add(
            ClipMetadata(
                workspace_id=media.workspace_id,
                clip_id=clip.id,
                status="ready",
                title="Secret title",
                description="Secret",
                hashtags=["Secret"],
            )
        )
        db.add(
            MediaDerivative(
                workspace_id=media.workspace_id,
                asset_id=media.id,
                kind="poster",
                storage_key=f"ws/{alice.workspace_id}/media/{media.id}/poster.jpg",
                content_type="image/jpeg",
                size_bytes=1,
                meta={},
            )
        )
        project = ContentProject(workspace_id=uuid.UUID(alice.workspace_id), title="Secret plan")
        db.add(project)
        db.flush()
        plan = ContentPlan(
            workspace_id=project.workspace_id,
            project_id=project.id,
            version=1,
            status="ready",
            outline=[{"heading": "x", "purpose": "", "claims": [1]}],
        )
        db.add(plan)
        db.flush()
        item = GeneratedContent(
            workspace_id=project.workspace_id,
            project_id=project.id,
            plan_id=plan.id,
            format="article",
            version=1,
            status="ready",
            body="Secret [C1].",
        )
        db.add(item)
        db.flush()
        run = VerificationRun(
            workspace_id=project.workspace_id,
            project_id=project.id,
            content_id=item.id,
            status="ready",
        )
        db.add(run)
        db.flush()
        fix = ContentCorrection(
            workspace_id=project.workspace_id,
            project_id=project.id,
            content_id=item.id,
            verification_id=run.id,
            status="ready",
        )
        claim = VerifiedClaim(
            workspace_id=project.workspace_id,
            run_id=run.id,
            ordinal=0,
            sentence_index=0,
            sentence_start=0,
            sentence_end=12,
            text="Secret.",
            verdict="supported",
            rationale="",
        )
        db.add_all([fix, claim])
        db.flush()
        proposal = CorrectionProposal(
            workspace_id=project.workspace_id,
            correction_id=fix.id,
            sentence_index=0,
            sentence_start=0,
            sentence_end=12,
            original="Secret [C1].",
            action="remove",
            decision="accepted",
        )
        db.add(proposal)
        db.commit()
        source_id = str(source.id)
        content_ids = {
            "project": str(project.id),
            "plan": str(plan.id),
            "content": str(item.id),
            "run": str(run.id),
            "correction": str(fix.id),
            "proposal": str(proposal.id),
            "claim": str(claim.id),
            "media": str(media.id),
            "dkind": "poster",
            "segment": str(segment.id),
            "clip": str(clip.id),
            "render": str(render.id),
        }
    user = alice.client.get("/me", headers=alice.headers).json()["user"]["id"]
    imp = alice.client.post(
        "/channel/imports",
        headers=alice.headers,
        json={"filename": "a.csv", "content": "Video,Views\nabc,10\n"},
    )
    assert imp.status_code == 201, imp.text
    content_ids["import"] = imp.json()["id"]
    applied = alice.client.post(
        f"/channel/imports/{content_ids['import']}/apply",
        headers=alice.headers,
        json={
            "mapping": {"video_id": "Video", "metrics": {"views": "Views"}},
            "period_start": "2026-01-01",
            "period_end": "2026-01-31",
        },
    )
    assert applied.status_code == 200, applied.text
    pkg = alice.client.post(
        f"/media/{content_ids['media']}/packages",
        headers=alice.headers,
        json={"name": "Mine", "title": "Secret title"},
    )
    assert pkg.status_code == 201, pkg.text
    content_ids["package"] = pkg.json()["id"]
    pub = alice.client.post(
        f"/packages/{content_ids['package']}/publication", headers=alice.headers
    )
    assert pub.status_code == 201, pub.text
    content_ids["publication"] = pub.json()["id"]
    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(alice.workspace_id))
        thumb = Thumbnail(
            workspace_id=uuid.UUID(alice.workspace_id),
            asset_id=uuid.UUID(content_ids["media"]),
            name="Secret",
            design={},
            frame_key="nowhere/frame.jpg",
        )
        db.add(thumb)
        db.commit()
        content_ids["thumbnail"] = str(thumb.id)
        test = AbTest(
            workspace_id=uuid.UUID(alice.workspace_id),
            asset_id=uuid.UUID(content_ids["media"]),
            kind="title",
            variants=[],
            started_on=date(2026, 11, 1),
        )
        db.add(test)
        db.commit()
        content_ids["abtest"] = str(test.id)
    videos = alice.client.get("/channel", headers=alice.headers).json()["videos"]
    content_ids["video"] = videos[0]["id"]
    ids = {"workspace": alice.workspace_id, "file": file_id, "job": str(job.id), "user": user}
    return Victim(alice, ids | {"config": cfg.json()["id"], "source": source_id} | content_ids)


def _fill(value: object, ids: dict[str, str]) -> object:
    if isinstance(value, str):
        for name, id_ in ids.items():
            value = value.replace("{" + name + "}", id_)
        return value
    if isinstance(value, dict):
        return {k: _fill(v, ids) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, ids) for v in value]
    return value


def _state(victim: Victim) -> tuple[object, ...]:
    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(victim.account.workspace_id))
        file = db.get(StoredFile, uuid.UUID(victim.ids["file"]))
        job = db.get(ProcessingJob, uuid.UUID(victim.ids["job"]))
        cfg = db.get(ProviderConfig, uuid.UUID(victim.ids["config"]))
        source = db.get(SourceDocument, uuid.UUID(victim.ids["source"]))
        media = db.get(MediaAsset, uuid.UUID(victim.ids["media"]))
        assert media is not None
        assert file is not None and job is not None and cfg is not None and source is not None
        jobs = db.scalar(select(func.count()).select_from(ProcessingJob))
        return (
            file.status,
            file.updated_at,
            job.status,
            job.updated_at,
            cfg.model,
            cfg.encrypted_api_key,
            cfg.updated_at,
            source.status,
            source.updated_at,
            source.embed_job_id,
            media.title,
            media.status,
            media.updated_at,
            db.scalar(select(TranscriptSegment.text)),
            db.scalar(select(Transcript.updated_at)),
            db.scalar(select(Clip.status)),
            jobs,
            db.scalar(select(ChannelImport.status)),
            db.scalar(select(Video.topic)),
            db.scalar(select(ContentPackage.title)),
            db.scalar(select(Thumbnail.name)),
            db.scalar(select(Publication.state)),
            db.scalar(select(Publication.planned_at)),
            db.scalar(select(func.count()).select_from(Publication)),
            db.scalar(select(func.count()).select_from(AbTest)),
            db.scalar(select(func.count()).select_from(FrameSet)),
            db.scalar(select(ContentPackage.chosen)),
            db.scalar(select(func.count()).select_from(ContentPackage)),
            db.scalar(select(func.count()).select_from(PerformanceSnapshot)),
        )


@pytest.mark.parametrize("case", CROSS_TENANT_CASES, ids=lambda c: f"{c.method} {c.path}")
def test_other_workspace_resources_are_not_found(
    case: Case, tenants: tuple[Account, Account], victim: Victim
) -> None:
    _, mallory = tenants
    before = _state(victim)
    path = str(_fill(case.path, victim.ids))
    body = _fill(case.body, victim.ids) if case.body is not None else None
    r = mallory.client.request(case.method, path, json=body, headers=mallory.headers)
    assert r.status_code == 404, r.text
    assert _state(victim) == before  # nothing changed for the victim
    alice = victim.account
    assert (
        alice.client.get(f"/workspaces/{alice.workspace_id}", headers=alice.headers).json()["name"]
        == "Alice"
    )


def test_unknown_ids_are_also_404(tenants: tuple[Account, Account]) -> None:
    alice, _ = tenants
    for path in ("/workspaces/{}", "/files/{}", "/jobs/{}"):
        r = alice.client.get(path.format(uuid.uuid4()), headers=alice.headers)
        assert r.status_code == 404


def test_every_id_route_is_covered() -> None:
    covered = {(c.method, re.sub(r"\{[^}]+\}", "{id}", c.path)) for c in CROSS_TENANT_CASES}
    paths = app.openapi()["paths"]
    assert len(paths) > 10  # guard against discovering nothing
    missing = [
        (method.upper(), re.sub(r"\{[^}]+\}", "{id}", path))
        for path, ops in paths.items()
        if "{" in path
        for method in ops
        if (method.upper(), re.sub(r"\{[^}]+\}", "{id}", path)) not in covered
        and (method.upper(), path) not in EXEMPT
    ]
    assert not missing, f"Add cross-tenant cases for: {missing}"


# --- Database layer: RLS holds even if application code forgets a filter. ---


def _seed_job(owner_engine: Engine, workspace_id: str) -> None:
    with owner_engine.begin() as conn:
        conn.execute(
            text(
                "insert into processing_job (id, workspace_id, kind, queue, status, progress,"
                " input, retry_count, max_retries, cancel_requested) values"
                " (:id, :wid, 'test', 'docs', 'queued', 0, '{}', 0, 3, false)"
            ),
            {"id": uuid.uuid4(), "wid": workspace_id},
        )


def test_rls_scopes_reads_to_current_workspace(
    owner_engine: Engine, tenants: tuple[Account, Account]
) -> None:
    alice, mallory = tenants
    _seed_job(owner_engine, alice.workspace_id)
    _seed_job(owner_engine, mallory.workspace_id)

    with get_sessionmaker()() as db:
        assert db.scalars(select(ProcessingJob)).all() == []  # no workspace set: nothing visible
        set_tenant(db, uuid.UUID(alice.workspace_id))
        rows = db.scalars(select(ProcessingJob)).all()
        assert [str(r.workspace_id) for r in rows] == [alice.workspace_id]
        db.commit()
        assert len(db.scalars(select(ProcessingJob)).all()) == 1  # still scoped after commit


def test_rls_blocks_writes_into_another_workspace(tenants: tuple[Account, Account]) -> None:
    alice, mallory = tenants
    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(mallory.workspace_id))
        db.add(ProcessingJob(workspace_id=uuid.UUID(alice.workspace_id), kind="x", queue="docs"))
        with pytest.raises(ProgrammingError, match="row-level security"):
            db.flush()


@pytest.mark.parametrize("table", TENANT_TABLES)
def test_rls_is_forced_on_tenant_tables(owner_engine: Engine, table: str) -> None:
    with owner_engine.connect() as conn:
        row = conn.execute(
            text("select relrowsecurity, relforcerowsecurity from pg_class where relname = :t"),
            {"t": table},
        ).one()
    assert row == (True, True)


def test_app_role_is_not_superuser_and_audit_log_is_append_only(
    tenants: tuple[Account, Account],
) -> None:
    alice, _ = tenants
    with get_sessionmaker()() as db:
        superuser = db.execute(text("select rolsuper from pg_roles where rolname = current_user"))
        assert superuser.scalar() is False
        set_tenant(db, uuid.UUID(alice.workspace_id))
        assert db.execute(text("select count(*) from audit_log")).scalar() == 1  # signup event
        with pytest.raises(DBAPIError, match="permission denied"):
            db.execute(text("delete from audit_log"))


def test_app_role_cannot_use_the_maintenance_policy(tenants: tuple[Account, Account]) -> None:
    """The cross-workspace policy belongs to the schema owner only, not the app role."""
    with get_sessionmaker()() as db:
        assert db.execute(text("select count(*) from processing_job")).scalar() == 0
        with pytest.raises(DBAPIError):
            db.execute(text("set role creatoros"))
