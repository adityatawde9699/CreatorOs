import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from creatoros.api.common import get_owned
from creatoros.auth.deps import WRITE_ROLES, CurrentPrincipal, Principal, TenantDb, require_role
from creatoros.channels import importer, labels, stats
from creatoros.channels import metrics as M
from creatoros.models import Channel, ChannelImport, ImportStatus, MetricSource, Video

router = APIRouter(prefix="/channel", tags=["channel"])
Writer = Annotated[Principal, Depends(require_role(*WRITE_ROLES))]


class _Out(BaseModel):
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class MetricOut(_Out):
    key: str
    label: str
    unit: M.Unit
    additive: bool


class ImportOut(_Out):
    id: uuid.UUID
    filename: str
    status: ImportStatus
    headers: list[str]
    row_count: int
    mapping: dict[str, str]  # field or metric key -> column header
    period_start: date | None
    period_end: date | None
    videos_matched: int
    values_imported: int
    skipped: list[dict[str, int | str]]
    skipped_count: int
    created_at: datetime
    imported_at: datetime | None
    sample: list[list[str]]  # the first rows, to check the mapping against


class ImportCreate(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1, max_length=importer.MAX_BYTES)


class MappingIn(BaseModel):
    video_id: str | None = None
    title: str | None = None
    published: str | None = None
    duration: str | None = None
    date: str | None = None
    metrics: dict[str, str] = Field(default_factory=dict, max_length=len(M.METRICS))


class ImportApply(BaseModel):
    mapping: MappingIn
    # Required when the file has no date column: the period its totals cover.
    period_start: date | None = None
    period_end: date | None = None


class ValueOut(_Out):
    metric: str
    value: float
    period_start: date
    period_end: date
    source: MetricSource
    filename: str | None  # the imported file it came from


class VideoOut(_Out):
    id: uuid.UUID
    external_id: str | None
    title: str | None
    published_at: date | None
    duration_seconds: float | None
    totals: list[ValueOut]
    daily_days: int
    at_age: dict[str, float]
    topic: str | None
    topic_source: Literal["user", "ai"] | None
    format: str | None
    format_source: Literal["user", "ai"] | None
    labels_model: str | None  # the model behind AI-suggested labels
    length_bucket: str | None  # "views@7" -> value; only with complete daily data


class SpreadOut(_Out):
    n: int
    median: float | None  # null below the minimum sample size
    p25: float | None
    p75: float | None
    enough: bool


class TotalsOut(_Out):
    metric: str
    period_start: date
    period_end: date
    source: MetricSource
    spread: SpreadOut


class AgeOut(_Out):
    metric: str
    age_days: int
    spread: SpreadOut
    videos_with_daily: int


class ChannelOut(_Out):
    id: uuid.UUID
    platform: Literal["youtube"]
    title: str
    connected: bool  # by the platform's API; false while data only comes from imports
    label_job_id: uuid.UUID | None  # a running label suggestion, if any
    unlabelled: int  # videos with a title but no topic or format


class OverviewOut(_Out):
    channel: ChannelOut | None
    formats: list[str]
    lengths: list[str]
    metrics: list[MetricOut]
    min_n: int
    imports: list[ImportOut]
    videos: list[VideoOut]
    totals: list[TotalsOut]
    ages: list[AgeOut]


def _out(imp: ChannelImport, with_sample: bool = True) -> ImportOut:
    return ImportOut(
        id=imp.id,
        filename=imp.filename,
        status=ImportStatus(imp.status),
        headers=imp.headers,
        row_count=imp.row_count,
        mapping=imp.mapping,
        period_start=imp.period_start,
        period_end=imp.period_end,
        videos_matched=imp.videos_matched,
        values_imported=imp.values_imported,
        skipped=imp.skipped,
        skipped_count=imp.skipped_count,
        created_at=imp.created_at,
        imported_at=imp.imported_at,
        sample=importer.sample(imp) if with_sample else [],
    )


def _spread(s: stats.Spread) -> SpreadOut:
    return SpreadOut(n=s.n, median=s.median, p25=s.p25, p75=s.p75, enough=s.enough)


@router.get("")
def channel_overview(principal: CurrentPrincipal, db: TenantDb) -> OverviewOut:
    """The channel's videos, imported files and summary numbers (medians, IQR, n)."""
    ch = db.scalar(select(Channel).where(Channel.workspace_id == principal.workspace_id))
    metrics = [
        MetricOut(key=m.key, label=m.label, unit=m.unit, additive=m.additive) for m in M.METRICS
    ]
    if ch is None:
        return OverviewOut(
            channel=None,
            formats=list(labels.FORMATS),
            lengths=[n for _, n in labels.LENGTHS],
            metrics=metrics,
            min_n=stats.MIN_N,
            imports=[],
            videos=[],
            totals=[],
            ages=[],
        )
    imports = db.scalars(
        select(ChannelImport)
        .where(ChannelImport.channel_id == ch.id)
        .order_by(ChannelImport.created_at.desc())
    )
    ov = stats.overview(db, ch.id)
    return OverviewOut(
        channel=ChannelOut(
            id=ch.id,
            platform="youtube",
            title=ch.title,
            connected=ch.external_id is not None,
            label_job_id=job.id if (job := labels.running(db, ch)) else None,
            unlabelled=len(labels.unlabelled(db, ch.id)),
        ),
        formats=list(labels.FORMATS),
        lengths=[n for _, n in labels.LENGTHS],
        metrics=metrics,
        min_n=stats.MIN_N,
        imports=[_out(i, with_sample=False) for i in imports],
        videos=[
            VideoOut(
                id=v.video.id,
                external_id=v.video.external_id,
                title=v.video.title,
                published_at=v.video.published_at,
                duration_seconds=v.video.duration_seconds,
                totals=[
                    ValueOut(
                        metric=t.metric,
                        value=t.value,
                        period_start=t.period_start,
                        period_end=t.period_end,
                        source=MetricSource(t.source),
                        filename=t.filename,
                    )
                    for t in v.totals
                ],
                daily_days=v.daily_days,
                at_age={f"{m}@{a}": x for (m, a), x in v.at_age.items()},
                topic=v.video.topic,
                topic_source=v.video.topic_source,  # type: ignore[arg-type]
                format=v.video.format,
                format_source=v.video.format_source,  # type: ignore[arg-type]
                labels_model=v.video.labels_model,
                length_bucket=labels.length_bucket(v.video.duration_seconds),
            )
            for v in ov.videos
        ],
        totals=[
            TotalsOut(
                metric=g.metric,
                period_start=g.period_start,
                period_end=g.period_end,
                source=MetricSource(g.source),
                spread=_spread(g.spread),
            )
            for g in ov.totals
        ],
        ages=[
            AgeOut(
                metric=g.metric,
                age_days=g.age_days,
                spread=_spread(g.spread),
                videos_with_daily=g.videos_with_daily,
            )
            for g in ov.ages
        ],
    )


@router.post("/imports", status_code=status.HTTP_201_CREATED)
def upload_import(body: ImportCreate, principal: Writer, db: TenantDb) -> ImportOut:
    """Upload an exported CSV (e.g. YouTube Studio → Advanced mode → Export). Nothing is
    imported until the columns are mapped."""
    try:
        imp = importer.upload(
            db, principal.workspace_id, principal.user_id, body.filename, body.content
        )
    except importer.ImportError_ as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    return _out(imp)


@router.get("/imports/{import_id}")
def get_import(import_id: uuid.UUID, principal: CurrentPrincipal, db: TenantDb) -> ImportOut:
    return _out(get_owned(db, ChannelImport, import_id, principal))


@router.post("/imports/{import_id}/apply")
def apply_import(
    import_id: uuid.UUID, body: ImportApply, principal: Writer, db: TenantDb
) -> ImportOut:
    """Import the file with this column mapping. Re-applying replaces this file's values."""
    imp = get_owned(db, ChannelImport, import_id, principal)
    m = body.mapping
    mapping = importer.Mapping(m.video_id, m.title, m.published, m.duration, m.date, m.metrics)
    try:
        imp = importer.apply(
            db, imp, principal.user_id, mapping, body.period_start, body.period_end
        )
    except importer.ImportError_ as exc:
        db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    return _out(imp)


@router.delete("/imports/{import_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_import(import_id: uuid.UUID, principal: Writer, db: TenantDb) -> None:
    """Delete an imported file and every value it brought in."""
    importer.remove(db, get_owned(db, ChannelImport, import_id, principal), principal.user_id)


class LabelsUpdate(BaseModel):
    topic: str | None = Field(default=None, max_length=200)
    format: str | None = None
    # Which fields to change; a field listed with a null value is cleared.
    fields: list[Literal["topic", "format"]] = Field(min_length=1)


class LabelOut(_Out):
    id: uuid.UUID
    topic: str | None
    topic_source: Literal["user", "ai"] | None
    format: str | None
    format_source: Literal["user", "ai"] | None


class SuggestOut(_Out):
    job_id: uuid.UUID
    videos: int


class GroupOut(_Out):
    label: str
    spread: SpreadOut


class CompareOut(_Out):
    by: Literal["topic", "format", "length"]
    metric: str
    basis: str  # in words, e.g. "totals for 2026-03-01 to 2026-04-30" or "first 7 days"
    groups: list[GroupOut]
    videos: int
    unlabelled: int
    min_n: int


def _channel(db: TenantDb, principal: Principal) -> Channel:
    ch = db.scalar(select(Channel).where(Channel.workspace_id == principal.workspace_id))
    if ch is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No channel yet: import a file first.")
    return ch


@router.post("/labels/suggest", status_code=status.HTTP_202_ACCEPTED)
def suggest_labels(principal: Writer, db: TenantDb) -> SuggestOut:
    """Ask the AI model for a topic and format for each unlabelled video, from titles only.
    Labels a person set are never replaced."""
    ch = _channel(db, principal)
    todo = len(labels.unlabelled(db, ch.id))
    try:
        job = labels.start(db, ch, principal.user_id)
    except labels.LabelError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    return SuggestOut(job_id=job.id, videos=todo)


@router.patch("/videos/{video_id}")
def edit_labels(
    video_id: uuid.UUID, body: LabelsUpdate, principal: Writer, db: TenantDb
) -> LabelOut:
    """Set or clear a video's topic and format."""
    video = get_owned(db, Video, video_id, principal)
    kw: dict[str, object] = {}
    if "topic" in body.fields:
        kw["topic"] = body.topic
    if "format" in body.fields:
        kw["fmt"] = body.format
    try:
        video = labels.edit(db, video, principal.user_id, **kw)
    except labels.LabelError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    return LabelOut.model_validate(video, from_attributes=True)


@router.get("/compare")
def compare(
    principal: CurrentPrincipal,
    db: TenantDb,
    by: Literal["topic", "format", "length"],
    metric: str,
    period_start: date | None = None,
    period_end: date | None = None,
    age_days: int | None = None,
) -> CompareOut:
    """Median and middle half of one metric per topic, format or length, with n per group.
    Compare either one period's totals or the same age after publishing."""
    if metric not in M.BY_KEY:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown metric.")
    if age_days is not None and age_days not in stats.AGES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"age_days must be one of {', '.join(map(str, stats.AGES))}.",
        )
    if (age_days is None) == (period_start is None or period_end is None):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Give either a period (period_start and period_end) or age_days.",
        )
    ch = _channel(db, principal)
    ov = stats.overview(db, ch.id)
    if age_days is not None:
        c = stats.compare(ov, by, metric, age_days=age_days)
        basis = f"first {age_days} days after publishing"
    else:
        assert period_start is not None and period_end is not None
        c = stats.compare(ov, by, metric, period=(period_start, period_end))
        basis = f"totals for {period_start.isoformat()} to {period_end.isoformat()}"
    return CompareOut(
        by=by,
        metric=metric,
        basis=basis,
        groups=[GroupOut(label=g.label, spread=_spread(g.spread)) for g in c.groups],
        videos=c.videos,
        unlabelled=c.unlabelled,
        min_n=stats.MIN_N,
    )
