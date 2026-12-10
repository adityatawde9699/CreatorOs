"""Evidence for each sentence: the claims it cites, in their source context, then search.

A cited claim's evidence is its statement, its verified quote and the passage text around that
quote, labelled with the claim's marker ("C4"). A sentence that cites nothing gets the best
passages hybrid search finds in the project's sources ("P1", "P2", numbered per batch).
"""

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from creatoros.models import EvidenceChunk, SourceDocument
from creatoros.models.claims import ExtractedClaim
from creatoros.sources import retrieval
from creatoros.verification.sentences import Sentence

CONTEXT_CHARS = 300  # passage text kept on each side of a cited quote
PASSAGE_CHARS = 900  # passage text kept for a searched passage
SEARCH_LIMIT = 2


@dataclass
class SentenceEvidence:
    sentence: Sentence
    items: list[dict[str, Any]] = field(default_factory=list)
    unknown: list[int] = field(default_factory=list)  # cited numbers not in the claim set


@dataclass
class Gatherer:
    db: Session
    workspace_id: uuid.UUID
    document_ids: list[uuid.UUID]
    claims: dict[int, ExtractedClaim]
    search_mode: str | None = None
    _titles: dict[uuid.UUID, str] = field(default_factory=dict)
    _chunks: dict[uuid.UUID, EvidenceChunk] = field(default_factory=dict)

    def for_sentences(self, sentences: list[Sentence]) -> list[SentenceEvidence]:
        out = [self._cited(s) for s in sentences]
        passage_no = 0
        for ev in out:
            if ev.items:
                continue
            for item in self._searched(ev.sentence):
                passage_no += 1
                item["id"] = f"P{passage_no}"
                ev.items.append(item)
        return out

    def _cited(self, sentence: Sentence) -> SentenceEvidence:
        ev = SentenceEvidence(sentence)
        for n in dict.fromkeys(sentence.cited):
            item = self.claim_item(n)
            if item is None:
                ev.unknown.append(n)
            else:
                ev.items.append(item)
        return ev

    def claim_item(self, n: int) -> dict[str, Any] | None:
        """Claim C{n} as an evidence item, or None when the project has no such claim."""
        claim = self.claims.get(n)
        if claim is None:
            return None
        chunk = self._chunk(claim.chunk_id)
        return {
            "id": f"C{n}",
            "kind": "claim",
            "claim_number": n,
            "claim_id": str(claim.id),
            "chunk_id": str(claim.chunk_id) if claim.chunk_id else None,
            "document_id": str(claim.document_id),
            "document_title": self._title(claim.document_id),
            "page": claim.page,
            "statement": claim.statement,
            "quote": claim.quote,
            "context": _around(chunk, claim) if chunk else claim.quote,
        }

    def _searched(self, sentence: Sentence) -> list[dict[str, Any]]:
        if not self.document_ids:
            return []
        found = retrieval.search(
            self.db,
            self.workspace_id,
            sentence.plain,
            document_ids=self.document_ids,
            limit=SEARCH_LIMIT,
            context=0,
        )
        self.search_mode = found.mode
        return [
            {
                "kind": "passage",
                "claim_number": None,
                "claim_id": None,
                "chunk_id": str(p.chunk.id),
                "document_id": str(p.chunk.document_id),
                "document_title": p.document_title,
                "page": p.chunk.page_start,
                "statement": None,
                "quote": None,
                "context": _clip(p.chunk.text, PASSAGE_CHARS),
            }
            for p in found.passages
        ]

    def _chunk(self, chunk_id: uuid.UUID | None) -> EvidenceChunk | None:
        if chunk_id is None:
            return None
        if chunk_id not in self._chunks:
            chunk = self.db.get(EvidenceChunk, chunk_id)
            if chunk is None:
                return None
            self._chunks[chunk_id] = chunk
        return self._chunks[chunk_id]

    def _title(self, document_id: uuid.UUID) -> str:
        if document_id not in self._titles:
            self._titles[document_id] = (
                self.db.scalar(select(SourceDocument.title).where(SourceDocument.id == document_id))
                or ""
            )
        return self._titles[document_id]


def _around(chunk: EvidenceChunk, claim: ExtractedClaim) -> str:
    """The cited quote with up to CONTEXT_CHARS of its passage on each side."""
    if claim.start_char is None or claim.end_char is None:
        return claim.quote
    start = max(0, claim.start_char - chunk.start_char - CONTEXT_CHARS)
    end = min(len(chunk.text), claim.end_char - chunk.start_char + CONTEXT_CHARS)
    text = chunk.text[start:end].strip()
    return ("…" if start > 0 else "") + text + ("…" if end < len(chunk.text) else "")


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"
