"""S3-compatible object storage. Object keys never contain user-supplied names."""

import contextlib
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from creatoros.config import get_settings


def _client(endpoint: str) -> Any:
    s = get_settings()
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        region_name=s.s3_region,
        aws_access_key_id=s.s3_access_key,
        aws_secret_access_key=s.s3_secret_key.get_secret_value(),
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


@lru_cache
def client() -> Any:
    return _client(get_settings().s3_endpoint)


@lru_cache
def presign_client() -> Any:
    s = get_settings()
    return _client(s.s3_public_endpoint or s.s3_endpoint)


def bucket() -> str:
    return get_settings().s3_bucket


def object_key(workspace_id: uuid.UUID, file_id: uuid.UUID) -> str:
    return f"ws/{workspace_id}/files/{file_id}/original"


def derived_key(workspace_id: uuid.UUID, asset_id: uuid.UUID, name: str) -> str:
    return f"ws/{workspace_id}/media/{asset_id}/{name}"


def ensure_bucket() -> None:
    """Create the bucket if missing and allow browser uploads from the web origin."""
    s3 = client()
    try:
        s3.head_bucket(Bucket=bucket())
    except ClientError:
        s3.create_bucket(Bucket=bucket())
    s3.put_bucket_cors(
        Bucket=bucket(),
        CORSConfiguration={
            "CORSRules": [
                {
                    "AllowedOrigins": [get_settings().web_origin],
                    "AllowedMethods": ["PUT", "GET", "HEAD"],
                    "AllowedHeaders": ["*"],
                    "ExposeHeaders": ["ETag"],
                    "MaxAgeSeconds": 3600,
                }
            ]
        },
    )


def presign_put(key: str, content_type: str, size: int) -> str:
    url: str = presign_client().generate_presigned_url(
        "put_object",
        Params={"Bucket": bucket(), "Key": key, "ContentType": content_type, "ContentLength": size},
        ExpiresIn=get_settings().presign_ttl_seconds,
    )
    return url


def create_multipart(key: str, content_type: str) -> str:
    upload_id: str = client().create_multipart_upload(
        Bucket=bucket(), Key=key, ContentType=content_type
    )["UploadId"]
    return upload_id


def presign_part(key: str, upload_id: str, part_number: int) -> str:
    url: str = presign_client().generate_presigned_url(
        "upload_part",
        Params={"Bucket": bucket(), "Key": key, "UploadId": upload_id, "PartNumber": part_number},
        ExpiresIn=get_settings().presign_ttl_seconds,
    )
    return url


def complete_multipart(key: str, upload_id: str, parts: list[tuple[int, str]]) -> None:
    client().complete_multipart_upload(
        Bucket=bucket(),
        Key=key,
        UploadId=upload_id,
        MultipartUpload={"Parts": [{"PartNumber": n, "ETag": etag} for n, etag in sorted(parts)]},
    )


def abort_multipart(key: str, upload_id: str) -> None:
    with contextlib.suppress(ClientError):  # already completed or aborted
        client().abort_multipart_upload(Bucket=bucket(), Key=key, UploadId=upload_id)


@dataclass(frozen=True)
class ObjectInfo:
    size: int
    content_type: str | None


def head(key: str) -> ObjectInfo | None:
    try:
        r = client().head_object(Bucket=bucket(), Key=key)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
            return None
        raise
    return ObjectInfo(size=int(r["ContentLength"]), content_type=r.get("ContentType"))


def iter_object(key: str, chunk_size: int = 8 * 1024 * 1024) -> Iterator[bytes]:
    """Stream an object without loading it into memory."""
    body = client().get_object(Bucket=bucket(), Key=key)["Body"]
    try:
        yield from body.iter_chunks(chunk_size)
    finally:
        body.close()


def put_file(key: str, path: str, content_type: str) -> None:
    """Upload a local file (multipart for large files)."""
    client().upload_file(path, bucket(), key, ExtraArgs={"ContentType": content_type})


def download_file(key: str, path: str) -> None:
    client().download_file(bucket(), key, path)


def presign_get(
    key: str, filename: str, *, inline: bool = False, expires_in: int | None = None
) -> str:
    safe = filename.replace('"', "")
    disposition = "inline" if inline else "attachment"
    url: str = presign_client().generate_presigned_url(
        "get_object",
        Params={
            "Bucket": bucket(),
            "Key": key,
            "ResponseContentDisposition": f'{disposition}; filename="{safe}"',
        },
        ExpiresIn=expires_in or get_settings().download_ttl_seconds,
    )
    return url


def delete(key: str) -> None:
    client().delete_object(Bucket=bucket(), Key=key)
