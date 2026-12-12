"""Starting extraction runs, reporting their state, and the final deduplication pass."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from creatoros.ai.errors import ProviderNotConfiguredError
from creatoros.ai.gateway import AIGateway, ResolvedProvider
from creatoros.claims import dedup, extraction, numbers
from creatoros.jobs import messages as job_messages
from creatoros.jobs import service as jobs
from creatoros.models import (
    ClaimExtraction,
    ClaimStatus,
    EvidenceChunk,
    ExtractedClaim,
    ExtractionStatus,
    JobStatus,
    ProcessingJob,
    SourceDocument,
    Workspace,
)

ACTIVE = (ExtractionStatus.QUEUED, ExtractionStatus.RUNNING)


def llm_provider(db: Session, workspace_id: uuid.UUID) -> ResolvedProvider | None:
    """The workspace's LLM, or None if AI is off or no model is configured."""
    workspace = db.get(Workspace, workspace_id)
    if workspace is None or not workspace.ai_enabled:
        return None
    try:
        return AIGateway(db, workspace_id).resolve("llm")
    except ProviderNotConfiguredError:
        return None


def latest(db: Session, doc: SourceDocument) -> ClaimExtraction | None:
    return db.scalar(
        select(ClaimExtraction)
        .where(ClaimExtraction.document_id == doc.id)
        .order_by(ClaimExtraction.created_at.desc())
        .limit(1)
    )


def effective_status(db: Session, run: ClaimExtraction) -> tuple[str, str | None]:
    """The run's status, accounting for a job that failed or was cancelled before the
    handler could record it."""
    if run.status in ACTIVE and run.job_id:
        job = db.get(ProcessingJob, run.job_id)
        if job is not None and job.status == JobStatus.FAILED:
            return ExtractionStatus.FAILED, job_messages.error_message(job, "Extraction failed.")
        if job is not None and job.status == JobStatus.CANCELLED:
            return ExtractionStatus.FAILED, "Extraction was cancelled."
    return run.status, run.error


def start(db: Session, doc: SourceDocument, user_id: uuid.UUID) -> ClaimExtraction:
    run = ClaimExtraction(
        workspace_id=doc.workspace_id,
        document_id=doc.id,
        created_by=user_id,
        status=ExtractionStatus.QUEUED,
        prompt_ref=extraction.prompt().ref,
        chunks_total=db.scalar(select(func.count()).where(EvidenceChunk.document_id == doc.id))
        or 0,
    )
    db.add(run)
    db.commit()  # the worker must see the run before the job message arrives
    job = jobs.submit(
        db,
        workspace_id=doc.workspace_id,
        kind="claims.extract",
        input={"extraction_id": str(run.id)},
        created_by=user_id,
    )
    run.job_id = job.id
    db.commit()
    db.refresh(run)
    return run


def finish(db: Session, run: ClaimExtraction) -> None:
    """Mark near-duplicates among accepted claims and record the counts. Idempotent: it
    recomputes from scratch, so a retry after a crash gives the same result."""
    db.execute(
        update(ExtractedClaim)
        .where(
            ExtractedClaim.extraction_id == run.id,
            ExtractedClaim.status == ClaimStatus.DUPLICATE,
        )
        .values(status=ClaimStatus.ACCEPTED, duplicate_of_id=None)
    )
    accepted = list(
        db.scalars(
            select(ExtractedClaim)
            .join(EvidenceChunk, EvidenceChunk.id == ExtractedClaim.chunk_id)
            .where(
                ExtractedClaim.extraction_id == run.id,
                ExtractedClaim.status == ClaimStatus.ACCEPTED,
            )
            .order_by(ExtractedClaim.start_char, ExtractedClaim.ordinal)
        )
    )
    items = [
        dedup.Item(
            key=c.id,
            statement=c.statement,
            values=frozenset(_values(c)),
            span=(c.start_char, c.end_char)
            if c.start_char is not None and c.end_char is not None
            else None,
        )
        for c in accepted
    ]
    by_id = {c.id: c for c in accepted}
    for dup, original in dedup.find_duplicates(items).items():
        by_id[dup].status = ClaimStatus.DUPLICATE
        by_id[dup].duplicate_of_id = original
    db.flush()
    counts = dict(
        db.execute(
            select(ExtractedClaim.status, func.count())
            .where(ExtractedClaim.extraction_id == run.id)
            .group_by(ExtractedClaim.status)
        ).all()
    )
    run.accepted_count = counts.get(ClaimStatus.ACCEPTED, 0)
    run.rejected_count = counts.get(ClaimStatus.REJECTED, 0)
    run.duplicate_count = counts.get(ClaimStatus.DUPLICATE, 0)
    run.status = ExtractionStatus.COMPLETED
    run.finished_at = datetime.now(UTC)


def _values(claim: ExtractedClaim) -> list[Decimal]:
    return [n.value for n in numbers.extract(claim.statement)] + (
        [Decimal(claim.value)] if claim.value else []
    )
