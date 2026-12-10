"""python -m creatoros.eval run|report — see docs/eval.md."""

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
    args = parser.parse_args()

    # Jobs run inline in this process; set before anything imports the Celery app.
    os.environ["CREATOROS_CELERY_EAGER"] = "true"
    from creatoros.config import get_settings

    get_settings.cache_clear()

    if args.command == "run":
        run_command(args)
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


if __name__ == "__main__":
    main()
