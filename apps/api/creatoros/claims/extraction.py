"""The model-facing half of claim extraction: batch passages, ask for candidates, and turn
each candidate into a claim row that the guardrails have accepted or rejected."""

import bisect
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

from creatoros.ai.errors import ProviderOutputError
from creatoros.ai.gateway import AIGateway
from creatoros.ai.types import ChatMessage
from creatoros.claims import guardrails
from creatoros.models import ClaimStatus, EvidenceChunk, ExtractedClaim, SourceDocument
from creatoros.prompts import Prompt, load_prompt
from creatoros.sources.service import PATH_SEPARATOR

PROMPT_NAME, PROMPT_VERSION = "claim_extraction", "v1"
BATCH_TOKENS = 1600  # passage tokens per request
MAX_BATCH_CHUNKS = 4
# ~4 passages x 6 claims; a looping answer is cut off and its passages retried one by one.
MAX_OUTPUT_TOKENS = 4000
# Sections whose passages hold no claims of the document's own.
_SKIP_HEADING = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*\.?\s*)?(references|bibliography|works cited|literature cited|"
    r"acknowledge?ments?|funding|author contributions|conflicts? of interest|"
    r"competing interests)\s*$",
    re.IGNORECASE,
)


class Candidate(BaseModel):
    passage: str
    type: Literal["finding", "statistic", "definition", "causal", "limitation"]
    statement: str
    subject: str
    quote: str
    value: str | None
    unit: str | None
    population: str | None
    place: str | None
    period: str | None
    confidence: Literal["low", "medium", "high"]


class CandidateList(BaseModel):
    claims: list[Candidate]


def prompt() -> Prompt:
    return load_prompt(PROMPT_NAME, PROMPT_VERSION)


def skipped(chunk: EvidenceChunk) -> bool:
    """Passages in reference lists, acknowledgements and similar back matter."""
    leaf = chunk.section_path.rsplit(PATH_SEPARATOR.strip(), 1)[-1]
    return bool(_SKIP_HEADING.match(leaf))


def batches(chunks: Sequence[EvidenceChunk]) -> list[list[EvidenceChunk]]:
    """Consecutive passages grouped up to BATCH_TOKENS (a long passage goes alone)."""
    out: list[list[EvidenceChunk]] = []
    current: list[EvidenceChunk] = []
    tokens = 0
    for chunk in chunks:
        if current and (
            tokens + chunk.token_estimate > BATCH_TOKENS or len(current) >= MAX_BATCH_CHUNKS
        ):
            out.append(current)
            current, tokens = [], 0
        current.append(chunk)
        tokens += chunk.token_estimate
    if current:
        out.append(current)
    return out


def _render(doc: SourceDocument, batch: Sequence[EvidenceChunk]) -> str:
    parts = [f"Document: {doc.title}\n"]
    for i, chunk in enumerate(batch, start=1):
        where = [f'id="P{i}"']
        if chunk.section_path:
            where.append(f'section="{chunk.section_path}"')
        if chunk.kind == "table":
            where.append('kind="table"')
        parts.append(f"<passage {' '.join(where)}>\n{chunk.text}\n</passage>")
    return "\n\n".join(parts)


@dataclass
class BatchResult:
    claims: list[ExtractedClaim]
    failed_chunks: int  # passages whose model output could not be read


def extract_batch(
    gateway: AIGateway,
    doc: SourceDocument,
    batch: Sequence[EvidenceChunk],
    *,
    extraction_id: uuid.UUID,
    first_ordinal: int,
) -> BatchResult:
    """Candidates for a batch, checked. If the model's output for a multi-passage batch can't
    be read (malformed or cut off), each passage is retried alone before it counts as failed."""
    try:
        candidates = _ask(gateway, doc, batch)
    except ProviderOutputError:
        if len(batch) == 1:
            return BatchResult([], 1)
        claims: list[ExtractedClaim] = []
        failed = 0
        for chunk in batch:
            part = extract_batch(
                gateway,
                doc,
                [chunk],
                extraction_id=extraction_id,
                first_ordinal=first_ordinal + len(claims),
            )
            claims += part.claims
            failed += part.failed_chunks
        return BatchResult(claims, failed)
    rows = [
        _claim(doc, batch, c, extraction_id=extraction_id, ordinal=first_ordinal + i)
        for i, c in enumerate(candidates)
    ]
    return BatchResult(rows, 0)


def _ask(
    gateway: AIGateway, doc: SourceDocument, batch: Sequence[EvidenceChunk]
) -> list[Candidate]:
    p = prompt()
    generation = gateway.generate(
        operation="claims.extract",
        system=p.text,
        prompt=p,
        messages=[ChatMessage(role="user", content=_render(doc, batch))],
        output=CandidateList,
        max_tokens=MAX_OUTPUT_TOKENS,
        cache=True,
    )
    assert generation.parsed is not None
    return generation.parsed.claims


def _claim(
    doc: SourceDocument,
    batch: Sequence[EvidenceChunk],
    c: Candidate,
    *,
    extraction_id: uuid.UUID,
    ordinal: int,
) -> ExtractedClaim:
    chunk, verdict = _verify(batch, c)
    qualifiers = {
        k: v.strip()
        for k, v in (("population", c.population), ("place", c.place), ("period", c.period))
        if v and v.strip()
    }
    return ExtractedClaim(
        workspace_id=doc.workspace_id,
        extraction_id=extraction_id,
        document_id=doc.id,
        chunk_id=chunk.id if chunk else None,
        ordinal=ordinal,
        status=ClaimStatus.ACCEPTED if verdict.accepted else ClaimStatus.REJECTED,
        rejection_reason=verdict.reason,
        claim_type=c.type,
        statement=c.statement.strip(),
        subject=c.subject.strip(),
        quote=c.quote,
        start_char=verdict.start,
        end_char=verdict.end,
        page=page_at(doc, verdict.start) if verdict.start is not None else None,
        value=verdict.value,
        unit=verdict.unit,
        numbers=[n.as_json() for n in verdict.numbers],
        qualifiers=qualifiers,
        confidence=c.confidence,
    )


def _verify(
    batch: Sequence[EvidenceChunk], c: Candidate
) -> tuple[EvidenceChunk | None, guardrails.Verdict]:
    """Check the candidate against the passage it cites. Models sometimes cite the wrong
    passage id; if the quote is verbatim in another passage of the same request, the claim is
    attributed to that passage instead (the evidence is still exact)."""
    cited = _passage(batch, c.passage)
    order = [cited] if cited is not None else []
    order += [chunk for chunk in batch if chunk is not cited]
    first: tuple[EvidenceChunk | None, guardrails.Verdict] | None = None
    for chunk in order:
        verdict = guardrails.check(
            statement=c.statement,
            claim_type=c.type,
            quote=c.quote,
            value=c.value,
            unit=c.unit,
            passage=chunk.text,
            passage_start=chunk.start_char,
        )
        if first is None:
            first = (chunk, verdict)
        if verdict.reason != "quote_not_found":
            return chunk, verdict
    if cited is None:
        return None, guardrails.Verdict("unknown_passage")
    assert first is not None
    return first


def _passage(batch: Sequence[EvidenceChunk], ref: str) -> EvidenceChunk | None:
    m = re.fullmatch(r"\s*P?(\d+)\s*", ref, re.IGNORECASE)
    if not m:
        return None
    index = int(m.group(1)) - 1
    return batch[index] if 0 <= index < len(batch) else None


def page_at(doc: SourceDocument, offset: int) -> int | None:
    """1-based page holding a character offset, for paged documents."""
    if not doc.page_offsets:
        return None
    return max(1, bisect.bisect_right(doc.page_offsets, offset))
