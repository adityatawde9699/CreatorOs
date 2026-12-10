"""Verification end to end: draft → sentences → evidence → scripted judge → code checks → API.

The model is scripted; the gateway (usage, cache), job system, retrieval, Postgres and RLS are
real.
"""

import json
import re
import uuid
from typing import Any

import pytest
from sqlalchemy import select

from creatoros.ai import factory
from creatoros.ai.types import LLMRequest, LLMResult
from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.models import UsageRecord
from tests.helpers import Account
from tests.test_claims import acct  # noqa: F401
from tests.test_content import ARTICLE, FakeModel, project_with_claims

VAGUE: list[bool] = []  # when non-empty, the judge leaves out the invented 40%
SENTENCE = re.compile(r"^(S\d+) \(evidence: ([^)]*)\): “(.*)”$", re.M)


def verdicts(sentence: str, sid: str, ids: list[str]) -> list[dict[str, Any]]:
    """What the scripted judge says about each sentence of ARTICLE."""

    def c(text: str, verdict: str, *evidence: str) -> dict[str, Any]:
        return {
            "sentence": sid,
            "claim": text,
            "verdict": verdict,
            "rationale": f"Checked against {', '.join(evidence) or 'nothing'}.",
            "evidence": list(evidence),
        }

    if "4.5 °C" in sentence:
        return [
            c("Street trees lowered surface temperatures by 4.5 °C in 2019.", "supported", "C1")
        ]
    if "canopy cover" in sentence:
        return [c("Canopy cover rose from 12% to 18% between 2010 and 2020.", "supported", "C2")]
    if "programme cost" in sentence and VAGUE:
        return [c("The programme cost $1.2 million.", "supported", "C3")]  # drops the 40%
    if "programme cost" in sentence:
        return [
            c("The programme cost $1.2 million.", "supported", "C3"),
            c("The programme covers 40% of the city.", "supported", "C3"),  # 40% is invented
        ]
    if "best programme" in sentence:
        return [c("It is the best programme in Europe.", "unsupported", *ids)]
    return []


class Judge(FakeModel):
    def __init__(self) -> None:
        super().__init__()
        self.unreadable = False

    def generate(self, request: LLMRequest) -> LLMResult:
        if not (request.system or "").startswith("You check written content"):
            return super().generate(request)
        self.requests.append(request)
        claims: list[dict[str, Any]] = []
        for sid, ids, sentence in SENTENCE.findall(request.messages[0].content):
            claims += verdicts(sentence, sid, [i.strip() for i in ids.split(",") if i.strip()])
        claims.append({**claims[0], "sentence": "S99"} if claims else {})  # an invented id
        text = "not json" if self.unreadable else json.dumps({"claims": [c for c in claims if c]})
        return LLMResult(
            text=text,
            model=request.model,
            finish_reason="stop",
            truncated=False,
            refused=False,
            usage=(),
        )


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> Judge:
    fake = Judge()
    monkeypatch.setattr(factory, "build_llm", lambda *args: fake)
    return fake


def draft(acct: Account, body_article: str = ARTICLE) -> tuple[str, str]:  # noqa: F811
    project, _ = project_with_claims(acct)
    pid = project["id"]
    acct.client.post(f"/projects/{pid}/plans", headers=acct.headers)
    plan = acct.client.get(f"/projects/{pid}", headers=acct.headers).json()["plans"][0]
    r = acct.client.post(
        f"/projects/{pid}/contents",
        json={"plan_id": plan["id"], "format": "article"},
        headers=acct.headers,
    )
    assert r.status_code == 202, r.text
    return pid, r.json()["id"]


def verify(acct: Account, pid: str, cid: str) -> dict[str, Any]:  # noqa: F811
    r = acct.client.post(f"/projects/{pid}/contents/{cid}/verifications", headers=acct.headers)
    assert r.status_code == 202, r.text
    page: dict[str, Any] = acct.client.get(
        f"/projects/{pid}/contents/{cid}/verifications", headers=acct.headers
    ).json()
    return page


def test_each_claim_is_judged_and_code_overrides_invented_numbers(
    acct: Account,  # noqa: F811
    model: Judge,
) -> None:
    pid, cid = draft(acct)
    empty = acct.client.get(f"/projects/{pid}/contents/{cid}/verifications", headers=acct.headers)
    assert empty.json()["run"] is None and empty.json()["claims"] == []

    page = verify(acct, pid, cid)
    run = page["run"]
    assert run["status"] == "ready" and run["prompt_ref"].startswith("content_verify@v1:")
    assert run["sentences_total"] == run["sentences_done"] == 4
    assert [s["status"] for s in page["sentences"]] == ["checked"] * 4
    by_text = {c["text"]: c for c in page["claims"]}
    assert len(page["claims"]) == 5  # the invented sentence id S99 was dropped

    cost = by_text["The programme cost $1.2 million."]
    assert (cost["judge_verdict"], cost["verdict"]) == ("supported", "supported")
    assert cost["evidence_ids"] == ["C3"] and cost["checks"] == []
    [evidence] = cost["evidence"]
    assert evidence["kind"] == "claim" and evidence["claim_number"] == 3
    assert evidence["quote"] in evidence["context"] and evidence["page"] is None

    invented = by_text["The programme covers 40% of the city."]
    assert (invented["judge_verdict"], invented["verdict"]) == ("supported", "unsupported")
    assert [x["kind"] for x in invented["checks"]] == ["number_not_in_evidence"]
    assert run["overridden"] == 1
    assert run["counts"] == {
        "supported": 3,
        "partially_supported": 0,
        "unable_to_verify": 0,
        "unsupported": 2,
        "contradicted": 0,
    }

    # C9 is not a project claim, so that sentence was checked against searched passages.
    best = by_text["It is the best programme in Europe."]
    assert best["verdict"] == "unsupported"
    assert best["checks"] == [
        {
            "kind": "unknown_citation",
            "detail": "C9 is not one of the project's claims",
            "effect": "none",
        }
    ]
    assert best["evidence"] and all(e["kind"] == "passage" for e in best["evidence"])
    assert run["search_mode"] == "fulltext"

    # The judge saw sentences without markers and the claims' quotes, in one request.
    [request] = [r for r in model.requests if (r.system or "").startswith("You check")]
    prompt = request.messages[0].content
    assert "S3 (evidence: C3): “The programme cost $1.2 million, and it now covers 40%" in prompt
    assert "Quote: “The green corridor programme cost $1.2 million" in prompt
    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(acct.workspace_id))
        ops = [u.operation for u in db.scalars(select(UsageRecord))]
    assert ops.count("content.verify") == 1


def test_verifying_again_is_a_new_run_served_from_cache(acct: Account, model: Judge) -> None:  # noqa: F811
    pid, cid = draft(acct)
    first = verify(acct, pid, cid)
    asked = len(model.requests)
    second = verify(acct, pid, cid)
    assert len(model.requests) == asked  # same draft, same evidence, same prompt: cached
    assert second["run"]["id"] != first["run"]["id"] and len(second["runs"]) == 2
    assert second["run"]["counts"] == first["run"]["counts"]
    old = acct.client.get(
        f"/projects/{pid}/contents/{cid}/verifications",
        params={"run_id": first["run"]["id"]},
        headers=acct.headers,
    ).json()
    assert old["run"]["id"] == first["run"]["id"] and len(old["claims"]) == 5


def test_an_unreadable_judge_fails_the_run_visibly(acct: Account, model: Judge) -> None:  # noqa: F811
    pid, cid = draft(acct)
    model.unreadable = True
    page = verify(acct, pid, cid)
    assert page["run"]["status"] == "failed"
    assert page["run"]["error"] == "The model's answer could not be read for any sentence."
    assert {s["status"] for s in page["sentences"]} == {"failed"}
    # One request for the batch, then one per sentence, before giving up.
    asked = [r for r in model.requests if (r.system or "").startswith("You check")]
    assert len(asked) == 1 + 4


def test_questions_are_not_claims_and_a_run_needs_a_model(
    acct: Account,  # noqa: F811
    model: Judge,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model.article = "# Trees\n\nWhy do cities plant trees? Street trees lowered temperatures [C1]."
    pid, cid = draft(acct)
    page = verify(acct, pid, cid)
    assert [s["status"] for s in page["sentences"]] == ["question", "no_claims"]

    with get_sessionmaker()() as db:
        from creatoros.models import Workspace

        ws = db.get(Workspace, uuid.UUID(acct.workspace_id))
        assert ws is not None
        ws.ai_enabled = False
        db.commit()
    r = acct.client.post(f"/projects/{pid}/contents/{cid}/verifications", headers=acct.headers)
    assert r.status_code == 409 and "language model" in r.json()["detail"]


def test_a_run_of_another_draft_is_not_found(acct: Account, model: Judge) -> None:  # noqa: F811
    pid, cid = draft(acct)
    page = verify(acct, pid, cid)
    r = acct.client.post(
        f"/projects/{pid}/contents",
        json={
            "plan_id": acct.client.get(f"/projects/{pid}", headers=acct.headers).json()["plans"][0][
                "id"
            ],
            "format": "linkedin_post",
        },
        headers=acct.headers,
    )
    other = r.json()["id"]
    r = acct.client.get(
        f"/projects/{pid}/contents/{other}/verifications",
        params={"run_id": page["run"]["id"]},
        headers=acct.headers,
    )
    assert r.status_code == 404


def test_an_error_paraphrased_away_by_the_judge_is_flagged_on_the_sentence(
    acct: Account,  # noqa: F811
    model: Judge,
) -> None:
    VAGUE.append(True)
    try:
        pid, cid = draft(acct)
        page = verify(acct, pid, cid)
    finally:
        VAGUE.clear()
    claims = {c["text"]: c for c in page["claims"]}
    assert claims["The programme cost $1.2 million."]["verdict"] == "supported"
    flagged = [s for s in page["sentences"] if s["checks"]]
    assert [s["index"] for s in flagged] == [2]
    assert flagged[0]["checks"] == [
        {
            "kind": "number_not_in_evidence",
            "detail": "40% is not in the evidence",
            "effect": "unsupported",
        }
    ]
    assert page["run"]["sentences_flagged"] == 1
