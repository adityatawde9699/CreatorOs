"""Claim extraction end to end: source → job → model candidates → guardrails → claims API.

The model is scripted (no network, no cost); everything else is real: the AI gateway with
usage recording and caching, the job system, Postgres with RLS.
"""

import json
import re
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from creatoros.ai import factory
from creatoros.ai.types import LLMRequest, LLMResult, TokenUsage
from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.main import app
from creatoros.models import ClaimExtraction, SourceDocument, UsageRecord
from tests.helpers import Account, signup, upload

REPORT = """# Urban Heat Report

## Findings

Street trees lowered surface temperatures by 4.5 °C during the 2019 heatwave. In dense \
districts, canopy cover rose from 12% to 18% between 2010 and 2020.

## Costs

The green corridor programme cost $1.2 million.

## References

Smith, J. (2018). Trees and heat. Journal of Cities 12, 44-51.
"""

Script = Callable[[dict[str, str]], str]


def claim(passage: str, statement: str, quote: str, **kw: Any) -> dict[str, Any]:
    return {
        "passage": passage,
        "type": kw.get("type", "finding"),
        "statement": statement,
        "subject": kw.get("subject", "street trees"),
        "quote": quote,
        "value": kw.get("value"),
        "unit": kw.get("unit"),
        "population": kw.get("population"),
        "place": kw.get("place"),
        "period": kw.get("period"),
        "confidence": kw.get("confidence", "high"),
    }


def passages_in(request: LLMRequest) -> dict[str, str]:
    content = request.messages[0].content
    return dict(re.findall(r'<passage id="(P\d+)"[^>]*>\n(.*?)\n</passage>', content, re.S))


TRUNCATED = "<truncated>"  # a script returning this simulates hitting the output token limit


class ScriptedLLM:
    provider_id = "openai"

    def __init__(self, script: Script) -> None:
        self.script = script
        self.requests: list[LLMRequest] = []

    def generate(self, request: LLMRequest) -> LLMResult:
        self.requests.append(request)
        text = self.script(passages_in(request))
        return LLMResult(
            text='{"claims": [' if text == TRUNCATED else text,
            model=request.model,
            finish_reason="length" if text == TRUNCATED else "stop",
            truncated=text == TRUNCATED,
            refused=False,
            usage=(TokenUsage(model=request.model, input_tokens=900, output_tokens=300),),
        )


@pytest.fixture
def acct() -> Account:
    a = signup(TestClient(app), "analyst@example.com")
    r = a.client.patch("/providers/settings", json={"ai_enabled": True}, headers=a.headers)
    assert r.status_code == 200
    r = a.client.post(
        "/providers/configs",
        json={"capability": "llm", "provider": "openai", "model": "gpt-test", "api_key": "sk-t"},
        headers=a.headers,
    )
    assert r.status_code == 201, r.text
    return a


def use_model(monkeypatch: pytest.MonkeyPatch, script: Script) -> ScriptedLLM:
    llm = ScriptedLLM(script)
    monkeypatch.setattr(factory, "build_llm", lambda *args: llm)
    return llm


def add_source(acct: Account, text: str = REPORT) -> dict[str, Any]:
    file = upload(acct, "report.md", text.encode())
    r = acct.client.post("/sources", json={"file_id": file["id"]}, headers=acct.headers)
    assert r.status_code == 201, r.text
    src: dict[str, Any] = r.json()
    return src


def extract(acct: Account, source_id: str) -> dict[str, Any]:
    r = acct.client.post(f"/sources/{source_id}/claims/extract", headers=acct.headers)
    assert r.status_code == 202, r.text
    run: dict[str, Any] = r.json()
    return run


def claims(acct: Account, source_id: str, **query: str) -> dict[str, Any]:
    r = acct.client.get(f"/sources/{source_id}/claims", params=query, headers=acct.headers)
    assert r.status_code == 200, r.text
    page: dict[str, Any] = r.json()
    return page


FINDING = claim(
    "P1",
    "Street trees lowered surface temperatures by 4.5 °C during the 2019 heatwave.",
    "Street trees lowered surface temperatures by 4.5 °C during the 2019 heatwave.",
    period="2019 heatwave",
)


def full_script(passages: dict[str, str]) -> str:
    assert set(passages) == {"P1", "P2"}  # Findings and Costs together; References skipped
    return json.dumps(
        {
            "claims": [
                FINDING,
                claim(  # a statistic: its value is re-read from the quote by code
                    "P1",
                    "In dense districts, canopy cover rose from 12% to 18% between 2010 and 2020.",
                    "In dense districts, canopy cover rose from 12% to 18% between 2010 and 2020.",
                    type="statistic",
                    value="18%",
                    unit="percent",
                    place="dense districts",
                ),
                claim("P1", "Trees cut energy bills.", "Trees cut household energy bills by 9%."),
                claim(
                    "P2",
                    "The green corridor programme cost $1.5 million.",
                    "The green corridor programme cost $1.2 million.",
                    type="statistic",
                    value="$1.5 million",
                ),
                {**FINDING, "statement": FINDING["statement"].replace("lowered", "reduced")},
                claim("P7", "Shade helps.", "Shade lowers surface temperatures a lot."),
                claim(
                    "P2",
                    "The green corridor programme cost $1.2 million.",
                    "The green corridor programme cost $1.2 million.",
                    type="statistic",
                    value="1.2 million",
                    unit="USD",
                ),
            ]
        }
    )


def test_extraction_accepts_only_verified_claims(
    acct: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    llm = use_model(monkeypatch, full_script)
    src = add_source(acct)
    before = claims(acct, src["id"])
    assert before["extraction"] is None and before["claims"] == []
    assert before["model"] == {"provider": "openai", "provider_name": "OpenAI", "model": "gpt-test"}

    run = extract(acct, src["id"])  # the job runs eagerly in tests
    page = claims(acct, src["id"])
    ex = page["extraction"]
    assert ex["id"] == run["id"] and ex["status"] == "completed" and ex["error"] is None
    assert (ex["accepted_count"], ex["rejected_count"], ex["duplicate_count"]) == (3, 3, 1)
    assert (ex["chunks_skipped"], ex["chunks_failed"]) == (1, 0)
    assert ex["chunks_done"] == ex["chunks_total"]
    assert ex["provider"] == "openai" and ex["model"] == "gpt-test"
    assert ex["prompt_ref"].startswith("claim_extraction@v1:")
    assert len(llm.requests) == 1 and "Smith, J." not in llm.requests[0].messages[0].content

    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(acct.workspace_id))
        text = db.get(SourceDocument, uuid.UUID(src["id"])).text  # type: ignore[union-attr]
        usage = db.scalars(
            select(UsageRecord).where(UsageRecord.operation == "claims.extract")
        ).all()
    assert [(u.provider, u.model, u.input_tokens) for u in usage] == [("openai", "gpt-test", 900)]

    accepted = page["claims"]
    assert page["total"] == 3
    for c in accepted:  # every accepted claim points at its quote in the real text
        assert text[c["start_char"] : c["end_char"]].rstrip(".") == c["quote"].rstrip(".")
        assert c["chunk"]["start_char"] <= c["start_char"] < c["end_char"] <= c["chunk"]["end_char"]
        assert c["page"] is None  # Markdown has no pages
    stats = {c["statement"]: c for c in accepted if c["claim_type"] == "statistic"}
    canopy = stats[next(s for s in stats if "canopy" in s)]
    assert (canopy["value"], canopy["unit"]) == ("18", "%")  # verified against the quote
    assert canopy["qualifiers"] == {"place": "dense districts"}
    assert [n["text"] for n in canopy["numbers"]] == ["12%", "18%", "2010", "2020"]
    cost = stats["The green corridor programme cost $1.2 million."]
    assert (cost["value"], cost["unit"]) == ("1200000", "USD")

    rejected = claims(acct, src["id"], status="rejected")["claims"]
    assert sorted(c["rejection_reason"] for c in rejected) == [
        "number_not_in_quote",
        "quote_not_found",
        "unknown_passage",
    ]
    assert all(c["rejection_explanation"] for c in rejected)
    assert next(c for c in rejected if c["rejection_reason"] == "unknown_passage")["chunk"] is None

    dup = claims(acct, src["id"], status="duplicate")["claims"]
    original = next(c for c in accepted if c["statement"] == FINDING["statement"])
    assert [d["duplicate_of_id"] for d in dup] == [original["id"]]

    only_stats = claims(acct, src["id"], claim_type="statistic")
    assert only_stats["total"] == 2


def test_rerun_uses_the_response_cache_and_keeps_old_runs(
    acct: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    llm = use_model(monkeypatch, full_script)
    src = add_source(acct)
    first = extract(acct, src["id"])
    second = extract(acct, src["id"])
    assert len(llm.requests) == 1  # same model, prompt and passages: served from cache
    page = claims(acct, src["id"])
    assert [e["id"] for e in page["extractions"]] == [second["id"], first["id"]]
    assert page["extraction"]["accepted_count"] == 3
    older = claims(acct, src["id"], extraction_id=first["id"])
    assert older["extraction"]["id"] == first["id"] and older["total"] == 3


def test_unreadable_output_is_retried_per_passage_and_counted(
    acct: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    def script(passages: dict[str, str]) -> str:
        if len(passages) > 1 or "programme" in passages["P1"]:
            return "Here are the claims you asked for!"
        return json.dumps({"claims": [FINDING]})

    llm = use_model(monkeypatch, script)
    src = add_source(acct)
    extract(acct, src["id"])
    ex = claims(acct, src["id"])["extraction"]
    assert len(llm.requests) == 3  # the pair, then each passage alone
    assert (ex["status"], ex["accepted_count"], ex["chunks_failed"]) == ("completed", 1, 1)


def test_extraction_fails_visibly_when_no_output_is_readable(
    acct: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_model(monkeypatch, lambda passages: "no")
    src = add_source(acct)
    run = extract(acct, src["id"])
    ex = claims(acct, src["id"])["extraction"]
    assert ex["status"] == "failed"
    assert ex["error"] == "The model's output could not be read for any passage."
    job = acct.client.get(f"/jobs/{run['job_id']}", headers=acct.headers).json()
    assert job["status"] == "failed"


def test_extraction_needs_a_language_model() -> None:
    a = signup(TestClient(app), "nomodel@example.com")
    src = add_source(a)
    r = a.client.post(f"/sources/{src['id']}/claims/extract", headers=a.headers)
    assert r.status_code == 409 and "language model" in r.json()["detail"]
    assert claims(a, src["id"])["model"] is None


def test_reprocessing_waits_for_extraction_then_clears_it(
    acct: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_model(monkeypatch, full_script)
    src = add_source(acct)
    extract(acct, src["id"])
    with get_sessionmaker()() as db:  # a run still in progress
        set_tenant(db, uuid.UUID(acct.workspace_id))
        db.add(
            ClaimExtraction(
                workspace_id=uuid.UUID(acct.workspace_id),
                document_id=uuid.UUID(src["id"]),
                status="running",
                prompt_ref="claim_extraction@v1:test",
            )
        )
        db.commit()
    r = acct.client.post(f"/sources/{src['id']}/reingest", headers=acct.headers)
    assert r.status_code == 409 and "claim extraction" in r.json()["detail"]
    r = acct.client.post(f"/sources/{src['id']}/claims/extract", headers=acct.headers)
    assert r.status_code == 409 and "already" in r.json()["detail"]

    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(acct.workspace_id))
        for run in db.scalars(select(ClaimExtraction).where(ClaimExtraction.status == "running")):
            run.status = "completed"
        db.commit()
    r = acct.client.post(f"/sources/{src['id']}/reingest", headers=acct.headers)
    assert r.status_code == 200, r.text
    page = claims(acct, src["id"])
    assert page["extractions"] == [] and page["extraction"] is None


def test_an_extraction_from_another_source_is_not_found(
    acct: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_model(monkeypatch, full_script)
    first = add_source(acct)
    second = add_source(acct, REPORT.replace("Urban Heat", "Rural Heat"))
    run = extract(acct, first["id"])
    r = acct.client.get(
        f"/sources/{second['id']}/claims",
        params={"extraction_id": run["id"]},
        headers=acct.headers,
    )
    assert r.status_code == 404


def test_a_quote_cited_to_the_wrong_passage_is_attributed_where_it_is(
    acct: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    cost = "The green corridor programme cost $1.2 million."
    use_model(monkeypatch, lambda p: json.dumps({"claims": [claim("P1", cost, cost)]}))
    src = add_source(acct)
    extract(acct, src["id"])
    [found] = claims(acct, src["id"])["claims"]
    assert found["chunk"]["section_path"] == "Costs"  # P2, though the model said P1


def test_a_looping_answer_cut_off_at_the_limit_is_retried_per_passage(
    acct: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    def script(passages: dict[str, str]) -> str:
        return TRUNCATED if len(passages) > 1 else json.dumps({"claims": []})

    llm = use_model(monkeypatch, script)
    src = add_source(acct)
    extract(acct, src["id"])
    ex = claims(acct, src["id"])["extraction"]
    assert len(llm.requests) == 3 and llm.requests[0].max_tokens == 4000
    assert (ex["status"], ex["chunks_failed"]) == ("completed", 0)
