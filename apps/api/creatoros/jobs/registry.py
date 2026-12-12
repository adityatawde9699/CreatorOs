from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from creatoros.jobs.context import JobContext

QUEUES = ("ai", "docs", "media", "analytics", "publish", "system")

Handler = Callable[["JobContext", dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class JobKind:
    name: str
    queue: str
    handler: Handler
    max_retries: int
    soft_time_limit_seconds: int
    # Commits its progress as it goes, so hitting the time limit retries (and continues).
    resumable: bool = False


_REGISTRY: dict[str, JobKind] = {}


def job_handler(
    name: str,
    *,
    queue: str,
    max_retries: int = 3,
    soft_time_limit_seconds: int = 3600,
    resumable: bool = False,
) -> Callable[[Handler], Handler]:
    if queue not in QUEUES:
        raise ValueError(f"unknown queue {queue}")

    def register(fn: Handler) -> Handler:
        if name in _REGISTRY:
            raise ValueError(f"job kind {name} registered twice")
        _REGISTRY[name] = JobKind(name, queue, fn, max_retries, soft_time_limit_seconds, resumable)
        return fn

    return register


def get_kind(name: str) -> JobKind:
    load_handlers()
    try:
        return _REGISTRY[name]
    except KeyError:
        raise ValueError(f"unknown job kind {name}") from None


def load_handlers() -> None:
    # Importing registers handlers via the decorator.
    from creatoros.jobs.handlers import (  # noqa: F401
        channel_labels,
        channel_sync,
        claims,
        clip_metadata,
        content,
        diagnostics,
        evaluation,
        inspect_file,
        media,
        moments,
        packaging,
        provider_test,
        render,
        sources,
        thumbnails,
        transcription,
        verification,
    )
