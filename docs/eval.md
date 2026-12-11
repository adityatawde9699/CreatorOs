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

# Evaluation (media and clips)

These numbers come from stored rows and are computed in code. Each one is shown with its n.

## Per item: the Evaluation panel
The **Evaluation** panel on a media item's page (`GET /media/{id}/stats`) shows:

- **Word error rate against your corrections.** Edit the transcript where it's wrong. The first edit of a segment keeps the model's original text, and WER compares the two (substitutions, deletions and insertions, after case-folding and removing punctuation). Segments you haven't edited count as correct, so the figure is a full WER only once someone has checked the whole transcript. The WER of the edited segments alone is shown too.
- **Clip decisions.** Counts by status. Acceptance is approved ÷ (approved + rejected). Clips trimmed or merged by a person are also counted.
- **Rendering.** Seconds of rendering (job start to finish) per minute of output, over finished renders.
- **AI cost.** The sum of the recorded usage estimates for this item's jobs, and the cost per approved clip. Local models have no price.
- **Time to approved clips.** Time from adding the item to the 1st, 3rd and 5th approved clip.

## Moment detection against human marks
1. Someone who has **not** seen the detections watches the item and marks the stretches they would clip. Save them as JSON:
   ```json
   {"media_id": "…", "annotator": "initials",
    "marked": [{"start": "1:05", "end": "1:40", "note": "why trees cool streets"}]}
   ```
   Times may be given in seconds or as m:ss / h:mm:ss.
2. Run (with the item's workspace account):
   ```bash
   cd apps/api
   CREATOROS_EVAL_PASSWORD=… uv run python -m creatoros.eval moments --marked marks.json --email you@example.com
   ```
3. The command writes `marks.scores.json` and `marks.scores.md`. They give precision, recall, F1 and the mean IoU of matched pairs at IoU ≥ 0.3, 0.5 and 0.7, for all detected moments and for the top 5 and top 10. Matching is one to one, highest overlap first. Detected spans are used as detected, not as later trimmed.

## Timed study: manual vs CreatorOS
The goal is to measure the time to N approved clips (we suggest N = 3) from the same recording.
- **Manual arm:** in an editor of the participant's choice, time from opening the recording to exporting N clips they are happy with. Record the time yourself.
- **CreatorOS arm:** upload the recording, then review, trim and approve clips. The panel's "time to approved clips" is the measurement. It starts when the item is added, so it includes processing time.
- Use different recordings for the two arms with each participant, or alternate the order between participants, so that knowing the content doesn't favour the second arm. Report each participant's times and the median, with n.
