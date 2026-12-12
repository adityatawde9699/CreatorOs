import re
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from creatoros import audit
from creatoros.api.claims import ModelInfo, _model_info
from creatoros.api.common import get_owned
from creatoros.auth.deps import WRITE_ROLES, CurrentPrincipal, Principal, TenantDb, require_role
from creatoros.content import export, formats
from creatoros.content import service as content
from creatoros.jobs import messages as job_messages
from creatoros.models import JobStatus, ProcessingJob, SourceDocument
from creatoros.models.content import (
    ContentPlan,
    ContentProject,
    GeneratedContent,
    ProjectSource,
    RunStatus,
)

router = APIRouter(prefix="/projects", tags=["content"])
Writer = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]
Audience = Literal["general", "school", "undergraduate", "expert"]
Tone = Literal["neutral", "conversational", "formal", "enthusiastic"]
Complexity = Literal["simple", "moderate", "advanced"]
Format = Literal[
    "article",
    "youtube_script",
    "shorts_script",
    "linkedin_post",
    "instagram_caption",
    "podcast_script",
    "presentation_outline",
]


class ProjectIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    brief: str = Field(default="", max_length=4000)
    audience: Audience = "general"
    tone: Tone = "neutral"
    complexity: Complexity = "moderate"
    language: Literal["en"] = "en"  # others once tested


class ProjectPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    brief: str | None = Field(default=None, max_length=4000)
    audience: Audience | None = None
    tone: Tone | None = None
    complexity: Complexity | None = None


class ProjectOut(BaseModel):
    id: uuid.UUID
    title: str
    brief: str
    audience: str
    tone: str
    complexity: str
    language: str
    created_at: datetime
    updated_at: datetime


class ProjectSourceOut(BaseModel):
    document_id: uuid.UUID
    title: str
    extraction_id: uuid.UUID | None


class SectionIn(BaseModel):
    heading: str = Field(min_length=1, max_length=200)
    purpose: str = Field(default="", max_length=500)
    claims: list[int] = Field(max_length=100)


class PlanSectionOut(BaseModel):
    heading: str
    purpose: str
    claims: list[int]


class PlanEdit(BaseModel):
    outline: list[SectionIn] = Field(min_length=1, max_length=12)


class PlanOut(BaseModel):
    id: uuid.UUID
    version: int
    status: str
    error: str | None
    outline: list[PlanSectionOut]
    problems: list[str]
    edited: bool
    provider: str | None
    model: str | None
    prompt_ref: str | None
    job_id: uuid.UUID | None
    created_at: datetime


class ContentIn(BaseModel):
    plan_id: uuid.UUID
    format: Format


class Citation(BaseModel):
    marker: str
    number: int
    claim_id: uuid.UUID


class Problem(BaseModel):
    kind: str
    at: int
    marker: str | None = None
    text: str | None = None


class ContentSummary(BaseModel):
    id: uuid.UUID
    plan_id: uuid.UUID
    plan_version: int
    format: str
    format_name: str
    version: int
    status: str
    error: str | None
    word_count: int | None
    min_words: int
    max_words: int
    citation_count: int
    problem_count: int
    provider: str | None
    model: str | None
    job_id: uuid.UUID | None
    parent_id: uuid.UUID | None  # set when written by applying corrections to that version
    created_at: datetime


class ContentOut(ContentSummary):
    body: str | None
    citations: list[Citation]
    problems: list[Problem]
    prompt_ref: str | None


class ProjectClaimOut(BaseModel):
    number: int
    claim_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    claim_type: str
    statement: str
    quote: str
    page: int | None
    value: str | None
    unit: str | None
    qualifiers: dict[str, str]
    chunk_id: uuid.UUID | None
    start_char: int | None
    end_char: int | None


class FormatOut(BaseModel):
    id: str
    name: str
    min_words: int
    max_words: int


class ProjectDetail(ProjectOut):
    sources: list[ProjectSourceOut]
    claim_count: int
    plans: list[PlanOut]  # newest first
    contents: list[ContentSummary]  # newest first
    formats: list[FormatOut]
    model: ModelInfo | None


class SourceLink(BaseModel):
    document_id: uuid.UUID


def _job_failure(db: Session, job_id: uuid.UUID | None) -> str | None:
    """The error of a job that ended without the handler recording it (crash, retries out)."""
    job = db.get(ProcessingJob, job_id) if job_id else None
    if job is None:
        return None
    if job.status == JobStatus.FAILED:
        return job_messages.error_message(job, "The job failed.")
    if job.status == JobStatus.CANCELLED:
        return "The job was cancelled."
    return None


def _effective(db: Session, row: ContentPlan | GeneratedContent) -> tuple[str, str | None]:
    if row.status in (RunStatus.QUEUED, RunStatus.RUNNING):
        failure = _job_failure(db, row.job_id)
        if failure:
            return RunStatus.FAILED, failure
    return row.status, row.error


def _project_out(p: ContentProject) -> ProjectOut:
    return ProjectOut(
        id=p.id,
        title=p.title,
        brief=p.brief,
        audience=p.audience,
        tone=p.tone,
        complexity=p.complexity,
        language=p.language,
        created_at=p.created_at,
        updated_at=p.updated_at,
    )


def _plan_out(db: Session, plan: ContentPlan) -> PlanOut:
    state, error = _effective(db, plan)
    return PlanOut(
        id=plan.id,
        version=plan.version,
        status=state,
        error=error,
        outline=[PlanSectionOut.model_validate(s) for s in plan.outline],
        problems=list(plan.problems),
        edited=plan.edited,
        provider=plan.provider,
        model=plan.model,
        prompt_ref=plan.prompt_ref,
        job_id=plan.job_id,
        created_at=plan.created_at,
    )


def _summary(db: Session, item: GeneratedContent, plan_version: int) -> dict[str, Any]:
    state, error = _effective(db, item)
    spec = formats.spec(item.format)
    return {
        "id": item.id,
        "plan_id": item.plan_id,
        "plan_version": plan_version,
        "format": item.format,
        "format_name": spec.name,
        "version": item.version,
        "status": state,
        "error": error,
        "word_count": item.word_count,
        "min_words": spec.words[0],
        "max_words": spec.words[1],
        "citation_count": len(item.citations),
        "problem_count": len(item.problems),
        "provider": item.provider,
        "model": item.model,
        "job_id": item.job_id,
        "parent_id": item.parent_id,
        "created_at": item.created_at,
    }


def _content_out(db: Session, item: GeneratedContent) -> ContentOut:
    plan = db.get(ContentPlan, item.plan_id)
    return ContentOut(
        **_summary(db, item, plan.version if plan else 0),
        body=item.body,
        citations=[Citation.model_validate(c) for c in item.citations],
        problems=[Problem.model_validate(p) for p in item.problems],
        prompt_ref=item.prompt_ref,
    )


def _detail(db: Session, project: ContentProject) -> ProjectDetail:
    sources = db.execute(
        select(ProjectSource, SourceDocument.title)
        .join(SourceDocument, SourceDocument.id == ProjectSource.document_id)
        .where(ProjectSource.project_id == project.id)
        .order_by(ProjectSource.created_at)
    ).all()
    plans = list(
        db.scalars(
            select(ContentPlan)
            .where(ContentPlan.project_id == project.id)
            .order_by(ContentPlan.version.desc())
        )
    )
    versions = {p.id: p.version for p in plans}
    items = db.scalars(
        select(GeneratedContent)
        .where(GeneratedContent.project_id == project.id)
        .order_by(GeneratedContent.created_at.desc())
    )
    claims = content.claim_set(db, project)
    return ProjectDetail(
        **_project_out(project).model_dump(),
        sources=[
            ProjectSourceOut(document_id=s.document_id, title=t, extraction_id=s.extraction_id)
            for s, t in sources
        ],
        claim_count=len(claims),
        plans=[_plan_out(db, p) for p in plans],
        contents=[ContentSummary(**_summary(db, i, versions.get(i.plan_id, 0))) for i in items],
        formats=[
            FormatOut(id=f.id, name=f.name, min_words=f.words[0], max_words=f.words[1])
            for f in formats.SPECS.values()
        ],
        model=_model_info(db, project.workspace_id),
    )


def _need_model(db: Session, workspace_id: uuid.UUID) -> None:
    if _model_info(db, workspace_id) is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Enable AI and add a language model in Settings first."
        )


@router.get("")
def list_projects(principal: CurrentPrincipal, db: TenantDb) -> list[ProjectOut]:
    rows = db.scalars(
        select(ContentProject)
        .where(ContentProject.workspace_id == principal.workspace_id)
        .order_by(ContentProject.updated_at.desc())
        .limit(200)
    )
    return [_project_out(p) for p in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_project(body: ProjectIn, principal: Writer, db: TenantDb) -> ProjectDetail:
    project = ContentProject(
        workspace_id=principal.workspace_id, created_by=principal.user_id, **body.model_dump()
    )
    db.add(project)
    db.commit()
    return _detail(db, project)


@router.get("/{project_id}")
def get_project(project_id: uuid.UUID, principal: CurrentPrincipal, db: TenantDb) -> ProjectDetail:
    return _detail(db, get_owned(db, ContentProject, project_id, principal))


@router.patch("/{project_id}")
def update_project(
    project_id: uuid.UUID, body: ProjectPatch, principal: Writer, db: TenantDb
) -> ProjectDetail:
    project = get_owned(db, ContentProject, project_id, principal)
    for key, value in body.model_dump(exclude_none=True).items():
        setattr(project, key, value)
    db.commit()
    return _detail(db, project)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(project_id: uuid.UUID, principal: Writer, db: TenantDb) -> None:
    project = get_owned(db, ContentProject, project_id, principal)
    audit.record(
        db,
        "project.deleted",
        workspace_id=project.workspace_id,
        actor_user_id=principal.user_id,
        target_type="content_project",
        target_id=project.id,
        data={"title": project.title},
    )
    db.delete(project)
    db.commit()


@router.post("/{project_id}/sources")
def add_project_source(
    project_id: uuid.UUID, body: SourceLink, principal: Writer, db: TenantDb
) -> ProjectDetail:
    project = get_owned(db, ContentProject, project_id, principal)
    doc = get_owned(db, SourceDocument, body.document_id, principal)
    try:
        content.add_source(db, project, doc)
    except content.ContentError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return _detail(db, project)


@router.delete("/{project_id}/sources/{document_id}")
def remove_project_source(
    project_id: uuid.UUID, document_id: uuid.UUID, principal: Writer, db: TenantDb
) -> ProjectDetail:
    project = get_owned(db, ContentProject, project_id, principal)
    link = db.scalar(
        select(ProjectSource).where(
            ProjectSource.project_id == project.id, ProjectSource.document_id == document_id
        )
    )
    if link is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Source not in this project")
    db.delete(link)
    db.commit()
    return _detail(db, project)


@router.get("/{project_id}/claims")
def list_project_claims(
    project_id: uuid.UUID, principal: CurrentPrincipal, db: TenantDb
) -> list[ProjectClaimOut]:
    project = get_owned(db, ContentProject, project_id, principal)
    claims = content.claim_set(db, project)
    titles = dict(
        db.execute(
            select(SourceDocument.id, SourceDocument.title).where(
                SourceDocument.id.in_({c.document_id for c in claims.values()})
            )
        ).all()
    )
    return [
        ProjectClaimOut(
            number=n,
            claim_id=c.id,
            document_id=c.document_id,
            document_title=titles.get(c.document_id, ""),
            claim_type=c.claim_type,
            statement=c.statement,
            quote=c.quote,
            page=c.page,
            value=c.value,
            unit=c.unit,
            qualifiers={k: str(v) for k, v in c.qualifiers.items()},
            chunk_id=c.chunk_id,
            start_char=c.start_char,
            end_char=c.end_char,
        )
        for n, c in sorted(claims.items())
    ]


@router.post("/{project_id}/plans", status_code=status.HTTP_202_ACCEPTED)
def create_plan(project_id: uuid.UUID, principal: Writer, db: TenantDb) -> PlanOut:
    """Ask the model for an outline built from the project's claims."""
    project = get_owned(db, ContentProject, project_id, principal)
    _need_model(db, principal.workspace_id)
    try:
        return _plan_out(db, content.start_plan(db, project, principal.user_id))
    except content.ContentError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None


@router.post("/{project_id}/plans/edited", status_code=status.HTTP_201_CREATED)
def save_plan(project_id: uuid.UUID, body: PlanEdit, principal: Writer, db: TenantDb) -> PlanOut:
    """Save a person's outline (new or edited) as a new plan version."""
    project = get_owned(db, ContentProject, project_id, principal)
    outline = [s.model_dump() for s in body.outline]
    try:
        return _plan_out(db, content.save_edited_plan(db, project, outline, principal.user_id))
    except content.ContentError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None


@router.post("/{project_id}/contents", status_code=status.HTTP_202_ACCEPTED)
def create_content(
    project_id: uuid.UUID, body: ContentIn, principal: Writer, db: TenantDb
) -> ContentOut:
    project = get_owned(db, ContentProject, project_id, principal)
    plan = get_owned(db, ContentPlan, body.plan_id, principal)
    if plan.project_id != project.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Plan not found")
    _need_model(db, principal.workspace_id)
    try:
        item = content.start_generation(db, plan, body.format, principal.user_id)
    except content.ContentError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return _content_out(db, item)


@router.get("/{project_id}/contents/{content_id}")
def get_content(
    project_id: uuid.UUID, content_id: uuid.UUID, principal: CurrentPrincipal, db: TenantDb
) -> ContentOut:
    project = get_owned(db, ContentProject, project_id, principal)
    item = get_owned(db, GeneratedContent, content_id, principal)
    if item.project_id != project.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Content not found")
    return _content_out(db, item)


@router.get(
    "/{project_id}/contents/{content_id}/export",
    response_class=Response,
    responses={
        200: {
            "content": {t.split(";")[0]: {} for t in export.MEDIA_TYPES.values()},
            "description": "The draft as a file.",
        }
    },
)
def export_content(
    project_id: uuid.UUID,
    content_id: uuid.UUID,
    principal: CurrentPrincipal,
    db: TenantDb,
    format: Annotated[export.Format, Query()] = "markdown",
    references: Annotated[bool, Query()] = True,
) -> Response:
    """Download a ready draft. Citation markers become numbered references to the source quotes."""
    project = get_owned(db, ContentProject, project_id, principal)
    item = get_owned(db, GeneratedContent, content_id, principal)
    if item.project_id != project.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Content not found")
    if item.status != RunStatus.READY or not item.body:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a ready draft can be exported.")
    claims = content.claim_set(db, project)
    titles = {
        str(d.id): d.title
        for d in db.scalars(
            select(SourceDocument).where(
                SourceDocument.id.in_({c.document_id for c in claims.values()})
            )
        )
    }
    body, refs = export.renumber(item.body, claims, titles, references)
    data: bytes
    if format == "docx":
        data = export.docx(body, refs)
    elif format == "text":
        data = export.plain(body, refs).encode()
    else:
        data = export.markdown(body, refs).encode()
    name = f"{_slug(project.title)}-{item.format}-v{item.version}.{export.EXTENSIONS[format]}"
    return Response(
        data,
        media_type=export.MEDIA_TYPES[format],
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


def _slug(text: str) -> str:
    return "-".join(re.findall(r"[a-z0-9]+", text.lower()))[:60] or "draft"
