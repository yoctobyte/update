# Project Meta
**Purpose:** shared deep handover, constraints, and agent-coordination file
**Last updated:** 2026-11-22
**Branch context:** `main` (production; dev baseline promoted 2026-11-22)
**Live serving assumption:** production runs from `main`; do not disturb the running instance from `dev`

## Audience

This file is primarily for agents and deep project handover.

Principle:
- do not hide project truth from humans
- but do separate audiences

Human-oriented operational instructions should stay easy to find in:
- [NOTES.md](/home/user/lokaalnieuws/NOTES.md)

Structured cross-agent state should live in:
- [PROJECT_STATE.yaml](/home/user/lokaalnieuws/docs/PROJECT_STATE.yaml)

Agent-oriented continuity can assume more context and live here:
- git state
- handover notes
- dirty worktree awareness
- current branch/runtime constraints
- cross-session project direction

## How To Use This File

Any agent may edit this file.

When updating:
- update [PROJECT_STATE.yaml](/home/user/lokaalnieuws/docs/PROJECT_STATE.yaml) first when progress/goals change; bugs and todos are files in `docs/tickets/`
- keep timestamps explicit: `YYYY-MM-DD HH:MM TZ`
- update `Todo`, `Done`, and `Handover`
- record whether work was committed or still dirty
- record any constraints that the next agent must preserve
- prefer short factual bullets over long prose

Recommended agent read order:
1. [AGENTS.md](/home/user/lokaalnieuws/AGENTS.md)
2. [PROJECT_STATE.yaml](/home/user/lokaalnieuws/docs/PROJECT_STATE.yaml)
3. [PROJECT_META.md](/home/user/lokaalnieuws/docs/PROJECT_META.md)
4. [NOTES.md](/home/user/lokaalnieuws/NOTES.md)

## Working Constraints

Timestamp: 2026-03-30 00:00 Europe/Amsterdam

- The repo may be actively running for crawlers and public traffic.
- Do not use `run.sh` casually from `dev`.
- Prefer read-only inspection unless the task explicitly needs code changes.
- Be conservative around anything that could touch the running instance.
- Stable URLs matter for public navigation.
- Avoid shaping primary navigation around query parameters like `/?topic=...`.
- Public product direction is currently experiment-first:
  - themed views first
  - decide later what the real homepage/front page should be

## Git State Rules

Timestamp: 2026-03-30 00:00 Europe/Amsterdam

- `main` = live/stable
- `dev` = integration branch
- feature work should assume `dev` may be ahead of live production
- do not restart production from `dev`
- when making commits, stage only relevant files
- do not sweep unrelated untracked files into a commit

Unrelated/untracked items may exist locally.
Treat them as intentional unless told otherwise.

## Current Product Direction

Timestamp: 2026-03-30 00:00 Europe/Amsterdam

- Current "frontpage" is moving conceptually toward `Uitgelicht`
- Upcoming lane concepts:
  - `Uitgelicht`
  - `Vandaag`
  - `Week`
- These are themed views first, not final homepage commitments
- Admin should be able to choose which main view currently maps to `/`
- The lane URLs themselves should remain stable while experiments continue

See:
- [security_review_2026-03-30.md](/home/user/lokaalnieuws/docs/security_review_2026-03-30.md)
- [security_audit_2026-03-31.md](/home/user/lokaalnieuws/docs/security_audit_2026-03-31.md)
- [todo_next_frontpage_today_weekly_2026-03-30.md](/home/user/lokaalnieuws/docs/todo_next_frontpage_today_weekly_2026-03-30.md)

## Todo

Timestamp: 2026-03-30 00:00 Europe/Amsterdam

- Turn the `Uitgelicht` / `Vandaag` / `Week` concept note into implementable schema and route changes when ready.
- Keep homepage routing stable while allowing admin to choose the active main view.
- Build lane ranking in an experiment-friendly way:
  - pairwise comparisons
  - allow `higher`, `lower`, `similar`
  - optional soft preference inside `similar`
  - possible merge-hint metadata
- Preserve the current no-cookie public design unless there is a strong reason to change it.
- Revisit admin-only SSRF and trusted-markdown issues later, separately from public-surface work.
- Fold the 2026-03-31 broader security audit into a concrete remediation order when security work resumes.

## Done

Timestamp: 2026-03-30 00:00 Europe/Amsterdam

- Story/verhaal cards were integrated into overview pages and detail flows.
- Frontpage persistence now collapses to one representative article per public story so visible output matches stored selection better.
- Public bearer-token opinion edit route was rate-limited:
  - `10 per minute; 30 per hour`
- Public-facing security review was documented.
- Themed-view concept/design note was documented and refined.
- A broader read-only security audit was documented in `docs/security_audit_2026-03-31.md`, confirming no obvious unauthenticated server-compromise path while recording trust-boundary issues around markdown, SSRF, SVG uploads, cookie config, and bearer-link lifetime.

Recent commit:
- `3835dcb` — `Add story cards to overviews and harden public edit flow`
- `15efc4c` — `Add human and agent project handover docs`

## Handover

Timestamp: 2026-03-30 00:00 Europe/Amsterdam

If another agent picks this up next:

- Read [AGENTS.md](/home/user/lokaalnieuws/AGENTS.md) first.
- Then read [PROJECT_STATE.yaml](/home/user/lokaalnieuws/docs/PROJECT_STATE.yaml).
- Then read:
  - [NOTES.md](/home/user/lokaalnieuws/NOTES.md)
  - [security_review_2026-03-30.md](/home/user/lokaalnieuws/docs/security_review_2026-03-30.md)
  - [security_audit_2026-03-31.md](/home/user/lokaalnieuws/docs/security_audit_2026-03-31.md)
  - [todo_next_frontpage_today_weekly_2026-03-30.md](/home/user/lokaalnieuws/docs/todo_next_frontpage_today_weekly_2026-03-30.md)
- Assume `dev` is not the live branch.
- Assume the running site should not be disturbed.
- Prefer small scoped commits.
- Keep documentation current as you go; do not leave reasoning only in chat history.

Current known dirty state after the last recorded commit:
- untracked: `.wageningen-test.pid`
- untracked local content/tooling areas also present:
  - `dossiers/`
  - `histsearch/`
  - `poo/`

Interpretation:
- do not assume these are accidental
- do not sweep them into unrelated commits

## Open Questions

Timestamp: 2026-03-30 00:00 Europe/Amsterdam

- Should `Uitgelicht` remain article-backed internally for a while, or should all lanes move to a unified lane-item model?
- Should the first experiment after `Uitgelicht` be only `Vandaag`, or should the schema anticipate `Week` immediately?
- How much of the pairwise ranking should be heuristic first, versus LLM-assisted later?
- When the admin chooses the active homepage lane, should the nav visually mark that choice or keep lane labels fixed and neutral?

## Update Template

Copy this block when making the next substantial change:

```md
## Update

Timestamp: YYYY-MM-DD HH:MM TZ

### Done
- ...

### Todo
- ...

### Handover
- ...

### Git
- branch:
- commit:
- dirty files left:
```

## Update

Timestamp: 2026-04-02 20:16 Europe/Amsterdam

### Done
- Audited repeated ORM/SQL query patterns against current index coverage.
- Added Alembic migration `0023_query_indexes.py` for missing composite indexes on:
  - article section listings / extraction queue
  - extraction rule lookup
  - news lane ordering
  - story ordering
  - opinion moderation/public ordering

### Todo
- Apply migration `0023` to each town database that should receive the new indexes.
- Re-run query-plan checks after deployment/migration to confirm the temp-sort paths are gone for the targeted queries.

### Handover
- The query/index audit used real `EXPLAIN QUERY PLAN` checks against `data/wageningen/database.db`.
- The largest observed non-article table was `news_lane_items`, so lane ordering indexes were prioritized.

### Git
- branch: `dev`
- commit:
- dirty files left:
  - `.wageningen-test.pid`
  - `docs/security_audit_2026-03-31.md`
  - `histsearch/`
  - `poo/`

## Update

Timestamp: 2026-03-31 21:00 Europe/Amsterdam

### Done
- Performed a broader read-only security audit of the application code.
- Recorded the audit in `docs/security_audit_2026-03-31.md`.
- Confirmed the earlier public-surface review still broadly holds: no obvious public auth bypass, arbitrary file read, or RCE path was found from static inspection.
- Expanded the tracked follow-up set to include:
  - trusted-markdown stored-XSS risk
  - incomplete admin-side SSRF hardening
  - editorial SVG upload risk
  - deployment-sensitive admin cookie security
  - non-expiring pending opinion edit links

### Todo
- Convert the 2026-03-31 audit findings into a remediation sequence when security work is prioritized.
- Keep the earlier public-surface review and the broader audit note aligned if mitigations land.

### Handover
- If security work resumes, read both `docs/security_review_2026-03-30.md` and `docs/security_audit_2026-03-31.md`.
- Treat the markdown, SSRF, and SVG issues as trust-boundary problems rather than generic anonymous-public exploits.

### Git
- branch: `dev`
- commit: `5cc2302`
- dirty files left:
  - `.wageningen-test.pid`
  - `dossiers/`
  - `histsearch/`
  - `poo/`

Timestamp: 2026-03-30 00:45 Europe/Amsterdam

### Done
- Tested onboarding from scratch using `PROJECT_META.md`, `NOTES.md`, the security note, and the themed-view concept note.
- Confirmed that a new agent can recover the main branch/runtime constraints and current product direction from docs alone.
- Tightened handover quality by recording the currently known dirty/untracked state here.
- Added explicit human-vs-agent documentation split and committed it as `15efc4c`.
- Added a structured cross-agent state file plus `AGENTS.md` / `CLAUDE.md` / `GEMINI.md` compatibility entrypoints.
- Committed the multi-agent documentation checkpoint as `75b941c`.
- Completed the first implementation slice for stable lane routing in `5cc2302`:
  - added a public `Uitgelicht` route
  - made `/` configurable between `Uitgelicht` and lokaal nieuws
  - aligned admin controls and nav labels with the new route shape

### Todo
- Keep this file current after each substantial coding session or commit.
- When the themed-view work advances, move the most current implementation decision back into this file, not only into the concept note.
- Keep `PROJECT_STATE.yaml` as the canonical source for progress/goals; bugs and todos live in `docs/tickets/`.
- Next implementation target: schema and ranking groundwork for `Vandaag` / `Week`.

### Handover
- If you start fresh, read `AGENTS.md`, then `PROJECT_STATE.yaml`, then this file, then `NOTES.md`.
- Before editing, check whether the dirty state listed here still matches `git status`.

### Git
- branch: `dev`
- commit: `5cc2302`
- dirty files left:
  - `.wageningen-test.pid`
  - `dossiers/`
  - `histsearch/`
  - `poo/`


## Update — Wageningen Jan/Qwen trial

Timestamp: 2026-11-22 Europe/Amsterdam

- User requested nano tasks on Jan and a random 50/50 Jan/Qwen writing trial,
  with subtle per-model Unicode markers at the start of summaries.
- Implementation: explicit nano/writing task routing; persisted per-article and
  per-story assignment; strict response-model verification; `✦` Jan / `✧` Qwen.
- Extraction batches group preassigned cohorts to limit swaps without changing
  the random choice. Existing summaries remain untouched/unattributed.
- Migration 0024 is additive (two nullable columns, no articles-table copy).
- Ten isolated tests passed on via's existing venv, including failure/retry
  attribution, nano routing, grouping, feature gating and migration preservation.
- Homeai on plexus provides per-request models, aliases, streams, bounded queue
  batching, and the existing image/external-GPU policies. See homeai README.
- Deployment discovery: the running web and scheduler actually used
  `/home/ian/lokaalnieuws` on dev at 84792e6, seven commits ahead of the documented
  stable baseline. Main lacked the local-LLM support already used in production.
  Preserve that running baseline when promoting the trial to main; do not deploy
  an older main tree or include unrelated local files. No upstream public push.
- Local implementation checkout: `/data/projects/lokaalnieuws-ab` on plexus,
  feature/jan-qwen-ab; isolated tests: `~/lokaalnieuws-ab-test` on via.
- Operations / marker legend / rollback: NOTES.md, Wageningen writing trial.


### Deployment completed (2026-11-22, 19:40 Europe/Amsterdam)

- Promoted the exact tested feature tree to main with a normal merge preserving
  the previous main history and the already-running dev baseline; confirmed
  that the merge tree matched the tested feature tree. Production checkout is
  now main. No public/upstream push was made.
- Paused the scheduler; web stayed up. SQLite online backup:
  `data/wageningen/backups/before-jan-ab-20261122-193900.db` (2,811,424,768 bytes).
  The original local `.env` was backed up beside it with private permissions.
- Applied migration 0024; enabled `LLM_AB_ENABLED=1`, `LLM_NANO_MODEL=jan` in the
  local `.env`; HUP-reloaded gunicorn workers and started the scheduler.
- Verified HTTP 200, schema 0024, nano calls on Jan, and independently assigned
  first-batch cohorts (29 Jan / 21 Qwen). New Jan summaries visibly begin `✦`;
  Qwen writing completed too: verified HTTP 200 and visible `✧` for article
  899934, and `✦` for article 899980. Counts are naturally random, not balanced
  quotas. Full homeai live smoke passed Jan -> Qwen -> Jan SSE with correct model IDs.
- Plexus homeai has 36 passing unit/integration tests; news has 10. Feature tests
  also passed on via in its existing venv before deployment. Operation details,
  marker legend and disable instructions are in NOTES.md.


## Unlisted newspaper edition — 2026-11-22

User scope: first verify Git backups; add a fresh, unlisted `/frontpage` and
traditional Dutch topic routes, multiple categories per article, independent
geography, isolated fresh CSS. Existing website stays substantially unchanged.
Only Regio links back. Keep compatible classes/hooks for later selectable CSS
and layout JS; do not implement that engine yet. Work on the live service with
few reloads, not a cumbersome second site.

Implementation is on feature/frontpage-sections based on the current production
main tree. New `edition` blueprint/templates/CSS and two small category tables;
legacy templates/CSS/topics are untouched. Jan classification uses small JSON
batches, validates labels, bounds retries, persists results, uses a cross-process
file lock and commits attempts before model I/O. HTTP rendering never runs LLMs.
21 tests pass (11 edition/sorting/migration cases plus the 10 writing-trial tests).
An in-process test client and existing Chromium checked 1440px desktop and 390px
phone layouts without horizontal document overflow; no staging service was built.

Backup repaired first: private mirrored Git on Hugh and Cube verified against
via main at 5c6c010; automatic quarter-hour pull from plexus, no NAS credentials
on via, timer/service sources in fleet-notes. Public GitHub remote left alone.
Deployment plan: online DB backup, additive migration 0025, bounded Jan bootstrap,
merge tested feature on main, one web-worker HUP and one scheduler restart.
See NOTES.md for the public test paths, operations, compatibility and rollback.


### Live content QA and classifier refinement

The first 233/240 seed results exposed two semantic errors in browser QA:
a football-trainer story lacked Sport, and a landmine report was tagged
Wetenschap. Refined the Jan prompt to identify each item's subject before
labels, use eight-item batches and simple per-batch item numbers, with examples
that distinguish research from incidents/weather and sport from employment.
Live evaluation on eight real headlines corrected those cases and kept tennis,
politics, housing and entertainment distinctions. `jan:edition-v2` tracks this
classifier version; older assignments are re-evaluated. Existing labels remain
visible until replacement labels validate, then are replaced in one transaction.
An added test verifies failure preserves old labels and a successful retry
replaces them without touching summary text or its writing-trial attribution.
Only the scheduler needs another restart for this backend-only refinement.


### Edition deployment and verification (2026-11-22)

- Production main fast-forwarded to the tested edition feature. One web-worker
  HUP loaded the new blueprint. The scheduler was restarted for the new category
  job, and again for the semantic classifier refinement; no second web reload
  was needed for that backend-only change. Legacy home stayed HTTP 200.
- Before migration: SQLite online backup
  `data/wageningen/backups/before-edition-20261122-203716.db` (2,811,957,248 bytes).
  Migration head is now 0025; legacy article rows and topic tables were not rewritten.
- Initial Jan seed completed 233 of 240 items. All nine rubrics had real content.
  Version-v2 refresh then replaces the initial labels transactionally with the
  improved eight-item, subject-first format. The periodic job handles missing
  items and new summaries automatically under the shared lock.
- Chromium against the live app: HTTP 200 /frontpage at 1440x1000 and 390x844,
  no JS page errors, no horizontal document overflow, 24 cards, correct site
  identity. Clicked Sport and a headline; both retained the new edition shell.
  Unlisted responses send noindex/nofollow; legacy home uses only main.css and
  has no /frontpage link. Existing writing-trial symbols remain visible.
- 22 isolated application tests pass (including version-change failure/retry
  preservation). Styling is isolated and the frontend engine remains deferred.
- Source refs and deployed main are backed up via plexus to the private NAS
  mirror; timer, service and operational instructions are versioned in fleet-notes.


Final origin checks: nginx returned 200 for /frontpage and all nine rubric
paths, each with noindex/nofollow and the new CSS; / remained 200 with legacy
CSS and no new navigation links. Both NAS main refs matched 8d73724 before this
documentation checkpoint. Live v2 replacements corrected the trainer to Sport
(and Samenleving) and both landmine-report variants to Samenleving. The bounded
300-item v2 refresh is an asynchronous bootstrap; the periodic classifier
resumes missing work under its shared lock. Both services are active. No further
web reload is required for styling (mtime-versioned asset) or label updates.


## Oorlog / Geopolitiek and compact masthead — 2026-11-22

User added two distinct requests during the same task: separate Oorlog and
Geopolitiek sections (optional overlap, possible combined channel later), and
compress header space by letting the site title overlap. Added /oorlog and
/geopolitiek through the shared registry, with definitions/examples separating
actual warfare from diplomacy, and both labels for ceasefire negotiations.
No automatic parent/child mapping; existing multi-label data supports a later
blended view. Bumped classifier to jan:edition-v3 so recent articles refresh.

The title sits over the dateline rule on a paper-colored backing, with reduced
masthead/section spacing. Date text stays unobscured. Initial browser checks
measured 75px saved on desktop and 65px on phones; a small tablet source-metadata
overflow was caught and corrected with scoped wrapping. Existing site CSS is
untouched. 24 application tests pass, including independent/overlapping feeds
and accepting both new labels. No schema migration or summary rewrite needed.


The user additionally rejected CSS ellipses that hide only a sentence and asked
for click-to-expand whenever text is shortened. Removed the card line clamps.
Normal summaries are now complete; only >240-word summaries fold, with a native
keyboard-accessible disclosure, 120-word preview and explicit expand/collapse
labels. No layout JS or backend schema change; template/CSS hot reload suffices.
Added a render test covering normal full text and the full content/controls of
long text. Compact-header wrapping now also passes 768px without overflow.

## Overig, footer labels and current topics — 2026-11-22

Valid empty rubric selections become Overig; substantive labels exclude it and
failed responses remain retryable. All labels now sit below each card/article
at 12px with existing font/colors. Jan extracts current topics in the same sorting
call, reusing known names; COP variants normalize to Klimaattop. Version v4 refreshes
recent assignments in bounded batches. Migration 0026 adds only topic/association
tables. The old site, legacy topics and Jan/Qwen writing split remain unchanged.

/actueel lists recurring themes over seven days: two distinct URLs from two
publisher hosts, or three URLs from one host. Tracking variants deduplicate.
The rising indicator compares 48-hour activity with the previous five days.
Quiet themes expire from the directory but keep their addressable feed.
31 isolated tests pass, including migrations, fallback validation, normalization,
persistence, recurrence/expiry and routes. Chromium at 1440, 768, 390 and 320px
verified footer placement, 12px labels, no overflow and native expand/collapse.
