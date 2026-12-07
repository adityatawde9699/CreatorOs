import hashlib
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from creatoros import storage
from creatoros.config import get_settings
from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.files.policy import sanitize_filename
from creatoros.main import app
from creatoros.models import AuditLog, StoredFile, UsageRecord
from tests.helpers import Account, minimal_pdf, mp4_like, signup


@pytest.fixture
def acct() -> Account:
    return signup(TestClient(app), "creator@example.com")


def _create(acct: Account, filename: str, size: int, purpose: str = "document") -> httpx.Response:
    return acct.client.post(
        "/files/uploads",
        json={"filename": filename, "size_bytes": size, "purpose": purpose},
        headers=acct.headers,
    )


def _upload_single(acct: Account, filename: str, data: bytes, purpose: str = "document") -> dict:
    r = _create(acct, filename, len(data), purpose)
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["upload"]["method"] == "single"
    put = httpx.put(created["upload"]["url"], content=data, headers=created["upload"]["headers"])
    assert put.status_code == 200, put.text
    done = acct.client.post(
        f"/files/{created['file']['id']}/complete", json={}, headers=acct.headers
    )
    assert done.status_code == 200, done.text
    # Inspection ran (eager in tests); read the final state.
    return acct.client.get(f"/files/{created['file']['id']}", headers=acct.headers).json()


def test_pdf_upload_is_verified_hashed_metered_and_downloadable(acct: Account) -> None:
    data = minimal_pdf()
    file = _upload_single(acct, "Paper.pdf", data)
    assert file["status"] == "verified"
    assert file["detected_content_type"] == "application/pdf"
    assert file["sha256"] == hashlib.sha256(data).hexdigest()

    job = acct.client.get(f"/jobs/{file['inspect_job_id']}", headers=acct.headers).json()
    assert job["status"] == "succeeded" and job["progress"] == 1.0
    assert job["resource_usage"]["wall_seconds"] >= 0

    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(acct.workspace_id))
        usage = db.scalars(select(UsageRecord)).all()
        assert [(u.capability, int(u.units or 0)) for u in usage] == [("storage", len(data))]

    dl = acct.client.get(f"/files/{file['id']}/download", headers=acct.headers).json()
    got = httpx.get(dl["url"])
    assert got.status_code == 200 and got.content == data
    assert 'filename="Paper.pdf"' in got.headers.get("content-disposition", "")


def test_spoofed_extension_is_rejected_and_bytes_deleted(acct: Account) -> None:
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200
    file = _upload_single(acct, "not-really.pdf", png)
    assert file["status"] == "rejected"
    assert file["rejection_reason"] == "File contents do not match its type."
    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(acct.workspace_id))
        stored = db.get(StoredFile, uuid.UUID(file["id"]))
        assert stored is not None
        assert storage.head(stored.storage_key) is None
    assert acct.client.get(f"/files/{file['id']}/download", headers=acct.headers).status_code == 409


def test_text_files_must_be_utf8_text(acct: Account) -> None:
    ok = _upload_single(acct, "notes.md", "# Héllo\n\nSome *markdown* ✓\n".encode())
    assert ok["status"] == "verified"
    bad = _upload_single(acct, "notes.txt", b"\x00\x01\x02binary\xff")
    assert bad["status"] == "rejected"


def test_presigned_put_enforces_declared_size(acct: Account) -> None:
    created = _create(acct, "a.pdf", 1000).json()
    put = httpx.put(
        created["upload"]["url"], content=minimal_pdf()[:500], headers=created["upload"]["headers"]
    )
    assert put.status_code >= 400
    r = acct.client.post(f"/files/{created['file']['id']}/complete", json={}, headers=acct.headers)
    assert r.status_code == 400 and "No data" in r.json()["detail"]


def test_multipart_upload(acct: Account) -> None:
    data = mp4_like(11 * 1024 * 1024)
    r = _create(acct, "long-recording.mp4", len(data), purpose="media")
    created = r.json()
    upload = created["upload"]
    assert upload["method"] == "multipart" and upload["part_count"] == 3
    file_id = created["file"]["id"]

    urls = acct.client.post(
        f"/files/{file_id}/parts", json={"part_numbers": [1, 2, 3]}, headers=acct.headers
    ).json()
    parts = []
    for p in urls:
        n = p["part_number"]
        chunk = data[(n - 1) * upload["part_size"] : n * upload["part_size"]]
        put = httpx.put(p["url"], content=chunk)
        assert put.status_code == 200
        parts.append({"part_number": n, "etag": put.headers["etag"]})

    incomplete = acct.client.post(
        f"/files/{file_id}/complete", json={"parts": parts[:2]}, headers=acct.headers
    )
    assert incomplete.status_code == 400

    done = acct.client.post(
        f"/files/{file_id}/complete", json={"parts": parts}, headers=acct.headers
    )
    assert done.status_code == 200, done.text
    file = acct.client.get(f"/files/{file_id}", headers=acct.headers).json()
    assert file["status"] == "verified"
    assert file["sha256"] == hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize(
    ("filename", "size", "purpose", "message"),
    [
        ("tool.exe", 100, "document", "Unsupported file type"),
        ("video.mp4", 100, "document", "Unsupported file type"),
        ("paper.pdf", 0, "document", None),
        ("paper.pdf", 10**12, "document", "limit"),
    ],
)
def test_upload_validation(
    acct: Account, filename: str, size: int, purpose: str, message: str | None
) -> None:
    r = _create(acct, filename, size, purpose)
    assert r.status_code in (400, 422)
    if message:
        assert message in r.json()["detail"]


def test_workspace_storage_quota(acct: Account, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "max_workspace_storage_bytes", 1500)
    assert _create(acct, "a.pdf", 1000).status_code == 201
    r = _create(acct, "b.pdf", 1000)
    assert r.status_code == 400 and "storage limit" in r.json()["detail"]


def test_abort_and_delete(acct: Account) -> None:
    pending = _create(acct, "draft.pdf", 100).json()["file"]
    aborted = acct.client.post(f"/files/{pending['id']}/abort", headers=acct.headers).json()
    assert aborted["status"] == "aborted"

    file = _upload_single(acct, "keep.pdf", minimal_pdf())
    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(acct.workspace_id))
        key = db.get(StoredFile, uuid.UUID(file["id"])).storage_key  # type: ignore[union-attr]
    assert acct.client.delete(f"/files/{file['id']}", headers=acct.headers).status_code == 204
    assert storage.head(key) is None
    assert acct.client.get(f"/files/{file['id']}", headers=acct.headers).status_code == 404
    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(acct.workspace_id))
        actions = db.scalars(select(AuditLog.action)).all()
        assert "file.deleted" in actions


def test_object_keys_never_contain_user_filenames(acct: Account) -> None:
    created = _create(acct, "../../etc/passwd.pdf", 100).json()["file"]
    assert created["filename"] == "passwd.pdf"
    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(acct.workspace_id))
        stored = db.get(StoredFile, uuid.UUID(created["id"]))
        assert stored is not None
        assert stored.storage_key == f"ws/{acct.workspace_id}/files/{created['id']}/original"


@pytest.mark.no_db
@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("report.pdf", "report.pdf"),
        ("C:\\Users\\me\\report.pdf", "report.pdf"),
        ("a/b/../c.docx", "c.docx"),
        ("bad\x00name\x1f.txt", "badname.txt"),
        ("...", "file"),
        ("x" * 300 + ".pdf", "x" * 251 + ".pdf"),
    ],
)
def test_sanitize_filename(raw: str, clean: str) -> None:
    assert sanitize_filename(raw) == clean


def test_upload_policy_matches_server_rules(client: TestClient) -> None:
    acct = signup(client, "policy@example.com")
    body = client.get("/files/policy", headers=acct.headers).json()
    by_purpose = {p["purpose"]: p for p in body["purposes"]}
    assert ".pdf" in by_purpose["document"]["extensions"]
    assert ".mp4" in by_purpose["media"]["extensions"]
    assert by_purpose["document"]["max_bytes"] > 0
    assert body["multipart_threshold_bytes"] > 0
    assert client.get("/files/policy").status_code == 401
