"""Locate a model-supplied quote in a passage, verbatim apart from spacing.

Normalisation is deliberately small: whitespace is ignored entirely (PDF text spaces
punctuation unreliably, e.g. "models,(described" or "41.0 ,"), typographic look-alikes that
models routinely retype (curly quotes, dashes, the minus sign, ligatures, soft hyphens) map to
their plain forms, and the quote's first letter may differ in case (quoting from mid-sentence).
Every other character must match exactly. The match is mapped back to character offsets in
the original text, so the stored span is always `text[start:end]` of the real source.
"""

from dataclasses import dataclass

_TRANSLATE = {
    "‘": "'",
    "’": "'",
    "‚": "'",
    "‛": "'",
    "“": '"',
    "”": '"',
    "„": '"',
    "‐": "-",
    "‑": "-",
    "‒": "-",
    "–": "-",
    "—": "-",
    "−": "-",
    "ﬀ": "ff",
    "ﬁ": "fi",
    "ﬂ": "fl",
    "ﬃ": "ffi",
    "ﬄ": "ffl",
    "­": "",  # soft hyphen
}
_WRAPPERS = "\"' "
_ELISIONS = ("...", "…", "[...]")
MIN_QUOTE_CHARS = 12
MIN_QUOTE_WORDS = 3


@dataclass(frozen=True)
class Normalised:
    text: str
    origin: list[int]  # origin[i] = index in the source text of normalised char i


def normalise(text: str) -> Normalised:
    out: list[str] = []
    origin: list[int] = []
    for i, ch in enumerate(text):
        if ch.isspace():
            if out and out[-1] != " ":
                out.append(" ")
                origin.append(i)
            continue
        for rep in _TRANSLATE.get(ch, ch):
            out.append(rep)
            origin.append(i)
    if out and out[-1] == " ":
        out.pop()
        origin.pop()
    return Normalised("".join(out), origin)


class QuoteProblem(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def locate(quote: str, text: str) -> tuple[int, int]:
    """(start, end) of the quote in `text`, or QuoteProblem with a rejection code."""
    spaced = normalise(quote).text.strip(_WRAPPERS)
    if any(mark in spaced for mark in _ELISIONS):
        raise QuoteProblem("quote_elided")
    if len(spaced) < MIN_QUOTE_CHARS or len(spaced.split()) < MIN_QUOTE_WORDS:
        raise QuoteProblem("quote_too_short")
    q = _compact(normalise(quote)).text.strip(_WRAPPERS)
    hay = _compact(normalise(text))
    # A trailing full stop is the one edit models make constantly (adding or dropping it at
    # a sentence boundary); try without it before giving up.
    for body in (q, q.rstrip(".")):
        for candidate in (body, body[:1].swapcase() + body[1:]):
            pos = hay.text.find(candidate) if candidate else -1
            if pos >= 0:
                return hay.origin[pos], hay.origin[pos + len(candidate) - 1] + 1
    raise QuoteProblem("quote_not_found")


def _compact(n: Normalised) -> Normalised:
    """Drop the (already collapsed) spaces, keeping each character's source offset."""
    keep = [i for i, ch in enumerate(n.text) if ch != " "]
    return Normalised("".join(n.text[i] for i in keep), [n.origin[i] for i in keep])
