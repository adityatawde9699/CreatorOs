"""Deterministic checks on generated text: citation markers and uncited numbers.

The generator may cite only the claim numbers in the plan, as [C12] (several as [C3, C7]).
Code parses every marker, maps it to a claim, and records problems: unknown numbers, claims
cited outside the sections they were planned for, and numbers in a sentence that none of the
sentence's cited claims states. Judging meaning is 1d's job; these checks never need a model.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal

from creatoros.claims import numbers

_MARKER_GROUP = re.compile(r"\[(C\d+(?:\s*[,;]\s*C\d+)*)\]")
_HEADING = re.compile(r"^#{1,6}\s+(.*)$", re.MULTILINE)
_LIST_MARKER = re.compile(r"^\s*(?:\d+[.)]|[-*+])\s+", re.MULTILINE)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[])|\n{2,}")


@dataclass
class ClaimRef:
    number: int
    claim_id: str
    values: frozenset[Decimal]  # numbers the claim states (statement and verified value)
    sections: frozenset[int]  # plan section indexes that may use it


@dataclass
class Report:
    citations: list[dict[str, object]] = field(default_factory=list)
    problems: list[dict[str, object]] = field(default_factory=list)
    word_count: int = 0


def markers(text: str) -> list[tuple[int, int, list[int]]]:
    """(start, end, claim numbers) for every marker group in the text."""
    out = []
    for m in _MARKER_GROUP.finditer(text):
        nums = [int(x) for x in re.findall(r"C(\d+)", m.group(1))]
        out.append((m.start(), m.end(), nums))
    return out


def check(text: str, claims: dict[int, ClaimRef], headings: list[str]) -> Report:
    words = _MARKER_GROUP.sub("", text).split()
    report = Report(word_count=sum(1 for w in words if any(ch.isalnum() for ch in w)))
    seen: set[int] = set()
    section_at = _sections(text, headings)
    for start, _end, nums in markers(text):
        for n in nums:
            ref = claims.get(n)
            if ref is None:
                report.problems.append({"kind": "unknown_claim", "marker": f"C{n}", "at": start})
                continue
            if n not in seen:
                seen.add(n)
                report.citations.append({"marker": f"C{n}", "number": n, "claim_id": ref.claim_id})
            section = section_at(start)
            if section is not None and ref.sections and section not in ref.sections:
                report.problems.append({"kind": "outside_section", "marker": f"C{n}", "at": start})
    report.problems += _uncited_numbers(text, claims)
    return report


def _sections(text: str, headings: list[str]) -> Callable[[int], int | None]:
    """Map a text offset to the plan section whose heading precedes it, when the generated
    headings match the plan's (formats without headings return None)."""
    wanted = {_norm(h): i for i, h in enumerate(headings)}
    found = [(m.start(), wanted.get(_norm(m.group(1)))) for m in _HEADING.finditer(text)]

    def at(offset: int) -> int | None:
        current: int | None = None
        for pos, index in found:
            if pos > offset:
                break
            current = index
        return current

    return at


def _norm(heading: str) -> str:
    """Compare headings without case, punctuation or leading numbering ("1. Results")."""
    text = re.sub(r"^\s*(?:part|section|slide)?\s*\d+[.):]?\s*", "", heading.lower())
    return re.sub(r"[^\w]+", " ", text).strip()


def _uncited_numbers(text: str, claims: dict[int, ClaimRef]) -> list[dict[str, object]]:
    """Numbers in a sentence that none of that sentence's cited claims contains."""
    problems: list[dict[str, object]] = []
    pos = 0
    for part in _SENTENCE_END.split(text):
        start = text.find(part, pos)
        pos = start + len(part)
        if _HEADING.match(part.strip()) or not part.strip():
            continue
        cited = {n for _s, _e, nums in markers(part) for n in nums}
        allowed = set().union(*(claims[n].values for n in cited if n in claims))
        bare = _LIST_MARKER.sub("", _MARKER_GROUP.sub("", part))
        for num in numbers.extract(bare):
            if num.value not in allowed:
                problems.append(
                    {"kind": "number_not_in_cited_claims", "text": num.text, "at": start}
                )
    return problems
