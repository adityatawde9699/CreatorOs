# CreatorOS
Cloud-first content intelligence platform for creators. Research → evidence-grounded content → verification → publishing → analytics.

## Development

### Ubuntu
Requirements: Docker with Compose, [uv](https://docs.astral.sh/uv/), Node.js 24, FFmpeg.
```bash
make setup   # install API and web dependencies and the Playwright browser (once)
make dev     # containers, migrations, API (:8000), worker + scheduler, web app (:3000); Ctrl-C stops
make check   # everything CI runs: lint, type checks, API tests, web build, end-to-end tests
make help    # all commands
```

### macOS
Requirements: Docker Desktop, [uv](https://docs.astral.sh/uv/), Node.js 24, FFmpeg, and Make.

1. Install the command-line tools and package manager:
```bash
xcode-select --install
```
Install [Homebrew](https://brew.sh/) if it is not already present, then install the remaining tools:
```bash
brew install uv node@24 ffmpeg make
brew install --cask docker
```

2. Start Docker Desktop from Applications and wait until Docker reports that it is running.

3. From the repository root, install dependencies and start the project:
```bash
make setup
make dev
```

The Node.js 24 binary must be available as `node`. If `node@24` is keg-only in Homebrew, add its `bin` directory to `PATH` or use a Node version manager to activate Node.js 24.

### Windows
The repository's development scripts use Bash and Make. Run the stack in WSL 2 with Ubuntu rather than PowerShell or Command Prompt.

1. In an administrator PowerShell, enable WSL 2:
```powershell
wsl --install -d Ubuntu
```
Restart Windows if prompted, open Ubuntu, and update the Linux packages.

2. Inside Ubuntu, install the Linux prerequisites:
```bash
sudo apt update
sudo apt install -y build-essential curl ffmpeg make
curl -LsSf https://astral.sh/uv/install.sh | sh
```

3. Install Docker Desktop for Windows, enable **Settings → Resources → WSL Integration**, and enable integration for your Ubuntu distribution. Restart Docker Desktop and verify from Ubuntu:
```bash
docker compose version
docker info
```

4. Install Node.js 24 inside Ubuntu. For example, using `nvm`:
```bash
curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.3/install.sh | bash
exec bash
nvm install 24
nvm use 24
node --version
```

5. Clone or open the repository inside the WSL 2 filesystem (for example, `/home/<user>/Projects/CreatorOS`), then run:
```bash
cd /home/<user>/Projects/CreatorOS
make setup
make dev
```

Do not run `make dev` from a Windows-mounted directory such as `/mnt/c/...`; Docker, file watching and Bash scripts are most reliable from the WSL filesystem.

### Development commands
`make e2e` runs the browser tests against an isolated stack (its own database, Redis DB, bucket and ports), so it is safe to run while `make dev` is up. `make stop` stops the containers and keeps their data.

Running the pieces by hand:
```bash
docker compose -f infra/docker-compose.dev.yml up -d --wait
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

### Sources
Upload a PDF, Word, Markdown or text file on the Sources page (or `POST /sources` with a verified file). A background job parses it into sections and passages, each with its page and heading path, and indexes them for keyword search. Semantic search is added when AI is enabled and an embedding provider is configured. Scanned PDFs are marked as needing OCR, which isn't supported yet.

### Claims
On a ready source, **Extract claims** (or `POST /sources/{id}/claims/extract`) runs a background job that asks the workspace's language model for the findings, statistics, definitions, causal statements and limitations in each passage. Code then checks every candidate: its supporting quote must appear in the cited passage word for word, and every number it states must appear in that quote with the same value and unit. Candidates that fail are kept as rejected, with the reason. Accepted claims link to their exact passage and page; near-duplicates are marked. Reference lists and acknowledgements are skipped. Results: `GET /sources/{id}/claims`.

### Projects
A project turns the claims in its sources into content. Add sources whose claims have been extracted; the project numbers their accepted claims once (C1, C2, …) and keeps those numbers, so a citation means the same claim in every format. **Plan with AI** drafts an outline in which each section lists the claims it may use, or you can write or edit the outline yourself; every change is a new version. Then write any format from the plan: article, YouTube script, Shorts script, LinkedIn post, Instagram caption, podcast script or presentation outline. The model sees only the numbered claims, never the raw sources. Code checks the result and lists problems: citations to unknown claims, claims cited outside their planned section, numbers that none of a sentence's cited claims contain, and output that was cut off. Selecting a citation shows the claim's source quote and page. API: `/projects`.

### Verification
On a ready draft, **Verify claims** (or `POST /projects/{id}/contents/{content_id}/verifications`) runs a background job. The model splits each sentence into atomic claims and judges each against the sentence's evidence: the claims it cites, with their source passages, or passages found by search when it cites none. Verdicts are supported, partly supported, can't verify, unsupported or contradicted, each with a rationale and the evidence used. Code checks then compare numbers, units, years, scope ("all", "worldwide") and hedges ("may") with the evidence, and can make a verdict stricter but never more lenient. The report lists every claim with its AI verdict, the checks and the evidence. Results: `GET /projects/{id}/contents/{content_id}/verifications`.

### Corrections
When a verification finds unsupported or contradicted claims, **Propose corrections** (`POST /projects/{id}/contents/{content_id}/corrections` with the `verification_id`) runs a background job. The model rewrites each failing sentence from that sentence's evidence only, and the rewrite is verified again with the same judge and code checks. A rewrite that still fails gets one more try with the new problems; after that the proposal is to remove the sentence. Every attempt is kept. Each proposal is shown as a word diff and must be accepted or rejected (`PATCH /projects/{id}/corrections/{correction_id}/proposals/{proposal_id}`). **Apply** (`POST /projects/{id}/corrections/{correction_id}/apply`) writes the accepted changes as a new version of the draft, with its citations checked again; the original version is never changed.

### Reviewing and editing a draft
In the Verification card, **In the draft** marks each sentence by its worst verdict. Select one to see its claims and evidence, give your own verdict on each claim (`PUT /projects/{id}/verifications/{run_id}/claims/{claim_id}/review`), edit or remove it (`POST /projects/{id}/contents/{content_id}/edits`, saved as a new version with citations checked again), or regenerate it from its evidence (a correction limited to that sentence: `sentence_indices` on the corrections request).

### Consistency across drafts
**Consistency across drafts** (`GET /projects/{id}/consistency`) compares the numbers and years that the latest version of each format writes next to the same cited claim, in code. A value missing from the source in one format is a conflict; different values that are all in the source are shown as differing.

### Export
`GET /projects/{id}/contents/{content_id}/export?format=markdown|text|docx&references=true` downloads a ready draft. Citation markers become numbered references (document, page and exact quote); with `references=false` they are removed.

### Evaluation
`uv run python -m creatoros.eval run` compares direct generation (A), retrieval-augmented generation (B) and the full pipeline (C) on open-access papers; people label the claims in the app, and `... eval report` writes Markdown and CSV with paired bootstrap intervals, annotator agreement and verifier accuracy. See `docs/eval.md`.

### Media
Upload video (MP4, MOV, MKV, WebM) or audio (MP3, WAV, M4A), up to 4 hours. ffprobe reads it and rejects files that aren't really media; the original is never changed. A `media.ingest` job makes a 720p H.264/AAC playback copy (AAC for audio), a 16 kHz mono WAV for speech, waveform peaks and a thumbnail grid and poster, checks each with ffprobe and stores it next to the original. Derived files count toward the workspace storage limit. The media page plays the copy with a seekable waveform and thumbnails. Processing uses the system FFmpeg; Ubuntu's build includes GPL components such as libx264, which matters if you redistribute it.

### Transcripts
A media item's speech is transcribed by the workspace's transcription provider (Settings → AI providers). Today that is Whisper running on your own server through [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (MIT): audio never leaves the machine, the GPU is used when available, and the model is downloaded once on first use. Install it with `uv sync --extra transcription` (`make setup` does this). Transcripts keep word timings; words are grouped into segments in code, click any word to jump there, and corrections keep the timing of the words you didn't change. Export SRT, WebVTT or text. Speaker labels aren't detected yet; you can add them by editing.

### Moments
Once an item has a transcript, **Find moments** ranks stretches that could stand alone as short clips. Each candidate is a run of whole sentences between the shortest and longest length you choose, and its score is a weighted sum of signals measured in code: a question followed by a real answer, a pause or a change of pace, a loudness spike against the speaker's last 30 seconds (measured with FFmpeg's EBU R128 filter, and only counted after a few seconds of setup), your keywords (exact and near matches), and, if AI is on, topic changes from the embedding model and a content rating from the language model (labelled as an AI estimate). Loudness alone never makes a moment. Every moment shows each signal's value, weight, contribution and reason. Each moment starts as a candidate clip you can favourite, approve or reject. **Trim** opens a zoomed waveform: drag either edge or step it a word at a time, and play the clip before saving; edges always land on word boundaries (with a short lead-in and tail that never cut into a neighbouring word). Select clips to **merge** them into one (up to 10 minutes). Finding moments again keeps the clips you decided on, trimmed or merged. Laughter and applause aren't detected yet.

### Vertical renders
**Render vertical** on a clip makes a 1080×1920 MP4 (H.264 High, 30 fps, 48 kHz stereo AAC, `+faststart`) for Shorts, Reels and TikTok. Layouts: a crop that follows the speaker's face (talking heads), a centre crop with an adjustable position, the whole frame on a blurred fill, a split with the full frame on top and a chosen corner (e.g. a facecam) below, and a waveform on a plain background for audio-only items. Captions are burned in from the transcript's word timings, a few words at a time with the spoken word highlighted, kept out of the area platforms cover with buttons. Loudness is set to −14 LUFS with a fixed gain and a peak limiter (found by measuring and correcting, so it never pumps). Before a render is kept, ffprobe and an EBU R128 measurement confirm the size, codecs, duration, loudness and peak, and the results are shown with the file. Renders count towards the workspace's storage. The face layout samples six frames a second, finds faces with OpenCV's YuNet model (MIT licence, bundled in `apps/api/creatoros/render/models/`), follows one person, detects cuts so the crop jumps between shots instead of panning across them, and returns to the centre during cut-aways; if too few frames have a face, it falls back to a centre crop and says so.
Above the render options, **Write an AI draft** suggests a title, a short description and hashtags written from that clip's transcript alone. Before it's shown, code checks that every number in it is one the clip actually says (otherwise the model is asked once more, then the draft fails with the reason) and keeps only hashtags made of the clip's own words, dropping generic ones like #fyp. The draft is labelled as AI-written; edit it and save to make it yours.

### Profile
The Profile page holds the creator, brand and audience profiles. Every value records where it came from: stated by you, marked as a guess, or (later) measured from your data. Guesses are labelled as such everywhere. The brand logo is chosen from checked images under Files.

### Channel
**Connecting YouTube (read-only).** Create a Google Cloud project, enable the YouTube Data API v3 and the YouTube Analytics API, set up the OAuth consent screen (External, Testing, with your Google account as a test user and the scopes `youtube.readonly` and `yt-analytics.readonly`), and create a Web application OAuth client with the redirect URI `http://localhost:8000/youtube/oauth/callback`. Put its ID and secret in `apps/api/.env` as `CREATOROS_YOUTUBE_CLIENT_ID` and `CREATOROS_YOUTUBE_CLIENT_SECRET`, restart, and click Connect YouTube on the Channel page. Public videos and their daily numbers sync once a day. In Testing mode Google ends access after 7 days, so you reconnect weekly. Disconnecting revokes access and deletes everything read from YouTube.

The Channel page imports CSV files exported from YouTube Studio (Analytics → Advanced mode → Export current view). You map the file's columns to metrics (YouTube doesn't document its column names, so suggestions are shown for review), state the period a file of totals covers, and import. Every value is labelled with the file it came from. Summaries show the median and the middle half of videos with the number of videos, and nothing below 5 videos. With daily files and publish dates, videos are also compared over their first 7 and 28 days.

Each video has a topic and a format you can edit in place; an AI model can suggest them from the titles (marked "AI", never replacing your own labels). Compare by topic, format or length shows the median and middle half of a metric per group with the number of videos.

### Workspace members
Owners add people who already have an account, by email, as editor or viewer (Settings → Workspace). Nothing is sent to them; removal takes effect on their next request, and a workspace always keeps an owner.

### AI providers
AI is off per workspace until an owner enables it (`PATCH /providers/settings`). Then add a provider in `POST /providers/configs`, using either a workspace key or a platform key from `CREATOROS_<PROVIDER>_API_KEY`. Check it with `POST /providers/configs/{id}/test`. A platform-wide default comes from `CREATOROS_DEFAULT_LLM_PROVIDER` and `CREATOROS_DEFAULT_LLM_MODEL`. Prices: `uv run python -m creatoros.cli list-prices` or `set-price`. Provider notes are in `docs/integrations/`.
Outside dev/test, set `CREATOROS_DATA_ENCRYPTION_KEYS` to a Fernet key (`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`).
