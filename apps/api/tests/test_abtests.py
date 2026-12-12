"""Records of YouTube Studio A/B tests: entered by hand, validated against what Studio does."""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from creatoros.main import app
from creatoros.media.service import MediaError
from creatoros.packaging import abtests
from tests.helpers import signup, upload
from tests.media_fixtures import make

D = date(2026, 11, 1)


def test_results_are_checked() -> None:
    ok = abtests.check_result
    ok(2, None, None, None, D, None)  # still running
    ok(3, "winner", 1, [30, 45.2, 24.8], D, D + timedelta(days=9))
    ok(2, "inconclusive", None, [50.4, 49.6], D, D + timedelta(days=14))
    bad = [
        ((2, "winner", None, None, D, D), "which option won"),
        ((2, "winner", 0, [40, 60], D, D), "largest watch time share"),
        ((2, "performed_same", 0, None, D, D), "Only a test with a winner"),
        ((2, "inconclusive", None, [40, 40], D, D), "add up to 80%"),
        ((2, "inconclusive", None, [50, 50, 0], D, D), "each of the 2"),
        ((2, "winner", 0, None, D, None), "date the test ended"),
        ((2, None, 0, None, D, None), "outcome YouTube showed"),
        ((2, None, None, None, datetime.now(UTC).date() + timedelta(days=1), None), "future"),
        ((2, "inconclusive", None, None, D, D - timedelta(days=1)), "between"),
    ]
    for args, words in bad:
        with pytest.raises(MediaError, match=words):
            ok(*args)


def test_record_a_test_and_its_outcome(tmp_path: Path) -> None:
    acct = signup(TestClient(app), "ab@example.com")
    c, h = acct.client, acct.headers
    tone = make(tmp_path, "tone.wav")
    file = upload(acct, "tone.wav", tone.read_bytes(), purpose="media")
    mid = c.post("/media", json={"file_id": file["id"]}, headers=h).json()["id"]
    pk = [
        c.post(f"/media/{mid}/packages", headers=h, json={"name": n, "title": t}).json()["id"]
        for n, t in (
            ("A", "Why cities stay warm"),
            ("B", "The heat island, explained"),
            ("C", "Trees beat asphalt"),
        )
    ]
    body = {"kind": "title", "package_ids": pk[:2], "started_on": "2026-11-01"}
    r = c.post(f"/media/{mid}/ab-tests", headers=h, json=body)
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["outcome"] is None and t["source"] == "user_import"
    assert [v["title"] for v in t["variants"]] == [
        "Why cities stay warm",
        "The heat island, explained",
    ]
    done = body | {
        "ended_on": "2026-11-10",
        "outcome": "winner",
        "winner": 1,
        "watch_time_shares": [41.5, 58.5],
    }
    r = c.put(f"/ab-tests/{t['id']}", headers=h, json=done)
    assert r.status_code == 200 and r.json()["days"] == 10 and r.json()["winner"] == 1
    assert (
        c.post(
            f"/media/{mid}/ab-tests", headers=h, json=body | {"package_ids": [pk[0]]}
        ).status_code
        == 422
    )
    assert (
        c.post(
            f"/media/{mid}/ab-tests", headers=h, json=body | {"package_ids": [pk[0], pk[0]]}
        ).status_code
        == 422
    )
    other = signup(TestClient(app), "ab2@example.com")
    foreign = c.post(
        f"/media/{mid}/ab-tests",
        headers=h,
        json=body | {"package_ids": [pk[0], "00000000-0000-0000-0000-000000000000"]},
    )
    assert foreign.status_code == 404
    assert len(c.get(f"/media/{mid}/ab-tests", headers=h).json()["tests"]) == 1
    assert other.client.get(f"/media/{mid}/ab-tests", headers=other.headers).status_code == 404
    assert c.delete(f"/ab-tests/{t['id']}", headers=h).status_code == 204
