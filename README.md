# CreatorOS
Cloud-first content intelligence platform for creators. Research → evidence-grounded content → verification → publishing → analytics.

## Development (Ubuntu)
Requirements: Docker with Compose, [uv](https://docs.astral.sh/uv/), FFmpeg.
```bash
docker compose -f infra/docker-compose.dev.yml up -d
cd apps/api
uv run alembic upgrade head
uv run python -m creatoros.cli ensure-bucket
uv run uvicorn creatoros.main:app --reload --port 8000   # API docs at http://127.0.0.1:8000/docs
uv run celery -A creatoros.jobs.celery_app worker -B -Q ai,docs,media,analytics,publish,system -l info
```

### Web app
```bash
cd apps/web
npm install
npm run dev          # http://localhost:3000 (expects the API on :8000; see .env.example)
npm run gen:api      # regenerate the API client after changing the API
```

### AI providers
AI is off per workspace until an owner enables it (`PATCH /providers/settings`). Then add a provider in `POST /providers/configs`, using either a workspace key or a platform key from `CREATOROS_<PROVIDER>_API_KEY`. Check it with `POST /providers/configs/{id}/test`. A platform-wide default comes from `CREATOROS_DEFAULT_LLM_PROVIDER` and `CREATOROS_DEFAULT_LLM_MODEL`. Prices: `uv run python -m creatoros.cli list-prices` or `set-price`. Provider notes are in `docs/integrations/`.
Outside dev/test, set `CREATOROS_DATA_ENCRYPTION_KEYS` to a Fernet key (`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`).
