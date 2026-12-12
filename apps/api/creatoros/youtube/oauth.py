"""Google OAuth for a read-only YouTube connection: authorization code with PKCE, a one-time
state bound to the browser that started it, encrypted tokens, refresh and revocation.

Error messages never contain codes, tokens or the client secret."""

import base64
import hashlib
import json
import secrets
import uuid
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx

from creatoros import ratelimit
from creatoros.ai.crypto import decrypt_secret, encrypt_secret
from creatoros.config import get_settings

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 -- an address, not a secret
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
SCOPES = (
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
)
STATE_SECONDS = 10 * 60
TIMEOUT = httpx.Timeout(30, connect=10)


class OAuthError(Exception):
    """A failure with a short code the web app turns into words."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ReconnectNeededError(OAuthError):
    def __init__(self) -> None:
        super().__init__("reconnect")


class GoogleUnavailableError(OAuthError):
    def __init__(self) -> None:
        super().__init__("google_unavailable")


@dataclass(frozen=True)
class Pending:
    workspace_id: uuid.UUID
    user_id: uuid.UUID
    verifier: str


@dataclass(frozen=True)
class Tokens:
    access_token: str
    expires_in: int
    refresh_token: str | None
    scopes: tuple[str, ...]


def http() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT)


def configured() -> bool:
    s = get_settings()
    return bool(s.youtube_client_id and s.youtube_client_secret.get_secret_value())


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def start(workspace_id: uuid.UUID, user_id: uuid.UUID) -> tuple[str, str]:
    """(consent URL, browser key). The browser key goes in an HttpOnly cookie: the callback
    must come from the browser that started, so a consent link sent to someone else is useless."""
    state, browser, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    record = {
        "workspace_id": str(workspace_id),
        "user_id": str(user_id),
        "browser": _sha(browser),
        "verifier": encrypt_secret(verifier).decode(),
    }
    ratelimit._redis().set(f"yt:oauth:{_sha(state)}", json.dumps(record), ex=STATE_SECONDS)
    s = get_settings()
    query = {
        "client_id": s.youtube_client_id,
        "redirect_uri": s.youtube_redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent",  # a refresh token is only issued with consent
        "state": state,
        "code_challenge": challenge(verifier),
        "code_challenge_method": "S256",
    }
    return f"{AUTH_URL}?{urlencode(query)}", browser


def take_state(state: str, browser: str | None) -> Pending:
    """Redeem a state once. Unknown, expired, reused or from another browser: refused."""
    raw: Any = ratelimit._redis().getdel(f"yt:oauth:{_sha(state)}")
    if raw is None or not browser:
        raise OAuthError("expired")
    record = json.loads(raw)
    if not secrets.compare_digest(record["browser"], _sha(browser)):
        raise OAuthError("expired")
    return Pending(
        uuid.UUID(record["workspace_id"]),
        uuid.UUID(record["user_id"]),
        decrypt_secret(record["verifier"].encode()),
    )


def _token_call(form: dict[str, str]) -> dict[str, Any]:
    s = get_settings()
    form |= {
        "client_id": s.youtube_client_id,
        "client_secret": s.youtube_client_secret.get_secret_value(),
    }
    try:
        with http() as c:
            r = c.post(TOKEN_URL, data=form)
    except httpx.HTTPError:
        raise GoogleUnavailableError from None
    if r.status_code >= 500 or r.status_code == 429:
        raise GoogleUnavailableError
    try:
        body = r.json()
    except ValueError:
        raise GoogleUnavailableError from None
    if r.status_code != 200:
        error = body.get("error") if isinstance(body, dict) else None
        if error == "invalid_grant":
            raise ReconnectNeededError
        raise OAuthError("bad_client" if error == "invalid_client" else "refused")
    return dict(body)


def _tokens(body: dict[str, Any]) -> Tokens:
    return Tokens(
        access_token=str(body["access_token"]),
        expires_in=int(body.get("expires_in", 3600)),
        refresh_token=body.get("refresh_token"),
        scopes=tuple(str(body.get("scope", "")).split()),
    )


def exchange(code: str, verifier: str) -> Tokens:
    t = _tokens(
        _token_call(
            {
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": get_settings().youtube_redirect_uri,
            }
        )
    )
    if not set(SCOPES) <= set(t.scopes):
        raise OAuthError("missing_scope")  # a box was unticked on Google's screen
    if not t.refresh_token:
        raise OAuthError("no_refresh_token")
    return t


def refresh(refresh_token: str) -> Tokens:
    return _tokens(_token_call({"grant_type": "refresh_token", "refresh_token": refresh_token}))


def revoke(token: str) -> bool:
    """True if Google confirmed. An already invalid token also counts as revoked."""
    try:
        with http() as c:
            r = c.post(REVOKE_URL, data={"token": token})
    except httpx.HTTPError:
        return False
    return r.status_code in (200, 400)
