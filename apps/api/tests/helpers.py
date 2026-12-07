from dataclasses import dataclass
from typing import Any

import httpx
from fastapi.testclient import TestClient

PASSWORD = "correct horse battery"


@dataclass
class Account:
    email: str
    workspace_id: str
    token: str
    client: TestClient

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


def signup(client: TestClient, email: str, workspace: str = "Studio") -> Account:
    r = client.post(
        "/auth/signup",
        json={
            "email": email,
            "password": PASSWORD,
            "display_name": email.split("@")[0],
            "workspace_name": workspace,
        },
    )
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return Account(email, body["workspace_id"], body["access_token"], client)


def minimal_pdf() -> bytes:
    """A small valid PDF (one empty page)."""
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def mp4_like(size: int) -> bytes:
    """Bytes with a real ISO-BMFF `ftyp` header followed by padding (enough for type sniffing)."""
    head = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"
    return head + b"\x00" * (size - len(head))


def upload(acct: Account, filename: str, data: bytes, purpose: str = "document") -> dict[str, Any]:
    """Upload through the real presigned-URL flow; inspection runs eagerly in tests."""
    r = acct.client.post(
        "/files/uploads",
        json={"filename": filename, "size_bytes": len(data), "purpose": purpose},
        headers=acct.headers,
    )
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["upload"]["method"] == "single"
    put = httpx.put(created["upload"]["url"], content=data, headers=created["upload"]["headers"])
    assert put.status_code == 200, put.text
    done = acct.client.post(
        f"/files/{created['file']['id']}/complete", json={}, headers=acct.headers
    )
    assert done.status_code == 200, done.text
    file: dict[str, Any] = acct.client.get(
        f"/files/{created['file']['id']}", headers=acct.headers
    ).json()
    return file
