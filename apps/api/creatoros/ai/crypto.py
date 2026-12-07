"""Encryption at rest for workspace-supplied secrets (e.g. provider API keys)."""

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from creatoros.config import get_settings


def _fernet() -> MultiFernet:
    keys = [k.strip() for k in get_settings().data_encryption_keys.get_secret_value().split(",")]
    return MultiFernet([Fernet(k) for k in keys if k])


def encrypt_secret(value: str) -> bytes:
    return _fernet().encrypt(value.encode())


def decrypt_secret(token: bytes) -> str:
    try:
        return _fernet().decrypt(token).decode()
    except InvalidToken:
        raise ValueError("Stored secret cannot be decrypted with the configured keys") from None
