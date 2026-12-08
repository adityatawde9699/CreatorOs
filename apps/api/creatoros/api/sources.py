import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from creatoros.api.common import get_owned
from creatoros.auth.deps import WRITE_ROLES, CurrentPrincipal, Principal, TenantDb, require_role
from creatoros.claims import service as claims
from creatoros.jobs import service as jobs
from creatoros.models import (
    ChunkEmbedding,
    EvidenceChunk,
    SourceDocument,
    SourceSection,
    SourceStatus,
    StoredFile,
)
from creatoros.sources import retrieval, service

router = APIRouter(prefix="/sources", tags=["sources"])
Writer = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]


class SourceOut(BaseModel):
    id: uuid.UUID
    file_id: uuid.UUID
    title: str
    status: str
    error: str | None
    content_type: str
    page_count: int | None
    section_count: int
    chunk_count: int
    warnings: list[str]
    parser: str | None
    ingest_job_id: uuid.UUID | None
    embed_job_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class SectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    ordinal: int
    parent_id: uuid.UUID | None
    level: int
    heading: str | None
    heading_path: list[str]
    start_char: int
    end_char: int
    page_start: int | None
    page_end: int | None


class EmbeddingCoverage(BaseModel):
    provider: str
    model: str
    dimensions: int
    chunks: int


class SourceDetail(SourceOut):
    sections: list[SectionOut]
    embeddings: list[EmbeddingCoverage]
    embedding_available: bool


class ChunkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    document_id: uuid.UUID
    section_id: uuid.UUID
    ordinal: int
    kind: str
    text: str
    section_path: str
    start_char: int
    end_char: int
    page_start: int | None
    page_end: int | None
    token_estimate: int


class SourceCreate(BaseModel):
    file_id: uuid.UUID


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    document_ids: list[uuid.UUID] | None = Field(default=None, max_length=100)
    limit: int = Field(default=10, ge=1, le=50)
    context: int = Field(default=1, ge=0, le=3)
    semantic: bool = True


class PassageOut(BaseModel):
    chunk: ChunkOut
    document_title: str
    fused_score: float
    fulltext_rank: int | None
    fulltext_score: float | None
    vector_rank: int | None
    vector_distance: float | None
    before: list[ChunkOut]
    after: list[ChunkOut]


class SearchOut(BaseModel):
    mode: str
    notice: str | None
    chunks_in_scope: int
    chunks_with_vectors: int
    passages: list[PassageOut]


def _out(db: Session, doc: SourceDocument) -> SourceOut:
    state, error = service.effective_status(db, doc)
    return SourceOut(
        id=doc.id,
        file_id=doc.file_id,
        title=doc.title,
        status=state,
        error=error,
        content_type=doc.content_type,
        page_count=doc.page_count,
        section_count=doc.section_count,
        chunk_count=doc.chunk_count,
        warnings=list(doc.warnings or []),
        parser=doc.parser,
        ingest_job_id=doc.ingest_job_id,
        embed_job_id=doc.embed_job_id,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


@router.get("")
def list_sources(
    principal: CurrentPrincipal,
    db: TenantDb,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[SourceOut]:
    rows = db.scalars(
        select(SourceDocument)
        .where(SourceDocument.workspace_id == principal.workspace_id)
        .order_by(SourceDocument.created_at.desc())
        .limit(limit)
    )
    return [_out(db, d) for d in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_source(body: SourceCreate, principal: Writer, db: TenantDb) -> SourceOut:
    file = get_owned(db, StoredFile, body.file_id, principal)
    try:
        doc = service.create(
            db, workspace_id=principal.workspace_id, user_id=principal.user_id, file=file
        )
    except service.SourceError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    return _out(db, doc)


@router.post("/search")
def search_sources(body: SearchRequest, principal: CurrentPrincipal, db: TenantDb) -> SearchOut:
    if body.document_ids is not None:
        for doc_id in body.document_ids:
            get_owned(db, SourceDocument, doc_id, principal)
    result = retrieval.search(
        db,
        principal.workspace_id,
        body.query,
        document_ids=body.document_ids,
        limit=body.limit,
        context=body.context,
        use_vectors=body.semantic,
    )
    db.commit()  # persist usage records for the query embedding
    return SearchOut(
        mode=result.mode,
        notice=result.notice,
        chunks_in_scope=result.chunks_in_scope,
        chunks_with_vectors=result.chunks_with_vectors,
        passages=[
            PassageOut(
                chunk=ChunkOut.model_validate(p.chunk),
                document_title=p.document_title,
                fused_score=p.fused_score,
                fulltext_rank=p.fulltext_rank,
                fulltext_score=p.fulltext_score,
                vector_rank=p.vector_rank,
                vector_distance=p.vector_distance,
                before=[ChunkOut.model_validate(c) for c in p.before],
                after=[ChunkOut.model_validate(c) for c in p.after],
            )
            for p in result.passages
        ],
    )


@router.get("/{source_id}")
def get_source(source_id: uuid.UUID, principal: CurrentPrincipal, db: TenantDb) -> SourceDetail:
    doc = get_owned(db, SourceDocument, source_id, principal)
    sections = db.scalars(
        select(SourceSection)
        .where(SourceSection.document_id == doc.id)
        .order_by(SourceSection.ordinal)
    )
    coverage = db.execute(
        select(
            ChunkEmbedding.provider,
            ChunkEmbedding.model,
            ChunkEmbedding.dimensions,
            func.count(),
        )
        .where(ChunkEmbedding.document_id == doc.id)
        .group_by(ChunkEmbedding.provider, ChunkEmbedding.model, ChunkEmbedding.dimensions)
        .order_by(ChunkEmbedding.provider, ChunkEmbedding.model)
    ).all()
    return SourceDetail(
        **_out(db, doc).model_dump(),
        sections=[SectionOut.model_validate(s) for s in sections],
        embeddings=[
            EmbeddingCoverage(provider=p, model=m, dimensions=d, chunks=n)
            for p, m, d, n in coverage
        ],
        embedding_available=service.embedding_provider(db, principal.workspace_id) is not None,
    )


@router.get("/{source_id}/chunks")
def list_chunks(
    source_id: uuid.UUID,
    principal: CurrentPrincipal,
    db: TenantDb,
    section_id: uuid.UUID | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ChunkOut]:
    doc = get_owned(db, SourceDocument, source_id, principal)
    q = select(EvidenceChunk).where(EvidenceChunk.document_id == doc.id)
    if section_id is not None:
        q = q.where(EvidenceChunk.section_id == section_id)
    rows = db.scalars(q.order_by(EvidenceChunk.ordinal).offset(offset).limit(limit))
    return [ChunkOut.model_validate(c) for c in rows]


@router.post("/{source_id}/reingest")
def reingest_source(source_id: uuid.UUID, principal: Writer, db: TenantDb) -> SourceOut:
    doc = get_owned(db, SourceDocument, source_id, principal)
    state, _ = service.effective_status(db, doc)
    if state in (SourceStatus.QUEUED, SourceStatus.PROCESSING):
        raise HTTPException(status.HTTP_409_CONFLICT, "This source is already being processed.")
    run = claims.latest(db, doc)
    if run is not None and claims.effective_status(db, run)[0] in claims.ACTIVE:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Wait for claim extraction to finish before re-processing."
        )
    return _out(db, service.reingest(db, doc, principal.user_id))


@router.post("/{source_id}/embed")
def embed_source(source_id: uuid.UUID, principal: Writer, db: TenantDb) -> SourceOut:
    """Embed passages with the workspace's current embedding model (e.g. after adding one)."""
    doc = get_owned(db, SourceDocument, source_id, principal)
    if doc.status != SourceStatus.READY:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only ready sources can be embedded.")
    if service.embedding_provider(db, principal.workspace_id) is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Enable AI and add an embedding provider in Settings first.",
        )
    job = jobs.submit(
        db,
        workspace_id=principal.workspace_id,
        kind="source.embed",
        input={"document_id": str(doc.id)},
        created_by=principal.user_id,
    )
    doc.embed_job_id = job.id
    db.commit()
    return _out(db, doc)


@router.delete("/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_source(source_id: uuid.UUID, principal: Writer, db: TenantDb) -> None:
    service.remove(db, get_owned(db, SourceDocument, source_id, principal), principal.user_id)
