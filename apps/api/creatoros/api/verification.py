import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from creatoros import audit
from creatoros.api.claims import ModelInfo, _model_info
from creatoros.api.common import get_owned
from creatoros.api.content import ContentOut, _content_out, _job_failure, _need_model
from creatoros.auth.deps import WRITE_ROLES, CurrentPrincipal, Principal, TenantDb, require_role
from creatoros.content import formats
from creatoros.content import service as content
from creatoros.models.content import ContentProject, GeneratedContent, RunStatus
from creatoros.models.verification import (
    ClaimReview,
    ContentCorrection,
    CorrectionProposal,
    VerificationRun,
    VerifiedClaim,
)
from creatoros.verification import consistency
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
    my_review: str | None  # the signed-in person's own verdict, if they gave one
    reviews: int  # how many people reviewed this claim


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
    reviews: dict[uuid.UUID, list[ClaimReview]] = {}
    for r in db.scalars(
        select(ClaimReview).where(ClaimReview.verified_claim_id.in_([c.id for c in claims]))
    ):
        reviews.setdefault(r.verified_claim_id, []).append(r)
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
                my_review=next(
                    (r.verdict for r in reviews.get(c.id, []) if r.user_id == principal.user_id),
                    None,
                ),
                reviews=len(reviews.get(c.id, [])),
            )
            for c in claims
        ],
    )


class CorrectionIn(BaseModel):
    verification_id: uuid.UUID
    # Rewrite only these sentences (by index), whether or not they failed verification.
    sentence_indices: list[int] | None = Field(default=None, max_length=50)


class CorrectionOut(BaseModel):
    id: uuid.UUID
    content_id: uuid.UUID
    verification_id: uuid.UUID
    status: str
    error: str | None
    provider: str | None
    model: str | None
    prompt_ref: str | None
    sentences_total: int
    sentence_indices: list[int] | None  # set when a person chose the sentences
    proposals_done: int
    applied_content_id: uuid.UUID | None
    job_id: uuid.UUID | None
    created_at: datetime
    finished_at: datetime | None


class ProposalOut(BaseModel):
    id: uuid.UUID
    sentence_index: int
    sentence_start: int
    sentence_end: int
    original: str
    action: str  # rewrite | remove
    proposed: str
    explanation: str
    problems: list[dict[str, Any]]
    attempts: list[dict[str, Any]]
    decision: str  # pending | accepted | rejected


class CorrectionPage(BaseModel):
    correction: CorrectionOut | None
    corrections: list[CorrectionOut]
    proposals: list[ProposalOut]


class DecisionIn(BaseModel):
    decision: Literal["pending", "accepted", "rejected"]


def _proposals(db: Session, fix: ContentCorrection) -> list[CorrectionProposal]:
    return list(
        db.scalars(
            select(CorrectionProposal)
            .where(CorrectionProposal.correction_id == fix.id)
            .order_by(CorrectionProposal.sentence_index)
        )
    )


def _correction_out(db: Session, fix: ContentCorrection) -> CorrectionOut:
    state, error = fix.status, fix.error
    if state in verification.ACTIVE:
        failure = _job_failure(db, fix.job_id)
        if failure:
            state, error = RunStatus.FAILED, failure
    return CorrectionOut(
        id=fix.id,
        content_id=fix.content_id,
        verification_id=fix.verification_id,
        status=state,
        error=error,
        provider=fix.provider,
        model=fix.model,
        prompt_ref=fix.prompt_ref,
        sentences_total=fix.sentences_total,
        sentence_indices=fix.sentence_indices,
        proposals_done=len(_proposals(db, fix)),
        applied_content_id=fix.applied_content_id,
        job_id=fix.job_id,
        created_at=fix.created_at,
        finished_at=fix.finished_at,
    )


def _proposal_out(p: CorrectionProposal) -> ProposalOut:
    return ProposalOut(
        id=p.id,
        sentence_index=p.sentence_index,
        sentence_start=p.sentence_start,
        sentence_end=p.sentence_end,
        original=p.original,
        action=p.action,
        proposed=p.proposed,
        explanation=p.explanation,
        problems=p.problems,
        attempts=p.attempts,
        decision=p.decision,
    )


def _owned_correction(
    db: Session, project_id: uuid.UUID, correction_id: uuid.UUID, principal: Principal
) -> ContentCorrection:
    project = get_owned(db, ContentProject, project_id, principal)
    fix = get_owned(db, ContentCorrection, correction_id, principal)
    if fix.project_id != project.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Correction not found")
    return fix


@router.post(
    "/{project_id}/contents/{content_id}/corrections", status_code=status.HTTP_202_ACCEPTED
)
def start_correction(
    project_id: uuid.UUID,
    content_id: uuid.UUID,
    body: CorrectionIn,
    principal: Writer,
    db: TenantDb,
) -> CorrectionOut:
    """Propose fixes for the unsupported or contradicted sentences a verification found."""
    item = _content(db, project_id, content_id, principal)
    run = get_owned(db, VerificationRun, body.verification_id, principal)
    if run.content_id != item.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Verification not found")
    _need_model(db, principal.workspace_id)
    try:
        return _correction_out(
            db,
            verification.start_correction(db, item, run, principal.user_id, body.sentence_indices),
        )
    except verification.VerificationError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None


@router.get("/{project_id}/contents/{content_id}/corrections")
def get_corrections(
    project_id: uuid.UUID,
    content_id: uuid.UUID,
    principal: CurrentPrincipal,
    db: TenantDb,
    correction_id: Annotated[uuid.UUID | None, Query()] = None,
) -> CorrectionPage:
    """A draft's latest corrections (or the ones given), with every proposal."""
    item = _content(db, project_id, content_id, principal)
    fixes = verification.corrections(db, item)
    fix = (
        next((f for f in fixes if f.id == correction_id), None)
        if correction_id
        else (fixes[0] if fixes else None)
    )
    if correction_id and fix is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Correction not found")
    return CorrectionPage(
        correction=_correction_out(db, fix) if fix else None,
        corrections=[_correction_out(db, f) for f in fixes],
        proposals=[_proposal_out(p) for p in _proposals(db, fix)] if fix else [],
    )


@router.patch("/{project_id}/corrections/{correction_id}/proposals/{proposal_id}")
def decide_proposal(
    project_id: uuid.UUID,
    correction_id: uuid.UUID,
    proposal_id: uuid.UUID,
    body: DecisionIn,
    principal: Writer,
    db: TenantDb,
) -> ProposalOut:
    """Accept or reject one proposal. Nothing changes the draft until it is applied."""
    fix = _owned_correction(db, project_id, correction_id, principal)
    proposal = get_owned(db, CorrectionProposal, proposal_id, principal)
    if proposal.correction_id != fix.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Proposal not found")
    try:
        return _proposal_out(
            verification.decide(db, proposal, fix, body.decision, principal.user_id)
        )
    except verification.VerificationError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None


@router.post("/{project_id}/corrections/{correction_id}/apply", status_code=status.HTTP_201_CREATED)
def apply_correction(
    project_id: uuid.UUID, correction_id: uuid.UUID, principal: Writer, db: TenantDb
) -> ContentOut:
    """Write a new version of the draft with the accepted proposals. The original stays."""
    fix = _owned_correction(db, project_id, correction_id, principal)
    try:
        item = verification.apply_correction(db, fix, principal.user_id)
    except verification.VerificationError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    audit.record(
        db,
        "content.corrections_applied",
        workspace_id=item.workspace_id,
        actor_user_id=principal.user_id,
        target_type="generated_content",
        target_id=item.id,
        data={"correction_id": str(fix.id), "from": str(fix.content_id)},
    )
    db.commit()
    return _content_out(db, item)


class ConsistencyValue(BaseModel):
    text: str
    in_source: bool


class ConsistencyDraft(BaseModel):
    content_id: uuid.UUID
    format: str
    format_name: str
    version: int
    sentence: str
    values: list[ConsistencyValue]


class ConsistencyGroup(BaseModel):
    claim_number: int
    claim_id: uuid.UUID
    statement: str
    kind: str  # the unit compared, or "year" / "number"
    status: Literal["conflict", "differs"]
    drafts: list[ConsistencyDraft]


class ComparedDraft(BaseModel):
    content_id: uuid.UUID
    format: str
    format_name: str
    version: int


class ConsistencyReport(BaseModel):
    drafts: list[ComparedDraft]
    groups: list[ConsistencyGroup]


@router.get("/{project_id}/consistency")
def get_consistency(
    project_id: uuid.UUID, principal: CurrentPrincipal, db: TenantDb
) -> ConsistencyReport:
    """Values that a project's drafts state differently for the same source claim. Compares the
    latest ready version of each format; computed in code on each request."""
    project = get_owned(db, ContentProject, project_id, principal)
    latest: dict[str, GeneratedContent] = {}
    for item in db.scalars(
        select(GeneratedContent)
        .where(GeneratedContent.project_id == project.id, GeneratedContent.status == "ready")
        .order_by(GeneratedContent.version.desc(), GeneratedContent.created_at.desc())
    ):
        if item.body and item.format not in latest:
            latest[item.format] = item
    drafts = [
        consistency.Draft(str(i.id), i.format, formats.spec(i.format).name, i.version, i.body or "")
        for i in latest.values()
    ]
    groups = consistency.check(drafts, content.claim_set(db, project)) if len(drafts) > 1 else []
    return ConsistencyReport(
        drafts=[
            ComparedDraft(
                content_id=uuid.UUID(d.id),
                format=d.format,
                format_name=d.format_name,
                version=d.version,
            )
            for d in drafts
        ],
        groups=[ConsistencyGroup.model_validate(g) for g in groups],
    )


class EditIn(BaseModel):
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    text: str = Field(max_length=verification.MAX_EDIT_CHARS)  # empty removes the span


class EditsIn(BaseModel):
    edits: list[EditIn] = Field(min_length=1, max_length=50)


@router.post("/{project_id}/contents/{content_id}/edits", status_code=status.HTTP_201_CREATED)
def edit_content(
    project_id: uuid.UUID,
    content_id: uuid.UUID,
    body: EditsIn,
    principal: Writer,
    db: TenantDb,
) -> ContentOut:
    """Replace or remove sentences by hand, as a new version; citations are checked again."""
    item = _content(db, project_id, content_id, principal)
    try:
        new = verification.edit_content(
            db, item, [(e.start, e.end, e.text) for e in body.edits], principal.user_id
        )
    except verification.VerificationError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    audit.record(
        db,
        "content.edited",
        workspace_id=new.workspace_id,
        actor_user_id=principal.user_id,
        target_type="generated_content",
        target_id=new.id,
        data={"from": str(item.id), "edits": len(body.edits)},
    )
    db.commit()
    return _content_out(db, new)


class ReviewIn(BaseModel):
    verdict: (
        Literal[
            "supported", "partially_supported", "unable_to_verify", "unsupported", "contradicted"
        ]
        | None
    )  # None clears your review
    note: str = Field(default="", max_length=1000)


class ReviewOut(BaseModel):
    verified_claim_id: uuid.UUID
    verdict: str | None
    note: str


@router.put("/{project_id}/verifications/{run_id}/claims/{claim_id}/review")
def review_claim(
    project_id: uuid.UUID,
    run_id: uuid.UUID,
    claim_id: uuid.UUID,
    body: ReviewIn,
    principal: Writer,
    db: TenantDb,
) -> ReviewOut:
    """Your own verdict on a checked claim: accept the shown verdict or give the right one."""
    project = get_owned(db, ContentProject, project_id, principal)
    run = get_owned(db, VerificationRun, run_id, principal)
    claim = get_owned(db, VerifiedClaim, claim_id, principal)
    if run.project_id != project.id or claim.run_id != run.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Claim not found")
    saved = verification.review(db, claim, principal.user_id, body.verdict, body.note)
    return ReviewOut(
        verified_claim_id=claim.id,
        verdict=saved.verdict if saved else None,
        note=saved.note if saved else "",
    )
