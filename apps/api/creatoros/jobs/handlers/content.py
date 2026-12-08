"""Content jobs: plan an outline from the claim set, and write one format from a plan."""

import uuid
from typing import Any

from creatoros.ai.gateway import AIGateway
from creatoros.content import generation, planning
from creatoros.content import service as content
from creatoros.jobs.context import JobContext
from creatoros.jobs.errors import JobError
from creatoros.jobs.registry import job_handler
from creatoros.models.content import ContentPlan, ContentProject, GeneratedContent, RunStatus


def _project(ctx: JobContext, project_id: uuid.UUID) -> ContentProject:
    project = ctx.db.get(ContentProject, project_id)
    if project is None:
        raise JobError("The project no longer exists.")
    return project


@job_handler("content.plan", queue="ai", max_retries=3, soft_time_limit_seconds=1800)
def plan_content(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    plan = ctx.db.get(ContentPlan, uuid.UUID(params["plan_id"]))
    if plan is None:
        raise JobError("The plan no longer exists.")
    if plan.status == RunStatus.READY:
        return {"sections": len(plan.outline)}
    project = _project(ctx, plan.project_id)
    gateway = AIGateway(ctx.db, project.workspace_id, job_id=ctx.job_id)
    provider = gateway.resolve("llm")
    plan.status, plan.provider, plan.model = RunStatus.RUNNING, provider.spec.id, provider.model
    plan.prompt_ref = planning.prompt().ref
    ctx.db.commit()

    ctx.progress(0.1, step="planning")
    claims = content.claim_set(ctx.db, project)
    checked = planning.draft_plan(gateway, project, claims)
    if not checked.outline:
        plan.status = RunStatus.FAILED
        plan.problems = checked.problems
        plan.error = "The model's outline used none of the project's claims."
        ctx.db.commit()
        raise JobError(plan.error)
    plan.outline, plan.problems, plan.status = checked.outline, checked.problems, RunStatus.READY
    ctx.db.commit()
    return {"sections": len(plan.outline), "problems": len(plan.problems)}


@job_handler("content.generate", queue="ai", max_retries=3, soft_time_limit_seconds=1800)
def generate_content(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    item = ctx.db.get(GeneratedContent, uuid.UUID(params["content_id"]))
    if item is None:
        raise JobError("This draft no longer exists.")
    if item.status == RunStatus.READY:
        return {"words": item.word_count}
    plan = ctx.db.get(ContentPlan, item.plan_id)
    if plan is None or plan.status != RunStatus.READY:
        raise JobError("The plan is not ready.")
    project = _project(ctx, item.project_id)
    gateway = AIGateway(ctx.db, project.workspace_id, job_id=ctx.job_id)
    provider = gateway.resolve("llm")
    item.status, item.provider, item.model = RunStatus.RUNNING, provider.spec.id, provider.model
    item.prompt_ref = generation.prompt().ref
    ctx.db.commit()

    ctx.progress(0.1, step="writing")
    claims = content.claim_set(ctx.db, project)
    written = generation.write(gateway, project, item.format, plan.outline, claims)
    if not written.body:
        raise JobError("The model returned no text.")
    item.body = written.body
    item.citations = written.report.citations
    item.problems = written.report.problems
    item.word_count = written.report.word_count
    item.status = RunStatus.READY
    ctx.db.commit()
    return {
        "words": item.word_count,
        "citations": len(item.citations),
        "problems": len(item.problems),
    }
