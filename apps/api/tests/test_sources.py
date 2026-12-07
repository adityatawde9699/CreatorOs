"""Sources end to end: upload → ingest job → sections and chunks → hybrid search."""

import hashlib
import json
import math
import uuid
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from creatoros import storage
from creatoros.ai import factory
from creatoros.ai.catalog import get_spec
from creatoros.ai.providers.openai_compat import OpenAICompatible
from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.main import app
from creatoros.models import (
    AuditLog,
    ChunkEmbedding,
    EvidenceChunk,
    SourceDocument,
    StoredFile,
    UsageRecord,
)
from creatoros.sources import retrieval
from tests import doc_fixtures as F
from tests.ai_fakes import FakeHTTP, openai_embeddings
from tests.helpers import Account, mp4_like, signup, upload

GUIDE = """# Heat Guide

Cities are warmer than the countryside at night.

## Measuring temperatures

Place each sensor two metres above the ground. Record the temperature every ten minutes.

## Trees

Street trees cool dense districts. Shade lowers surface temperatures during heatwaves.
"""


@pytest.fixture
def acct() -> Account:
    return signup(TestClient(app), "researcher@example.com")


def add_source(acct: Account, filename: str, data: bytes) -> dict[str, Any]:
    file = upload(acct, filename, data)
    assert file["status"] == "verified", file
    r = acct.client.post("/sources", json={"file_id": file["id"]}, headers=acct.headers)
    assert r.status_code == 201, r.text
    # Ingestion ran eagerly; read the final state.
    detail: dict[str, Any] = acct.client.get(
        f"/sources/{r.json()['id']}", headers=acct.headers
    ).json()
    return detail


def search(acct: Account, query: str, **body: Any) -> dict[str, Any]:
    r = acct.client.post("/sources/search", json={"query": query, **body}, headers=acct.headers)
    assert r.status_code == 200, r.text
    result: dict[str, Any] = r.json()
    return result


def test_markdown_source_is_indexed_with_sections_and_exact_chunks(acct: Account) -> None:
    src = add_source(acct, "guide.md", GUIDE.encode())
    assert src["status"] == "ready" and src["error"] is None
    assert src["title"] == "Heat Guide"
    assert src["parser"] == "markdown/1"
    assert [(s["level"], s["heading_path"]) for s in src["sections"]] == [
        (0, []),  # the title section: its heading is the document's name, not a path
        (2, ["Measuring temperatures"]),
        (2, ["Trees"]),
    ]
    assert src["embedding_available"] is False and src["embeddings"] == []

    job = acct.client.get(f"/jobs/{src['ingest_job_id']}", headers=acct.headers).json()
    assert job["status"] == "succeeded"
    assert job["output"]["chunks"] == src["chunk_count"] == 3
    assert job["output"]["embedding"] == "not configured"

    chunks = acct.client.get(f"/sources/{src['id']}/chunks", headers=acct.headers).json()
    assert [c["section_path"] for c in chunks] == ["", "Measuring temperatures", "Trees"]
    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(acct.workspace_id))
        doc = db.get(SourceDocument, uuid.UUID(src["id"]))
        assert doc is not None and doc.text is not None
        for c in db.scalars(select(EvidenceChunk).where(EvidenceChunk.document_id == doc.id)):
            assert c.text == doc.text[c.start_char : c.end_char]
            assert c.content_hash == hashlib.sha256(c.text.encode()).hexdigest()


def test_keyword_search_finds_passages_with_headings(acct: Account) -> None:
    add_source(acct, "guide.md", GUIDE.encode())
    result = search(acct, "temperature sensors")  # stemmed: matches "temperatures", "sensor"
    assert result["mode"] == "fulltext"
    assert "Keyword search only" in result["notice"]
    top = result["passages"][0]
    assert top["chunk"]["section_path"] == "Measuring temperatures"
    assert top["fulltext_rank"] == 1 and top["vector_rank"] is None
    assert top["fused_score"] == round(1 / (retrieval.RRF_K + 1), 6)
    assert top["document_title"] == "Heat Guide"
    # Any word may match: a question with words the passage lacks still finds it.
    question = search(acct, "how do the sensors work")["passages"][0]
    assert question["chunk"]["section_path"] == "Measuring temperatures"
    assert search(acct, "zebra giraffe")["passages"] == []
    assert search(acct, "the and of")["passages"] == []  # only stop words


def test_pdf_source_passages_carry_pages_and_context(acct: Account) -> None:
    src = add_source(acct, "heat.pdf", F.two_column_pdf())
    assert src["status"] == "ready" and src["page_count"] == 2
    assert src["title"] == "Urban Heat and Night-time Temperatures"

    heat = search(acct, "heatwaves", context=1)["passages"][0]
    assert heat["chunk"]["section_path"] == "2 Results"
    assert heat["chunk"]["page_start"] == 1
    trees = search(acct, "planting trees densest streets")["passages"][0]
    assert trees["chunk"]["section_path"] == "3 Discussion"
    assert trees["chunk"]["page_start"] == trees["chunk"]["page_end"] == 2

    table = search(acct, "District Mean night temperature Dense Park")["passages"][0]
    assert table["chunk"]["kind"] == "table"
    # Context comes only from the same section, in order.
    assert [c["section_path"] for c in table["before"]] == ["2 Results"]
    assert table["before"][0]["ordinal"] == table["chunk"]["ordinal"] - 1


def test_scanned_pdf_is_marked_for_ocr(acct: Account) -> None:
    src = add_source(acct, "scan.pdf", F.scanned_pdf())
    assert src["status"] == "needs_ocr"
    assert src["chunk_count"] == 0
    assert "OCR" in src["warnings"][0]


def test_unreadable_document_fails_with_a_reason(acct: Account) -> None:
    src = add_source(acct, "broken.docx", b"PK\x03\x04" + b"\x00" * 200)
    assert src["status"] == "failed"
    assert src["error"] == "The file is not a readable Word document."


def test_only_verified_document_files_become_sources(acct: Account) -> None:
    media = upload(acct, "clip.mp4", mp4_like(4096), purpose="media")
    r = acct.client.post("/sources", json={"file_id": media["id"]}, headers=acct.headers)
    assert r.status_code == 400 and "document" in r.json()["detail"]

    pending = acct.client.post(
        "/files/uploads",
        json={"filename": "later.md", "size_bytes": 10, "purpose": "document"},
        headers=acct.headers,
    ).json()["file"]
    r = acct.client.post("/sources", json={"file_id": pending["id"]}, headers=acct.headers)
    assert r.status_code == 400 and "verified" in r.json()["detail"]


def test_creating_a_source_twice_returns_the_same_source(acct: Account) -> None:
    file = upload(acct, "guide.md", GUIDE.encode())
    first = acct.client.post("/sources", json={"file_id": file["id"]}, headers=acct.headers)
    second = acct.client.post("/sources", json={"file_id": file["id"]}, headers=acct.headers)
    assert first.json()["id"] == second.json()["id"]
    assert len(acct.client.get("/sources", headers=acct.headers).json()) == 1


def test_a_file_in_use_cannot_be_deleted_until_its_source_is(acct: Account) -> None:
    src = add_source(acct, "guide.md", GUIDE.encode())
    r = acct.client.delete(f"/files/{src['file_id']}", headers=acct.headers)
    assert r.status_code == 409 and "source" in r.json()["detail"]
    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(acct.workspace_id))
        file = db.get(StoredFile, uuid.UUID(src["file_id"]))
        assert file is not None and storage.head(file.storage_key) is not None  # bytes kept

    assert acct.client.delete(f"/sources/{src['id']}", headers=acct.headers).status_code == 204
    assert acct.client.get(f"/sources/{src['id']}", headers=acct.headers).status_code == 404
    assert acct.client.delete(f"/files/{src['file_id']}", headers=acct.headers).status_code == 204
    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(acct.workspace_id))
        assert db.scalars(select(EvidenceChunk)).all() == []
        actions = [a.action for a in db.scalars(select(AuditLog).order_by(AuditLog.created_at))]
        assert actions[-3:] == ["source.created", "source.deleted", "file.deleted"]


def test_reingest_rebuilds_the_index(acct: Account) -> None:
    src = add_source(acct, "guide.md", GUIDE.encode())
    old = {
        c["id"]
        for c in acct.client.get(f"/sources/{src['id']}/chunks", headers=acct.headers).json()
    }
    r = acct.client.post(f"/sources/{src['id']}/reingest", headers=acct.headers)
    assert r.status_code == 200
    again = acct.client.get(f"/sources/{src['id']}", headers=acct.headers).json()
    assert again["status"] == "ready" and again["ingest_job_id"] != src["ingest_job_id"]
    new = {
        c["id"]
        for c in acct.client.get(f"/sources/{src['id']}/chunks", headers=acct.headers).json()
    }
    assert len(new) == 3 and not old & new


def test_embed_requires_an_embedding_provider(acct: Account) -> None:
    src = add_source(acct, "guide.md", GUIDE.encode())
    r = acct.client.post(f"/sources/{src['id']}/embed", headers=acct.headers)
    assert r.status_code == 409 and "embedding provider" in r.json()["detail"]


# --- semantic search with a deterministic fake embedding model ---

DIMS = 64


def bag_of_words(text: str) -> list[float]:
    """Hashed bag-of-words, L2-normalised: similar wording gives similar vectors."""
    vector = [0.0] * DIMS
    for word in text.lower().split():
        word = word.strip(".,:;!?#|")
        if word:
            vector[int(hashlib.md5(word.encode()).hexdigest(), 16) % DIMS] += 1.0  # noqa: S324
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm for v in vector]


@pytest.fixture
def embedder(monkeypatch: pytest.MonkeyPatch) -> FakeHTTP:
    def respond(request: httpx2.Request) -> httpx2.Response:
        texts = json.loads(request.content)["input"]
        return openai_embeddings([bag_of_words(t) for t in texts])

    fake = FakeHTTP(respond)

    def build(
        provider_id: str, api_key: str | None, base_url: str | None, timeout: float | None = None
    ) -> Any:
        spec = get_spec(provider_id)
        return OpenAICompatible(
            spec.id,
            spec.name,
            api_key or "x",
            base_url=base_url,
            max_retries=0,
            http_client=fake.client(),
        )

    monkeypatch.setattr(factory, "_build", build)
    return fake


@pytest.fixture
def ai_acct(acct: Account) -> Account:
    r = acct.client.patch("/providers/settings", json={"ai_enabled": True}, headers=acct.headers)
    assert r.status_code == 200
    r = acct.client.post(
        "/providers/configs",
        json={
            "capability": "embedding",
            "provider": "openai",
            "model": "text-embedding-3-small",
            "api_key": "sk-test",
        },
        headers=acct.headers,
    )
    assert r.status_code == 201, r.text
    return acct


def test_ingest_embeds_chunks_and_search_is_hybrid(ai_acct: Account, embedder: FakeHTTP) -> None:
    src = add_source(ai_acct, "guide.md", GUIDE.encode())
    assert src["embedding_available"] is True
    assert src["embeddings"] == [
        {"provider": "openai", "model": "text-embedding-3-small", "dimensions": DIMS, "chunks": 3}
    ]
    embed_job = ai_acct.client.get(f"/jobs/{src['embed_job_id']}", headers=ai_acct.headers).json()
    assert embed_job["status"] == "succeeded" and embed_job["output"]["embedded"] == 3
    # The heading path is embedded with the passage, for context.
    assert embedder.body(0)["input"][1].startswith("Measuring temperatures\n\n")

    result = search(ai_acct, "street trees shade")
    assert result["mode"] == "hybrid" and result["notice"] is None
    assert result["chunks_in_scope"] == result["chunks_with_vectors"] == 3
    top = result["passages"][0]
    assert top["chunk"]["section_path"] == "Trees"
    assert top["fulltext_rank"] == 1 and top["vector_rank"] == 1
    assert top["fused_score"] == round(2 / (retrieval.RRF_K + 1), 6)  # computed, not estimated
    assert embedder.body()["input"] == ["street trees shade"]

    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(ai_acct.workspace_id))
        ops = [u.operation for u in db.scalars(select(UsageRecord)) if u.capability == "embedding"]
        assert ops == ["source.embed", "source.search"]

    keyword = search(ai_acct, "street trees shade", semantic=False)
    assert keyword["mode"] == "fulltext" and "not requested" in keyword["notice"]


def test_search_falls_back_to_keywords_when_the_provider_fails(
    ai_acct: Account, embedder: FakeHTTP
) -> None:
    add_source(ai_acct, "guide.md", GUIDE.encode())
    embedder.handler = lambda request: httpx2.Response(503, json={"error": {"message": "down"}})
    result = search(ai_acct, "street trees")
    assert result["mode"] == "fulltext"
    assert "embedding provider failed" in result["notice"]
    assert result["passages"][0]["chunk"]["section_path"] == "Trees"


def test_partially_embedded_sources_are_reported(ai_acct: Account, embedder: FakeHTTP) -> None:
    src = add_source(ai_acct, "guide.md", GUIDE.encode())
    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(ai_acct.workspace_id))
        first = db.scalars(select(ChunkEmbedding).limit(1)).one()
        db.delete(first)
        db.commit()
    result = search(ai_acct, "temperature")
    assert result["mode"] == "hybrid"
    assert (
        result["notice"] == "1 of 3 passages are not embedded yet; they can only match by keywords."
    )
    # Re-embedding fills only the gap.
    r = ai_acct.client.post(f"/sources/{src['id']}/embed", headers=ai_acct.headers)
    job = ai_acct.client.get(f"/jobs/{r.json()['embed_job_id']}", headers=ai_acct.headers).json()
    assert job["output"]["embedded"] == 1


def test_search_never_returns_another_workspaces_passages(acct: Account) -> None:
    add_source(acct, "guide.md", GUIDE.encode())
    other = signup(TestClient(app), "other@example.com", "Other")
    result = search(other, "temperature")
    assert result["passages"] == [] and result["chunks_in_scope"] == 0
    assert other.client.get("/sources", headers=other.headers).json() == []
