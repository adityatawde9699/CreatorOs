from functools import lru_cache

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Fernet key (urlsafe base64 of 32 bytes); dev/test only, rejected elsewhere.
_DEV_DATA_KEY = "ZGV2LW9ubHktZGF0YS1rZXktY2hhbmdlLW1lLTEyMzQ="
_DEV_JWT_SECRET = "dev-only-jwt-secret-change-me-0123456789abcdef"  # noqa: S105 - dev default, rejected outside dev


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CREATOROS_", env_file=".env", extra="ignore")

    env: str = "dev"
    # The API and workers connect as a non-superuser role so Postgres row-level security applies.
    database_url: str = (
        "postgresql+psycopg://creatoros_app:dev-app-password@127.0.0.1:5442/creatoros"
    )
    # Schema owner, used only by migrations.
    migration_database_url: str = (
        "postgresql+psycopg://creatoros:dev-only-password@127.0.0.1:5442/creatoros"
    )
    app_db_role: str = "creatoros_app"
    redis_url: str = "redis://127.0.0.1:6390/0"
    s3_endpoint: str = "http://127.0.0.1:9100"
    s3_access_key: str = "creatoros"
    s3_secret_key: SecretStr = SecretStr("dev-only-password")
    s3_bucket: str = "creatoros-dev"

    s3_region: str = "us-east-1"
    # Endpoint browsers use for presigned URLs, if different from the server-side endpoint.
    s3_public_endpoint: str | None = None
    web_origin: str = "http://localhost:3000"

    # Uploads
    multipart_threshold_bytes: int = 64 * 1024 * 1024
    multipart_min_part_bytes: int = 16 * 1024 * 1024
    presign_ttl_seconds: int = 3600
    download_ttl_seconds: int = 300
    # The player fetches byte ranges for as long as someone watches, so playback links live longer.
    playback_ttl_seconds: int = 3 * 3600
    max_document_bytes: int = 200 * 1024 * 1024
    max_image_bytes: int = 25 * 1024 * 1024
    max_media_bytes: int = 20 * 1024 * 1024 * 1024
    max_media_duration_seconds: int = 4 * 3600
    whisper_device: str = "auto"  # auto | cuda | cpu, for the local faster-whisper provider
    max_workspace_storage_bytes: int = 100 * 1024 * 1024 * 1024

    # Jobs
    celery_eager: bool = False  # tests only: run tasks inline
    job_heartbeat_seconds: float = 5.0
    job_stale_seconds: float = 60.0
    job_redispatch_seconds: float = 15 * 60.0
    job_maintenance_interval_seconds: float = 10.0
    job_retry_base_seconds: float = 10.0
    job_retry_max_seconds: float = 15 * 60.0

    # Login rate limit (per 15-minute window)
    login_attempts_per_email: int = 10
    login_attempts_per_ip: int = 50

    # AI providers. Platform API keys are read from CREATOROS_<PROVIDER>_API_KEY at call time.
    default_llm_provider: str | None = None
    default_llm_model: str | None = None
    default_embedding_provider: str | None = None
    default_embedding_model: str | None = None
    ai_request_timeout_seconds: float = 300.0
    ai_cache_ttl_seconds: int = 30 * 24 * 3600
    # Server-side refusal fallback for Claude models that support it (beta).
    anthropic_refusal_fallback: bool = True
    # Dev convenience: let the Anthropic SDK resolve credentials itself (`ant auth login`).
    anthropic_use_sdk_credentials: bool = False
    # Allow provider URLs on private/loopback networks (self-hosted models).
    # None means: allowed in dev/test only.
    allow_private_provider_urls: bool | None = None
    # YouTube connection (read-only). Both come from the operator's own Google Cloud project.
    youtube_client_id: str = ""
    youtube_client_secret: SecretStr = SecretStr("")
    youtube_redirect_uri: str = "http://localhost:8000/youtube/oauth/callback"

    # Comma-separated Fernet keys; the first encrypts, all decrypt (rotation).
    data_encryption_keys: SecretStr = SecretStr(_DEV_DATA_KEY)

    jwt_secret: SecretStr = SecretStr(_DEV_JWT_SECRET)
    access_token_ttl_seconds: int = 15 * 60
    refresh_token_ttl_seconds: int = 30 * 24 * 3600
    cookie_secure: bool = False

    @model_validator(mode="after")
    def _no_dev_secrets_outside_dev(self) -> "Settings":
        if self.env not in ("dev", "test"):
            if self.jwt_secret.get_secret_value() == _DEV_JWT_SECRET:
                raise ValueError("CREATOROS_JWT_SECRET must be set outside dev/test")
            if self.data_encryption_keys.get_secret_value() == _DEV_DATA_KEY:
                raise ValueError("CREATOROS_DATA_ENCRYPTION_KEYS must be set outside dev/test")
            if not self.cookie_secure:
                raise ValueError("CREATOROS_COOKIE_SECURE must be true outside dev/test")
        return self

    @property
    def private_provider_urls_allowed(self) -> bool:
        if self.allow_private_provider_urls is not None:
            return self.allow_private_provider_urls
        return self.env in ("dev", "test")


@lru_cache
def get_settings() -> Settings:
    return Settings()
