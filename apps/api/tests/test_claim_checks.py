"""The deterministic half of claim extraction: quote location, numbers, guardrails, dedup."""

import uuid
from decimal import Decimal

import pytest

from creatoros.claims import dedup, guardrails, numbers, quotes

pytestmark = pytest.mark.no_db

PASSAGE = (
    "Street trees lowered\nsurface temperatures by 4.5 °C during the 2019 heatwave.  "
    "In dense districts, canopy cover rose from 12% to 18% between 2010 and 2020. "
    "The city’s “green corridor” programme cost $1.2 million."
)


# --- quotes ---


def test_quote_matches_across_whitespace_and_typography() -> None:
    quote = 'The city\'s "green corridor" programme cost $1.2 million.'
    start, end = quotes.locate(quote, PASSAGE)
    assert PASSAGE[start:end] == "The city’s “green corridor” programme cost $1.2 million."
    start, end = quotes.locate("Street trees lowered surface temperatures", PASSAGE)
    assert PASSAGE[start:end] == "Street trees lowered\nsurface temperatures"


def test_quote_tolerates_only_a_trailing_full_stop() -> None:
    start, end = quotes.locate("canopy cover rose from 12% to 18% between 2010 and 2020.", PASSAGE)
    assert PASSAGE[start:end].endswith("2020.")
    start, end = quotes.locate("during the 2019 heatwave", PASSAGE)
    assert PASSAGE[start:end] == "during the 2019 heatwave"


@pytest.mark.parametrize(
    ("quote", "code"),
    [
        ("canopy cover rose from 12% to 19%", "quote_not_found"),  # one digit changed
        ("Street Trees lowered surface temperatures", "quote_not_found"),  # case matters
        ("canopy cover rose ... to 18%", "quote_elided"),
        ("canopy cover rose … to 18%", "quote_elided"),
        ("cost $1.2", "quote_too_short"),
    ],
)
def test_quote_rejections(quote: str, code: str) -> None:
    with pytest.raises(quotes.QuoteProblem) as exc:
        quotes.locate(quote, PASSAGE)
    assert exc.value.code == code


def test_ligatures_and_soft_hyphens_map_back_to_source_offsets() -> None:
    text = "The ﬁrst e­ffect was signiﬁcant."
    start, end = quotes.locate("The first effect was significant", text)
    assert text[start:end] == "The ﬁrst e­ffect was signiﬁcant"


# --- numbers ---


def values(text: str, **kw: bool) -> list[tuple[Decimal, str | None]]:
    return [(n.value, n.unit) for n in numbers.extract(text, **kw)]


def test_numbers_with_units_scales_and_currency() -> None:
    assert values("rose from 12% to 18 percent") == [(12, "%"), (18, "%")]
    assert values("cost $1.2 million and €300") == [(1_200_000, "USD"), (300, "EUR")]
    assert values("1,250 participants over 3 years") == [(1250, None), (3, "years")]
    assert values("a 5-year study at -4.5 °C") == [(5, "years"), (Decimal("-4.5"), "°C")]
    assert values("a 3.2-fold increase") == [(Decimal("3.2"), "x")]


def test_ranges_share_the_unit_written_last() -> None:
    assert values("between 10–20% of homes") == [(10, "%"), (20, "%")]
    assert values("for 3 to 5 years") == [(3, "years"), (5, "years")]


def test_identifiers_are_not_quantities() -> None:
    assert values("3D models and the 2nd trial") == []
    assert values("five sites", words=False) == []
    assert values("in 5 sites") == [(5, None)]  # "s" is seconds only as a whole word


def test_number_words_are_read_on_the_quote_side_only() -> None:
    assert values("three cities") == []
    assert values("three cities", words=True) == [(3, None)]


# --- guardrails ---


def check(
    statement: str, quote: str, claim_type: str = "finding", **kw: str | None
) -> guardrails.Verdict:
    return guardrails.check(
        statement=statement,
        claim_type=claim_type,
        quote=quote,
        value=kw.get("value"),
        unit=kw.get("unit"),
        passage=PASSAGE,
        passage_start=1000,
    )


def test_accepted_claim_gets_absolute_offsets() -> None:
    v = check(
        "Canopy cover in dense districts rose from 12% to 18% between 2010 and 2020.",
        "canopy cover rose from 12% to 18% between 2010 and 2020",
    )
    assert v.accepted
    assert v.start is not None and v.end is not None
    assert PASSAGE[v.start - 1000 : v.end - 1000].startswith("canopy cover rose")


def test_a_number_missing_from_the_quote_rejects_the_claim() -> None:
    v = check("Canopy cover rose to 19%.", "canopy cover rose from 12% to 18%")
    assert v.reason == "number_not_in_quote"


def test_a_changed_unit_rejects_the_claim() -> None:
    v = check("Canopy cover rose by 18 percentage points.", "canopy cover rose from 12% to 18%")
    assert v.reason == "unit_mismatch"


def test_a_claim_may_drop_but_not_invent_a_unit() -> None:
    assert check("Cover reached 18.", "canopy cover rose from 12% to 18%").accepted
    v = check("The programme cost 1.2 million euros.", "programme cost $1.2 million")
    assert v.reason == "unit_mismatch"  # same amount, different currency
    v = check("The programme cost $1.2.", "programme cost $1.2 million")
    assert v.reason == "number_not_in_quote"  # dropping the scale word changes the value


def test_statistic_value_comes_from_the_quote() -> None:
    v = check(
        "The green corridor programme cost $1.2 million.",
        "programme cost $1.2 million",
        "statistic",
        value="$1.2 million",
        unit="dollars",
    )
    assert v.accepted and (v.value, v.unit) == ("1200000", "USD")


def test_statistic_unit_outside_the_table_must_be_in_the_quote() -> None:
    passage = "The model scored 28.4 BLEU on the test set."
    kw = {"statement": "The model scored 28.4 BLEU.", "claim_type": "statistic"}
    v = guardrails.check(
        **kw, quote=passage, value="28.4", unit="BLEU", passage=passage, passage_start=0
    )
    assert (v.value, v.unit) == ("28.4", "BLEU")
    v = guardrails.check(
        **kw, quote=passage, value="28.4", unit="ROUGE", passage=passage, passage_start=0
    )
    assert v.accepted and v.unit is None  # an unverifiable unit is dropped, not stored


def test_statistic_needs_a_number_in_its_quote() -> None:
    v = check("Trees cool cities.", "Street trees lowered surface temperatures", "statistic")
    assert v.reason == "statistic_without_number"


# --- dedup ---


def item(statement: str, span: tuple[int, int] | None = None, *vals: int) -> dedup.Item:
    return dedup.Item(uuid.uuid4(), statement, frozenset(Decimal(v) for v in vals), span)


def test_near_identical_statements_are_duplicates_of_the_first() -> None:
    a = item("Street trees lowered surface temperatures by 4.5 C.", (0, 10), 4)
    b = item("Street trees lowered the surface temperatures by 4.5 C!", (50, 60), 4)
    c = item("Canopy cover rose from 12% to 18%.", (70, 90), 12, 18)
    assert dedup.find_duplicates([a, b, c]) == {b.key: a.key}


def test_different_numbers_are_never_duplicates() -> None:
    a = item("Canopy cover rose to 18% in dense districts.", None, 18)
    b = item("Canopy cover rose to 12% in dense districts.", None, 12)
    assert dedup.find_duplicates([a, b]) == {}


def test_one_sentence_can_hold_two_claims() -> None:
    a = item("Trees lowered surface temperatures.", (0, 50))
    b = item("The 2019 heatwave hit dense districts hardest.", (0, 50))
    assert dedup.find_duplicates([a, b]) == {}


def test_glued_scale_abbreviations() -> None:
    assert values("36M sentences and 40K more") == [(36_000_000, None), (40_000, None)]
    assert values("5m away") == [(5, "m")]  # lower-case m glued is metres, not million


def test_value_and_unit_fields_are_read_together() -> None:
    passage = "We trained on a dataset of about 4.5 million sentence pairs."
    v = guardrails.check(
        statement="The dataset has about 4.5 million sentence pairs.",
        claim_type="statistic",
        quote=passage,
        value="4.5",
        unit="million",
        passage=passage,
        passage_start=0,
    )
    assert v.accepted and v.value == "4500000"


def test_spacing_and_first_letter_case_are_tolerated() -> None:
    text = "For our big models,(described below) step time was 1.0 seconds ."
    start, end = quotes.locate("our big models, (described below) step time was 1.0 seconds.", text)
    assert text[start:end] == "our big models,(described below) step time was 1.0 seconds ."
    start, end = quotes.locate("street trees lowered surface temperatures", PASSAGE)
    assert PASSAGE[start:end] == "Street trees lowered\nsurface temperatures"


def test_a_scale_word_is_never_stored_as_the_unit() -> None:
    passage = "We trained on a dataset of about 4.5 million sentence pairs."
    v = guardrails.check(
        statement="The dataset has about 4.5 million sentence pairs.",
        claim_type="statistic",
        quote=passage,
        value="4.5 million",
        unit="million",
        passage=passage,
        passage_start=0,
    )
    assert (v.value, v.unit) == ("4500000", None)
