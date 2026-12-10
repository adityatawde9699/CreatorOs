"""Systems A and B of the evaluation, for comparison with the full pipeline (C).

A writes from the paper's full text in one call: no retrieval, claims or verification.
B retrieves passages with the product's hybrid search and writes from them, citing [P3].
Both use the same format briefs and length targets as the product's writer.
"""

import uuid
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from creatoros.ai.gateway import AIGateway, Generation
from creatoros.ai.types import ChatMessage
from creatoros.content import formats
from creatoros.content.generation import LANGUAGES
from creatoros.models import EvidenceChunk
from creatoros.models.content import ContentProject
from creatoros.prompts import Prompt, load_prompt
from creatoros.sources import retrieval

FULL_TEXT_CHARS = 120_000  # what system A sends; longer papers are cut, and the cut is recorded
RAG_PASSAGES = 10
PASSAGE_CHARS = 1500


def prompt(system: str) -> Prompt:
    return load_prompt("eval_direct" if system == "A" else "eval_rag", "v1")


@dataclass
class Baseline:
    body: str
    truncated: bool  # the model stopped at its token limit
    input_cut: bool = False  # A only: the paper was longer than FULL_TEXT_CHARS
    passages: list[dict[str, str]] = field(default_factory=list)  # B only: id, chunk_id, text


def _system(p: Prompt, project: ContentProject, format_id: str) -> str:
    fmt = formats.spec(format_id)
    return p.render(
        language=LANGUAGES.get(project.language, project.language),
        audience=project.audience,
        tone=project.tone,
        complexity=project.complexity,
        format_name=fmt.name,
        format_structure=fmt.structure,
        min_words=str(fmt.words[0]),
        max_words=str(fmt.words[1]),
    )


def full_text(db: Session, document_id: uuid.UUID) -> str:
    chunks = db.scalars(
        select(EvidenceChunk.text)
        .where(EvidenceChunk.document_id == document_id)
        .order_by(EvidenceChunk.ordinal)
    )
    return "\n\n".join(chunks)


def direct(
    gateway: AIGateway, db: Session, project: ContentProject, format_id: str, document_id: uuid.UUID
) -> Baseline:
    p = prompt("A")
    text = full_text(db, document_id)
    cut = len(text) > FULL_TEXT_CHARS
    message = f"{_header(project)}\n\nPaper:\n{text[:FULL_TEXT_CHARS]}"
    return _write(gateway, p, project, format_id, "eval.direct", message, input_cut=cut)


def rag(
    gateway: AIGateway, db: Session, project: ContentProject, format_id: str, document_id: uuid.UUID
) -> Baseline:
    p = prompt("B")
    query = f"{project.title}. {project.brief}".strip()
    found = retrieval.search(
        db, project.workspace_id, query, document_ids=[document_id], limit=RAG_PASSAGES, context=1
    )
    passages = []
    for i, hit in enumerate(found.passages, start=1):
        text = "\n".join(c.text for c in [*hit.before, hit.chunk, *hit.after])
        passages.append(
            {"id": f"P{i}", "chunk_id": str(hit.chunk.id), "text": text[:PASSAGE_CHARS]}
        )
    rendered = "\n\n".join(f"[{x['id']}]\n{x['text']}" for x in passages)
    message = f"{_header(project)}\n\nPassages:\n\n{rendered}"
    out = _write(gateway, p, project, format_id, "eval.rag", message)
    out.passages = passages
    return out


def _header(project: ContentProject) -> str:
    return f"Title: {project.title}\nBrief: {project.brief or '(none given)'}"


def _write(
    gateway: AIGateway,
    p: Prompt,
    project: ContentProject,
    format_id: str,
    operation: str,
    message: str,
    *,
    input_cut: bool = False,
) -> Baseline:
    fmt = formats.spec(format_id)
    generation: Generation[BaseModel] = gateway.generate(
        operation=f"{operation}.{format_id}",
        system=_system(p, project, format_id),
        prompt=p,
        messages=[ChatMessage(role="user", content=message)],
        max_tokens=min(16000, fmt.words[1] * 3 + 500),
        cache=True,
    )
    return Baseline(generation.result.text.strip(), generation.result.truncated, input_cut)


class Covered(BaseModel):
    finding: int
    covered: Literal["yes", "partly", "no"]
    reason: str = Field(max_length=500)


class Coverage(BaseModel):
    findings: list[Covered]


def coverage(gateway: AIGateway, body: str, findings: list[str]) -> list[Covered]:
    """Which key findings the content conveys: an AI estimate, reported as one."""
    p = load_prompt("eval_coverage", "v1")
    listed = "\n".join(f"{i}. {f}" for i, f in enumerate(findings, start=1))
    generation = gateway.generate(
        operation="eval.coverage",
        system=p.text,
        prompt=p,
        messages=[ChatMessage(role="user", content=f"Content:\n{body}\n\nKey findings:\n{listed}")],
        output=Coverage,
        max_tokens=200 + 120 * len(findings),
        cache=True,
    )
    assert generation.parsed is not None
    by_number = {c.finding: c for c in generation.parsed.findings}
    return [
        by_number.get(i, Covered(finding=i, covered="no", reason="Not answered by the model."))
        for i in range(1, len(findings) + 1)
    ]
