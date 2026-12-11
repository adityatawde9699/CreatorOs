"""Moment detection: each signal and the selection in code, loudness measured by FFmpeg on a
real file, and the job and API end to end with a scripted transcriber and model."""

import itertools
import json
import subprocess
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select

from creatoros.ai import factory
from creatoros.ai.types import (
    LLMRequest,
    LLMResult,
    TokenUsage,
    TranscribedWord,
    TranscriptionRequest,
    TranscriptionResult,
)
from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.main import app
from creatoros.models import UsageRecord
from creatoros.moments import content, features, review, scoring, topics
from creatoros.moments.settings import DetectionSettings
from tests.helpers import Account, signup, upload

# A short interview: (start, end, text). A question at 30 s answered until 48 s, then a
# loud exclamation at 50-52 s that the audio below makes 20 dB louder.
SCRIPT = [
    (0.0, 4.5, "Welcome back to the show about cities and weather."),
    (5.5, 9.8, "Today my guest studies how streets hold on to heat."),
    (10.6, 14.9, "Thanks for having me, it is good to be here."),
    (15.8, 19.7, "Let us start with the basics of your field."),
    (20.5, 24.6, "Most of my work happens on summer nights in town."),
    (25.4, 29.2, "We carry sensors around on bicycles after dark."),
    (30.4, 33.0, "Why are cities warmer at night?"),
    (33.6, 38.9, "Because asphalt and brick soak up sunlight all day and give it back slowly."),
    (39.4, 43.8, "Buildings also block the wind and trap the warm air between them."),
    (44.3, 48.0, "So the city cools down hours later than the fields around it."),
    (49.5, 54.0, "That is the urban heat island effect!"),
    (55.0, 59.5, "And trees are the cheapest way to fight it."),
    (60.3, 64.8, "A street with full shade can be several degrees cooler."),
    (65.6, 69.9, "We measured that again and again on our rides."),
    (70.8, 74.6, "Thanks again for coming on the show today."),
    (75.4, 79.0, "Goodbye everyone and see you next week."),
]  # fmt: skip


def words_of(script: list[tuple[float, float, str]]) -> list[TranscribedWord]:
    out = []
    for start, end, text in script:
        tokens = text.split()
        step = (end - start) / len(tokens)
        for k, token in enumerate(tokens):
            s = round(start + k * step, 3)
            out.append(
                TranscribedWord(text=token, start=s, end=round(s + step * 0.9, 3), confidence=0.9)
            )
    return out


def sentences(script: list[tuple[float, float, str]]) -> list[features.Sentence]:
    rows = [
        SimpleNamespace(start_seconds=s, end_seconds=e, text=t, words=[{"w": w} for w in t.split()])
        for s, e, t in script
    ]
    return features.sentences(rows)


# --- signals and selection in code --------------------------------------------------------


def test_candidates_cover_whole_sentences_within_the_length_limits() -> None:
    items = sentences(SCRIPT)
    found = scoring.candidates(items, DetectionSettings(min_seconds=15, max_seconds=30))
    assert found and all(15 <= c.duration <= 30 for c in found)
    assert all(c.start == items[c.first].start and c.end == items[c.last].end for c in found)
    with pytest.raises(ValidationError):
        DetectionSettings(min_seconds=30, max_seconds=32)
    with pytest.raises(ValidationError):
        DetectionSettings(weights={k: 0 for k in scoring.LOUDNESS_ONLY | {"content", "qa",
                          "emphasis", "topic", "keywords"}})  # fmt: skip
    assert DetectionSettings(keywords=[" Heat  island ", "heat island", ""]).keywords == [
        "Heat island"
    ]


def test_question_answer_keyword_and_emphasis_signals() -> None:
    items = sentences(SCRIPT)
    s = DetectionSettings(keywords=["heat island", "asphalts"])
    features.mark_keywords(items, s.keywords)
    qa_span = scoring.Candidate(6, 9, items[6].start, items[9].end)
    scoring.qa(qa_span, items)
    assert qa_span.signals["qa"]["value"] == 1.0
    assert 'Asks "Why are cities warmer at night?"' in qa_span.signals["qa"]["detail"]
    late = scoring.Candidate(3, 7, items[3].start, items[7].end)  # answer cut short
    scoring.qa(late, items)
    assert late.signals["qa"]["value"] == 0

    scoring.keywords(qa_span, items)  # "asphalt" is close to "asphalts"
    assert qa_span.signals["keywords"]["value"] == 0.7
    exact = scoring.Candidate(8, 11, items[8].start, items[11].end)
    scoring.keywords(exact, items)
    assert exact.signals["keywords"] == {"value": 1.0, "detail": 'Mentions "heat island"'}

    typical = features.typical_rate(items)
    assert typical is not None
    scoring.emphasis(qa_span, items, typical)
    assert "1.2 s pause before it starts" in qa_span.signals["emphasis"]["detail"]
    assert 0 < qa_span.signals["emphasis"]["value"] <= 1


def test_loudness_needs_setup_and_never_selects_alone() -> None:
    items = sentences(SCRIPT)
    items[10].peak_rise_db, items[10].peak_time = 13.0, 50.5
    s = DetectionSettings(setup_seconds=3)
    starts_on_spike = scoring.Candidate(10, 12, items[10].start, items[12].end)
    with_setup = scoring.Candidate(8, 11, items[8].start, items[11].end)
    for c in (starts_on_spike, with_setup):
        scoring.energy(c, items, s)
    assert starts_on_spike.signals["energy"]["value"] == 0  # a reaction without its setup
    assert with_setup.signals["energy"]["value"] == 1.0
    assert (
        "+13.0 dB above the speaker's recent level at 0:50"
        in (with_setup.signals["energy"]["detail"])
    )

    weights = s.weights.model_dump()
    for c in (starts_on_spike, with_setup):
        scoring.qa(c, items)
        scoring.score(c, weights, ["energy", "qa"])
    assert with_setup.score > 0 and scoring.loudness_only(with_setup)
    assert scoring.select([with_setup], 5) == []  # loud is not enough on its own


def test_score_is_the_sum_of_stored_contributions_and_selection_avoids_repeats() -> None:
    items = sentences(SCRIPT)
    s = DetectionSettings()
    pick = scoring.Pick(6, 9, 1.0, "insight", "Why cities stay warm", "Explains the cause.")
    found = scoring.candidates(items, s)
    for c in found:
        scoring.qa(c, items)
        scoring.content(c, [pick], items)
        scoring.score(c, s.weights.model_dump(), ["qa", "content"])
    for c in found:
        assert c.score == pytest.approx(sum(sig["contribution"] for sig in c.signals.values()))
    chosen = scoring.select(found, 5)
    best = chosen[0]
    assert (best.first, best.last, best.score) == (6, 9, 1.0)
    assert best.pick == pick and best.signals["content"]["detail"].startswith(
        "AI estimate (insight)"
    )
    for a in chosen:
        for b in chosen:
            if a is not b:
                shared = max(0.0, min(a.end, b.end) - max(a.start, b.start))
                assert shared <= scoring.MAX_OVERLAP * min(a.duration, b.duration)

    start, end = scoring.bounds(best, items, 80.0)
    assert (start, end) == (30.15, 48.4)  # a little lead-in and tail, inside the pauses
    first = scoring.Candidate(0, 2, items[0].start, items[2].end)
    assert scoring.bounds(first, items, 80.0)[0] == 0.0


def test_topic_changes_from_embedding_similarity() -> None:
    items = sentences(SCRIPT)
    groups = topics.windows(items)
    assert [g[0] for g in groups] == [0, 6, 12]
    many = [[i] for i in range(8)]
    a, b = [1.0, 0.0, 0.1], [0.1, 1.0, 0.0]
    vectors = [a, a, a, a, b, b, b, b]  # the subject changes at the fifth stretch
    assert topics.boundaries(many, vectors) == {4}
    span = scoring.Candidate(4, 6, 0, 1)
    scoring.topic(span, {4})
    assert span.signals["topic"]["value"] == 1.0
    crossing = scoring.Candidate(1, 6, 0, 1)
    scoring.topic(crossing, {4})
    assert crossing.signals["topic"]["value"] == 0


def test_content_blocks_overlap_and_model_ids_are_validated() -> None:
    long = [(i * 5.0, i * 5.0 + 4.5, f"Sentence number {i}.") for i in range(200)]  # ~17 min
    items = sentences(long)
    parts = content.blocks(items)
    assert parts[0][0].index == 0 and parts[-1][-1].index == 199
    for prev, nxt in itertools.pairwise(parts):
        assert nxt[0].index > prev[0].index  # always moves forward
        assert nxt[0].index <= prev[-1].index  # and overlaps the previous block
        assert prev[-1].end - prev[0].start <= content.BLOCK_SECONDS
    block = items[:20]
    s = DetectionSettings()
    choices = [
        content.Choice(start="L2", end="L6", category="story", strength="strong",
                       title="A story", reason="It pays off."),
        content.Choice(start="L9", end="L3", category="hook", strength="strong",
                       title="Backwards", reason="x"),
        content.Choice(start="L2", end="L99", category="hook", strength="strong",
                       title="Outside", reason="x"),
        content.Choice(start="L0", end="L19", category="hook", strength="strong",
                       title="Too long", reason="x"),
    ]  # fmt: skip
    assert [(p.first, p.last, p.strength) for p in content.validate(choices, block, s)] == [
        (2, 6, 1.0)
    ]
    assert '<line id="L2" t="0:10">Sentence number 2.</line>' in content.render(block)


def test_loudness_is_measured_against_the_recent_level(tmp_path: Path) -> None:
    wav = tmp_path / "burst.wav"
    _noise(wav, seconds=40, burst=(30, 32))
    frames = features.measure_loudness(str(wav), timeout_seconds=60)
    assert len(frames) == pytest.approx(400, abs=3)  # one per 100 ms
    rise = features.rises(frames)
    burst = max(rise[300:320])
    calm = max(rise[100:290])
    assert burst > 15 and calm < 3, (burst, calm)


def _noise(path: Path, *, seconds: float, burst: tuple[float, float]) -> None:
    a, b = burst
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
           f"anoisesrc=color=pink:amplitude=0.03:seed=7:d={seconds}:sample_rate=16000",
           "-af", f"volume='if(between(t,{a},{b}),10,1)':eval=frame",
           "-ac", "1", "-c:a", "pcm_s16le", str(path)]  # fmt: skip
    subprocess.run(cmd, check=True)  # noqa: S603


# --- job and API, scripted transcriber and model -------------------------------------------


class Whisper:
    provider_id = "faster_whisper"

    def transcribe(
        self, request: TranscriptionRequest, on_progress: Any = None
    ) -> TranscriptionResult:
        return TranscriptionResult(
            language="en", duration_seconds=80.0, words=words_of(SCRIPT), model="small (cpu)"
        )


class Model:
    provider_id = "openai"

    def __init__(self) -> None:
        self.requests: list[LLMRequest] = []

    def generate(self, request: LLMRequest) -> LLMResult:
        self.requests.append(request)
        answer = {
            "moments": [
                {"start": "L6", "end": "L9", "category": "insight", "strength": "strong",
                 "title": "Why cities stay warm at night",
                 "reason": "The guest explains why asphalt and brick keep cities warm."},
                {"start": "L40", "end": "L41", "category": "hook", "strength": "strong",
                 "title": "Invented", "reason": "Lines that don't exist."},
            ]
        }  # fmt: skip
        return LLMResult(
            text=json.dumps(answer),
            model=request.model,
            finish_reason="stop",
            truncated=False,
            refused=False,
            usage=(TokenUsage(model=request.model, input_tokens=900, output_tokens=200),),
        )


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> Model:
    fake = Model()
    monkeypatch.setattr(factory, "build_llm", lambda *args: fake)
    monkeypatch.setattr(factory, "build_transcriber", lambda spec: Whisper())
    return fake


def setup(acct: Account, tmp_path: Path) -> dict[str, Any]:
    h = acct.headers
    acct.client.patch("/providers/settings", json={"ai_enabled": True}, headers=h)
    for cfg in (
        {"capability": "transcription", "provider": "faster_whisper", "model": "small"},
        {"capability": "llm", "provider": "openai", "model": "gpt-test", "api_key": "sk-t"},
    ):
        assert acct.client.post("/providers/configs", json=cfg, headers=h).status_code == 201
    wav = tmp_path / "interview.wav"
    _noise(wav, seconds=80, burst=(50, 52))
    file = upload(acct, "interview.wav", wav.read_bytes(), purpose="media")
    m: dict[str, Any] = acct.client.post("/media", json={"file_id": file["id"]}, headers=h).json()
    assert acct.client.get(f"/media/{m['id']}", headers=h).json()["status"] == "ready"
    return m


def test_detect_rank_explain_and_keep_user_choices(model: Model, tmp_path: Path) -> None:
    acct = signup(TestClient(app), "clipper@example.com")
    h = acct.headers
    m = setup(acct, tmp_path)
    url = f"/media/{m['id']}/moments"
    r = acct.client.post(url, json={}, headers=h)
    assert r.status_code == 409 and "Transcribe" in r.json()["detail"]
    assert acct.client.get(url, headers=h).status_code == 404
    assert acct.client.post(f"/media/{m['id']}/transcript", json={}, headers=h).status_code == 202

    r = acct.client.post(url, json={"keywords": ["heat island"]}, headers=h)
    assert r.status_code == 202, r.text
    page = acct.client.get(url, headers=h).json()
    assert page["status"] == "ready", page["error"]
    sig = page["signals"]
    assert {k: v["state"] for k, v in sig.items()} == {
        "content": "used", "qa": "used", "emphasis": "used", "energy": "used",
        "keywords": "used", "topic": "unavailable", "laughter": "unavailable",
    }  # fmt: skip
    assert sig["topic"]["note"] == "No embedding model is configured."
    assert "rated 1 stretches in 1 parts" in sig["content"]["note"]  # the invented one is dropped
    assert page["model"] == "gpt-test" and page["prompt_ref"].startswith("moment_ranking@v1:")
    assert len(model.requests) == 1 and '<line id="L6" t="0:30">' in (
        model.requests[0].messages[0].content
    )

    top = page["moments"][0]
    # The question, its answer and the loud payoff that names the keyword.
    assert (top["rank"], top["start_seconds"], top["end_seconds"]) == (1, 30.15, 54.336)
    assert top["title"] == "Why cities stay warm at night" and top["category"] == "insight"
    assert top["excerpt"].startswith("Why are cities warmer at night?")
    assert top["signals"]["qa"]["value"] == 1.0 and top["signals"]["keywords"]["value"] == 1.0
    assert top["signals"]["content"]["value"] == pytest.approx(0.75, abs=0.01)  # overlap
    assert top["score"] == pytest.approx(
        sum(s["contribution"] for s in top["signals"].values()), abs=1e-3
    )
    assert top["clip"]["status"] == "candidate"
    loud = [x for x in page["moments"] if x["signals"]["energy"]["value"] > 0.5]
    assert loud and all(x["start_seconds"] <= 47 for x in loud)  # each includes its setup
    assert all(x["end_seconds"] - x["start_seconds"] <= 60.5 for x in page["moments"])

    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(acct.workspace_id))
        ops = db.scalars(select(UsageRecord.operation)).all()
        assert "media.moments" in ops

    # The user's choices survive detecting again; untouched candidates are replaced.
    clip = top["clip"]["id"]
    r = acct.client.patch(f"/clips/{clip}", json={"status": "favourite"}, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "favourite"
    assert (
        acct.client.patch(f"/clips/{clip}", json={"status": "posted"}, headers=h).status_code == 422
    )
    r = acct.client.post(url, json={"use_ai": False}, headers=h)
    assert r.status_code == 202
    again = acct.client.get(url, headers=h).json()
    assert again["signals"]["content"] == {
        "state": "unavailable", "note": "AI was turned off for this run.", "weight": 0.35,
    }  # fmt: skip
    assert again["signals"]["keywords"]["state"] == "unavailable"
    kept = [x["clip"] for x in again["moments"] if x["clip"] and x["clip"]["id"] == clip]
    assert kept or [c for c in again["other_clips"] if c["id"] == clip]
    assert all(x["title"] is None for x in again["moments"])  # no model, no AI titles
    assert len(model.requests) == 1

    other = signup(TestClient(app), "other@example.com")
    assert (
        other.client.patch(
            f"/clips/{clip}", json={"status": "rejected"}, headers=other.headers
        ).status_code
        == 404
    )


def test_trimmed_edges_snap_to_words_and_keep_out_of_neighbours() -> None:
    words = [
        review.Word(1.0, 1.4),
        review.Word(1.5, 2.0),
        review.Word(3.0, 3.5),
        review.Word(3.6, 4.0),
    ]
    # 1.45 is nearest the start of the second word; 3.2 nearest the end of the third
    assert review.snap(words, 1.45, 3.2, 10.0) == (1.4, 3.6)  # stops at both neighbours
    assert review.snap(words, 2.6, 9.0, 10.0) == (2.75, 4.4)  # lead-in fits in the pause
    assert review.snap(words, 0.0, 0.2, 10.0)[0] == 0.75  # end never before start
    assert review.snap([], 2.0, 50.0, 10.0) == (2.0, 10.0)  # no words: just kept in range
    assert review.check_length(0, 0.5) and review.check_length(0, 700)
    assert review.check_length(0, 30) is None


def test_trim_merge_and_keep_adjusted_clips(model: Model, tmp_path: Path) -> None:
    acct = signup(TestClient(app), "editor@example.com")
    h = acct.headers
    m = setup(acct, tmp_path)
    assert acct.client.post(f"/media/{m['id']}/transcript", json={}, headers=h).status_code == 202
    url = f"/media/{m['id']}/moments"
    assert acct.client.post(url, json={"use_ai": False}, headers=h).status_code == 202
    page = acct.client.get(url, headers=h).json()
    clips = [x["clip"] for x in page["moments"]]
    assert len(clips) >= 2
    a = clips[0]

    # Trimming snaps both edges to words: 30.5 is nearest the start of "Why", 47.9 the end of
    # "it."; then the usual lead-in and tail are added inside the pauses.
    r = acct.client.patch(
        f"/clips/{a['id']}", json={"start_seconds": 30.5, "end_seconds": 47.9}, headers=h
    )
    assert r.status_code == 200, r.text
    t = r.json()
    assert (t["start_seconds"], t["end_seconds"]) == (30.15, 48.37)
    assert t["adjusted_at"] and t["status"] == "candidate"
    bad = acct.client.patch(
        f"/clips/{a['id']}", json={"start_seconds": 31.0, "end_seconds": 31.2}, headers=h
    )
    assert bad.status_code == 400 and "at least" in bad.json()["detail"]
    half = acct.client.patch(f"/clips/{a['id']}", json={"start_seconds": 31.0}, headers=h)
    assert half.status_code == 422
    both = acct.client.patch(
        f"/clips/{a['id']}",
        json={"start_seconds": 30.4, "end_seconds": 48.0, "status": "favourite"},
        headers=h,
    )
    assert both.json()["status"] == "favourite"

    # Merging two clips makes one covering both, keeping the better-ranked moment.
    b = clips[1]
    r = acct.client.post("/clips/merge", json={"clip_ids": [b["id"], a["id"]]}, headers=h)
    assert r.status_code == 201, r.text
    merged = r.json()
    assert merged["start_seconds"] == min(both.json()["start_seconds"], b["start_seconds"])
    assert merged["end_seconds"] == max(both.json()["end_seconds"], b["end_seconds"])
    assert merged["moment_id"] == page["moments"][0]["id"]
    after = acct.client.get(url, headers=h).json()
    ids = {x["clip"]["id"] for x in after["moments"] if x["clip"]}
    assert merged["id"] in ids and a["id"] not in ids and b["id"] not in ids
    assert (
        acct.client.post("/clips/merge", json={"clip_ids": [merged["id"]]}, headers=h).status_code
        == 422
    )

    # An adjusted clip survives detecting again, even as a candidate.
    assert acct.client.post(url, json={"use_ai": False}, headers=h).status_code == 202
    again = acct.client.get(url, headers=h).json()
    every = [x["clip"] for x in again["moments"] if x["clip"]] + again["other_clips"]
    assert merged["id"] in {c["id"] for c in every}

    # Clips from two different items can't be merged.
    m2 = setup_second(acct, tmp_path)
    assert acct.client.post(f"/media/{m2}/transcript", json={}, headers=h).status_code == 202
    assert (
        acct.client.post(f"/media/{m2}/moments", json={"use_ai": False}, headers=h).status_code
        == 202
    )
    other = acct.client.get(f"/media/{m2}/moments", headers=h).json()["moments"][0]["clip"]
    r = acct.client.post("/clips/merge", json={"clip_ids": [merged["id"], other["id"]]}, headers=h)
    assert r.status_code == 400 and "same media item" in r.json()["detail"]


def setup_second(acct: Account, tmp_path: Path) -> str:
    wav = tmp_path / "second.wav"
    _noise(wav, seconds=80, burst=(10, 11))
    file = upload(acct, "second.wav", wav.read_bytes(), purpose="media")
    r = acct.client.post("/media", json={"file_id": file["id"]}, headers=acct.headers)
    media_id: str = r.json()["id"]
    return media_id
