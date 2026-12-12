"""The YouTube connection against a scripted Google: PKCE, one-time browser-bound state,
encrypted tokens, refresh, sync, disconnect. No real Google account is used."""

import json
import logging
import uuid
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select

from creatoros.config import get_settings
from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.logs import _HideOAuthQuery
from creatoros.main import app
from creatoros.models import AuditLog, ChannelConnection, PerformanceSnapshot, ProcessingJob
from creatoros.youtube import client as yc
from creatoros.youtube import oauth, service
from tests.helpers import PASSWORD, Account, signup

TODAY = datetime.now(yc.PACIFIC).date()


class Google:
    """Enforces what Google enforces: the PKCE verifier must match the challenge."""

    def __init__(self) -> None:
        self.channel = "UC_one"
        self.scope = " ".join(oauth.SCOPES)
        self.challenge = ""
        self.refresh_ok = True
        self.revoked: list[str] = []
        self.expire_access = False
        self.fail: tuple[int, str] | None = None
        self.analytics_off = False
        self.analytics: list[dict[str, str]] = []
        self.videos = {"pub1": "public", "pub2": "public", "hid1": "private"}
        self.published = TODAY - timedelta(days=9)

    def __call__(self, r: httpx.Request) -> httpx.Response:
        url = str(r.url)
        if url.startswith(oauth.TOKEN_URL):
            f = {k: v[0] for k, v in parse_qs(r.content.decode()).items()}
            assert f["client_secret"] == "test-secret"
            if f["grant_type"] == "authorization_code":
                if oauth.challenge(f["code_verifier"]) != self.challenge:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                return httpx.Response(
                    200,
                    json={
                        "access_token": "at-1",
                        "expires_in": 3599,
                        "refresh_token": "rt-1",
                        "scope": self.scope,
                    },
                )
            if not self.refresh_ok:
                return httpx.Response(400, json={"error": "invalid_grant"})
            self.expire_access = False
            return httpx.Response(200, json={"access_token": "at-2", "expires_in": 3599})
        if url.startswith(oauth.REVOKE_URL):
            self.revoked.append(parse_qs(r.content.decode())["token"][0])
            return httpx.Response(200, json={})
        assert r.headers["Authorization"].startswith("Bearer at-")
        if self.expire_access:
            return httpx.Response(401, json={"error": {"errors": [{"reason": "authError"}]}})
        if self.fail:
            code, reason = self.fail
            return httpx.Response(code, json={"error": {"errors": [{"reason": reason}]}})
        q = dict(r.url.params)
        if "/channels" in url:
            return httpx.Response(200, json={"items": [{
                "id": self.channel, "snippet": {"title": "Field Notes"},
                "contentDetails": {"relatedPlaylists": {"uploads": "UU_one"}}}]})  # fmt: skip
        if "/playlistItems" in url:  # two pages
            ids = list(self.videos)
            page = ids[1:] if q.get("pageToken") else ids[:1]
            body: dict[str, Any] = {"items": [{"contentDetails": {"videoId": i}} for i in page]}
            if not q.get("pageToken") and len(ids) > 1:
                body["nextPageToken"] = "p2"
            return httpx.Response(200, json=body)
        if "/videos" in url:
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": i,
                            "snippet": {
                                "title": f"Video {i}",
                                "publishedAt": f"{self.published}T20:00:00Z",
                            },
                            "contentDetails": {"duration": "PT8M5S"},
                            "status": {"privacyStatus": self.videos[i]},
                        }
                        for i in q["id"].split(",")
                    ]
                },
            )
        assert url.startswith(yc.ANALYTICS)
        if self.analytics_off:
            return httpx.Response(
                403, json={"error": {"errors": [{"reason": "accessNotConfigured"}]}}
            )
        if "filters" not in q:  # the check at the start of every sync
            return httpx.Response(200, json={"columnHeaders": [{"name": "views"}], "rows": [[0]]})
        self.analytics.append(q)
        names = ["day", *q["metrics"].split(",")]
        d, rows = date.fromisoformat(q["startDate"]), []
        while d <= TODAY - timedelta(days=2):  # recent days aren't ready yet
            rows.append([d.isoformat(), *([60] * (len(names) - 1))])
            d += timedelta(days=1)
        return httpx.Response(200, json={"columnHeaders": [{"name": n} for n in names],
                                         "rows": rows})  # fmt: skip


@pytest.fixture
def google(monkeypatch: pytest.MonkeyPatch) -> Iterator[Google]:
    g = Google()
    s = get_settings()
    monkeypatch.setattr(s, "youtube_client_id", "test-client")
    monkeypatch.setattr(s, "youtube_client_secret", SecretStr("test-secret"))
    monkeypatch.setattr(oauth, "http", lambda: httpx.Client(transport=httpx.MockTransport(g)))
    yield g


def _start(a: Account, g: Google) -> str:
    r = a.client.post("/channel/connection/start", headers=a.headers)
    assert r.status_code == 200, r.text
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Path=/youtube/oauth" in cookie
    q = {k: v[0] for k, v in parse_qs(urlparse(r.json()["url"]).query).items()}
    assert q["code_challenge_method"] == "S256" and q["access_type"] == "offline"
    assert "test-secret" not in r.text
    g.challenge = q["code_challenge"]
    return q["state"]


def _back(c: TestClient, **params: str) -> str:
    r = c.get("/youtube/oauth/callback", params=params, follow_redirects=False)
    assert r.status_code == 303
    base, _, result = r.headers["location"].partition("?youtube=")
    assert base == f"{get_settings().web_origin}/channel"
    return result


def _connect(a: Account, g: Google) -> None:
    assert _back(a.client, state=_start(a, g), code="one-time") == "connected"


def _state(a: Account) -> dict[str, Any]:
    return dict(a.client.get("/channel/connection", headers=a.headers).json())


def test_connect_sync_and_disconnect(google: Google) -> None:
    a = signup(TestClient(app), "yt1@example.com")
    assert _state(a)["status"] == "none"
    _connect(a, google)
    s = _state(a)
    assert s["status"] == "active" and s["channel_title"] == "Field Notes"
    assert s["last_synced_at"] and s["sync_error"] is None

    ov = a.client.get("/channel", headers=a.headers).json()
    assert ov["channel"]["connected"] is True
    assert {v["external_id"] for v in ov["videos"]} == {
        "pub1",
        "pub2",
    }  # the private one isn't read
    v = ov["videos"][0]
    assert v["duration_seconds"] == 485 and v["published_at"] == google.published.isoformat()
    assert v["daily_days"] == 8 and v["at_age"]["views@7"] == 420
    assert v["at_age"]["watch_time_hours@7"] == 7  # 60 minutes a day

    # Tokens are encrypted at rest and appear nowhere a person or a log can read them.
    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(a.workspace_id))
        conn = db.scalars(select(ChannelConnection)).one()
        assert b"rt-1" not in conn.encrypted_refresh_token
        logged = [x.data for x in db.scalars(select(AuditLog))]
        jobs = [(x.input, x.output, x.error) for x in db.scalars(select(ProcessingJob))]
        everything = json.dumps([logged, jobs, ov, s], default=str)
    for secret in ("rt-1", "at-1", "at-2", "test-secret", "one-time"):
        assert secret not in everything

    # Another sync re-reads only the last week and changes nothing it already has.
    google.analytics.clear()
    assert a.client.post("/channel/connection/sync", headers=a.headers).status_code == 202
    assert {q["startDate"] for q in google.analytics} == {(TODAY - timedelta(days=7)).isoformat()}
    again = a.client.get("/channel", headers=a.headers).json()["videos"][0]
    assert again["at_age"] == v["at_age"] and again["daily_days"] == 8

    # A video made private loses its API data.
    google.videos["pub2"] = "private"
    a.client.post("/channel/connection/sync", headers=a.headers)
    left = a.client.get("/channel", headers=a.headers).json()["videos"]
    assert [x["external_id"] for x in left] == ["pub1"]

    r = a.client.delete("/channel/connection", headers=a.headers)
    assert r.json() == {"revoked_at_google": True} and google.revoked == ["rt-1"]
    assert _state(a)["status"] == "none"
    ov = a.client.get("/channel", headers=a.headers).json()
    assert ov["videos"] == [] and ov["channel"]["connected"] is False


def test_imported_numbers_survive_a_disconnect_and_api_wins_per_day(google: Google) -> None:
    a = signup(TestClient(app), "yt2@example.com")
    day = google.published.isoformat()
    csv = f"Video,Date,Views\npub1,{day},5\n"
    imp = a.client.post("/channel/imports", headers=a.headers,
                        json={"filename": "d.csv", "content": csv}).json()  # fmt: skip
    mapping = {"video_id": "Video", "date": "Date", "metrics": {"views": "Views"}}
    a.client.post(f"/channel/imports/{imp['id']}/apply", headers=a.headers,
                  json={"mapping": mapping})  # fmt: skip
    _connect(a, google)
    v = next(x for x in a.client.get("/channel", headers=a.headers).json()["videos"]
             if x["external_id"] == "pub1")  # fmt: skip
    assert v["at_age"]["views@7"] == 420  # 60 a day from YouTube, not the imported 5
    a.client.delete("/channel/connection", headers=a.headers)
    left = a.client.get("/channel", headers=a.headers).json()["videos"]
    assert [(x["external_id"], x["daily_days"]) for x in left] == [("pub1", 1)]
    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(a.workspace_id))
        assert {s.source for s in db.scalars(select(PerformanceSnapshot))} == {"user_import"}


def test_the_callback_refuses_replays_other_browsers_and_wrong_verifiers(google: Google) -> None:
    a = signup(TestClient(app), "yt3@example.com")
    assert _back(a.client, state="made-up", code="x") == "expired"
    # A consent link opened in someone else's browser can't attach their channel.
    assert _back(TestClient(app), state=_start(a, google), code="one-time") == "expired"
    state = _start(a, google)
    google.challenge = "someone-elses"
    assert _back(a.client, state=state, code="one-time") == "reconnect"
    state = _start(a, google)
    assert _back(a.client, state=state, error="access_denied") == "denied"
    assert _back(a.client, state=state, code="one-time") == "expired"  # already used
    google.scope = oauth.SCOPES[0]
    assert _back(a.client, state=_start(a, google), code="one-time") == "missing_scope"
    assert _state(a)["status"] == "none"
    google.scope = " ".join(oauth.SCOPES)
    _connect(a, google)
    google.channel = "UC_two"
    assert _back(a.client, state=_start(a, google), code="one-time") == "other_channel"
    assert _state(a)["channel_title"] == "Field Notes"


def test_expired_and_revoked_tokens(google: Google) -> None:
    a = signup(TestClient(app), "yt4@example.com")
    _connect(a, google)
    google.expire_access = True  # a 401 refreshes once and carries on
    a.client.post("/channel/connection/sync", headers=a.headers)
    assert _state(a)["sync_error"] is None and google.expire_access is False
    google.fail = (403, "quotaExceeded")
    a.client.post("/channel/connection/sync", headers=a.headers)
    assert "midnight Pacific" in _state(a)["sync_error"]
    google.fail, google.expire_access, google.refresh_ok = None, True, False
    a.client.post("/channel/connection/sync", headers=a.headers)
    s = _state(a)
    assert s["status"] == "reconnect" and "Reconnect" in s["sync_error"]
    assert a.client.post("/channel/connection/sync", headers=a.headers).status_code == 409
    google.expire_access, google.refresh_ok = False, True
    _connect(a, google)
    assert _state(a)["status"] == "active"


def test_an_empty_channel_and_a_disabled_api_are_reported(google: Google) -> None:
    a = signup(TestClient(app), "yt9@example.com")
    google.videos = {}
    _connect(a, google)
    s = _state(a)
    assert s["videos"] == 0 and s["last_synced_at"] and s["sync_error"] is None
    google.analytics_off = True  # must be reported even with no videos to ask about
    a.client.post("/channel/connection/sync", headers=a.headers)
    assert "YouTube Analytics API isn't enabled" in _state(a)["sync_error"]
    google.analytics_off, google.videos = False, {"pub1": "public"}
    a.client.post("/channel/connection/sync", headers=a.headers)
    s = _state(a)
    assert s["videos"] == 1 and s["sync_error"] is None


def test_the_schedule_syncs_only_what_is_due(google: Google) -> None:
    a = signup(TestClient(app), "yt5@example.com")
    _connect(a, google)
    assert service.start_due_syncs() == 0
    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(a.workspace_id))
        long_ago = datetime.now(yc.PACIFIC) - timedelta(days=2)
        conn = db.scalars(select(ChannelConnection)).one()
        conn.last_synced_at = long_ago
        db.get_one(ProcessingJob, conn.sync_job_id).created_at = long_ago
        db.commit()
    assert service.start_due_syncs() == 1


def test_owners_only_and_invisible_to_other_workspaces(google: Google) -> None:
    owner = signup(TestClient(app), "yt6@example.com")
    _connect(owner, google)
    other = signup(TestClient(app), "yt7@example.com", "Other")
    assert _state(other)["status"] == "none"
    for method, path in (("POST", "/channel/connection/sync"), ("DELETE", "/channel/connection")):
        assert other.client.request(method, path, headers=other.headers).status_code == 404
    c = owner.client
    c.post(f"/workspaces/{owner.workspace_id}/members", headers=owner.headers,
           json={"email": "yt7@example.com", "role": "editor"})  # fmt: skip
    t = c.post("/auth/login", json={"email": "yt7@example.com", "password": PASSWORD}).json()
    t = c.post("/auth/switch-workspace", json={"workspace_id": owner.workspace_id},
               headers={"Authorization": f"Bearer {t['access_token']}"}).json()  # fmt: skip
    h = {"Authorization": f"Bearer {t['access_token']}"}
    assert c.get("/channel/connection", headers=h).json()["status"] == "active"
    assert c.post("/channel/connection/start", headers=h).status_code == 403
    assert c.delete("/channel/connection", headers=h).status_code == 403


def test_unconfigured_servers_say_so() -> None:
    a = signup(TestClient(app), "yt8@example.com")
    assert _state(a)["configured"] is False  # also proves tests never see real credentials
    assert a.client.post("/channel/connection/start", headers=a.headers).status_code == 409


@pytest.mark.no_db
def test_small_parts() -> None:
    # The example pair from RFC 7636, appendix B.
    assert oauth.challenge("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk") == (
        "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    )
    assert yc.iso_duration("PT1H2M3S") == 3723 and yc.iso_duration("P1DT1S") == 86401
    assert yc.iso_duration("P0D") == 0 and yc.iso_duration("soon") is None
    assert yc.pacific_day("2026-12-12T05:00:00Z") == date(2026, 12, 11)
    path = "/youtube/oauth/callback?code=secret&state=s"
    rec = logging.LogRecord("uvicorn.access", 20, "", 0, '%s - "%s %s HTTP/%s" %d',
                            ("127.0.0.1", "GET", path, "1.1", 303), None)  # fmt: skip
    assert _HideOAuthQuery().filter(rec)
    assert "secret" not in rec.getMessage() and "/youtube/oauth/callback" in rec.getMessage()
