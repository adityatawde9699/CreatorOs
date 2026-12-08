import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from creatoros.api.common import get_owned
from creatoros.api.sources import ChunkOut
from creatoros.auth.deps import WRITE_ROLES, CurrentPrincipal, Principal, TenantDb, require_role
from creatoros.claims import guardrails
from creatoros.claims import service as claims
from creatoros.models import (
    ClaimExtraction,
    EvidenceChunk,
    ExtractedClaim,
    SourceDocument,
    SourceStatus,
)

router = APIRouter(prefix="/sources", tags=["claims"])
Writer = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]
ClaimType = Literal["finding", "statistic", "definition", "causal", "limitation"]


class ModelInfo(BaseModel):
    provider: str
    provider_name: str
    model: str


class ExtractionOut(BaseModel):
    id: uuid.UUID
    status: str
    error: str | None
    provider: str | None
    model: str | None
    prompt_ref: str
    job_id: uuid.UUID | None
    chunks_total: int
    chunks_done: int
    chunks_skipped: int
    chunks_failed: int
    accepted_count: int
    rejected_count: int
    duplicate_count: int
    created_at: datetime
    finished_at: datetime | None


class QuotedNumber(BaseModel):
    text: str
    value: str
    unit: str | None


class ClaimOut(BaseModel):
    id: uuid.UUID
    extraction_id: uuid.UUID
    status: str
    rejection_reason: str | None
    rejection_explanation: str | None
    duplicate_of_id: uuid.UUID | None
    claim_type: str
    statement: str
    subject: str
    quote: str
    start_char: int | None
    end_char: int | None
    page: int | None
    value: str | None
    unit: str | None
    numbers: list[QuotedNumber]
    qualifiers: dict[str, str]
    confidence: str
    chunk: ChunkOut | None


class ClaimsPage(BaseModel):
    model: ModelInfo | None  # the model a new extraction would use; None if AI is off
    extraction: ExtractionOut | None  # the run these claims belong to
    extractions: list[ExtractionOut]  # every run on this source, newest first
    total: int
    claims: list[ClaimOut]


def _run_out(db: Session, run: ClaimExtraction) -> ExtractionOut:
    state, error = claims.effective_status(db, run)
    return ExtractionOut(
        id=run.id,
        status=state,
        error=error,
        provider=run.provider,
        model=run.model,
        prompt_ref=run.prompt_ref,
        job_id=run.job_id,
        chunks_total=run.chunks_total,
        chunks_done=run.chunks_done,
        chunks_skipped=run.chunks_skipped,
        chunks_failed=run.chunks_failed,
        accepted_count=run.accepted_count,
        rejected_count=run.rejected_count,
        duplicate_count=run.duplicate_count,
        created_at=run.created_at,
        finished_at=run.finished_at,
    )


def _claim_out(claim: ExtractedClaim, chunk: EvidenceChunk | None) -> ClaimOut:
    reason = claim.rejection_reason
    return ClaimOut(
        id=claim.id,
        extraction_id=claim.extraction_id,
        status=claim.status,
        rejection_reason=reason,
        rejection_explanation=guardrails.REASONS.get(reason) if reason else None,
        duplicate_of_id=claim.duplicate_of_id,
        claim_type=claim.claim_type,
        statement=claim.statement,
        subject=claim.subject,
        quote=claim.quote,
        start_char=claim.start_char,
        end_char=claim.end_char,
        page=claim.page,
        value=claim.value,
        unit=claim.unit,
        numbers=[QuotedNumber.model_validate(n) for n in claim.numbers],
        qualifiers={k: str(v) for k, v in claim.qualifiers.items()},
        confidence=claim.confidence,
        chunk=ChunkOut.model_validate(chunk) if chunk else None,
    )


def _model_info(db: Session, workspace_id: uuid.UUID) -> ModelInfo | None:
    provider = claims.llm_provider(db, workspace_id)
    if provider is None:
        return None
    return ModelInfo(
        provider=provider.spec.id, provider_name=provider.spec.name, model=provider.model
    )


@router.post("/{source_id}/claims/extract", status_code=status.HTTP_202_ACCEPTED)
def extract_claims(source_id: uuid.UUID, principal: Writer, db: TenantDb) -> ExtractionOut:
    """Start a new extraction run with the workspace's current model."""
    doc = get_owned(db, SourceDocument, source_id, principal)
    if doc.status != SourceStatus.READY or doc.chunk_count == 0:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only ready sources with text can be used.")
    if claims.llm_provider(db, principal.workspace_id) is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Enable AI and add a language model in Settings first."
        )
    current = claims.latest(db, doc)
    if current is not None and claims.effective_status(db, current)[0] in claims.ACTIVE:
        raise HTTPException(status.HTTP_409_CONFLICT, "Claims are already being extracted.")
    return _run_out(db, claims.start(db, doc, principal.user_id))


@router.get("/{source_id}/claims")
def list_claims(
    source_id: uuid.UUID,
    principal: CurrentPrincipal,
    db: TenantDb,
    extraction_id: uuid.UUID | None = None,
    claim_status: Annotated[
        Literal["accepted", "rejected", "duplicate"], Query(alias="status")
    ] = "accepted",
    claim_type: ClaimType | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> ClaimsPage:
    doc = get_owned(db, SourceDocument, source_id, principal)
    runs = list(
        db.scalars(
            select(ClaimExtraction)
            .where(ClaimExtraction.document_id == doc.id)
            .order_by(ClaimExtraction.created_at.desc())
        )
    )
    if extraction_id is None:
        run = runs[0] if runs else None
    else:
        run = next((r for r in runs if r.id == extraction_id), None)
        if run is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Extraction not found")
    found: list[ClaimOut] = []
    total = 0
    if run is not None:
        where = [ExtractedClaim.extraction_id == run.id, ExtractedClaim.status == claim_status]
        if claim_type is not None:
            where.append(ExtractedClaim.claim_type == claim_type)
        total = db.scalar(select(func.count()).select_from(ExtractedClaim).where(*where)) or 0
        rows = db.execute(
            select(ExtractedClaim, EvidenceChunk)
            .outerjoin(EvidenceChunk, EvidenceChunk.id == ExtractedClaim.chunk_id)
            .where(*where)
            .order_by(ExtractedClaim.start_char.nulls_last(), ExtractedClaim.ordinal)
            .offset(offset)
            .limit(limit)
        ).all()
        found = [_claim_out(c, chunk) for c, chunk in rows]
    return ClaimsPage(
        model=_model_info(db, principal.workspace_id),
        extraction=_run_out(db, run) if run else None,
        extractions=[_run_out(db, r) for r in runs],
        total=total,
        claims=found,
    )
