"""Video labels (a person's, or a model's suggestion from the title) and comparisons by label.
CSV content here is synthetic test data."""

import json

import pytest
from fastapi.testclient import TestClient

from creatoros.ai import factory
from creatoros.ai.types import LLMRequest, LLMResult, TokenUsage
from creatoros.channels import labels
from tests.helpers import Account, signup

TITLES = [
    ("a1", "How rockets reach orbit", 1000, 400),
    ("a2", "Rocket engines explained", 1200, 500),
    ("a3", "Why rockets have stages", 900, 650),
    ("a4", "Rocket fuel basics", 1500, 700),
    ("a5", "Landing a rocket booster", 1100, 30),
    ("b1", "Life on the ISS", 3000, 1300),
    ("b2", "Sleeping in space", 2500, 1500),
    ("b3", "ISS tour", 2800, 2000),
    ("b4", "Food on the space station", 2600, 900),
    ("b5", "A day aboard the ISS", 3100, 1250),
    ("c1", "Q&A", 500, 200),
]
PERIOD = {"period_start": "2026-03-01", "period_end": "2026-03-31"}


def _channel(client: TestClient, email: str) -> Account:
    a = signup(client, email)
    csv = "Video,Title,Length,Views\n" + "".join(
        f"{v},{t},{length},{views}\n" for v, t, views, length in TITLES
    )
    imp = client.post(
        "/channel/imports", headers=a.headers, json={"filename": "t.csv", "content": csv}
    ).json()
    r = client.post(
        f"/channel/imports/{imp['id']}/apply",
        headers=a.headers,
        json={
            "mapping": {
                "video_id": "Video",
                "title": "Title",
                "duration": "Length",
                "metrics": {"views": "Views"},
            }
        }
        | PERIOD,
    )
    assert r.status_code == 200, r.text
    return a


class Labeller:
    """Scripted model: rockets vs space-station topics; invents a format and a bad number."""

    provider_id = "openai"

    def __init__(self) -> None:
        self.requests: list[LLMRequest] = []

    def generate(self, request: LLMRequest) -> LLMResult:
        self.requests.append(request)
        titles = [
            ln.split(". ", 1)[1] for ln in request.messages[0].content.splitlines() if ". " in ln
        ]
        out = []
        for n, title in enumerate(titles, 1):
            topic = "rockets" if "ocket" in title else "Space station" if title != "Q&A" else None
            fmt = "Explainer" if "xplain" in title or "Why" in title else "Vlog"
            if title == "ISS tour":
                fmt = "Walkthrough"  # not an allowed format: dropped
            out.append({"n": n, "topic": topic, "format": fmt})
        out.append({"n": 99, "topic": "Hijack", "format": "News"})  # a number never sent
        return LLMResult(
            text=json.dumps({"labels": out}),
            model=request.model,
            finish_reason="stop",
            truncated=False,
            refused=False,
            usage=(TokenUsage(model=request.model, input_tokens=200, output_tokens=150),),
        )


@pytest.fixture
def labeller(monkeypatch: pytest.MonkeyPatch) -> Labeller:
    fake = Labeller()
    monkeypatch.setattr(factory, "build_llm", lambda *args: fake)
    return fake


def _ai(client: TestClient, a: Account) -> None:
    client.patch("/providers/settings", json={"ai_enabled": True}, headers=a.headers)
    cfg = {"capability": "llm", "provider": "openai", "model": "gpt-test", "api_key": "sk-t"}
    assert client.post("/providers/configs", json=cfg, headers=a.headers).status_code == 201


def test_length_buckets_and_topic_cleaning() -> None:
    assert [labels.length_bucket(s) for s in (None, 30, 60, 299, 300, 1199, 1200, 9000)] == [
        None,
        "Under 1 min",
        "1-5 min",
        "1-5 min",
        "5-10 min",
        "10-20 min",
        "20 min or more",
        "20 min or more",
    ]
    assert labels.clean_topic("  rockets. ", ["Rockets"]) == "Rockets"  # reuses known spelling
    assert labels.clean_topic("space weather", []) == "Space weather"
    assert labels.clean_topic("a very long topic with many words", []) is None


def test_ai_suggests_labels_from_titles_without_replacing_a_persons(
    client: TestClient, labeller: Labeller
) -> None:
    a = _channel(client, "lab1@example.com")
    _ai(client, a)
    client.put(
        "/profiles",
        headers=a.headers,
        json={"profile": "creator", "attributes": {"topics": {"value": ["Rockets"]}}},
    )
    videos = {
        v["external_id"]: v for v in client.get("/channel", headers=a.headers).json()["videos"]
    }
    # A person labels one video first; the model must not change it.
    r = client.patch(
        f"/channel/videos/{videos['a5']['id']}",
        headers=a.headers,
        json={"topic": "Landings", "format": "Story", "fields": ["topic", "format"]},
    )
    assert r.status_code == 200 and r.json()["topic_source"] == "user"

    r = client.post("/channel/labels/suggest", headers=a.headers)
    assert r.status_code == 202, r.text
    assert r.json()["videos"] == 10
    ov = client.get("/channel", headers=a.headers).json()
    v = {x["external_id"]: x for x in ov["videos"]}
    assert v["a1"]["topic"] == "Rockets" and v["a1"]["topic_source"] == "ai"  # profile spelling
    assert v["a2"]["format"] == "Explainer" and v["a2"]["labels_model"] == "openai:gpt-test"
    assert v["a5"]["topic"] == "Landings" and v["a5"]["format"] == "Story"  # the person's
    assert v["b3"]["topic"] == "Space station" and v["b3"]["format"] is None  # bad format dropped
    assert v["c1"]["topic"] is None  # the model wouldn't guess
    assert not any(x["topic"] == "Hijack" for x in ov["videos"])
    assert ov["channel"]["unlabelled"] == 2  # b3 (format) and c1 (topic)
    # The model saw titles only, and the creator's topics.
    req = labeller.requests[0]
    assert "Rockets" in req.system and "<titles>" in req.messages[0].content
    assert "a1" not in req.messages[0].content  # no ids or numbers, just titles

    # Nothing left that it could fill differently: asking again labels only what's missing.
    r = client.post("/channel/labels/suggest", headers=a.headers)
    assert r.status_code == 202 and r.json()["videos"] == 2


def test_compare_by_label_with_sample_sizes(client: TestClient) -> None:
    a = _channel(client, "lab2@example.com")
    videos = client.get("/channel", headers=a.headers).json()["videos"]
    for v in videos:
        topic = (
            "Rockets"
            if v["external_id"].startswith("a")
            else ("Space station" if v["external_id"].startswith("b") else None)
        )
        if topic:
            r = client.patch(
                f"/channel/videos/{v['id']}",
                headers=a.headers,
                json={"topic": topic, "fields": ["topic"]},
            )
            assert r.status_code == 200
    q = {"by": "topic", "metric": "views"} | PERIOD
    c = client.get("/channel/compare", headers=a.headers, params=q).json()
    groups = {g["label"]: g["spread"] for g in c["groups"]}
    assert groups["Rockets"] == {"n": 5, "median": 1100, "p25": 1000, "p75": 1200, "enough": True}
    assert groups["Space station"]["median"] == 2800
    assert c["unlabelled"] == 1 and c["videos"] == 11 and c["basis"].startswith("totals for")

    c = client.get(
        "/channel/compare", headers=a.headers, params={"by": "length", "metric": "views"} | PERIOD
    ).json()
    groups = {g["label"]: g["spread"] for g in c["groups"]}
    assert groups["5-10 min"]["n"] == 2 and groups["Under 1 min"] == {
        "n": 1,
        "median": None,
        "p25": None,
        "p75": None,
        "enough": False,
    }

    bad = [
        {"by": "topic", "metric": "views"},
        {"by": "topic", "metric": "views", "age_days": 7} | PERIOD,
        {"by": "topic", "metric": "nope"} | PERIOD,
    ]
    for params in bad:
        assert client.get("/channel/compare", headers=a.headers, params=params).status_code == 422


def test_label_edits_are_validated_and_can_be_cleared(client: TestClient) -> None:
    a = _channel(client, "lab3@example.com")
    vid = client.get("/channel", headers=a.headers).json()["videos"][0]["id"]
    url = f"/channel/videos/{vid}"
    assert (
        client.patch(
            url, headers=a.headers, json={"format": "Documentary", "fields": ["format"]}
        ).status_code
        == 422
    )
    r = client.patch(url, headers=a.headers, json={"topic": "space  weather", "fields": ["topic"]})
    assert r.json()["topic"] == "Space weather"
    r = client.patch(url, headers=a.headers, json={"topic": None, "fields": ["topic"]})
    assert r.json()["topic"] is None and r.json()["topic_source"] is None
    other = signup(client, "lab4@example.com")
    assert client.post("/channel/labels/suggest", headers=other.headers).status_code == 404
