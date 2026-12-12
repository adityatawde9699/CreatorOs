"""Operational commands: `uv run python -m creatoros.cli <command>`."""

import argparse
import sys
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import create_engine, text

from creatoros import storage
from creatoros.config import get_settings


def _set_price(args: argparse.Namespace) -> None:
    """Prices are global and the app role can't write them, so this uses the owner connection."""
    engine = create_engine(get_settings().migration_database_url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "insert into model_price (id, provider, model, input_usd_per_mtok,"
                " output_usd_per_mtok, cache_read_usd_per_mtok, cache_write_usd_per_mtok,"
                " effective_from, source) values (gen_random_uuid(), :p, :m, :i, :o, :cr, :cw,"
                " :eff, :src)"
            ),
            {
                "p": args.provider,
                "m": args.model,
                "i": Decimal(args.input),
                "o": Decimal(args.output),
                "cr": Decimal(args.cache_read) if args.cache_read else None,
                "cw": Decimal(args.cache_write) if args.cache_write else None,
                "eff": datetime.now(UTC),
                "src": args.source,
            },
        )
    print(f"price set for {args.provider}/{args.model} (USD per million tokens)")


def _list_prices(_: argparse.Namespace) -> None:
    engine = create_engine(get_settings().migration_database_url)
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "select provider, model, input_usd_per_mtok, output_usd_per_mtok,"
                " cache_read_usd_per_mtok, effective_from, source from model_price"
                " order by provider, model, effective_from"
            )
        )
        for r in rows:
            print(" | ".join("" if v is None else str(v) for v in r))


def _render_posters(_: argparse.Namespace) -> None:
    """Make posters for finished renders that predate them (each workspace in its own tenant
    session, so row-level security still applies)."""
    import tempfile

    from sqlalchemy import select, text

    from creatoros.db.session import get_sessionmaker, set_tenant
    from creatoros.models import ClipRender, RenderStatus
    from creatoros.render import poster

    session = get_sessionmaker()
    with session() as db:
        workspaces = [row[0] for row in db.execute(text("select id from workspace"))]
    made = failed = 0
    for ws in workspaces:
        with session() as db:
            set_tenant(db, ws)
            todo = db.scalars(
                select(ClipRender).where(
                    ClipRender.status == RenderStatus.READY,
                    ClipRender.poster_key.is_(None),
                    ClipRender.storage_key.is_not(None),
                )
            ).all()
            for r in todo:
                assert r.storage_key is not None
                with tempfile.NamedTemporaryFile(suffix=".mp4") as tmp:
                    storage.download_file(r.storage_key, tmp.name)
                    key = poster.make(
                        tmp.name, r.end_seconds - r.start_seconds, r.workspace_id, r.asset_id, r.id
                    )
                if key:
                    r.poster_key = key
                    made += 1
                else:
                    failed += 1
            db.commit()
    print(f"posters made: {made}, failed: {failed}")


def openapi_json() -> str:
    import json

    from creatoros.main import app

    return json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(prog="creatoros.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("ensure-bucket", help="create the object-store bucket and its CORS rules")
    price = sub.add_parser("set-price", help="record a model price (USD per million tokens)")
    price.add_argument("provider")
    price.add_argument("model")
    price.add_argument("--input", required=True)
    price.add_argument("--output", required=True)
    price.add_argument("--cache-read")
    price.add_argument("--cache-write")
    price.add_argument("--source", required=True, help="where the price came from (URL + date)")
    sub.add_parser("list-prices", help="show the price table")
    sub.add_parser("openapi", help="print the OpenAPI schema (JSON) for client generation")
    sub.add_parser("render-posters", help="make posters for finished renders that have none")
    args = parser.parse_args()
    if args.command == "ensure-bucket":
        storage.ensure_bucket()
        print(f"bucket {storage.bucket()} ready")
    elif args.command == "set-price":
        _set_price(args)
    elif args.command == "list-prices":
        _list_prices(args)
    elif args.command == "openapi":
        sys.stdout.write(openapi_json())
    elif args.command == "render-posters":
        _render_posters(args)


if __name__ == "__main__":
    main()
