"""Thumbnails: candidate frames scored in code, and designs rendered and checked in code."""

import itertools
import uuid
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from creatoros import storage
from creatoros.main import app
from creatoros.thumbnails import design, frames
from tests.helpers import signup, upload
from tests.media_fixtures import make


def test_contrast_follows_wcag() -> None:
    assert design.contrast((255, 255, 255), (0, 0, 0)) == pytest.approx(21, abs=0.01)
    assert design.contrast((119, 119, 119), (255, 255, 255)) == pytest.approx(4.48, abs=0.02)


def test_frames_are_scored_and_spread_out() -> None:
    assert frames.exposure(5) == 0 and frames.exposure(250) == 0 and frames.exposure(125) == 1
    assert frames.sample_plan(600)[1] == frames.MAX_SAMPLES and frames.sample_plan(30)[1] == 30
    blank = np.zeros((2, 2, 3), np.uint8)
    items = [frames.Scored(t, blank, sharpness=s, brightness=125, face_share=f, face_score=0.9)
             for t, s, f in [(1, 10, 0), (1.5, 50, 0.3), (10, 30, 0), (20, 5, 0.25)]]  # fmt: skip
    frames.score(items)
    best = frames.pick(items, duration=24, keep=3)
    assert [b.t for b in best] == [1.5, 20, 10]  # 1.0 is too close to 1.5 and scores lower
    assert best[0].score > best[1].score > best[2].score


def _frame(color: tuple[int, int, int]) -> Image.Image:
    return Image.new("RGB", (1280, 720), color)


def test_render_and_checks() -> None:
    face = (0.6, 0.3, 0.2, 0.35)  # x, y, w, h shares of the frame
    good = design.render(_frame((40, 40, 40)), design.Design(text="Space is hard", position="left"),
                         face)  # fmt: skip
    assert good.image.size == (1280, 720)
    checks = {c.id: c for c in good.checks}
    assert all(c.ok for c in good.checks), checks
    # Too many words, too small, low contrast without an outline, covering the face.
    bad = design.render(
        _frame((200, 200, 200)),
        design.Design(text="one two three four five six", size=48, color="#DDDDDD",
                      outline=False, position="right"),
        face,
    )  # fmt: skip
    b = {c.id: c for c in bad.checks}
    assert not b["words"].ok and not b["contrast"].ok and not b["legibility"].ok
    assert not b["face_clear"].ok
    # Zooming in makes the face bigger; zooming away from it crops it out.
    near = design.render(_frame((40, 40, 40)), design.Design(zoom=1.6, focus_x=0.7, focus_y=0.45),
                         face)  # fmt: skip
    far = design.render(_frame((40, 40, 40)), design.Design(zoom=1.8, focus_x=0.0, focus_y=1.0),
                        face)  # fmt: skip

    def share(r: design.Rendered) -> float:
        detail = next(c for c in r.checks if c.id == "subject").detail
        return float(detail.split("%")[0].split()[-1])

    assert share(near) > 30
    assert any(c.id == "face_visible" and not c.ok for c in far.checks)
    plain = design.render(_frame((40, 40, 40)), design.Design(), None)
    assert [c.id for c in plain.checks] == ["subject"] and plain.checks[0].ok


def test_pick_frames_then_design_and_attach(tmp_path: Path) -> None:
    acct = signup(TestClient(app), "thumbs@example.com")
    c, h = acct.client, acct.headers
    video = make(tmp_path, "clip.mp4", seconds=20)
    file = upload(acct, "clip.mp4", video.read_bytes(), purpose="media")
    m = c.post("/media", json={"file_id": file["id"]}, headers=h).json()
    assert c.get(f"/media/{m['id']}", headers=h).json()["status"] == "ready"
    assert c.get(f"/media/{m['id']}/thumbnail-frames", headers=h).json()["status"] == "none"
    r = c.post(f"/media/{m['id']}/thumbnail-frames", headers=h)
    assert r.status_code == 202, r.text
    fs = c.get(f"/media/{m['id']}/thumbnail-frames", headers=h).json()
    assert fs["status"] == "ready", fs
    assert fs["samples"] == 20 and 1 <= len(fs["frames"]) <= frames.KEEP
    scores = [f["score"] for f in fs["frames"]]
    assert scores == sorted(scores, reverse=True)
    first = fs["frames"][0]
    assert first["measures"]["face_box"] is None  # the test pattern has no faces
    ts = sorted(f["t"] for f in fs["frames"])
    assert all(b - a >= 2 for a, b in itertools.pairwise(ts))

    body = {"name": "Bold", "frame_id": first["id"],
            "design": {"text": "Test pattern", "position": "bottom", "size": 160}}  # fmt: skip
    t = c.post(f"/media/{m['id']}/thumbnails", json=body, headers=h)
    assert t.status_code == 201, t.text
    t = t.json()
    assert {x["id"] for x in t["checks"]} == {"words", "contrast", "legibility", "subject"}
    key = storage.derived_key(uuid.UUID(acct.workspace_id), uuid.UUID(m["id"]),
                              f"thumbnails/{t['id']}.png")  # fmt: skip
    png = tmp_path / "t.png"
    storage.download_file(key, str(png))
    with Image.open(png) as img:
        assert img.size == (1280, 720) and img.format == "PNG"

    # Picking frames again replaces the candidates; the thumbnail keeps its own copy.
    assert c.post(f"/media/{m['id']}/thumbnail-frames", headers=h).status_code == 202
    again = {"name": "Bolder", "design": body["design"] | {"text": "Look"}}
    edited = c.put(f"/thumbnails/{t['id']}", headers=h, json=again)
    assert edited.status_code == 200, edited.text
    assert edited.json()["name"] == "Bolder" and edited.json()["frame_id"] is None

    with_art = {"name": "With art", "title": "A test", "thumbnail_id": t["id"]}
    pkg = c.post(f"/media/{m['id']}/packages", headers=h, json=with_art).json()
    assert pkg["thumbnail_id"] == t["id"] and pkg["thumbnail_url"]
    nope = c.post(f"/media/{m['id']}/packages", headers=h,
                  json={"name": "x", "title": "x", "thumbnail_id": str(uuid.uuid4())})  # fmt: skip
    assert nope.status_code == 404
    assert c.post(f"/media/{m['id']}/thumbnails", headers=h,
                  json={"name": "x", "design": {}}).status_code == 422  # no frame  # fmt: skip

    assert c.delete(f"/thumbnails/{t['id']}", headers=h).status_code == 204
    assert storage.head(key) is None
    listed = c.get(f"/media/{m['id']}/packages", headers=h).json()["packages"]
    assert listed[0]["thumbnail_id"] is None  # detached, not deleted


def test_audio_items_have_no_frames(tmp_path: Path) -> None:
    acct = signup(TestClient(app), "thumbs2@example.com")
    c, h = acct.client, acct.headers
    tone = make(tmp_path, "tone.wav")
    file = upload(acct, "tone.wav", tone.read_bytes(), purpose="media")
    m = c.post("/media", json={"file_id": file["id"]}, headers=h).json()
    r = c.post(f"/media/{m['id']}/thumbnail-frames", headers=h)
    assert r.status_code == 409 and "audio" in r.json()["detail"]
