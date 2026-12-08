from creatoros.models.ai import AIResponseCache, ModelPrice
from creatoros.models.audit import AuditLog
from creatoros.models.claims import (
    CLAIM_TYPES,
    ClaimExtraction,
    ClaimStatus,
    ExtractedClaim,
    ExtractionStatus,
)
from creatoros.models.files import FilePurpose, FileStatus, StoredFile
from creatoros.models.identity import Membership, RefreshToken, Role, User, Workspace
from creatoros.models.jobs import JobStatus, ProcessingJob
from creatoros.models.sources import (
    ChunkEmbedding,
    EvidenceChunk,
    SourceDocument,
    SourceSection,
    SourceStatus,
)
from creatoros.models.usage import ProviderConfig, UsageRecord

# Tables isolated per workspace by Postgres row-level security (see the RLS migration).
TENANT_TABLES = (
    "processing_job",
    "usage_record",
    "provider_config",
    "audit_log",
    "stored_file",
    "ai_response_cache",
    "source_document",
    "source_section",
    "evidence_chunk",
    "chunk_embedding",
    "claim_extraction",
    "extracted_claim",
)

__all__ = [
    "CLAIM_TYPES",
    "TENANT_TABLES",
    "AIResponseCache",
    "AuditLog",
    "ChunkEmbedding",
    "ClaimExtraction",
    "ClaimStatus",
    "EvidenceChunk",
    "ExtractedClaim",
    "ExtractionStatus",
    "FilePurpose",
    "FileStatus",
    "JobStatus",
    "Membership",
    "ModelPrice",
    "ProcessingJob",
    "ProviderConfig",
    "RefreshToken",
    "Role",
    "SourceDocument",
    "SourceSection",
    "SourceStatus",
    "StoredFile",
    "UsageRecord",
    "User",
    "Workspace",
]
