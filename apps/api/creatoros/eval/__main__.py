"""python -m creatoros.eval run|report|moments — see docs/eval.md."""

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m creatoros.eval")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run systems A, B and C on every paper and verify them")
    run.add_argument("--manifest", type=Path, required=True)
    run.add_argument(
        "--email", required=True, help="the eval account (password: $CREATOROS_EVAL_PASSWORD)"
    )
    run.add_argument(
        "--formats", default="article", help="comma-separated, e.g. article,linkedin_post"
    )
    run.add_argument("--out", type=Path, help="default: runs/<time> next to the manifest")
    report = sub.add_parser("report", help="write report.md and CSVs from a run and its labels")
    report.add_argument("--results", type=Path, required=True, help="a run's results.json")
    mom = sub.add_parser("moments", help="score detected moments against human-marked ones")
    mom.add_argument("--marked", type=Path, required=True, help="the annotator's JSON file")
    mom.add_argument(
        "--email",
        required=True,
        help="an account in the item's workspace ($CREATOROS_EVAL_PASSWORD)",
    )
    args = parser.parse_args()

    # Jobs run inline in this process; set before anything imports the Celery app.
    os.environ["CREATOROS_CELERY_EAGER"] = "true"
    from creatoros.config import get_settings

    get_settings.cache_clear()

    if args.command == "run":
        run_command(args)
    elif args.command == "moments":
        moments_command(args)
    else:
        report_command(args)


def run_command(args: argparse.Namespace) -> None:
    from fastapi.testclient import TestClient

    from creatoros.content import formats
    from creatoros.eval import manifest, runner
    from creatoros.main import app

    password = os.environ.get("CREATOROS_EVAL_PASSWORD")
    if not password:
        sys.exit("Set CREATOROS_EVAL_PASSWORD to the eval account's password.")
    data, root = manifest.load(args.manifest)
    chosen = [f.strip() for f in args.formats.split(",") if f.strip()]
    known = set(formats.SPECS)
    if not chosen or set(chosen) - known:
        sys.exit(f"Formats must be among: {', '.join(sorted(known))}")
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    out = args.out or args.manifest.parent / "runs" / stamp
    with TestClient(app) as client:
        runner.run(data, root, client, args.email, password, chosen, out)
    print(f"Results: {out / 'results.json'}")
    print("Label claims in the eval workspace, then: python -m creatoros.eval report --results ...")


def report_command(args: argparse.Namespace) -> None:
    import uuid

    from creatoros.db.session import get_sessionmaker, set_tenant
    from creatoros.eval import report

    results = report.load(args.results)
    with get_sessionmaker()() as db:
        set_tenant(db, uuid.UUID(results["workspace_id"]))
        report.write(db, results, args.results.parent)
    print(f"Report: {args.results.parent / 'report.md'}")


def moments_command(args: argparse.Namespace) -> None:
    import json

    from fastapi.testclient import TestClient

    from creatoros.eval import moments
    from creatoros.main import app

    password = os.environ.get("CREATOROS_EVAL_PASSWORD")
    if not password:
        sys.exit("Set CREATOROS_EVAL_PASSWORD to the account's password.")
    media_id, marked, meta = moments.load_marked(args.marked)
    with TestClient(app) as client:
        login = client.post("/auth/login", json={"email": args.email, "password": password})
        if login.status_code != 200:
            sys.exit("Could not sign in with that email and password.")
        h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        page = client.get(f"/media/{media_id}/moments", headers=h)
        item = client.get(f"/media/{media_id}", headers=h)
    if page.status_code != 200 or page.json().get("status") != "ready":
        sys.exit("That item has no finished moment detection in this account's workspace.")
    detected = moments.detected_spans(page.json())
    meta = {**meta, "media_id": media_id, "title": item.json().get("title", media_id)}
    result = moments.score(detected, marked)
    out = args.marked.with_suffix(".scores.json")
    out.write_text(json.dumps({"media_id": media_id, **result}, indent=1))
    report = args.marked.with_suffix(".scores.md")
    report.write_text(moments.markdown(result, meta))
    print(f"Scores: {out}\nReport: {report}")


if __name__ == "__main__":
    main()
