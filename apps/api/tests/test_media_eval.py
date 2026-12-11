"""2f evaluation: WER, span matching, per-item stats from real rows, and moment scoring."""

import json
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.eval import moments as moment_eval
from creatoros.main import app
from creatoros.media import evaluation
from creatoros.models import Clip, MediaAsset
from tests.helpers import signup
from tests.test_moments import Model, setup
from tests.test_moments import model as model


def test_word_errors_count_substitutions_deletions_and_insertions() -> None:
    e = evaluation.word_errors("the cat sat on the mat", "the cat sat on mat")
    assert (e.substitutions, e.deletions, e.insertions, e.reference_words) == (0, 1, 0, 6)
    e = evaluation.word_errors("Why are cities warmer?", "why are city's warmer now")
    assert (e.substitutions, e.deletions, e.insertions) == (1, 0, 1) and e.wer == 0.5
    assert evaluation.word_errors("It\u2019s fine.", "it's FINE").errors == 0
    assert evaluation.word_errors("", "noise").wer is None
    total = evaluation.add([evaluation.WordErrors(1, 0, 0, 10), evaluation.WordErrors(0, 1, 1, 10)])
    assert total.wer == pytest.approx(0.15)


def test_moments_match_one_to_one_by_overlap() -> None:
    assert evaluation.iou((0, 10), (5, 15)) == pytest.approx(5 / 15)
    detected = [(0.0, 20.0), (30.0, 50.0), (100.0, 120.0), (2.0, 18.0)]
    marked = [(1.0, 19.0), (35.0, 55.0), (200.0, 220.0)]
    m = evaluation.match(detected, marked, 0.5)
    # (0, 20) overlaps the first mark best (18/20 against 16/18), so (2, 18) is left over
    assert [(i, j) for i, j, _ in m.pairs] == [(0, 0), (1, 1)]
    assert (m.precision, m.recall) == (0.5, pytest.approx(2 / 3))
    assert m.f1 == pytest.approx(4 / 7)
    assert evaluation.match([], marked).precision is None
    assert evaluation.match(detected, marked, 0.95).f1 == 0.0


def test_marked_files_are_read_and_scored(tmp_path: Path) -> None:
    f = tmp_path / "marks.json"
    f.write_text(json.dumps({"media_id": "m1", "annotator": "AT", "marked": [
        {"start": "0:01", "end": "0:19"}, {"start": 35, "end": "0:55"}]}))  # fmt: skip
    media_id, spans, meta = moment_eval.load_marked(f)
    assert media_id == "m1" and spans == [(1.0, 19.0), (35.0, 55.0)]
    assert moment_eval.seconds("1:02:03.5") == 3723.5
    page = {"moments": [{"rank": 2, "start_seconds": 30, "end_seconds": 50},
                        {"rank": 1, "start_seconds": 0, "end_seconds": 20}]}  # fmt: skip
    detected = moment_eval.detected_spans(page)
    assert detected == [(0.0, 20.0), (30.0, 50.0)]
    result = moment_eval.score(detected, spans)
    at_half = next(r for r in result["rows"] if r["iou_threshold"] == 0.5)
    assert (at_half["matched"], at_half["precision"], at_half["recall"]) == (2, 1.0, 1.0)
    report = moment_eval.markdown(result, {**meta, "media_id": media_id})
    assert "| all | 0.5 | 2 | 2 | 2 | 100% | 100% | 100% |" in report
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"media_id": "m", "marked": [{"start": 5, "end": 4}]}))
    with pytest.raises(ValueError, match="ends before"):
        moment_eval.load_marked(bad)


def test_item_stats_from_corrections_decisions_and_approvals(model: Model, tmp_path: Path) -> None:
    acct = signup(TestClient(app), "stats@example.com")
    h = acct.headers
    m = setup(acct, tmp_path)
    assert acct.client.post(f"/media/{m['id']}/transcript", json={}, headers=h).status_code == 202
    url = f"/media/{m['id']}/moments"
    assert acct.client.post(url, json={"use_ai": False}, headers=h).status_code == 202
    clips = [x["clip"] for x in acct.client.get(url, headers=h).json()["moments"]]
    assert len(clips) >= 3

    empty = acct.client.get(f"/media/{m['id']}/stats", headers=h).json()
    assert empty["transcript"]["wer"] == 0.0 and empty["transcript"]["edited_wer"] is None
    assert empty["clips"]["acceptance_rate"] is None and empty["timing"]["approved"] == 0

    # Correct one segment: "Why are cities warmer at night?" was heard as below (2 errors).
    page = acct.client.get(f"/media/{m['id']}/transcript", headers=h).json()
    seg = next(s for s in page["segments"] if s["text"].startswith("Why are cities"))
    seg_url = f"/media/{m['id']}/transcript/segments/{seg['id']}"
    first = acct.client.patch(seg_url, json={"text": "Why are city is warmer at night?"}, headers=h)
    assert first.status_code == 200, first.text
    # The model's text is what the first edit replaced; a second edit fixes the first.
    second = acct.client.patch(
        seg_url, json={"text": "Why are cities warmer at night, really?"}, headers=h
    )
    assert second.status_code == 200
    for c, status in zip(clips[:3], ("approved", "approved", "rejected"), strict=True):
        assert (
            acct.client.patch(f"/clips/{c['id']}", json={"status": status}, headers=h).status_code
            == 200
        )

    s = acct.client.get(f"/media/{m['id']}/stats", headers=h).json()
    t = s["transcript"]
    assert t["edited_segments"] == 1 and t["untracked_edits"] == 0
    # reference "why are cities warmer at night really" vs original model text: 1 deletion
    assert (t["substitutions"], t["deletions"], t["insertions"]) == (0, 1, 0)
    assert t["edited_reference_words"] == 7 and t["edited_wer"] == pytest.approx(1 / 7)
    assert t["reference_words"] > 100 and 0 < t["wer"] < t["edited_wer"]
    c = s["clips"]
    assert c["decided"] == 3 and c["acceptance_rate"] == pytest.approx(2 / 3)
    assert c["by_status"]["approved"] == 2 and c["by_status"]["rejected"] == 1
    assert s["timing"]["approved"] == 2 and set(s["timing"]["to_approved_seconds"]) == {"1"}
    assert s["cost"]["ai_calls"] >= 1  # the transcription is recorded as usage
    assert s["cost"]["per_approved_clip_usd"] is not None

    # Time to approval is measured from when the item was added.
    with get_sessionmaker()() as db:
        set_tenant(db, acct.workspace_id)
        asset = db.get_one(MediaAsset, m["id"])
        asset.created_at = asset.created_at - timedelta(minutes=10)
        db.commit()
        approved = list(db.scalars(select(Clip).where(Clip.status == "approved")))
        assert len(approved) == 2
    later = acct.client.get(f"/media/{m['id']}/stats", headers=h).json()
    assert later["timing"]["to_approved_seconds"]["1"] >= 600
