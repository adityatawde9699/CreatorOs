"""Ask the model to split sentences into atomic claims and judge each against its evidence,
then run the code checks, which can only make a verdict stricter."""

import re
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field

from creatoros.ai.errors import ProviderOutputError
from creatoros.ai.gateway import AIGateway
from creatoros.ai.types import ChatMessage
from creatoros.prompts import Prompt, load_prompt
from creatoros.verification import checks
from creatoros.verification.evidence import SentenceEvidence

BATCH_SENTENCES = 6
BATCH_CHARS = 9000  # evidence + sentences per request (about 2,300 tokens)
MAX_OUTPUT_TOKENS = 3000  # ~6 sentences x 3 claims; a cut-off answer is retried per sentence

Verdict = Literal[
    "supported", "partially_supported", "unsupported", "contradicted", "unable_to_verify"
]


class JudgedClaim(BaseModel):
    sentence: str = Field(description='The sentence id, e.g. "S3".')
    claim: str = Field(description="One atomic claim, in plain words.")
    verdict: Verdict
    rationale: str = Field(description="One sentence naming what in the evidence decides it.")
    evidence: list[str] = Field(description="Ids of the evidence relied on, e.g. C4 or P1.")


class Judgement(BaseModel):
    claims: list[JudgedClaim]


def prompt() -> Prompt:
    return load_prompt("content_verify", "v1")


@dataclass
class Result:
    """Claims judged per sentence index; sentences the model returned nothing for map to []."""

    claims: dict[int, list[dict[str, Any]]] = field(default_factory=dict)
    failed: list[int] = field(default_factory=list)  # sentences whose answer couldn't be read


def batches(items: list[SentenceEvidence]) -> list[list[SentenceEvidence]]:
    out: list[list[SentenceEvidence]] = []
    size = 0
    for item in items:
        cost = len(item.sentence.plain) + sum(len(str(e["context"])) for e in item.items)
        if out and len(out[-1]) < BATCH_SENTENCES and size + cost <= BATCH_CHARS:
            out[-1].append(item)
            size += cost
        else:
            out.append([item])
            size = cost
    return out


def render(batch: list[SentenceEvidence]) -> str:
    seen: dict[str, dict[str, Any]] = {}
    for item in batch:
        for e in item.items:
            seen.setdefault(e["id"], e)
    lines = ["Evidence:"]
    for eid, e in seen.items():
        where = e["document_title"] + (f", p. {e['page']}" if e.get("page") else "")
        lines.append(f"\n[{eid}] ({where})")
        if e["kind"] == "claim":
            lines.append(f"Claim: {e['statement']}")
            lines.append(f"Quote: “{e['quote']}”")
        lines.append(f"Passage: “{e['context']}”")
    lines.append("\nSentences:")
    for item in batch:
        ids = ", ".join(e["id"] for e in item.items)
        lines.append(f"S{item.sentence.index + 1} (evidence: {ids}): “{item.sentence.plain}”")
    return "\n".join(lines)


def judge(gateway: AIGateway, batch: list[SentenceEvidence]) -> Result:
    """Judge a batch. If the answer can't be read, each sentence is retried alone first."""
    try:
        parsed = _ask(gateway, batch)
    except ProviderOutputError:
        if len(batch) == 1:
            return Result({}, [batch[0].sentence.index])
        result = Result()
        for item in batch:
            part = judge(gateway, [item])
            result.claims.update(part.claims)
            result.failed += part.failed
        return result
    return Result(_collect(batch, parsed), [])


def _ask(gateway: AIGateway, batch: list[SentenceEvidence]) -> Judgement:
    p = prompt()
    generation = gateway.generate(
        operation="content.verify",
        system=p.text,
        prompt=p,
        messages=[ChatMessage(role="user", content=render(batch))],
        output=Judgement,
        max_tokens=MAX_OUTPUT_TOKENS,
        cache=True,
    )
    assert generation.parsed is not None
    return generation.parsed


def _collect(batch: list[SentenceEvidence], parsed: Judgement) -> dict[int, list[dict[str, Any]]]:
    by_id = {f"S{item.sentence.index + 1}": item for item in batch}
    out: dict[int, list[dict[str, Any]]] = {item.sentence.index: [] for item in batch}
    for c in parsed.claims:
        item = by_id.get(re.sub(r"\s+", "", c.sentence).upper())
        if item is None or not c.claim.strip():
            continue  # a sentence id the model made up, or an empty claim
        out[item.sentence.index].append(assess(item, c))
    return out


def assess(item: SentenceEvidence, c: JudgedClaim) -> dict[str, Any]:
    """The model's verdict, then the code checks against all of the sentence's evidence (a
    number in any of it counts, so a judge citing too few ids can't trigger a false flag)."""
    known = {e["id"]: e for e in item.items}
    ids = dict.fromkeys(x.strip().strip("[]").upper() for x in c.evidence)
    cited = [known[i] for i in ids if i in known]
    found = checks.run(c.claim, item.items)
    found += [
        checks.Check("unknown_citation", f"C{n} is not one of the project's claims", "none")
        for n in item.unknown
    ]
    return {
        "text": c.claim.strip(),
        "judge_verdict": c.verdict,
        "verdict": checks.apply(c.verdict, found),
        "rationale": c.rationale.strip(),
        "evidence_ids": [e["id"] for e in cited],
        "checks": [x.as_json() for x in found],
    }


def without_evidence(item: SentenceEvidence) -> dict[str, Any]:
    """A sentence with no evidence at all is not sent to the model."""
    return {
        "text": item.sentence.plain,
        "judge_verdict": None,
        "verdict": "unable_to_verify",
        "rationale": "No evidence: the sentence cites no claim and search found no passage.",
        "evidence_ids": [],
        "checks": [],
    }


def sentence_checks(item: SentenceEvidence, judged: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Code checks on the sentence as written. Splitting into atomic claims can paraphrase an
    error away (e.g. drop "In 2014,"), so problems in the reader-visible text that none of the
    sentence's claims already shows are reported for the sentence itself."""
    if not item.items:
        return []
    shown = {(c["kind"], c["detail"]) for claim in judged for c in claim["checks"]}
    found = checks.run(item.sentence.plain, item.items)
    return [c.as_json() for c in found if c.effect != "none" and (c.kind, c.detail) not in shown]
