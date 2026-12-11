"""Clip title, description and hashtags: code checks on the model's draft, and the job and API
end to end with a scripted model."""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from creatoros.ai import factory
from creatoros.ai.types import LLMRequest, LLMResult, TokenUsage
from creatoros.main import app
from creatoros.render import metadata
from tests.helpers import signup
from tests.test_moments import Whisper, setup

SOURCE = (
    "Why are cities warmer at night? Because asphalt and brick soak up sunlight all day and "
    "give it back slowly. A street with full shade can be 5 degrees cooler."
)


def test_numbers_must_come_from_the_transcript() -> None:
    assert metadata.unsupported_numbers("Shade cools a street by 5 degrees", SOURCE) == []
    assert metadata.unsupported_numbers("Up to 12 degrees, 2,000 trees", SOURCE) == ["12", "2000"]
    with pytest.raises(metadata.MetadataError, match="12"):
        metadata.clean(
            metadata.Draft(title="Cities", description="Up to 12 degrees.", hashtags=[]), SOURCE
        )


def test_hashtags_are_made_of_transcript_words() -> None:
    tags = [
        "#UrbanHeat",
        "Asphalt",
        "fyp",
        "Shade",
        "asphalt",
        "CityTrees",
        "Night_Cities",
        "x" * 50,
    ]
    # UrbanHeat: "urban" isn't said; CityTrees: neither word is said as such ("cities" is)
    assert metadata.hashtags(tags, SOURCE) == ["Asphalt", "Shade", "NightCities"]
    many = ["StreetShade", "Brick", "Sunlight", "Cities", "Night", "Cooler"]
    assert metadata.hashtags(many, SOURCE) == many[: metadata.MAX_HASHTAGS]


def test_drafts_are_trimmed_to_their_limits() -> None:
    long = metadata.Draft(
        title='"' + " ".join(["word"] * 14) + '"',
        description="cities " * 80,
        hashtags=["Brick"],
    )
    out = metadata.clean(long, SOURCE)
    assert out.title == " ".join(["word"] * metadata.TITLE_WORDS)
    assert len(out.description) <= metadata.DESCRIPTION_CHARS and not out.description.endswith(" ")
    words = [
        {"w": "a", "s": 0.0, "e": 0.5},
        {"w": "b", "s": 1.0, "e": 1.5},
        {"w": "c", "s": 3, "e": 4},
    ]
    assert metadata.transcript_text(words, 0.4, 2.0) == "a b"


class Writer:
    """Scripted model: first invents a number, then follows the correction."""

    provider_id = "openai"

    def __init__(self) -> None:
        self.requests: list[LLMRequest] = []

    def generate(self, request: LLMRequest) -> LLMResult:
        self.requests.append(request)
        n = len(self.requests)
        draft = {
            "title": "Why cities stay warm at night",
            "description": (
                "Asphalt and brick soak up sunlight and release it after dark, 3 times slower."
                if n == 1
                else "Asphalt and brick soak up sunlight all day and give it back slowly."
            ),
            "hashtags": ["Asphalt", "UrbanHeatIsland", "fyp", "Brick"],
        }
        return LLMResult(
            text=json.dumps(draft),
            model=request.model,
            finish_reason="stop",
            truncated=False,
            refused=False,
            usage=(TokenUsage(model=request.model, input_tokens=300, output_tokens=80),),
        )


@pytest.fixture
def writer(monkeypatch: pytest.MonkeyPatch) -> Writer:
    fake = Writer()
    monkeypatch.setattr(factory, "build_llm", lambda *args: fake)
    monkeypatch.setattr(factory, "build_transcriber", lambda spec: Whisper())
    return fake


def _clip(acct: Any, tmp_path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    h = acct.headers
    m = setup(acct, tmp_path)
    assert acct.client.post(f"/media/{m['id']}/transcript", json={}, headers=h).status_code == 202
    url = f"/media/{m['id']}/moments"
    assert acct.client.post(url, json={"use_ai": False}, headers=h).status_code == 202
    moments = acct.client.get(url, headers=h).json()["moments"]
    clip = next(x["clip"] for x in moments if x["start_seconds"] < 31 < x["end_seconds"])
    return m, clip


def test_draft_from_the_clip_only_then_edit(writer: Writer, tmp_path: Path) -> None:
    acct = signup(TestClient(app), "titles@example.com")
    h = acct.headers
    _, clip = _clip(acct, tmp_path)
    url = f"/clips/{clip['id']}/metadata"
    assert acct.client.get(url, headers=h).status_code == 404

    r = acct.client.post(url, headers=h)
    assert r.status_code == 202, r.text
    got = acct.client.get(url, headers=h).json()
    assert got["status"] == "ready", got
    assert got["title"] == "Why cities stay warm at night"
    assert "3 times" not in got["description"]  # the invented number was refused, then fixed
    assert got["hashtags"] == ["Asphalt", "UrbanHeatIsland", "Brick"]  # said at 49.5 s; no "fyp"
    assert got["provider"] == "openai" and got["prompt_ref"].startswith("clip_metadata@v1")
    assert got["edited_at"] is None
    assert (got["start_seconds"], got["end_seconds"]) == (
        clip["start_seconds"],
        clip["end_seconds"],
    )

    # The model saw this clip's words and nothing else from the recording.
    first = writer.requests[0]
    shown = first.messages[0].content
    assert "Why are cities warmer at night?" in shown
    assert "Welcome back to the show" not in shown and "Goodbye everyone" not in shown
    assert len(writer.requests) == 2 and "3" in writer.requests[1].messages[-1].content

    edit = {"title": "Cities at night", "description": "Why streets stay warm.",
            "hashtags": ["#Heat", "heat", "City Trees"]}  # fmt: skip
    e = acct.client.put(url, json=edit, headers=h).json()
    assert e["title"] == "Cities at night" and e["hashtags"] == ["Heat", "CityTrees"]
    assert e["edited_at"] is not None

    bad = acct.client.put(url, json={**edit, "title": ""}, headers=h)
    assert bad.status_code == 422


def test_no_draft_without_a_transcript_or_with_ai_off(writer: Writer, tmp_path: Path) -> None:
    acct = signup(TestClient(app), "notitles@example.com")
    h = acct.headers
    _, clip = _clip(acct, tmp_path)
    acct.client.patch("/providers/settings", json={"ai_enabled": False}, headers=h)
    acct.client.post(f"/clips/{clip['id']}/metadata", headers=h)
    got = acct.client.get(f"/clips/{clip['id']}/metadata", headers=h).json()
    assert got["status"] == "failed" and "AI" in got["error"]
    assert writer.requests == []
