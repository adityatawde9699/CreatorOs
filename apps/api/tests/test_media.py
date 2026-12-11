"""Media ingestion: ffprobe validation and derived files, on real media through real storage."""

import json
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from creatoros import storage
from creatoros.config import get_settings
from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.main import app
from creatoros.media import commands, probe, runner, waveform
from creatoros.models import MediaDerivative
from tests.helpers import Account, mp4_like, signup, upload
from tests.media_fixtures import FORMATS, make, make_rotated

ALL_VIDEO = {"proxy", "audio", "waveform", "sprite", "poster"}
ALL_AUDIO = {"proxy", "audio", "waveform"}


@pytest.fixture(scope="module")
def media_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("media")


@pytest.fixture
def acct() -> Account:
    return signup(TestClient(app), "editor@example.com")


def add_media(acct: Account, path: Path) -> dict[str, Any]:
    file = upload(acct, path.name, path.read_bytes(), purpose="media")
    assert file["status"] == "verified", file
    r = acct.client.post("/media", json={"file_id": file["id"]}, headers=acct.headers)
    assert r.status_code == 201, r.text
    detail: dict[str, Any] = acct.client.get(
        f"/media/{r.json()['id']}", headers=acct.headers
    ).json()
    return detail


def fetch(acct: Account, media_id: str, kind: str) -> bytes:
    r = acct.client.get(f"/media/{media_id}/derivatives/{kind}", headers=acct.headers)
    assert r.status_code == 200, r.text
    got = httpx.get(r.json()["url"])
    assert got.status_code == 200
    return got.content


def ffprobe_bytes(data: bytes, tmp: Path, name: str) -> dict[str, Any]:
    path = tmp / name
    path.write_bytes(data)
    return probe.run_ffprobe(str(path))


# --- pure functions -------------------------------------------------------------------------


def test_fit_keeps_aspect_with_even_sides_and_never_upscales() -> None:
    assert commands.fit(1920, 1080, short_side=720) == (1280, 720)
    assert commands.fit(1080, 1920, short_side=720) == (720, 1280)
    assert commands.fit(640, 360, short_side=720) == (640, 360)
    assert commands.fit(1001, 563, short_side=720) == (1000, 562)


def test_proxy_command_maps_first_streams_and_tolerates_missing_audio() -> None:
    p = probe.Probe(kind="video", duration_seconds=10, container="mp4", width=3840, height=2160)
    cmd = commands.proxy("in", "out.mp4", p)
    assert cmd[-1] == "out.mp4" and "-progress" in cmd
    assert cmd[cmd.index("-vf") + 1] == "scale=1280:720:flags=bicubic,setsar=1"
    assert "0:a:0?" in cmd and "+faststart" in cmd and "libx264" in cmd
    audio = commands.proxy("in", "out.m4a", probe.Probe("audio", 10, "mp3", audio_codec="mp3"))
    assert "-vn" in audio and "libx264" not in audio


def test_sprite_layout_caps_frames_and_reads_keyframes_only_when_sparse() -> None:
    hour = commands.sprite_layout(3600, 1920, 1080)
    assert (hour.interval, hour.count, hour.columns, hour.rows) == (36, 100, 10, 10)
    assert (hour.cell_width, hour.cell_height) == (160, 90)
    assert "-skip_frame" in commands.sprite("p", "s.jpg", hour)
    short = commands.sprite_layout(6, 1080, 1920)
    assert (short.interval, short.count, short.cell_width, short.cell_height) == (1, 6, 90, 160)
    assert "-skip_frame" not in commands.sprite("p", "s.jpg", short)


def test_probe_interpretation() -> None:
    cover_art = {
        "format": {"format_name": "mp3", "duration": "12.5"},
        "streams": [
            {"codec_type": "audio", "codec_name": "mp3", "sample_rate": "44100", "channels": 2},
            {"codec_type": "video", "codec_name": "mjpeg", "width": 500, "height": 500,
             "disposition": {"attached_pic": 1}},
        ],
    }  # fmt: skip
    p = probe.interpret(cover_art, max_duration_seconds=3600)
    assert (p.kind, p.audio_codec, p.sample_rate, p.width) == ("audio", "mp3", 44100, None)
    rotated = {
        "format": {"format_name": "mov", "duration": "3"},
        "streams": [{"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080,
                     "avg_frame_rate": "30000/1001", "side_data_list": [{"rotation": -90}]}],
    }  # fmt: skip
    r = probe.interpret(rotated, max_duration_seconds=3600)
    assert (r.width, r.height, r.rotation, r.frame_rate) == (1080, 1920, 270, 29.97)
    assert any("No audio" in w for w in r.warnings)
    with pytest.raises(probe.ProbeError, match="no video or audio"):
        probe.interpret({"format": {"duration": "3"}, "streams": []}, max_duration_seconds=60)
    with pytest.raises(probe.ProbeError, match="1-hour limit"):
        probe.interpret(cover_art | {"format": {"duration": "4000"}}, max_duration_seconds=3600)
    with pytest.raises(probe.ProbeError, match="duration"):
        probe.interpret({"format": {}, "streams": cover_art["streams"]}, max_duration_seconds=60)


def test_waveform_peaks_follow_the_signal(media_dir: Path) -> None:
    wav = media_dir / "peaks.wav"
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
           "sine=frequency=200:sample_rate=16000", "-af", "volume=enable='gte(t,1)':volume=0",
           "-t", "2", "-ac", "1", "-c:a", "pcm_s16le", str(wav)]  # fmt: skip
    subprocess.run(cmd, check=True)  # noqa: S603
    w = waveform.peaks(str(wav))
    assert (w["length"], w["samples_per_pixel"], w["bits"]) == (40, 800, 8)
    loud = [w["data"][2 * i + 1] for i in range(20)]
    quiet = [w["data"][2 * i + 1] for i in range(20, 40)]
    # The filter switches on audio-frame boundaries, so allow one bucket of overlap.
    assert min(loud) > 10 and max(quiet[1:]) == 0


def test_runner_reports_progress_stops_on_cancel_and_hides_paths(tmp_path: Path) -> None:
    long = ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-progress", "pipe:1",
            "-re", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25", "-t", "120",
            "-f", "null", "-"]  # fmt: skip

    class Stop(Exception):
        pass

    def cancel(_: float) -> None:
        raise Stop

    started = time.monotonic()
    with pytest.raises(Stop):
        runner.run(long, duration=120, on_progress=cancel, timeout_seconds=60)
    assert time.monotonic() - started < 10  # killed, not run to the end
    secret = str(tmp_path / "private-name.mp4")
    with pytest.raises(runner.FFmpegError) as err:
        runner.run(["ffmpeg", "-loglevel", "error", "-i", secret, "x.mp4"], duration=1,
                   timeout_seconds=30)  # fmt: skip
    assert "private-name" not in str(err.value)


# --- end to end through the API, jobs and storage -------------------------------------------


@pytest.mark.parametrize("name", sorted(FORMATS))
def test_every_advertised_format_is_processed_and_verified(
    name: str, acct: Account, media_dir: Path, tmp_path: Path
) -> None:
    src = make(media_dir, name)
    m = add_media(acct, src)
    assert m["status"] == "ready", m
    kinds = {d["kind"] for d in m["derivatives"]}
    assert abs(m["duration_seconds"] - 6.0) < 0.1
    proxy = ffprobe_bytes(fetch(acct, m["id"], "proxy"), tmp_path, "proxy")
    codecs = {s["codec_type"]: s for s in proxy["streams"]}
    assert codecs["audio"]["codec_name"] == "aac"
    assert abs(float(proxy["format"]["duration"]) - 6.0) < 0.5
    wav = ffprobe_bytes(fetch(acct, m["id"], "audio"), tmp_path, "audio.wav")["streams"][0]
    assert (wav["codec_name"], wav["sample_rate"], wav["channels"]) == ("pcm_s16le", "16000", 1)
    peaks = json.loads(fetch(acct, m["id"], "waveform"))
    assert abs(peaks["length"] - 120) <= 2
    if m["kind"] == "video":
        assert kinds == ALL_VIDEO
        assert (m["width"], m["height"]) == (640, 360)
        v = codecs["video"]
        assert (v["codec_name"], v["width"], v["height"]) == ("h264", 640, 360)
        sprite = ffprobe_bytes(fetch(acct, m["id"], "sprite"), tmp_path, "s.jpg")["streams"][0]
        meta = next(d["meta"] for d in m["derivatives"] if d["kind"] == "sprite")
        assert (sprite["width"], sprite["height"]) == (meta["width"], meta["height"])
        assert m["poster_url"]
    else:
        assert kinds == ALL_AUDIO
        assert m["width"] is None and "video" not in codecs
        r = acct.client.get(f"/media/{m['id']}/derivatives/sprite", headers=acct.headers)
        assert r.status_code == 404


def test_portrait_phone_video_keeps_its_orientation(
    acct: Account, media_dir: Path, tmp_path: Path
) -> None:
    m = add_media(acct, make_rotated(media_dir))
    assert m["status"] == "ready" and (m["width"], m["height"]) == (360, 640)
    proxy = ffprobe_bytes(fetch(acct, m["id"], "proxy"), tmp_path, "p.mp4")
    v = next(s for s in proxy["streams"] if s["codec_type"] == "video")
    assert (v["width"], v["height"]) == (360, 640)


def test_a_file_that_is_not_really_media_fails_with_a_readable_reason(acct: Account) -> None:
    file = upload(acct, "fake.mp4", mp4_like(4096), purpose="media")
    assert file["status"] == "verified"  # the header sniff passes; ffprobe does not
    r = acct.client.post("/media", json={"file_id": file["id"]}, headers=acct.headers)
    m = acct.client.get(f"/media/{r.json()['id']}", headers=acct.headers).json()
    assert m["status"] == "failed"
    assert m["error"] == "This file could not be read as video or audio."
    assert m["derivatives"] == []


def test_only_media_files_and_writers(acct: Account) -> None:
    doc = upload(acct, "notes.txt", b"hello")
    r = acct.client.post("/media", json={"file_id": doc["id"]}, headers=acct.headers)
    assert r.status_code == 400 and "video and audio" in r.json()["detail"]


def test_reprocess_rename_and_remove(acct: Account, media_dir: Path) -> None:
    m = add_media(acct, make(media_dir, "tone.m4a"))
    again = acct.client.post(f"/media/{m['id']}/reprocess", headers=acct.headers)
    assert again.status_code == 202
    after = acct.client.get(f"/media/{m['id']}", headers=acct.headers).json()
    assert after["status"] == "ready" and after["ingest_job_id"] != m["ingest_job_id"]
    assert {d["kind"] for d in after["derivatives"]} == ALL_AUDIO
    r = acct.client.patch(f"/media/{m['id']}", json={"title": "Episode 1"}, headers=acct.headers)
    assert r.json()["title"] == "Episode 1"
    # The original can't be deleted while a media item uses it.
    r = acct.client.delete(f"/files/{m['file_id']}", headers=acct.headers)
    assert r.status_code == 409
    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(acct.workspace_id))
        keys = [d.storage_key for d in db.query(MediaDerivative).all()]
    assert keys and all(storage.head(k) for k in keys)
    assert acct.client.delete(f"/media/{m['id']}", headers=acct.headers).status_code == 204
    assert all(storage.head(k) is None for k in keys)  # derived files deleted
    assert acct.client.get(f"/files/{m['file_id']}", headers=acct.headers).status_code == 200
    assert acct.client.delete(f"/files/{m['file_id']}", headers=acct.headers).status_code == 204


def test_derived_files_count_towards_the_storage_limit(
    acct: Account, media_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    m = add_media(acct, make(media_dir, "clip.mp4"))
    derived = sum(d["size_bytes"] for d in m["derivatives"])
    limit = m["size_bytes"] + derived + 100
    monkeypatch.setattr(get_settings(), "max_workspace_storage_bytes", limit)
    body = {"filename": "more.mp4", "size_bytes": 150, "purpose": "media"}
    r = acct.client.post("/files/uploads", json=body, headers=acct.headers)
    assert r.status_code == 400 and "limit" in r.json()["detail"]
    body["size_bytes"] = 50
    assert acct.client.post("/files/uploads", json=body, headers=acct.headers).status_code == 201


def test_outputs_that_do_not_match_are_rejected(media_dir: Path) -> None:
    from creatoros.jobs.handlers.media import VerifyError, _verify

    clip = make(media_dir, "clip.mp4")
    src = probe.probe(str(clip), max_duration_seconds=3600)
    # The original is 640x360 at 6 s: as a "proxy" it passes; a 4 s or audio-only file does not.
    assert _verify("proxy", str(clip), src, {})["width"] == 640
    longer = probe.Probe(**{**src.__dict__, "duration_seconds": 10.0})
    with pytest.raises(VerifyError, match="duration"):
        _verify("proxy", str(clip), longer, {})
    with pytest.raises(VerifyError, match="16 kHz"):
        _verify("audio", str(clip), src, {})
    with pytest.raises(VerifyError, match="AAC"):  # Opus audio, VP9 video
        _verify("proxy", str(make(media_dir, "clip.webm")), src, {})
    with pytest.raises(VerifyError, match="waveform"):
        _verify("waveform", "", src, {"length": 60})


def test_playback_links_outlive_download_links(acct: Account, media_dir: Path) -> None:
    m = add_media(acct, make(media_dir, "tone.wav"))
    ttl = {
        k: acct.client.get(f"/media/{m['id']}/derivatives/{k}", headers=acct.headers).json()[
            "expires_in_seconds"
        ]
        for k in ("proxy", "audio")
    }
    assert ttl == {"proxy": 3 * 3600, "audio": 300}
