import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from creatoros.auth import passwords
from creatoros.config import Settings
from creatoros.db.base import uuid7

pytestmark = pytest.mark.no_db


def test_uuid7_is_version_7_and_time_ordered() -> None:
    ids = [uuid7() for _ in range(1000)]
    assert all(u.version == 7 and u.variant == "specified in RFC 4122" for u in ids)
    assert [u.int >> 80 for u in ids] == sorted(u.int >> 80 for u in ids)
    assert len(set(ids)) == 1000


def test_password_hashing_round_trip() -> None:
    h = passwords.hash_password("a long passphrase")
    assert h.startswith("$argon2id$")
    assert passwords.verify_password(h, "a long passphrase")
    assert not passwords.verify_password(h, "wrong")
    assert not passwords.verify_password(None, "anything")


def test_production_refuses_dev_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CREATOROS_JWT_SECRET", raising=False)
    with pytest.raises(ValidationError, match="JWT_SECRET"):
        Settings(env="prod")
    monkeypatch.delenv("CREATOROS_DATA_ENCRYPTION_KEYS", raising=False)
    with pytest.raises(ValidationError, match="DATA_ENCRYPTION_KEYS"):
        Settings(env="prod", jwt_secret="x" * 48)
    key = Fernet.generate_key().decode()
    with pytest.raises(ValidationError, match="COOKIE_SECURE"):
        Settings(env="prod", jwt_secret="x" * 48, data_encryption_keys=key)
    ok = Settings(env="prod", jwt_secret="x" * 48, data_encryption_keys=key, cookie_secure=True)
    assert ok.env == "prod"
