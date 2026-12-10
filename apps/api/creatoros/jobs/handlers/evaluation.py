"""Eval-only jobs: systems A and B write a draft the way the product's writer does, so their
latency and cost are measured the same way as the full pipeline's."""

import uuid
from typing import Any

from creatoros.ai.gateway import AIGateway
from creatoros.content import citations
from creatoros.content import service as content
from creatoros.eval import baselines
from creatoros.jobs.context import JobContext
from creatoros.jobs.errors import JobError
from creatoros.jobs.registry import job_handler
from creatoros.models.content import ContentPlan, ContentProject, GeneratedContent, RunStatus


@job_handler("eval.generate", queue="ai", max_retries=3, soft_time_limit_seconds=1800)
def generate_baseline(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    system = params["system"]
    if system not in ("A", "B"):
        raise JobError("Unknown eval system.")
    project = ctx.db.get(ContentProject, uuid.UUID(params["project_id"]))
    plan = ctx.db.get(ContentPlan, uuid.UUID(params["plan_id"]))
    if project is None or plan is None:
        raise JobError("The eval project no longer exists.")
    gateway = AIGateway(ctx.db, project.workspace_id, job_id=ctx.job_id)
    provider = gateway.resolve("llm")
    ctx.progress(0.1, step=f"writing with system {system}")
    write = baselines.direct if system == "A" else baselines.rag
    out = write(gateway, ctx.db, project, params["format"], uuid.UUID(params["document_id"]))
    report = citations.check(out.body, {}, [])
    problems = [{"kind": "truncated", "at": len(out.body)}] if out.truncated else []
    item = GeneratedContent(
        workspace_id=project.workspace_id,
        project_id=project.id,
        plan_id=plan.id,
        format=params["format"],
        version=content.next_version(
            ctx.db, GeneratedContent, plan_id=plan.id, format=params["format"]
        ),
        status=RunStatus.READY,
        body=out.body,
        citations=[],
        problems=problems,
        word_count=report.word_count,
        provider=provider.spec.id,
        model=provider.model,
        prompt_ref=baselines.prompt(system).ref,
        job_id=ctx.job_id,
        created_by=None,
    )
    ctx.db.add(item)
    ctx.db.commit()
    return {
        "content_id": str(item.id),
        "input_cut": out.input_cut,
        "passages": out.passages,
    }
