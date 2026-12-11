# CreatorOS developer commands. Run `make help` for the list.
.DEFAULT_GOAL := help
COMPOSE := docker compose -f infra/docker-compose.dev.yml
API := cd apps/api &&
WEB := cd apps/web &&

.PHONY: help setup dev services stop migrate test lint lint-api lint-web build-web e2e check gen-api

help:  ## Show this help
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  make %-10s %s\n", $$1, $$2}'

setup:  ## Install API and web dependencies and the Playwright browser
	$(API) uv sync --frozen --extra transcription
	$(WEB) npm ci --no-audit --no-fund
	$(WEB) npx playwright install --only-shell chromium

dev:  ## Run everything locally: containers, migrations, API, worker and web (Ctrl-C stops)
	@scripts/dev.sh

services:  ## Start Postgres, Redis and the object store and wait until healthy
	$(COMPOSE) up -d --wait

stop:  ## Stop the containers (data is kept)
	$(COMPOSE) stop

migrate:  ## Apply database migrations
	$(API) uv run alembic upgrade head

test: services  ## API test suite (real Postgres, Redis and object store)
	$(API) uv run pytest -q

lint: lint-api lint-web  ## All static checks

lint-api: services migrate  ## ruff, ruff format check, mypy (strict), migration drift
	$(API) uv run ruff check . && uv run ruff format --check . && uv run mypy creatoros
	$(API) uv run alembic check

lint-web:  ## eslint and TypeScript
	$(WEB) npm run lint && npm run typecheck

build-web:  ## Production build of the web app
	$(WEB) NEXT_TELEMETRY_DISABLED=1 npm run build

e2e:  ## Playwright end-to-end tests against an isolated stack (own DB, bucket and ports)
	@scripts/e2e.sh

check: lint test build-web e2e  ## Everything CI runs

gen-api:  ## Regenerate the web API client after changing the API
	$(WEB) npm run gen:api
