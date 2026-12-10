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
        found = [c("The programme cost $1.2 million.", "supported", "C3")]
        if "40%" in sentence:
            found.append(c("The programme covers 40% of the city.", "supported", "C3"))  # invented
        return found
    if "best programme" in sentence:
        return [c("It is the best programme in Europe.", "unsupported", *ids)]
    return []


class Judge(FakeModel):
    def __init__(self) -> None:
        super().__init__()
        self.unreadable = False
        self.unreadable_fix = False

    def generate(self, request: LLMRequest) -> LLMResult:
        if (request.system or "").startswith("You correct one sentence"):
            return self.correct(request)
        if (request.system or "").startswith("You check which of a paper's key findings"):
            self.requests.append(request)
            found = [{"finding": 1, "covered": "yes", "reason": "Stated with 4.5 °C."}]
            return LLMResult(
                text=json.dumps({"findings": found}),
                model=request.model,
                finish_reason="stop",
                truncated=False,
                refused=False,
                usage=(),
            )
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

    def correct(self, request: LLMRequest) -> LLMResult:
        """Drops the invented 40%; keeps overselling the programme, so that one gets removed."""
        self.requests.append(request)
        sentence = re.search(r"^Sentence: “(.*)”$", request.messages[0].content, re.M)
        assert sentence is not None
        if self.unreadable_fix:
            text = "not json"
        elif "4.5 °C" in sentence.group(1):
            text = json.dumps(
                {
                    "action": "rewrite",
                    "sentence": "In the 2019 heatwave, street trees cut surface temperatures "
                    "by 4.5 °C [C1].",
                    "explanation": "Reordered as asked.",
                }
            )
        elif "programme cost" in sentence.group(1):
            text = json.dumps(
                {
                    "action": "rewrite",
                    "sentence": "The programme cost $1.2 million [C3].",
                    "explanation": "Removed the 40% coverage, which no evidence states.",
                }
            )
        else:
            text = json.dumps(
                {
                    "action": "rewrite",
                    "sentence": "It is one of the best programmes in Europe [C3].",
                    "explanation": "Softened the claim.",
                }
            )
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


def corrections(acct: Account, pid: str, cid: str, run_id: str) -> dict[str, Any]:  # noqa: F811
    r = acct.client.post(
        f"/projects/{pid}/contents/{cid}/corrections",
        json={"verification_id": run_id},
        headers=acct.headers,
    )
    assert r.status_code == 202, r.text
    page: dict[str, Any] = acct.client.get(
        f"/projects/{pid}/contents/{cid}/corrections", headers=acct.headers
    ).json()
    return page


def test_corrections_are_reverified_proposed_and_applied_only_when_accepted(
    acct: Account,  # noqa: F811
    model: Judge,
) -> None:
    pid, cid = draft(acct)
    run = verify(acct, pid, cid)["run"]
    page = corrections(acct, pid, cid, run["id"])
    fix = page["correction"]
    assert fix["status"] == "ready" and fix["prompt_ref"].startswith("content_correct@v1:")
    assert fix["sentences_total"] == fix["proposals_done"] == 2
    cost, best = page["proposals"]

    # The invented 40% is dropped, and the rewrite passes re-verification in one round.
    assert cost["original"].startswith(
        "The programme cost $1.2 million [C3], and it now covers 40%"
    )
    assert (cost["action"], cost["proposed"]) == (
        "rewrite",
        "The programme cost $1.2 million [C3].",
    )
    assert [a["passed"] for a in cost["attempts"]] == [True]
    assert cost["problems"][0]["text"] == "The programme covers 40% of the city."
    assert cost["decision"] == "pending"

    # The overselling sentence still oversells after two tries: remove. Its rewrite may cite C3,
    # which its paragraph cites, but the judge still finds "best" unsupported.
    assert best["action"] == "remove" and best["proposed"] == ""
    assert [a["passed"] for a in best["attempts"]] == [False, False]
    assert [p["verdict"] for p in best["attempts"][0]["problems"]] == ["unsupported"]
    assert best["explanation"] == "No rewrite was supported by the evidence after 2 attempts."

    base = f"/projects/{pid}/corrections/{fix['id']}"
    r = acct.client.post(f"{base}/apply", headers=acct.headers)
    assert r.status_code == 409 and "Accept at least one" in r.json()["detail"]
    for p, decision in ((cost, "accepted"), (best, "accepted")):
        r = acct.client.patch(
            f"{base}/proposals/{p['id']}", json={"decision": decision}, headers=acct.headers
        )
        assert r.status_code == 200 and r.json()["decision"] == decision
    r = acct.client.post(f"{base}/apply", headers=acct.headers)
    assert r.status_code == 201, r.text
    new = r.json()
    assert new["version"] == 2 and new["parent_id"] == cid and new["status"] == "ready"
    assert new["body"] == ARTICLE.strip().replace(
        "The programme cost $1.2 million [C3], and it now covers 40% of the city [C3].\n"
        "Some say it is the best programme in Europe [C9].",
        "The programme cost $1.2 million [C3].",
    )
    assert new["problems"] == []  # the 40% and the unknown C9 are gone
    original = acct.client.get(f"/projects/{pid}/contents/{cid}", headers=acct.headers).json()
    assert original["body"] == ARTICLE.strip()  # never edited

    again = acct.client.post(f"{base}/apply", headers=acct.headers)
    assert again.status_code == 409
    late = acct.client.patch(
        f"{base}/proposals/{cost['id']}", json={"decision": "rejected"}, headers=acct.headers
    )
    assert late.status_code == 409
    page = acct.client.get(f"/projects/{pid}/contents/{cid}/corrections", headers=acct.headers)
    assert page.json()["correction"]["applied_content_id"] == new["id"]


def test_unreadable_corrections_are_proposed_as_removals_with_the_reason(
    acct: Account,  # noqa: F811
    model: Judge,
) -> None:
    pid, cid = draft(acct)
    run = verify(acct, pid, cid)["run"]
    model.unreadable_fix = True
    page = corrections(acct, pid, cid, run["id"])
    assert {p["action"] for p in page["proposals"]} == {"remove"}
    assert {p["explanation"] for p in page["proposals"]} == {
        "The model's answer could not be read, so no rewrite was checked."
    }


def test_nothing_to_correct_and_runs_of_other_drafts_are_refused(
    acct: Account,  # noqa: F811
    model: Judge,
) -> None:
    model.article = "# Trees\n\nStreet trees lowered surface temperatures by 4.5 °C [C1]."
    pid, cid = draft(acct)
    run = verify(acct, pid, cid)["run"]
    r = acct.client.post(
        f"/projects/{pid}/contents/{cid}/corrections",
        json={"verification_id": run["id"]},
        headers=acct.headers,
    )
    assert r.status_code == 409 and "Nothing to correct" in r.json()["detail"]
    plan_id = acct.client.get(f"/projects/{pid}", headers=acct.headers).json()["plans"][0]["id"]
    other = acct.client.post(
        f"/projects/{pid}/contents",
        json={"plan_id": plan_id, "format": "linkedin_post"},
        headers=acct.headers,
    ).json()["id"]
    r = acct.client.post(
        f"/projects/{pid}/contents/{other}/corrections",
        json={"verification_id": run["id"]},
        headers=acct.headers,
    )
    assert r.status_code == 404


def test_drafts_that_state_a_claim_differently_are_flagged(
    acct: Account,  # noqa: F811
    model: Judge,
) -> None:
    pid, cid = draft(acct)
    r = acct.client.get(f"/projects/{pid}/consistency", headers=acct.headers)
    assert r.json() == {"drafts": r.json()["drafts"], "groups": []}  # one draft: nothing to compare
    model.article = ARTICLE.replace("4.5 °C", "5 °C")
    plan_id = acct.client.get(f"/projects/{pid}", headers=acct.headers).json()["plans"][0]["id"]
    post = acct.client.post(
        f"/projects/{pid}/contents",
        json={"plan_id": plan_id, "format": "linkedin_post"},
        headers=acct.headers,
    ).json()["id"]
    report = acct.client.get(f"/projects/{pid}/consistency", headers=acct.headers).json()
    assert {d["content_id"] for d in report["drafts"]} == {cid, post}
    [group] = report["groups"]  # 2019, 12%, 18%, $1.2 million and 40% all agree
    assert (group["claim_number"], group["kind"], group["status"]) == (1, "°C", "conflict")
    values = {d["format"]: d["values"] for d in group["drafts"]}
    assert values == {
        "article": [{"text": "4.5 °C", "in_source": True}],
        "linkedin_post": [{"text": "5 °C", "in_source": False}],
    }


def test_a_draft_exports_with_numbered_references(
    acct: Account,  # noqa: F811
    model: Judge,
) -> None:
    import io

    from docx import Document

    pid, cid = draft(acct)
    url = f"/projects/{pid}/contents/{cid}/export"
    md = acct.client.get(url, headers=acct.headers)
    assert md.status_code == 200 and md.headers["content-type"].startswith("text/markdown")
    assert (
        'filename="' in md.headers["content-disposition"]
        and "-article-v1.md" in (md.headers["content-disposition"])
    )
    text = md.text
    assert "lowered surface temperatures by 4.5 °C during the 2019 heatwave [1]." in text
    assert "The programme cost $1.2 million [3], and it now covers 40% of the city [3]." in text
    assert "best programme in Europe." in text  # C9 is not a claim: the marker goes
    refs = text.split("## References\n\n")[1].splitlines()
    assert len(refs) == 3 and refs[0].startswith("1. ") and "“" in refs[0]

    bare = acct.client.get(
        url, params={"format": "text", "references": False}, headers=acct.headers
    )
    assert bare.headers["content-type"].startswith("text/plain")
    assert bare.text.startswith("COOLER STREETS\n\nWhy trees matter\n")
    assert "heatwave." in bare.text and "[" not in bare.text and "References" not in bare.text

    doc = acct.client.get(url, params={"format": "docx"}, headers=acct.headers)
    assert doc.status_code == 200
    paragraphs = [p.text for p in Document(io.BytesIO(doc.content)).paragraphs]
    assert paragraphs[0] == "Cooler streets" and "References" in paragraphs
    assert any(p.endswith("2019 heatwave [1].") for p in paragraphs)


def test_people_edit_review_and_regenerate_sentences(
    acct: Account,  # noqa: F811
    model: Judge,
) -> None:
    pid, cid = draft(acct)
    page = verify(acct, pid, cid)
    run = page["run"]
    body = ARTICLE.strip()

    # Edits: a hand rewrite and a removal, as a new version with citations checked again.
    cost = "The programme cost $1.2 million [C3], and it now covers 40% of the city [C3]."
    best = "Some say it is the best programme in Europe [C9]."
    url = f"/projects/{pid}/contents/{cid}/edits"
    edits = [
        {
            "start": body.index(cost),
            "end": body.index(cost) + len(cost),
            "text": "The programme  cost $1.2 million [C3].",
        },
        {"start": body.index(best), "end": body.index(best) + len(best), "text": ""},
    ]
    r = acct.client.post(url, json={"edits": edits}, headers=acct.headers)
    assert r.status_code == 201, r.text
    new = r.json()
    assert new["parent_id"] == cid and new["version"] == 2 and new["problems"] == []
    assert new["body"].endswith("[C2].\nThe programme cost $1.2 million [C3].")
    overlap = [edits[0], {**edits[0], "text": "x"}]
    assert acct.client.post(url, json={"edits": overlap}, headers=acct.headers).status_code == 409
    outside = [{"start": 0, "end": len(body) + 5, "text": "x"}]
    assert acct.client.post(url, json={"edits": outside}, headers=acct.headers).status_code == 409

    # Reviews: your own verdict on a claim, shown back to you; None clears it.
    claim = page["claims"][0]
    review = f"/projects/{pid}/verifications/{run['id']}/claims/{claim['id']}/review"
    r = acct.client.put(review, json={"verdict": "partially_supported"}, headers=acct.headers)
    assert r.status_code == 200 and r.json()["verdict"] == "partially_supported"
    again = verify_page(acct, pid, cid)["claims"][0]
    assert (again["my_review"], again["reviews"]) == ("partially_supported", 1)
    acct.client.put(review, json={"verdict": None}, headers=acct.headers)
    assert verify_page(acct, pid, cid)["claims"][0]["reviews"] == 0

    # Regenerate: rewrite a chosen sentence that passed verification.
    first = page["sentences"][0]["index"]
    fixes = f"/projects/{pid}/contents/{cid}/corrections"
    r = acct.client.post(
        fixes,
        json={"verification_id": run["id"], "sentence_indices": [first]},
        headers=acct.headers,
    )
    assert r.status_code == 202, r.text
    [p] = acct.client.get(fixes, headers=acct.headers).json()["proposals"]
    assert p["action"] == "rewrite" and p["proposed"].startswith("In the 2019 heatwave")
    assert p["problems"][0]["verdict"] == "requested"
    bad = {"verification_id": run["id"], "sentence_indices": [999]}
    assert acct.client.post(fixes, json=bad, headers=acct.headers).status_code == 409


def verify_page(acct: Account, pid: str, cid: str) -> dict[str, Any]:  # noqa: F811
    page: dict[str, Any] = acct.client.get(
        f"/projects/{pid}/contents/{cid}/verifications", headers=acct.headers
    ).json()
    return page
