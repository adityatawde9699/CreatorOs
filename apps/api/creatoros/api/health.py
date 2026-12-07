import boto3
import redis
from botocore.config import Config
from fastapi import APIRouter, Response
from sqlalchemy import create_engine, text

from creatoros.config import get_settings

router = APIRouter(tags=["health"])


def _check_db() -> None:
    engine = create_engine(get_settings().database_url, connect_args={"connect_timeout": 2})
    try:
        with engine.connect() as c:
            c.execute(text("select 1"))
    finally:
        engine.dispose()


def _check_redis() -> None:
    redis.Redis.from_url(get_settings().redis_url, socket_connect_timeout=2).ping()


def _check_s3() -> None:
    s = get_settings()
    boto3.client(
        "s3",
        endpoint_url=s.s3_endpoint,
        aws_access_key_id=s.s3_access_key,
        aws_secret_access_key=s.s3_secret_key.get_secret_value(),
        config=Config(connect_timeout=2, retries={"max_attempts": 1}),
    ).list_buckets()


@router.get("/healthz")
def liveness() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz")
def readiness(response: Response) -> dict[str, object]:
    results: dict[str, str] = {}
    for name, check in (
        ("postgres", _check_db),
        ("redis", _check_redis),
        ("object_store", _check_s3),
    ):
        try:
            check()
            results[name] = "ok"
        except Exception as exc:  # noqa: BLE001 - report the class only; messages may contain credentials
            results[name] = f"error: {type(exc).__name__}"
    ready = all(v == "ok" for v in results.values())
    if not ready:
        response.status_code = 503
    return {"status": "ready" if ready else "degraded", "checks": results}
