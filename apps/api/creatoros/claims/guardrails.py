"""Accept or reject one candidate claim against the passage it cites. Code decides, not the
model: the quote must be in the passage verbatim, and every number the claim states must be
in that quote with the same value and unit."""

from dataclasses import dataclass, field

from creatoros.claims import numbers as num
from creatoros.claims import quotes

# Rejection codes are stored on the claim and explained in the UI.
REASONS = {
    "unknown_passage": "The model cited a passage it was not given.",
    "quote_not_found": "The quote is not in the passage word for word.",
    "quote_elided": "The quote leaves words out (…), so it is not verbatim.",
    "quote_too_short": "The quote is too short to support a claim.",
    "number_not_in_quote": "The claim states a number that its quote does not contain.",
    "unit_mismatch": "The claim's unit differs from the unit in its quote.",
    "statistic_without_number": "A statistic must quote the number it reports.",
    "empty_statement": "The claim has no statement.",
}


@dataclass
class Verdict:
    reason: str | None = None
    start: int | None = None  # absolute offsets into the document text
    end: int | None = None
    numbers: list[num.Number] = field(default_factory=list)  # from the quote
    value: str | None = None  # from the quote, not the model
    unit: str | None = None

    @property
    def accepted(self) -> bool:
        return self.reason is None


def check(
    *,
    statement: str,
    claim_type: str,
    quote: str,
    value: str | None,
    unit: str | None,
    passage: str,
    passage_start: int,
) -> Verdict:
    if not statement.strip():
        return Verdict("empty_statement")
    try:
        start, end = quotes.locate(quote, passage)
    except quotes.QuoteProblem as exc:
        return Verdict(exc.code)
    span = passage[start:end]
    in_quote = num.extract(span, words=True)
    verdict = Verdict(start=passage_start + start, end=passage_start + end, numbers=in_quote)

    # Models often split "4.5 million" into value "4.5" and unit "million": read them together.
    value_text = " ".join(p for p in (value, unit) if p and p.strip())
    stated = num.extract(statement) + (num.extract(value_text) if value else [])
    for n in stated:
        if num.find_match(n, in_quote) is None:
            same_value = any(q.value == n.value for q in in_quote)
            verdict.reason = "unit_mismatch" if same_value else "number_not_in_quote"
            return verdict

    model_unit = num.parse_unit(unit)
    if claim_type == "statistic":
        if not in_quote:
            verdict.reason = "statistic_without_number"
            return verdict
        # The reported quantity: the model's value if it names one, else the quote's first.
        target = next((num.find_match(n, in_quote) for n in num.extract(value_text)), None)
        chosen = target or in_quote[0]
        if model_unit is not None and chosen.unit is not None and model_unit != chosen.unit:
            verdict.reason = "unit_mismatch"
            return verdict
        verdict.value = format(chosen.value.normalize(), "f")
        verdict.unit = chosen.unit or _unit_written_in(unit, span)
    return verdict


def _unit_written_in(unit: str | None, span: str) -> str | None:
    """A unit outside the fixed table (e.g. "BLEU") is kept only if the quote contains it.
    Scale words ("million", "36M") are never units: they are already in the value."""
    if unit and num.is_scale(unit):
        return None
    if unit and unit.strip() and unit.strip().lower() in span.lower():
        return unit.strip()[:32]
    return None
