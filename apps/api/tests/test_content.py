"""Content projects end to end: claims → project → plan → formats with checked citations.

The model is scripted; the gateway, job system, Postgres and RLS are real.
"""

import json
import re
import uuid
from typing import Any

import pytest
from sqlalchemy import select

from creatoros.ai import factory
from creatoros.ai.types import LLMRequest, LLMResult, TokenUsage
from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.models import UsageRecord
from tests.helpers import Account
from tests.test_claims import acct, add_source, extract, full_script, passages_in  # noqa: F401

ARTICLE = """# Cooler streets

## Why trees matter
Street trees lowered surface temperatures by 4.5 °C during the 2019 heatwave [C1].

## What changed
In dense districts, canopy cover rose from 12% to 18% between 2010 and 2020 [C2].
The programme cost $1.2 million [C3], and it now covers 40% of the city [C3].
Some say it is the best programme in Europe [C9].
"""


class FakeModel:
    """Answers extraction, planning and writing requests by looking at the system prompt."""

    provider_id = "openai"

    def __init__(self, plan: dict[str, Any] | None = None, article: str = ARTICLE) -> None:
        self.plan = plan or {
            "sections": [
                {"heading": "Why trees matter", "purpose": "Show the effect.", "claims": [1]},
                {"heading": "What changed", "purpose": "Show growth.", "claims": [2, 3, 42]},
            ]
        }
        self.article = article
        self.truncate_article = False
        self.requests: list[LLMRequest] = []

    def generate(self, request: LLMRequest) -> LLMResult:
        self.requests.append(request)
        system = request.system or ""
        if system.startswith("You extract factual claims"):
            text = full_script(passages_in(request))
        elif system.startswith("You plan content"):
            text = json.dumps(self.plan)
        else:
            text = self.article
        cut = self.truncate_article and not system.startswith(("You extract", "You plan"))
        return LLMResult(
            text=text,
            model=request.model,
            finish_reason="length" if cut else "stop",
            truncated=cut,
            refused=False,
            usage=(TokenUsage(model=request.model, input_tokens=500, output_tokens=200),),
        )


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    fake = FakeModel()
    monkeypatch.setattr(factory, "build_llm", lambda *args: fake)
    return fake


def project_with_claims(acct: Account) -> tuple[dict[str, Any], str]:  # noqa: F811
    src = add_source(acct)
    extract(acct, src["id"])
    r = acct.client.post(
        "/projects",
        json={"title": "Cooler streets", "brief": "Explain urban trees.", "audience": "general"},
        headers=acct.headers,
    )
    assert r.status_code == 201, r.text
    project = r.json()
    r = acct.client.post(
        f"/projects/{project['id']}/sources", json={"document_id": src["id"]}, headers=acct.headers
    )
    assert r.status_code == 200, r.text
    return r.json(), src["id"]


def test_plan_and_article_with_checked_citations(acct: Account, model: FakeModel) -> None:  # noqa: F811
    project, source_id = project_with_claims(acct)
    assert project["claim_count"] == 3 and project["model"]["model"] == "gpt-test"
    claims = acct.client.get(f"/projects/{project['id']}/claims", headers=acct.headers).json()
    assert [c["number"] for c in claims] == [1, 2, 3]
    assert claims[0]["statement"].startswith("Street trees lowered")
    assert all(c["document_id"] == source_id and c["quote"] for c in claims)

    r = acct.client.post(f"/projects/{project['id']}/plans", headers=acct.headers)
    assert r.status_code == 202, r.text
    detail = acct.client.get(f"/projects/{project['id']}", headers=acct.headers).json()
    plan = detail["plans"][0]
    assert plan["status"] == "ready" and plan["version"] == 1 and not plan["edited"]
    assert [s["claims"] for s in plan["outline"]] == [[1], [2, 3]]
    assert plan["problems"] == ["Removed unknown claim numbers from “What changed”: C42"]
    assert plan["prompt_ref"].startswith("content_plan@v1:")
    # The planner saw numbered claims, never source passages.
    planner = next(r for r in model.requests if (r.system or "").startswith("You plan"))
    assert "C2 [statistic] In dense districts" in planner.messages[0].content

    r = acct.client.post(
        f"/projects/{project['id']}/contents",
        json={"plan_id": plan["id"], "format": "article"},
        headers=acct.headers,
    )
    assert r.status_code == 202, r.text
    item = acct.client.get(
        f"/projects/{project['id']}/contents/{r.json()['id']}", headers=acct.headers
    ).json()
    assert item["status"] == "ready" and item["format_name"] == "Article"
    assert item["body"] == ARTICLE.strip()
    assert [c["marker"] for c in item["citations"]] == ["C1", "C2", "C3"]
    assert {(p["kind"], p.get("marker") or p.get("text")) for p in item["problems"]} == {
        ("number_not_in_cited_claims", "40%"),
        ("unknown_claim", "C9"),
    }
    words = [t for t in re.sub(r"\[C\d+\]", "", ARTICLE).split() if re.search(r"\w", t)]
    assert item["word_count"] == len(words)  # markers, '#' and lone punctuation are not words
    writer = model.requests[-1]
    assert "Format: Article." in (writer.system or "")
    assert "Street trees lowered" in writer.messages[0].content
    assert "Smith, J." not in writer.messages[0].content  # never the raw source

    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(acct.workspace_id))
        ops = {u.operation for u in db.scalars(select(UsageRecord))}
    assert {"claims.extract", "content.plan", "content.generate.article"} <= ops


def test_regenerating_adds_a_version_and_every_format_shares_the_claim_numbers(
    acct: Account,  # noqa: F811
    model: FakeModel,
) -> None:
    project, _ = project_with_claims(acct)
    acct.client.post(f"/projects/{project['id']}/plans", headers=acct.headers)
    plan = acct.client.get(f"/projects/{project['id']}", headers=acct.headers).json()["plans"][0]
    for fmt in ("article", "article", "linkedin_post"):
        r = acct.client.post(
            f"/projects/{project['id']}/contents",
            json={"plan_id": plan["id"], "format": fmt},
            headers=acct.headers,
        )
        assert r.status_code == 202, r.text
    contents = acct.client.get(f"/projects/{project['id']}", headers=acct.headers).json()[
        "contents"
    ]
    assert sorted((c["format"], c["version"]) for c in contents) == [
        ("article", 1),
        ("article", 2),
        ("linkedin_post", 1),
    ]
    assert {c["citation_count"] for c in contents} == {3}


def test_an_edited_plan_is_validated_and_versioned(acct: Account, model: FakeModel) -> None:  # noqa: F811
    project, _ = project_with_claims(acct)
    r = acct.client.post(
        f"/projects/{project['id']}/plans/edited",
        json={"outline": [{"heading": "All of it", "purpose": "", "claims": [3, 1, 5]}]},
        headers=acct.headers,
    )
    assert r.status_code == 201, r.text
    plan = r.json()
    assert plan["edited"] and plan["status"] == "ready" and plan["outline"][0]["claims"] == [3, 1]
    assert plan["problems"] == ["Removed unknown claim numbers from “All of it”: C5"]
    r = acct.client.post(
        f"/projects/{project['id']}/plans/edited",
        json={"outline": [{"heading": "Nothing", "purpose": "", "claims": [99]}]},
        headers=acct.headers,
    )
    assert r.status_code == 409


def test_a_source_needs_extracted_claims_and_planning_needs_claims(
    acct: Account,  # noqa: F811
    model: FakeModel,
) -> None:
    src = add_source(acct)
    project = acct.client.post("/projects", json={"title": "Empty"}, headers=acct.headers).json()
    r = acct.client.post(f"/projects/{project['id']}/plans", headers=acct.headers)
    assert r.status_code == 409 and "accepted claims" in r.json()["detail"]
    r = acct.client.post(
        f"/projects/{project['id']}/sources", json={"document_id": src["id"]}, headers=acct.headers
    )
    assert r.status_code == 409 and "Extract claims" in r.json()["detail"]


def test_claim_numbers_stay_stable_when_a_source_is_added(acct: Account, model: FakeModel) -> None:  # noqa: F811
    project, _ = project_with_claims(acct)
    first = acct.client.get(f"/projects/{project['id']}/claims", headers=acct.headers).json()
    second_src = add_source(acct)
    extract(acct, second_src["id"])
    acct.client.post(
        f"/projects/{project['id']}/sources",
        json={"document_id": second_src["id"]},
        headers=acct.headers,
    )
    after = acct.client.get(f"/projects/{project['id']}/claims", headers=acct.headers).json()
    assert [(c["number"], c["claim_id"]) for c in after[:3]] == [
        (c["number"], c["claim_id"]) for c in first
    ]
    assert [c["number"] for c in after] == [1, 2, 3, 4, 5, 6]


def _ready_plan(acct: Account, project: dict[str, Any]) -> dict[str, Any]:  # noqa: F811
    acct.client.post(f"/projects/{project['id']}/plans", headers=acct.headers)
    detail = acct.client.get(f"/projects/{project['id']}", headers=acct.headers).json()
    plan: dict[str, Any] = detail["plans"][0]
    assert plan["status"] == "ready"
    return plan


def _write(acct: Account, project: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:  # noqa: F811
    r = acct.client.post(
        f"/projects/{project['id']}/contents",
        json={"plan_id": plan["id"], "format": "linkedin_post"},
        headers=acct.headers,
    )
    assert r.status_code == 202, r.text
    item: dict[str, Any] = acct.client.get(
        f"/projects/{project['id']}/contents/{r.json()['id']}", headers=acct.headers
    ).json()
    return item


def test_a_cut_off_draft_is_kept_and_flagged(acct: Account, model: FakeModel) -> None:  # noqa: F811
    project, _ = project_with_claims(acct)
    plan = _ready_plan(acct, project)
    model.truncate_article = True
    item = _write(acct, project, plan)
    assert item["status"] == "ready"
    assert item["problems"][0]["kind"] == "truncated"


def test_a_draft_with_no_text_fails_visibly(acct: Account, model: FakeModel) -> None:  # noqa: F811
    project, _ = project_with_claims(acct)
    plan = _ready_plan(acct, project)
    model.article = "   "
    item = _write(acct, project, plan)
    assert item["status"] == "failed" and item["body"] is None
    assert "no text" in item["error"]
    summary = acct.client.get(f"/projects/{project['id']}", headers=acct.headers).json()
    assert summary["contents"][0]["status"] == "failed"


def test_a_plan_using_none_of_the_claims_fails_with_the_reason(
    acct: Account,  # noqa: F811
    model: FakeModel,
) -> None:
    project, _ = project_with_claims(acct)
    model.plan = {"sections": [{"heading": "Made up", "purpose": "", "claims": [41, 42]}]}
    acct.client.post(f"/projects/{project['id']}/plans", headers=acct.headers)
    plan = acct.client.get(f"/projects/{project['id']}", headers=acct.headers).json()["plans"][0]
    assert plan["status"] == "failed"
    assert plan["error"] == "The model's outline used none of the project's claims."
    assert plan["problems"]
