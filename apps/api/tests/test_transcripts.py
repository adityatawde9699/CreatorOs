"""Transcripts: segmentation and timing-preserving edits in code; the job and API end to end
with a scripted transcriber; an opt-in live check of the local Whisper model."""

import os
import subprocess
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from creatoros.ai import factory
from creatoros.ai.providers import local_whisper
from creatoros.ai.types import TranscribedWord, TranscriptionRequest, TranscriptionResult
from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.jobs.errors import JobError
from creatoros.main import app
from creatoros.media import transcript as T
from creatoros.models import UsageRecord
from tests.helpers import Account, signup, upload
from tests.media_fixtures import make


def W(text: str, start: float, end: float, speaker: str | None = None) -> TranscribedWord:
    return TranscribedWord(text=text, start=start, end=end, speaker=speaker, confidence=0.9)


# --- pure logic ---------------------------------------------------------------------------


def test_segments_break_at_pauses_sentences_speakers_and_length() -> None:
    words = [
        W("Welcome", 0.0, 0.4), W("back.", 0.5, 0.9),  # sentence end, but under 2 s: keep going
        W("Today", 1.0, 1.3), W("we", 1.35, 1.5), W("test.", 1.6, 2.2),  # sentence end at 2.2 s
        W("Long", 2.3, 2.6), W("pause", 2.7, 3.0),
        W("after.", 4.0, 4.4),  # 1.0 s gap
        W("Hi", 4.5, 4.7, "B"),  # speaker change
    ]  # fmt: skip
    segs = T.segment(words)
    assert [s.text for s in segs] == [
        "Welcome back. Today we test.",
        "Long pause",
        "after.",
        "Hi",
    ]
    assert (segs[0].start, segs[0].end, segs[3].speaker) == (0.0, 2.2, "B")
    titles = [
        W("the", 0, 1),
        W("same", 1, 2),
        W("way", 2, 2.5),
        W("Mr.", 2.6, 3),
        W("Karker", 3.1, 3.5),
    ]
    assert [s.text for s in T.segment(titles)] == ["the same way Mr. Karker"]
    long = [W(f"w{i}", i * 0.5, i * 0.5 + 0.4) for i in range(100)]  # 50 s, no punctuation
    assert all(s.end - s.start <= T.MAX_SEGMENT_SECONDS for s in T.segment(long))
    assert sum(len(s.words) for s in T.segment(long)) == 100


def _words(*spec: tuple[str, float, float]) -> list[dict[str, Any]]:
    return [{"w": w, "s": s, "e": e, "p": 0.9} for w, s, e in spec]


def test_edits_keep_timing_of_unchanged_words() -> None:
    old = _words(("the", 1.0, 1.2), ("quick", 1.3, 1.6), ("brown", 1.7, 2.0), ("fox", 2.1, 2.4))
    same = T.realign(old, "the quick brown fox")
    assert same == old
    punct = T.realign(old, "The quick brown fox.")
    assert [(w["w"], w["s"], w.get("x")) for w in punct] == [
        ("The", 1.0, True), ("quick", 1.3, None), ("brown", 1.7, None), ("fox.", 2.1, True),
    ]  # fmt: skip
    replaced = T.realign(old, "the slow red fox")  # two words replace two: their span is shared
    assert [(w["w"], w["s"], w["e"]) for w in replaced] == [
        ("the", 1.0, 1.2), ("slow", 1.3, 1.65), ("red", 1.65, 2.0), ("fox", 2.1, 2.4),
    ]  # fmt: skip
    inserted = T.realign(old, "the quick little brown fox")
    assert [(w["w"], w["s"], w["e"]) for w in inserted][2] == ("little", 1.6, 1.7)
    deleted = T.realign(old, "the fox")
    assert [(w["w"], w["s"]) for w in deleted] == [("the", 1.0), ("fox", 2.1)]
    at_start = T.realign(old, "so the quick brown fox")
    assert at_start[0]["s"] == at_start[0]["e"] == 1.0  # inserted before the first word
    for result in (replaced, inserted, deleted, at_start):
        starts = [w["s"] for w in result]
        assert starts == sorted(starts) and all(w["s"] <= w["e"] for w in result)


def test_subtitle_formats() -> None:
    rows = [(0.0, 2.5, None, "Hello there."), (3661.25, 3663.0, "Ana", "Bye.")]
    assert T.srt(rows) == (
        "1\n00:00:00,000 --> 00:00:02,500\nHello there.\n\n"
        "2\n01:01:01,250 --> 01:01:03,000\nAna: Bye.\n"
    )
    assert T.vtt(rows).startswith("WEBVTT\n\n00:00:00.000 --> 00:00:02.500\nHello there.\n")
    assert "<v Ana>Bye." in T.vtt(rows)
    assert T.plain(rows) == "[0:00] Hello there.\n[1:01:01] Ana: Bye.\n"


def test_only_listed_whisper_models_can_be_loaded() -> None:
    with pytest.raises(JobError, match="Unknown Whisper model"):
        local_whisper.load("someone/else-repo")


# --- job and API with a scripted transcriber ----------------------------------------------

SCRIPT = [
    W("Cities", 0.2, 0.6), W("are", 0.65, 0.8), W("warmer", 0.85, 1.3), W("at", 1.35, 1.5),
    W("night.", 1.55, 2.1), W("Trees", 3.2, 3.6), W("cool", 3.65, 4.0), W("streets.", 4.05, 4.6),
]  # fmt: skip


class ScriptedWhisper:
    provider_id = "faster_whisper"

    def __init__(self) -> None:
        self.calls: list[TranscriptionRequest] = []
        self.audio: bytes = b""

    def transcribe(
        self, request: TranscriptionRequest, on_progress: Any = None
    ) -> TranscriptionResult:
        self.calls.append(request)
        self.audio = httpx.get(request.audio_url).content  # fetched like the real provider
        if on_progress:
            on_progress(0.5)
            on_progress(1.0)
        return TranscriptionResult(
            language="en", duration_seconds=6.0, words=SCRIPT, model="small (cpu)"
        )


@pytest.fixture
def whisper(monkeypatch: pytest.MonkeyPatch) -> ScriptedWhisper:
    fake = ScriptedWhisper()
    monkeypatch.setattr(factory, "build_transcriber", lambda spec: fake)
    return fake


@pytest.fixture(scope="module")
def media_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("asr")


def setup(acct: Account, media_dir: Path, name: str = "tone.wav") -> dict[str, Any]:
    acct.client.patch("/providers/settings", json={"ai_enabled": True}, headers=acct.headers)
    cfg = {"capability": "transcription", "provider": "faster_whisper", "model": "small"}
    r = acct.client.post("/providers/configs", json=cfg, headers=acct.headers)
    assert r.status_code == 201, r.text
    file = upload(
        acct,
        name,
        (
            make(media_dir, name) if name in ("tone.wav", "clip.mp4") else media_dir / name
        ).read_bytes(),
        purpose="media",
    )
    r = acct.client.post("/media", json={"file_id": file["id"]}, headers=acct.headers)
    m: dict[str, Any] = r.json()
    assert acct.client.get(f"/media/{m['id']}", headers=acct.headers).json()["status"] == "ready"
    return m


def test_transcribe_edit_retranscribe_and_export(whisper: ScriptedWhisper, media_dir: Path) -> None:
    acct = signup(TestClient(app), "host@example.com")
    m = setup(acct, media_dir)
    url = f"/media/{m['id']}/transcript"
    assert acct.client.get(url, headers=acct.headers).status_code == 404

    r = acct.client.post(url, json={"language": "en"}, headers=acct.headers)
    assert r.status_code == 202, r.text
    t = acct.client.get(url, headers=acct.headers).json()
    assert (t["status"], t["language"], t["word_count"], t["segment_count"]) == (
        "ready",
        "en",
        8,
        2,
    )
    assert (t["provider_name"], t["data_destination"]) == (
        "Whisper on this server (faster-whisper)",
        "This server: audio never leaves it",
    )
    assert whisper.audio[:4] == b"RIFF" and whisper.calls[0].language == "en"
    first, second = t["segments"]
    assert first["text"] == "Cities are warmer at night." and second["start_seconds"] == 3.2

    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(acct.workspace_id))
        usage = db.scalars(
            select(UsageRecord).where(UsageRecord.capability == "transcription")
        ).one()
        assert (usage.unit_type, usage.units, usage.cost_usd_estimate) == ("audio_seconds", 6, 0)

    # A correction keeps the timing of the words that didn't change.
    seg_url = f"{url}/segments/{first['id']}"
    r = acct.client.patch(
        seg_url, json={"text": "Cities are much warmer at night."}, headers=acct.headers
    )
    assert r.status_code == 200, r.text
    edited = r.json()
    assert edited["edited"] and edited["text"] == "Cities are much warmer at night."
    timing = {w["w"]: (w["s"], w["x"]) for w in edited["words"]}
    assert timing["Cities"] == (0.2, False) and timing["warmer"] == (0.85, False)
    assert timing["much"] == (0.8, True)  # inserted between "are" and "warmer"
    r = acct.client.patch(
        seg_url, json={"speaker": "Host", "set_speaker": True}, headers=acct.headers
    )
    assert r.json()["speaker"] == "Host"
    assert acct.client.patch(seg_url, json={"text": "  "}, headers=acct.headers).status_code == 400

    srt = acct.client.get(f"{url}/export?format=srt", headers=acct.headers)
    assert srt.status_code == 200 and 'filename="tone.srt"' in srt.headers["content-disposition"]
    assert srt.text.startswith(
        "1\n00:00:00,200 --> 00:00:02,100\nHost: Cities are much warmer at night.\n"
    )
    assert (
        "Trees cool streets."
        in acct.client.get(f"{url}/export?format=txt", headers=acct.headers).text
    )

    # Transcribing again would replace the correction: it has to be confirmed.
    again = acct.client.post(url, json={}, headers=acct.headers)
    assert again.status_code == 409 and "manual corrections" in again.json()["detail"]
    r = acct.client.post(url, json={"replace_edits": True}, headers=acct.headers)
    assert r.status_code == 202
    t = acct.client.get(url, headers=acct.headers).json()
    assert t["edited_at"] is None and t["segments"][0]["text"] == "Cities are warmer at night."
    assert whisper.calls[1].language is None  # detect


def test_transcription_needs_ai_and_a_provider(whisper: ScriptedWhisper, media_dir: Path) -> None:
    acct = signup(TestClient(app), "nokey@example.com")
    file = upload(acct, "tone.wav", make(media_dir, "tone.wav").read_bytes(), purpose="media")
    m = acct.client.post("/media", json={"file_id": file["id"]}, headers=acct.headers).json()
    url = f"/media/{m['id']}/transcript"
    acct.client.post(url, json={}, headers=acct.headers)
    t = acct.client.get(url, headers=acct.headers).json()
    assert t["status"] == "failed" and "turned off" in t["error"]
    acct.client.patch("/providers/settings", json={"ai_enabled": True}, headers=acct.headers)
    acct.client.post(url, json={}, headers=acct.headers)
    t = acct.client.get(url, headers=acct.headers).json()
    assert t["status"] == "failed" and "No transcription provider" in t["error"]
    assert not whisper.calls


def test_video_without_sound_cannot_be_transcribed(
    whisper: ScriptedWhisper, media_dir: Path
) -> None:
    silent = media_dir / "silent.mp4"
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
           "testsrc2=size=320x240:rate=25", "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
           str(silent)]  # fmt: skip
    subprocess.run(cmd, check=True)  # noqa: S603
    acct = signup(TestClient(app), "mute@example.com")
    m = setup(acct, media_dir, "silent.mp4")
    r = acct.client.post(f"/media/{m['id']}/transcript", json={}, headers=acct.headers)
    assert r.status_code == 409 and "no audio" in r.json()["detail"]


def test_viewers_read_but_cannot_transcribe_or_edit(
    whisper: ScriptedWhisper, media_dir: Path
) -> None:
    owner = signup(TestClient(app), "own@example.com")
    viewer = signup(TestClient(app), "view@example.com")
    m = setup(owner, media_dir)
    owner.client.post(f"/media/{m['id']}/transcript", json={}, headers=owner.headers)
    members = f"/workspaces/{owner.workspace_id}/members"
    owner.client.post(
        members, json={"email": viewer.email, "role": "viewer"}, headers=owner.headers
    )
    r = viewer.client.post(
        "/auth/switch-workspace", json={"workspace_id": owner.workspace_id}, headers=viewer.headers
    )
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    t = viewer.client.get(f"/media/{m['id']}/transcript", headers=h)
    assert t.status_code == 200
    seg = t.json()["segments"][0]["id"]
    assert viewer.client.post(f"/media/{m['id']}/transcript", json={}, headers=h).status_code == 403
    edit = viewer.client.patch(
        f"/media/{m['id']}/transcript/segments/{seg}", json={"text": "x"}, headers=h
    )
    assert edit.status_code == 403


@pytest.mark.skipif(
    os.environ.get("CREATOROS_LIVE_WHISPER") != "1",
    reason="opt-in: runs the real local Whisper model (set CREATOROS_LIVE_WHISPER=1)",
)
def test_live_local_whisper_transcribes_speech(tmp_path: Path) -> None:
    sample = Path("/usr/share/sounds/alsa/Front_Center.wav")
    wav = tmp_path / "speech.wav"
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-i", str(sample), "-ar", "16000", "-ac", "1",
           str(wav)]  # fmt: skip
    subprocess.run(cmd, check=True)  # noqa: S603
    import http.server
    import threading

    handler = lambda *a: http.server.SimpleHTTPRequestHandler(*a, directory=str(tmp_path))  # noqa: E731
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/speech.wav"
        result = local_whisper.LocalWhisper().transcribe(
            TranscriptionRequest(audio_url=url, model="small")
        )
    finally:
        server.shutdown()
    said = " ".join(w.text.lower().strip(".,") for w in result.words)
    assert "front" in said and "center" in said
    assert all(0 <= w.start <= w.end <= result.duration_seconds + 0.5 for w in result.words)


def test_local_whisper_accepts_only_known_models() -> None:
    from creatoros.ai.catalog import WHISPER_MODELS

    assert tuple(local_whisper.MODELS) == WHISPER_MODELS
    acct = signup(TestClient(app), "models@example.com")
    cfg = {"capability": "transcription", "provider": "faster_whisper", "model": "evil/repo"}
    r = acct.client.post("/providers/configs", json=cfg, headers=acct.headers)
    assert r.status_code == 400 and "large-v3-turbo" in r.json()["detail"]
    ok = acct.client.post("/providers/configs", json=cfg | {"model": "base"}, headers=acct.headers)
    assert ok.status_code == 201
    r = acct.client.patch(
        f"/providers/configs/{ok.json()['id']}", json={"model": "x"}, headers=acct.headers
    )
    assert r.status_code == 400
    catalog = acct.client.get("/providers/catalog", headers=acct.headers).json()
    spec = next(p for p in catalog if p["id"] == "faster_whisper")
    assert spec["models"] == list(WHISPER_MODELS) and spec["sends_data_to_third_party"] is False


def test_browsers_can_read_download_file_names() -> None:
    client = TestClient(app)
    origin = "http://localhost:3000"
    r = client.get("/health", headers={"Origin": origin})
    assert "content-disposition" in r.headers.get("access-control-expose-headers", "").lower()
