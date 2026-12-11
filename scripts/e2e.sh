#!/usr/bin/env bash
# End-to-end tests against a real, isolated stack: its own database, Redis DB, bucket and
# ports, so it never touches dev data and can run while `make dev` is up.
# Extra arguments go to Playwright, e.g. `scripts/e2e.sh --headed`.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

API_PORT=8010
WEB_PORT=3010
DB=creatoros_e2e

require docker uv npm curl
require_free_ports "$API_PORT" "$WEB_PORT"
services_up

echo "Recreating database $DB…"
"${COMPOSE[@]}" exec -T postgres psql -q -U creatoros -d postgres -v ON_ERROR_STOP=1 \
  -c "DROP DATABASE IF EXISTS $DB WITH (FORCE)" \
  -c "CREATE DATABASE $DB OWNER creatoros" \
  -c "GRANT CONNECT ON DATABASE $DB TO creatoros_app"
"${COMPOSE[@]}" exec -T postgres psql -q -U creatoros -d "$DB" -v ON_ERROR_STOP=1 \
  -c "CREATE EXTENSION IF NOT EXISTS vector"

export CREATOROS_DATABASE_URL="postgresql+psycopg://creatoros_app:dev-app-password@127.0.0.1:5442/$DB"
export CREATOROS_MIGRATION_DATABASE_URL="postgresql+psycopg://creatoros:dev-only-password@127.0.0.1:5442/$DB"
export CREATOROS_REDIS_URL="redis://127.0.0.1:6390/14"
export CREATOROS_S3_BUCKET="creatoros-e2e"
export CREATOROS_WEB_ORIGIN="http://localhost:$WEB_PORT"

cd "$ROOT/apps/api"
uv sync --frozen --quiet --inexact
uv run alembic upgrade head
uv run python -m creatoros.cli ensure-bucket
uv run python -c "import redis, os; redis.Redis.from_url(os.environ['CREATOROS_REDIS_URL']).flushdb()"

cd "$ROOT/apps/web"
[ -d node_modules ] || npm ci --no-audit --no-fund
echo "Building the web app…"
NEXT_PUBLIC_API_URL="http://localhost:$API_PORT" NEXT_TELEMETRY_DISABLED=1 npx next build >/dev/null

# Outside test-results/, which Playwright empties when it starts.
LOGS="$ROOT/apps/web/e2e-logs"
mkdir -p "$LOGS"
trap 'stop_children; wait 2>/dev/null' EXIT

cd "$ROOT/apps/api"
uv run uvicorn creatoros.main:app --port "$API_PORT" >"$LOGS/api.log" 2>&1 &
uv run celery -A creatoros.jobs.celery_app worker -B -Q ai,docs,media,analytics,publish,system \
  -l info --concurrency 2 >"$LOGS/worker.log" 2>&1 &
cd "$ROOT/apps/web"
NEXT_TELEMETRY_DISABLED=1 npx next start -p "$WEB_PORT" >"$LOGS/web.log" 2>&1 &

wait_for_url "http://127.0.0.1:$API_PORT/healthz" "API" 60
wait_for_url "http://127.0.0.1:$WEB_PORT/login" "web app" 60

E2E_BASE_URL="http://localhost:$WEB_PORT" E2E_API_URL="http://localhost:$API_PORT" \
  npx playwright test "$@"
