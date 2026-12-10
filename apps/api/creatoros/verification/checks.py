"""Deterministic checks that run beside the model's verdict and can make it stricter.

Each check compares one atomic claim with the evidence the judge relied on. A check never
makes a verdict more lenient: the final verdict is the stricter of the model's and the
strictest check's effect (order in `VERDICTS`).

- number_not_in_evidence: a number the claim states appears nowhere in the evidence.
- unit_mismatch: the value appears, but only with a different unit.
- year_from_a_name: the claim uses a year as a date ("in 2014") where the evidence has that
  year only inside a name ("WMT 2014").
- scope_broadened: the claim says "all", "always", "worldwide"... and the evidence doesn't.
- hedge_dropped: a cited quote hedges ("may", "suggests", "approximately") and the claim
  states the same thing without any hedge.
"""

import re
from dataclasses import dataclass
from typing import Any

from creatoros.claims import numbers as num
from creatoros.models.verification import VERDICTS

UNSUPPORTED = "unsupported"
PARTIAL = "partially_supported"

# Words that widen a claim, in groups of the same meaning: "every" in a claim is backed by
# "all" in the evidence.
_SCOPE_GROUPS = (
    ("all", "every", "each", "entire", "whole"),
    ("always", "invariably"),
    ("never",),
    ("global", "globally", "worldwide", "universal", "universally", "everywhere"),
    ("everyone", "everybody"),
    ("nobody", "noone"),
    ("proves", "proven", "proved", "guarantees", "guaranteed"),
)
_SCOPE_GROUP = {w: i for i, group in enumerate(_SCOPE_GROUPS) for w in group}
_HEDGES = (
    "may",
    "might",
    "suggest",
    "suggests",
    "suggested",
    "suspect",
    "likely",
    "possibly",
    "perhaps",
    "approximately",
    "roughly",
    "estimated",
    "hypothesize",
    "hypothesized",
    "hypothesise",
    "hypothesised",
)
_YEAR = re.compile(r"\b(1[89]\d\d|20\d\d|2100)\b")
_DATE_WORDS = {
    "in",
    "since",
    "by",
    "from",
    "during",
    "until",
    "till",
    "before",
    "after",
    "through",
    "between",
    "and",
    "to",
    "of",
    "the",
    "early",
    "late",
    "mid",
    "around",
    "circa",
    "c.",
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
}


@dataclass(frozen=True)
class Check:
    kind: str
    detail: str
    effect: str  # a verdict, or "none"

    def as_json(self) -> dict[str, str]:
        return {"kind": self.kind, "detail": self.detail, "effect": self.effect}


def run(claim: str, evidence: list[dict[str, Any]]) -> list[Check]:
    text = " ".join(
        str(e.get(k) or "") for e in evidence for k in ("statement", "quote", "context")
    )
    quotes = [str(e["quote"]) for e in evidence if e.get("quote")]
    return [
        *_numbers(claim, text),
        *_years(claim, text),
        *_scope(claim, text),
        *_hedges(claim, quotes),
    ]


def apply(judge: str | None, checks: list[Check]) -> str:
    """The stricter of the judge's verdict and every check's effect."""
    verdict = judge or "unable_to_verify"
    for c in checks:
        if c.effect != "none" and VERDICTS.index(c.effect) > VERDICTS.index(verdict):
            verdict = c.effect
    return verdict


def _numbers(claim: str, evidence: str) -> list[Check]:
    found = num.extract(evidence, words=True)
    out: list[Check] = []
    for n in num.extract(claim):
        if _YEAR.fullmatch(n.text.strip()):
            continue  # years are checked by _years
        if num.find_match(n, found):
            continue
        same_value = [c for c in found if c.value == n.value]
        if same_value:
            units = ", ".join(sorted({c.unit or "no unit" for c in same_value}))
            out.append(
                Check("unit_mismatch", f"{n.text}: the evidence has it as {units}", UNSUPPORTED)
            )
        else:
            out.append(
                Check("number_not_in_evidence", f"{n.text} is not in the evidence", UNSUPPORTED)
            )
    return out


def _years(claim: str, evidence: str) -> list[Check]:
    out: list[Check] = []
    for m in _YEAR.finditer(claim):
        year = m.group(0)
        as_date = [_is_date(evidence, e.start()) for e in re.finditer(rf"\b{year}\b", evidence)]
        if not as_date:
            out.append(
                Check("number_not_in_evidence", f"{year} is not in the evidence", UNSUPPORTED)
            )
        elif _is_date(claim, m.start()) and not any(as_date):
            name = _word_before(evidence, evidence.find(year))
            out.append(
                Check(
                    "year_from_a_name",
                    f"{year} is used as a date, but the evidence has it only in a name "
                    f"(“{name} {year}”)",
                    UNSUPPORTED,
                )
            )
    return out


def _is_date(text: str, at: int) -> bool:
    """A year used as a time, not as part of a name: "in 2014", "the 2019 heatwave",
    "(2017)"; but not "WMT 2014" or "NeurIPS 2017"."""
    before = _word_before(text, at)
    if not before or text[at - 1 : at] in "(,\u2013-/":
        return True
    if before.lower() in _DATE_WORDS:
        return True
    return not before[:1].isupper()


def _word_before(text: str, at: int) -> str:
    m = re.search(r"([\w.]+)\W*$", text[:at])
    return m.group(1) if m else ""


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]+", text.lower()))


def _scope(claim: str, evidence: str) -> list[Check]:
    backed = {_SCOPE_GROUP[w] for w in _words(evidence) if w in _SCOPE_GROUP}
    added = sorted(w for w in _words(claim) if w in _SCOPE_GROUP and _SCOPE_GROUP[w] not in backed)
    if not added:
        return []
    listed = ", ".join(f"“{w}”" for w in added)
    return [Check("scope_broadened", f"The claim says {listed}; the evidence doesn't", PARTIAL)]


def _hedges(claim: str, quotes: list[str]) -> list[Check]:
    if _words(claim) & set(_HEDGES):
        return []
    for quote in quotes:
        hedges = sorted(_words(quote) & set(_HEDGES))
        if hedges:
            listed = ", ".join(f"“{w}”" for w in hedges)
            return [
                Check("hedge_dropped", f"The source hedges ({listed}); the claim doesn't", PARTIAL)
            ]
    return []
