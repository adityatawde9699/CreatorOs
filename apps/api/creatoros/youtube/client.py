"""Read-only calls to the YouTube Data and Analytics APIs (docs/integrations/youtube.md)."""

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from creatoros.youtube import oauth

DATA = "https://www.googleapis.com/youtube/v3"
ANALYTICS = "https://youtubeanalytics.googleapis.com/v2/reports"
PACIFIC = ZoneInfo("America/Los_Angeles")  # YouTube Analytics days are Pacific days

# YouTube metric -> (our metric, factor)
METRICS: dict[str, tuple[str, float]] = {
    "views": ("views", 1),
    "estimatedMinutesWatched": ("watch_time_hours", 1 / 60),
    "averageViewDuration": ("average_view_duration_seconds", 1),
    "averageViewPercentage": ("average_percentage_viewed", 1),
    "likes": ("likes", 1),
    "comments": ("comments", 1),
    "shares": ("shares", 1),
    "subscribersGained": ("subscribers_gained", 1),
}
_ISO = re.compile(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?")


class YouTubeError(Exception):
    """Permanent, with a message safe to show."""


class YouTubeBusyError(Exception):
    """Transient: try again later."""


@dataclass(frozen=True)
class ChannelInfo:
    id: str
    title: str
    uploads: str


@dataclass(frozen=True)
class VideoInfo:
    id: str
    title: str
    published: date  # the Pacific calendar day, to line up with Analytics days
    duration_seconds: float | None
    public: bool


def iso_duration(text: str) -> float | None:
    m = _ISO.fullmatch(text)
    if not m or not any(m.groups()):
        return None
    d, h, mi, s = (int(g or 0) for g in m.groups())
    return float(d * 86400 + h * 3600 + mi * 60 + s)


def pacific_day(timestamp: str) -> date:
    return datetime.fromisoformat(timestamp).astimezone(PACIFIC).date()


class YouTube:
    def __init__(self, token: Callable[[bool], str]) -> None:
        self._token = token  # token(force_refresh)
        self.calls = 0

    def _get(self, url: str, params: dict[str, str]) -> dict[str, Any]:
        for attempt in (0, 1):
            auth = {"Authorization": f"Bearer {self._token(attempt == 1)}"}
            self.calls += 1
            try:
                with oauth.http() as c:
                    r = c.get(url, params=params, headers=auth)
            except httpx.HTTPError:
                raise YouTubeBusyError("Could not reach YouTube.") from None
            if r.status_code != 401:
                break
        if r.status_code == 200:
            return dict(r.json())
        if r.status_code == 401:
            raise oauth.ReconnectNeededError
        reason = _reason(r)
        if r.status_code == 429 or r.status_code >= 500 or reason == "rateLimitExceeded":
            raise YouTubeBusyError("YouTube is busy.")
        if reason in ("quotaExceeded", "dailyLimitExceeded"):
            raise YouTubeError(
                "Today's YouTube API quota is used up. It resets at midnight Pacific."
            )
        if reason in ("accessNotConfigured", "SERVICE_DISABLED"):
            name = "YouTube Analytics API" if url == ANALYTICS else "YouTube Data API v3"
            raise YouTubeError(
                f"The {name} isn't enabled in your Google Cloud project. Enable it there, wait a "
                "few minutes, then sync again."
            )
        raise YouTubeError(f"YouTube refused the request ({r.status_code}, {reason}).")

    def channel(self) -> ChannelInfo:
        body = self._get(f"{DATA}/channels", {"part": "snippet,contentDetails", "mine": "true"})
        items = body.get("items") or []
        if not items:
            raise YouTubeError("This Google account has no YouTube channel.")
        it = items[0]
        return ChannelInfo(
            it["id"], it["snippet"]["title"], it["contentDetails"]["relatedPlaylists"]["uploads"]
        )

    def upload_ids(self, playlist: str) -> list[str]:
        ids: list[str] = []
        params = {"part": "contentDetails", "playlistId": playlist, "maxResults": "50"}
        while True:
            try:
                body = self._get(f"{DATA}/playlistItems", params)
            except YouTubeError as exc:
                if "playlistNotFound" in str(exc):  # a channel that never uploaded
                    return []
                raise
            ids += [i["contentDetails"]["videoId"] for i in body.get("items", [])]
            token = body.get("nextPageToken")
            if not token:
                return list(dict.fromkeys(ids))
            params = params | {"pageToken": token}

    def videos(self, ids: list[str]) -> Iterator[VideoInfo]:
        for i in range(0, len(ids), 50):
            params = {"part": "snippet,contentDetails,status", "id": ",".join(ids[i : i + 50])}
            for v in self._get(f"{DATA}/videos", params).get("items", []):
                yield VideoInfo(
                    v["id"],
                    v["snippet"]["title"],
                    pacific_day(v["snippet"]["publishedAt"]),
                    iso_duration(v.get("contentDetails", {}).get("duration", "")),
                    v.get("status", {}).get("privacyStatus") == "public",
                )

    def check_analytics(self, day: date) -> None:
        """Fails with a clear reason if the Analytics API can't be used, even for a channel
        with no videos to ask about."""
        params = {"ids": "channel==MINE", "startDate": day.isoformat(), "endDate": day.isoformat()}
        self._get(ANALYTICS, params | {"metrics": "views"})

    def daily(self, video_id: str, start: date, end: date) -> list[tuple[date, dict[str, float]]]:
        """One row per Pacific day. The most recent days are missing until YouTube has them."""
        body = self._get(
            ANALYTICS,
            {
                "ids": "channel==MINE",
                "startDate": start.isoformat(),
                "endDate": end.isoformat(),
                "dimensions": "day",
                "metrics": ",".join(METRICS),
                "filters": f"video=={video_id}",
                "sort": "day",
            },
        )
        names = [h["name"] for h in body.get("columnHeaders", [])]
        out = []
        for row in body.get("rows") or []:
            cells = dict(zip(names, row, strict=True))
            values = {
                ours: round(float(cells[name]) * factor, 4)
                for name, (ours, factor) in METRICS.items()
                if cells.get(name) is not None
            }
            out.append((date.fromisoformat(cells["day"]), values))
        return out


def _reason(r: httpx.Response) -> str:
    try:
        error = r.json()["error"]
        for d in error.get("details", []):
            if d.get("reason"):
                found = str(d["reason"])
                break
        else:
            found = str(error["errors"][0]["reason"])
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return "unknown"
    return found if re.fullmatch(r"\w{1,60}", found) else "unknown"
