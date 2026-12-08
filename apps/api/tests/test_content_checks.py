"""Deterministic checks for content projects: plan validation and generated-text citations."""

from decimal import Decimal

import pytest

from creatoros.content import citations, formats, planning

pytestmark = pytest.mark.no_db


def ref(n: int, *values: int, sections: tuple[int, ...] = (0,)) -> citations.ClaimRef:
    return citations.ClaimRef(
        n, f"claim-{n}", frozenset(Decimal(v) for v in values), frozenset(sections)
    )


CLAIMS = {
    1: ref(1, sections=(0,)),
    2: ref(2, 12, 18, 2010, 2020, sections=(1,)),
    3: ref(3, sections=(1,)),
}
HEADINGS = ["Why trees matter", "What changed"]


def test_markers_single_and_grouped() -> None:
    text = "Trees cool streets [C1]. Cover rose [C2, C3]; costs fell [C2;C3]."
    assert [nums for _s, _e, nums in citations.markers(text)] == [[1], [2, 3], [2, 3]]


def test_citations_are_listed_once_in_order_of_first_use() -> None:
    report = citations.check("A [C2]. B [C1]. C [C2].", CLAIMS, [])
    assert [c["marker"] for c in report.citations] == ["C2", "C1"]
    assert report.problems == []


def test_unknown_markers_are_problems() -> None:
    report = citations.check("Trees cool streets [C9].", CLAIMS, [])
    assert [p["kind"] for p in report.problems] == ["unknown_claim"]


def test_claims_cited_outside_their_planned_section() -> None:
    text = "## Why trees matter\nCover rose sharply [C2].\n\n## 2. What changed\nIt rose [C2]."
    report = citations.check(text, CLAIMS, HEADINGS)
    assert [(p["kind"], p["marker"]) for p in report.problems] == [("outside_section", "C2")]


def test_numbers_must_come_from_the_sentence_s_cited_claims() -> None:
    text = (
        "Canopy cover rose from 12% to 18% between 2010 and 2020 [C2]. "
        "It now covers 25% of the city [C2]. "
        "Experts expect 30% by 2030."
    )
    report = citations.check(text, CLAIMS, [])
    assert [(p["kind"], p["text"]) for p in report.problems] == [
        ("number_not_in_cited_claims", "25%"),
        ("number_not_in_cited_claims", "30%"),
        ("number_not_in_cited_claims", "2030"),
    ]


def test_list_numbering_and_headings_are_not_quantities() -> None:
    text = "## Slide 3: What changed\n1. Cover rose [C3].\n2) Shade spread [C3]."
    assert citations.check(text, CLAIMS, HEADINGS).problems == []


def test_word_count_ignores_markers() -> None:
    assert citations.check("Trees cool streets [C1, C3].", CLAIMS, []).word_count == 3


def test_plan_validation_keeps_known_claims_and_reports_the_rest() -> None:
    draft = [
        planning.PlannedSection(heading="  Intro  ", purpose="Set up.", claims=[1, 1, 7]),
        planning.PlannedSection(heading="Ghost", purpose="Nothing.", claims=[8]),
        planning.PlannedSection(heading="Change", purpose="Show it.", claims=[2, 3]),
    ]
    result = planning.validate(draft, {1, 2, 3})
    assert result.outline == [
        {"heading": "Intro", "purpose": "Set up.", "claims": [1]},
        {"heading": "Change", "purpose": "Show it.", "claims": [2, 3]},
    ]
    assert result.problems == [
        "Removed unknown claim numbers from “Intro”: C7",
        "Removed unknown claim numbers from “Ghost”: C8",
        "Dropped section “Ghost”: it had no valid claims.",
    ]


def test_every_format_has_a_spec() -> None:
    from creatoros.models.content import FORMATS

    assert set(formats.SPECS) == set(FORMATS)
    assert all(lo < hi for lo, hi in (f.words for f in formats.SPECS.values()))
