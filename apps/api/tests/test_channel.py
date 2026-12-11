"""Channel imports from exported CSV files, and the numbers computed from them.
The CSVs here are synthetic test data, not real channel exports."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from creatoros.channels import metrics as M
from creatoros.channels import stats
from tests.helpers import Account, signup

HEADER = ",".join([
    "Content", "Video title", "Video publish time", "Duration", "Views", "Watch time (hours)",
    "Subscribers gained", "Subscribers", "Impressions", "Impressions click-through rate (%)",
    "Average view duration",
])  # fmt: skip
TOTALS = (
    "\ufeff"
    + HEADER
    + """
Total,,,,"6,600",660.5,70,60,"66,000",5.1,0:04:00
v1,First video,"Mar 3, 2026",612,"1,000",100,10,9,"10,000",4.5,0:04:10
v2,Second video,2026-03-10,0:08:05,"1,200",120.5,12,11,"12,000",5.0,0:03:50
v3,Third video,"Mar 17, 2026",400,900,90,8,7,,—,0:04:00
v4,Fourth video,"Mar 24, 2026",500,"1,500",150,20,18,"15,000",6.25,0:04:30
v5,Fifth video,"Mar 31, 2026",450,"1,100",110,10,9,"11,000",5.5%,0:03:40
v6,Sixth video,"Apr 7, 2026",480,900,90,10,6,"18,000",abc,0:04:05
"""
)


def _upload(c: TestClient, a: Account, content: str, name: str = "export.csv") -> dict:
    r = c.post("/channel/imports", headers=a.headers, json={"filename": name, "content": content})
    assert r.status_code == 201, r.text
    return r.json()


def _apply(c: TestClient, a: Account, imp: str, body: dict) -> tuple[int, dict]:
    r = c.post(f"/channel/imports/{imp}/apply", headers=a.headers, json=body)
    return r.status_code, r.json()


def test_parsing_is_strict_and_never_turns_blanks_into_zero() -> None:
    assert M.number("1,234", "count") == 1234
    assert M.number("5.5%", "percent") == 5.5
    assert M.number("", "count") is None and M.number("—", "percent") is None
    assert M.number("0:04:10", "seconds") == 250
    for bad, unit in (("abc", "count"), ("120", "percent"), ("-3", "hours"), ("nan", "count")):
        with pytest.raises(M.ParseError):
            M.number(bad, unit)  # type: ignore[arg-type]
    assert M.duration("1:02:03") == 3723 and M.duration("612") == 612
    assert M.day("Mar 3, 2026") == date(2026, 3, 3) == M.day("2026-03-03T10:00:00Z")
    with pytest.raises(M.ParseError):
        M.day("03/04/2026")  # March 4th or 3rd April: refused, not guessed
    headers = [
        "Content",
        "Video title",
        "Subscribers gained",
        "Subscribers",
        "Impressions",
        "Impressions click-through rate (%)",
        "Views",
    ]
    s = M.suggest(headers)
    assert s["subscribers_gained"] == "Subscribers gained" and s["subscribers_net"] == "Subscribers"
    assert s["impressions_ctr_percent"].startswith("Impressions click")
    assert s["impressions"] == "Impressions" and s["video_id"] == "Content"


def test_spread_needs_enough_videos() -> None:
    assert not stats.spread([1, 2, 3, 4]).enough and stats.spread([1, 2, 3, 4]).median is None
    s = stats.spread([1, 2, 3, 4, 5])
    assert (s.n, s.median, s.p25, s.p75, s.enough) == (5, 3, 2, 4, True)


def test_totals_file_is_mapped_imported_and_summarised(client: TestClient) -> None:
    a = signup(client, "ch1@example.com")
    imp = _upload(client, a, TOTALS)
    assert imp["status"] == "mapping" and imp["row_count"] == 7 and len(imp["sample"]) == 5
    m = imp["mapping"]
    assert m["video_id"] == "Content" and m["title"] == "Video title"
    assert m["views"] == "Views" and m["average_view_duration_seconds"] == "Average view duration"

    metrics = {k: v for k, v in m.items() if k in M.BY_KEY}
    body = {
        "mapping": {
            "video_id": "Content",
            "title": "Video title",
            "published": "Video publish time",
            "duration": "Duration",
            "metrics": metrics,
        }
    }
    code, out = _apply(client, a, imp["id"], body)
    assert code == 422 and "period" in out["detail"]  # totals need their period
    body |= {"period_start": "2026-03-01", "period_end": "2026-04-30"}
    code, out = _apply(client, a, imp["id"], body)
    assert code == 200, out
    assert out["status"] == "imported" and out["videos_matched"] == 6
    reasons = {(s["row"], s["reason"]) for s in out["skipped"]}
    assert (2, "a totals row, not a video") in reasons
    assert any(r == 8 and "abc" in why for r, why in reasons)  # bad CTR cell on v6
    assert out["skipped_count"] == 2
    # 6 videos x 7 metric columns, minus v3's blank impressions and CTR, minus v6's bad CTR
    assert out["values_imported"] == 6 * 7 - 3

    ov = client.get("/channel", headers=a.headers).json()
    assert ov["channel"]["connected"] is False and ov["min_n"] == 5
    v2 = next(v for v in ov["videos"] if v["external_id"] == "v2")
    assert v2["published_at"] == "2026-03-10" and v2["duration_seconds"] == 485
    values = {t["metric"]: t for t in v2["totals"]}
    assert values["views"]["value"] == 1200 and values["views"]["source"] == "user_import"
    assert values["views"]["filename"] == "export.csv"
    assert values["average_view_duration_seconds"]["value"] == 230
    groups = {g["metric"]: g for g in ov["totals"]}
    views = groups["views"]["spread"]
    assert views == {"n": 6, "median": 1050, "p25": 925, "p75": 1175, "enough": True}
    ctr = groups["impressions_ctr_percent"]["spread"]
    assert ctr["n"] == 4 and ctr["enough"] is False and ctr["median"] is None  # not enough data
    assert groups["views"]["period_start"] == "2026-03-01"

    # Re-applying with fewer metrics replaces this file's values; deleting removes them all.
    body["mapping"]["metrics"] = {"views": "Views"}
    code, out = _apply(client, a, imp["id"], body)
    assert code == 200 and out["values_imported"] == 6
    ov = client.get("/channel", headers=a.headers).json()
    assert {g["metric"] for g in ov["totals"]} == {"views"}
    assert client.delete(f"/channel/imports/{imp['id']}", headers=a.headers).status_code == 204
    ov = client.get("/channel", headers=a.headers).json()
    assert ov["totals"] == [] and len(ov["videos"]) == 6  # the catalogue stays


def test_mapping_mistakes_are_explained(client: TestClient) -> None:
    a = signup(client, "ch2@example.com")
    imp = _upload(client, a, TOTALS)["id"]
    period = {"period_start": "2026-03-01", "period_end": "2026-04-30"}
    cases = [
        ({"metrics": {"views": "Views"}}, "video ID"),
        ({"video_id": "Content", "metrics": {}}, "at least one metric"),
        ({"video_id": "Content", "metrics": {"views": "Nope"}}, "Not a column"),
        ({"video_id": "Content", "title": "Content", "metrics": {"views": "Views"}}, "once"),
        ({"video_id": "Content", "metrics": {"revenue": "Views"}}, "Unknown metric"),
    ]
    for mapping, words in cases:
        code, out = _apply(client, a, imp, {"mapping": mapping} | period)
        assert code == 422 and words in out["detail"], (mapping, out)
    future = (date.today() + timedelta(days=2)).isoformat()
    code, out = _apply(
        client,
        a,
        imp,
        {
            "mapping": {"video_id": "Content", "metrics": {"views": "Views"}},
            "period_start": "2026-01-01",
            "period_end": future,
        },
    )
    assert code == 422 and "future" in out["detail"]
    for bad in ("", "Only,a header\n", "A,A\n1,2\n"):
        r = client.post(
            "/channel/imports", headers=a.headers, json={"filename": "x.csv", "content": bad or " "}
        )
        assert r.status_code == 422, bad


def test_daily_file_compares_videos_at_the_same_age(client: TestClient) -> None:
    a = signup(client, "ch3@example.com")
    # Six videos published on different days; v6 is missing day 3, so it has no 7-day value.
    lines = ["Date;Video;Title;Views"]
    published = {}
    for i in range(1, 7):
        start = date(2026, 5, 1) + timedelta(days=3 * i)
        published[f"v{i}"] = start
        for d in range(10):
            if i == 6 and d == 3:
                continue
            lines.append(f"{(start + timedelta(days=d)).isoformat()};v{i};Video {i};{i * 10}")
    imp = _upload(client, a, "\n".join(lines) + "\n", "daily.csv")
    assert imp["mapping"]["date"] == "Date"
    code, out = _apply(
        client,
        a,
        imp["id"],
        {
            "mapping": {
                "date": "Date",
                "video_id": "Video",
                "title": "Title",
                "metrics": {"views": "Views"},
            }
        },
    )
    assert code == 200, out
    # Publish dates aren't in this file: no age comparison until they are known.
    ov = client.get("/channel", headers=a.headers).json()
    assert ov["totals"] == [] and all(g["spread"]["n"] == 0 for g in ov["ages"])
    pub = "Video;Published\n" + "".join(f"{k};{v.isoformat()}\n" for k, v in published.items())
    p = _upload(client, a, pub, "published.csv")
    # A file with only publish dates still needs a metric; use a separate totals import.
    code, out = _apply(
        client,
        a,
        p["id"],
        {
            "mapping": {"video_id": "Video", "published": "Published", "metrics": {}},
            "period_start": "2026-05-01",
            "period_end": "2026-05-31",
        },
    )
    assert code == 422
    with_views = "Video;Published;Views\n" + "".join(
        f"{k};{v.isoformat()};1\n" for k, v in published.items()
    )
    p = _upload(client, a, with_views, "published.csv")
    code, out = _apply(
        client,
        a,
        p["id"],
        {
            "mapping": {
                "video_id": "Video",
                "published": "Published",
                "metrics": {"views": "Views"},
            },
            "period_start": "2026-05-01",
            "period_end": "2026-05-31",
        },
    )
    assert code == 200, out
    ov = client.get("/channel", headers=a.headers).json()
    v1 = next(v for v in ov["videos"] if v["external_id"] == "v1")
    assert v1["daily_days"] == 10 and v1["at_age"] == {"views@7": 70}
    assert "views@7" not in next(v for v in ov["videos"] if v["external_id"] == "v6")["at_age"]
    ages = {g["age_days"]: g for g in ov["ages"]}
    assert ages[7]["spread"] == {"n": 5, "median": 210, "p25": 140, "p75": 280, "enough": True}
    assert ages[7]["videos_with_daily"] == 6
    assert ages[28]["spread"]["n"] == 0  # only 10 days of data
    # The same basis drives category comparisons; v6 (a missing day) is left out.
    c = client.get(
        "/channel/compare",
        headers=a.headers,
        params={"by": "length", "metric": "views", "age_days": 7},
    ).json()
    assert c["basis"] == "first 7 days after publishing" and c["videos"] == 5
    assert c["unlabelled"] == 5 and c["groups"] == []  # no durations in these files


def test_files_over_the_size_limit_are_refused(client: TestClient) -> None:
    a = signup(client, "ch4@example.com")
    r = client.post(
        "/channel/imports",
        headers=a.headers,
        json={"filename": "big.csv", "content": "a,b\n" + "1,2\n" * 600_000},
    )
    assert r.status_code == 422
