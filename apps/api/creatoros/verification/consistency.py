"""Do a project's drafts state the same values for the same source claims?

Computed in code from the drafts' text: no model, no job. For each source claim cited by two or
more drafts, the numbers and years each draft writes next to that citation are compared. A
number counts towards a cited claim when that claim's statement or quote has it; a number no
cited claim has counts towards all of them (it is already a verification failure).

A group is a "conflict" when drafts give different values and at least one of them is not in
the source, and "differs" when they differ but every value is in the source (e.g. one draft
quotes the base model's score, the other the big model's).
"""

import re
from dataclasses import dataclass, field
from typing import Any

from creatoros.claims import numbers as num
from creatoros.models.claims import ExtractedClaim
from creatoros.verification import sentences

_YEAR = re.compile(r"(1[89]\d\d|20\d\d|2100)")


@dataclass
class Draft:
    id: str
    format: str
    format_name: str
    version: int
    body: str


@dataclass
class Mention:
    draft: Draft
    sentence: str
    numbers: list[num.Number] = field(default_factory=list)
    keys: set[str] = field(default_factory=set)  # normalised values, for comparison


def _kind(n: num.Number) -> str:
    if n.unit:
        return n.unit
    return "year" if _YEAR.fullmatch(n.text.strip()) else "number"


def _key(n: num.Number) -> str:
    return f"{n.value.normalize():f}"


def check(drafts: list[Draft], claims: dict[int, ExtractedClaim]) -> list[dict[str, Any]]:
    source = {n: num.extract(f"{c.statement} {c.quote}", words=True) for n, c in claims.items()}
    # (claim number, kind) -> draft id -> mention
    groups: dict[tuple[int, str], dict[str, Mention]] = {}
    for draft in drafts:
        for s in sentences.split(draft.body):
            cited = [n for n in dict.fromkeys(s.cited) if n in claims]
            if not cited:
                continue
            for found in num.extract(s.plain):
                owners = [n for n in cited if num.find_match(found, source[n])] or cited
                for n in owners:
                    m = groups.setdefault((n, _kind(found)), {}).setdefault(
                        draft.id, Mention(draft, s.plain)
                    )
                    if _key(found) not in m.keys:
                        m.keys.add(_key(found))
                        m.numbers.append(found)
                        if s.plain not in m.sentence:
                            m.sentence += " … " + s.plain
    out = []
    for (n, kind), by_draft in sorted(groups.items()):
        if len(by_draft) < 2:
            continue
        mentions = list(by_draft.values())
        if all(m.keys == mentions[0].keys for m in mentions):
            continue
        in_source = {
            x.text.strip(): num.find_match(x, source[n]) is not None
            for m in mentions
            for x in m.numbers
        }
        claim = claims[n]
        out.append(
            {
                "claim_number": n,
                "claim_id": str(claim.id),
                "statement": claim.statement,
                "kind": kind,
                "status": "differs" if all(in_source.values()) else "conflict",
                "drafts": [
                    {
                        "content_id": m.draft.id,
                        "format": m.draft.format,
                        "format_name": m.draft.format_name,
                        "version": m.draft.version,
                        "sentence": m.sentence,
                        "values": [
                            {"text": x.text.strip(), "in_source": in_source[x.text.strip()]}
                            for x in m.numbers
                        ],
                    }
                    for m in mentions
                ],
            }
        )
    out.sort(key=lambda g: (g["status"] != "conflict", g["claim_number"]))
    return out
