"""Deterministic number and unit extraction, used to check model-written claims.

Every number a claim states must appear in its supporting quote with the same value (after
scale words such as "million"), and with the same unit whenever the claim gives one. Values
stored on a claim come from the quote, never from the model.

Scope: digits with optional thousands separators, decimals, signs, currency symbols, scale
words and glued abbreviations ("36M", "40K"), ranges ("10-20%") and a fixed table of units.
Number words ("three") are read only on the quote side, so a claim may write "3" for a quote's
"three"; claim prose such as "one of the" is not treated as a number.
"""

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

_UNITS: dict[str, str] = {}


def _unit(canonical: str, *spellings: str) -> None:
    for s in (canonical, *spellings):
        _UNITS[s.lower()] = canonical


_unit("%", "percent", "per cent", "percentage", "pct")
_unit("pp", "percentage points", "percentage point", "p.p.")
_unit("‰", "per mille")
_unit("x", "×", "fold", "times")
_unit("USD", "dollars", "us dollars")
_unit("EUR", "euros")
_unit("INR", "rupees")
_unit("°C", "° c", "degrees celsius", "degrees c")
_unit("°F", "° f", "degrees fahrenheit", "degrees f")
_unit("ppm", "parts per million")
_unit("ms", "milliseconds", "millisecond")
_unit("s", "sec", "seconds", "second")
_unit("min", "minutes", "minute")
_unit("h", "hr", "hrs", "hours", "hour")
_unit("days", "day")
_unit("weeks", "week")
_unit("months", "month")
_unit("years", "year", "yr", "yrs")
_unit("nm", "nanometres", "nanometers")
_unit("mm", "millimetres", "millimeters")
_unit("cm", "centimetres", "centimeters")
_unit("m", "metres", "meters", "metre", "meter")
_unit("km", "kilometres", "kilometers")
_unit("mg", "milligrams")
_unit("g", "grams", "gram")
_unit("kg", "kilograms", "kilogram")
_unit("t", "tonnes", "tons")
_unit("Hz", "hertz")
_unit("kHz")
_unit("MHz")
_unit("GHz")
_unit("W", "watts")
_unit("kW")
_unit("MW")
_unit("kWh")
_unit("KB")
_unit("MB")
_unit("GB")
_unit("TB")

_SCALES = {
    "thousand": Decimal(10) ** 3,
    "million": Decimal(10) ** 6,
    "mn": Decimal(10) ** 6,
    "billion": Decimal(10) ** 9,
    "bn": Decimal(10) ** 9,
    "trillion": Decimal(10) ** 12,
}
# Glued to the number only ("36M", "40K"), so "5 m" stays five metres.
_ABBREVIATIONS = {
    "k": Decimal(10) ** 3,
    "K": Decimal(10) ** 3,
    "M": Decimal(10) ** 6,
    "B": Decimal(10) ** 9,
}
_CURRENCY = {"us$": "USD", "$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "₹": "INR"}
_WORDS = {
    w: Decimal(i)
    for i, w in enumerate(
        [
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
        ]
    )
} | {
    "twenty": Decimal(20),
    "thirty": Decimal(30),
    "forty": Decimal(40),
    "fifty": Decimal(50),
    "hundred": Decimal(100),
}


def _alternation(words: list[str]) -> str:
    return "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))


_UNIT_RE = _alternation(list(_UNITS))
# The unit (or scale word) must end at a non-word character, so "5 sites" is not "5 s".
_TAIL = (
    rf"(?:[\s ]?(?P<scale>{_alternation(list(_SCALES))})(?![\w]))?"
    rf"(?:[\s -]?(?P<unit>{_UNIT_RE})(?![\w]))?"
)
_DIGITS = re.compile(
    rf"(?<![\w.,])(?P<cur>{_alternation(list(_CURRENCY))})?(?P<sign>[-−])?"
    rf"(?P<num>\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)"
    rf"(?:(?P<abbr>(?-i:[KMB]|k))(?![\w]))?{_TAIL}",
    re.IGNORECASE,
)
_WORD_NUMBERS = re.compile(rf"\b(?P<word>{_alternation(list(_WORDS))})\b{_TAIL}", re.IGNORECASE)
_RANGE = re.compile(r"^\s*(?:-|–|—|to|and)\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class Number:
    text: str  # as written, e.g. "1.2 million", "28.4%"
    value: Decimal  # scale applied
    unit: str | None  # canonical unit, None if none was written
    start: int
    end: int

    def as_json(self) -> dict[str, str | None]:
        return {"text": self.text, "value": format(self.value.normalize(), "f"), "unit": self.unit}


def _unit_of(raw: str | None) -> str | None:
    return _UNITS.get(" ".join(raw.lower().split())) if raw else None


def extract(text: str, *, words: bool = False) -> list[Number]:
    """Numbers in `text` in order. `words` also reads number words (quote side only)."""
    found: list[Number] = []
    for m in _DIGITS.finditer(text):
        end = m.end()
        bare = not m.group("unit") and not m.group("scale") and not m.group("abbr")
        if bare and end < len(text) and text[end].isalpha():
            continue  # an identifier such as "3D" or "2nd", not a quantity
        try:
            value = Decimal(m.group("num").replace(",", ""))
        except InvalidOperation:
            continue
        if m.group("sign"):
            value = -value
        if m.group("abbr"):
            value *= _ABBREVIATIONS[m.group("abbr")]
        if m.group("scale"):
            value *= _SCALES[m.group("scale").lower()]
        cur = m.group("cur")
        unit = _CURRENCY[cur.lower()] if cur else _unit_of(m.group("unit"))
        found.append(Number(m.group(0), value, unit, m.start(), end))
    if words:
        for m in _WORD_NUMBERS.finditer(text):
            value = _WORDS[m.group("word").lower()]
            if m.group("scale"):
                value *= _SCALES[m.group("scale").lower()]
            found.append(Number(m.group(0), value, _unit_of(m.group("unit")), m.start(), m.end()))
        found.sort(key=lambda n: n.start)
    return _spread_range_units(text, found)


def _spread_range_units(text: str, numbers: list[Number]) -> list[Number]:
    """In "10-20%" or "between 3 and 5 years" the unit written last applies to both ends."""
    out = list(numbers)
    for i in range(len(out) - 1, 0, -1):
        left, right = out[i - 1], out[i]
        if (
            left.unit is None
            and right.unit is not None
            and _RANGE.match(text[left.end : right.start])
        ):
            out[i - 1] = Number(left.text, left.value, right.unit, left.start, left.end)
    return out


def is_scale(word: str) -> bool:
    """A scale word or abbreviation ("million", "bn", "M") rather than a unit."""
    w = word.strip()
    return w.lower() in _SCALES or w in _ABBREVIATIONS


def parse_unit(raw: str | None) -> str | None:
    """A model-supplied unit in canonical form, or None if it is not a known unit."""
    return _unit_of(raw.strip()) if raw and raw.strip() else None


def find_match(number: Number, candidates: list[Number]) -> Number | None:
    """The first candidate with the same value and a compatible unit.

    A unit on the claim side must equal the candidate's unit. A claim number without a unit
    matches any unit (it can only drop information, not invent it).
    """
    for c in candidates:
        if c.value == number.value and (number.unit is None or number.unit == c.unit):
            return c
    return None
