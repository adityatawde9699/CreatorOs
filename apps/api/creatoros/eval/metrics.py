"""Evaluation metrics, computed in code from labelled claims. No model produces a number here.

A labelled claim is an atomic claim from one system's output with the verdicts people gave it
(one per annotator) and the judge's final verdict. The human label of a claim is the first
annotator's verdict (annotators are ordered by user id); the second annotator, where present,
is used only for agreement.
"""

import random
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

VERDICTS = ("supported", "partially_supported", "unable_to_verify", "unsupported", "contradicted")
SUPPORTED = ("supported", "partially_supported")


@dataclass
class LabelledClaim:
    paper: str
    system: str  # "A", "B" or "C"
    format: str
    judge: str  # the verifier's final verdict
    cited: bool  # the sentence carries a citation marker
    humans: list[str] = field(default_factory=list)  # one verdict per annotator, in user order

    @property
    def human(self) -> str | None:
        return self.humans[0] if self.humans else None


def rate(
    claims: Sequence[LabelledClaim], verdicts: Sequence[str], *, judge: bool = False
) -> float | None:
    """Share of claims whose label is one of `verdicts` (human label, or the judge's)."""
    labels = [c.judge if judge else c.human for c in claims]
    known = [v for v in labels if v is not None]
    return sum(v in verdicts for v in known) / len(known) if known else None


def citation_correctness(claims: Sequence[LabelledClaim]) -> float | None:
    """Among human-labelled claims in cited sentences, the share labelled (partly) supported."""
    return rate([c for c in claims if c.cited], SUPPORTED)


def cohen_kappa(pairs: Sequence[tuple[str, str]]) -> float | None:
    """Agreement between two raters beyond chance; None without pairs or variation."""
    n = len(pairs)
    if n == 0:
        return None
    observed = sum(a == b for a, b in pairs) / n
    left = Counter(a for a, _ in pairs)
    right = Counter(b for _, b in pairs)
    expected = sum(left[k] * right[k] for k in set(left) | set(right)) / (n * n)
    if expected == 1:
        return None
    return (observed - expected) / (1 - expected)


def annotator_pairs(claims: Sequence[LabelledClaim]) -> list[tuple[str, str]]:
    return [(c.humans[0], c.humans[1]) for c in claims if len(c.humans) >= 2]


def verifier_pairs(claims: Sequence[LabelledClaim]) -> list[tuple[str, str]]:
    """(human, judge) for every human-labelled claim."""
    return [(c.human, c.judge) for c in claims if c.human is not None]


def accuracy(pairs: Sequence[tuple[str, str]]) -> float | None:
    return sum(a == b for a, b in pairs) / len(pairs) if pairs else None


def confusion(pairs: Sequence[tuple[str, str]]) -> dict[tuple[str, str], int]:
    return dict(Counter(pairs))


@dataclass
class Interval:
    mean: float
    low: float
    high: float
    n: int  # papers with a value for both systems


def paired_bootstrap(
    per_paper: dict[str, tuple[float | None, float | None]],
    *,
    samples: int = 2000,
    seed: int = 7,
) -> Interval | None:
    """Mean difference (second minus first) across papers with a 95% percentile interval.
    Papers missing either value are left out. Seeded, so the report is reproducible."""
    diffs = [b - a for a, b in per_paper.values() if a is not None and b is not None]
    if not diffs:
        return None
    rng = random.Random(seed)  # noqa: S311 - resampling for statistics, not security
    means = sorted(sum(rng.choice(diffs) for _ in diffs) / len(diffs) for _ in range(samples))
    return Interval(
        mean=sum(diffs) / len(diffs),
        low=means[int(0.025 * (samples - 1))],
        high=means[int(0.975 * (samples - 1))],
        n=len(diffs),
    )


def per_paper(
    claims: Sequence[LabelledClaim],
    system: str,
    metric: Callable[[Sequence[LabelledClaim]], float | None],
) -> dict[str, float | None]:
    papers = sorted({c.paper for c in claims})
    return {p: metric([c for c in claims if c.paper == p and c.system == system]) for p in papers}
