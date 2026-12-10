"""Verification building blocks without a model: sentences, code checks, reading verdicts."""

from types import SimpleNamespace
from typing import Any

import pytest

from creatoros.verification import checks, judge, sentences
from creatoros.verification.evidence import SentenceEvidence

BODY = """# Cooler streets

## Why trees matter
Street trees lowered surface temperatures by 4.5 °C [C1]. Did that surprise you?

- Canopy cover rose to 18% [C2, C3].
[Music]
Host:
"""


def test_sentences_keep_offsets_markers_and_skip_headings_and_cues() -> None:
    found = sentences.split(BODY)
    assert [s.text for s in found] == [
        "Street trees lowered surface temperatures by 4.5 °C [C1].",
        "Did that surprise you?",
        "- Canopy cover rose to 18% [C2, C3].",
    ]
    assert all(BODY[s.start : s.end] == s.text for s in found)
    assert [s.cited for s in found] == [(1,), (), (2, 3)]
    assert found[0].plain == "Street trees lowered surface temperatures by 4.5 °C."
    assert found[2].plain == "Canopy cover rose to 18%."
    assert [s.is_question for s in found] == [False, True, False]
    assert [s.index for s in found] == [0, 1, 2]


def ev(statement: str = "", quote: str = "", context: str = "") -> dict[str, Any]:
    return {"id": "C1", "statement": statement, "quote": quote, "context": context}


def kinds(claim: str, *evidence: dict[str, Any]) -> list[tuple[str, str]]:
    return [(c.kind, c.effect) for c in checks.run(claim, list(evidence))]


def test_a_year_taken_from_a_name_is_caught() -> None:
    # The error the 1c real run produced: "WMT 2014" is a dataset, not when the result was set.
    evidence = ev(
        statement="On the WMT 2014 English-to-French translation task, the Transformer "
        "establishes a new single-model state-of-the-art BLEU score of 41.8.",
        quote="On the WMT 2014 English-to-French translation task, our model establishes a new "
        "single-model state-of-the-art BLEU score of 41.8",
    )
    assert kinds("In 2014, it set a new benchmark with a BLEU score of 41.8.", evidence) == [
        ("year_from_a_name", "unsupported")
    ]
    assert kinds("On WMT 2014 English-to-French it scored 41.8 BLEU.", evidence) == []


@pytest.mark.parametrize(
    "evidence",
    [
        "Street trees lowered temperatures during the 2019 heatwave.",
        "In 2019, street trees lowered temperatures.",
        "Measured in summer (2019), street trees lowered temperatures.",
        "Between 2015 and 2019 street trees lowered temperatures.",
    ],
)
def test_years_used_as_dates_in_the_evidence_are_fine(evidence: str) -> None:
    assert kinds("In 2019 street trees lowered temperatures.", ev(quote=evidence)) == []


def test_numbers_must_be_in_the_evidence_with_the_same_unit() -> None:
    evidence = ev(quote="Street trees lowered surface temperatures by 4.5 °C.")
    assert kinds("Trees cooled streets by 4.5 °C.", evidence) == []
    assert kinds("Trees cooled streets by 4.5%.", evidence) == [("unit_mismatch", "unsupported")]
    assert kinds("Trees cooled streets by 6 °C.", evidence) == [
        ("number_not_in_evidence", "unsupported")
    ]
    assert kinds("It happened in 2031.", evidence) == [("number_not_in_evidence", "unsupported")]
    # The number may be in the claim statement or the passage context, not only the quote.
    assert kinds("The cost was $1.2 million.", ev(context="The programme cost $1.2 million.")) == []


def test_widened_scope_and_dropped_hedges_cap_at_partial() -> None:
    evidence = ev(quote="Street trees may lower temperatures in dense districts.")
    assert kinds("Street trees lower temperatures in all cities.", evidence) == [
        ("scope_broadened", "partially_supported"),
        ("hedge_dropped", "partially_supported"),
    ]
    assert kinds("Street trees may lower temperatures in dense districts.", evidence) == []


def test_code_only_ever_makes_a_verdict_stricter() -> None:
    unsupported = checks.Check("number_not_in_evidence", "", "unsupported")
    partial = checks.Check("scope_broadened", "", "partially_supported")
    info = checks.Check("unknown_citation", "", "none")
    assert checks.apply("supported", [partial]) == "partially_supported"
    assert checks.apply("supported", [partial, unsupported]) == "unsupported"
    assert checks.apply("contradicted", [unsupported, partial]) == "contradicted"
    assert checks.apply("unsupported", [partial, info]) == "unsupported"
    assert checks.apply("supported", [info]) == "supported"
    assert checks.apply(None, []) == "unable_to_verify"


def test_reading_the_judges_answer() -> None:
    s1, s2 = sentences.split("Trees cooled streets by 4.5 °C [C1]. Some cite [C9] this.")
    item1 = SentenceEvidence(s1, [{**ev(quote="Trees cooled streets by 4.5 °C."), "id": "C1"}])
    item2 = SentenceEvidence(s2, [], unknown=[9])
    parsed = judge.Judgement(
        claims=[
            judge.JudgedClaim(
                sentence="S1",
                claim="Trees cooled streets by 6 °C",
                verdict="supported",
                rationale="C1 says so.",
                evidence=["[C1]", "C7"],
            ),
            judge.JudgedClaim(
                sentence="S 7", claim="Invented", verdict="supported", rationale="", evidence=[]
            ),
            judge.JudgedClaim(
                sentence="s2", claim="  ", verdict="supported", rationale="", evidence=[]
            ),
        ]
    )
    out = judge._collect([item1, item2], parsed)
    assert out[1] == []  # an empty claim is dropped; S7 isn't in the batch
    [c] = out[0]
    assert c["evidence_ids"] == ["C1"]  # C7 was not this sentence's evidence
    assert (c["judge_verdict"], c["verdict"]) == ("supported", "unsupported")
    assert c["checks"][0]["kind"] == "number_not_in_evidence"


def test_batches_respect_size_limits() -> None:
    found = sentences.split(" ".join(f"Sentence number {i} is here [C1]." for i in range(14)))
    big = {"id": "C1", "context": "x" * 4000}
    items = [SentenceEvidence(s, [big]) for s in found]
    groups = judge.batches(items)
    assert [len(g) for g in groups] == [2] * 7  # two 4,000-character contexts per 9,000 chars
    small = [SentenceEvidence(s, [{"id": "C1", "context": "x"}]) for s in found]
    assert [len(g) for g in judge.batches(small)] == [6, 6, 2]


def test_scope_words_with_the_same_meaning_back_each_other() -> None:
    # From the real run: "every prior model" backed by "all previously published models".
    evidence = ev(quote="the base model surpasses all previously published models and ensembles")
    assert kinds("The base model surpassed every prior model and ensemble.", evidence) == []
    assert kinds("The base model works worldwide.", evidence) == [
        ("scope_broadened", "partially_supported")
    ]


def test_the_sentence_as_written_is_checked_too() -> None:
    # The 1d real run: the judge's atomic claim dropped "In 2014," so only the sentence shows it.
    [s] = sentences.split("In 2014, it set a new benchmark: a BLEU score of 41.8 [C4].")
    evidence = {
        "id": "C4",
        "statement": "On the WMT 2014 English-to-French translation task, the Transformer "
        "establishes a new single-model state-of-the-art BLEU score of 41.8.",
        "quote": "On the WMT 2014 English-to-French translation task, our model establishes",
        "context": "",
    }
    item = SentenceEvidence(s, [evidence])
    claim = judge.assess(
        item,
        judge.JudgedClaim(
            sentence="S1",
            claim="On WMT English-to-French it scored 41.8 BLEU.",
            verdict="supported",
            rationale="C4.",
            evidence=["C4"],
        ),
    )
    assert claim["verdict"] == "supported" and claim["checks"] == []
    [flag] = judge.sentence_checks(item, [claim])
    assert flag["kind"] == "year_from_a_name" and flag["effect"] == "unsupported"
    # A problem the claim already shows is not repeated on the sentence.
    bad = {**claim, "checks": [flag]}
    assert judge.sentence_checks(item, [bad]) == []


def test_applying_changes_rewrites_and_removes_cleanly() -> None:
    from creatoros.verification import correction

    body = "A first [C1]. A second [C2]. A third.\n\n- One item [C3].\n- Two item.\nLast line here."
    found = sentences.split(body)
    span = {s.text: (s.start, s.end) for s in found}
    out = correction.apply(
        body,
        [
            (*span["A second [C2]."], ""),  # mid-line: the following space goes too
            (*span["- One item [C3]."], ""),  # a whole bullet line goes
            (*span["A third."], "A third, rewritten [C1]."),
            (*span["Last line here."], ""),
        ],
    )
    assert out == "A first [C1]. A third, rewritten [C1].\n\n- Two item."


def test_what_needs_correcting() -> None:
    from creatoros.verification import correction

    ok = {"text": "x", "verdict": "partially_supported", "rationale": "", "checks": []}
    bad = {"text": "y", "verdict": "unsupported", "rationale": "r", "checks": []}
    flag = {"kind": "year_from_a_name", "detail": "d", "effect": "unsupported"}
    assert not correction.needs_correction([ok], [])
    assert correction.needs_correction([ok, bad], [])
    assert correction.needs_correction([ok], [flag])
    problems = correction.problems_of([ok, bad], [flag])
    assert [p["text"] for p in problems] == ["y", "(the sentence as written)"]
    body = "Para one.\n\nPara two has a sentence. And another.\n\nPara three."
    start = body.index("And another")
    assert correction.paragraph_around(body, start, start + 12) == (
        "Para two has a sentence. And another."
    )


def test_corrections_may_use_the_claims_their_paragraph_cites() -> None:
    from creatoros.verification import correction

    class Claims:
        def claim_item(self, n: int) -> dict[str, object] | None:
            return {"id": f"C{n}", "kind": "claim", "claim_number": n} if n != 9 else None

    own = [{"id": "P1", "kind": "passage", "claim_number": None}]
    items = correction.with_paragraph_claims(
        own,
        "One [C3]. Two [C4, C3]. Three [C9].",
        Claims(),  # type: ignore[arg-type]
    )
    assert [i["id"] for i in items] == ["P1", "C3", "C4"]  # C9 is not a project claim


def test_consistency_compares_values_per_cited_claim() -> None:
    from types import SimpleNamespace

    from creatoros.verification import consistency

    claims: Any = {
        1: SimpleNamespace(
            id="00000000-0000-0000-0000-000000000001",
            statement="The base model scored 27.3 BLEU and the big model 28.4 BLEU.",
            quote="27.3 … 28.4",
        ),
        2: SimpleNamespace(
            id="00000000-0000-0000-0000-000000000002",
            statement="Training took 3.5 days.",
            quote="3.5 days",
        ),
    }
    a = consistency.Draft(
        "a", "article", "Article", 1, "It scored 27.3 [C1]. It took 3.5 days [C2]."
    )
    b = consistency.Draft("b", "linkedin_post", "Post", 1, "It scored 28.4 [C1] in 3.5 days [C2].")
    c = consistency.Draft("c", "youtube_script", "Script", 1, "It took 4 days [C1, C2].")
    groups = consistency.check([a, b, c], claims)
    found = {(g["claim_number"], g["kind"], g["status"]): g for g in groups}
    # 27.3 vs 28.4: both are in the source; differs, not a conflict. 3.5 days is in C2 only,
    # so it doesn't count towards C1; the invented 4 days counts towards both claims.
    assert set(found) == {(1, "number", "differs"), (2, "days", "conflict")}
    assert [d["content_id"] for d in found[(2, "days", "conflict")]["drafts"]] == ["a", "b", "c"]


def test_export_keeps_formatting_and_lists() -> None:
    from creatoros.content import export

    body = "# Title\n\n- **Bold** point [C2].\n- Second [C2, C5].\n\nPara *one*\ncontinues."
    claims: Any = {n: SimpleNamespace(document_id="d", page=n, quote=f"quote {n}") for n in (2, 5)}
    text, refs = export.renumber(body, claims, {"d": "Paper"}, references=True)
    assert text == "# Title\n\n- **Bold** point [1].\n- Second [1, 2].\n\nPara *one*\ncontinues."
    assert [r.text() for r in refs] == ["Paper, p. 2. “quote 2”", "Paper, p. 5. “quote 5”"]
    assert export.plain(text, refs).splitlines()[:4] == [
        "TITLE",
        "",
        "- Bold point [1].",
        "- Second [1, 2].",
    ]
