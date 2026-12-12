"""Vertical renders: captions, filter graphs, output checks, and the render job end to end
with real FFmpeg (scripted transcriber; no AI)."""

import subprocess
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from creatoros import storage
from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.main import app
from creatoros.media.probe import run_ffprobe
from creatoros.models import Clip
from creatoros.render import captions, graph, verify
from creatoros.render.settings import Rect, RenderSettings
from tests.helpers import signup, upload
from tests.test_moments import Model, setup
from tests.test_moments import model as model

W = captions.Word


# --- captions -----------------------------------------------------------------------------


def test_clip_words_are_retimed_from_the_clip_start_and_cleaned() -> None:
    words = [
        {"w": "before", "s": 1.0, "e": 1.5},
        {"w": "edge", "s": 1.8, "e": 2.3},
        {"w": "{\\b1}bold", "s": 2.4, "e": 2.9},
        {"w": "after", "s": 9.0, "e": 9.5},
    ]
    out = captions.clip_words(words, 2.0, 5.0)
    assert out == [W("edge", 0.0, 0.3), W("(/b1)bold", 0.4, 0.9)]


def test_cards_break_on_length_time_and_pauses() -> None:
    long = [W(f"word{i}", i * 0.3, i * 0.3 + 0.25) for i in range(8)]
    cards = captions.cards(long)
    assert all(sum(len(w.text) + 1 for w in c) - 1 <= captions.CARD_MAX_CHARS for c in cards)
    assert [w for c in cards for w in c] == long
    paused = captions.cards([W("one", 0, 0.3), W("two", 1.2, 1.5)])
    assert len(paused) == 2


def test_each_word_gets_an_event_with_only_that_word_highlighted() -> None:
    doc = captions.document([W("Why", 0.0, 0.3), W("now?", 0.35, 0.8)])
    events = [line for line in doc.splitlines() if line.startswith("Dialogue:")]
    assert len(events) == 2
    assert events[0].startswith("Dialogue: 0,0:00:00.00,0:00:00.35,")
    assert events[0].count(captions.HIGHLIGHT) == 1 and "Why{" in events[0]
    assert events[1].endswith(f"Why {{\\c{captions.HIGHLIGHT}}}now?{{\\c{captions.WHITE}}}")
    assert "PlayResX: 1080" in doc and f",{captions.BOTTOM_MARGIN},1" in doc
    centre = captions.document([W("x", 0, 1)], position="center")
    assert f",{captions.CENTER_MARGIN},1" in centre
    assert captions.stamp(3725.456) == "1:02:05.46"


# --- settings and graphs ------------------------------------------------------------------


def test_areas_must_stay_inside_the_frame() -> None:
    with pytest.raises(ValidationError):
        Rect(x=0.8, y=0, w=0.3, h=1)
    with pytest.raises(ValidationError):
        RenderSettings(background="red")


def test_filter_graphs_for_each_template() -> None:
    centre = graph.filter_graph(RenderSettings(focus_x=0.25), "/x/a'b:c.ass", 6.5)
    assert "*0.25':y=" in centre and "scale=1080:1920" in centre
    assert r"ass=filename='/x/a'\''b\:c.ass'" in centre
    assert "[0:a]volume=6.5dB,aresample=192000,alimiter=limit=0.7943:" in centre
    assert centre.endswith("aresample=48000[aout]")
    split = graph.filter_graph(RenderSettings(template="split", top_share=0.6), None, 0)
    assert "crop=1080:1152[top]" in split and "crop=1080:768[bottom]" in split
    assert "vstack" in split and "ass=" not in split
    audio = graph.filter_graph(RenderSettings(template="audio", background="#223344"), None, 0)
    assert audio.startswith("[0:a]asplit=2[wavesrc][asrc];color=c=0x223344:s=1080x1920")
    assert "[asrc]volume=0dB" in audio
    cmd = graph.render_command("in", "out.mp4", RenderSettings(), 12.5, 30, ass_path=None,
                               gain_db=3)  # fmt: skip
    assert cmd[cmd.index("-ss") + 1] == "12.5" and cmd[cmd.index("-t") + 1] == "30"
    assert "+faststart" in cmd and cmd[cmd.index("-ar") + 1] == "48000"


def test_gain_steps_toward_the_target_and_stop_when_close() -> None:
    assert graph.next_gain(0, -30.0) == 16.0
    assert graph.next_gain(16.0, -15.1) == 17.1  # the limiter took some back
    assert graph.next_gain(17.1, -14.1) is None
    assert graph.next_gain(30.0, -60.0) == graph.MAX_GAIN_DB
    with pytest.raises(ValueError, match="silent"):
        graph.next_gain(0, -120.0)


def test_loudness_reports_are_parsed() -> None:
    summary = "Summary:\n\n  Integrated loudness:\n    I:         -14.0 LUFS\n" \
        "  True peak:\n    Peak:       -1.6 dBFS\n"  # fmt: skip
    assert graph.parse_ebur128(summary) == (-14.0, -1.6)
    with pytest.raises(ValueError):
        graph.parse_ebur128("no summary here")


# --- output checks ------------------------------------------------------------------------


def _probe(**over: Any) -> dict[str, Any]:
    v = {"codec_type": "video", "codec_name": "h264", "width": 1080, "height": 1920,
         "pix_fmt": "yuv420p", "profile": "High", "avg_frame_rate": "30/1"}  # fmt: skip
    a = {"codec_type": "audio", "codec_name": "aac", "sample_rate": "48000", "channels": 2}
    v.update(over.get("video", {}))
    a.update(over.get("audio", {}))
    return {"streams": [v, a], "format": {"duration": str(over.get("duration", 20.0))}}


def test_render_checks_reject_wrong_files() -> None:
    assert verify.check(_probe(), (-14.2, -1.8), 20.0)["loudness_lufs"] == -14.2
    bad = [
        (_probe(video={"width": 1920, "height": 1080}), (-14.0, -2.0), "1080x1920"),
        (_probe(audio={"channels": 1}), (-14.0, -2.0), "stereo"),
        (_probe(duration=17.0), (-14.0, -2.0), "lasts"),
        (_probe(), (-17.0, -2.0), "loudness"),
        (_probe(), (-14.0, -0.2), "peaks"),
    ]
    for data, loud, msg in bad:
        with pytest.raises(verify.RenderCheckError, match=msg):
            verify.check(data, loud, 20.0)


# --- the job, end to end ------------------------------------------------------------------


def _ffprobe_render(render_id: str, key_ws: str, asset_id: str, tmp: Path) -> dict[str, Any]:
    out = tmp / f"{render_id}.mp4"
    key = storage.derived_key(uuid.UUID(key_ws), uuid.UUID(asset_id), f"renders/{render_id}.mp4")
    storage.download_file(key, str(out))
    assert verify.moov_before_mdat(str(out))
    return run_ffprobe(str(out))


def test_render_an_audio_clip_with_waveform_and_captions(model: Model, tmp_path: Path) -> None:
    acct = signup(TestClient(app), "renderer@example.com")
    h = acct.headers
    m = setup(acct, tmp_path)
    assert acct.client.post(f"/media/{m['id']}/transcript", json={}, headers=h).status_code == 202
    url = f"/media/{m['id']}/moments"
    assert acct.client.post(url, json={"use_ai": False}, headers=h).status_code == 202
    clip = acct.client.get(url, headers=h).json()["moments"][0]["clip"]

    wrong = acct.client.post(f"/clips/{clip['id']}/renders", json={}, headers=h)
    assert wrong.status_code == 409 and "audio only" in wrong.json()["detail"]
    r = acct.client.post(f"/clips/{clip['id']}/renders", json={"template": "audio"}, headers=h)
    assert r.status_code == 202, r.text
    listing = acct.client.get(f"/clips/{clip['id']}/renders", headers=h).json()
    assert {t["id"] for t in listing["templates"]} == {"face", "center", "blur", "split", "audio"}
    done = listing["renders"][0]
    assert done["status"] == "ready", done
    meta = done["meta"]
    length = round(clip["end_seconds"] - clip["start_seconds"], 3)
    assert meta["width"] == 1080 and meta["height"] == 1920 and meta["faststart"] is True
    assert abs(meta["duration_seconds"] - length) <= 0.2
    assert abs(meta["loudness_lufs"] + 14) <= 1 and meta["true_peak_dbtp"] <= -1
    assert meta["caption_words"] > 5
    data = _ffprobe_render(done["id"], acct.workspace_id, m["id"], tmp_path)
    codecs = {s["codec_type"]: s for s in data["streams"]}
    assert (codecs["video"]["width"], codecs["video"]["height"]) == (1080, 1920)
    assert codecs["audio"]["sample_rate"] == "48000"
    link = acct.client.get(f"/renders/{done['id']}/url", headers=h).json()
    assert "vertical.mp4" in link["url"] and link["expires_in_seconds"] > 0
    # A still of the output is stored beside it and offered as a short-lived link.
    assert done["poster_url"] and "poster.jpg" in done["poster_url"]
    poster_key = storage.derived_key(
        uuid.UUID(acct.workspace_id), uuid.UUID(m["id"]), f"renders/{done['id']}.jpg"
    )
    still = tmp_path / "poster.jpg"
    storage.download_file(poster_key, str(still))
    pv = run_ffprobe(str(still))["streams"][0]
    assert (pv["codec_name"], pv["width"], pv["height"]) == ("mjpeg", 270, 480)

    rejected = acct.client.patch(f"/clips/{clip['id']}", json={"status": "rejected"}, headers=h)
    assert rejected.status_code == 200
    no = acct.client.post(f"/clips/{clip['id']}/renders", json={"template": "audio"}, headers=h)
    assert no.status_code == 409 and "rejected" in no.json()["detail"]
    assert acct.client.delete(f"/renders/{done['id']}", headers=h).status_code == 204
    assert acct.client.get(f"/renders/{done['id']}/url", headers=h).status_code == 404
    assert storage.head(poster_key) is None


def test_render_a_video_clip_centre_cropped_with_captions(model: Model, tmp_path: Path) -> None:
    acct = signup(TestClient(app), "vertical@example.com")
    h = acct.headers
    setup(acct, tmp_path)  # providers
    video = tmp_path / "talk.mp4"
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
           "-f", "lavfi", "-i", "testsrc2=size=480x270:rate=15:duration=40",
           "-f", "lavfi", "-i", "anoisesrc=color=pink:amplitude=0.05:seed=3:d=40",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "38", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-shortest", str(video)]  # fmt: skip
    subprocess.run(cmd, check=True)  # noqa: S603
    file = upload(acct, "talk.mp4", video.read_bytes(), purpose="media")
    m = acct.client.post("/media", json={"file_id": file["id"]}, headers=h).json()
    assert acct.client.get(f"/media/{m['id']}", headers=h).json()["status"] == "ready"
    assert acct.client.post(f"/media/{m['id']}/transcript", json={}, headers=h).status_code == 202
    with get_sessionmaker()() as db:
        set_tenant(db, acct.workspace_id)
        clip = Clip(
            workspace_id=uuid.UUID(acct.workspace_id),
            asset_id=uuid.UUID(m["id"]),
            start_seconds=30.15,
            end_seconds=38.9,
        )
        db.add(clip)
        db.commit()
        clip_id = str(clip.id)

    for body in ({"focus_x": 0.2}, {"template": "split", "captions": False}, {"template": "face"}):
        r = acct.client.post(f"/clips/{clip_id}/renders", json=body, headers=h)
        assert r.status_code == 202, r.text
    renders = acct.client.get(f"/clips/{clip_id}/renders", headers=h).json()["renders"]
    assert [x["status"] for x in renders] == ["ready", "ready", "ready"], renders
    face, split, centre = renders
    # The test pattern has no faces: the face layout falls back to a centre crop and says so.
    tracking = face["meta"]["face_tracking"]
    assert tracking["fallback_to_centre"] is True and tracking["samples_with_face"] == 0
    assert tracking["samples"] == 53  # 8.75 s at 6 per second
    assert centre["meta"]["caption_words"] == 20  # "Why are cities ... back slowly." (6 + 14)
    assert split["meta"]["caption_words"] == 0
    for done in renders:
        data = _ffprobe_render(done["id"], acct.workspace_id, m["id"], tmp_path)
        v = next(s for s in data["streams"] if s["codec_type"] == "video")
        assert (v["codec_name"], v["width"], v["height"]) == ("h264", 1080, 1920)
        assert abs(float(data["format"]["duration"]) - 8.75) <= 0.2
