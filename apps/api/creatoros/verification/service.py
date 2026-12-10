"""Start verification runs and read their results."""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from creatoros.content import citations, generation
from creatoros.content import service as content
from creatoros.jobs import service as jobs
from creatoros.models import JobStatus, ProcessingJob
from creatoros.models.content import ContentPlan, ContentProject, GeneratedContent, RunStatus
from creatoros.models.verification import (
    ClaimReview,
    ContentCorrection,
    CorrectionProposal,
    VerificationRun,
    VerifiedClaim,
)
from creatoros.verification import correction as fixes

ACTIVE = (RunStatus.QUEUED, RunStatus.RUNNING)


class VerificationError(Exception):
    """A request that can't be met in the content's current state (HTTP 409)."""


def runs(db: Session, item: GeneratedContent) -> list[VerificationRun]:
    return list(
        db.scalars(
            select(VerificationRun)
            .where(VerificationRun.content_id == item.id)
            .order_by(VerificationRun.created_at.desc())
        )
    )


def start(db: Session, item: GeneratedContent, user_id: uuid.UUID) -> VerificationRun:
    if item.status != RunStatus.READY or not item.body:
        raise VerificationError("The draft isn't ready yet.")
    previous = runs(db, item)
    if previous and previous[0].status in ACTIVE and not _job_ended(db, previous[0]):
        raise VerificationError("This draft is already being verified.")
    run = VerificationRun(
        workspace_id=item.workspace_id,
        project_id=item.project_id,
        content_id=item.id,
        status=RunStatus.QUEUED,
        created_by=user_id,
    )
    db.add(run)
    db.commit()
    job = jobs.submit(
        db,
        workspace_id=item.workspace_id,
        kind="content.verify",
        input={"run_id": str(run.id)},
        created_by=user_id,
    )
    run.job_id = job.id
    db.commit()
    db.refresh(run)
    return run


def _job_ended(db: Session, run: VerificationRun) -> bool:
    job = db.get(ProcessingJob, run.job_id) if run.job_id else None
    return job is not None and job.status in (JobStatus.FAILED, JobStatus.CANCELLED)


def corrections(db: Session, item: GeneratedContent) -> list[ContentCorrection]:
    return list(
        db.scalars(
            select(ContentCorrection)
            .where(ContentCorrection.content_id == item.id)
            .order_by(ContentCorrection.created_at.desc())
        )
    )


def _ended(db: Session, job_id: uuid.UUID | None) -> bool:
    job = db.get(ProcessingJob, job_id) if job_id else None
    return job is not None and job.status in (JobStatus.FAILED, JobStatus.CANCELLED)


def start_correction(
    db: Session,
    item: GeneratedContent,
    run: VerificationRun,
    user_id: uuid.UUID,
    sentence_indices: list[int] | None = None,
) -> ContentCorrection:
    """Propose fixes for every failing sentence, or rewrites of the sentences a person chose."""
    if run.content_id != item.id or run.status != RunStatus.READY:
        raise VerificationError("Correct a draft from a finished verification of that draft.")
    if sentence_indices is not None:
        known = {s["index"] for s in run.sentences if s["status"] != "question"}
        if not sentence_indices or not set(sentence_indices) <= known:
            raise VerificationError("Choose sentences that this verification checked.")
        sentence_indices = sorted(set(sentence_indices))
    elif not _has_failures(db, run):
        raise VerificationError("Nothing to correct: no claim is unsupported or contradicted.")
    previous = corrections(db, item)
    if previous and previous[0].status in ACTIVE and not _ended(db, previous[0].job_id):
        raise VerificationError("Corrections for this draft are already being prepared.")
    fix = ContentCorrection(
        workspace_id=item.workspace_id,
        project_id=item.project_id,
        content_id=item.id,
        verification_id=run.id,
        status=RunStatus.QUEUED,
        sentence_indices=sentence_indices,
        created_by=user_id,
    )
    db.add(fix)
    db.commit()
    job = jobs.submit(
        db,
        workspace_id=item.workspace_id,
        kind="content.correct",
        input={"correction_id": str(fix.id)},
        created_by=user_id,
    )
    fix.job_id = job.id
    db.commit()
    db.refresh(fix)
    return fix


def _has_failures(db: Session, run: VerificationRun) -> bool:
    if any(fixes.needs_correction([], s.get("checks", [])) for s in run.sentences):
        return True
    failing = select(VerifiedClaim.id).where(
        VerifiedClaim.run_id == run.id, VerifiedClaim.verdict.in_(fixes.FAILING)
    )
    return db.scalar(failing.limit(1)) is not None


def decide(
    db: Session,
    proposal: CorrectionProposal,
    fix: ContentCorrection,
    decision: str,
    user_id: uuid.UUID,
) -> CorrectionProposal:
    if fix.applied_content_id is not None:
        raise VerificationError("These corrections were already applied.")
    if fix.status != RunStatus.READY:
        raise VerificationError("The corrections aren't ready yet.")
    proposal.decision = decision
    proposal.decided_by = user_id
    db.commit()
    db.refresh(proposal)
    return proposal


def apply_correction(db: Session, fix: ContentCorrection, user_id: uuid.UUID) -> GeneratedContent:
    """Write a new version of the draft with the accepted proposals; the original stays."""
    if fix.applied_content_id is not None:
        raise VerificationError("These corrections were already applied.")
    if fix.status != RunStatus.READY:
        raise VerificationError("The corrections aren't ready yet.")
    accepted = list(
        db.scalars(
            select(CorrectionProposal).where(
                CorrectionProposal.correction_id == fix.id,
                CorrectionProposal.decision == "accepted",
            )
        )
    )
    if not accepted:
        raise VerificationError("Accept at least one proposal first.")
    original = db.get(GeneratedContent, fix.content_id)
    if original is None or not original.body:
        raise VerificationError("The draft no longer exists.")
    changes = [
        (p.sentence_start, p.sentence_end, p.proposed if p.action == "rewrite" else "")
        for p in accepted
    ]
    item = new_version(
        db,
        original,
        fixes.apply(original.body, changes),
        user_id,
        (fix.provider, fix.model, fix.prompt_ref),
    )
    fix.applied_content_id = item.id
    db.commit()
    db.refresh(item)
    return item


MAX_EDIT_CHARS = 4000


def edit_content(
    db: Session, original: GeneratedContent, edits: list[tuple[int, int, str]], user_id: uuid.UUID
) -> GeneratedContent:
    """A person's own edits to sentence spans (empty text removes), as a new version."""
    if original.status != RunStatus.READY or not original.body:
        raise VerificationError("Only a ready draft can be edited.")
    if not edits:
        raise VerificationError("Nothing to change.")
    last = 0
    for start, end, text in sorted(edits):
        if not (last <= start < end <= len(original.body)):
            raise VerificationError("The edits overlap or fall outside the draft.")
        if len(text) > MAX_EDIT_CHARS:
            raise VerificationError(f"An edit is longer than {MAX_EDIT_CHARS} characters.")
        last = end
    cleaned = [(s, e, " ".join(t.split())) for s, e, t in edits]
    item = new_version(
        db,
        original,
        fixes.apply(original.body, cleaned),
        user_id,
        (original.provider, original.model, original.prompt_ref),
    )
    db.commit()
    db.refresh(item)
    return item


def new_version(
    db: Session,
    original: GeneratedContent,
    body: str,
    user_id: uuid.UUID,
    made_by: tuple[str | None, str | None, str | None],
) -> GeneratedContent:
    """A new version of a draft from a changed body, with its citations checked again."""
    plan = db.get(ContentPlan, original.plan_id)
    project = db.get(ContentProject, original.project_id)
    if plan is None or project is None:
        raise VerificationError("The draft no longer exists.")
    refs = generation.claim_refs(plan.outline, content.claim_set(db, project))
    report = citations.check(body, refs, [s["heading"] for s in plan.outline])
    provider, model, prompt_ref = made_by
    item = GeneratedContent(
        workspace_id=original.workspace_id,
        project_id=original.project_id,
        plan_id=original.plan_id,
        format=original.format,
        version=content.next_version(
            db, GeneratedContent, plan_id=original.plan_id, format=original.format
        ),
        status=RunStatus.READY,
        body=body,
        citations=report.citations,
        problems=report.problems,
        word_count=report.word_count,
        provider=provider,
        model=model,
        prompt_ref=prompt_ref,
        parent_id=original.id,
        created_by=user_id,
    )
    db.add(item)
    db.flush()
    return item


def review(
    db: Session, claim: VerifiedClaim, user_id: uuid.UUID, verdict: str | None, note: str
) -> ClaimReview | None:
    """Record (or clear, with None) a person's own verdict on a claim."""
    existing = db.scalar(
        select(ClaimReview).where(
            ClaimReview.verified_claim_id == claim.id, ClaimReview.user_id == user_id
        )
    )
    if verdict is None:
        if existing is not None:
            db.delete(existing)
        db.commit()
        return None
    if existing is None:
        existing = ClaimReview(
            workspace_id=claim.workspace_id, verified_claim_id=claim.id, user_id=user_id
        )
        db.add(existing)
    existing.verdict = verdict
    existing.note = note.strip()
    db.commit()
    db.refresh(existing)
    return existing
