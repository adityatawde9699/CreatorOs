import hashlib
import logging
from functools import lru_cache

import redis

from creatoros.config import get_settings

log = logging.getLogger(__name__)
WINDOW_SECONDS = 15 * 60


@lru_cache
def _redis() -> "redis.Redis":
    return redis.Redis.from_url(
        get_settings().redis_url, socket_timeout=1, socket_connect_timeout=1
    )


def _hit(key: str) -> int:
    pipe = _redis().pipeline()
    pipe.incr(key)
    pipe.expire(key, WINDOW_SECONDS, nx=True)
    count, _ = pipe.execute()
    return int(count)


def login_allowed(email: str, ip: str | None) -> bool:
    """Fixed-window limit on login attempts per email and per IP.

    Fails open if Redis is unavailable (logged): an outage must not lock everyone out.
    """
    s = get_settings()
    email_key = "rl:login:email:" + hashlib.sha256(email.strip().lower().encode()).hexdigest()
    try:
        if _hit(email_key) > s.login_attempts_per_email:
            return False
        return not (ip and _hit(f"rl:login:ip:{ip}") > s.login_attempts_per_ip)
    except redis.RedisError:
        log.warning("login rate limiter unavailable; allowing attempt")
        return True
