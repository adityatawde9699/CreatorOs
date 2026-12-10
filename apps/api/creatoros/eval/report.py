"""The A/B/C report: metrics from human labels, with the verifier's own numbers kept apart.

Reads a run's results.json, then the final outputs' verified claims and the reviews people
gave them (in the eval workspace), and writes report.md, claims.csv and summary.csv.
"""

import csv
import json
import uuid
from collections.abc import Callable, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from creatoros.content import formats as format_specs
from creatoros.eval import metrics
from creatoros.eval.metrics import SUPPORTED, LabelledClaim
from creatoros.eval.runner import SYSTEMS
from creatoros.models.content import GeneratedContent
from creatoros.models.usage import UsageRecord
from creatoros.models.verification import ClaimReview, VerificationRun, VerifiedClaim
from creatoros.verification import consistency

NONE = "\u2013"  # en dash: no value
MINUS = "\u2212"

Metric = Callable[[Sequence[LabelledClaim]], float | None]

HUMAN_METRICS: list[tuple[str, Metric, bool]] = [
    # name, function, higher is better
    ("Claim support precision", lambda cs: metrics.rate(cs, SUPPORTED), True),
    ("Unsupported claim rate", lambda cs: metrics.rate(cs, ("unsupported",)), False),
    ("Contradiction rate", lambda cs: metrics.rate(cs, ("contradicted",)), False),
    ("Citation correctness", metrics.citation_correctness, True),
]


def collect(db: Session, results: dict[str, Any]) -> list[LabelledClaim]:
    out: list[LabelledClaim] = []
    for paper, record in results["papers"].items():
        for system, by_format in record["systems"].items():
            for fmt, entry in by_format.items():
                run_id = uuid.UUID(entry["verification_id"])
                run = db.get(VerificationRun, run_id)
                item = db.get(GeneratedContent, uuid.UUID(entry["final_id"]))
                if run is None or item is None or not item.body:
                    continue
                body = item.body
                claims = list(
                    db.scalars(
                        select(VerifiedClaim)
                        .where(VerifiedClaim.run_id == run_id)
                        .order_by(VerifiedClaim.ordinal)
                    )
                )
                reviews: dict[uuid.UUID, list[ClaimReview]] = {}
                for r in db.scalars(
                    select(ClaimReview)
                    .where(ClaimReview.verified_claim_id.in_([c.id for c in claims]))
                    .order_by(ClaimReview.user_id)
                ):
                    reviews.setdefault(r.verified_claim_id, []).append(r)
                for c in claims:
                    sentence = body[c.sentence_start : c.sentence_end]
                    out.append(
                        LabelledClaim(
                            paper=paper,
                            system=system,
                            format=fmt,
                            judge=c.verdict,
                            cited="[C" in sentence or "[P" in sentence,
                            humans=[r.verdict for r in reviews.get(c.id, [])],
                        )
                    )
    return out


def usage(db: Session, job_ids: list[str]) -> tuple[Decimal | None, int, int, int]:
    """Estimated cost (None if any call had no price), model latency (ms), model calls, and
    calls answered from the response cache (no latency or cost) for a set of jobs."""
    ids = [uuid.UUID(j) for j in job_ids if j]
    rows = db.execute(
        select(
            func.count(UsageRecord.id),
            func.count(UsageRecord.cost_usd_estimate),
            func.sum(UsageRecord.cost_usd_estimate),
            func.sum(UsageRecord.latency_ms),
            func.count(UsageRecord.id).filter(UsageRecord.cache_hit),
        ).where(UsageRecord.job_id.in_(ids))
    ).one()
    calls, priced, cost, latency, cached = rows
    return (cost if calls and calls == priced else None), int(latency or 0), calls, cached


def _pct(v: float | None) -> str:
    return NONE if v is None else f"{100 * v:.1f}%"


def _interval(i: metrics.Interval | None) -> str:
    if i is None:
        return NONE
    return f"{100 * i.mean:+.1f} pp [{100 * i.low:+.1f}, {100 * i.high:+.1f}] (n={i.n})"


def write(db: Session, results: dict[str, Any], out: Path) -> str:
    claims = collect(db, results)
    labelled = [c for c in claims if c.human is not None]
    lines = [
        f"# Evaluation report: {results['manifest']}",
        "",
        f"Run started {results['started_at']}. Papers: {len(results['papers'])}. "
        f"Formats: {', '.join(results['formats'])}. Claims: {len(claims)}, "
        f"of which {len(labelled)} labelled by people.",
        "",
        "Systems: **A** writes from the paper's full text; **B** writes from retrieved passages; "
        "**C** is the full pipeline (claims, plan, writing, verification, correction).",
        "",
        "## Human-labelled metrics",
        "",
        "| Metric | " + " | ".join(SYSTEMS) + f" | C {MINUS} A (95% CI) | C {MINUS} B (95% CI) |",
        "|---|" + "---|" * (len(SYSTEMS) + 2),
    ]
    summary: list[dict[str, Any]] = []
    for name, fn, _higher in HUMAN_METRICS:
        values = {s: fn([c for c in labelled if c.system == s]) for s in SYSTEMS}
        diffs = {}
        for base in ("A", "B"):
            before = metrics.per_paper(labelled, base, fn)
            after = metrics.per_paper(labelled, "C", fn)
            diffs[base] = metrics.paired_bootstrap({p: (before[p], after[p]) for p in before})
        lines.append(
            f"| {name} | "
            + " | ".join(_pct(values[s]) for s in SYSTEMS)
            + f" | {_interval(diffs['A'])} | {_interval(diffs['B'])} |"
        )
        summary.append({"metric": name, **{s: values[s] for s in SYSTEMS}})
    counts = {s: sum(1 for c in labelled if c.system == s) for s in SYSTEMS}
    lines += [
        "",
        "Labelled claims per system: " + ", ".join(f"{s} {counts[s]}" for s in SYSTEMS) + ". "
        "Differences are per-paper paired means with percentile bootstrap intervals "
        "(2,000 resamples, seed 7).",
        "",
        "## Agreement and verifier accuracy",
        "",
    ]
    pairs = metrics.annotator_pairs(claims)
    overlap = len(pairs) / len(labelled) if labelled else None
    kappa = metrics.cohen_kappa(pairs)
    lines.append(
        f"Two annotators labelled {len(pairs)} claims ({_pct(overlap)} of labelled claims; "
        f"the target is at least 20%). Cohen's κ = "
        + (NONE if kappa is None else f"{kappa:.2f}")
        + "."
    )
    vp = metrics.verifier_pairs(claims)
    vk = metrics.cohen_kappa(vp)
    lines += [
        "",
        f"The verifier (AI judge plus code checks) matched the human label on "
        f"{_pct(metrics.accuracy(vp))} of {len(vp)} claims; κ = "
        + (NONE if vk is None else f"{vk:.2f}")
        + ". Rows: human label; columns: verifier.",
        "",
        "| Human \\ Verifier | " + " | ".join(metrics.VERDICTS) + " |",
        "|---|" + "---|" * len(metrics.VERDICTS),
    ]
    table = metrics.confusion(vp)
    for h in metrics.VERDICTS:
        lines.append(
            f"| {h} | " + " | ".join(str(table.get((h, v), 0)) for v in metrics.VERDICTS) + " |"
        )
    lines += [
        "",
        "## AI estimates (not human-labelled)",
        "",
        "| Metric | " + " | ".join(SYSTEMS) + " |",
        "|---|" + "---|" * len(SYSTEMS),
    ]
    for name, verdicts in (
        ("Verifier: supported or partly", SUPPORTED),
        ("Verifier: unsupported", ("unsupported",)),
        ("Verifier: contradicted", ("contradicted",)),
    ):
        lines.append(
            f"| {name} | "
            + " | ".join(
                _pct(metrics.rate([c for c in claims if c.system == s], verdicts, judge=True))
                for s in SYSTEMS
            )
            + " |"
        )
    coverage = {s: _coverage(results, s) for s in SYSTEMS}
    lines.append(
        "| Key findings covered (yes = 1, partly = ½) | "
        + " | ".join(_pct(coverage[s]) for s in SYSTEMS)
        + " |"
    )
    lines += ["", "## Cross-format consistency (computed in code)", ""]
    conflicts = {s: _conflicts(db, results, s) for s in SYSTEMS}
    lines.append(
        "Source claims that one system's formats state with different values, at least one not "
        "in the source: " + ", ".join(f"{s} {conflicts[s]}" for s in SYSTEMS) + ". The check "
        "follows citation markers, and only C cites source claims, so A and B always show 0: "
        "this row measures C alone."
    )
    lines += [
        "",
        "## Cost and latency per output",
        "",
        "| System | Output | Seconds | Model latency (s) | Model calls (cached) "
        "| Est. cost (USD) |",
        "|---|---|---|---|---|---|",
    ]
    for paper, record in results["papers"].items():
        for s in SYSTEMS:
            for fmt, entry in record["systems"][s].items():
                cost, latency, calls, cached = usage(db, entry["jobs"])
                lines.append(
                    f"| {s} | {paper} · {format_specs.spec(fmt).name} | {entry['seconds']} | "
                    f"{latency / 1000:.1f} | {calls} ({cached}) | "
                    f"{NONE if cost is None else f'{cost:.4f}'} |"
                )
    lines += [
        "",
        "## Versions",
        "",
        *sorted({f"- {k}: {v}" for k, v in _versions(db, results).items()}),
        "",
    ]
    report = "\n".join(lines)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.md").write_text(report)
    with (out / "claims.csv").open("w", newline="") as f:
        rows = csv.writer(f)
        rows.writerow(["paper", "system", "format", "verifier", "cited", "human_1", "human_2"])
        for claim in claims:
            labels = [*claim.humans, "", ""]
            rows.writerow(
                [
                    claim.paper,
                    claim.system,
                    claim.format,
                    claim.judge,
                    int(claim.cited),
                    labels[0],
                    labels[1],
                ]
            )
    with (out / "summary.csv").open("w", newline="") as f:
        table_out = csv.DictWriter(f, fieldnames=["metric", *SYSTEMS])
        table_out.writeheader()
        table_out.writerows(summary)
    return report


def _coverage(results: dict[str, Any], system: str) -> float | None:
    scores = [
        {"yes": 1.0, "partly": 0.5, "no": 0.0}[c["covered"]]
        for record in results["papers"].values()
        for entry in record["systems"][system].values()
        for c in entry.get("coverage", [])
    ]
    return sum(scores) / len(scores) if scores else None


def _conflicts(db: Session, results: dict[str, Any], system: str) -> int:
    from creatoros.content import service as content
    from creatoros.models.content import ContentProject

    total = 0
    for record in results["papers"].values():
        project = db.get(ContentProject, uuid.UUID(record["project_id"]))
        if project is None:
            continue
        drafts = []
        for fmt, entry in record["systems"][system].items():
            item = db.get(GeneratedContent, uuid.UUID(entry["final_id"]))
            if item and item.body:
                spec = format_specs.spec(fmt)
                drafts.append(
                    consistency.Draft(str(item.id), fmt, spec.name, item.version, item.body)
                )
        if len(drafts) > 1:
            groups = consistency.check(drafts, content.claim_set(db, project))
            total += sum(1 for g in groups if g["status"] == "conflict")
    return total


def _versions(db: Session, results: dict[str, Any]) -> dict[str, str]:
    seen: dict[str, str] = {}
    for record in results["papers"].values():
        for system, by_format in record["systems"].items():
            for entry in by_format.values():
                item = db.get(GeneratedContent, uuid.UUID(entry["generated_id"]))
                run = db.get(VerificationRun, uuid.UUID(entry["verification_id"]))
                if item:
                    seen[f"System {system} writer"] = (
                        f"{item.provider} {item.model} · {item.prompt_ref}"
                    )
                if run:
                    seen["Verifier"] = f"{run.provider} {run.model} · {run.prompt_ref}"
    return seen


def load(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text())
    return data
