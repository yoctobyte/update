# Project Notes

## Meta / Handover

For shared multi-agent progress, handover, and git-state notes, read and update:

- `AGENTS.md`
- `docs/PROJECT_STATE.yaml`
- `docs/PROJECT_META.md`

Human-facing rule of thumb:

- `NOTES.md` = practical project instructions for a person opening the repo
- `AGENTS.md` = top-level agent compatibility entrypoint
- `docs/PROJECT_STATE.yaml` = structured project progress / goals
- `docs/tickets/` = bugs, todos and open decisions
- `docs/PROJECT_META.md` = deeper agent handover, status, and coordination notes

## First-time setup

After cloning, run these steps once before starting the app:

```bash
# 1. Generate .env with a secure secret key
./genenv.sh

# 2. Add your first town (sets admin password + initialises the database)
./addtown.sh <town> <port> <password>
# example: ./addtown.sh wageningen 6700 mypassword

# 3. Start all towns
./run.sh                  # production (gunicorn)
./run.sh --debug          # development (Werkzeug, single town, attached console)
./run.sh --test-render    # UI testing (read-only DB, no scheduler, port+100)
```

To rotate the secret key later (logs out all active sessions): run `./genenv.sh` again.

---

## Startup modes

### Production — `./run.sh`

Starts all towns in `towns.json` via gunicorn (1 worker, port from towns.json).
Runs `flask db upgrade` before starting each town. Scheduler starts and all
pipeline jobs fire immediately to drain any backlog since last run.

- PID file: `./<town>.pid`
- Scheduler: **enabled**
- Migrations: **run**
- Database: read-write

### Debug — `./run.sh --debug`

Runs a single town via Werkzeug's dev server (attached console, `use_reloader=False`).
Scheduler starts normally. Useful for backend development — not for UI testing, since
it runs on the production port and touches the live database.

- PID file: `./<town>.pid`
- Scheduler: **enabled**
- Migrations: **run**
- Database: read-write

> **Note:** `FLASK_DEBUG` is NOT exported in this mode. The Werkzeug reloader guard
> in `create_app()` is only meaningful when `use_reloader=True`. See
> `docs/postmortem_scheduler_startup_2026-03-27.md` for the full history.

### Test-render — `./run.sh --test-render`

Safe UI testing mode. Runs on port+100. Database is opened read-only at the OS
level (`sqlite?mode=ro`) so no writes are physically possible. Scheduler is
suppressed. Migrations are skipped. Admin write actions will surface SQLite
read-only errors (expected — this mode is for rendering only).

- PID file: `./<town>-test.pid`
- Scheduler: **disabled** (`TEST_RENDER=1` env var)
- Migrations: **skipped**
- Database: read-only (OS-level, `?mode=ro`)
- Port: configured port + 100

---

## Environment variables

| Variable | Required | Default | Description |
|---|---|---|---|
| `FLASK_SECRET_KEY` | yes | — | Session signing key. Set by `genenv.sh`. |
| `TOWN` | yes | — | Active town name. Set by run.sh / addtown.sh. |
| `PORT` | yes | — | Listen port. Set by run.sh from towns.json. |
| `ADMIN_PASSWORD_HASH` | yes | — | bcrypt hash. Set by run.sh from towns.json. |
| `DATA_ROOT` | no | `data/` | Root directory for per-town data. |
| `SITE_URL` | no | — | Public base URL, no trailing slash. Used in sitemap and absolute links. |
| `OPENAI_API_KEY` | no | `~/.config/openai_api_key.txt` | Falls back to key file if not set. |
| `OPENAI_MODEL_DEFAULT` | no | `gpt-4o-mini` | Model for routine LLM tasks (tagging, classification). |
| `OPENAI_MODEL_STRONG` | no | `gpt-4o` | Model for heavy tasks (summarisation, event import). |
| `EMBEDDING_MODEL` | no | `paraphrase-multilingual-MiniLM-L12-v2` | Sentence-transformers model for semantic search. |
| `FETCH_INTERVAL_MINUTES` | no | `15` | RSS/HTML fetch cadence. |
| `STORY_AUTOMERGE_THRESHOLD` | no | `0.92` | Cosine similarity above which articles auto-merge into a story. |
| `STORY_SUGGEST_THRESHOLD` | no | `0.85` | Cosine similarity above which a merge is suggested but not automatic. |
| `VERBOSE` | no | `1` | Set to `0` to suppress INFO logs. |
| `TEST_RENDER` | no | — | Set to `1` by `--test-render` mode. Disables scheduler, opens DB read-only. |
| `TESTING` | no | — | Set to `1` for test suites. Also disables scheduler. |

---

## Towns system

Each town is an independent deployment: its own database, config, cache, uploads,
port, and admin password. All towns are declared in `towns.json`:

```json
[
  { "town": "wageningen", "port": 6700, "password_hash": "<bcrypt>" }
]
```

`./addtown.sh <town> <port> <password>` hashes the password, appends the entry,
and runs `flask init-town` to create the data directory and initial config.

Data lives at `data/<town>/`:
```
data/<town>/
  database.db          # SQLite database (+ -shm, -wal when running)
  config.json          # Town identity: site_name, site_town, province, region_towns, …
  cache/html/          # Raw HTML fetch cache
  cache/snapshots/     # Timestamped gzip archive of all source fetches (from 2026-03-23)
  uploads/             # Admin-uploaded images (redactional posts, events)
```

---

## Data pipeline

Articles move through this pipeline on every scheduler cycle:

```
RSS/HTML sources
      │
      ▼ fetch_all_sources (every 15 min)
      │  fetch_all_watched (every 30 min for watched URLs)
      │
      ▼ extract_all_pending (every 5 min)
      │  LLM: title, summary, geo_scope, published_at extracted from raw HTML
      │  tag_untagged_articles (every 30 min)
      │  LLM: topic tags assigned
      │
      ▼ embed_pending (every 5 min)
      │  Sentence-transformer: 384-dim embedding stored in article_embeddings
      │
      ▼ cluster_new_articles (every 30 min)
      │  KNN over 30-day window → merge similar articles into Stories
      │
      ▼ evaluate_pending / update_frontpage (every 30 min)
         LLM: score article for frontpage relevance → frontpage_items
```

All jobs fire immediately at startup (`next_run_time=now`) to drain backlog.
A `misfire_grace_time=60s` prevents APScheduler from skipping them on slow starts.

---

## Scheduler guards

The scheduler must not start in:

| Context | Guard | Why |
|---|---|---|
| `flask db upgrade` / any Flask CLI | `sys.argv[0].stem == "flask"` | CLI fully imports `create_app()`; scheduler would fire all jobs during migration |
| Werkzeug reloader parent process | `FLASK_DEBUG=1` + not `WERKZEUG_RUN_MAIN` + not Flask CLI | Parent process only watches files; child (`WERKZEUG_RUN_MAIN=true`) is the real server |
| Test suite | `TESTING=1` env var or `app.config["TESTING"]` | Jobs would race with test assertions |
| Test-render mode | `TEST_RENDER=1` env var | Read-only DB + UI-only testing; pipeline jobs must not run |

See `docs/postmortem_scheduler_startup_2026-03-27.md` for a detailed incident
where the CLI and reloader-parent guards were missing.

---

## Article density modes

The util bar has three density toggles that control how article cards are rendered
in all list views (frontpage, lokaal, regio, provincie, etc.). Excluded: redactional
posts (always full), stories, agenda, ingezonden.

| Mode | Icon | What shows | Default |
|---|---|---|---|
| `compact` | ▤ | Title only | — |
| `condensed` | ▦ | Title + first sentence (to first `.`/`!`/`?`, max 300 chars / 50 words) | Mobile |
| `full` | ▩ | Complete card (summary, footer, favicons, date) | Desktop |

In `compact` or `condensed` mode, tapping a card expands it to full. Tapping
again navigates to the article detail page. The ↗ external link is always
clickable. Preference is saved in `localStorage` and applied before first paint
(no FOUC). Density buttons share the util bar with theme and font-size controls.

Implementation: `site.js` (init + button wiring), `density.js` (first-sentence
extraction + click handler), `main.css` section 13.

---

## Snapshot archive

From 2026-03-23 onward, all primary sources are archived as timestamped gzip
snapshots:

```
data/<town>/cache/snapshots/<url-hash>/<YYYYMMDD_HHMMSS>.gz
```

The `watched_urls` table drives this — RSS feeds snapshot hourly, HTML pages
every 6 hours.

**Whenever doing a major refactor or pipeline reset:** don't wait on live fetches.
Reprocess the archive instead. It can be used to:
- Backfill articles after a data model change
- Test new extraction rules offline
- Re-classify content after geo-scope or pipeline changes
- Seed a fresh database without depending on real-time availability of sources

---

## Git / branch workflow

```
main        stable; matches what is live. Never commit experimental work here.
dev         integration branch; features merge here first before promoting to main.
feature/*   short-lived; branch from dev, merge back to dev when done.
```

**While on `dev` or a feature branch:** do not restart or modify the running
production process. The live app runs from `main`. DB read queries are fine;
writes to the running instance are not.

Promote to main when dev is stable and tested:

```bash
git checkout main
git merge --no-ff dev
./run.sh   # restart production
```


## An LLM outage does not burn extract attempts (2026-11-27)

homeai can be parked on purpose (dubaai's voice cloning takes the whole GPU;
2026-11-26 13:43 to at least 11-27). Before this fix every refused connection
counted as one of an article's 5 attempts, so ~1,380 articles were given up
(`skip_extraction`) in one night; they were reset afterwards. Now `_call` records per
thread whether its last failure was the server (connection error, timeout, 503);
`extract_all_pending` skips its run when `/health` doesn't answer, and an outage
mid-batch refunds the attempt and stops the batch (`LLMUnavailable`). Parse
failures and other request errors still count. Other LLM jobs (tags, frontpage,
events, stories) don't count attempts and simply retry later.

## Identical articles reuse one summary (2026-11-27)

Ingest dedupes per feed (`_url_hash(url, source.id)`), so one item in several
feeds (NRC Nieuws + Snel nieuws, NOS algemeen + binnenland, AD Arnhem +
Gelderlander) became several rows, each rewritten by the LLM. On 2026-11-26 the
22,274-row backlog held only 11,638 distinct URLs and 8,847 distinct texts.

`extractor._reuse_identical` now hashes the exact rewrite input (original title +
text, whitespace collapsed) into `articles.input_hash` (migration 0027, indexed)
and commits it before the LLM call. If another article with the same hash already
has a summary, it copies title, summary, summary_model, geo_scope and topics and
makes no call; no extract attempt is counted. A trusted-local donor (forced "local")
never donates to a non-local source. Not covered: rows summarised before 0027
(their original title is overwritten, no backfill possible), the same URL with a
different text (RSS snippet vs full-text fetch), and near-duplicates. Look for
`Reused summary of article` in the scheduler log.

## Wageningen writing trial (2026-11-22)

With `LLM_BASE_URL` pointing at homeai and `LLM_AB_ENABLED=1`, Wageningen uses
`jan` for nano tasks (tags, relevance checks, structured extraction/rules).
Article rewrites and story summaries/descriptions pick the model **by load**
(since 2026-11-26; it was a 50/50 coin flip before): **Jan** while there is a
backlog (more than `LLM_QWEN_MAX_BACKLOG`, default 10, articles with no summary
and not skipped) or while homeai is busy; **Qwen** only when we are caught up
*and* homeai's `GET /queue` shows nothing waiting: no LLM waiters, no queued or
drawing images, no external GPU reservation (dubaai, training), no drain, no load
errors. The GPU is shared with those other users, so if `/queue` can't be read,
homeai counts as busy. The decision is cached for `LLM_LOAD_CHECK_SECONDS` (30)
and a change is logged as `Writing model -> ...`. `articles.summary_model` and
`stories.description_model` still record the model before inference, but every
attempt and every story refresh chooses again, so a retry made after a backlog
formed goes to Jan. Existing summaries are not backfilled or relabeled.

Generated summaries start with `✦` for Jan and `✧` for Qwen. The marker is added
by our code after the server confirms its response model; the LLM does not
choose it. Markers are removed from inputs to tagging and story synthesis;
embeddings continue to use source text/snippets. Manual story-description edits
clear attribution when the text changes. A mismatched response model fails
instead of being mislabeled or silently falling back. The trial bypasses the
legacy `LLM_MODEL` override; other towns and non-local API configurations keep
the previous behavior. Set `LLM_AB_ENABLED=0` in the local `.env`, reload the gunicorn workers
(`sudo systemctl kill --kill-who=main --signal=HUP lokaalnieuws`), and restart
`lokaalnieuws-scheduler` to disable future trial assignments. Existing trial
results/markers remain. No new credentials are needed.

Extraction batches run newest first; the load check makes consecutive calls use
the same model, so homeai rarely swaps. Because Qwen only writes in quiet periods,
the Jan/Qwen cohorts are no longer a random split: keep that in mind when you
compare them. Nano calls are always Jan.

Migration `0024` adds nullable attribution columns with native SQLite ADD COLUMN;
it does not copy the large articles table or rewrite old summaries.

Monitoring (read-only SQL):

```sql
SELECT summary_model, count(*) AS assigned,
       sum(CASE WHEN summary LIKE '✦ %' OR summary LIKE '✧ %' THEN 1 ELSE 0 END) AS completed
FROM articles WHERE summary_model IS NOT NULL GROUP BY summary_model;
SELECT description_model, count(*) FROM stories
WHERE description_model IS NOT NULL GROUP BY description_model;
```


## Unlisted newspaper edition (2026-11-22)

Open `/frontpage` directly. Other new paths: `/politiek`, `/economie`, `/cultuur`,
`/wetenschap`, `/sport`, `/technologie`, `/gezondheid`, `/samenleving`, `/achterklap`,
`/oorlog` and `/geopolitiek`.
These are deliberately absent from the legacy navigation and sitemap and send
`X-Robots-Tag: noindex, nofollow`. The existing `/`, geographic pages, topics,
curation and CSS remain in place. New article links stay under
`/frontpage/nieuws/<id>/<slug>`; only Regio links into the old edition.

Categories are multi-label and orthogonal to the existing `geo_scope` dimension.
`?gebied=lokaal|regio|nederland|wereld` filters any rubric without changing its
category. The default is `alles`. The fixed Dutch registry is `RUBRICS` in
`app/services/editorial.py`. Migration 0025 creates only two small tables:
`article_categories` and `editorial_classifications`. It never rewrites the large
articles table or legacy topic membership. The new frontpage balances topic
coverage and recency; active story siblings and duplicate URLs collapse within
its bounded recent pool. This is a separate selection from legacy Uitgelicht.

Jan categorizes title/summary snapshots in batches of 8, with simple local
item numbers and a short subject rationale before selecting labels. It may assign up to
four validated categories per article. This dedicated nano route stays on Jan
even if the writing A/B trial is disabled; the existing writing split and its
markers are preserved. Completed classification and its classifier version are persisted. Version
changes re-evaluate old labels; previous labels remain visible until a valid
replacement is committed atomically. Failed/missing
items retry at most three cycles. A shared file lock prevents overlapping CLI
and scheduler runs, and no DB writer transaction spans an LLM call. HTTP page
requests only read stored assignments; they never invoke an LLM.

The `classify_edition` scheduler job runs every two minutes (48 recent summaries
per cycle, last 14 days). To seed a larger recent window deliberately:

```sh
TOWN=wageningen SCHEDULER=off LLM_BASE_URL=http://127.0.0.1:8095/v1 \
  .venv/bin/flask classify-edition --limit 240 --workers 3
```

The CSS lives in `app/static/css/edition.css`, scoped to `.news-edition`.
Templates live in `app/templates/edition/`. Shared `article-card`,
`article-title`, `article-snippet`, `article-footer` classes plus `data-layout`,
`data-layout-region` and article/category hooks support a later selectable
CSS/JS layout engine. No layout JS engine or skin selector is introduced yet.
CSS URLs use the file mtime so style iterations need no process reload.

Source backup: plexus pulls via's Git refs into `~/mirrors/lokaalnieuws.git`
and pushes to private `githome:lokaalnieuws.git` on Hugh, mirrored to Cube.
`lokaalnieuws-git-backup.timer` on plexus runs every 15 minutes, including after
logout/reboot (persistent timer + user lingering). Via holds no NAS credential.
A manual checkpoint is `~/fleet-notes/bin/backup-lokaalnieuws-git` on plexus.
Public GitHub publication is separate and was not changed for this experiment.

To remove the experimental edition, revert its application commit, HUP the web
workers, and restart the scheduler once; the additive tables can remain safely.
Do not downgrade the migration while current code still references its tables.


Oorlog and Geopolitiek are independent rubrics (classifier `jan:edition-v3`).
Oorlog covers armed conflict, attacks/fronts and direct humanitarian consequences;
Geopolitiek covers international power, diplomacy, alliances, sanctions and
strategic interstate relations. A story can have both tags, but neither route
implicitly includes the other. A later blended channel can query both tags
without erasing their distinction. Politiek now focuses on domestic/local policy.
A taxonomy version change refreshes recent labels in the background, retaining
previous labels until a valid atomic replacement is ready.

The masthead overlaps the dateline divider and uses tighter spacing. CSS-only
iterations still require no web reload. Date text and navigation remain clear;
source metadata wraps rather than overflowing a narrow card.


Summary reading: ordinary summaries are always displayed in full; no CSS line
clamping or automatic ellipses. Only summaries over 240 words get a native
`details` disclosure with a 120-word preview and explicit expand/collapse labels.
Thus hiding only a final sentence is avoided. Full text stays available inline,
keyboard accessible and functional without JavaScript. The full article page
always shows the entire summary.

Rubrics and current topics are separate dimensions (classifier jan:edition-v4).
A valid empty rubric selection becomes Overig; model errors remain retryable.
Overig is removed if a substantive rubric is selected. All labels sit below the
summary/source metadata at 12px (previously 14px), retaining colors and typeface.

Migration 0026 adds only edition_topics and its article association. Jan extracts
up to two current-topic labels in the same sorting call, with known names supplied
for reuse. COP/klimaatconferentie variants normalize to Klimaattop. The unlisted
/actueel directory shows topics with two distinct URLs from two publisher hosts,
or three distinct URLs from one publisher, within seven days. Tracking URLs are
deduplicated. A rising indicator compares 48 hours with the prior five days.
Quiet topics disappear from the directory automatically; /actueel/<slug> remains
addressable with the usual 14-day feed. This is a first recurring-topic detector.
Legacy topics, summary text and writing-model choices remain unchanged.
Targeted bootstrap: classify-edition --article-id ID (repeatable).

Manual classification runs outside systemd must set LLM_BASE_URL explicitly
(the services already supply it). The live Actueel bootstrap confirmed Klimaattop
across eight publisher hosts. Mobile directory → topic → article navigation
was checked against the live origin, alongside nginx route checks.
