"""Creator, brand and audience profiles: every value carries where it came from."""

import uuid

from fastapi.testclient import TestClient

from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.models import AuditLog, FilePurpose, FileStatus, StoredFile
from tests.helpers import PASSWORD, Account, signup


def _fields(body: dict, profile: str) -> dict[str, dict]:
    p = next(p for p in body["profiles"] if p["id"] == profile)
    return {f["key"]: f for f in p["fields"]}


def _image(account: Account, status: str = FileStatus.VERIFIED) -> str:
    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(account.workspace_id))
        f = StoredFile(
            workspace_id=uuid.UUID(account.workspace_id),
            purpose=FilePurpose.IMAGE,
            filename="logo.png",
            declared_content_type="image/png",
            size_bytes=10,
            storage_key=f"test/{uuid.uuid4()}",
            status=status,
        )
        db.add(f)
        db.commit()
        return str(f.id)


def test_profiles_start_empty_and_list_their_fields(client: TestClient) -> None:
    a = signup(client, "p1@example.com")
    body = client.get("/profiles", headers=a.headers).json()
    assert [p["id"] for p in body["profiles"]] == ["creator", "brand", "audience"]
    creator = _fields(body, "creator")
    assert (
        creator["platforms"]["kind"] == "choices" and "YouTube" in creator["platforms"]["choices"]
    )
    assert all(f["attribute"] is None for p in body["profiles"] for f in p["fields"])


def test_values_are_cleaned_stored_with_provenance_and_cleared(client: TestClient) -> None:
    a = signup(client, "p2@example.com")
    r = client.put(
        "/profiles",
        headers=a.headers,
        json={
            "profile": "audience",
            "attributes": {
                "age_range": {"value": "  25 -  34 "},
                "interests": {
                    "value": ["Space", "space ", "Rockets"],
                    "provenance": "hypothesis",
                    "note": "From comments, not checked",
                },
                "knowledge_level": {"value": "Beginner"},
            },
        },
    )
    assert r.status_code == 200, r.text
    aud = _fields(r.json(), "audience")
    assert aud["age_range"]["attribute"]["value"] == "25 - 34"
    assert aud["age_range"]["attribute"]["provenance"] == "user_provided"
    interests = aud["interests"]["attribute"]
    assert interests["value"] == ["Space", "Rockets"]  # duplicates dropped, case-insensitively
    assert (
        interests["provenance"] == "hypothesis"
        and interests["note"] == "From comments, not checked"
    )

    r = client.put(
        "/profiles",
        headers=a.headers,
        json={"profile": "audience", "attributes": {"interests": None}},
    )
    aud = _fields(r.json(), "audience")
    assert aud["interests"]["attribute"] is None and aud["age_range"]["attribute"] is not None
    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(a.workspace_id))
        actions = [x.data for x in db.query(AuditLog).filter_by(action="profile.update")]
    assert {"set": [], "cleared": ["interests"]} in actions


def test_invalid_values_and_claimed_measurements_are_refused(client: TestClient) -> None:
    a = signup(client, "p3@example.com")

    def put(profile: str, attrs: dict) -> tuple[int, str]:
        r = client.put(
            "/profiles", headers=a.headers, json={"profile": profile, "attributes": attrs}
        )
        return r.status_code, r.text

    # People can't label their own statements as measured or observed data.
    code, text = put("audience", {"regions": {"value": ["India"], "provenance": "measured"}})
    assert code == 422 and "only measured data" in text
    assert put("brand", {"colours": {"value": ["#12345"]}})[0] == 422
    assert put("audience", {"knowledge_level": {"value": "Wizard"}})[0] == 422
    assert put("creator", {"platforms": {"value": ["MySpace"]}})[0] == 422
    assert put("creator", {"nope": {"value": "x"}})[0] == 422
    assert put("creator", {"niche": {"value": "x" * 121}})[0] == 422
    assert put("creator", {"topics": {"value": ["a"] * 1 + [str(i) for i in range(12)]}})[0] == 422
    # All or nothing: one bad field means nothing is saved.
    code, _ = put("creator", {"niche": {"value": "Space"}, "cadence": {"value": ""}})
    assert code == 422
    body = client.get("/profiles", headers=a.headers).json()
    assert _fields(body, "creator")["niche"]["attribute"] is None
    ok = put("brand", {"colours": {"value": ["#1a2b3c", "#FFFFFF"]}})
    assert ok[0] == 200 and '["#1A2B3C","#FFFFFF"]' in ok[1].replace(" ", "")


def test_logo_must_be_a_checked_image_in_this_workspace(client: TestClient) -> None:
    a = signup(client, "p4@example.com")
    b = signup(client, "p5@example.com", "Other")
    good, pending, foreign = _image(a), _image(a, FileStatus.PENDING), _image(b)

    def logo(file_id: str) -> int:
        r = client.put(
            "/profiles",
            headers=a.headers,
            json={"profile": "brand", "attributes": {"logo": {"value": file_id}}},
        )
        return r.status_code

    assert logo(foreign) == 404
    assert logo(pending) == 422
    assert logo("not-a-uuid") == 422
    assert logo(good) == 200
    # The other workspace sees none of it.
    other = client.get("/profiles", headers=b.headers).json()
    assert all(f["attribute"] is None for p in other["profiles"] for f in p["fields"])


def test_viewers_can_read_but_not_edit(client: TestClient) -> None:
    owner = signup(client, "p6@example.com")
    signup(client, "p7@example.com", "Own")
    r = client.post(
        f"/workspaces/{owner.workspace_id}/members",
        headers=owner.headers,
        json={"email": "p7@example.com", "role": "viewer"},
    )
    assert r.status_code in (200, 201), r.text
    viewer = client.post("/auth/login", json={"email": "p7@example.com", "password": PASSWORD})
    vh = {"Authorization": f"Bearer {viewer.json()['access_token']}"}
    r = client.post("/auth/switch-workspace", headers=vh, json={"workspace_id": owner.workspace_id})
    assert r.status_code == 200, r.text
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.get("/profiles", headers=h).status_code == 200
    r = client.put(
        "/profiles", headers=h, json={"profile": "creator", "attributes": {"niche": {"value": "x"}}}
    )
    assert r.status_code == 403
