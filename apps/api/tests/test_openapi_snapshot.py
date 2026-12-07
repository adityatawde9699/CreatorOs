"""The web client's types are generated from apps/web/openapi.json; it must match the API."""

from pathlib import Path

import pytest

from creatoros.cli import openapi_json

SNAPSHOT = Path(__file__).resolve().parents[2] / "web" / "openapi.json"


@pytest.mark.no_db
def test_web_openapi_snapshot_is_current() -> None:
    assert SNAPSHOT.exists(), "run: cd apps/web && npm run gen:api"
    assert SNAPSHOT.read_text() == openapi_json(), "API changed: cd apps/web && npm run gen:api"
