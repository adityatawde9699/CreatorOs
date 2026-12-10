from creatoros.models.ai import AIResponseCache, ModelPrice
from creatoros.models.audit import AuditLog
from creatoros.models.claims import (
    CLAIM_TYPES,
    ClaimExtraction,
    ClaimStatus,
    ExtractedClaim,
    ExtractionStatus,
)
from creatoros.models.content import (
    AUDIENCES,
    COMPLEXITIES,
    FORMATS,
    TONES,
    ContentPlan,
    ContentProject,
    GeneratedContent,
    ProjectClaim,
    ProjectSource,
    RunStatus,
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
from creatoros.models.verification import VERDICTS, VerificationRun, VerifiedClaim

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
    "content_project",
    "project_source",
    "project_claim",
    "content_plan",
    "generated_content",
    "verification_run",
    "verified_claim",
)

__all__ = [
    "AUDIENCES",
    "CLAIM_TYPES",
    "COMPLEXITIES",
    "FORMATS",
    "TENANT_TABLES",
    "TONES",
    "VERDICTS",
    "AIResponseCache",
    "AuditLog",
    "ChunkEmbedding",
    "ClaimExtraction",
    "ClaimStatus",
    "ContentPlan",
    "ContentProject",
    "EvidenceChunk",
    "ExtractedClaim",
    "ExtractionStatus",
    "FilePurpose",
    "FileStatus",
    "GeneratedContent",
    "JobStatus",
    "Membership",
    "ModelPrice",
    "ProcessingJob",
    "ProjectClaim",
    "ProjectSource",
    "ProviderConfig",
    "RefreshToken",
    "Role",
    "RunStatus",
    "SourceDocument",
    "SourceSection",
    "SourceStatus",
    "StoredFile",
    "UsageRecord",
    "User",
    "VerificationRun",
    "VerifiedClaim",
    "Workspace",
]
