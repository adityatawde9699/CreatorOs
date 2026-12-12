import logging

# HTTP client libraries log full URLs at INFO. Presigned URLs are bearer credentials, and
# provider SDKs can log request details, so these stay at WARNING in the API and the workers.
NOISY = (
    "httpx",
    "httpx2",
    "httpcore",
    "anthropic",
    "openai",
    "google_genai",
    "botocore",
    "boto3",
    "urllib3",
)


def quiet_http_clients() -> None:
    for name in NOISY:
        logging.getLogger(name).setLevel(logging.WARNING)


class _HideOAuthQuery(logging.Filter):
    """The OAuth callback's query holds a one-time code: log the path without it."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                a.split("?", 1)[0] if isinstance(a, str) and "/oauth/callback?" in a else a
                for a in record.args
            )
        return True


def hide_oauth_codes() -> None:
    logging.getLogger("uvicorn.access").addFilter(_HideOAuthQuery())
