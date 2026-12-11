import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from creatoros.api.common import get_owned
from creatoros.auth.deps import WRITE_ROLES, CurrentPrincipal, Principal, TenantDb, require_role
from creatoros.channels import importer, stats
from creatoros.channels import metrics as M
from creatoros.models import Channel, ChannelImport, ImportStatus, MetricSource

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
    at_age: dict[str, float]  # "views@7" -> value; only with complete daily data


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


class OverviewOut(_Out):
    channel: ChannelOut | None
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
            id=ch.id, platform="youtube", title=ch.title, connected=ch.external_id is not None
        ),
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
