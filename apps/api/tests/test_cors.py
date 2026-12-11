"""The browser calls the API from another origin: every method a route uses must pass the
CORS preflight, or that action fails in the web app while the API tests still pass."""

import pytest
from fastapi.testclient import TestClient

from creatoros.config import get_settings
from creatoros.main import app

USED = sorted({m.upper() for ops in app.openapi()["paths"].values() for m in ops})


@pytest.mark.parametrize("method", USED)
def test_preflight_allows_every_method_the_api_uses(method: str) -> None:
    r = TestClient(app).options(
        "/health",
        headers={
            "Origin": get_settings().web_origin,
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    assert r.status_code == 200, f"{method}: {r.status_code} {r.text}"
    assert method in r.headers["access-control-allow-methods"]
