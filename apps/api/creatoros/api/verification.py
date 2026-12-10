import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from creatoros.api.claims import ModelInfo, _model_info
from creatoros.api.common import get_owned
from creatoros.api.content import _job_failure, _need_model
from creatoros.auth.deps import WRITE_ROLES, CurrentPrincipal, Principal, TenantDb, require_role
from creatoros.models.content import ContentProject, GeneratedContent, RunStatus
from creatoros.models.verification import VerificationRun, VerifiedClaim
from creatoros.verification import service as verification

router = APIRouter(prefix="/projects", tags=["verification"])
Writer = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]


class VerificationRunOut(BaseModel):
    id: uuid.UUID
    content_id: uuid.UUID
    status: str
    error: str | None
    provider: str | None
    model: str | None
    prompt_ref: str | None
    counts: dict[str, int]
    overridden: int
    sentences_total: int
    sentences_done: int
    sentences_flagged: int  # sentences whose text fails a code check
    search_mode: str | None
    job_id: uuid.UUID | None
    created_at: datetime
    finished_at: datetime | None


class CheckOut(BaseModel):
    kind: str
    detail: str
    effect: str


class SentenceOut(BaseModel):
    index: int
    start: int
    end: int
    status: str  # pending | checked | no_claims | question | failed
    checks: list[CheckOut] = []  # code checks on the sentence as written


class EvidenceOut(BaseModel):
    id: str
    kind: str  # claim | passage
    claim_number: int | None
    claim_id: uuid.UUID | None
    chunk_id: uuid.UUID | None
    document_id: uuid.UUID
    document_title: str
    page: int | None
    statement: str | None
    quote: str | None
    context: str


class VerifiedClaimOut(BaseModel):
    id: uuid.UUID
    sentence_index: int
    sentence_start: int
    sentence_end: int
    text: str
    verdict: str
    judge_verdict: str | None
    rationale: str
    evidence_ids: list[str]
    evidence: list[EvidenceOut]
    checks: list[CheckOut]


class VerificationPage(BaseModel):
    model: ModelInfo | None
    run: VerificationRunOut | None
    runs: list[VerificationRunOut]
    sentences: list[SentenceOut]
    claims: list[VerifiedClaimOut]


def _content(
    db: Session, project_id: uuid.UUID, content_id: uuid.UUID, principal: Principal
) -> GeneratedContent:
    project = get_owned(db, ContentProject, project_id, principal)
    item = get_owned(db, GeneratedContent, content_id, principal)
    if item.project_id != project.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Content not found")
    return item


def _run_out(db: Session, run: VerificationRun) -> VerificationRunOut:
    state, error = run.status, run.error
    if state in verification.ACTIVE:
        failure = _job_failure(db, run.job_id)
        if failure:
            state, error = RunStatus.FAILED, failure
    return VerificationRunOut(
        id=run.id,
        content_id=run.content_id,
        status=state,
        error=error,
        provider=run.provider,
        model=run.model,
        prompt_ref=run.prompt_ref,
        counts=run.counts,
        overridden=run.overridden,
        sentences_total=len(run.sentences),
        sentences_done=run.sentences_done,
        sentences_flagged=sum(1 for s in run.sentences if s.get("checks")),
        search_mode=run.search_mode,
        job_id=run.job_id,
        created_at=run.created_at,
        finished_at=run.finished_at,
    )


@router.post(
    "/{project_id}/contents/{content_id}/verifications", status_code=status.HTTP_202_ACCEPTED
)
def start_verification(
    project_id: uuid.UUID, content_id: uuid.UUID, principal: Writer, db: TenantDb
) -> VerificationRunOut:
    """Check every factual claim in a draft against its evidence (a background job)."""
    item = _content(db, project_id, content_id, principal)
    _need_model(db, principal.workspace_id)
    try:
        return _run_out(db, verification.start(db, item, principal.user_id))
    except verification.VerificationError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None


@router.get("/{project_id}/contents/{content_id}/verifications")
def get_verification(
    project_id: uuid.UUID,
    content_id: uuid.UUID,
    principal: CurrentPrincipal,
    db: TenantDb,
    run_id: Annotated[uuid.UUID | None, Query()] = None,
) -> VerificationPage:
    """A draft's latest verification (or the run given), with every checked claim."""
    item = _content(db, project_id, content_id, principal)
    runs = verification.runs(db, item)
    run = next((r for r in runs if r.id == run_id), None) if run_id else (runs[0] if runs else None)
    if run_id and run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Verification not found")
    claims = (
        list(
            db.scalars(
                select(VerifiedClaim)
                .where(VerifiedClaim.run_id == run.id)
                .order_by(VerifiedClaim.ordinal)
            )
        )
        if run
        else []
    )
    return VerificationPage(
        model=_model_info(db, principal.workspace_id),
        run=_run_out(db, run) if run else None,
        runs=[_run_out(db, r) for r in runs],
        sentences=[SentenceOut(**s) for s in run.sentences] if run else [],
        claims=[
            VerifiedClaimOut(
                id=c.id,
                sentence_index=c.sentence_index,
                sentence_start=c.sentence_start,
                sentence_end=c.sentence_end,
                text=c.text,
                verdict=c.verdict,
                judge_verdict=c.judge_verdict,
                rationale=c.rationale,
                evidence_ids=c.evidence_ids,
                evidence=[EvidenceOut(**e) for e in c.evidence],
                checks=[CheckOut(**x) for x in c.checks],
            )
            for c in claims
        ],
    )
