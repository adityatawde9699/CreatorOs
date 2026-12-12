"""Read the connected channel's public videos and their daily numbers from YouTube."""

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from creatoros.jobs.context import JobContext
from creatoros.jobs.errors import JobError, RetryableJobError
from creatoros.jobs.registry import job_handler
from creatoros.models import Channel, ChannelConnection, MetricSource, PerformanceSnapshot, Video
from creatoros.youtube import oauth, service
from creatoros.youtube.client import PACIFIC, YouTube, YouTubeBusyError, YouTubeError

# Recent days arrive late and can be corrected, so each sync re-reads this many.
OVERLAP_DAYS = 7
ROWS = 1000


@job_handler("channel.sync", queue="analytics", max_retries=5, soft_time_limit_seconds=3600)
def sync_channel(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    conn_id = uuid.UUID(params["connection_id"])
    if ctx.db.get(ChannelConnection, conn_id) is None:
        raise JobError("YouTube was disconnected.")
    yt = YouTube(lambda force: service.access_token(ctx.db, conn_id, force))
    try:
        return _sync(ctx, conn_id, yt)
    except oauth.ReconnectNeededError:
        raise JobError("Google no longer accepts this connection. Reconnect YouTube.") from None
    except (YouTubeBusyError, oauth.GoogleUnavailableError):
        raise RetryableJobError("YouTube can't be reached right now.") from None
    except YouTubeError as exc:
        raise JobError(str(exc)) from None
    except oauth.OAuthError:
        raise JobError(
            "Google refused the app's credentials. Check the client ID and secret."
        ) from None


def _sync(ctx: JobContext, conn_id: uuid.UUID, yt: YouTube) -> dict[str, Any]:
    ctx.progress(0.02, "reading your channel")
    info = yt.channel()
    channel_id = ctx.db.get_one(ChannelConnection, conn_id).channel_id
    ch = ctx.db.get_one(Channel, channel_id)
    if ch.external_id != info.id:
        raise JobError("The connected account now points to a different channel.")
    ch.title = info.title[:200]
    ctx.db.commit()

    today = datetime.now(PACIFIC).date()
    yt.check_analytics(today - timedelta(days=3))
    listed = list(yt.videos(yt.upload_ids(info.uploads)))
    public = [v for v in listed if v.public]
    known = {
        v.match_key: v for v in ctx.db.scalars(select(Video).where(Video.channel_id == channel_id))
    }
    work: list[tuple[uuid.UUID, str, date]] = []
    for v in public:
        key = f"id:{v.id}"
        row = known.get(key)
        if row is None:
            row = Video(
                workspace_id=ctx.workspace_id,
                channel_id=channel_id,
                external_id=v.id,
                match_key=key,
            )
            ctx.db.add(row)
        row.title, row.published_at = v.title[:300], v.published
        row.duration_seconds = v.duration_seconds
        since = v.published
        if row.api_synced_through:
            since = max(since, row.api_synced_through - timedelta(days=OVERLAP_DAYS))
        ctx.db.flush()
        work.append((row.id, v.id, since))
    # Gone from YouTube or no longer public: their API data may not be kept.
    current = {f"id:{v.id}" for v in public}
    gone = [v for k, v in known.items() if v.api_synced_through and k not in current]
    for old in gone:
        old.api_synced_through = None
    ctx.db.flush()
    service.drop_api_values(ctx.db, [v.id for v in gone])
    ctx.db.commit()

    values = 0
    for n, (video_id, youtube_id, since) in enumerate(work):
        ctx.progress(
            0.1 + 0.88 * n / len(work), f"reading daily numbers, video {n + 1} of {len(work)}"
        )
        rows = [
            {
                "id": uuid.uuid4(),
                "workspace_id": ctx.workspace_id,
                "video_id": video_id,
                "metric": metric,
                "period_start": day,
                "period_end": day,
                "value": value,
                "source": MetricSource.API,
            }
            for day, cells in (yt.daily(youtube_id, since, today) if since <= today else [])
            for metric, value in cells.items()
        ]
        # The shared lock makes a disconnect wait for this batch and then delete it too; if it
        # already happened while we were waiting for YouTube, keep nothing.
        still = select(ChannelConnection.id).where(ChannelConnection.id == conn_id)
        if ctx.db.scalar(still.with_for_update(read=True)) is None:
            raise JobError("YouTube was disconnected.")
        for i in range(0, len(rows), ROWS):
            stmt = insert(PerformanceSnapshot).values(rows[i : i + ROWS])
            ctx.db.execute(
                stmt.on_conflict_do_update(
                    index_elements=["video_id", "metric", "period_start", "period_end", "source"],
                    set_={"value": stmt.excluded.value, "updated_at": datetime.now(UTC)},
                )
            )
        ctx.db.get_one(Video, video_id).api_synced_through = today
        ctx.db.commit()  # a retry continues from here
        values += len(rows)
    ctx.db.get_one(ChannelConnection, conn_id).last_synced_at = datetime.now(UTC)
    ctx.db.commit()
    return {
        "videos": len(public),
        "not_public": len(listed) - len(public),
        "removed": len(gone),
        "values": values,
        "api_calls": yt.calls,
    }
