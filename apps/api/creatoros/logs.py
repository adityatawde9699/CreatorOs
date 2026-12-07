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
