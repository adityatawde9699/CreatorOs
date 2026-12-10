# Evaluation (A/B/C)

Compares three ways of writing content about a research paper:

- **A**: the model writes from the paper's full text (no retrieval, claims or verification).
- **B**: the model writes from passages found by the product's hybrid search, citing them.
- **C**: the full pipeline: claims with verified quotes, a plan, writing with citations,
  verification, and correction.

Every output is verified by the same verifier (AI judge plus code checks). People then label each
atomic claim with one of five verdicts. The report's headline numbers come from those human
labels; the verifier's own numbers and key-finding coverage are reported separately as AI
estimates.

## 1. Dataset

Make a folder `eval/datasets/<name>/` with `manifest.json` (see
`eval/datasets/manifest.example.json`) and the papers under `papers/`. Each paper needs an open
licence (CC-BY or CC0; others are refused), its source URL, a domain, and key findings written by
a person. Aim for 20–30 papers across at least 4 domains. Papers and runs are not committed.

## 2. Account

Create an account for the eval in the web app, enable AI and add the model to test
(Settings → AI providers). Every model call is billed by its provider; the report shows the
estimated cost per output where a price is recorded (`uv run python -m creatoros.cli set-price`).

## 3. Run

Needs Postgres and the object store (`docker compose -f infra/docker-compose.dev.yml up -d`),
not the API or worker: the command calls the API in-process and runs jobs inline.

```bash
cd apps/api
export CREATOROS_EVAL_PASSWORD='<the eval account password>'
uv run python -m creatoros.eval run --manifest ../../eval/datasets/<name>/manifest.json \
  --email <eval account email> --formats article,linkedin_post
```

Each paper becomes a project in the eval workspace with A's, B's and C's drafts. For C, every
correction proposal is accepted and the corrected version is verified again (only in the eval;
in the product a person decides). Results go to `runs/<time>/results.json` next to the manifest.

## 4. Label

Sign in to the eval workspace and open each project. In each final draft's Verification card,
choose **In the draft**, select a sentence and give every claim your verdict. The draft list
does not say which system wrote a draft; `results.json` does. For agreement, a second person
labels at least 20% of the same claims (same projects, their own account in the workspace).

## 5. Report

```bash
uv run python -m creatoros.eval report --results ../../eval/datasets/<name>/runs/<time>/results.json
```

Writes `report.md`, `claims.csv` and `summary.csv` next to `results.json`:

- From human labels: claim support precision (supported or partly supported), unsupported
  rate, contradiction rate, citation correctness (claims in cited sentences), with C − A and
  C − B as per-paper paired differences and 95% bootstrap intervals.
- Agreement: Cohen's κ between the two annotators on the overlap.
- Verifier accuracy: agreement and κ between the verifier and the human label, with the
  confusion matrix.
- AI estimates: the verifier's verdict rates and key-finding coverage.
- Cross-format consistency (code), seconds per output, model latency and estimated cost.
- The writer and verifier models and prompt versions.

## Limits

- The draft view shows each draft's prompt version, which names the system; annotators should
  not rely on it.
- Atomic claims are split by the verifier's model, so the unit being labelled depends on it.
- Coverage is judged by a model, and is reported as an AI estimate.
