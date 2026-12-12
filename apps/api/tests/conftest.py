import os

# Point everything at the isolated test database before any creatoros module reads settings.
os.environ.setdefault(
    "CREATOROS_DATABASE_URL",
    "postgresql+psycopg://creatoros_app:dev-app-password@127.0.0.1:5442/creatoros_test",
)
os.environ.setdefault(
    "CREATOROS_MIGRATION_DATABASE_URL",
    "postgresql+psycopg://creatoros:dev-only-password@127.0.0.1:5442/creatoros_test",
)
os.environ["CREATOROS_ENV"] = "test"
os.environ.update(
    {
        # Tests never use the real Google credentials a developer may have in .env.
        "CREATOROS_YOUTUBE_CLIENT_ID": "",
        "CREATOROS_YOUTUBE_CLIENT_SECRET": "",
        "CREATOROS_REDIS_URL": "redis://127.0.0.1:6390/15",
        "CREATOROS_S3_BUCKET": "creatoros-test",
        "CREATOROS_CELERY_EAGER": "true",
        "CREATOROS_MULTIPART_THRESHOLD_BYTES": str(6 * 1024 * 1024),
        "CREATOROS_MULTIPART_MIN_PART_BYTES": str(5 * 1024 * 1024),
        "CREATOROS_JOB_HEARTBEAT_SECONDS": "0.2",
        "CREATOROS_JOB_RETRY_BASE_SECONDS": "30",
    }
)

from collections.abc import Iterator
from pathlib import Path

import pytest
import redis
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text

from creatoros.db.base import Base
from creatoros.main import app

API_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def owner_engine() -> Iterator[Engine]:
    """Schema-owner connection: migrations, cleanup, and seeding that bypasses RLS."""
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(API_DIR / "migrations"))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    engine = create_engine(os.environ["CREATOROS_MIGRATION_DATABASE_URL"])
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def _bucket() -> None:
    from creatoros import storage

    storage.ensure_bucket()
    s3 = storage.client()
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=storage.bucket()):
        for obj in page.get("Contents", []):
            s3.delete_object(Bucket=storage.bucket(), Key=obj["Key"])


@pytest.fixture(autouse=True)
def _clean_db(request: pytest.FixtureRequest) -> Iterator[None]:
    if "no_db" in request.keywords:
        yield
        return
    engine: Engine = request.getfixturevalue("owner_engine")
    request.getfixturevalue("_bucket")
    redis.Redis.from_url(os.environ["CREATOROS_REDIS_URL"]).flushdb()
    yield
    # model_price holds migration-seeded reference data, not test state.
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables if t.name != "model_price")
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} CASCADE"))


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)
