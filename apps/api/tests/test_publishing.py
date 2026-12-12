"""The publishing workflow: server-enforced steps, checks before verification, invalidation
when the package changes, audit entries, and refusal of platform steps without YouTube."""

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.main import app
from creatoros.models import AuditLog, PackageSuggestion
from creatoros.publishing import workflow
from tests.helpers import signup, upload
from tests.media_fixtures import make


def test_the_state_machine_has_one_road() -> None:
    S = workflow.S
    assert workflow.NEXT[S.GENERATED] == (S.VERIFIED,)
    assert S.APPROVED in workflow.NEXT[S.READY_FOR_REVIEW]
    assert workflow.NEXT[S.PUBLISHED] == ()
    for state, nexts in workflow.NEXT.items():
        assert state not in nexts
    assert set(workflow.PLATFORM) == {S.UPLOADED_PRIVATE, S.FINAL_REVIEW, S.PUBLISHED}


def test_package_goes_through_review(tmp_path: Path) -> None:
    acct = signup(TestClient(app), "pub@example.com")
    c, h = acct.client, acct.headers
    tone = make(tmp_path, "tone.wav", seconds=40)
    file = upload(acct, "tone.wav", tone.read_bytes(), purpose="media")
    mid = c.post("/media", json={"file_id": file["id"]}, headers=h).json()["id"]
    pkg = c.post(
        f"/media/{mid}/packages",
        headers=h,
        json={
            "name": "A",
            "title": "Why cities stay warm",
            "description": "About heat.",
            "chapters": [{"start": 5, "title": "Late start"}],
        },
    ).json()
    r = c.post(f"/packages/{pkg['id']}/publication", headers=h)
    assert r.status_code == 201, r.text
    pub = r.json()
    assert pub["state"] == "generated" and pub["next"] == ["verified"]
    assert c.post(f"/packages/{pkg['id']}/publication", headers=h).status_code == 409
    step = lambda to: c.post(f"/publications/{pub['id']}/transition", headers=h, json={"to": to})  # noqa: E731

    # Can't skip ahead; can't verify with broken chapters.
    assert step("approved").status_code == 409
    r = step("verified")
    assert r.status_code == 409 and "0:00" in r.json()["detail"]
    good = {
        "name": "A",
        "title": "Why cities stay warm",
        "description": "About heat.",
        "chapters": [
            {"start": 0, "title": "Intro"},
            {"start": 12, "title": "Heat"},
            {"start": 25, "title": "Trees"},
        ],
    }
    assert c.put(f"/packages/{pkg['id']}", headers=h, json=good).status_code == 200
    r = step("verified")
    assert r.status_code == 200, r.text
    checks = {x["id"]: x for x in r.json()["checks"]}
    assert checks["chapters"]["ok"] and not checks["thumbnail"]["ok"]  # a warning, not blocking
    assert step("ready_for_review").json()["state"] == "ready_for_review"
    approved = step("approved").json()
    assert approved["state"] == "approved" and approved["approved_at"]

    # Platform steps refuse: nothing is uploaded without the YouTube connection.
    r = step("uploaded_private")
    assert r.status_code == 409 and "Nothing was uploaded" in r.json()["detail"]

    # Editing the package after approval sends it back to the start.
    assert (
        c.put(f"/packages/{pkg['id']}", headers=h, json=good | {"title": "New"}).status_code == 200
    )
    again = c.get(f"/publications/{pub['id']}", headers=h).json()
    assert again["state"] == "generated" and again["approved_at"] is None

    # Planning: future only; the calendar returns it in its month.
    when = (datetime.now(UTC) + timedelta(days=40)).replace(microsecond=0)
    past = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    assert (
        c.put(f"/publications/{pub['id']}", headers=h, json={"planned_at": past}).status_code == 422
    )
    r = c.put(f"/publications/{pub['id']}", headers=h, json={"planned_at": when.isoformat()})
    assert r.status_code == 200
    month = when.strftime("%Y-%m")
    other = (when + timedelta(days=40)).strftime("%Y-%m")
    listed = c.get("/publications", headers=h, params={"month": month}).json()
    assert [p["id"] for p in listed["publications"]] == [pub["id"]]
    assert listed["youtube_connected"] is False
    assert c.get("/publications", headers=h, params={"month": other}).json()["publications"] == []

    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(acct.workspace_id))
        actions = [
            a.data
            for a in db.scalars(
                select(AuditLog).where(
                    AuditLog.action.in_(["publication.transition", "publication.invalidated"])
                )
            )
        ]
    moves = [(a.get("from"), a.get("to")) for a in actions if "to" in a]
    assert moves == [
        ("generated", "verified"),
        ("verified", "ready_for_review"),
        ("ready_for_review", "approved"),
    ]
    assert any(a.get("reason", "").startswith("package edited") for a in actions)
    assert c.delete(f"/publications/{pub['id']}", headers=h).status_code == 204


def test_a_title_flagged_as_not_delivered_blocks_verification(tmp_path: Path) -> None:
    acct = signup(TestClient(app), "pub2@example.com")
    c, h = acct.client, acct.headers
    tone = make(tmp_path, "tone.wav")
    file = upload(acct, "tone.wav", tone.read_bytes(), purpose="media")
    mid = c.post("/media", json={"file_id": file["id"]}, headers=h).json()["id"]
    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(acct.workspace_id))
        db.add(
            PackageSuggestion(
                workspace_id=uuid.UUID(acct.workspace_id),
                asset_id=uuid.UUID(mid),
                status="ready",
                titles=[{"title": "10x hotter", "misleading": True}],
            )
        )
        db.commit()
    pkg = c.post(
        f"/media/{mid}/packages",
        headers=h,
        json={"name": "B", "title": "10x hotter", "from_option": 0},
    ).json()
    pub = c.post(f"/packages/{pkg['id']}/publication", headers=h).json()
    r = c.post(f"/publications/{pub['id']}/transition", headers=h, json={"to": "verified"})
    assert r.status_code == 409 and "not delivered" in r.json()["detail"]
    fixed = {"name": "B", "title": "Hotter than the fields", "from_option": 0}
    c.put(f"/packages/{pkg['id']}", headers=h, json=fixed)
    r = c.post(f"/publications/{pub['id']}/transition", headers=h, json={"to": "verified"})
    assert r.status_code == 200, r.text
