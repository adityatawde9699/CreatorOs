"""Channel numbers computed in code: medians with interquartile ranges and the sample size.
Videos of different ages are only compared at the same age."""

import statistics
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from creatoros.channels import metrics as M
from creatoros.models import ChannelImport, MetricSource, PerformanceSnapshot, Video

MIN_N = 5  # below this, no summary: "not enough data"
AGES = (7, 28)  # days after publishing


@dataclass(frozen=True)
class Spread:
    n: int
    median: float | None
    p25: float | None
    p75: float | None

    @property
    def enough(self) -> bool:
        return self.n >= MIN_N


def spread(values: list[float]) -> Spread:
    n = len(values)
    if n < MIN_N:
        return Spread(n, None, None, None)
    q = statistics.quantiles(values, n=4, method="inclusive")
    return Spread(n, statistics.median(values), q[0], q[2])


@dataclass
class Value:
    metric: str
    value: float
    period_start: date
    period_end: date
    source: str
    import_id: uuid.UUID | None
    filename: str | None


@dataclass
class VideoStats:
    video: Video
    totals: list[Value] = field(default_factory=list)
    daily_days: int = 0  # days with daily data
    at_age: dict[tuple[str, int], float] = field(default_factory=dict)


@dataclass(frozen=True)
class TotalsGroup:
    metric: str
    period_start: date
    period_end: date
    source: str
    spread: Spread


@dataclass(frozen=True)
class AgeGroup:
    metric: str
    age_days: int
    spread: Spread
    videos_with_daily: int  # how many had any daily data (n counts only complete ones)


@dataclass
class Overview:
    videos: list[VideoStats]
    totals: list[TotalsGroup]
    ages: list[AgeGroup]


def at_age(published: date, daily: dict[date, float], age: int) -> float | None:
    """Sum of the first `age` days from the publish day, only if every one of those days has
    data (a gap would make the video look worse than it did)."""
    days = [published + timedelta(days=i) for i in range(age)]
    if not all(d in daily for d in days):
        return None
    return sum(daily[d] for d in days)


def overview(db: Session, channel_id: uuid.UUID) -> Overview:
    videos = list(
        db.scalars(
            select(Video)
            .where(Video.channel_id == channel_id)
            .order_by(Video.published_at.desc().nulls_last(), Video.title)
        )
    )
    rows = db.execute(
        select(PerformanceSnapshot, ChannelImport)
        .outerjoin(ChannelImport, ChannelImport.id == PerformanceSnapshot.import_id)
        .join(Video, Video.id == PerformanceSnapshot.video_id)
        .where(Video.channel_id == channel_id)
    ).all()
    by_video = {v.id: VideoStats(v) for v in videos}
    daily: dict[tuple[uuid.UUID, str], dict[date, float]] = defaultdict(dict)
    for snap, imp in rows:
        is_api = snap.source == MetricSource.API
        if is_api or (imp is not None and "date" in imp.mapping):
            days = daily[(snap.video_id, snap.metric)]
            # YouTube's own number wins over an imported one for the same day.
            if is_api or snap.period_start not in days:
                days[snap.period_start] = snap.value
            continue
        by_video[snap.video_id].totals.append(
            Value(
                snap.metric,
                snap.value,
                snap.period_start,
                snap.period_end,
                snap.source,
                snap.import_id,
                imp.filename if imp else None,
            )
        )
    for (video_id, metric), days in daily.items():
        vs = by_video[video_id]
        vs.daily_days = max(vs.daily_days, len(days))
        if vs.video.published_at is None or not M.BY_KEY[metric].additive:
            continue
        for age in AGES:
            v = at_age(vs.video.published_at, days, age)
            if v is not None:
                vs.at_age[(metric, age)] = v

    groups: dict[tuple[str, date, date, str], list[float]] = defaultdict(list)
    for vs in by_video.values():
        for t in vs.totals:
            groups[(t.metric, t.period_start, t.period_end, t.source)].append(t.value)
    order = {m.key: i for i, m in enumerate(M.METRICS)}
    totals = [
        TotalsGroup(metric, start, end, source, spread(values))
        for (metric, start, end, source), values in sorted(
            groups.items(), key=lambda kv: (order[kv[0][0]], kv[0][1], kv[0][2])
        )
    ]
    ages: list[AgeGroup] = []
    for metric in [m.key for m in M.METRICS if m.additive]:
        with_daily = sum(1 for (vid, met) in daily if met == metric)
        if not with_daily:
            continue
        for age in AGES:
            values = [
                vs.at_age[(metric, age)] for vs in by_video.values() if (metric, age) in vs.at_age
            ]
            ages.append(AgeGroup(metric, age, spread(values), with_daily))
    return Overview(list(by_video.values()), totals, ages)


@dataclass(frozen=True)
class Group:
    label: str
    spread: Spread


@dataclass(frozen=True)
class Comparison:
    groups: list[Group]  # largest first
    unlabelled: int  # videos with a value but no label for this grouping
    videos: int  # videos with a value


def label_of(vs: VideoStats, by: str) -> str | None:
    from creatoros.channels.labels import length_bucket

    v = vs.video
    if by == "topic":
        return v.topic
    if by == "format":
        return v.format
    return length_bucket(v.duration_seconds)


def compare(
    ov: Overview,
    by: str,
    metric: str,
    *,
    period: tuple[date, date] | None = None,
    age_days: int | None = None,
) -> Comparison:
    """Group videos by a label and summarise one metric per group. The basis is either the
    totals for one period or the same age after publishing; never a mix."""
    groups: dict[str, list[float]] = defaultdict(list)
    unlabelled = videos = 0
    for vs in ov.videos:
        value: float | None = None
        if age_days is not None:
            value = vs.at_age.get((metric, age_days))
        elif period is not None:
            value = next(
                (
                    t.value
                    for t in vs.totals
                    if t.metric == metric and (t.period_start, t.period_end) == period
                ),
                None,
            )
        if value is None:
            continue
        videos += 1
        label = label_of(vs, by)
        if label is None:
            unlabelled += 1
            continue
        groups[label].append(value)
    out = [Group(k, spread(v)) for k, v in groups.items()]
    out.sort(key=lambda g: (-g.spread.n, g.label))
    return Comparison(out, unlabelled, videos)
