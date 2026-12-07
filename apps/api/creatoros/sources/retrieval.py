"""Hybrid evidence retrieval: Postgres full-text search plus pgvector similarity, combined with
reciprocal rank fusion (RRF), then expanded with neighbouring chunks of the same section.

Every number returned (ranks, scores, distances) is computed here, deterministically.
"""

import logging
import uuid
from dataclasses import dataclass, field

from sqlalchemy import ColumnElement, Text, and_, cast, func, or_, select
from sqlalchemy.orm import Session

from creatoros.ai.gateway import AIGateway
from creatoros.jobs.errors import JobError, RetryableJobError
from creatoros.models import ChunkEmbedding, EvidenceChunk, SourceDocument
from creatoros.sources import service

log = logging.getLogger(__name__)

RRF_K = 60  # the standard constant from Cormack et al. (2009)
CANDIDATES = 50  # per retriever, before fusion
QUERY_EMBED_TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True)
class Passage:
    chunk: EvidenceChunk
    document_title: str
    fused_score: float
    fulltext_rank: int | None
    fulltext_score: float | None
    vector_rank: int | None
    vector_distance: float | None
    before: list[EvidenceChunk] = field(default_factory=list)
    after: list[EvidenceChunk] = field(default_factory=list)


@dataclass(frozen=True)
class SearchResult:
    passages: list[Passage]
    mode: str  # hybrid | fulltext
    notice: str | None
    chunks_in_scope: int
    chunks_with_vectors: int


def _scope(
    workspace_id: uuid.UUID, document_ids: list[uuid.UUID] | None
) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = [EvidenceChunk.workspace_id == workspace_id]
    if document_ids is not None:
        conditions.append(EvidenceChunk.document_id.in_(document_ids))
    return conditions


def _fulltext(
    db: Session, query: str, conditions: list[ColumnElement[bool]]
) -> list[tuple[uuid.UUID, float]]:
    # Any query word may match (OR); cover-density ranking rewards passages that contain more of
    # the words close together. AND matching misses most passages for natural-language questions.
    words = cast(func.plainto_tsquery("english", query), Text)
    tsquery = func.to_tsquery("english", func.replace(words, "&", "|"))
    score = func.ts_rank_cd(EvidenceChunk.tsv, tsquery, 32)  # 32: normalise to 0..1
    rows = db.execute(
        select(EvidenceChunk.id, score)
        .where(*conditions, EvidenceChunk.tsv.op("@@")(tsquery))
        .order_by(score.desc(), EvidenceChunk.document_id, EvidenceChunk.ordinal)
        .limit(CANDIDATES)
    ).all()
    return [(r[0], float(r[1])) for r in rows]


def _vector(
    db: Session,
    vector: list[float],
    provider: str,
    model: str,
    conditions: list[ColumnElement[bool]],
) -> list[tuple[uuid.UUID, float]]:
    distance = ChunkEmbedding.embedding.cosine_distance(vector)
    rows = db.execute(
        select(ChunkEmbedding.chunk_id, distance)
        .join(EvidenceChunk, EvidenceChunk.id == ChunkEmbedding.chunk_id)
        .where(
            *conditions,
            ChunkEmbedding.provider == provider,
            ChunkEmbedding.model == model,
            ChunkEmbedding.dimensions == len(vector),
        )
        .order_by(distance, EvidenceChunk.document_id, EvidenceChunk.ordinal)
        .limit(CANDIDATES)
    ).all()
    return [(r[0], float(r[1])) for r in rows]


def _neighbours(
    db: Session, chunks: list[EvidenceChunk], context: int
) -> dict[uuid.UUID, list[EvidenceChunk]]:
    if context <= 0 or not chunks:
        return {}
    wanted = or_(
        *(
            and_(
                EvidenceChunk.document_id == c.document_id,
                EvidenceChunk.section_id == c.section_id,
                EvidenceChunk.ordinal.between(c.ordinal - context, c.ordinal + context),
                EvidenceChunk.ordinal != c.ordinal,
            )
            for c in chunks
        )
    )
    found = db.scalars(select(EvidenceChunk).where(wanted)).all()
    out: dict[uuid.UUID, list[EvidenceChunk]] = {}
    for c in chunks:
        out[c.id] = sorted(
            (
                n
                for n in found
                if n.document_id == c.document_id
                and n.section_id == c.section_id
                and abs(n.ordinal - c.ordinal) <= context
            ),
            key=lambda n: n.ordinal,
        )
    return out


def search(
    db: Session,
    workspace_id: uuid.UUID,
    query: str,
    *,
    document_ids: list[uuid.UUID] | None = None,
    limit: int = 10,
    context: int = 1,
    use_vectors: bool = True,
) -> SearchResult:
    conditions = _scope(workspace_id, document_ids)
    in_scope = db.scalar(select(func.count(EvidenceChunk.id)).where(*conditions)) or 0
    fulltext = _fulltext(db, query, conditions)

    vector_hits: list[tuple[uuid.UUID, float]] = []
    mode, notice, with_vectors = "fulltext", None, 0
    provider = service.embedding_provider(db, workspace_id) if use_vectors else None
    if not use_vectors:
        notice = "Keyword search only (semantic search was not requested)."
    elif provider is None:
        notice = "Keyword search only: semantic search needs AI enabled and an embedding provider."
    else:
        with_vectors = (
            db.scalar(
                select(func.count())
                .select_from(ChunkEmbedding)
                .join(EvidenceChunk, EvidenceChunk.id == ChunkEmbedding.chunk_id)
                .where(
                    *conditions,
                    ChunkEmbedding.provider == provider.spec.id,
                    ChunkEmbedding.model == provider.model,
                )
            )
            or 0
        )
        if with_vectors == 0:
            notice = (
                f"Keyword search only: no passages are embedded with {provider.spec.name} "
                f"{provider.model} yet."
            )
        else:
            try:
                embedded = AIGateway(db, workspace_id).embed(
                    operation="source.search",
                    texts=[query],
                    purpose="query",
                    timeout=QUERY_EMBED_TIMEOUT_SECONDS,
                )
                vector = embedded.result.vectors[0]
                vector_hits = _vector(db, vector, provider.spec.id, provider.model, conditions)
                mode = "hybrid"
                if with_vectors < in_scope:
                    notice = (
                        f"{in_scope - with_vectors} of {in_scope} passages are not embedded "
                        "yet; they can only match by keywords."
                    )
            except (JobError, RetryableJobError) as exc:
                log.warning("query embedding failed: %s", type(exc).__name__)
                notice = f"Keyword search only: the embedding provider failed ({exc})."

    ft_rank = {cid: (i + 1, score) for i, (cid, score) in enumerate(fulltext)}
    vec_rank = {cid: (i + 1, dist) for i, (cid, dist) in enumerate(vector_hits)}
    fused: dict[uuid.UUID, float] = {}
    for cid in ft_rank.keys() | vec_rank.keys():
        score = 0.0
        if cid in ft_rank:
            score += 1.0 / (RRF_K + ft_rank[cid][0])
        if cid in vec_rank:
            score += 1.0 / (RRF_K + vec_rank[cid][0])
        fused[cid] = score
    if not fused:
        return SearchResult([], mode, notice, in_scope, with_vectors)

    rows = db.execute(
        select(EvidenceChunk, SourceDocument.title)
        .join(SourceDocument, SourceDocument.id == EvidenceChunk.document_id)
        .where(EvidenceChunk.id.in_(list(fused)))
    ).all()
    by_id = {chunk.id: (chunk, title) for chunk, title in rows}
    ordered = sorted(
        by_id,
        key=lambda cid: (-fused[cid], str(by_id[cid][0].document_id), by_id[cid][0].ordinal),
    )[:limit]
    neighbours = _neighbours(db, [by_id[cid][0] for cid in ordered], context)
    passages = []
    for cid in ordered:
        chunk, title = by_id[cid]
        around = neighbours.get(cid, [])
        passages.append(
            Passage(
                chunk=chunk,
                document_title=title,
                fused_score=round(fused[cid], 6),
                fulltext_rank=ft_rank[cid][0] if cid in ft_rank else None,
                fulltext_score=round(ft_rank[cid][1], 6) if cid in ft_rank else None,
                vector_rank=vec_rank[cid][0] if cid in vec_rank else None,
                vector_distance=round(vec_rank[cid][1], 6) if cid in vec_rank else None,
                before=[n for n in around if n.ordinal < chunk.ordinal],
                after=[n for n in around if n.ordinal > chunk.ordinal],
            )
        )
    return SearchResult(passages, mode, notice, in_scope, with_vectors)
