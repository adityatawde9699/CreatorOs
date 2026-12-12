"""User-facing job error text. Messages are stored when a job fails; wording that has since
changed (a renamed settings page) is updated when it is shown, so old failures stay accurate."""

from typing import Any

from creatoros.models import ProcessingJob

_RENAMED = (
    ("Add one in Settings > AI providers.", "Add one under Manage > AI providers."),
    ("No llm provider is configured.", "No language model provider is configured."),
)


def current_wording(message: str) -> str:
    for old, new in _RENAMED:
        message = message.replace(old, new)
    return message


def error_message(job: ProcessingJob, default: str) -> str:
    message = (job.error or {}).get("message")
    return current_wording(message) if isinstance(message, str) and message else default


def error_payload(error: dict[str, Any] | None) -> dict[str, Any] | None:
    if not error or not isinstance(error.get("message"), str):
        return error
    return {**error, "message": current_wording(error["message"])}
