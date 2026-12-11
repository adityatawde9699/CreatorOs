"""Transcript logic in code: segmenting words, keeping timing through edits, subtitle export."""

import difflib
import re
from dataclasses import dataclass
from typing import Any

from creatoros.ai.types import TranscribedWord

PAUSE_SECONDS = 0.8  # a silence this long starts a new segment
MAX_SEGMENT_SECONDS = 20.0
MIN_SENTENCE_SECONDS = 2.0  # don't end a segment on a full stop before this much speech
_SENTENCE_END = re.compile(r"[.!?…][\"')\]]*$")
# Titles and abbreviations that end in a full stop without ending the sentence.
_ABBREVIATIONS = {
    "mr.",
    "mrs.",
    "ms.",
    "dr.",
    "prof.",
    "st.",
    "sr.",
    "jr.",
    "vs.",
    "etc.",
    "e.g.",
    "i.e.",
    "mt.",
    "no.",
    "approx.",
    "dept.",
    "inc.",
    "ltd.",
    "co.",
}


def _ends_sentence(word: str) -> bool:
    return bool(_SENTENCE_END.search(word)) and word.lower() not in _ABBREVIATIONS


Word = dict[str, Any]  # {"w", "s", "e", "p", optional "x": edited}


@dataclass(frozen=True)
class Segment:
    start: float
    end: float
    speaker: str | None
    words: list[Word]

    @property
    def text(self) -> str:
        return join(self.words)


def join(words: list[Word]) -> str:
    return " ".join(w["w"] for w in words).strip()


def segment(words: list[TranscribedWord]) -> list[Segment]:
    """Group words into segments at speaker changes, pauses, sentence ends and a length cap."""
    out: list[Segment] = []
    current: list[Word] = []
    speaker: str | None = None

    def close() -> None:
        if current:
            out.append(Segment(current[0]["s"], current[-1]["e"], speaker, list(current)))
            current.clear()

    for word in words:
        if current:
            last = current[-1]
            span = last["e"] - current[0]["s"]
            if (
                word.speaker != speaker
                or word.start - last["e"] >= PAUSE_SECONDS
                or (_ends_sentence(last["w"]) and span >= MIN_SENTENCE_SECONDS)
                or word.end - current[0]["s"] > MAX_SEGMENT_SECONDS
            ):
                close()
        if not current:
            speaker = word.speaker
        current.append({"w": word.text, "s": word.start, "e": word.end, "p": word.confidence})
    close()
    return out


def _norm(token: str) -> str:
    return re.sub(r"[^\w']", "", token.lower())


def realign(old: list[Word], text: str) -> list[Word]:
    """Words for edited `text`, keeping each unchanged word's timing.

    Changed runs share the time span of the words they replace; inserted words sit at the
    boundary where they were inserted. Every word stays in order and inside the segment.
    """
    new_tokens = text.split()
    if not old:
        return [{"w": t, "s": 0.0, "e": 0.0, "p": None, "x": True} for t in new_tokens]
    matcher = difflib.SequenceMatcher(
        a=[_norm(w["w"]) for w in old], b=[_norm(t) for t in new_tokens], autojunk=False
    )
    out: list[Word] = []
    for op, a0, a1, b0, b1 in matcher.get_opcodes():
        if op == "equal":
            for i, j in zip(range(a0, a1), range(b0, b1), strict=True):
                kept = dict(old[i])
                if kept["w"] != new_tokens[j]:  # punctuation or case changed
                    kept["w"], kept["x"] = new_tokens[j], True
                out.append(kept)
        elif op in ("replace", "insert"):
            if op == "replace":
                start, end = old[a0]["s"], old[a1 - 1]["e"]
            else:  # between old[a0 - 1] and old[a0]
                start = old[a0 - 1]["e"] if a0 > 0 else old[0]["s"]
                end = old[a0]["s"] if a0 < len(old) else old[-1]["e"]
                end = max(start, end)
            count = b1 - b0
            step = (end - start) / count
            for k, j in enumerate(range(b0, b1)):
                s = round(start + k * step, 3)
                e = round(start + (k + 1) * step, 3)
                out.append({"w": new_tokens[j], "s": s, "e": e, "p": None, "x": True})
        # "delete": the old words are dropped
    return out


def _stamp(seconds: float, sep: str) -> str:
    ms = round(seconds * 1000)
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def srt(segments: list[tuple[float, float, str | None, str]]) -> str:
    blocks = []
    for n, (start, end, speaker, text) in enumerate(segments, 1):
        label = f"{speaker}: " if speaker else ""
        blocks.append(f"{n}\n{_stamp(start, ',')} --> {_stamp(end, ',')}\n{label}{text}\n")
    return "\n".join(blocks)


def vtt(segments: list[tuple[float, float, str | None, str]]) -> str:
    blocks = ["WEBVTT\n"]
    for start, end, speaker, text in segments:
        voice = f"<v {speaker}>" if speaker else ""
        blocks.append(f"{_stamp(start, '.')} --> {_stamp(end, '.')}\n{voice}{text}\n")
    return "\n".join(blocks)


def plain(segments: list[tuple[float, float, str | None, str]]) -> str:
    lines = []
    for start, _, speaker, text in segments:
        m, s = divmod(int(start), 60)
        h, m = divmod(m, 60)
        stamp = f"[{h}:{m:02d}:{s:02d}]" if h else f"[{m}:{s:02d}]"
        lines.append(f"{stamp} {speaker + ': ' if speaker else ''}{text}")
    return "\n".join(lines) + "\n"
