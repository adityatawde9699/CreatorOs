"""Workspace members: owners add existing accounts by email, change roles and remove them."""

from fastapi.testclient import TestClient

from creatoros.main import app
from tests.helpers import Account, signup


def switch(acct: Account, workspace_id: str) -> Account:
    r = acct.client.post(
        "/auth/switch-workspace", json={"workspace_id": workspace_id}, headers=acct.headers
    )
    assert r.status_code == 200, r.text
    return Account(acct.email, workspace_id, r.json()["access_token"], acct.client)


def test_owners_add_change_and_remove_members() -> None:
    owner = signup(TestClient(app), "owner@example.com", "Eval")
    other = signup(TestClient(app), "annotator@example.com", "Own space")
    ws = owner.workspace_id
    url = f"/workspaces/{ws}/members"

    missing = owner.client.post(url, json={"email": "nobody@example.com"}, headers=owner.headers)
    assert missing.status_code == 409 and "sign up first" in missing.json()["detail"]
    r = owner.client.post(url, json={"email": "Annotator@Example.com"}, headers=owner.headers)
    assert r.status_code == 201, r.text
    added = r.json()
    assert (added["email"], added["role"]) == ("annotator@example.com", "editor")
    again = owner.client.post(url, json={"email": other.email}, headers=owner.headers)
    assert again.status_code == 409

    # The new member switches in, sees the members, and can write but not manage members.
    member = switch(other, ws)
    listed = member.client.get(url, headers=member.headers).json()
    assert {m["email"]: m["role"] for m in listed} == {
        "owner@example.com": "owner",
        "annotator@example.com": "editor",
    }
    r = member.client.post("/projects", json={"title": "Shared"}, headers=member.headers)
    assert r.status_code == 201
    r = member.client.post(url, json={"email": owner.email}, headers=member.headers)
    assert r.status_code == 403
    r = member.client.delete(f"{url}/{added['user_id']}", headers=member.headers)
    assert r.status_code == 403

    # Viewer can't write; the last owner can't be demoted or removed.
    r = owner.client.patch(
        f"{url}/{added['user_id']}", json={"role": "viewer"}, headers=owner.headers
    )
    assert r.status_code == 200 and r.json()["role"] == "viewer"
    r = member.client.post("/projects", json={"title": "Nope"}, headers=member.headers)
    assert r.status_code == 403
    me = owner.client.get("/me", headers=owner.headers).json()["user"]["id"]
    demote = owner.client.patch(f"{url}/{me}", json={"role": "editor"}, headers=owner.headers)
    assert demote.status_code == 409 and "at least one owner" in demote.json()["detail"]
    assert owner.client.delete(f"{url}/{me}", headers=owner.headers).status_code == 409

    # Removal takes effect on the member's next request.
    r = owner.client.delete(f"{url}/{added['user_id']}", headers=owner.headers)
    assert r.status_code == 204
    assert member.client.get("/projects", headers=member.headers).status_code == 401


def test_another_workspace_cannot_see_or_change_members() -> None:
    owner = signup(TestClient(app), "owner2@example.com", "Eval")
    outsider = signup(TestClient(app), "outsider@example.com", "Elsewhere")
    url = f"/workspaces/{owner.workspace_id}/members"
    h = outsider.headers
    assert outsider.client.get(url, headers=h).status_code == 404
    assert outsider.client.post(url, json={"email": outsider.email}, headers=h).status_code == 404
    me = owner.client.get("/me", headers=owner.headers).json()["user"]["id"]
    r = outsider.client.patch(f"{url}/{me}", json={"role": "viewer"}, headers=h)
    assert r.status_code == 404
    assert outsider.client.delete(f"{url}/{me}", headers=h).status_code == 404
