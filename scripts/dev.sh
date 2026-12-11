#!/usr/bin/env bash
# One command for local development: dependencies, migrations, API, worker (+ scheduler)
# and the web app with hot reload. Ctrl-C stops the app processes; `make stop` stops the
# containers.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

require docker uv npm curl
require_free_ports 8000 3000
services_up

cd "$ROOT/apps/api"
uv sync --frozen --quiet --extra transcription
uv run alembic upgrade head
uv run python -m creatoros.cli ensure-bucket

cd "$ROOT/apps/web"
[ -d node_modules ] || npm ci --no-audit --no-fund

trap 'exit 0' INT TERM
trap 'echo; echo "Stopping…"; stop_children; wait' EXIT

cd "$ROOT/apps/api"
run_prefixed api uv run uvicorn creatoros.main:app --reload --port 8000
run_prefixed worker uv run celery -A creatoros.jobs.celery_app worker -B \
  -Q ai,docs,media,analytics,publish,system -l info --concurrency 2
cd "$ROOT/apps/web"
run_prefixed web npm run dev -- --port 3000

wait_for_url http://127.0.0.1:8000/healthz "API" 60
wait_for_url http://127.0.0.1:3000/login "web app" 120
cat <<MSG

  CreatorOS is running
    Web app   http://localhost:3000
    API docs  http://localhost:8000/docs
    Storage   http://localhost:9101 (console)
  Press Ctrl-C to stop.

MSG
wait
