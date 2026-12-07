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
