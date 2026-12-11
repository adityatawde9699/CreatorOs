"""Topic changes: where the meaning of consecutive stretches of speech drifts apart."""

import math
import statistics
from collections.abc import Sequence

from creatoros.moments.features import Sentence

WINDOW_SECONDS = 30.0


def windows(items: Sequence[Sentence]) -> list[list[int]]:
    """Consecutive sentences grouped into stretches of about 30 seconds (indices)."""
    out: list[list[int]] = []
    current: list[int] = []
    for s in items:
        if current and s.end - items[current[0]].start > WINDOW_SECONDS:
            out.append(current)
            current = []
        current.append(s.index)
    if current:
        out.append(current)
    return out


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def boundaries(groups: Sequence[list[int]], vectors: Sequence[Sequence[float]]) -> set[int]:
    """Sentence indices where a new topic starts: the similarity between a stretch and the
    one before it is a local minimum and at least one standard deviation below the mean."""
    sims = [cosine(vectors[k - 1], vectors[k]) for k in range(1, len(vectors))]
    if len(sims) < 3:
        return set()
    cut = statistics.mean(sims) - statistics.pstdev(sims)
    out: set[int] = set()
    for k, sim in enumerate(sims):
        left = sims[k - 1] if k > 0 else math.inf
        right = sims[k + 1] if k + 1 < len(sims) else math.inf
        if sim < cut and sim <= left and sim <= right:
            out.add(groups[k + 1][0])
    return out
