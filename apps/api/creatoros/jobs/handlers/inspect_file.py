import hashlib
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from creatoros import storage
from creatoros.files import policy
from creatoros.jobs.context import JobContext
from creatoros.jobs.errors import JobError
from creatoros.jobs.registry import job_handler
from creatoros.models import FilePurpose, FileStatus, StoredFile, UsageRecord


@job_handler("file.inspect", queue="docs", max_retries=3, soft_time_limit_seconds=3600)
def inspect_file(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    """Confirm an upload's size and type, and hash it, streaming (never fully in memory).

    Idempotent: re-running on an already verified/rejected file returns its recorded result.
    """
    file = ctx.db.get(StoredFile, uuid.UUID(params["file_id"]))
    if file is None:
        raise JobError("File not found")
    if file.status in (FileStatus.VERIFIED, FileStatus.REJECTED):
        return {"status": file.status, "sha256": file.sha256, "reason": file.rejection_reason}
    if file.status != FileStatus.UPLOADED:
        raise JobError(f"File is {file.status}, not uploaded")

    info = storage.head(file.storage_key)
    if info is None:
        return _reject(ctx, file, "No data was received for this upload.")
    if info.size != file.size_bytes:
        return _reject(ctx, file, "Uploaded size does not match the declared size.")

    canonical = policy.content_type_for(FilePurpose(file.purpose), file.filename)
    assert canonical is not None  # checked when the upload was created
    digest = hashlib.sha256()
    head = b""
    done = 0
    ctx.progress(0.0, step="hashing")
    for chunk in storage.iter_object(file.storage_key):
        if len(head) < policy.SNIFF_BYTES:
            head += chunk[: policy.SNIFF_BYTES - len(head)]
            if len(head) >= policy.SNIFF_BYTES or done + len(chunk) == file.size_bytes:
                ok, detected = policy.sniff(canonical, head)
                if not ok:
                    return _reject(ctx, file, "File contents do not match its type.", detected)
                file.detected_content_type = detected
        digest.update(chunk)
        done += len(chunk)
        ctx.progress(done / file.size_bytes)
    if len(head) < policy.SNIFF_BYTES and file.detected_content_type is None:
        ok, detected = policy.sniff(canonical, head)
        if not ok:
            return _reject(ctx, file, "File contents do not match its type.", detected)
        file.detected_content_type = detected

    file.sha256 = digest.hexdigest()
    file.status = FileStatus.VERIFIED
    ctx.db.add(
        UsageRecord(
            workspace_id=file.workspace_id,
            job_id=ctx.job_id,
            capability="storage",
            provider="s3",
            operation="file.stored",
            units=Decimal(file.size_bytes),
            unit_type="bytes",
        )
    )
    return {"status": file.status, "sha256": file.sha256, "detected": file.detected_content_type}


def _reject(
    ctx: JobContext, file: StoredFile, reason: str, detected: str | None = None
) -> dict[str, Any]:
    storage.delete(file.storage_key)  # don't keep bytes that failed validation
    file.status = FileStatus.REJECTED
    file.rejection_reason = reason
    file.detected_content_type = detected
    file.completed_at = file.completed_at or datetime.now(UTC)
    return {"status": file.status, "reason": reason, "detected": detected}
