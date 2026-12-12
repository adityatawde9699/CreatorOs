# YouTube integration — verified capabilities

Read from the official Google documentation on 2026-12-12. The pages show no "last updated"
date. Anything marked **unconfirmed** was not stated on the pages read. It must be checked against
a live Google Cloud project before code relies on it.

Pages read:
- YouTube Analytics API: `developers.google.com/youtube/analytics/metrics`, `/dimensions`,
  `/channel_reports`, `/reference/reports/query`
- YouTube Reporting API: `developers.google.com/youtube/reporting/v1/reports`,
  `/reports/channel_reports`
- YouTube Data API v3: `developers.google.com/youtube/v3/determine_quota_cost`, `/getting-started`
- OAuth: `developers.google.com/identity/protocols/oauth2`, `/oauth2/web-server`, `/oauth2/scopes`;
  Google Cloud help 13463073 (app verification), 13464321 (verification requirements),
  15549945 (app audience: publishing status and user cap)
- YouTube Help: 9717005 (Advanced mode and export), 7628154 (impressions and CTR FAQ), 9314486
  (thumbnail impressions), 9314415 (key moments for retention), 9002587 (Insights)

## What we can read, and how

| Need | Source | Notes |
|---|---|---|
| Channel and video catalogue | Data API v3 `channels.list` → uploads playlist → `playlistItems.list` → `videos.list` | 1 unit per call (and per extra page) |
| Daily per-video views, watch time, likes, comments, shares, subscribers gained/lost, average view duration/percentage | Analytics API `reports.query`, `dimensions=day`, `filters=video==ID` | Reports return data only up to the last day for which every requested metric is available |
| Audience retention curve | Analytics API, `dimensions=elapsedVideoTimeRatio`, metrics `audienceWatchRatio`, `relativeRetentionPerformance` | **One video per query** (the video filter takes a single ID). 100 points per video. `audienceWatchRatio` can exceed 1 (re-watches). `relativeRetentionPerformance` is 0–1 against similar-length videos (0.5 = median). No day dimension. YouTube Help says retention data "typically takes 1–2 days to process" |
| Traffic sources | Analytics API `insightTrafficSourceType` (+ `insightTrafficSourceDetail` for top referrers) | Values include `YT_SEARCH`, `RELATED_VIDEO`, `BROWSE`… |
| Device, country, age/gender, subscribed status, `creatorContentType` (SHORTS, VIDEO_ON_DEMAND, LIVE_STREAM…) | Analytics API dimensions | Age and gender cover logged-in viewers only. Unknown country is `ZZ` |
| **Thumbnail impressions and impressions CTR** | **Not in the Analytics API.** Reporting API bulk reports `channel_reach_basic_a1` (date, channel_id, video_id → `video_thumbnail_impressions`, `video_thumbnail_impressions_ctr`) and `channel_reach_combined_a1` (adds traffic source and device) | See the Reporting API limits below. Older history only comes from a Studio export |
| Revenue | Analytics API, needs the `yt-analytics-monetary.readonly` scope and a YouTube Partner Program channel (otherwise 403) | Not planned for the first version |

The only metrics named "impressions" in the Analytics API are ad, card and annotation
impressions (`adImpressions` was formerly called `impressions`). None of them is thumbnail
impressions. **Never label them as thumbnail impressions or CTR.**

### Reporting API (bulk reports) limits
- A report is generated only after a reporting job is created (`jobs.create`). The first report
  can be fetched "within 48 hours"; each report covers one 24-hour day.
- After job creation, historical data is generated for the **previous 30 days only**. Historical
  reports stay downloadable for 30 days and normal reports for 60 days, so they must be downloaded
  and stored on a schedule.
- CSV output. Columns are read from the header row. Rows without metrics are omitted. Backfills
  come as new report IDs with the same start and end times, so the import must be idempotent per
  (video, day) and the newer report wins.

### Analytics API details
- `GET https://youtubeanalytics.googleapis.com/v2/reports`. Required parameters: `ids=channel==MINE`,
  `startDate`, `endDate`, `metrics`. Optional: `dimensions`, `filters`, `sort`, `maxResults`,
  `startIndex`.
- Dates are in **Pacific time**: DST days have 23 or 25 hours. Store the date as YouTube gives
  it, not converted.
- Since 2021-12-13, `averageViewDuration` and `averageViewPercentage` exclude looping-clip traffic.
- An unsupported combination returns HTTP 400 "The query is not supported".
- No numeric data delay is documented. Recent days are simply missing until complete, so
  incremental syncs re-fetch the last few days.

### Data API quota
- 10,000 units per day by default for list endpoints. `search.list` and `videos.insert` each have
  their own 100-call bucket. The quota resets at midnight Pacific. Every request costs at least 1
  unit, invalid ones included.
- Catalogue sync: 1 `channels.list` + ⌈videos/50⌉ `playlistItems.list` + ⌈videos/50⌉ `videos.list`.
  A 1,000-video channel costs about 41 units.
- More quota: "Quota extension request form for YouTube API Services"
  (support.google.com/youtube/contact/yt_api_form).
- Policy: stored API metadata must be **deleted or refreshed after 30 days**, so the catalogue
  refresh runs at least every 30 days.

## OAuth

- Authorization endpoint `https://accounts.google.com/o/oauth2/v2/auth`; token endpoint
  `https://oauth2.googleapis.com/token`; revoke endpoint `https://oauth2.googleapis.com/revoke`
  (the revoke URL came from a summary of the page, not a verbatim quote; check it live).
- `access_type=offline` returns a refresh token **only on the first authorization**. Re-consent
  needs `prompt=consent`. `include_granted_scopes=true` gives incremental authorization.
- **`state` is required** by our rules. Google recommends it against CSRF, and the response's
  state must match the one sent.
- **PKCE: unconfirmed for the web-server flow.** The pages read did not mention
  `code_challenge`/`S256` for web-server clients. Our rule requires PKCE, so the first live test
  must confirm Google accepts and enforces `code_challenge_method=S256` with a confidential web
  client. If it does not, record that in DECISIONS.md. The client secret and `state` remain.
- Scopes for read-only import: `https://www.googleapis.com/auth/youtube.readonly` and
  `https://www.googleapis.com/auth/yt-analytics.readonly`. The `reports.query` page says requests
  now also require access to `youtube.readonly`, so request both.
- **Whether these scopes are "sensitive" or "restricted" is unconfirmed.** The scope list read does
  not label them. The Cloud Console shows the category on the consent-screen page. Sensitive and
  restricted scopes need Google's app verification before production: a verified domain, privacy
  policy, demo video, and scope justification. Restricted scopes also need an annual security
  assessment.

### Refresh tokens (verbatim limits)
- **Testing publishing status:** refresh tokens expire in **7 days** (any scope beyond
  openid/email/profile), and the app is limited to **100 test users**. Self-hosted use in Testing
  mode therefore needs a reconnect every week, and the UI must say so.
- Unverified production apps: a lifetime cap of **100 new users** after the unverified-app
  screen. The cap cannot be reset.
- At most **100 refresh tokens per Google account per client ID**. Issuing more silently
  invalidates the oldest.
- A refresh token also stops working if the user revokes access, if it goes unused for 6 months,
  if the account exceeds its token limit, if a time-based grant expires, or if an admin restricts
  the service. Any of these returns `invalid_grant`: mark the connection as needing reconnection.
  Do not retry.

## YouTube Studio export (CSV import)

- Studio: Insights (Analytics) → **Advanced mode** → **Export current view** → choose a file
  format. Exports are **limited to 500 rows**.
- **Column names and file layout are unconfirmed.** The help pages do not list them. The
  import therefore never assumes column names. It shows the file's headers and the user maps each
  needed column (video ID or title, date, views, impressions, CTR…), and the stored rows are
  labelled `user_import` with the file name.
- Impressions definition (YouTube Help): a thumbnail shown for more than 1 second with at least
  50% visible, on YouTube surfaces only. External sites and embeds, the mobile website, YouTube
  Kids, YouTube Music, end screens and cards, notifications and email are **not counted**. Views can
  exceed impressions. Impressions CTR is computed only over views that came from counted
  impressions, so views ÷ impressions ≠ CTR. **Never compute CTR ourselves from views.**

## What this means for the build

1. Phase 3 analytics use the Analytics API for daily views, watch time, engagement, retention
   and traffic sources. Each value is labelled `api`.
2. Impressions and CTR come from the Reporting API (forward from job creation, plus 30 days back)
   or from a user-mapped Studio export (`user_import`). Both are shown with their source. Where
   neither exists, the UI says "not available from the API".
3. The CSV import is built first. It needs no Google project or verification, and it is how
   pre-connection history arrives.
4. The OAuth connection waits for a Google Cloud project owned by the user. The PKCE behaviour
   and the scope category must be confirmed live before it is called working.

## Packaging limits (read 2026-12-12)

From YouTube Help, "Video chapters" (support.google.com/youtube/answer/9884579), manual chapters
written as timestamps in the description:
- "Make sure that the first timestamp you list starts with 00:00."
- "Your video should have at least three timestamps listed in ascending order."
- "The minimum length for video chapters is 10 seconds."
- Accepted timestamp formats are not listed; we write `0:00` / `12:34` / `1:02:03`, the forms
  YouTube's own examples use. Chapters may be unavailable on channels with active strikes or
  without access to advanced features; no chapter-title length limit is stated.

From the Data API `videos` resource (developers.google.com/youtube/v3/docs/videos):
- `snippet.title`: at most 100 characters, any UTF-8 except `<` and `>`.
- `snippet.description`: at most 5,000 characters, any UTF-8 except `<` and `>`.
- `snippet.tags[]`: at most 500 characters in total, counting a single-space separator between
  tags and 2 extra characters for each tag that contains a space (it counts as quoted). Tags over
  100 characters, single-character ASCII/Latin-1 tags and duplicates are silently dropped.
These are API limits; the Studio UI may differ. Packages are validated against them.

## A/B tests of titles and thumbnails (read 2026-12-12)

From YouTube Help, "A/B test titles & thumbnails" (support.google.com/youtube/answer/13861714):
- Up to 3 titles and/or thumbnails per test (title only, thumbnail only, or both); desktop
  YouTube Studio only; advanced features required. Not available for Shorts, scheduled lives,
  premieres (until they end), made-for-kids, mature or private videos.
- A test "should be completed within two weeks"; changing the title or thumbnail during a
  test stops it. A small control group may see only the default.
- The winner is chosen by **watch time** ("we optimize tests for overall watch time over
  other metrics, like click-through-rate"), reported as watch time share. Outcomes: Winner,
  Performed same (pick the one you prefer), Inconclusive (the first option uploaded stays).
- Results appear only in Studio (the video's Details page or Analytics > Reach). The Data API
  v3 has no resource or method for tests (developers.google.com/youtube/v3/docs: only
  `thumbnails.set` touches thumbnails).

So CreatorOS records tests by hand: which packages were tested, dates, the outcome and the
watch time shares as YouTube showed them, labelled as entered by the user. No CTR or watch-time
prediction is made.

## What the connection does (built 2026-12-12)

- Scopes `youtube.readonly` and `yt-analytics.readonly`; `access_type=offline`,
  `prompt=consent`, PKCE S256, one-time `state` (10 minutes) tied to the starting browser by an
  HttpOnly cookie. Tokens are encrypted at rest. The callback's query is kept out of the logs.
- Checked against Google without signing in (2026-12-12): the consent URL with `code_challenge`
  is accepted and shows the sign-in page, and the token endpoint accepts the client's
  credentials. A full sign-in with PKCE, a refresh token and `channels.list` worked with a real
  account the same day. **Still unconfirmed:** whether Google *enforces* the PKCE verifier for
  web clients, and real per-video Analytics rows (the test channel had no videos).
- Every sync first asks the Analytics API one small question, so a disabled API is reported
  (`accessNotConfigured`) even for a channel with no videos.
- Sync: `channels.list` (mine) -> uploads playlist -> `videos.list` in fifties, then one
  Analytics query per public video (`dimensions=day`). Videos that are not public are skipped.
  Each sync re-reads the last 7 days. Upload times are stored as Pacific calendar days, to
  line up with Analytics days.
- A video that is deleted or made private loses its API data at the next sync; disconnecting
  deletes all API data.
- Not read yet: audience retention, traffic sources, and impressions/CTR (Reporting API).
