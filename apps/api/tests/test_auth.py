from datetime import UTC, datetime, timedelta

import jwt
from fastapi.testclient import TestClient

from creatoros.config import get_settings
from creatoros.main import app
from tests.helpers import PASSWORD, signup

REFRESH = "creatoros_refresh"


def test_signup_returns_access_token_and_httponly_refresh_cookie(client: TestClient) -> None:
    r = client.post(
        "/auth/signup",
        json={
            "email": "Ada@Example.com",
            "password": PASSWORD,
            "display_name": "Ada",
            "workspace_name": "Ada Lab",
        },
    )
    assert r.status_code == 201
    assert r.json()["role"] == "owner"
    cookie = r.headers["set-cookie"]
    assert (
        REFRESH in cookie
        and "HttpOnly" in cookie
        and "SameSite=strict" in cookie
        and "Path=/auth" in cookie
    )
    me = client.get("/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"}).json()
    assert me["user"]["email"] == "ada@example.com"  # normalised
    assert [w["name"] for w in me["workspaces"]] == ["Ada Lab"]
    assert "password" not in str(me)


def test_duplicate_email_is_rejected_case_insensitively(client: TestClient) -> None:
    signup(client, "dup@example.com")
    r = client.post(
        "/auth/signup",
        json={
            "email": "DUP@example.com",
            "password": PASSWORD,
            "display_name": "x",
            "workspace_name": "y",
        },
    )
    assert r.status_code == 409


def test_short_password_rejected(client: TestClient) -> None:
    r = client.post(
        "/auth/signup",
        json={
            "email": "a@example.com",
            "password": "short",
            "display_name": "x",
            "workspace_name": "y",
        },
    )
    assert r.status_code == 422


def test_login_failures_are_indistinguishable(client: TestClient) -> None:
    signup(client, "user@example.com")
    wrong_pw = client.post(
        "/auth/login", json={"email": "user@example.com", "password": "nope-nope-nope"}
    )
    no_user = client.post(
        "/auth/login", json={"email": "ghost@example.com", "password": "nope-nope-nope"}
    )
    assert wrong_pw.status_code == no_user.status_code == 401
    assert wrong_pw.json() == no_user.json()


def test_login_success(client: TestClient) -> None:
    acct = signup(client, "user@example.com")
    r = client.post("/auth/login", json={"email": "USER@example.com", "password": PASSWORD})
    assert r.status_code == 200
    assert r.json()["workspace_id"] == acct.workspace_id


def test_refresh_rotates_and_reuse_revokes_the_family() -> None:
    client = TestClient(app)
    signup(client, "rot@example.com")
    first = client.cookies[REFRESH]

    r = client.post("/auth/refresh")
    assert r.status_code == 200
    second = client.cookies[REFRESH]
    assert second != first

    # Replaying the rotated token (as a thief would) fails and kills the whole session family.
    client.cookies.clear()  # send only the replayed token
    client.cookies.set(REFRESH, first, path="/auth")
    assert client.post("/auth/refresh").status_code == 401
    client.cookies.clear()
    client.cookies.set(REFRESH, second, path="/auth")
    assert client.post("/auth/refresh").status_code == 401


def test_logout_revokes_refresh_token() -> None:
    client = TestClient(app)
    signup(client, "out@example.com")
    token = client.cookies[REFRESH]
    assert client.post("/auth/logout").status_code == 204
    client.cookies.clear()
    client.cookies.set(REFRESH, token, path="/auth")
    assert client.post("/auth/refresh").status_code == 401


def test_bad_tokens_are_rejected(client: TestClient) -> None:
    acct = signup(client, "tok@example.com")
    assert client.get("/me").status_code == 401
    assert client.get("/me", headers={"Authorization": "Bearer garbage"}).status_code == 401

    secret = get_settings().jwt_secret.get_secret_value()
    claims = jwt.decode(acct.token, secret, algorithms=["HS256"], issuer="creatoros")
    expired = {**claims, "exp": datetime.now(UTC) - timedelta(seconds=1)}
    forged = {**claims, "role": "owner"}
    tokens = {
        "expired": jwt.encode(expired, secret, algorithm="HS256"),
        "wrong_key": jwt.encode(forged, "x" * 48, algorithm="HS256"),
        "none_alg": jwt.encode(claims, key=None, algorithm="none"),
    }
    for name, token in tokens.items():
        r = client.get("/me", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 401, name


def test_create_and_switch_workspace(client: TestClient) -> None:
    acct = signup(client, "multi@example.com")
    created = client.post("/workspaces", json={"name": "Second"}, headers=acct.headers)
    assert created.status_code == 201
    switched = client.post(
        "/auth/switch-workspace", json={"workspace_id": created.json()["id"]}, headers=acct.headers
    )
    assert switched.status_code == 200
    me = client.get(
        "/me", headers={"Authorization": f"Bearer {switched.json()['access_token']}"}
    ).json()
    assert me["current_workspace_id"] == created.json()["id"]
    assert len(me["workspaces"]) == 2
