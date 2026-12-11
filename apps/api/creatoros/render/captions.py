"""Burned-in captions as an ASS subtitle file: short cards of words, the spoken word
highlighted as it is said, kept inside the platform safe zone. Pure functions."""

from collections.abc import Sequence
from dataclasses import dataclass

WIDTH, HEIGHT = 1080, 1920
# Safe zone for vertical video: platform buttons sit on the right and the caption/description
# overlay along the bottom, so captions stay clear of the bottom ~28 % and the side edges.
SIDE_MARGIN = 90
BOTTOM_MARGIN = 540
CENTER_MARGIN = 860  # baseline for "center" captions (roughly the middle of the frame)
FONT = "DejaVu Sans"
FONT_SIZE = 76
CARD_MAX_CHARS = 28
CARD_MAX_SECONDS = 2.6
CARD_GAP_SECONDS = 0.6  # a pause this long starts a new card

WHITE = "&H00FFFFFF"
HIGHLIGHT = "&H0000E5FF"  # ASS colours are &HAABBGGRR: this is a warm yellow
OUTLINE = "&H00000000"


@dataclass(frozen=True)
class Word:
    text: str
    start: float  # seconds from the start of the clip
    end: float


def clip_words(words: Sequence[dict[str, object]], start: float, end: float) -> list[Word]:
    """Transcript words (absolute times) inside [start, end], re-timed from the clip start."""
    out: list[Word] = []
    for w in words:
        s, e = float(w["s"]), float(w["e"])  # type: ignore[arg-type]
        if e <= start or s >= end:
            continue
        text = clean(str(w["w"]))
        if text:
            out.append(Word(text, round(max(0.0, s - start), 3), round(min(end, e) - start, 3)))
    return out


def clean(text: str) -> str:
    """Text safe inside an ASS event: no override blocks or escape sequences."""
    return " ".join(text.replace("{", "(").replace("}", ")").replace("\\", "/").split())


def cards(words: Sequence[Word]) -> list[list[Word]]:
    """Group words into short cards that read at a glance."""
    out: list[list[Word]] = []
    current: list[Word] = []
    for w in words:
        if current:
            chars = sum(len(x.text) + 1 for x in current) + len(w.text)
            if (
                chars > CARD_MAX_CHARS
                or w.end - current[0].start > CARD_MAX_SECONDS
                or w.start - current[-1].end >= CARD_GAP_SECONDS
            ):
                out.append(current)
                current = []
        current.append(w)
    if current:
        out.append(current)
    return out


def stamp(seconds: float) -> str:
    cs = max(0, round(seconds * 100))
    h, cs = divmod(cs, 360_000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def document(words: Sequence[Word], *, position: str = "lower") -> str:
    """The whole ASS file. One event per word: its card, with that word highlighted, from
    the word's start until the next word starts (or the card ends)."""
    margin_v = BOTTOM_MARGIN if position == "lower" else CENTER_MARGIN
    head = "\n".join(
        [
            "[Script Info]",
            "ScriptType: v4.00+",
            f"PlayResX: {WIDTH}",
            f"PlayResY: {HEIGHT}",
            "WrapStyle: 0",
            "ScaledBorderAndShadow: yes",
            "",
            "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
            "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
            "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
            f"Style: Caption,{FONT},{FONT_SIZE},{WHITE},{WHITE},{OUTLINE},&H80000000,"
            f"-1,0,0,0,100,100,0,0,1,6,2,2,{SIDE_MARGIN},{SIDE_MARGIN},{margin_v},1",
            "",
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        ]
    )
    events = []
    for card in cards(words):
        card_end = card[-1].end
        for i, w in enumerate(card):
            until = card[i + 1].start if i + 1 < len(card) else card_end
            if until <= w.start:
                until = w.start + 0.05
            text = " ".join(
                f"{{\\c{HIGHLIGHT}}}{x.text}{{\\c{WHITE}}}" if j == i else x.text
                for j, x in enumerate(card)
            )
            events.append(f"Dialogue: 0,{stamp(w.start)},{stamp(until)},Caption,,0,0,0,,{text}")
    return head + "\n" + "\n".join(events) + "\n"
