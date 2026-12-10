"""The A/B/C eval harness end to end on a scripted model, and its statistics."""

import json
from pathlib import Path

import pytest

from creatoros.db.session import get_sessionmaker, set_tenant
from creatoros.eval import manifest, metrics, report, runner
from creatoros.eval.metrics import LabelledClaim
from tests.helpers import PASSWORD, Account
from tests.test_claims import REPORT, acct  # noqa: F401
from tests.test_verification import Judge, model  # noqa: F401


def write_manifest(tmp_path: Path, licence: str = "CC-BY-4.0") -> Path:
    (tmp_path / "heat.md").write_text(REPORT)
    path = tmp_path / "manifest.json"
    paper = {
        "id": "heat",
        "title": "Urban heat",
        "file": "heat.md",
        "url": "https://example.org/heat",
        "licence": licence,
        "domain": "urban",
        "brief": "Explain urban trees.",
        "key_findings": ["Street trees lowered surface temperatures by 4.5 °C.", "Cost $1.2m."],
    }
    path.write_text(json.dumps({"name": "pilot", "papers": [paper]}))
    return path


def test_the_manifest_needs_open_licences_and_its_files(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="licence"):
        manifest.load(write_manifest(tmp_path, licence="All rights reserved"))
    path = write_manifest(tmp_path)
    (tmp_path / "heat.md").unlink()
    with pytest.raises(ValueError, match=r"heat\.md"):
        manifest.load(path)


def test_a_run_compares_three_systems_and_reports_from_human_labels(
    tmp_path: Path,
    acct: Account,  # noqa: F811
    model: Judge,  # noqa: F811
) -> None:
    data, root = manifest.load(write_manifest(tmp_path))
    out = tmp_path / "run"
    results = runner.run(
        data, root, acct.client, acct.email, PASSWORD, ["article"], out, log=lambda *_: None
    )
    record = results["papers"]["heat"]
    a, b, c = (record["systems"][s]["article"] for s in "ABC")
    assert a["prompt_ref"].startswith("eval_direct@v1:") and b["prompt_ref"].startswith(
        "eval_rag@v1:"
    )
    assert b["passages"] and b["passages"][0]["id"] == "P1"
    # C was corrected (the scripted judge fails the invented 40% and "best programme").
    assert c["final_id"] != c["generated_id"] and c["first_counts"]["unsupported"] >= 1
    assert c["final_counts"].get("unsupported", 0) == 0
    assert [x["covered"] for x in c["coverage"]] == ["yes", "no"]  # finding 2 not answered
    assert json.loads((out / "results.json").read_text())["papers"]["heat"]["project_id"]

    # A person labels two claims of C's output; another person labels one of them too.
    pid = record["project_id"]
    page = acct.client.get(
        f"/projects/{pid}/contents/{c['final_id']}/verifications", headers=acct.headers
    ).json()
    first, second = page["claims"][:2]
    base = f"/projects/{pid}/verifications/{c['verification_id']}/claims"
    for claim, verdict in ((first, "supported"), (second, "unsupported")):
        r = acct.client.put(
            f"{base}/{claim['id']}/review", json={"verdict": verdict}, headers=acct.headers
        )
        assert r.status_code == 200, r.text

    with get_sessionmaker()() as db:
        set_tenant(db, results["workspace_id"])
        text = report.write(db, results, out)
    none = report.NONE
    assert f"| Claim support precision | {none} | {none} | 50.0% |" in text
    assert "matched the human label on 50.0% of 2 claims" in text
    assert "eval_direct@v1:" in text and "content_verify@v1:" in text
    csv_rows = (out / "claims.csv").read_text().splitlines()
    assert csv_rows[0].startswith("paper,system,format,verifier")
    assert (
        sum(1 for row in csv_rows if row.endswith(",supported,") or row.endswith(",unsupported,"))
        == 2
    )


def test_kappa_and_the_paired_bootstrap() -> None:
    pairs = [("supported", "supported")] * 8 + [("supported", "unsupported")] * 2
    pairs += [("unsupported", "unsupported")] * 8 + [("unsupported", "supported")] * 2
    assert metrics.cohen_kappa(pairs) == pytest.approx(0.6)
    assert metrics.cohen_kappa([("supported", "supported")]) is None  # no variation
    assert metrics.accuracy(pairs) == pytest.approx(0.8)

    same = metrics.paired_bootstrap({"p1": (0.5, 0.7), "p2": (0.4, 0.6), "p3": (0.6, 0.8)})
    assert same is not None and same.mean == pytest.approx(0.2) and same.n == 3
    assert same.low == pytest.approx(0.2) and same.high == pytest.approx(0.2)
    mixed = metrics.paired_bootstrap({"p1": (0.5, 0.9), "p2": (0.5, 0.4), "p3": (None, 0.1)})
    assert mixed is not None and mixed.n == 2 and mixed.low < mixed.mean < mixed.high

    claims = [
        LabelledClaim("p", "C", "article", "supported", True, ["supported", "unsupported"]),
        LabelledClaim("p", "C", "article", "unsupported", False, ["unsupported"]),
        LabelledClaim("p", "C", "article", "supported", True, []),
    ]
    assert metrics.rate(claims, metrics.SUPPORTED) == pytest.approx(0.5)
    assert metrics.rate(claims, metrics.SUPPORTED, judge=True) == pytest.approx(2 / 3)
    assert metrics.citation_correctness(claims) == 1.0
    assert metrics.annotator_pairs(claims) == [("supported", "unsupported")]


def test_the_runner_signs_in_again_when_its_token_expires(acct: Account) -> None:  # noqa: F811
    api = runner.Api(acct.client, acct.email, PASSWORD)
    api.headers = {"Authorization": "Bearer expired"}
    assert api.call("GET", "/me")["current_workspace_id"] == str(api.workspace_id)
