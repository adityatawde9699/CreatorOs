"""Propose fixes for sentences a verification found unsupported or contradicted.

For each such sentence the model rewrites it from its own evidence only (or proposes removing
it). Code then re-verifies the rewrite exactly as a draft is verified: the judge splits and
judges it, and the code checks run on its claims and on the sentence as written. A rewrite
that still fails gets one more round with the new problems; after that, the proposal is to
remove the sentence. Every attempt is kept. Nothing is applied until a person accepts it.
"""

import re
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field

from creatoros.ai.errors import ProviderOutputError
from creatoros.ai.gateway import AIGateway
from creatoros.ai.types import ChatMessage
from creatoros.content import citations
from creatoros.prompts import Prompt, load_prompt
from creatoros.verification import judge
from creatoros.verification.evidence import Gatherer, SentenceEvidence
from creatoros.verification.sentences import Sentence

MAX_ROUNDS = 2
# The problem given when a person asks to rewrite a sentence verification didn't fail.
REQUESTED = {
    "text": "(the sentence as written)",
    "verdict": "requested",
    "rationale": "The author asked for a rewrite that keeps to the evidence.",
    "checks": [],
}
FAILING = ("unsupported", "contradicted")
PASSING = ("supported", "partially_supported")


class Rewrite(BaseModel):
    action: Literal["rewrite", "remove"]
    sentence: str = Field(description="The corrected sentence; empty when removing.")
    explanation: str = Field(description="One sentence: what changed and why.")


def prompt() -> Prompt:
    return load_prompt("content_correct", "v1")


def needs_correction(claims: list[dict[str, Any]], sentence_checks: list[dict[str, Any]]) -> bool:
    return any(c["verdict"] in FAILING for c in claims) or any(
        c.get("effect") in FAILING for c in sentence_checks
    )


def problems_of(
    claims: list[dict[str, Any]], sentence_checks: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The claims and sentence checks that make the sentence need correcting."""
    out = [
        {
            "text": c["text"],
            "verdict": c["verdict"],
            "rationale": c["rationale"],
            "checks": [x for x in c["checks"] if x.get("effect") != "none"],
        }
        for c in claims
        if c["verdict"] in FAILING
    ]
    out += [
        {
            "text": "(the sentence as written)",
            "verdict": x["effect"],
            "rationale": "",
            "checks": [x],
        }
        for x in sentence_checks
        if x.get("effect") in FAILING
    ]
    return out


def paragraph_around(body: str, start: int, end: int) -> str:
    """The paragraph containing a sentence, so a rewrite still fits its neighbours."""
    left = body.rfind("\n\n", 0, start)
    right = body.find("\n\n", end)
    return body[left + 2 if left >= 0 else 0 : right if right >= 0 else len(body)].strip()


def render(item: SentenceEvidence, paragraph: str, problems: list[dict[str, Any]]) -> str:
    lines = [f"Sentence: “{item.sentence.text}”", "", f"Paragraph: “{paragraph}”", "", "Problems:"]
    for p in problems:
        detail = "; ".join(x["detail"] for x in p["checks"])
        lines.append(
            f"- {p['text']} — {p['verdict']}"
            + (f": {p['rationale']}" if p["rationale"] else "")
            + (f" (code check: {detail})" if detail else "")
        )
    lines.append("\nEvidence:")
    for e in item.items:
        where = e["document_title"] + (f", p. {e['page']}" if e.get("page") else "")
        lines.append(f"\n[{e['id']}] ({where})")
        if e["kind"] == "claim":
            lines.append(f"Claim: {e['statement']}")
            lines.append(f"Quote: “{e['quote']}”")
        lines.append(f"Passage: “{e['context']}”")
    return "\n".join(lines)


def with_paragraph_claims(
    items: list[dict[str, Any]], paragraph: str, gatherer: Gatherer
) -> list[dict[str, Any]]:
    """The sentence's evidence plus the claims its paragraph cites. A rewrite may lean on them:
    they are verified claims of the project, and the rewrite is judged against their quotes."""
    have = {e["claim_number"] for e in items if e["kind"] == "claim"}
    extra = []
    for n in dict.fromkeys(n for _s, _e, nums in citations.markers(paragraph) for n in nums):
        if n in have:
            continue
        claim = gatherer.claim_item(n)
        if claim is not None:
            extra.append(claim)
    return [*items, *extra]


@dataclass
class Proposal:
    action: str
    proposed: str
    explanation: str
    attempts: list[dict[str, Any]]


def correct(
    gateway: AIGateway,
    item: SentenceEvidence,
    paragraph: str,
    problems: list[dict[str, Any]],
) -> Proposal:
    attempts: list[dict[str, Any]] = []
    current = problems
    for _ in range(MAX_ROUNDS):
        try:
            rewrite = _ask(gateway, item, paragraph, current)
        except ProviderOutputError:
            attempts.append({"sentence": "", "explanation": "", "error": "unreadable answer"})
            continue
        text = " ".join(rewrite.sentence.split())
        if rewrite.action == "remove" or not text:
            return Proposal("remove", "", rewrite.explanation.strip(), attempts)
        attempt = recheck(gateway, item, text)
        attempt["explanation"] = rewrite.explanation.strip()
        attempts.append(attempt)
        if attempt["passed"]:
            return Proposal("rewrite", text, attempt["explanation"], attempts)
        current = attempt["problems"]
    if all("error" in a for a in attempts):
        reason = "The model's answer could not be read, so no rewrite was checked."
    else:
        reason = f"No rewrite was supported by the evidence after {MAX_ROUNDS} attempts."
    return Proposal("remove", "", reason, attempts)


def recheck(gateway: AIGateway, item: SentenceEvidence, text: str) -> dict[str, Any]:
    """Verify a rewritten sentence against the original sentence's evidence."""
    cited = tuple(n for _s, _e, nums in citations.markers(text) for n in nums)
    allowed = {e["claim_number"] for e in item.items if e["kind"] == "claim"}
    sentence = Sentence(item.sentence.index, 0, len(text), text, cited)
    unknown = sorted({n for n in cited if n not in allowed})
    candidate = SentenceEvidence(sentence, item.items, unknown=unknown)
    result = judge.judge(gateway, [candidate])
    claims = result.claims.get(item.sentence.index, [])
    flags = judge.sentence_checks(candidate, claims)
    problems = problems_of(claims, flags)
    if unknown:
        markers = ", ".join(f"C{n}" for n in unknown)
        problems.append(
            {
                "text": "(citations)",
                "verdict": "unsupported",
                "rationale": f"It cites {markers}, which is not in this sentence's evidence.",
                "checks": [],
            }
        )
    readable = item.sentence.index not in result.failed
    return {
        "sentence": text,
        "claims": claims,
        "checks": flags,
        "problems": problems,
        "passed": readable and not problems and all(c["verdict"] in PASSING for c in claims),
    }


def _ask(
    gateway: AIGateway, item: SentenceEvidence, paragraph: str, problems: list[dict[str, Any]]
) -> Rewrite:
    p = prompt()
    generation = gateway.generate(
        operation="content.correct",
        system=p.text,
        prompt=p,
        messages=[ChatMessage(role="user", content=render(item, paragraph, problems))],
        output=Rewrite,
        max_tokens=800,
        cache=True,
    )
    assert generation.parsed is not None
    return generation.parsed


def apply(body: str, changes: list[tuple[int, int, str]]) -> str:
    """Replace sentence spans (start, end, new text; empty removes) in the original body."""
    out = body
    for start, end, text in sorted(changes, key=lambda c: c[0], reverse=True):
        if text:
            out = out[:start] + text + out[end:]
            continue
        # Removing: take the space after the sentence (or before it, at the end of a line), and
        # a list bullet left with nothing after it.
        tail = re.match(r"[ \t]*", out[end:])
        cut_end = end + (tail.end() if tail else 0)
        line_start = out.rfind("\n", 0, start) + 1
        prefix = out[line_start:start]
        if re.fullmatch(r"\s*(?:[-*+]|\d+[.)])\s*", prefix) and out[cut_end : cut_end + 1] in (
            "\n",
            "",
        ):
            start = line_start
            cut_end += 1 if out[cut_end : cut_end + 1] == "\n" else 0
        elif out[cut_end : cut_end + 1] in ("\n", "") and prefix.endswith(" "):
            start -= len(prefix) - len(prefix.rstrip(" "))
        out = out[:start] + out[cut_end:]
    return re.sub(r"\n{3,}", "\n\n", out).strip()
