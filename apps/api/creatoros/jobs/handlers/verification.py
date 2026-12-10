"""Verification job: sentences → evidence → model verdicts → code checks → stored claims."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from creatoros.ai.gateway import AIGateway
from creatoros.content import service as content
from creatoros.jobs.context import JobContext
from creatoros.jobs.errors import JobError
from creatoros.jobs.registry import job_handler
from creatoros.models.content import ContentProject, GeneratedContent, ProjectSource, RunStatus
from creatoros.models.verification import (
    VERDICTS,
    ContentCorrection,
    CorrectionProposal,
    VerificationRun,
    VerifiedClaim,
)
from creatoros.verification import correction, judge, sentences
from creatoros.verification.evidence import Gatherer, SentenceEvidence


def _summary(run: VerificationRun) -> dict[str, Any]:
    return {"status": run.status, "counts": run.counts, "overridden": run.overridden}


@job_handler(
    "content.verify", queue="ai", max_retries=3, soft_time_limit_seconds=3600, resumable=True
)
def verify_content(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    """Resumable: each batch commits its claims together with `sentences_done`."""
    run = ctx.db.get(VerificationRun, uuid.UUID(params["run_id"]))
    if run is None:
        raise JobError("This verification no longer exists.")
    if run.status == RunStatus.READY:
        return _summary(run)
    item = ctx.db.get(GeneratedContent, run.content_id)
    project = ctx.db.get(ContentProject, run.project_id)
    if item is None or project is None or not item.body:
        raise JobError("The draft no longer exists.")

    gateway = AIGateway(ctx.db, run.workspace_id, job_id=ctx.job_id)
    provider = gateway.resolve("llm")
    if run.provider is not None and (run.provider, run.model) != (provider.spec.id, provider.model):
        raise JobError(
            f"The workspace's model changed from {run.provider} {run.model}; verify again instead."
        )
    run.provider, run.model = provider.spec.id, provider.model
    run.prompt_ref = judge.prompt().ref
    run.status = RunStatus.RUNNING
    found = sentences.split(item.body)
    if not run.sentences:
        run.sentences = [
            {"index": s.index, "start": s.start, "end": s.end, "status": "pending"} for s in found
        ]
    ctx.db.commit()

    documents = list(
        ctx.db.scalars(
            select(ProjectSource.document_id).where(ProjectSource.project_id == project.id)
        )
    )
    gatherer = Gatherer(ctx.db, run.workspace_id, documents, content.claim_set(ctx.db, project))
    todo = found[run.sentences_done :]
    ctx.progress(run.sentences_done / max(1, len(found)), step="gathering evidence")
    statements = gatherer.for_sentences([s for s in todo if not s.is_question])
    evidence = {e.sentence.index: e for e in statements}
    items = [evidence.get(s.index) or SentenceEvidence(s) for s in todo]

    ordinal = sum(run.counts.values())
    failed_total = sum(1 for s in run.sentences if s["status"] == "failed")
    ctx.progress(run.sentences_done / max(1, len(found)), step="checking claims")
    for group in judge.batches(items):
        asked = [i for i in group if i.items and not i.sentence.is_question]
        result = judge.judge(gateway, asked) if asked else judge.Result()
        states = list(run.sentences)
        counts = dict(run.counts)
        for i in group:
            s = i.sentence
            if s.is_question:
                status, judged = "question", []
            elif not i.items:
                status, judged = "checked", [judge.without_evidence(i)]
            elif s.index in result.failed:
                status, judged = "failed", []
                failed_total += 1
            else:
                judged = result.claims.get(s.index, [])
                status = "checked" if judged else "no_claims"
            states[s.index] = {
                **states[s.index],
                "status": status,
                "checks": judge.sentence_checks(i, judged) if status != "question" else [],
            }
            for c in judged:
                ctx.db.add(
                    VerifiedClaim(
                        workspace_id=run.workspace_id,
                        run_id=run.id,
                        ordinal=ordinal,
                        sentence_index=s.index,
                        sentence_start=s.start,
                        sentence_end=s.end,
                        evidence=i.items,
                        **c,
                    )
                )
                ordinal += 1
                counts[c["verdict"]] = counts.get(c["verdict"], 0) + 1
                if c["judge_verdict"] and c["verdict"] != c["judge_verdict"]:
                    run.overridden += 1
        run.sentences, run.counts = states, counts
        run.sentences_done = group[-1].sentence.index + 1
        run.search_mode = gatherer.search_mode or run.search_mode
        ctx.db.commit()
        ctx.progress(run.sentences_done / max(1, len(found)))

    asked_total = sum(1 for s in run.sentences if s["status"] in ("checked", "no_claims", "failed"))
    if asked_total and failed_total == asked_total:
        run.status = RunStatus.FAILED
        run.error = "The model's answer could not be read for any sentence."
        ctx.db.commit()
        raise JobError(run.error)
    run.counts = {v: run.counts.get(v, 0) for v in VERDICTS}
    run.status = RunStatus.READY
    run.finished_at = datetime.now(UTC)
    ctx.db.commit()
    return _summary(run)


@job_handler(
    "content.correct", queue="ai", max_retries=3, soft_time_limit_seconds=3600, resumable=True
)
def correct_content(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    """Resumable: each sentence's proposal is committed on its own."""
    fix = ctx.db.get(ContentCorrection, uuid.UUID(params["correction_id"]))
    if fix is None:
        raise JobError("These corrections no longer exist.")
    if fix.status == RunStatus.READY:
        return {"status": fix.status}
    run = ctx.db.get(VerificationRun, fix.verification_id)
    item = ctx.db.get(GeneratedContent, fix.content_id)
    project = ctx.db.get(ContentProject, fix.project_id)
    if run is None or item is None or project is None or not item.body:
        raise JobError("The draft or its verification no longer exists.")

    gateway = AIGateway(ctx.db, fix.workspace_id, job_id=ctx.job_id)
    provider = gateway.resolve("llm")
    fix.provider, fix.model = provider.spec.id, provider.model
    fix.prompt_ref = correction.prompt().ref
    fix.status = RunStatus.RUNNING
    ctx.db.commit()

    by_sentence: dict[int, list[VerifiedClaim]] = {}
    for c in ctx.db.scalars(
        select(VerifiedClaim).where(VerifiedClaim.run_id == run.id).order_by(VerifiedClaim.ordinal)
    ):
        by_sentence.setdefault(c.sentence_index, []).append(c)
    found = {s.index: s for s in sentences.split(item.body)}
    targets = []
    for state in run.sentences:
        claims = [_as_dict(c) for c in by_sentence.get(state["index"], [])]
        flags = state.get("checks", [])
        wanted = (
            state["index"] in fix.sentence_indices
            if fix.sentence_indices is not None
            else correction.needs_correction(claims, flags)
        )
        if state["index"] in found and wanted:
            targets.append((found[state["index"]], claims, flags))
    fix.sentences_total = len(targets)
    ctx.db.commit()

    done = set(
        ctx.db.scalars(
            select(CorrectionProposal.sentence_index).where(
                CorrectionProposal.correction_id == fix.id
            )
        )
    )
    documents = list(
        ctx.db.scalars(
            select(ProjectSource.document_id).where(ProjectSource.project_id == project.id)
        )
    )
    gatherer = Gatherer(ctx.db, fix.workspace_id, documents, content.claim_set(ctx.db, project))
    for n, (sentence, claims, flags) in enumerate(targets):
        if sentence.index in done:
            continue
        ctx.progress(
            n / max(1, len(targets)), step=f"correcting sentence {n + 1} of {len(targets)}"
        )
        stored = by_sentence.get(sentence.index)
        items = stored[0].evidence if stored else gatherer.for_sentences([sentence])[0].items
        paragraph = correction.paragraph_around(item.body, sentence.start, sentence.end)
        evidence = SentenceEvidence(
            sentence, correction.with_paragraph_claims(items, paragraph, gatherer)
        )
        problems = correction.problems_of(claims, flags) or [correction.REQUESTED]
        proposal = correction.correct(gateway, evidence, paragraph, problems)
        ctx.db.add(
            CorrectionProposal(
                workspace_id=fix.workspace_id,
                correction_id=fix.id,
                sentence_index=sentence.index,
                sentence_start=sentence.start,
                sentence_end=sentence.end,
                original=sentence.text,
                action=proposal.action,
                proposed=proposal.proposed,
                problems=problems,
                attempts=proposal.attempts,
                explanation=proposal.explanation,
            )
        )
        ctx.db.commit()

    fix.status = RunStatus.READY
    fix.finished_at = datetime.now(UTC)
    ctx.db.commit()
    return {"status": fix.status, "sentences": fix.sentences_total}


def _as_dict(c: VerifiedClaim) -> dict[str, Any]:
    return {"text": c.text, "verdict": c.verdict, "rationale": c.rationale, "checks": c.checks}
