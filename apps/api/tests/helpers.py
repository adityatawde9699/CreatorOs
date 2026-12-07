from dataclasses import dataclass
from typing import Any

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
