"""Packaging: YouTube's limits, grounding a model's draft in the transcript, and saving and
comparing packages. The model is scripted; the transcript comes from the fake transcriber."""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from creatoros.ai import factory
from creatoros.ai.types import LLMRequest, LLMResult, TokenUsage
from creatoros.main import app
from creatoros.packaging import limits, suggest
from tests.helpers import signup
from tests.test_moments import Whisper, setup

TRANSCRIPT = (
    "Why are cities warmer at night? Because asphalt and brick soak up sunlight all day and "
    "give it back slowly. A street with full shade can be several degrees cooler."
)


def test_youtube_limits() -> None:
    assert limits.timestamp(0) == "0:00" and limits.timestamp(754) == "12:34"
    assert limits.timestamp(3723) == "1:02:03"
    # a space between tags, and quotes around tags with a space
    assert limits.tags_length(["heat", "urban heat"]) == 4 + 1 + 12
    assert limits.text_problems("x" * 101, "", []) == [
        "The title is 101 characters; YouTube allows 100."
    ]
    assert "< or >" in limits.text_problems("a <b>", "", [])[0]
    ok = [limits.Chapter(0, "Intro"), limits.Chapter(15, "Why"), limits.Chapter(40, "Trees")]
    assert limits.chapter_problems(ok, 80) == []
    bad = [limits.Chapter(5, "Intro"), limits.Chapter(9, "Why")]
    problems = " ".join(limits.chapter_problems(bad, 80))
    assert "0:00" in problems and "at least 3" in problems and "shorter than 10" in problems
    assert limits.chapters_text(ok) == "0:00 Intro\n0:15 Why\n0:40 Trees"


def test_draft_is_grounded_in_the_transcript() -> None:
    draft = suggest.Draft(
        titles=["Why cities stay warm at night", "  Why cities stay warm at night ",
                "12 tricks to cool your city", "<b>Shade</b> beats heat"],
        chapters=[suggest.DraftChapter(segment=2, title="Intro"),
                  suggest.DraftChapter(segment=3, title="Too close"),
                  suggest.DraftChapter(segment=6, title="The answer"),
                  suggest.DraftChapter(segment=99, title="Nowhere")],
        description="Cities keep heat after dark. 7 ways to fix it.",
        tags=["#urban heat", "asphalt", "viral", "climate change", "Asphalt"],
    )  # fmt: skip
    opts = suggest.titles(draft, TRANSCRIPT)
    assert [o.title for o in opts] == [
        "Why cities stay warm at night", "12 tricks to cool your city", "bShade/b beats heat",
    ]  # fmt: skip
    assert opts[1].misleading and "12" in opts[1].problems[0]
    ratings = suggest.Ratings(ratings=[
        suggest.Rating(n=1, relevance=5, clarity=5, specificity=4, curiosity=4, audience_fit=4,
                       delivery=5, quote="asphalt and brick soak up sunlight all day"),
        suggest.Rating(n=2, relevance=2, clarity=4, specificity=3, curiosity=5, audience_fit=3,
                       delivery=1, quote="twelve simple tricks"),
    ])  # fmt: skip
    suggest.rate(opts, ratings, TRANSCRIPT)
    assert (
        opts[0].overall == pytest.approx(27 / 6, abs=0.01)
        and opts[0].quote
        and not opts[0].misleading
    )
    assert any("isn't in the transcript" in p for p in opts[1].problems)
    assert "Not rated by the model." in opts[2].problems
    segs = [
        suggest.Segment(float(s), f"line {i}") for i, s in enumerate([0, 5, 10, 13, 20, 30, 41])
    ]
    chapters, problems = suggest.chapters(draft, segs, 80)
    # The first chapter moves to 0:00, the next starts 13 s later, segment 99 doesn't exist.
    assert chapters[0].start == 0 and all(c.start in {0, 13.0, 41.0} for c in chapters)
    assert [c.title for c in chapters] == ["Intro", "Too close", "The answer"] and problems == []
    assert suggest.tags(draft.tags, TRANSCRIPT) == ["urban heat"] or "asphalt" in suggest.tags(
        draft.tags, TRANSCRIPT
    )
    tags = suggest.tags(draft.tags, TRANSCRIPT)
    assert "asphalt" in tags and "viral" not in tags and "climate change" not in tags
    assert len([t for t in tags if t.casefold() == "asphalt"]) == 1
    _, dp = suggest.description(draft.description, TRANSCRIPT)
    assert "7" in dp[0]


class Packager:
    """Scripted model: a draft with one invented number and a fake quote, then ratings."""

    provider_id = "openai"

    def __init__(self) -> None:
        self.requests: list[LLMRequest] = []

    def generate(self, request: LLMRequest) -> LLMResult:
        self.requests.append(request)
        if "<titles>" in request.messages[0].content:
            answer: dict[str, Any] = {"ratings": [
                {"n": 1, "relevance": 5, "clarity": 5, "specificity": 4, "curiosity": 4,
                 "audience_fit": 4, "delivery": 5,
                 "quote": "Because asphalt and brick soak up sunlight all day"},
                {"n": 2, "relevance": 2, "clarity": 4, "specificity": 3, "curiosity": 5,
                 "audience_fit": 3, "delivery": 1, "quote": "ten degrees in one hour"},
            ]}  # fmt: skip
        else:
            answer = {
                "titles": ["Why cities stay warm at night", "Trees cool streets by 10 degrees"],
                "chapters": [
                    {"segment": 0, "title": "Welcome"},
                    {"segment": 3, "title": "Field work"},
                    {"segment": 6, "title": "Why cities stay warm"},
                ],
                "description": "A researcher explains why streets hold on to heat after dark.",
                "tags": ["urban heat island", "trees", "fyp", "global warming"],
            }  # fmt: skip
        return LLMResult(
            text=json.dumps(answer),
            model=request.model,
            finish_reason="stop",
            truncated=False,
            refused=False,
            usage=(TokenUsage(model=request.model, input_tokens=900, output_tokens=300),),
        )


@pytest.fixture
def packager(monkeypatch: pytest.MonkeyPatch) -> Packager:
    fake = Packager()
    monkeypatch.setattr(factory, "build_llm", lambda *args: fake)
    monkeypatch.setattr(factory, "build_transcriber", lambda spec: Whisper())
    return fake


def test_suggest_then_save_compare_and_choose(packager: Packager, tmp_path: Path) -> None:
    acct = signup(TestClient(app), "pack@example.com")
    c, h = acct.client, acct.headers
    m = setup(acct, tmp_path)
    url = f"/media/{m['id']}/package-suggestions"
    assert c.post(url, headers=h).status_code == 409  # no transcript yet
    assert c.post(f"/media/{m['id']}/transcript", json={}, headers=h).status_code == 202
    c.put(
        "/profiles",
        headers=h,
        json={
            "profile": "audience",
            "attributes": {
                "description": {"value": "Curious city dwellers", "provenance": "hypothesis"}
            },
        },
    )
    r = c.post(url, headers=h)
    assert r.status_code == 202, r.text
    s = c.get(url, headers=h).json()
    assert s["status"] == "ready", s
    good, bad = s["titles"]
    assert good["quote"].startswith("Because asphalt") and not good["misleading"]
    assert good["overall"] == pytest.approx(27 / 6, abs=0.01) and good["scores"]["delivery"] == 5
    assert bad["misleading"] and any("10" in p for p in bad["problems"])
    assert s["chapters"][0]["start"] == 0 and len(s["chapters"]) == 3
    assert s["tags"] == ["urban heat island", "trees"]  # fyp and words not said are dropped
    assert s["prompt_refs"][0].startswith("package_suggest@v1")
    # The audience guess reached the rubric, labelled as a guess.
    rubric = next(q for q in packager.requests if "<titles>" in q.messages[0].content)
    assert "Curious city dwellers (guess)" in rubric.system

    body = {"name": "Question", "title": good["title"], "description": s["description"],
            "tags": s["tags"], "chapters": s["chapters"], "from_option": 0}  # fmt: skip
    p1 = c.post(f"/media/{m['id']}/packages", json=body, headers=h)
    assert p1.status_code == 201, p1.text
    p1 = p1.json()
    assert p1["chapter_problems"] == [] and p1["chapters_text"].startswith("0:00 Welcome")
    two = body | {"name": "Bad chapters", "chapters": [{"start": 4, "title": "x"}]}
    p2 = c.post(f"/media/{m['id']}/packages", json=two, headers=h).json()
    assert any("0:00" in p for p in p2["chapter_problems"])  # saved, with the warning
    too_long = body | {"title": "x" * 101}
    r = c.post(f"/media/{m['id']}/packages", json=too_long, headers=h)
    assert r.status_code == 422 and "100" in r.json()["detail"]

    assert c.post(f"/packages/{p2['id']}/choose", headers=h).status_code == 200
    assert c.post(f"/packages/{p1['id']}/choose", headers=h).status_code == 200
    listed = c.get(f"/media/{m['id']}/packages", headers=h).json()
    assert [p["chosen"] for p in listed["packages"]] == [True, False]
    assert listed["limits"]["title"] == 100
    edit = c.put(f"/packages/{p2['id']}", json=body | {"name": "Fixed"}, headers=h).json()
    assert edit["name"] == "Fixed" and edit["chapter_problems"] == []
    assert c.delete(f"/packages/{p2['id']}", headers=h).status_code == 204
    assert len(c.get(f"/media/{m['id']}/packages", headers=h).json()["packages"]) == 1
