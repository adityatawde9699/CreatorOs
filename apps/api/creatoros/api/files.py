import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from creatoros import storage
from creatoros.api.common import get_owned
from creatoros.auth.deps import WRITE_ROLES, CurrentPrincipal, Principal, TenantDb, require_role
from creatoros.config import get_settings
from creatoros.files import policy, service
from creatoros.models import FilePurpose, FileStatus, StoredFile

router = APIRouter(prefix="/files", tags=["files"])
Writer = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]


class FileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    purpose: str
    filename: str
    size_bytes: int
    status: str
    detected_content_type: str | None
    sha256: str | None
    rejection_reason: str | None
    inspect_job_id: uuid.UUID | None
    created_at: datetime
    completed_at: datetime | None


class UploadCreate(BaseModel):
    filename: str = Field(min_length=1, max_length=1024)
    size_bytes: int = Field(gt=0)
    purpose: FilePurpose
    content_type: str = Field(default="application/octet-stream", max_length=255)


class UploadInstructions(BaseModel):
    method: Literal["single", "multipart"]
    url: str | None = None
    headers: dict[str, str] | None = None
    part_size: int | None = None
    part_count: int | None = None


class UploadCreated(BaseModel):
    file: FileOut
    upload: UploadInstructions


class PartsRequest(BaseModel):
    part_numbers: list[int] = Field(min_length=1, max_length=100)


class PartUrl(BaseModel):
    part_number: int
    url: str


class CompletedPart(BaseModel):
    part_number: int = Field(ge=1)
    etag: str = Field(min_length=1, max_length=128)


class CompleteRequest(BaseModel):
    parts: list[CompletedPart] | None = None


class DownloadOut(BaseModel):
    url: str
    expires_in: int


class PurposePolicy(BaseModel):
    purpose: FilePurpose
    extensions: list[str]
    max_bytes: int


class UploadPolicy(BaseModel):
    purposes: list[PurposePolicy]
    multipart_threshold_bytes: int
    max_workspace_storage_bytes: int


def _bad_request(exc: service.UploadError) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.get("/policy")
def upload_policy(principal: CurrentPrincipal) -> UploadPolicy:
    """What can be uploaded, so clients don't hard-code the server's rules."""
    s = get_settings()
    return UploadPolicy(
        purposes=[
            PurposePolicy(
                purpose=p, extensions=sorted(policy.EXTENSIONS[p]), max_bytes=policy.max_bytes(p)
            )
            for p in FilePurpose
        ],
        multipart_threshold_bytes=s.multipart_threshold_bytes,
        max_workspace_storage_bytes=s.max_workspace_storage_bytes,
    )


@router.post("/uploads", status_code=status.HTTP_201_CREATED)
def create_upload(body: UploadCreate, principal: Writer, db: TenantDb) -> UploadCreated:
    try:
        file, how = service.create_upload(
            db,
            workspace_id=principal.workspace_id,
            user_id=principal.user_id,
            filename=body.filename,
            size_bytes=body.size_bytes,
            purpose=body.purpose,
            declared_content_type=body.content_type,
        )
    except service.UploadError as exc:
        raise _bad_request(exc) from None
    if isinstance(how, service.SingleUpload):
        upload = UploadInstructions(method="single", url=how.url, headers=how.headers)
    else:
        upload = UploadInstructions(
            method="multipart", part_size=how.part_size, part_count=how.part_count
        )
    return UploadCreated(file=FileOut.model_validate(file), upload=upload)


@router.post("/{file_id}/parts")
def presign_parts(
    file_id: uuid.UUID, body: PartsRequest, principal: Writer, db: TenantDb
) -> list[PartUrl]:
    file = get_owned(db, StoredFile, file_id, principal)
    try:
        urls = service.presign_parts(file, body.part_numbers)
    except service.UploadError as exc:
        raise _bad_request(exc) from None
    return [PartUrl(part_number=n, url=u) for n, u in urls]


@router.post("/{file_id}/complete")
def complete_upload(
    file_id: uuid.UUID, body: CompleteRequest, principal: Writer, db: TenantDb
) -> FileOut:
    file = get_owned(db, StoredFile, file_id, principal)
    parts = [(p.part_number, p.etag) for p in body.parts] if body.parts else None
    try:
        file = service.complete(db, file, principal.user_id, parts)
    except service.UploadError as exc:
        raise _bad_request(exc) from None
    return FileOut.model_validate(file)


@router.post("/{file_id}/abort")
def abort_upload(file_id: uuid.UUID, principal: Writer, db: TenantDb) -> FileOut:
    file = get_owned(db, StoredFile, file_id, principal)
    try:
        return FileOut.model_validate(service.abort(db, file))
    except service.UploadError as exc:
        raise _bad_request(exc) from None


@router.get("")
def list_files(
    principal: CurrentPrincipal,
    db: TenantDb,
    purpose: FilePurpose | None = None,
    file_status: Annotated[FileStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[FileOut]:
    q = select(StoredFile).where(StoredFile.workspace_id == principal.workspace_id)
    if purpose:
        q = q.where(StoredFile.purpose == purpose)
    if file_status:
        q = q.where(StoredFile.status == file_status)
    rows = db.scalars(q.order_by(StoredFile.created_at.desc()).limit(limit))
    return [FileOut.model_validate(f) for f in rows]


@router.get("/{file_id}")
def get_file(file_id: uuid.UUID, principal: CurrentPrincipal, db: TenantDb) -> FileOut:
    return FileOut.model_validate(get_owned(db, StoredFile, file_id, principal))


@router.get("/{file_id}/download")
def download(file_id: uuid.UUID, principal: CurrentPrincipal, db: TenantDb) -> DownloadOut:
    file = get_owned(db, StoredFile, file_id, principal)
    if file.status != FileStatus.VERIFIED:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only verified files can be downloaded")
    return DownloadOut(
        url=storage.presign_get(file.storage_key, file.filename),
        expires_in=get_settings().download_ttl_seconds,
    )


@router.delete("/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_file(file_id: uuid.UUID, principal: Writer, db: TenantDb) -> None:
    try:
        service.delete(db, get_owned(db, StoredFile, file_id, principal), principal.user_id)
    except service.FileInUseError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
