import pytest
from fastapi.testclient import TestClient

from creatoros.api import health
from creatoros.main import app

client = TestClient(app)


@pytest.mark.no_db
def test_liveness():
    assert client.get("/healthz").json() == {"status": "ok"}


@pytest.mark.no_db
def test_readiness_reports_failures_without_leaking_details(monkeypatch):
    def boom():
        raise RuntimeError("password=secret")

    monkeypatch.setattr(health, "_check_db", lambda: None)
    monkeypatch.setattr(health, "_check_redis", boom)
    monkeypatch.setattr(health, "_check_s3", lambda: None)
    r = client.get("/readyz")
    assert r.status_code == 503
    assert r.json()["checks"]["redis"] == "error: RuntimeError"
    assert "secret" not in r.text


def test_cors_allows_only_the_web_origin(client: TestClient) -> None:
    def preflight(origin: str) -> dict[str, str]:
        r = client.options(
            "/auth/refresh",
            headers={"Origin": origin, "Access-Control-Request-Method": "POST"},
        )
        return dict(r.headers)

    ok = preflight("http://localhost:3000")
    assert ok["access-control-allow-origin"] == "http://localhost:3000"
    assert ok["access-control-allow-credentials"] == "true"
    assert "access-control-allow-origin" not in preflight("https://evil.example")


@pytest.mark.no_db
def test_database_outage_is_a_readable_503(monkeypatch):
    from sqlalchemy.exc import OperationalError

    from creatoros.api import auth
    from creatoros.config import get_settings

    def down(*args: object, **kwargs: object) -> None:
        raise OperationalError("SELECT 1", {}, Exception("password=secret refused"))

    monkeypatch.setattr(auth.service, "authenticate", down)
    origin = get_settings().web_origin
    r = client.post(
        "/auth/login",
        json={"email": "a@example.com", "password": "x" * 12},
        headers={"Origin": origin},
    )
    assert r.status_code == 503
    assert r.json() == {"detail": "Database unavailable. Try again shortly."}
    assert r.headers["access-control-allow-origin"] == origin
    assert "secret" not in r.text
