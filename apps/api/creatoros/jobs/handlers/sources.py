"""Source ingestion (parse, structure, chunk, full-text index) and embedding jobs."""

import os
import uuid
from typing import Any

from sqlalchemy import exists, select

from creatoros.ai.gateway import AIGateway
from creatoros.jobs import service as jobs
from creatoros.jobs.context import JobContext
from creatoros.jobs.errors import JobError
from creatoros.jobs.registry import job_handler
from creatoros.models import (
    ChunkEmbedding,
    EvidenceChunk,
    SourceDocument,
    SourceStatus,
    StoredFile,
)
from creatoros.sources import service
from creatoros.sources.parsers import ParseError, parser_for

EMBED_BATCH = 32


def _document(ctx: JobContext, params: dict[str, Any]) -> SourceDocument:
    doc = ctx.db.get(SourceDocument, uuid.UUID(params["document_id"]))
    if doc is None:
        raise JobError("Source not found")
    return doc


@job_handler("source.ingest", queue="docs", max_retries=2, soft_time_limit_seconds=1800)
def ingest_source(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    """Idempotent: a finished source is returned as-is unless `force` is set."""
    doc = _document(ctx, params)
    if doc.status in (SourceStatus.READY, SourceStatus.NEEDS_OCR) and not params.get("force"):
        return {"status": doc.status, "chunks": doc.chunk_count}
    file = ctx.db.get(StoredFile, doc.file_id)
    if file is None:
        raise JobError("The source's file no longer exists")
    doc.status = SourceStatus.PROCESSING
    ctx.db.commit()

    ctx.progress(0.05, step="downloading")
    path = service.download_to_temp(file)
    try:
        ctx.progress(0.2, step="parsing")
        parser = parser_for(doc.content_type)
        try:
            parsed = parser.parse(path)
        except ParseError as exc:
            doc.status = SourceStatus.FAILED
            doc.error = str(exc)
            return {"status": doc.status, "error": doc.error}
    finally:
        os.unlink(path)

    ctx.progress(0.7, step="indexing")
    service.store_index(ctx.db, doc, parsed, f"{parser.name}/{parser.version}")
    ctx.db.commit()
    result: dict[str, Any] = {
        "status": doc.status,
        "sections": doc.section_count,
        "chunks": doc.chunk_count,
        "pages": doc.page_count,
        "warnings": doc.warnings,
        "embedding": "not configured",
    }
    if doc.chunk_count and service.embedding_provider(ctx.db, doc.workspace_id) is not None:
        job = jobs.submit(
            ctx.db,
            workspace_id=doc.workspace_id,
            kind="source.embed",
            input={"document_id": str(doc.id)},
            parent_job_id=ctx.job_id,
        )
        doc.embed_job_id = job.id
        ctx.db.commit()
        result["embedding"] = "queued"
    return result


@job_handler("source.embed", queue="ai", max_retries=3, soft_time_limit_seconds=3600)
def embed_source(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    """Embed chunks that have no vector from the workspace's current embedding model.

    Each batch commits, so a retry or crash resumes where it stopped.
    """
    doc = _document(ctx, params)
    gateway = AIGateway(ctx.db, doc.workspace_id, job_id=ctx.job_id)
    provider = gateway.resolve("embedding")
    missing = (
        select(EvidenceChunk)
        .where(
            EvidenceChunk.document_id == doc.id,
            ~exists().where(
                ChunkEmbedding.chunk_id == EvidenceChunk.id,
                ChunkEmbedding.provider == provider.spec.id,
                ChunkEmbedding.model == provider.model,
            ),
        )
        .order_by(EvidenceChunk.ordinal)
    )
    chunks = list(ctx.db.scalars(missing))
    total, done = len(chunks), 0
    ctx.progress(0.0, step="embedding")
    for i in range(0, total, EMBED_BATCH):
        batch = chunks[i : i + EMBED_BATCH]
        texts = [f"{c.section_path}\n\n{c.text}" if c.section_path else c.text for c in batch]
        result = gateway.embed(operation="source.embed", texts=texts).result
        if len(result.vectors) != len(batch):
            raise JobError("The embedding provider returned the wrong number of vectors.")
        ctx.db.add_all(
            ChunkEmbedding(
                workspace_id=doc.workspace_id,
                chunk_id=c.id,
                document_id=doc.id,
                provider=provider.spec.id,
                model=provider.model,
                dimensions=len(vector),
                embedding=vector,
            )
            for c, vector in zip(batch, result.vectors, strict=True)
        )
        ctx.db.commit()
        done += len(batch)
        ctx.progress(done / total)
    return {"embedded": done, "provider": provider.spec.id, "model": provider.model}
