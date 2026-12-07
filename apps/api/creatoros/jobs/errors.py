class JobError(Exception):
    """Permanent failure with a message safe to show the user."""


class RetryableJobError(Exception):
    """Transient failure; the job is retried with backoff until max_retries."""


class JobCancelledError(Exception):
    """Raised inside a handler when cancellation was requested."""
