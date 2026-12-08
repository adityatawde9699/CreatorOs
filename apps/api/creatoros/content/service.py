"""Projects: sources, the frozen claim set, plan versions and generated content."""

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from creatoros.claims import service as claim_runs
from creatoros.content import planning
from creatoros.jobs import service as jobs
from creatoros.models import (
    ClaimStatus,
    ExtractedClaim,
    ExtractionStatus,
    SourceDocument,
)
from creatoros.models.content import (
    ContentPlan,
    ContentProject,
    GeneratedContent,
    ProjectClaim,
    ProjectSource,
    RunStatus,
)


class ContentError(Exception):
    """A request that can't be met; the message is shown to the user."""


def add_source(db: Session, project: ContentProject, doc: SourceDocument) -> ProjectSource:
    """Use a source's latest completed claim extraction in this project."""
    run = claim_runs.latest(db, doc)
    if run is None or claim_runs.effective_status(db, run)[0] != ExtractionStatus.COMPLETED:
        raise ContentError(f"Extract claims from “{doc.title}” before adding it.")
    link = db.scalar(
        select(ProjectSource).where(
            ProjectSource.project_id == project.id, ProjectSource.document_id == doc.id
        )
    )
    if link is None:
        link = ProjectSource(
            workspace_id=project.workspace_id, project_id=project.id, document_id=doc.id
        )
        db.add(link)
    link.extraction_id = run.id
    db.flush()
    number_claims(db, project)
    db.commit()
    return link


def _pinned(db: Session, project: ContentProject) -> list[uuid.UUID]:
    return [
        run_id
        for run_id in db.scalars(
            select(ProjectSource.extraction_id).where(
                ProjectSource.project_id == project.id,
                ProjectSource.extraction_id.is_not(None),
            )
        )
        if run_id is not None
    ]


def number_claims(db: Session, project: ContentProject) -> None:
    """Number accepted claims from the sources' pinned runs that have no number yet. Existing
    numbers never change, so a citation always means the same claim."""
    pinned = _pinned(db, project)
    if not pinned:
        return
    numbered = set(
        db.scalars(select(ProjectClaim.claim_id).where(ProjectClaim.project_id == project.id))
    )
    next_number = (
        db.scalar(
            select(func.max(ProjectClaim.number)).where(ProjectClaim.project_id == project.id)
        )
        or 0
    ) + 1
    candidates = db.scalars(
        select(ExtractedClaim)
        .where(
            ExtractedClaim.extraction_id.in_(pinned),
            ExtractedClaim.status == ClaimStatus.ACCEPTED,
        )
        .order_by(ExtractedClaim.document_id, ExtractedClaim.start_char, ExtractedClaim.ordinal)
    )
    for claim in candidates:
        if claim.id not in numbered:
            db.add(
                ProjectClaim(
                    workspace_id=project.workspace_id,
                    project_id=project.id,
                    claim_id=claim.id,
                    number=next_number,
                )
            )
            next_number += 1
    db.flush()


def claim_set(db: Session, project: ContentProject) -> dict[int, ExtractedClaim]:
    """The project's numbered claims from its sources' currently pinned runs (read-only)."""
    pinned = _pinned(db, project)
    if not pinned:
        return {}
    rows = db.execute(
        select(ProjectClaim.number, ExtractedClaim)
        .join(ExtractedClaim, ExtractedClaim.id == ProjectClaim.claim_id)
        .where(ProjectClaim.project_id == project.id, ExtractedClaim.extraction_id.in_(pinned))
    ).all()
    return {n: c for n, c in rows}


def latest_plan(db: Session, project: ContentProject) -> ContentPlan | None:
    return db.scalar(
        select(ContentPlan)
        .where(ContentPlan.project_id == project.id)
        .order_by(ContentPlan.version.desc())
        .limit(1)
    )


def _next_version(db: Session, model: Any, **where: Any) -> int:
    filters = [getattr(model, k) == v for k, v in where.items()]
    return (db.scalar(select(func.max(model.version)).where(*filters)) or 0) + 1


def start_plan(db: Session, project: ContentProject, user_id: uuid.UUID) -> ContentPlan:
    claims = claim_set(db, project)
    if not claims:
        raise ContentError("Add a source with accepted claims first.")
    plan = ContentPlan(
        workspace_id=project.workspace_id,
        project_id=project.id,
        version=_next_version(db, ContentPlan, project_id=project.id),
        status=RunStatus.QUEUED,
        created_by=user_id,
    )
    db.add(plan)
    db.commit()
    job = jobs.submit(
        db,
        workspace_id=project.workspace_id,
        kind="content.plan",
        input={"plan_id": str(plan.id)},
        created_by=user_id,
    )
    plan.job_id = job.id
    db.commit()
    db.refresh(plan)
    return plan


def save_edited_plan(
    db: Session, project: ContentProject, outline: list[dict[str, Any]], user_id: uuid.UUID
) -> ContentPlan:
    """A person's outline becomes a new plan version, validated like a generated one."""
    claims = claim_set(db, project)
    draft = [planning.PlannedSection.model_validate(s) for s in outline]
    checked = planning.validate(draft, set(claims))
    if not checked.outline:
        raise ContentError("A plan needs at least one section with a valid claim.")
    plan = ContentPlan(
        workspace_id=project.workspace_id,
        project_id=project.id,
        version=_next_version(db, ContentPlan, project_id=project.id),
        status=RunStatus.READY,
        outline=checked.outline,
        problems=checked.problems,
        edited=True,
        created_by=user_id,
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return plan


def start_generation(
    db: Session, plan: ContentPlan, format_id: str, user_id: uuid.UUID
) -> GeneratedContent:
    if plan.status != RunStatus.READY:
        raise ContentError("The plan isn't ready yet.")
    content = GeneratedContent(
        workspace_id=plan.workspace_id,
        project_id=plan.project_id,
        plan_id=plan.id,
        format=format_id,
        version=_next_version(db, GeneratedContent, plan_id=plan.id, format=format_id),
        status=RunStatus.QUEUED,
        created_by=user_id,
    )
    db.add(content)
    db.commit()
    job = jobs.submit(
        db,
        workspace_id=plan.workspace_id,
        kind="content.generate",
        input={"content_id": str(content.id)},
        created_by=user_id,
    )
    content.job_id = job.id
    db.commit()
    db.refresh(content)
    return content
