"""Claim extraction job: passages → model candidates → guardrails → deduplication."""

import uuid
from typing import Any

from sqlalchemy import select

from creatoros.ai.gateway import AIGateway
from creatoros.claims import extraction
from creatoros.claims import service as claims
from creatoros.jobs.context import JobContext
from creatoros.jobs.errors import JobError
from creatoros.jobs.registry import job_handler
from creatoros.models import (
    ClaimExtraction,
    ClaimStatus,
    EvidenceChunk,
    ExtractionStatus,
    SourceDocument,
    SourceStatus,
)


def _summary(run: ClaimExtraction) -> dict[str, Any]:
    return {
        "status": run.status,
        "accepted": run.accepted_count,
        "rejected": run.rejected_count,
        "duplicates": run.duplicate_count,
        "passages": run.chunks_total,
        "passages_skipped": run.chunks_skipped,
        "passages_failed": run.chunks_failed,
        "provider": run.provider,
        "model": run.model,
        "prompt": run.prompt_ref,
    }


@job_handler(
    "claims.extract", queue="ai", max_retries=3, soft_time_limit_seconds=3600, resumable=True
)
def extract_claims(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    """Resumable: each batch commits its claims together with `next_ordinal`."""
    run = ctx.db.get(ClaimExtraction, uuid.UUID(params["extraction_id"]))
    if run is None:
        raise JobError("This extraction no longer exists (the source was re-processed or deleted).")
    if run.status == ExtractionStatus.COMPLETED:
        return _summary(run)
    doc = ctx.db.get(SourceDocument, run.document_id)
    if doc is None or doc.status != SourceStatus.READY:
        raise JobError("The source is not ready.")

    gateway = AIGateway(ctx.db, doc.workspace_id, job_id=ctx.job_id)
    provider = gateway.resolve("llm")
    if run.provider is not None and (run.provider, run.model) != (provider.spec.id, provider.model):
        # Resuming with a different model would mix two models' claims in one run.
        raise JobError(
            f"The workspace's model changed from {run.provider} {run.model}; "
            "start a new extraction instead."
        )
    run.provider, run.model = provider.spec.id, provider.model
    run.status = ExtractionStatus.RUNNING
    ctx.db.commit()

    every = list(
        ctx.db.scalars(
            select(EvidenceChunk)
            .where(EvidenceChunk.document_id == doc.id)
            .order_by(EvidenceChunk.ordinal)
        )
    )
    run.chunks_total = len(every)
    run.chunks_skipped = sum(extraction.skipped(c) for c in every)
    todo = [c for c in every if c.ordinal >= run.next_ordinal and not extraction.skipped(c)]
    ctx.progress(run.chunks_done / max(1, run.chunks_total), step="extracting claims")

    next_claim = run.accepted_count + run.rejected_count
    for batch in extraction.batches(todo):
        result = extraction.extract_batch(
            gateway, doc, batch, extraction_id=run.id, first_ordinal=next_claim
        )
        ctx.db.add_all(result.claims)
        next_claim += len(result.claims)
        run.rejected_count += sum(c.status == ClaimStatus.REJECTED for c in result.claims)
        run.accepted_count += sum(c.status == ClaimStatus.ACCEPTED for c in result.claims)
        run.chunks_failed += result.failed_chunks
        run.next_ordinal = batch[-1].ordinal + 1
        run.chunks_done = run.next_ordinal  # ordinals run 0..n-1 in document order
        ctx.db.commit()
        ctx.progress(run.chunks_done / max(1, run.chunks_total))

    run.next_ordinal = run.chunks_done = run.chunks_total
    attempted = run.chunks_total - run.chunks_skipped
    if attempted and run.chunks_failed == attempted:
        run.status = ExtractionStatus.FAILED
        run.error = "The model's output could not be read for any passage."
        ctx.db.commit()
        raise JobError(run.error)
    ctx.progress(0.99, step="removing duplicates")
    claims.finish(ctx.db, run)
    ctx.db.commit()
    return _summary(run)
