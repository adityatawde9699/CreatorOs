"""Read a user's exported CSV and turn mapped columns into videos and performance values."""

import csv
import io
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from creatoros import audit
from creatoros.channels import metrics as M
from creatoros.models import (
    Channel,
    ChannelImport,
    ImportStatus,
    MetricSource,
    PerformanceSnapshot,
    Video,
)

MAX_BYTES = 2_000_000
MAX_ROWS = 5_000
MAX_SKIPPED_KEPT = 50


class ImportError_(ValueError):
    pass


def read(text: str) -> tuple[list[str], list[list[str]]]:
    text = text.removeprefix("﻿")
    if not text.strip():
        raise ImportError_("The file is empty.")
    try:
        dialect: type[csv.Dialect] | csv.Dialect = csv.Sniffer().sniff(text[:4096], ",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
    if len(rows) < 2:
        raise ImportError_("The file needs a header row and at least one row of data.")
    headers = [h.strip() for h in rows[0]]
    if len(set(headers)) != len(headers) or not all(headers):
        raise ImportError_("Every column needs a unique, non-empty header.")
    if len(rows) - 1 > MAX_ROWS:
        raise ImportError_(f"At most {MAX_ROWS} rows per file.")
    return headers, rows[1:]


def channel_for(db: Session, workspace_id: uuid.UUID) -> Channel:
    ch = db.scalar(select(Channel).where(Channel.workspace_id == workspace_id))
    if ch is None:
        ch = Channel(workspace_id=workspace_id, platform="youtube", title="YouTube channel")
        db.add(ch)
        db.flush()
    return ch


def upload(
    db: Session, workspace_id: uuid.UUID, user_id: uuid.UUID, filename: str, text: str
) -> ChannelImport:
    if len(text.encode()) > MAX_BYTES:
        raise ImportError_("The file is larger than 2 MB.")
    headers, rows = read(text)
    ch = channel_for(db, workspace_id)
    row = ChannelImport(
        workspace_id=workspace_id,
        channel_id=ch.id,
        created_by=user_id,
        filename=filename[:255],
        content=text,
        headers=headers,
        row_count=len(rows),
        mapping=M.suggest(headers),
    )
    db.add(row)
    db.commit()
    return row


def sample(imp: ChannelImport, n: int = 5) -> list[list[str]]:
    return read(imp.content)[1][:n]


@dataclass
class Mapping:
    video_id: str | None = None
    title: str | None = None
    published: str | None = None
    duration: str | None = None
    date: str | None = None
    metrics: dict[str, str] = field(default_factory=dict)  # metric key -> header


@dataclass
class _Result:
    videos: int = 0
    values: int = 0
    skipped: list[dict[str, Any]] = field(default_factory=list)
    skipped_count: int = 0

    def skip(self, row: int, reason: str) -> None:
        self.skipped_count += 1
        if len(self.skipped) < MAX_SKIPPED_KEPT:
            self.skipped.append({"row": row, "reason": reason})


def _check(imp: ChannelImport, m: Mapping, start: date | None, end: date | None) -> None:
    headers = set(imp.headers)
    used = [h for h in (m.video_id, m.title, m.published, m.duration, m.date) if h]
    used += list(m.metrics.values())
    if unknown := [h for h in used if h not in headers]:
        raise ImportError_(f"Not a column in this file: {', '.join(unknown)}.")
    if len(used) != len(set(used)):
        raise ImportError_("Each column can be mapped once.")
    if not (m.video_id or m.title):
        raise ImportError_("Map the video ID column or the video title column.")
    if bad := [k for k in m.metrics if k not in M.BY_KEY]:
        raise ImportError_(f"Unknown metric: {', '.join(bad)}.")
    if not m.metrics:
        raise ImportError_("Map at least one metric.")
    if m.date is None:
        if start is None or end is None:
            raise ImportError_(
                "This file has no date column, so its numbers are totals: enter the period "
                "they cover, as shown in YouTube Studio."
            )
        if end < start:
            raise ImportError_("The period ends before it starts.")
        if end > datetime.now(UTC).date():
            raise ImportError_("The period can't end in the future.")


def apply(
    db: Session,
    imp: ChannelImport,
    user_id: uuid.UUID,
    m: Mapping,
    start: date | None,
    end: date | None,
) -> ChannelImport:
    """Import (or re-import with a new mapping) all rows. Values from this file replace the
    file's earlier values; a value for the same video, metric and period from another file is
    replaced too (the newest import wins)."""
    _check(imp, m, start, end)
    headers, rows = read(imp.content)
    col = {h: i for i, h in enumerate(headers)}
    db.execute(delete(PerformanceSnapshot).where(PerformanceSnapshot.import_id == imp.id))
    videos: dict[str, Video] = {
        v.match_key: v for v in db.scalars(select(Video).where(Video.channel_id == imp.channel_id))
    }
    touched: set[str] = set()
    res = _Result()

    def cell(r: list[str], header: str | None) -> str:
        if header is None:
            return ""
        i = col[header]
        return r[i].strip() if i < len(r) else ""

    for n, r in enumerate(rows, start=2):  # row numbers as a spreadsheet shows them
        vid, title = cell(r, m.video_id), " ".join(cell(r, m.title).split())
        if (vid or title).casefold() in {"total", "totals"}:
            res.skip(n, "a totals row, not a video")
            continue
        if not (vid or title):
            res.skip(n, "no video ID or title")
            continue
        key = f"id:{vid}" if vid else f"title:{title.casefold()}"[:320]
        try:
            period = (start, end)
            if m.date:
                d = M.day(cell(r, m.date))
                if d is None:
                    raise M.ParseError("no date")
                period = (d, d)
            published = M.day(cell(r, m.published)) if m.published else None
            length = M.duration(cell(r, m.duration)) if m.duration else None
        except M.ParseError as exc:
            res.skip(n, str(exc))
            continue
        video = videos.get(key)
        if video is None:
            video = Video(
                workspace_id=imp.workspace_id,
                channel_id=imp.channel_id,
                external_id=vid or None,
                match_key=key,
            )
            db.add(video)
            videos[key] = video
        if title:
            video.title = title[:300]
        if published:
            video.published_at = published
        if length is not None:
            video.duration_seconds = length
        db.flush()
        touched.add(key)
        for metric, header in m.metrics.items():
            raw = cell(r, header)
            try:
                value = M.number(raw, M.BY_KEY[metric].unit)
            except M.ParseError as exc:
                res.skip(n, f"{header}: {exc}")
                continue
            if value is None:
                continue  # an empty cell is missing data, not zero
            assert period[0] is not None and period[1] is not None
            stmt = insert(PerformanceSnapshot).values(
                id=uuid.uuid4(),
                workspace_id=imp.workspace_id,
                video_id=video.id,
                metric=metric,
                period_start=period[0],
                period_end=period[1],
                value=value,
                source=MetricSource.USER_IMPORT,
                import_id=imp.id,
            )
            db.execute(
                stmt.on_conflict_do_update(
                    index_elements=["video_id", "metric", "period_start", "period_end", "source"],
                    set_={"value": value, "import_id": imp.id, "updated_at": datetime.now(UTC)},
                )
            )
            res.values += 1
    imp.mapping = {
        k: v
        for k, v in {
            "video_id": m.video_id,
            "title": m.title,
            "published": m.published,
            "duration": m.duration,
            "date": m.date,
        }.items()
        if v
    } | m.metrics
    imp.period_start, imp.period_end = (None, None) if m.date else (start, end)
    imp.status = ImportStatus.IMPORTED
    imp.videos_matched, imp.values_imported = len(touched), res.values
    imp.skipped, imp.skipped_count = res.skipped, res.skipped_count
    imp.imported_at = datetime.now(UTC)
    audit.record(
        db,
        "channel_import.apply",
        workspace_id=imp.workspace_id,
        actor_user_id=user_id,
        target_type="channel_import",
        target_id=imp.id,
        data={"videos": len(touched), "values": res.values, "skipped": res.skipped_count},
    )
    db.commit()
    return imp


def remove(db: Session, imp: ChannelImport, user_id: uuid.UUID) -> None:
    """Delete an import and the values it brought in. Videos stay in the catalogue."""
    audit.record(
        db,
        "channel_import.delete",
        workspace_id=imp.workspace_id,
        actor_user_id=user_id,
        target_type="channel_import",
        target_id=imp.id,
        data={"filename": imp.filename, "values": imp.values_imported},
    )
    db.delete(imp)
    db.commit()
