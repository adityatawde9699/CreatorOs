"""Moment detection against human-marked moments: precision, recall, F1 and boundary IoU at
several overlap thresholds, for all detected moments and for the top k.

The marked file is written by a person who watched the item *without* looking at the
detections:

    {"media_id": "…", "annotator": "initials",
     "marked": [{"start": "1:05", "end": "1:40", "note": "why trees cool streets"}, …]}

Times are seconds or m:ss / h:mm:ss.
"""

import json
from pathlib import Path
from typing import Any

from creatoros.media import evaluation

THRESHOLDS = (0.3, 0.5, 0.7)
TOP_K = (5, 10)


def seconds(value: float | int | str) -> float:
    if isinstance(value, int | float):
        return float(value)
    parts = [float(p) for p in value.strip().split(":")]
    total = 0.0
    for p in parts:
        total = total * 60 + p
    return total


def load_marked(path: Path) -> tuple[str, list[evaluation.Span], dict[str, Any]]:
    data = json.loads(path.read_text())
    spans = []
    for i, m in enumerate(data["marked"]):
        a, b = seconds(m["start"]), seconds(m["end"])
        if b <= a:
            raise ValueError(f"Marked moment {i + 1} ends before it starts.")
        spans.append((a, b))
    if not spans:
        raise ValueError("The file marks no moments.")
    return str(data["media_id"]), spans, data


def detected_spans(page: dict[str, Any]) -> list[evaluation.Span]:
    """The detected moments in rank order, using each clip's current span (a person may have
    trimmed it; scoring the trimmed span would credit the person, so use the detected one)."""
    ranked = sorted(page["moments"], key=lambda m: m["rank"])
    return [(float(m["start_seconds"]), float(m["end_seconds"])) for m in ranked]


def score(detected: list[evaluation.Span], marked: list[evaluation.Span]) -> dict[str, Any]:
    rows = []
    for label, chosen in [("all", detected)] + [
        (f"top {k}", detected[:k]) for k in TOP_K if len(detected) > k
    ]:
        for t in THRESHOLDS:
            m = evaluation.match(chosen, marked, t)
            rows.append(
                {
                    "set": label,
                    "iou_threshold": t,
                    "detected": m.detected,
                    "marked": m.marked,
                    "matched": m.matched,
                    "precision": m.precision,
                    "recall": m.recall,
                    "f1": m.f1,
                    "mean_iou": m.mean_iou,
                    "pairs": [list(p) for p in m.pairs],
                }
            )
    return {"rows": rows}


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.0%}"


def _num(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.2f}"


def markdown(result: dict[str, Any], meta: dict[str, Any]) -> str:
    lines = [
        f"# Moment detection vs human marks: {meta.get('title', meta['media_id'])}",
        "",
        f"Annotator: {meta.get('annotator', 'unknown')}. Detected moments are matched one to "
        "one with marked moments, highest overlap first; a match needs IoU at or above the "
        "threshold. Numbers are computed in code.",
        "",
        "| Set | IoU ≥ | Detected | Marked | Matched | Precision | Recall | F1 | Mean IoU |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in result["rows"]:
        lines.append(
            f"| {r['set']} | {r['iou_threshold']} | {r['detected']} | {r['marked']} | "
            f"{r['matched']} | {_pct(r['precision'])} | {_pct(r['recall'])} | {_pct(r['f1'])} | "
            f"{_num(r['mean_iou'])} |"
        )
    lines += [
        "",
        f"With only {result['rows'][0]['marked']} marked moments, treat these as "
        "indicative: one match more or less moves recall by "
        f"{1 / result['rows'][0]['marked']:.0%}.",
        "",
    ]
    return "\n".join(lines)
