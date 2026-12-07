"""Provider failures mapped onto job semantics: JobError = permanent, user-visible;
RetryableJobError = transient, retried by the job system with backoff."""

import logging

from creatoros.jobs.errors import JobError, RetryableJobError

log = logging.getLogger(__name__)


class AIDisabledError(JobError):
    pass


class ProviderNotConfiguredError(JobError):
    pass


class BudgetExceededError(JobError):
    pass


class ProviderAuthError(JobError):
    pass


class ProviderBillingError(JobError):
    pass


class ProviderRequestError(JobError):
    pass


class ProviderOutputError(JobError):
    pass


class ProviderUnavailableError(RetryableJobError):
    pass


def from_status(
    provider_name: str, status: int | None, error_type: str | None, detail: str | None = None
) -> JobError | RetryableJobError:
    """Classify an HTTP-status failure. Provider messages are logged, not shown to users."""
    if detail:
        log.warning("%s error %s %s: %s", provider_name, status, error_type, detail[:300])
    label = f"{provider_name} returned HTTP {status}" + (f" ({error_type})" if error_type else "")
    if status in (401, 403):
        return ProviderAuthError(f"{provider_name} rejected the API key or its permissions.")
    if status == 402:
        return ProviderBillingError(f"{provider_name} reported a billing problem with the account.")
    if status in (408, 409, 425, 429) or (status is not None and status >= 500):
        return ProviderUnavailableError(f"{label}; will retry.")
    if status == 404:
        return ProviderRequestError(f"{provider_name} does not recognise this model or endpoint.")
    return ProviderRequestError(f"{label}. The request was not accepted.")
