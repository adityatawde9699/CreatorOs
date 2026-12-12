"""Sources: create from a verified document file, ingest, index, and remove."""

import hashlib
import os
import tempfile
import uuid

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from creatoros import audit, storage
from creatoros.ai.errors import ProviderNotConfiguredError
from creatoros.ai.gateway import AIGateway, ResolvedProvider
from creatoros.db.base import uuid7
from creatoros.files import policy
from creatoros.jobs import messages as job_messages
from creatoros.jobs import service as jobs
from creatoros.models import (
    ClaimExtraction,
    EvidenceChunk,
    FilePurpose,
    FileStatus,
    JobStatus,
    ProcessingJob,
    SourceDocument,
    SourceSection,
    SourceStatus,
    StoredFile,
    Workspace,
)
from creatoros.sources import chunking, structure
from creatoros.sources.parsers import ParsedDocument

PATH_SEPARATOR = " › "  # noqa: RUF001


class SourceError(Exception):
    """Client-correctable problem; the message is shown to the user."""


def create(
    db: Session, *, workspace_id: uuid.UUID, user_id: uuid.UUID, file: StoredFile
) -> SourceDocument:
    """Register a verified document file as a source and queue its ingestion (idempotent)."""
    existing = db.scalar(
        select(SourceDocument).where(
            SourceDocument.workspace_id == workspace_id, SourceDocument.file_id == file.id
        )
    )
    if existing is not None:
        return existing
    if file.purpose != FilePurpose.DOCUMENT:
        raise SourceError("Only document files (PDF, Word, text, Markdown) can be sources.")
    if file.status != FileStatus.VERIFIED:
        raise SourceError("The file has not been verified yet.")
    content_type = policy.content_type_for(FilePurpose.DOCUMENT, file.filename)
    assert content_type is not None  # enforced when the upload was created
    doc = SourceDocument(
        workspace_id=workspace_id,
        file_id=file.id,
        created_by=user_id,
        title=file.filename,
        content_type=content_type,
        sha256=file.sha256,
        warnings=[],
    )
    db.add(doc)
    db.flush()
    audit.record(
        db,
        "source.created",
        workspace_id=workspace_id,
        actor_user_id=user_id,
        target_type="source_document",
        target_id=doc.id,
        data={"filename": file.filename},
    )
    job = jobs.submit(
        db,
        workspace_id=workspace_id,
        kind="source.ingest",
        input={"document_id": str(doc.id)},
        created_by=user_id,
        idempotency_key=f"source.ingest:{doc.id}",
    )
    doc.ingest_job_id = job.id
    db.commit()
    return doc


def reingest(db: Session, doc: SourceDocument, user_id: uuid.UUID) -> SourceDocument:
    # Commit the new state before dispatching: a fast worker may finish before we return.
    doc.status = SourceStatus.QUEUED
    doc.error = None
    db.commit()
    job = jobs.submit(
        db,
        workspace_id=doc.workspace_id,
        kind="source.ingest",
        input={"document_id": str(doc.id), "force": True},
        created_by=user_id,
    )
    doc.ingest_job_id = job.id  # only this column is written, so a finished job isn't undone
    db.commit()
    db.refresh(doc)
    return doc


def remove(db: Session, doc: SourceDocument, user_id: uuid.UUID) -> None:
    """Delete the source and everything derived from it. The file itself is kept."""
    audit.record(
        db,
        "source.deleted",
        workspace_id=doc.workspace_id,
        actor_user_id=user_id,
        target_type="source_document",
        target_id=doc.id,
        data={"title": doc.title},
    )
    db.delete(doc)
    db.commit()


def effective_status(db: Session, doc: SourceDocument) -> tuple[str, str | None]:
    """The source's status, accounting for an ingest job that failed or was cancelled."""
    if doc.status in (SourceStatus.QUEUED, SourceStatus.PROCESSING) and doc.ingest_job_id:
        job = db.get(ProcessingJob, doc.ingest_job_id)
        if job is not None and job.status == JobStatus.FAILED:
            return SourceStatus.FAILED, job_messages.error_message(job, "Ingestion failed.")
        if job is not None and job.status == JobStatus.CANCELLED:
            return SourceStatus.FAILED, "Ingestion was cancelled."
    return doc.status, doc.error


def embedding_provider(db: Session, workspace_id: uuid.UUID) -> ResolvedProvider | None:
    """The workspace's embedding provider, or None if AI is off or none is configured."""
    workspace = db.get(Workspace, workspace_id)
    if workspace is None or not workspace.ai_enabled:
        return None
    try:
        return AIGateway(db, workspace_id).resolve("embedding")
    except ProviderNotConfiguredError:
        return None


def download_to_temp(file: StoredFile) -> str:
    """Stream the stored object to a private temporary file; the caller deletes it."""
    fd, path = tempfile.mkstemp(prefix="creatoros-src-")
    with os.fdopen(fd, "wb") as out:
        for chunk in storage.iter_object(file.storage_key):
            out.write(chunk)
    return path


def store_index(db: Session, doc: SourceDocument, parsed: ParsedDocument, parser: str) -> None:
    """Replace the document's text, sections and chunks in one transaction (re-runnable).

    Claim extractions go too: their spans point into the old text and passages.
    """
    built = structure.build(parsed)
    chunks = chunking.chunk(built)
    db.execute(delete(ClaimExtraction).where(ClaimExtraction.document_id == doc.id))
    db.execute(delete(EvidenceChunk).where(EvidenceChunk.document_id == doc.id))
    db.execute(delete(SourceSection).where(SourceSection.document_id == doc.id))
    section_ids = [uuid7() for _ in built.sections]
    db.add_all(
        SourceSection(
            id=section_ids[s.ordinal],
            workspace_id=doc.workspace_id,
            document_id=doc.id,
            ordinal=s.ordinal,
            parent_id=section_ids[s.parent] if s.parent is not None else None,
            level=s.level,
            heading=s.heading,
            heading_path=s.path,
            start_char=s.start,
            end_char=s.end,
            page_start=s.page_start,
            page_end=s.page_end,
        )
        for s in built.sections
    )
    db.flush()
    paths = {s.ordinal: PATH_SEPARATOR.join(s.path) for s in built.sections}
    db.add_all(
        EvidenceChunk(
            workspace_id=doc.workspace_id,
            document_id=doc.id,
            section_id=section_ids[c.section],
            ordinal=i,
            kind=c.kind,
            text=built.text[c.start : c.end],
            section_path=paths[c.section],
            start_char=c.start,
            end_char=c.end,
            page_start=built.page_at(c.start),
            page_end=built.page_at(c.end - 1),
            token_estimate=c.tokens,
            content_hash=hashlib.sha256(built.text[c.start : c.end].encode()).hexdigest(),
        )
        for i, c in enumerate(chunks)
    )
    doc.text = built.text
    doc.page_count = parsed.page_count
    doc.page_offsets = built.page_offsets
    doc.section_count = len(built.sections)
    doc.chunk_count = len(chunks)
    doc.parser = parser
    doc.warnings = list(parsed.warnings)
    if parsed.title:
        doc.title = parsed.title[:500]
    doc.error = None
    doc.status = SourceStatus.NEEDS_OCR if parsed.needs_ocr else SourceStatus.READY
