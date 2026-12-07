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


if __name__ == "__main__":
    main()
