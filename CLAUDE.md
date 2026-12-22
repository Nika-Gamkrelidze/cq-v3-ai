# CQ v3 AI — project context (read this first)

Single entry point for a fresh Claude / Claude Code session or a new engineer. It reflects the
**actual current state**, which has evolved well past the original batch-scoring spec.

> **This repo is PUBLIC on GitHub. Never commit secrets** (API keys, passwords, the superadmin
> password, the webhook secret, SSH keys). Secrets live in `.env` (git-ignored). Operational
> access details live in `docs/DEPLOYMENT.local.md` (git-ignored — see §Deployment). When you
> need a credential, read `.env` or ask the owner; do not paste it into a tracked file.

---

## 1. What this is + the goal

**CommuniQ CQ v3 AI** is a **multi-tenant AI call/audio-analysis SaaS**. Customer organizations
("tenants" — banks, insurers, clinics, hospitality, etc.) get, per tenant:

1. **Audio analysis** — upload a call recording → a **speech-to-text** provider transcribes it →
   a **text model** produces a structured analysis (summary, sentiment, topics, key points,
   action items, quality). ElevenLabs Scribe and Claude are the defaults, but both are a
   per-workspace dropdown now (§3, multi-provider AI) — do not hardwire either.
2. **KB fact-check** — the call's factual claims are checked (RAG) against **that tenant's own
   knowledge base**: each claim is `SUPPORTED` / `CONTRADICTED` / `NOT_IN_KB` with evidence, plus an
   overall accuracy score. Catches agents giving wrong information.
3. **Rubric scoring** — the call is scored against **that tenant's custom weighted rubric**
   (tenant-defined dimensions + weights + guidance). Claude scores each dimension 0–100 with
   evidence; **code applies the weights** to get an auditable weighted total.

Plus a **public Text-to-Speech** feature (ElevenLabs, EN/RU/**Georgian**) that doubles as the
public entry point, linked from the CommuniQ brand site.

**Users / roles:**
- **Superadmin (operator)** — configures integrations, tenants, anonymous limits; runs the
  KB-management console across all tenants. One superadmin, credentials in server `.env`.
- **Tenant users** — log in to their tenant portal (upload audio, manage their KB, see scorecards).
  A tenant can also integrate server-to-server with a **per-tenant API key**.
- **Anonymous users** — the public app, allowed limited TTS + analysis within superadmin-set daily
  quotas (no KB, no login).

**Why it matters:** call-QA at scale for regulated, multilingual (mostly Georgian) support teams —
automating what human QA reviewers do, grounded in each customer's own policies.

> **Divergence from the original spec:** the first CLAUDE.md described a batch, PHP-driven
> `POST /calls` pipeline scored end-of-day via the Anthropic Batch API. What actually got built is
> an **interactive, self-serve web app** (upload → synchronous analyze → results in the browser)
> with per-tenant KBs, fact-check, and rubric scoring. The PHP batch-ingestion path and batch
> scoring workers are **not built** (see `docs/ROADMAP.md`, optional item) — the one background
> process that exists, `cq-worker`, serves the chat feature (§2), not batch scoring. Don't assume
> the batch design.

---

## 2. Architecture

Monorepo, orchestrated by **Docker Compose** (project name **`cqv3`** — always use `-p cqv3`).

| Service (container) | Image / build | Role |
|---|---|---|
| `cq-api`   | `./backend` (FastAPI, py3.11) | The app: all API endpoints + serves nothing itself in prod. Also runs the **server-health sampler** (psutil: host-level CPU/load/memory from `/proc`, the container's own network counters, DB size → `system_metrics`) and the **load flusher** (per-tenant request counters → `tenant_load`) as lifespan tasks |
| `cq-db`    | `pgvector/pgvector:pg16` | Postgres 16 + **pgvector** (relational + JSONB + vectors) |
| `cq-web`   | `./frontend` (build stage: `node:20-alpine` → `nginx:alpine`) | Compiles the Next app to static files (`output:'export'`) and serves them beside `frontend/public` (assets only) from one docroot; reverse-proxies `/api/` → `api:8000`; `/gh-webhook` → host |
| `cq-embeddings` | `ghcr.io/huggingface/text-embeddings-inference:cpu-1.6` | Self-hosted **BGE-M3** embeddings (TEI), multilingual, no external key |
| `cq-worker` | `./backend` (same image as api), `python -m app.worker` | Periodic out-of-band duties: stale copilot-suggestion reaper, nightly KB **curation** mining + applying human-accepted proposals, queued full-KB re-embeds, media/anon **retention** purge, hourly **`health_purge`** of old health rows. Runs **no migrations** (api-only) and has its own small pool (`DB_POOL_MAX=5`) |

**Request flow (prod):** browser → `cq-web` (nginx :80) → static UI, and `/api/*` proxied to
`cq-api:8000`. The api calls `cq-db`, `cq-embeddings`, and the ElevenLabs/Anthropic APIs.
Locally, `docker-compose.override.yml` also publishes the api directly on `:8000` and can serve the
frontend from the api container — that override is **git-ignored / dev-only**.

### Data model (Postgres; migrations are idempotent `db/*.sql`, applied on api startup)
Base tables from `schema.sql`; the app added the rest via `analyzer.sql`, `kb.sql`, `scoring.sql`.

- **`clients`** — tenants. `id`, `slug`, `name`, `industry`, `region`, `api_key`, `is_active`, `settings`.
- **`tenant_users`** — per-tenant login accounts (`username`, `password_hash`, `role` member|owner).
- **`kb_documents`** — a KB source doc: `doc_type`, `title`, `tags[]`, `content_text`, `status`
  (pending|processing|ready|error), `source_type` (file|paste|csv|api), `chunk_count`, `checksum`
  (md5 for dedupe), `actor`, `ingest_ms`, `metadata` jsonb.
- **`kb_chunks`** — chunked text + `embedding vector(1024)` (HNSW cosine index) + `chunk_index`,
  `token_count`. **`client_id` on every row.**
- **`kb_events`** — KB activity/audit log (import|edit|delete|reembed|chunk_edit|bulk|export…).
- **`audio_jobs`** — one row per analyzed upload: `status`, `transcript`, `language`, `analysis`
  jsonb, **`kb_check`** jsonb (fact-check), **`scoring`** jsonb (rubric result), `kb_used`,
  `client_id` + `principal_type` + `anon_key` (who ran it), `processing_ms`.
- **`scoring_configs`** — per-tenant rubric, versioned, **one active per client** (partial unique
  index). `dimensions` jsonb = `[{key,name,description,weight,guidance}]`, `weights`, `rubric`.
- **`app_settings`** — runtime config edited from the admin panel (integration keys, models, anon
  limits) as JSONB blobs. Read via `services/settings_store.get_effective()` which layers
  `app_settings` over `.env` fallbacks.
- **`anon_usage`** — per-anon-key (IP) per-day counters for quota enforcement.
- Legacy/unused-so-far from the original spec: `operators`, `calls`, `transcripts`, `analyses`.

> **Multi-tenancy is enforced by `client_id` filtering in every query** (retrieval, KB, fact-check,
> scoring, jobs). This is the #1 invariant — never write a tenant-scoped query without it.

### Auth model (`services/auth.py::resolve_principal`)
One principal resolver produces `superadmin | tenant | anonymous`:
- **Superadmin** — `X-Admin-Token` header, or a login token with admin scope.
- **Tenant** — `Authorization: Bearer <token>` (from tenant login) **or** `X-API-Key` (tenant api_key).
- **Anonymous** — no creds → identified by IP, allowed within admin-set limits.
- Unified login: `POST /auth/login` returns `scope: admin|tenant` and routes the UI accordingly.
- **Operator scope (`X-Act-As-Tenant`)** — a *verified superadmin* may add this header (tenant uuid
  or slug) to get a **tenant-shaped principal** for that one workspace, so the ordinary tenant
  routes serve the operator console. This is why there is ONE page: **`/workspace`** is both the
  customer portal and the superadmin console (the old `kb-admin.html` is a 301 into it), and the
  operator issues literally the same requests the customer does — no parallel twins to drift.
  Rules that must not regress (pinned by `backend/tests/test_act_as_tenant.py`):
  - The header is **inert for everyone else** — a tenant key asking to act as another workspace
    silently gets its *own* data back, so it cannot even probe whether that workspace exists.
  - Scoping trades the superadmin principal for a tenant one, so **`/admin/*` refuses it** — the
    console sends the header on tenant calls only (`adminOnlyH()` for the workspace list).
  - `role="superadmin"` is carried through rather than faked to `owner`, so audit actors
    (`user_id or role`) record `tenant:superadmin` and never a customer's user.
  - Authority is one predicate, `Principal.may_configure_workspace` (owner|apikey|superadmin) —
    do not re-introduce per-router `role not in (...)` tuples.
  - Anything guarded by the account holder's **own password** (`POST /scoring/reset`) stays closed
    to an operator: it requires `user_id`, which an operator does not have.

---

## 3. Features built (all working, QA-green locally)

- **Audio analysis pipeline** (`routers/analyze.py`): upload → Scribe STT → (tenant) RAG context →
  Claude structured analysis → (tenant) KB fact-check → (tenant) rubric scoring → stored + returned.
  All three AI layers **coexist** on one job.
- **ElevenLabs STT + TTS.** TTS supports EN / RU / **Georgian**. **Georgian fix (critical):** see §4.
- **Voice preview** — plays a voice's free `preview_url` inline (no token cost), reusing a single
  audio player (no second play bar).
- **Knowledge base + imports** (`routers/kb.py` tenant-facing; `services/kb_ingest.py`): file
  (**PDF/DOCX/TXT/MD**), paste text, CSV (Q&A / key-value), plus API-key ingestion. Chunk → embed →
  `ready`. Semantic (pgvector cosine) retrieval with a **keyword (pg_trgm) fallback** for
  low-resource languages.
  **Every file upload is read, cleaned and scanned first** (`services/kb_scan.py`,
  `kb_structure.py`, 2026-12-01). Cleaning always runs: running page headers/footers and
  page-number lines are removed and a sentence cut at a page end is joined. The **pre-import
  scan** (deterministic, no tokens) reports `stop` findings — pages with no text layer, broken
  encoding, an old Georgian font (AcadNusx), version-history/approval pages (fixable: `fix=1`
  drops them), "confidential" markings, personal IDs / card numbers / IBANs (masked in the
  report), an exact duplicate — and `note`s. The workspace sends `check=1`: a stop is a **409**
  `{code: "kb_scan_stop", scan}` with nothing stored, and the dialog (`app/workspace/kb/
  ScanDialog.tsx`) offers Cancel / Import anyway / Remove and import. Without `check` (the
  partner API default) the import proceeds and the overridden findings are recorded in
  `kb_documents.metadata.import_scan.forced` and the import's activity row.
  **Without the AI restructure option** (`kb_structure.chunk_structured`): the text is read as
  items — numbered rules (1. / 3.1 / 5.1.2), notes (N1 -, შენიშვნა:), markdown headings,
  paragraphs — and whole items are packed into ~1,000-char pieces, a new piece at every section
  title. A piece that starts inside a section begins with a `§ <section title>` context line; an
  item longer than a piece is cut between sentences and every continuation carries
  `§ <section> › <the item's opening words>`. Why: a real procedure PDF had "N2 – it is NOT
  allowed …" in one piece and "… be handed to another customer" in the next, which alone reads
  as the opposite rule. (`kb_ingest.chunk_text`, the old line packer, still exists and is not
  used by ingestion.) CSV is one entry per row. **AI restructure** feeds the model whole items
  per call with the section it continues, and besides the number/name coverage gate it
  **counts prohibition and restriction words** (დაუშვებელ, აკრძალ, მხოლოდ, not allowed, only,
  запрещ, только …): entries that say one fewer times than the source get a repair call with the
  whole rules, and a shortfall after it fails the import. **Sample files** for every format
  (PDF, DOCX, XLSX, CSV Q&A + table, TXT, MD; en + ka, Russian shows the English ones) sit under
  Import in the workspace; they live in `frontend/public/guides/templates`, are built by
  `backend/scripts/build_kb_samples.py` (do not hand-edit) and `tests/test_kb_samples.py` runs
  each through the real extractor, the scan (no stop finding allowed) and both chunkers.
- **KB admin console** (the KB tab of `/workspace` under operator scope, `routers/kb_admin.py`): superadmin operator
  command center across tenants — tenant selector, stats + params (embedding dim match), documents
  list/filter/search, edit doc (re-chunk/re-embed), chunk-level edit/delete, retrieval **playground**,
  duplicate detection (exact + near), activity/import logs, export (JSON/CSV), bulk actions.
- **Multi-tenancy + isolation** — strict `client_id` scoping; verified no cross-tenant leakage.
- **RAG fact-check** (`services/factcheck.py`): claim extraction → per-claim tenant-scoped retrieval →
  `SUPPORTED|CONTRADICTED|NOT_IN_KB` + rationale + evidence + overall accuracy. Cross-lingual.
- **Per-tenant weighted scoring rubric** (`services/scoring.py`, `scoring_store.py`, `routers/scoring.py`):
  superadmin or tenant defines dimensions+weights+guidance; Claude scores each with evidence; code
  computes weighted total + per-dimension contribution. Renders as a scorecard in the tenant portal.
  Two dimensions are **SYSTEM** dimensions (`scoring.SYSTEM_DIMENSIONS`, marked `source`):
  `kb_factcheck` is scored from the KB fact-check's `accuracy_score` and `agent_courtesy` from
  the tone analyser's per-speaker politeness for `role == "agent"`, which the tone record keeps
  at `speakers[].text.politeness` (until 2026-12-09 the scorer read `speakers[].politeness`,
  where it never is, and courtesy was unscored on every production call). Each measured row
  stores a reason code `why` (`fc_measured | fc_no_claims | fc_not_run | tone_measured |
  tone_no_agent | tone_not_run`) that the scorecards translate (`lib/scoreWhy.ts`, `sc.why.*`):
  "not run" and "nothing to check" are different facts. They are invisible to the
  model (no tokens re-judging a measurement), scored by code, and the tenant owns **only the
  weight** — the name and guidance are replaced on save, because provenance is the point. Both
  are frequently NOT APPLICABLE; see §4.
  **Every rubric carries them, not just the built-in default** — `scoring_store.
  with_system_dimensions()` appends any that are missing on every read AND every write, at
  **weight 0**. Putting them only in `BUILTIN_DEFAULT` reached almost nobody: an owner who has
  ever saved a rubric has their own row, which `_active()` returns verbatim, and the workspaces
  that typed "correctness"/"courtesy" by hand are precisely the ones needing the measured
  versions. Weight 0 keeps every stored rubric's 100% total valid and moves no existing score
  until a person sets a weight — which is the tenant's half of the bargain.
- **Sentiment settings** have their own workspace tab (`app/workspace/SentimentTab.tsx`,
  `GET/PUT /sentiment/config`, table `sentiment_configs`): `enabled` + `guidance`, plus the
  voice sidecar's live state. Note the coupling — that same `guidance` also steers the tone
  analyser (`routers/recordings.py::_guidance`), which now scores the rubric's courtesy
  dimension, so editing it moves a number on future scorecards.
- **Analyse a call: "All at once"** (`components/Workbench/index.tsx::runAll`). One click
  transcribes a queued file or a pasted transcript when nothing is loaded, then starts
  fact-check, sentiment and summarise TOGETHER; the score starts as soon as fact-check and
  sentiment finish, because the rubric's measured rows read their STORED results. Summarise runs
  by recording id through `POST /summaries/from-recordings` (`routers/recordings.py::
  summarise_recordings`), which reads the transcripts the caller's rows already hold: no second
  transcription, no duplicate History row, one `analyses` unit, scoped by `_load`. The Summarise
  tab's own re-run uses the same route (it used to re-upload and re-transcribe every call). A
  full click costs 1 transcription + 1 unit per check + 1 for the summary. Two rules that must
  not regress: the upload helpers RETURN the adopted call (state has not committed when the run
  continues, so `activeCall` is stale), and `run` patches a result only onto a matching recording
  id (Change or History may replace the recording mid-run).
- **One brand-styled trilingual Next.js frontend** (EN/KA/RU, light/dark, custom dropdowns,
  toasts, confirm modals — no native browser dialogs; shared React components in
  `frontend/next/components/ui/*`, dictionaries in `lib/i18n/`). Pages: `/` (public
  TTS + analyze), `/workspace` (portal **and** operator console), `/console` (superadmin),
  `/ai-config` (AI setup), `/usage`, `/editor` (audio editor), `/account`, `/copilot`.
- **One component for a form that two pages show** (2026-12-11; `components/tts`,
  `components/convert`, `components/rubric`, `components/history`). The speech form, the
  converter, the rubric editor and the history lists were each written two or three times
  (public page, account, workspace, console) and a rule applied to one copy did not reach the
  others. Each is now one component, and a page's file is a thin mount that supplies only what
  really differs.
  - `components/tts/TtsPanel.tsx` and `components/convert/ConvertPanel.tsx` take
    `variant: 'public' | 'account'` (mounted by `app/page.tsx` and `app/account/page.tsx`).
    Kept different on purpose: the public variant sends NO credential on a voice preview or a
    converter batch even when somebody is signed in, and its ZIP is a plain link; the account
    variant sends the Bearer, downloads with it and sends an expired session to sign-in; the
    live character count and the speech limits are the public variant's.
  - `components/rubric/RubricEditor.tsx`: `useRubric(t, { load, save, reset?, savedText? })`
    holds the state, `<RubricEditor>` draws it. Mounted by `app/workspace/RubricTab.tsx`,
    `app/account/RubricPanel.tsx` and `app/console/DefaultRubricTab.tsx`. The editor sends no
    request and knows no path or credential: the three functions are the mount's. It fails
    CLOSED (a failed load empties the form and takes Add, Normalise, Save and Reset away), and
    a mount that hands over no `reset` (an operator acting on a workspace, the console's
    default) has no button and no way to send that request. WHEN to read stays the mount's
    choice, and a language switch never reads again (it would throw away unsaved rows).
  - `components/history/Lists.tsx`: `RecordingsList`, `SummariesList` and `ListBody`, mounted
    by `app/workspace/HistoryTab.tsx` and `app/account/HistoryPanel.tsx` (whose speech-clip
    and conversion lists stay its own and use `ListBody`). A list is `undefined` (not read
    yet), `null` (the read failed, shown as "could not load", never as an empty history) or
    rows. A row opens in the page's Analyse screen.
  The account page therefore reads some `tn.` keys (the comment in `lib/i18n/index.ts` says
  so). A new page that needs one of these forms mounts the component; it does not copy it.
- **Navigation: a left sidebar with search, grouped by what a screen is FOR** (2026-12-10,
  rebuilt the same day; `lib/nav.ts` the map, `components/Shell.tsx` + `Shell.module.css` the
  frame, `lib/useHashNav.ts`, search words in `lib/i18n/navWords.ts`, named features in
  `lib/navFeatures.ts`). Every page renders inside `<Shell>`. A visitor with no session keeps
  the top bar (`Header`). Any session (operator, workspace user, registered account) gets the
  sidebar and a bar above the page with the trail ("Knowledge Base > Import") and, for the
  operator, the workspace picker. The first sidebar mirrored the page FILES and gave the
  operator 45 rows on three levels, with one subject on several screens; the owner called it
  bad in looks, logic and architecture, and three audits of every screen's purpose agreed. The
  map is now three steps and never more: **side > group > screen**.
  - **Two sides, one at a time, for the operator**: *Platform* and *Workspace*, a two-button
    switch under the search box (`CONTEXTS`, `contextFor`). The switch follows the screen on
    show; a flip by hand lasts until the next move; on a screen of neither side (the editor)
    the last side is kept (`localStorage cq_nav_ctx`). A workspace user and a registered
    account have one side and no switch.
  - **Groups are headings, by purpose** (`g(...)`, id `g:<name>`, one line icon each, no icon
    and no emoji on a row): Platform = *Customers* (Tenants, Users, Visitors & limits),
    *AI usage* (Overview, All calls, Prices & markup), *Monitoring* (Live status, Server
    load, Status history), *AI* (AI providers, AI per workspace), *Chat bot* (Default bot,
    Bot control),
    *Defaults* (Default rubric, Default CRM form, Analysis & storage). Workspace = *Calls*
    (Analyse a call, Bulk analysis, History), *Knowledge base* (Documents, Import, Test
    search, Review queue, Ask the KB, Maintenance), *Settings* (Rubric, CRM forms, Sentiment,
    Transcription, Bot, and the operator's AI providers). A group is not a place: no address,
    never a search result. *AI*, *Chat bot* and *Defaults* start folded (`folded`): they are
    set up once, and the whole list then fits a laptop screen. A group a person opened or
    closed stays that way (`localStorage cq_nav_shut`), and the one the screen on show is in
    opens on arrival.
  - **A page opens on the first row of its side.** `/workspace` with no fragment opens on
    *Analyse a call* (`HOME_TAB` in `app/workspace/page.tsx`; until 2026-12-11 it opened on
    the knowledge base although *Calls* is listed first).
  - **A screen's group is not its page.** The review queue is a tab of `/workspace` and a row
    of *Knowledge base*; *AI providers* (`/console#ai`) sits beside *AI per workspace*
    (`/ai-config`). Which file draws a screen is the address's business only.
  - **Screens that were doubles are one screen** (`MOVED` in `lib/nav.ts`, old address → new,
    still opened by every old link, `?tab=` and bookmark): the console's *Server health* is
    *Monitoring > Server load* (`/noc#trends`, the same `app/console/HealthTab.tsx`); *Voices*
    and *Embeddings* are cards of *AI providers*; *Integrations* (transcription defaults,
    analysis instructions) and *Storage* are *Analysis & storage* (`/console#analysis`); the
    KB's *Overview* is the cards above *Documents*; *Duplicates* and *Activity* are cards of
    *Maintenance*. The console went from 13 screens to 9 and the KB from 9 to 6. Since
    2026-12-11 usage's *Recordings* and *Chat bot* are the *All calls* screen with its rows
    added up another way (`/usage#recordings` and `/usage#bot` open it on that view), and
    usage went from five screens to three. Names on
    screen that changed: *Anonymous limits* is *Visitors & limits*, *AI setup* is *AI per
    workspace*, NOC's *Live* / *History* are *Live status* / *Status history*. Older notes in
    this file use the old names.
  - **A screen with no row** (`hidden: true`): it has an address, a trail and a place in the
    search, and lights the row it sits under. KB *Chunks* (opened from a document) under
    *Documents*; the public page's four tabs under *Public app*, which is ONE row because a
    signed-in person goes there to see what visitors see. The public page therefore keeps its
    own tab strip in both frames. A registered account is not shown the *Public app* row
    (`ACCOUNT_TOOLS` in `buildNav`): its own *Text to Speech* and *Audio Converter* are the
    same two panels, and one person gets one of each.
  Pinned from 900 px wide (an iPad in landscape shows it), a drawer with a menu button below
  that; it folds away and the choice is remembered (`localStorage cq_side`). **Search** (the
  box at the top, Ctrl/Cmd+K, arrows + Enter) finds screens and named features inside them
  ("kill switch", "greeting", "markup", "PDF"), in all three languages whatever language is on
  screen; picking a feature opens its screen and scrolls to it. A screen that was folded into
  another is found by its old name ("duplicates", "voices", "storage", "health"). Rules that
  must not regress:
  - **`lib/nav.ts` is the only list of screens.** A screen's id is its address
    (`workspace/kb/import` is `/workspace#kb/import`). A new tab or section needs a node there,
    in the group it belongs to by purpose, and a `navk.<id>` line of search words in en/ka/ru.
    `lib/__tests__/nav.test.mts` reads the pages' own `TABS` / `KB_SECTIONS` / `MODES` lists as
    text and fails when one side has a screen the other lacks, so keep those entries one per
    line in the `{ key: '...', label: '...' }` shape (a `page.tsx` cannot export them: Next
    refuses extra exports from a page). The same file pins the SHAPE: a section holds groups,
    a group holds screens, nothing deeper; at most six groups a side and six rows a group; at
    most 22 rows on show for an operator. A screen that is removed or merged gets a `MOVED`
    line, never a dead link. `/copilot` (a test harness that needs a pasted key) and
    `/embed/report` (a page inside another site's iframe) are deliberately not in the tree.
  - **Who sees what is `buildNav(who)`**, from the three session keys, the way the pages decide
    it: a workspace token wins over the admin token for the workspace section and never lists
    *AI providers*; the platform pages need the admin token. The sidebar hides links and
    grants nothing: every page and every route still checks for itself. A row a page hides
    (a member's *Ask the KB*) stays hidden on every page for the session
    (`sessionStorage cq_nav_hide`); a page passes `hide` only once it knows.
  - **The address follows the screen.** `Shell` writes the fragment whenever a page's `active`
    changes (`urlSteps` in `lib/nav.ts`): a person's move is a new history entry (the click
    handler says so with `userMove()` from `lib/useHashNav.ts`), the page's own change rewrites
    the current one, and where a page starts is not written. Pages read the fragment with
    `useHashNav` (the workspace page has its own listener) and never write it; Back and
    Forward arrive as `hashchange`. `?tab=` is dropped once the fragment says it and `?tenant=`
    is kept. `/usage#<uuid>` and `/ai-config#<client_id>` still work (a uuid is not a screen).
    A fragment naming a screen the page refused is corrected (`settleSteps`).
  - **A row of the page you are on does not reload it** (`onNavigate`; a half-filled form in
    another tab survives) and the page scrolls to its top. A row of another page is a real
    link (`/console#users`).
  - **Named features** (`lib/navFeatures.ts`): a row is `{node, label}`, where the label is an
    EXISTING i18n key that is the visible heading on that screen, and `operator: true` marks
    what only the operator sees. `navFeatures.test.mts` fails a key or a screen that does not
    exist. Picking one opens the screen and looks for about 3 s for the element with that text
    in any language, opens a closed `<details>`, scrolls it under the bar and rings it; across
    pages through `sessionStorage cq_nav_find`. A feature that is not on the page right now is
    not an error.
  - **No flash of the wrong frame:** an inline script in `app/layout.tsx` stamps
    `html[data-nav]` (`side` | `top`) and `data-side` before the first paint; `<html>` carries
    `suppressHydrationWarning` for exactly that. `globals.css` hides `.app-header` under
    `data-nav="side"`. After that the frame follows the session by itself:
    sign-in, sign-out and an expired token call `sessionChanged()` (`lib/session.ts`) and
    `Shell` reads the three keys again. No page remounts `Shell` with a `key`.
  - **The drawer** (below 900 px) makes the page behind it `inert`, locks its scroll with
    `html[data-drawer] body`, and gives focus back to the menu button when it closes.
    `data-drawer` also tells a page's own key handler (the editor's Escape) to stand down, and
    Ctrl/Cmd+K does nothing while a dialog (`.cq-modal-bg`) is open.
  - **Search needs every word to match.** Rank: screens by name, then features by name, then
    screens by a search word. A word of one or two letters must start a word ("ip" is not
    "transcr-ip-tion").
  - **A width rule that says `100vw` is wrong beside the pinned sidebar.** The tenants table's
    sub-panel (`.table-wrap .sub` in `globals.css`) subtracts `--side-w` under
    `data-nav="side"`; a new rule of that kind has to do the same.
- **Single sign-in** with admin routing; superadmin creds validated server-side.
- **Auto-deploy webhook** (push to `main` → server pulls + rebuilds). See §5.
- **Multi-provider AI** (`services/ai_registry.py`, `ai_resolve.py`, `providers/*`). A registry of
  named **connections** — `ai_connections(name, capability llm|stt|tts, provider, model,
  base_url, sealed key, settings)`, one **default per capability** — plus per-workspace
  **assignment** (`tenant_ai_assignments`, a dropdown on `/ai-config`) and a workspace's **own
  key** (`tenant_ai_overrides`, the workspace page's *AI providers* tab; **superadmin only**
  since 2026-11-10 — the tab is mounted only in operator mode and `/ai/config` answers only
  `Principal.is_operator`, 403 for the workspace's owner, members and API key; never a base
  URL; keys owners saved earlier still resolve until the operator removes them). Text providers: Anthropic, OpenAI, Gemini; speech-to-text: ElevenLabs, OpenAI, Gemini
  (`gemini-3.5-transcribe`, the default, on Google's Interactions API — native diarization +
  word timestamps, BCP-47 language hints, key terms never sent (timings win — §4); any other
  Gemini id is a chat model asked for a transcript through `generateContent` — segment-level
  timings, speakers by ear); text-to-speech: ElevenLabs, OpenAI — STT and TTS are resolved independently. Console: *AI providers* tab (Test connection / Make default /
  Deactivate). Provider keys are **encrypted at rest** (`services/secrets.py`, `SECRETS_KEY`).
- **Conversational AI — customer chat bot + operator copilot** (`routers/chat.py`, mounted at
  `/v1/chat/*`; design in `docs/ADR-001-conversational-ai.md`). The customer's **chat service**
  calls CQ server-to-server with a separate **integration credential** (`X-CQ-Key: cqi_…` +
  `X-CQ-Tenant`, granted per tenant — issued from the console's *Bot control → Chat connections*).
  **Autopilot** (`POST /v1/chat/answer`) answers customers from the tenant's KB documents that were
  *shared with the bot*, refuses with **zero tokens** when ungrounded, and returns a handoff for a
  human; after handoff the **copilot** (`/v1/chat/turns` → `/suggestions`) drafts replies for the
  operator. Per-tenant settings live in the portal's **BOT** tab (`/chat/config`), the inherited
  baseline in the console's **Default bot** tab (`/admin/chat/default-config`), and the operator
  brake in *Bot control* (kill switch). Token usage is metered per tenant in `llm_usage`
  (`feature = autopilot | triage | copilot | handoff`). Contract for the chat-side team:
  `docs/CHAT_INTEGRATION.md`; paste-ready Claude Code prompt for their repo: `docs/CHAT_SIDE_PROMPT.md`.
  **The consumer is Swift Chat ("CQ Chat")** — `swiftchat-server` (Express + Prisma + Socket.IO,
  `src/services/cq/*`, `src/routes/cqRouter.ts`) and `swiftchat-suite` (React dashboards + the
  customer widget). Its conversation `aiState` is `bot` (CQ answers; the session stays `waiting`
  with no operator and is **excluded from auto-assignment** until handoff, though operators see
  it with a "Bot answering" badge and may claim it) → `handed_off` (a human owns it; every message
  is mirrored to CQ for the copilot; one-way) | `copilot` (tenant mapped to CQ but the bot was not
  offered — autopilot off, circuit open or bot paused: plain human flow + copilot mirrors) |
  `closed`. Customer socket events: `session:ai-state`, `session:request-human`. Inline `[n]`
  citation markers are **stripped** from bot replies on every channel; operators get citations in
  the copilot panel.
  **What the bot answers (2026-09-14):** a message whose own words strongly match the shared
  documents goes straight to the grounded answer; anything else gets one small **triage** call
  (no passages) that sorts it into business (→ documents or refusal + colleague) / related
  (→ a labelled general answer under `answer_policy: general` or `open`, refusal + colleague
  under `kb_only`) / chitchat incl. today's date, time and opening hours / off_topic (one-line
  redirect — under **`open`** (2026-09-16, *Answer any question*) a short general answer instead —
  counted per conversation under every policy: warning at `off_topic_warn_after`, then the
  **cut-off** at `off_topic_cutoff_after` — canned copy, no model call, **no handoff**) / risky
  (emergency number first + colleague). Set per workspace in the BOT tab (policy, "about the
  business", time zone + weekly hours, off-topic thresholds and copy) and inherited from
  *Default bot*; switching to `general` or `open` asks for confirmation, back to `kb_only` never.
- **Another answer engine for the public bot: Briano** (2026-11-27; `services/briano.py` the
  REST + WebSocket transport, `services/chat_engine.py` one exchange per message,
  `services/chat_engine_store.py`, `db/chat_engines.sql`, console card
  `app/workspace/EngineCard.tsx` on the BOT tab, operator only; routes
  `/admin/chat/{tenant_id}/engine` GET/PUT/DELETE + `/test`, superadmin only). Briano is an
  insurer's own customer-service agent with its own knowledge base. A workspace whose
  `chat_engines` row says `briano` and is enabled gets its `/v1/chat/answer` reply from Briano:
  `run_answer` still runs the kill switch, the autopilot switch and escalation first (step 1-3),
  then step 4 (`_engine_answer`) replaces retrieval, triage and the answer model. CQ keeps the
  disclosure, the hand-over summary, the link allowlist (`allowed_url_hosts`), the length limit
  and a per-workspace `commitment_policy` (`handoff` default | `withhold` | `allow`; an
  `assurance` hands off under all three). The contract with CQ Chat is unchanged
  (`docs/CHAT_INTEGRATION.md` §5.2 lists the new reason strings). Do not undo:
  - **Never through `llm.py`.** A Briano wait is up to 35 s of idle time; the 8-slot admission
    semaphore would let one slow insurer block every workspace's AI.
  - **One clock, and failures are 200s.** `timeout_s` (default 35, max 40) covers the wait for an
    earlier message of the same conversation, the post, the socket and the history read. CQ Chat
    gives up at 45 s and opens its per-tenant circuit on a timeout or 5xx, which would also stop
    the operators' drafts — so every engine failure is a normal envelope with the hand-over notice
    and `handoff.reason: engine_<code>`.
  - **The token is in the WebSocket query string.** Every error text from `briano.py` passes
    `redact()`; no route returns the token (`token_set` + last 4 only); it is sealed with
    `secrets.seal` and listed in `secrets._KEY_COLUMNS`.
  - **One message at a time per conversation** (Briano merges messages sent within ~5 s): an
    in-process lock in `chat_engine._one_at_a_time`, correct only with ONE uvicorn worker.
  - **A failure that may leave an answer in flight retires the thread** (`mark_engine(...,
    drop_thread=True)`; `chat_engine._NOT_POSTED` lists the failures that keep it). Briano's
    socket carries no message id, so a late answer would otherwise arrive on the next
    message's socket as the reply to a different question.
  - **The engine posts THIS request's text** (`ctx.envelope["text"]`), not the newest customer
    turn in the mirror, which a concurrent delivery may have written.
  - **Total time is bounded, not per phase**: every REST call and the socket wait run under
    `asyncio.timeout(time left)`; the hand-over summary after an engine reply is capped by
    `chat.ENGINE_TURN_BUDGET_S` (40 s for the whole turn).
  - **The thread lives in `chat_conversations.metadata->'engine'`**, so a GDPR purge removes it;
    renewed after `thread_ttl_hours` (23) and once on "thread do not have provider". The same
    mark keeps the conversation out of curation mining (`miner._collect_chat`), and the envelope's
    `scope.source = 'engine'` keeps its suggestion rows out (`_SUGGESTIONS_SQL`).
  - Autopilot may be switched on with no public CQ document when the engine answers
    (`chat_engine_store.answers_elsewhere`, in all three autopilot gates).
  - The copilot still drafts from CQ's own KB for these workspaces (the engine is loaded for
    autopilot turns only).
  **Per workspace, off unless switched on:** a workspace with no `chat_engines` row, or with
  "Briano answers" unticked, runs on CQ exactly as before; each workspace has its own URLs,
  token and settings. **Test connection** creates one thread, then opens and closes that
  thread's WebSocket (`briano.check_socket`) — no customer message is sent — and its result's
  `step` (`rest` | `websocket`) says which address failed.
  **Test chat** (2026-12-04, under the card once Briano is saved; `POST /admin/chat/{tid}/
  engine/try` → `chat.preview_engine` → `chat_engine.try_answer`): the operator writes as a
  customer and sees the reply after CQ's checks and AI notice, plus the verdict (answered /
  goes to a person and why), with the SAVED engine even before "Briano answers" is ticked.
  No conversation row, no usage row, no hand-over summary; the Briano thread lives in the
  browser. The rule for what CQ does with a reply is ONE function, `chat_engine.reply_checks`,
  called by both the public bot and the test chat — keep it that way, or the test lies.
  `allow_all_links` (setting, default false; "Keep every link Briano sends") keeps every
  http(s) link whatever the host; javascript:/mailto:/credentials/images still go.
  `handoff_mode` (setting, default `cq`; "Who hands the chat to a person"): `cq` = CQ's
  "talk to a person" words, `commitment_policy` AND the engine's listed phrases/tools hand
  over; `engine` = only the engine's listed `handoff_phrases` / `handoff_tools` do — step 3 of
  `run_answer` is skipped (Briano gets "I want a person" too) and figures/promises are sent
  without a hand-over (`chat_engine.engine_decides`). An engine failure or an empty reply still
  hands over under both: the customer would otherwise get nothing. The owner chose this for
  GPI on 2026-12-04 ("we don't hand over until Briano says that"); on that day Briano's agent
  had only a `rag_info` tool and told customers who asked for a person to call the hotline,
  so until Briano gets a hand-over signal, an `engine` workspace reaches a person only on a
  Briano failure.
  **Interactive messages** (2026-12-07; `services/rich_reply.py`, contract
  **`docs/INTERACTIVE_MESSAGES.md`**): Briano's assistant message has an `actions` array (and a
  `skip_ai_answer` flag), always empty so far. CQ reads `choices` / `cards` / `links` / `form`
  items from it, checks them (types the workspace enabled — `rich_types`, forms OFF by default —
  bounded plain text, URLs through the same rule as links in the text, images https), and sends
  them as `reply.rich` beside `reply.text`; the text is always the fallback. A `handoff` action
  (`handoff_actions`) or, if `handoff_on_skip`, `skip_ai_answer: true` is a hand-over signal
  (`engine_handoff:action|skip`). Taps come back as ordinary messages. CQ's side is built and
  tested. **2026-12-22: this is CommuniQ's own format for ANY bot** (vendors build from
  `docs/BOT_INTEGRATION_GUIDE.md`); Swift Chat's side is built on its branch (web widget only).
  **The operator hand-over event** (`briano.parse_handover_event`, `chat_engine.handoff_signal`
  returns `event`): a `{"event": "handover", reason?, message?, goal?}` frame on the answer socket,
  sent before or instead of the assistant message, makes the answer carry `handoff.recommended`
  (`engine_handoff:event`, always honoured, in both hand-over modes); `message` is the reply when
  no text follows within `EVENT_GRACE_S`. A hand-over OUTSIDE a turn is `POST /v1/chat/events`
  (`services/bot_events.py`): CQ writes the summary and calls Swift Chat's
  `POST /api/cq/inbound/events` (3 attempts on network/5xx, never on 4xx) with the address and
  `cqi_` key saved in console *Bot control* (`app_settings 'chat_callback'`, key sealed, never
  returned). Not built: a socket kept open after the turn to catch late events.
  While Briano is the saved engine, the BOT tab folds CQ's own answer settings (persona,
  refusal, retrieval, answer policy, hours, off-topic) into a closed section and keeps what
  CQ still applies to Briano (greeting — CQ Chat shows it when a chat opens — languages,
  escalation, reply length, caps, chat model, hand-over summary, disclosure). It learns the
  engine from `GET /chat/config`'s `answer_engine` (`{engine, enabled}`, no URL or token).
  Verified against the real Briano dev API on 2026-12-04 (§6). Usage rows carry provider
  `briano`, model `briano` (`model_label`), `characters` = reply length; no price row exists
  until the operator adds one.
- **Ask the KB** (2026-12-01; `services/kb_ask.py`, `routers/kb_ask.py`, `db/kb_ask.sql`,
  contract **`docs/ASK_THE_KB.md`**, words in **`GLOSSARY.md`**). An operator of a workspace's
  contact centre pastes a customer's question into their own system (first: TBC Pay's
  `/operator` page) and gets a **Reply** (to paste or read aloud), **Operator steps** and up to
  3 **Sources**, from ALL of the workspace's documents (internal ones included). The caller is
  that system's SERVER with the workspace's chat connection holding the new scope **`kb:ask`**
  (`POST /v1/ask`, `POST /v1/ask/{id}/feedback`); removing the scope switches it off, and the
  bot's emergency stop does not. Events: `sources` (before any model call) → `reply` pieces
  (the tool input streamed through the new `llm.call_tool(on_json=…)`, decoded by
  `kb_ask.ReplyStream`) → `done` (authoritative). Rules the owner decided — do not drift: only
  the knowledge base (no passages = `not_found`, zero tokens); two passages disagreeing = no
  Reply (`conflict`); internal system names, paths and staff e-mails only in the steps; ID /
  card / IBAN numbers masked (`kb_scan.mask_personal`) before the model and the table see the
  question; no length limit (only `MAX_TOKENS`); the bot's model; 60 a minute per workspace,
  20 per operator; the question stored masked for 30 days (worker `retention_purge`), the
  answer and the conversation never. The workspace sees **Unanswered questions** (KB tab:
  not found / conflict / cut off / 👎, grouped) with "Add to KB". `/usage` group `ask`.
  nginx has its own unbuffered `location ^~ /api/v1/ask` in BOTH server files.
  **The access key** is managed on the workspace page (KB tab → *Ask the KB*, SUPERADMIN
  acting as the workspace only — `kb_ask.require_operator`, never the owner):
  `GET|POST /kb/ask/access`, `POST /kb/ask/access/stop-old` →
  `chat_credentials.kb_ask_access / kb_ask_generate / kb_ask_stop_old`. "The workspace's
  key" is the newest active integration whose scopes are exactly `{kb:ask}` with an active
  grant for this workspace and none for another; Regenerate = `rotate` with a ONE-day
  overlap. The Unanswered list is owner + superadmin (`may_configure_workspace`).
  **Such a key may leave `X-CQ-Tenant` out** (2026-12-02, the owner asked why a server should
  keep two values): `chat_credentials.resolve` then uses `_RESOLVE_SOLE_SQL` — the same joins,
  scopes exactly `{kb:ask}`, exactly one active grant — and the client id still comes from the
  grant row. A chat-bot key, or an Ask key granted a second workspace, still 401s without it.
  **The AI summary is a per-workspace switch** (2026-12-07; `kb_ask_settings.summary_enabled`,
  default on; `GET/PUT /kb/ask/settings` — any member reads, the owner / API key / superadmin
  acting as the workspace changes it; card `kb/AskSummary.tsx` in the KB tab's Ask the KB
  section). Off: `kb_ask.run` calls NO model and sends `sources` (up to 5, each with the whole
  passage in `text`) then `done` with `outcome: "passages"`, `summary: false`, no Reply, no
  steps (the owner's choice: "only the found passages"). Nothing found is still `not_found`.
  `passages` counts as answered on the Unanswered list. Every `done` now carries `summary`.
  **The Reply streams only because the tool is sent with `eager_input_streaming`**
  (`llm_anthropic.call_tool`, only when a caller passes `on_json`). Without it Anthropic holds
  each tool parameter back until it is whole: the first real question (2026-12-02, Haiku 4.5,
  571 tokens out) showed nothing for 14 s and then the whole Reply at once. Haiku writes Georgian
  at ~40-60 tokens/s here, so the full answer still takes that long; `kb_ask_questions.
  first_reply_ms` measures what the operator waits for.
- **Bulk analysis** (2026-12-02; `services/bulk.py`, `routers/bulk.py` at `/bulk/*` AND
  `/v1/bulk/*`, `services/llm_batch.py`, `db/bulk.sql`, `db/llm_batch.sql`, workspace tab
  `app/workspace/BulkTab.tsx`; design **`docs/BULK_ANALYSIS.md`**). Many calls, the workbench's
  checks (`factcheck`, `semantic` — the words only, `summary`, `crm`, `score` after the first
  two). A run is created, its files added ONE PER REQUEST (each pays 1 + one unit per check, as
  the workbench charges), then started; `cq-worker`'s `bulk_tick` runs every file: transcribe
  live, then the checks, results stored exactly where the workbench stores them. **Economy**
  runs the checks inside `llm_batch.scope()`: `llm.call_tool` then stores the request
  (`llm_batch_requests`, keyed by a hash of the exact request) and waits; `batch_flush`
  submits each workspace's queued requests as one Anthropic Message Batch, `batch_poll` stores
  the answers, writes the usage rows (`llm_usage.batch = true`) and wakes the analysers. Do not
  undo: a bulk recording waits as `waiting` (the api's startup sweep fails `queued` /
  `transcribing` / `analyzing`); the caller's `external_ref` lives on `bulk_items`, NOT on
  `audio_jobs` (unique per workspace there — the `/v1/analyses` idempotency key); no API key is
  ever stored (re-resolved per submit/poll); a live reader (`on_json` / `on_progress`) and a
  provider without `supports_batch` are never batched; only Anthropic batches in v1.
  `ai_prices.batch_discount_pct` (default 50, editable in *Prices & markup*) comes off the
  token cost of a batch call in `usage_price`. The worker caps its own embedding calls
  (`embeddings.limit_concurrency(4)`): a returning batch can wake hundreds of fact-checks.
- **Call reports, embedded in a tenant's own app** (2026-12-08; `services/call_meta.py`,
  `services/reports.py`, `services/report_auth.py`, `routers/reports.py`, `db/reports.sql`, page
  `frontend/next/app/embed/report/`; contract **`docs/REPORTS.md`**). A tenant's SERVER sends
  call metadata — operator, queue, direction, start time, duration, and ANY other field (CRM
  included) in `fields`, stored exactly as sent (owner's decision: no masking) — with
  `POST /v1/calls/meta` (≤ 1,000 calls, upsert by `external_ref`: a sent standard field
  replaces, `fields` merges, null deletes) and/or as the `meta` form field of a bulk file. Rows
  live in `call_meta` and point at the newest analysed recording (`job_id`, linked from
  `bulk_items` or `audio_jobs.external_ref` whatever the order). The report is an iframe:
  `POST /v1/reports/links` (workspace API key) answers `…/embed/report#t=<ticket>`; the page
  swaps the one-time ticket (60 s, single use via `report_link_uses`) for a read-only session
  (`X-Report-Token`, 1 h, renewed up to 12 h) and refuses a parent site other than
  `parent_origin`. Report tokens are signed with a key DERIVED from `JWT_SECRET` for this purpose
  only, so `auth.verify_token` never accepts one and `/reports/*` accepts nothing else. Views:
  overview, operators, queues, any metadata field with ≤ 50 short values, daily trend, calls,
  one call (metadata, scorecard, tone, fact-check, transcript, audio via a per-call token), CSV.
  Dates are `call_started_at` (else the upload) in Tbilisi time; "weak" = below the link's
  `weak_below` (default 70); "rude" = agent tone impolite/rude/aggressive. Supervisors only, in
  tenant projects only (no CQ workspace tab — owner's decision). Bulk files keep their audio
  for the workspace's `bulk_settings.audio_days` (7-90, default 90; Bulk tab or the widget),
  replacing the global Storage deadline (`retention_days`) that every other recording gets.
  Do not undo: a FULL JOIN needs plain equality (`COALESCE(k, chr(1))`), `IS NOT DISTINCT FROM`
  is refused by Postgres there.
  **Past days sent again** (2026-12-21): `POST /v1/calls/audio` takes `backfill_day`; that day gets
  a run (`bulk_runs.backfill_day`, `intake_day` NULL) and a daily maximum of its own, and a call
  that arrived before runs again only for the checks that failed or are missing
  (`intake._redo_checks`), from its stored recording. `GET /v1/calls/days` lists the days. The
  call page shows the CRM form, the summary and the reason of a failed check: until then both
  were filled, paid for and shown nowhere in the report.
  **Failed calls run again from CQ's side** (2026-12-21; REPORTS.md §5.1): the Runs tab names why
  calls failed (`runs()[].reasons`) and an editing link runs them again from the stored recording
  or transcript, with no resend (`intake.retry_plan` / `retry_calls`, `GET|POST /reports/retry`).
  Do not undo: one new item per call in the call day's backfill run, under the intake advisory
  lock and only if the failed item is still the call's newest (two presses cannot double-run);
  units are reserved after the placeholder and it is deleted on a refusal; `_needs` is the one
  rule of "what is missing" shared with the backfill; a backfill's daily maximum counts DISTINCT
  calls so a retry never uses it up; silence (`NOTHING_SAID`) is never retried.
  **Redesign, same day — the widget holds every analysis setting** (`services/intake.py`,
  `app/embed/report/manage.tsx`; owner: "everything through the embedded widget, only audios and
  metadata are saved on IRAO's side"). The tenant keeps ONE setting (calls a day it picks: every
  Nth call of each operator, ≥ 1 each) and a nightly sender: `GET /v1/calls/missing` (days never
  marked complete — only after the first completed one — and `picked` calls without audio, last
  7 days) → `POST /v1/calls/meta` for every call with `picked` → `PUT /v1/calls/days/{day}` →
  `POST /v1/calls/audio` per picked call (201 queued | 200 already | 200 over_limit; a 429 keeps
  nothing, so `missing` lists it again). Each file is an item of an automatic run per workspace
  per Tbilisi arrival day (`bulk_runs.origin = 'intake'`, `intake_day`), so `bulk.tick` runs it;
  a placeholder item (`receiving`) taken under a per-workspace advisory lock enforces the
  widget's daily maximum. Widget tabs Runs / Settings (`report_settings`: checks, mode,
  `daily_max` 300; audio days) / Rubric (+ "score a period again" = a run of `origin =
  'rescore'`: first the fact-check / tone check ticked in Settings that a call lacks, one unit
  each, then the score, one unit per call); calls list `scope=all` with each call's state. A link's
  `can_edit` (tenant's server decides per person) gates every change; changes go to
  `report_changes` under the link's `user`; the console's tenant list has **Open report**
  (`POST /admin/reports/{tenant_id}/link`, edit rights, "CQ superadmin"). Results stay in CQ.
- **Custom parameters from the customer's website** (2026-12-22; `services/chat_metadata.py`,
  contract `docs/CHAT_INTEGRATION.md` §5.2a). SwiftChat sends `metadata` (the complete current set)
  on `/v1/chat/answer` and `/turns`; CQ is the middleware to Briano: the workspace's
  `chat_engines.settings.metadata_map` (default `token=token`, engine card) picks values that go to
  Briano unchanged as `metadata` at thread creation. Do not undo: **absent means empty on
  `/answer`** (SwiftChat omits the field after a logout, and the old token must not stay) but
  "unchanged" on `/turns`; a mapped value is never stored, logged or put in a prompt (only an HMAC
  fingerprint in `metadata->'engine'->'meta'`, and `chat_engine._scrub` on error texts); a changed
  fingerprint retires the Briano thread (Briano takes metadata only at creation); every other
  value is stored in `chat_conversations.metadata->'custom'` (replaced, not merged) and shown to
  the model inside `wrap_untrusted`, unverified. Not built: Briano's other metadata keys (it names
  only `token`), signing of the values.
- **KB curation loop** (`routers/curation.py`, `services/curation/{miner,cluster,propose,apply,
  runner}.py`, `db/curation.sql`, run by `cq-worker`): nightly, per tenant (staggered 02:00–05:00
  UTC), chat turns + call transcripts are mined → clustered → turned into KB **add / update /
  remove proposals** that a human reviews (`/v1/curation/proposals` for tenants,
  `/admin/curation/{tenant_id}/...` for the operator; accept / decline / bulk). **Nothing
  auto-applies at any confidence**, and curation is **never reachable with an integration
  credential** (`_deny_integration`) — the chat service can feed it, not review it.
- **Server health (superadmin)** (`services/health_metrics.py`, `routers/admin.py` under
  `/admin/health/*`, screen *Monitoring > Server load* at `/noc#trends`, drawn by
  `app/console/HealthTab.tsx` (a console tab until 2026-12-10), tables
  `system_metrics` / `tenant_load` in `db/health.sql`): KPIs (CPU, load, memory, swap, disk,
  network and disk throughput, api RSS/CPU/fds, DB size + pool, active jobs, uptime), charts over
  **1h / 6h / 24h / 7d / 30d** downsampled **server-side** with `date_bin` (≤ ~400 points), and a
  **per-tenant load table** (requests, errors, latency, bytes, AI calls/tokens from `llm_usage`,
  audio jobs/ms) where **share = request wall time** — the honest attribution, because analyze and
  AI work run inside the request. **Retention days** (1–365, default 7) and **sample interval**
  (5–300 s, default 10) are settable in the tab (`app_settings` key `health`).
- **NOC (superadmin)** (`/noc`; `services/noc.py` → `GET /admin/noc/overview`; page `app/noc/`;
  strings `noc.*`). One screen answering "is the platform healthy right now, and which part is
  not", in the order of how badly it hurts: what needs attention, the **AI providers** (per
  active connection: calls / failure rate / p50-p95 from `llm_usage` over 15 min, last success and
  failure, last manual *Test connection*, plus the network path to its host), the **network**
  (packet drops and errors from the container's interface counters, and a **TCP-connect probe**
  of every provider host plus an internet baseline every 30 s — no credential, no tokens; a
  baseline that fails with the provider tells "our network" from "their outage"), **services**
  (Postgres latency / connections / pool, the embeddings service, the voice-tone sidecar, and
  every `cq-worker` duty from `worker_heartbeat`), the **host** (the Health tab's sampler),
  **workload** (5xx rate, stuck analysis jobs, the re-embed queue) and the TLS certificate.
  **The server decides every colour** from the thresholds `noc.T` (ok / warn / crit; `unknown`
  = no data or not configured and never turns the overall status red; a failure rate or 5xx
  share needs a minimum number of calls before it means anything) — the page only labels.
  **Live, not polled:** the api computes ONE snapshot every `NOC_INTERVAL_S` (10 s, min 5) in
  `noc.collect_loop` and pushes it over `GET /admin/noc/stream` (SSE; `X-Accel-Buffering: no`,
  a keep-alive after 15 s of silence, a size-1 queue per viewer so a slow reader never queues);
  the page (`useNocStream`) paints from `/admin/noc/overview`, then listens, reconnects with
  backoff, holds no connection in a background tab, and falls back to polling on a backend
  without the route. **History:** `noc_history.record` (a `noc.sinks` entry registered in
  `main.py`) stores a compact snapshot in `noc_snapshots` every `NOC_STORE_EVERY_S` (60 s) and at
  once when the overall status changes, for `NOC_RETENTION_DAYS` (30; the worker's `health_purge`
  trims it). `GET /admin/noc/history/days|history|snapshot` feed the page's **History** mode: a
  date picker, a 31-day strip, a 5-minute timeline of the day, an incident list, the day's charts
  and the full board as it was at any stored minute. A stored snapshot has `probes[].history`
  emptied (the live ring is not kept).
  Probe history is **in memory** (one api process), so a deploy resets the last hour of RTT/loss.
  `NOC_TLS_HOSTS` (env, comma list, empty by default) names the host(s) whose certificate expiry
  is watched; it is probed from inside the api container, so the name must resolve there.
- **AI usage, down to one call** (`/usage`, superadmin; `routers/usage_admin.py` →
  `services/usage_report.py` (overview, call log) and `services/usage_drill.py` (recordings,
  conversations), shared filter/group/totals helpers at the bottom of `services/usage.py`;
  columns in `db/usage_detail.sql`). One `llm_usage` row per AI call — text models through
  `llm.py`, and speech-to-text, text-to-speech and the local voice-tone model through
  `llm.record_usage` (called from `voice.py` / `sentiment.py`). A row says which workspace,
  user, provider, model and analyser (`feature` → group in `usage.GROUPS`), and what it was
  FOR: `job_id` (the recording), `summary_id`, and for the chat bot `conversation_id` +
  `turn_id` (the customer message that caused it) + `suggest_ref` (tells a regeneration from
  the original). Tabs: Overview (breakdowns by workspace / analyser / provider / model / feature
  / user + a time series), **All calls** and **Prices & markup**. *All calls* is ONE list with
  a three-way switch for what a row is (`app/usage/LedgerTab.tsx`; `usagePlace` in
  `app/usage/logic.ts` maps every old tab name): every call, by recording (tokens per analyser
  per recording → each call) or by chat conversation (per conversation → per question). Until
  2026-12-11 these were three tabs. The choice is remembered (`localStorage cq_usage_rows`);
  `?tab=calls` always opens the per-call rows, which is what the address links from the
  Visitors and Users lists need. One filter bar (period or
  custom dates, workspace, analyser, provider, model, kind, status); the lists sort and page
  server-side. **Superadmin only at every layer** — `require_admin` on the router (pinned by
  `tests/test_usage_superadmin_only.py`), the nav link, and the page itself sends a signed-in
  tenant to `/workspace`.
- **AI cost in USD, for billing** (`services/pricing.py`, `db/pricing.sql`, `/usage` →
  *Prices & markup*; decided 2026-11-09: historical price, raw cost + markup, superadmin only,
  USD only). The operator keeps a **versioned price list** (`ai_prices`: provider + model or
  `*` + optional kind; USD per 1M input/output/cache-write/cache-read tokens, per hour of audio,
  per 1K characters; `effective_from`) and **versioned markup** (`ai_markups`: a default plus
  per-workspace overrides; a NULL pct on an override = "back to the default from this date").
  Every call is costed at the price and markup **in force when it ran**; the result is stored
  on the call (`llm_usage.cost_usd / markup_pct / billed_usd / price_id`) and every report
  sums it — cost to us, to bill, margin, per workspace / analyser / model / recording /
  conversation / call, plus a cost-per-day chart. The tab also lists **models that made calls
  with no price** (pre-filled with the first call's date so a back-dated price covers them).
  **"Look up official prices"** (`services/price_lookup.py`, `POST /admin/usage/prices/lookup`,
  `OfficialPrices.tsx`; added 2026-11-09 at the owner's request) reads each provider's OWN
  pricing page (`price_lookup.SOURCES`: Anthropic and Google serve Markdown, OpenAI and
  ElevenLabs HTML), one AI call per provider (feature `price_lookup`, analyser group
  `pricing`), and proposes input / output / cache / audio / character prices per model beside
  the price in force; nothing is saved until the operator ticks rows. Dated changes on the page
  ("$1.50 starting January 1, 2027") come back as **scheduled versions** and are saved as
  future rows. The price form has the same lookup for one model (*Fill from the official page*).
  A provider whose page the AI could not read says WHY, in the provider's own words
  (`price_lookup._why`, one line, 300 characters; `llm_anthropic._wrap` now reports Anthropic's
  own sentence with the HTTP status instead of `Error code: 400 - {...}`, on every screen).
  The lookup reads all the providers' pages with the deployment's text model, so one
  account-level refusal there fails every row of the table at once.
- **Cost by feature, source and run, for setting prices** (2026-12-23; `services/usage_cost.py`,
  `db/usage_origin.sql`, `/usage` screen *Cost by feature* = `app/usage/FeaturesTab.tsx`, routes
  `GET /admin/usage/{features,runs,calls.csv,features.csv}`, all superadmin). The owner wants the
  real cost per feature so prices can be set. **Cost by feature**: one row per analyser (open it
  for its features), biggest first, with share of the total, average cost per PRICED call, per
  recording (middle and the dearest 1 in 20, `percentile_cont`) and per audio minute (cost of the
  analysers that work on a recording over the minutes transcribed in the same period, workspace,
  source and run: the group/feature/model filters are left off the denominator). **Source**:
  every `llm_usage` row now has `origin` (`usage.ORIGINS`: app, api, operator, public, bot,
  bulk_now, bulk_economy, report_intake, report_rescore, background, unknown) and `run_id` (the
  bulk run, intake and rescore runs included). A request sets it from who made it
  (`auth.origin_of`, in `_remember`), a bulk item from the way its run ran (`bulk.run_origin`,
  `attribution.set_origin/set_run`), and an Economy batch answer written later by the worker
  takes the pair stored on the `llm_batch_requests` row (the poll's SELECT must list both
  columns). Old rows were guessed by the migration from their actor and bulk item; what cannot
  be told is `unknown`, never NULL. Both are filters on every `/admin/usage` report; the runs
  list costs each run and picking one narrows the page. **Missing prices**: a banner names how
  many calls and which models have none and says every figure is a floor; prices stay typed by
  hand in *Prices & markup*. **CSV** (`calls.csv`: the filtered call log, newest first, at most
  200,000 rows, never the caller's address; `features.csv`): UTF-8 with a byte-order mark, and
  a text that starts with `= + - @` is prefixed with `'` so a file name cannot run as a formula.
  Not built (owner: not now): a suggested selling price at a margin.
- **Visitors: what an address may cost, and who spent what from where** (2026-12-10;
  `services/visitors.py`, `routers/visitors_admin.py` at `/admin/anonymous/{visitors,ip-rules}`,
  `db/visitors.sql`, console `app/console/VisitorsPanel.tsx` in the *Anonymous limits* tab,
  `UsersTab.tsx`; superadmin only). Every request-driven AI usage row carries the caller's
  address (`llm_usage.client_ip`, set by `resolve_principal` through `attribution.set_ip`, NULL
  for worker-driven calls), so spend adds up per anonymous visitor, per registered account and
  per address. **Anonymous limits** gained the converter's files a day (was a built-in 60) and
  three SPEND caps, all 0 = off until set: tokens and dollars per address per day
  (`max_tokens_per_day`, `max_usd_per_day`) and dollars for all visitors together
  (`max_usd_total_per_day`). **A rule for one address** (`anon_ip_rules`): blocked (403 at every
  anonymous door, and no sign-up from it), or its own values for the anonymous limits (an
  explicit 0 = no cap). The **Visitors** list is one row per address over today / 7 / 30 / 90
  days: first and last seen, AI calls, tokens, cost, today's cost, the day counters, the rule,
  and a link to that address's calls on `/usage`. **Registered accounts** keep `signup_ip`,
  `last_login_ip` and a sign-in history (`user_logins`: sign-up and every sign-in, with the
  browser; `GET /admin/users/{id}/logins`); the Users tab shows them with each account's
  tokens and cost for the period. **`/usage`** filters by address (`ip=`, also
  `/usage?tab=calls&ip=…`), lists a *By IP address* breakdown, and the call log has a *Who*
  column (actor + address).
  **Speech generation limits for visitors** (same day; `services/speech_limits.py`, checked in
  `routers/tts.py` before the daily clip is reserved): four more anonymous limits, all 0 = off,
  each also settable in an address rule: characters in one clip (`max_tts_chars`), the longest
  clip in seconds (`max_tts_seconds`), characters per address per day
  (`max_tts_chars_per_day`) and minutes of generated audio per address per day
  (`max_tts_minutes_per_day`). A refusal is JSON with a `code` (`tts_text_too_long` 400,
  `tts_clip_too_long` 400, `tts_daily_chars` 429, `tts_daily_audio` 429) and the numbers; the
  public form translates it and shows a live count under the text box ("68 / 333 characters ·
  1,000 left today") from `GET /limits` → `speech`. The console shows the rate in use
  (`GET /admin/anonymous/speech-rate`).
  **Per-request limit, both groups without a tenant** (2026-12-22, owner's decision): how many
  characters ONE speech request may have, each group its own number, both **100** by default and
  0 = off, no daily or monthly total. Visitors: `max_tts_chars` in *Anonymous limits* (its label is
  now "per request"); registered accounts: `app_settings 'registered'.max_tts_chars`, field in the
  console's *Users* tab, `speech_limits.registered_clip_chars` / `decide_account`, refusal code
  `tts_account_text_too_long` (400, no "sign in" wording), and `/limits` for the account carries
  `speech: {clip_chars, account: true}` so the account page counts while typing. Workspaces and the
  operator are not limited. A value the operator already saved (a stored 0) stays; only a missing
  key takes the new default.
  **Recording length for visitors** (same day, later; `services/upload_limits.py`): one more
  anonymous limit, `max_audio_minutes` (0 = off, also settable in an address rule), the longest
  recording one upload may be. It is asked at `/transcribe`, `/analyze`, `/sentiment` and
  `/recordings` BEFORE the day's unit is reserved. Refusals are JSON: `upload_too_long` (413,
  with `limit_minutes` and `seconds`) and `upload_length_unknown` (400). The converter is not
  limited by length (it pays no provider). The public page offers the upload panels only to
  signed-in accounts, so today this limit meets visitors who call the API directly; the page's
  hint and translated refusals (`stt.maxminutes`, `stt.err.upload_*`) appear only if a visitor
  is ever given those panels.
- **CRM analyser — fill the customer's CRM form from a call** (`services/crm_form.py` the
  definition and its rules, `crm_extract.py` the fill, `crm_store.py`, `crm_xlsx.py`,
  `crm_presets.py`, `routers/crm.py`, `db/crm.sql`; format reference **`docs/CRM_FORMS.md`**).
  A workspace defines any number of **CRM forms** (workspace tab *CRM forms*; one is primary):
  typed fields (text, number, money, percent, date/time, yes/no, phone, email, choice,
  multi-choice, template), a value **source** per field (`ai` | `derived` via another option's
  `implies` | `external` = the CRM fills it, never guessed | `fixed`), option **trees** with
  descriptions and signal keywords, **conditions** (`when`), **dependent dropdowns**
  (`filter_by`) and **text templates** rendered by code. Until a workspace saves a form it
  fills the **default** (`app_settings['default_crm_form']`, console tab *Default CRM form*,
  else `crm_presets.BUILTIN_DEFAULT`). Filling is ON DEMAND in *Analyse a call* → **CRM form**
  (`POST /recordings/{id}/crm`, one `analyses` unit, feature `crm_fill`); the result is a
  **draft** a person reviews and approves (`PATCH /crm/results/{id}`; the reviewer's values sit
  in `crm_results.final` beside the model's, never over them). Import/export as JSON or Excel
  with a preview + diff before anything is saved; the editor validates live through the same
  `normalize_definition` every save runs.

**All AI structured outputs use forced tool-use with `strict: true` schemas + array-normalization**
(`_as_str_list`) so the model can't return a shape that crashes the UI.

---

## 4. Key decisions + gotchas (a new session MUST know these)

- **🇬🇪 Georgian TTS.** `eleven_multilingual_v2` produces **English-accented fake Georgian**. The fix
  (in `routers/tts.py`): Georgian uses model **`eleven_v3`** + a **Georgian-capable voice**
  (id `3b8fXc91YHS1i2DYAlBQ`, "Laura"), and does **not** send a `language_code`. EN/RU use
  `eleven_multilingual_v2` with `language_code`. Don't "simplify" this back to one model.
- **🔌 SSH to the server requires the CQ VPN.** The server firewalls SSH (port 22) to the CQ VPN's
  egress IP. If the VPN is **off**, `ssh` to the server **times out** (port 80 still works, which is
  confusing). This cost hours of misdiagnosis. **Before any deploy/SSH: connect the CQ VPN and
  confirm your egress IP is the VPN IP.** Details in `docs/DEPLOYMENT.local.md`.
- **Embeddings are self-hosted BGE-M3, 1024-dim.** First container boot downloads the model
  (~2+ GB) — the `cq-embeddings` healthcheck has a long `start_period`; be patient on a cold start.
  The **pgvector column dim MUST equal `EMBEDDING_DIM`** — `services/migrate.py` reconciles this on
  startup and only auto-migrates the column if `kb_chunks` is empty; otherwise it warns and you must
  re-embed. Changing embedding model/dim ⇒ re-embed every KB.
- **Strict tool-use + array normalization everywhere** the model returns structured data. Preserve
  this pattern in any new AI feature. **Anthropic's strict mode refuses some JSON-Schema keywords
  with a 400 before the model runs** — `maxItems`, `minItems` other than 0/1, `minimum`/`maximum`,
  `minLength`/`maxLength` and the like — and the Anthropic adapter sends a schema as written. Put
  a bound in the description and enforce it in code. `tests/test_tool_schemas.py` checks every
  strict tool under `app/services`. (The copilot's `maxItems: 4` failed every operator draft from
  July to 2026-11-30, in ~0.4 s with 0 tokens; the reason was only in the api log.)
- **Tenant isolation via `client_id`.** Every tenant-scoped query filters by it. Malformed ids now
  return 400 (global `asyncpg.DataError` handler in `main.py`), not 500.
- **Idempotent SQL migrations run on api startup** (`migrate.py` applies `analyzer.sql`, `kb.sql`,
  `scoring.sql`, `partner.sql`, `chat.sql`, **`curation.sql`** (after `chat.sql` — same feature's
  second half), `kb_ops.sql`, `media.sql`, … in a **hardcoded** order — `analyzer.sql` first because
  it creates `app_settings`, read during startup; a new `db/*.sql` that is not added to that list
  never runs; **`pricing.sql` is the last entry** and must stay last — its costing function
takes the `llm_usage` row type). Only the api runs migrations — `cq-worker`
  waits for its tables instead. No Alembic yet; column changes must stay `ADD COLUMN IF NOT EXISTS`.
- **Server health sampler lives inside Docker.** psutil's CPU / load / memory numbers come from
  `/proc`, i.e. the **host** (all containers share the kernel), while the network counters are the
  **api container's own** interface and `api_*` is the api process alone — read the page with that
  in mind. `HEALTH_SAMPLER_ENABLED` (env, default true) starts the sampler + load flusher in the
  api lifespan; **tests set it false** (conftest) so nothing samples in the background. The
  **retention purge runs only in `cq-worker`** (`health_purge`, hourly) — an api-only deployment
  grows `system_metrics` / `tenant_load` forever. `requirements.txt` gained **`psutil`**, so the
  deploy that ships this must **rebuild the image** (`up -d --build`, which the webhook does).
- **Data safety:** all data lives in the `pgdata` (and `hf_cache`) Docker volumes. **Never
  `docker compose down -v`.** Rebuilds/redeploys don't touch volumes.
- **No stored audio outlives 90 days** (decided 2026-12-08; `media.MAX_DAYS`, `media.keep_days`).
  `media.deadline` never returns "keep forever"; the Storage setting is 1-90
  (`settings_store._retention_days`; a stored 0 or larger reads as 90), a workspace's
  `bulk_settings.audio_days` 7-90, and `db/media.sql` gives every older file `created_at + 90
  days` on each api start. Only the file goes (services/retention.py); transcripts and results
  stay. Do not bring back a "forever" option.
- **The players get audio a browser can play** (2026-12-09; `services/playable.py`). GPI's PBX
  records raw GSM 6.10 (`.gsm`, `audio/x-gsm`); speech-to-text reads it, no browser does, so the
  report's player sat at 0:00, greyed. `/reports/calls/{id}/audio` and `/recordings/{id}/audio`
  serve the stored file when browsers play its format (mp3/m4a/aac/ogg/opus/webm/flac, a WAV
  only with PCM/float inside — `wav49` / mu-law / A-law are converted), otherwise a 16 kHz mono
  32 kbit/s MP3 copy made by ffmpeg on the first request (~0.8 s for a 4-minute call on the
  server) and kept as `<file>.play.mp3` beside it. `media.delete` removes the copy with the
  original, so it obeys the 90-day rule; a failed conversion serves the original as before. The
  stored original is never changed — it is what transcription and voice tone read.
- **Server is Rocky Linux 8, SELinux enforcing.** Bind mounts need `:z` (set). systemd services
  can't read an `EnvironmentFile` under `/home` (home_t) — the webhook secret lives in `/etc`.
  `python3` is 3.9; use `python3.11`.
- **Models are configurable** via the admin panel / `.env` (Claude model, STT model, TTS voice).
  Don't hardcode a model id in new code — read from `settings_store`.
- **Every AI call goes through one of two seams, or it bypasses a tenant's configuration.**
  Text: `services/llm.py::call_tool / stream_text` (signatures unchanged since the single-provider
  days) → `services/providers/llm_<provider>.py`. Voice: `services/voice.py::transcribe /
  synthesize / list_voices / list_models` → `providers/{stt,tts}_<provider>.py`. Nothing else
  may import `anthropic`, `elevenlabs` or a provider module — that is how a workspace can be
  moved to Gemini or another voice provider with a dropdown instead of a deploy. New AI code
  keeps the house pattern (forced tool-use + strict schema); `providers/llm_base.py::
  translate_schema` renders the schema in each provider's dialect (OpenAI strict wants
  `additionalProperties:false` everywhere; Gemini takes an OpenAPI subset).
- **The resolution chain** (`ai_resolve.resolve(client_id, capability)`) is legacy admin
  settings ← default connection ← assigned connection ← the tenant's own key, each layer
  overriding only what it sets. A layer that CHANGES the provider drops the inherited model,
  key and base URL (an OpenAI assignment over an Anthropic default is never handed the
  Anthropic key). `source` is honest (`byo` with `byo=False` when the tenant set only a model).
  It never raises for a lookup failure — a chain that ends keyless resolves with `api_key=''`
  and the adapter says so in words.
- **Secrets.** Stored values are `enc:v1:<fernet>`; `secrets.seal()` on every write,
  `open()` only inside the resolver; no API response ever carries a key (tests grep the bodies).
  Without `SECRETS_KEY` the API still boots in a **plaintext** mode (`/health.secrets`, console
  banner) and seals everything on the first boot after the key is set. **Losing the key makes
  every stored provider key unreadable — back it up.**
- **Gemini speech-to-text speaks TWO Google APIs, chosen by the model id** — do not collapse
  them (`providers/stt_gemini.py`). An id containing *transcribe* (`gemini-3.5-transcribe`,
  the adapter's default) is a dedicated ASR model on the **Interactions API**
  (`POST /v1beta/interactions`, `generation_config.transcription_config`): native speaker
  diarization, word timestamps, BCP-47 hints (our `ka` → `ka-GE`), `store:false`. Any other id
  is a chat model on `generateContent` with a transcript schema — segment-level timings,
  speakers by ear. `-live` is WebSocket-only and is refused before any request.
  **Google rejects `custom_vocabulary` combined with diarization or word timestamps**, so on
  this model key terms and timings are mutually exclusive and **timings always win**: key terms
  are never sent, and the result `detail` (plus the workspace's key-terms hint) says why. Do not
  "restore" them — three features are built on word timings and none of them fails loudly:
  the player timeline, per-speaker scoring/attribution, and **Voice tone**, whose per-segment
  prosody needs a start and an end per turn and otherwise reports `no_timestamps`, i.e. a
  recording that silently goes quiet. A recording that genuinely needs key terms belongs on
  ElevenLabs Scribe.
  **Stand-in model (since 2026-10-07):** Google started answering every Transcribe request with
  400 "Thinking is not enabled for this model" (a Google-side fault — the bare documented request
  fails too, and we send no thinking setting). On exactly that refusal the adapter transcribes the
  recording on a chat model with the same key (`FALLBACK_CHAT_MODEL` `gemini-3.8-flash`, or the
  connection's `settings.fallback_model`), says so in `detail`, and bills `/usage` to the model
  that ran (adapters may return `model`; `voice.transcribe` records it). Every request tries the
  Transcribe model first, so recovery needs no deploy. **Test connection never falls back** — it
  is how an operator sees whether Google has fixed it.
- **Each speech-to-text provider declares the audio it can read** (`services/audio.py::
  for_provider`, constants in each `providers/stt_*.py`). The workspace `audio_format` setting was
  built for ElevenLabs Scribe, which reads nearly any container; Google's Interactions API takes an
  enum of MIME types and OpenAI a fixed list. When the chosen format (`original` especially, or a
  conversion that fell back to the upload) leaves the audio in a container the provider does not
  list, the upload is converted to the adapter's `FALLBACK_FORMAT` (`flac_16k`) first. A new STT
  adapter declares `ACCEPTED_AUDIO` (or None for "anything") and a fallback. Provider error bodies
  are read with `voice_base.json_object()`, never `resp.json().get(...)`: Google sometimes wraps an
  error in a one-element array, and the AttributeError that caused replaced the real message
  ("Transcription failed: 'list' object has no attribute 'get'"). The 402/429 messages carry the
  provider's own sentence too: Google answers **402** when the *prepay* balance of the billing
  account behind the key is empty (prepay is the default for AI Studio accounts since 2026-03-23,
  and every key on that billing account stops at once) and 429 for a named per-minute/per-day/spend
  cap — our wording alone cannot say which account or which limit.
- **Money on `/usage` — rules that must not regress** (`db/pricing.sql`, `services/pricing.py`).
  The costing rule lives ONCE, in SQL `usage_price(llm_usage)`: exact model beats `*`, a named
  kind beats "any kind", then the newest version with `effective_from <= created_at`. A call
  with **no price for what it consumed is `cost_usd` NULL, never 0** — it shows as "no price",
  is counted in `unpriced_calls`, and the totals say they are a floor; that includes a price row
  that bills none of the call's units (an audio-only transcription against a tokens-only row).
  Calls on a workspace's **own key** (`byo`) and the **local** voice-tone model cost 0. Cost is
  **stored, not computed on read**: a trigger costs each call as it is inserted (or when a
  column it depends on changes), and each price/markup write re-costs only the calls it can
  reach (that provider's calls / that workspace's, from the earliest date involved; writing
  only rows whose answer changed) in the same transaction. Costing on read — the first
  version, a view — made the overview 44 s at 200k calls; stored, 3 s (the token baseline).
  Editing a price row in place re-prices what it covered (that is a correction); a price change
  from now on is a NEW row dated today. Provider prices are entered by the operator — **never
  hardcode a list price** in code.
  **A call is charged ONE way:** by its tokens when it reported tokens and the row prices
  tokens, otherwise by audio length and characters. Gemini Transcribe and OpenAI transcribe
  list both a token price and a per-minute one that ESTIMATES it; adding both would bill a
  transcription twice.
  **The official-price lookup never trusts the model, and never asks it twice for the same
  answer** (`services/price_lookup.py`). Prices come ONLY from each provider's own pricing
  page (`SOURCES`), fetched and flattened to text; the AI reads it and cites the LINE NUMBERS
  each price is on (the page is shown as `[12] text` — it never copies text, because a
  misquoted row used to make a correct price "could not verify"), and code reads those lines,
  checks the number is in them, and converts the unit (per minute → per hour, per token → per
  1M). A model is read once for EVERYTHING its page row says (text tokens, audio tokens,
  `audio_total` / `audio_input` / `audio_output` per length, characters), kind-independent;
  `columns_for(kind, …)` then decides in code which reading fills which column (a speech model
  takes the audio-token input price and the all-in per-hour price, a text model the text
  prices) — so a chat model used as a stand-in transcriber is found, and the choice cannot
  differ between runs. Each page is read `READINGS` = 2 times and a price is proposed only if
  every reading found it with the same number (`consolidate`); the rest come back as `unstable`
  with each reading's value. A page that is byte-for-byte unchanged is answered from an
  in-process cache for 6 h (`fresh: true` = the *Read again* button; bump `PROMPT_VERSION` when
  the prompt or schema changes), so two presses a minute apart show the same numbers. Redirects
  are followed only within the providers' hosts. The page is untrusted input — schema-bound
  answer, cited-line check, two agreeing readings, human approval. Verified 2026-11-09/10
  against the live pages with hand-cited lines (no provider key locally); the first real
  presses on production (2026-11-10) showed three faults — an ambiguous audio rule picked a
  different per-minute figure each time, a chat model used for transcription was looked up as
  speech-only, and misquoted rows were rejected — which this design fixes.
- **Visitor rules that must not regress** (`limits._anon_guard`, `services/visitors.py`).
  The spend caps READ `llm_usage` (tokens, and `cost_usd` at the price list's cost), they do
  not count requests, and a usage row is written after its call returns: a cap stops the NEXT
  request, never the one in flight. A call with no price adds tokens and $0, so a dollar cap
  only works for models that have a price row. The day is UTC. The guard runs in `reserve`,
  `check` AND `require_feature` (score / tone / summarise spend tokens without a unit of their
  own). A rule's limits replace the tier's key by key, but `max_usd_total_per_day` is never
  taken from a rule: it is everyone's ceiling. A rule is for ONE valid address, stored in its
  shortest spelling (`visitors.norm_ip`), and one that neither blocks nor sets a limit is
  refused. **Addresses are personal data and are erased after 90 days**
  (`visitors.IP_KEEP_DAYS`, owner's decision; `visitors.purge_ips` in the worker's
  `retention_purge`): from usage rows, recordings, TTS requests, converter batches
  (`convert_batches.anon_key`) and accounts (set NULL), and
  the sign-in history, the per-address day counters (`anon_usage`) and sign-up counters (rows
  deleted). Tokens and cost stay. An operator's rule is not a visitor's trace and is kept until
  removed. `visitors.sql` is applied BEFORE `pricing.sql`, and the worker waits for
  `anon_ip_rules` and `llm_usage.client_ip` before its first duty.
- **Speech limits for visitors — rules that must not regress** (`services/speech_limits.py`).
  A clip's length exists only after the provider has been paid for it, so the per-clip seconds
  limit is checked against an ESTIMATE: characters / characters-per-second, one deployment-wide
  rate (1,000 characters a minute until 20 clips of the last 30 days have a measured length,
  then measured, clamped 6-30, cached 10 min). One rate for every language on purpose: the
  page shows the visitor the same character count the server enforces. The day's minutes add
  the MEASURED length of each generated clip (`tts_requests.audio_seconds`, read from the MP3's
  frames by `mp3_seconds`, pure Python, no ffmpeg; a clip whose length could not be read counts
  at the estimate) and estimate only the clip being asked for. The length is NOT written to
  the usage row's `audio_seconds`: that column prices speech-to-text by the hour and would
  bill a synthesis twice. The check runs BEFORE `limits.reserve`, so a refused text costs no
  daily clip and no provider call. It applies to identified anonymous visitors only (accounts,
  workspaces and the operator are not limited by it). The rule itself is one pure function,
  `decide`; the route and the `/limits` snapshot both go through `clip_chars_limit`, the
  console's hint mirrors it (`logic.ts::clipCharsLimit`) and receives the rate UNROUNDED (a
  rounded 16.7 promised 334 characters where the server allows 333).
- **Requests sent together by one anonymous address** (`services/anon_gate.py`,
  `limits.reserve`; from an independent review of the first version, 2026-12-10). The anonymous
  day counter is ONE statement (`INSERT ... ON CONFLICT DO UPDATE ... WHERE $3 = 0 OR col < $3
  RETURNING`; no row back is the 429, 0 = no limit and still counted, the day is the UTC
  date), never read-then-write: twenty parallel requests used to pass a limit of three. Every
  anonymous door that pays a provider (`/tts`, `/transcribe`, `/analyze`, `/sentiment`,
  `/recordings`; the streaming upload hands its turn to the stream with `keep`) runs one
  request at a time per address and unlocks only after `llm.usage_settled()` (at most 5 s), so
  a second request waits and then reads the first one's spend. The gate is in-process (ONE
  uvicorn worker, like the Briano lock), signed-in callers never take it, and different
  addresses run side by side, so `max_usd_total_per_day` can still overshoot by one request per
  address in flight. The handlers wrap their bodies in `async with anon_gate.turn(principal)`
  instead of a `yield` dependency: `fastapi` is unpinned and its exit timing differs by version.
- **Upload length for visitors, rules that must not regress** (`services/upload_limits.py`).
  The length is MEASURED: ffmpeg walks the packets (`-c copy -f null`, decoding only if that
  fails), because the header is wrong for a browser's WebM, a cut MP3 and a VBR MP3. One second
  of grace (an encoder pads the last frame), one 20 s clock, two measurements at once per
  process. While the limit is on, a file whose length cannot be read is REFUSED
  (`upload_length_unknown`): letting it through would make an unreadable container the way
  around the limit. Nothing is measured for a caller who is refused anyway, and a file over
  `max_audio_mb` is left to the existing 413. The rule itself is one pure function, `decide`.
  Whole minutes only. Accounts, workspaces and the operator are not limited by it.
- **NOC rules that must not regress** (`services/noc.py`, `worker.py::_heartbeat`). The worker
  writes `worker_heartbeat` after every duty iteration — successes at most every 30 s (the 5 s
  `apply_accepted_proposals` tick would otherwise write constantly), failures always — and never
  raises; the NOC calls a duty **gone** when `last_run_at` is older than max(3 × interval, 120 s)
  and **failing** when `last_error_at` is newer than `last_ok_at`, and an EMPTY table is itself red
  (the worker is down, not "unknown"). Packet loss is `drops / packets` summed over the window from
  `system_metrics.net_{pkts,errs,drops}_s` — never an average of per-sample ratios. Provider
  statistics skip `feature = 'probe'` (an operator pressing *Test connection* with a bad key must
  not turn the board red) and the `local` voice-tone provider (no network path to measure).
- **Usage units and attribution (`/usage`).** Providers bill in different units and the page
  never adds them together: ElevenLabs Scribe reports **no tokens**, so a transcription row
  carries `audio_seconds`; Gemini and OpenAI speech-to-text carry tokens when the response has
  them; text-to-speech carries `characters`; voice tone is provider `local`, zero tokens.
  Attribution rules that must not regress: `analysis.run_pipeline` sets the job itself (the
  partner batch runs N pipelines in one request context, which used to bill every run to the
  last row); a summary of ONE recording carries that `job_id` and its `summary_id`, a summary of
  several only the `summary_id` (minted before the model call); chat calls pass
  `conversation_id` / `turn_id` / `suggest_ref` explicitly through `llm.call_tool` /
  `stream_text`; an abandoned stream still writes a failed row with the usage that arrived.
  Every join from usage to a tenant table also matches `client_id`. Voice rows count toward the
  health page's "AI calls" too.
- **An unscored rubric dimension is dropped from the weighting, not scored zero**
  (`scoring.build_result`). The system dimensions are absent often and through nobody's fault
  — no KB, no checkable claim in the call, no tone pass, a pasted transcript with no audio —
  and leaving their weight in the denominator silently deducted points for a measurement that
  was never taken (a workspace giving fact-check 30% would have capped every uncheckable call
  at 70). The scorecard records `scored_weight` and `unscored` so a renormalised total stays
  auditable: 82 out of the whole rubric and 82 out of the two thirds that could be measured are
  different claims about an agent. `apply_manual_scores` renormalises the same way and
  **refuses to let a reviewer edit a system dimension** — disagreeing with the knowledge base
  is a reason to fix the knowledge base.
- **Adapters verified against the live APIs, and adapters not.** Verified: Anthropic and
  ElevenLabs (the deployment has always run on them) and, since 2026-09-10, **Gemini
  speech-to-text** — a real `gemini-3.5-transcribe` connection passes *Test connection* on the
  server. Still unverified because this repo holds no key: **Gemini text**, **OpenAI text and
  voice**. Their request/response shapes are pinned with `httpx.MockTransport` only; the
  console's *Test connection* is the live verification, and a failure now shows the provider's
  own sentence in the row and the toast rather than a bare "Failed". Known first-use
  watch-item: OpenAI reasoning models spend `max_completion_tokens` on hidden reasoning, so a
  4096-token budget can come back truncated — pick a larger budget or a non-reasoning model.
- **The legacy Integrations key/model fields are gone from the console.** On the first boot
  with an empty registry, `ai_registry.seed_from_legacy()` turns the admin-panel keys into
  default connections once; a keyless deployment stays on the legacy path with an empty
  registry (that is the local dev state — the local `.env` has no provider keys at all).
- **The public bot reads only `kb_documents.visibility='public'`** (the 🤖 *share with the bot*
  toggle in the KB tab; default `internal`). A tenant with nothing shared cannot switch autopilot on
  (409) — by design, so an internal pricing floor is never quoted to a customer by accident. Two
  independent off switches: the tenant's `autopilot_enabled` and the superadmin kill switch
  (`app_settings.autopilot_kill`, 5 s cache).
- **Bot 429s carry a machine-readable `code`** the chat side branches on: `rate_limited_tenant`
  (the tenant's `answer_tenant_per_minute` cap) and `rate_limited_enduser` (the end user's
  `answer_enduser_per_hour` cap), beside the existing `llm_busy`. Swift Chat pauses the *bot* for
  the tenant on `rate_limited_tenant` and on `409 autopilot_not_enabled` (copilot mirrors keep
  flowing), hands off **only that conversation** on `rate_limited_enduser`, and opens its circuit
  only on 401/403/503/5xx/timeouts — so never collapse these into one generic 429, and keep the
  kill switch answering `503 autopilot_disabled`. Until the codes ship it string-matches
  "per minute" in the 429 message, so do not reword that message either.
- **Chat config resolution** = code defaults ← superadmin default blob
  (`app_settings.default_chat_config`) ← the tenant's active `chat_configs` row; `is_default` in
  the response tells the UI which layer it is looking at. Keep the default free of raw SQL in
  `chat_store.py` — `tests/test_chat_store_sql.py` fails any statement there without `client_id`.
- **The public bot's scope decisions (`chat.run_answer`, 2026-09-14) — do not undo these:**
  - **Never decide "grounded enough to answer" from the fused `top_score` alone.** The follow-up
    window prepends the bot's last line, which names the company, so an unrelated question fuses
    to a good score (the pilot's "list the planets"). `direct_match` uses the customer's OWN score
    (`retrieval.query_top_scores[0]`) ≥ max(`min_score`, `direct_min_score` 0.5). Most stored
    configs carry `min_score: 0.35`, which equals retrieval's floor and therefore filters nothing.
  - **Zero-token exits are only:** kill switch, autopilot off, nothing published (`kb_present`
    false/null), and the off-topic cut-off. Every other refusal spends ONE `triage` call (forced
    tool-use, `chat_prompts.TRIAGE_TOOL`) and never the answer model. `answer_policy` is
    `kb_only` | `general` | `open`: `general` changes only the `related` row; `open` also turns
    the `off_topic` redirect into a short general answer — the same triage call's reply, still
    counted, so the warning and the cut-off (still a zero-token exit) are what cap it. An `open`
    off-topic answer that is empty or trips `detect_commitment(text)` (no passages) is swapped
    for the built-in redirect (`answered: false`), logged, and **never** hands off — off_topic
    hands off under no policy. The legacy `allow_general_knowledge: true` reads as `general`,
    never `open`.
  - **The off-topic count lives in `chat_conversations.metadata.off_topic_count`**, read in the
    router's `_build_context` and written by `_record_off_topic` beside `_persist` (the engine
    still owns no persistence). It is a per-conversation total; the cut-off never hands off and
    never blocks a message that matches the documents directly.
  - **A commitment a given passage states does not hand off** (`detect_commitment(text,
    passages)`: numbers + a same-kind unit near them, or the matched words); `assurance` always
    does; `settings.handoff_on_kb_commitments: true` restores "every commitment to a human".
    General/chitchat replies are checked with no passages, so any figure in them hands off.
  - **Business clock:** `chat_hours.clock_text` goes into the USER block of every autopilot call
    (the system prompt must stay cacheable). `settings.timezone` defaults to `Asia/Tbilisi`;
    `tzdata` is in `requirements.txt` so zoneinfo never depends on the image's OS package.
  - **Customer copy:** built-in wording is in `services/chat_copy.py` (refusal, handoff notice,
    safety notice with `{number}` = `settings.emergency_number` default 112, off-topic redirect /
    warning / cut-off). Escalations send the handoff or safety notice, not the refusal copy.
    `GET /v1/chat/config` carries `handoff_notice`, which Swift Chat sends on its own failure
    handoffs; config reads carry `builtin_copy` for the console placeholders.
  - **The bot has its own model** (`config.chat_llm_model`, default `claude-haiku-4-5`; the
    Default bot tab's `settings.chat_model` overrides it). Every chat-engine call passes it as
    `model_override`, and `llm._with_model` swaps it in AFTER resolution, keeping the
    connection and key, only on our own Anthropic connection: a workspace on its own
    subscription (`source == "byo"`) or another provider keeps its model. Passing a model into
    `_resolve` would do nothing — it is the bottom of the chain, under the default connection.
    **Per workspace:** the operator sets it in that workspace's BOT tab (shown only under
    `X-Act-As-Tenant`); `routers/chat_config.py` makes a customer's save neither set nor clear
    it. Empty means "inherit" at every layer and is stored as an absent key (never `""`, which
    would shadow the layer below); config reads carry `chat_model_inherited` so the tab can
    tell a workspace's own value from the merged one.
  - **The language is the customer's, decided per turn (2026-11-20).** The chat widget's `locale`
    is a hint (often its UI language). `chat_prompts.decide_locale`: the triage call's own
    `language` field (`ka|ru|en|other`, first in `TRIAGE_TOOL`; it alone can read Georgian typed
    in Latin letters) > the script of the customer's message (Georgian / Cyrillic letters, no
    model call, so the zero-token exits are right too) > the hint. `run_answer` carries the result
    in `ctx.locale`, so every built-in line (refusal, redirect, warning, cut-off, disclosure) and
    the `locale` echoed in the Turn follow it. Both system prompts ask for "the language the
    customer's latest message is written in" — never "the conversation locale is X" — with the
    tenant's first language as the tie-break (not the turn's locale: that would split the cached
    system prompt per language) and a short static Georgian style block. Copy boxes are looked up
    **per language** (`chat_copy.pick`, `refusal_text`, `disclosure_text`): empty means the
    built-in text IN THAT LANGUAGE, never the tenant's text for another one — the Default bot's
    English-only disclosure used to be read to every Georgian customer. `disclosure[lang] = ""`
    still means suppressed, for that language only. The console shows the built-in disclosure as
    a placeholder (`builtin_copy.disclosure`). A shared `_CLARIFY` sentence (public-bot answer rules
    and triage rules, not the copilot's) tells the model to read a typo'd message for its likely
    meaning and, only if two readings stay plausible, ask ONE clarifying question (triage: kind
    `chitchat`) instead of answering another question — "რემდანი ტონაა შავი ზღვა?" was answered
    as the sea's temperature. Latency/limit: a Latin-script message on a
    zero-token exit (cut-off, escalation keyword) has only the hint to go on.
  - **Envelope:** `turn.scope` (policy, source, kind, answered, off_topic); `state` is `ready`
    when grounded OR `scope.answered`. New handoff reasons `risky`, `related_not_in_kb`; new
    grounding reason `weak_match`; `ungrounded_answer` is no longer produced.

---

## 5. Deployment

- **Where:** a single Linux server (Rocky 8), Docker Compose project `cqv3`, at
  `/home/cqdeploy/cq-v3-ai`, running as the `cqdeploy` user. **Live on HTTPS at
  https://ai.communiq.ge** — Let's Encrypt, terminated by the `cq-web` nginx
  (`deploy/tls-ssl.conf`, copied into place at container start only when certs exist, so a
  fresh clone still boots on HTTP). Port 80 redirects to 443 for that host and keeps
  serving the ACME challenge. **There are TWO nginx server blocks** — `deploy/nginx.conf`
  (80) and `deploy/tls-ssl.conf` (443) — and a routing or header change made in only one
  of them is not deployed.
- **The server dir is a git checkout tracking `origin/main`.** Deploys are `git pull --ff-only` +
  `docker compose -p cqv3 up -d --build`. The server `.env` is **untracked and preserved** across
  deploys; volumes are never touched. Idempotent migrations apply on api startup.
- **Push-to-deploy webhook** (`deploy/webhook.py` + `deploy/cq-webhook.service`, runs as `cqdeploy`):
  a stdlib HTTP receiver validates the GitHub **HMAC-SHA256** signature, and on push to `main` runs
  `deploy/deploy.sh` (the pull+rebuild above), logging to `deploy/webhook.log`. It's exposed via an
  nginx `location = /gh-webhook` → host `:9000` (over the existing port 80, **no extra firewall
  port**; `web` has `extra_hosts: host-gateway`). The server-side receiver is installed and tested.
  - **✅ REGISTERED in GitHub** (hook id `651713539` → `http://217.147.236.219/gh-webhook`, push
    event, json, insecure_ssl). The old dead hook (`ai.communiq.ge/deploy`) was removed. **Every push
    to `main` now auto-deploys — no VPN/SSH needed.** (The VPN is only needed for manual SSH access.)
- **Manual/non-destructive deploy flow (fallback), VPN + guard:** connect CQ VPN → confirm no
  concurrent deploy → `git pull --ff-only` → `docker compose -p cqv3 up -d --build` → verify over the
  public IP. Full runbook (server IP, user, key path, VPN name) is in **`docs/DEPLOYMENT.local.md`**.

---

## 6. Where we stopped (exact state)

- **2026-09-08 — multi-provider AI.** Connection registry + per-workspace assignment + tenant
  BYO keys, encrypted at rest; Anthropic/OpenAI/Gemini text adapters and ElevenLabs/OpenAI
  voice adapters behind two seams; all 15 voice call sites migrated. **Pending on the server:**
  set `SECRETS_KEY` in the server `.env` (see `.env.example`) so keys get sealed (`/api/health`
  still reports `secrets: plaintext`); press *Test connection* on any OpenAI connection before
  assigning it to a workspace — Gemini speech-to-text has since been verified (below).
- **2026-09-08 — chat bot launched in the UI.** Tenant BOT tab live (was behind a "coming soon"
  flag), superadmin-editable default bot config, one chat-service credential with a grant per
  tenant + a console to manage them, integration contract + chat-side prompt written.
  **Done 2026-09-08 (chat side):** Swift Chat integrated — `swiftchat-server` `ca1a3aa`,
  `swiftchat-suite` `47f2539`.
- **2026-09-09 — server health page.** Console tab *Server health*: host + api + DB samples every
  `sample_interval_s` into `system_metrics`, every request metered per principal/tenant into
  `tenant_load` (minute buckets), ranged charts + per-tenant load table + settings, retention
  purge in the worker. Lands with a `psutil` image rebuild; nothing to configure on the server.
- **2026-09-09 — the CQ key moved into Swift Chat's database.** `PlatformSettings` holds the
  `cqi_` key encrypted (AES-256-GCM) with a public key-id for display; the Swift Chat superadmin
  dashboard's *CQ AI connection* card edits and tests it; the `CQ_API_KEY` env var is only a
  one-time bootstrap import on server start (see checklist step 10).
- **2026-09-09 — integration audit + fix pass (both products, in flight).** CQ: the 429 `code`s
  above, the contract docs (`docs/CHAT_INTEGRATION.md`, `docs/CHAT_SIDE_PROMPT.md`) re-aligned
  with the code. Swift Chat: `aiState` gains `copilot`, bot sessions leave the human queue until
  handoff, `handOff` is the single re-entry into the queue, customer events `session:ai-state` /
  `session:request-human`, `[n]` markers stripped, per-contact ingest queue, `facebook` channel
  renamed `messenger`. **Pending (operational) — the pilot go-live checklist, in order:**
  1. Deploy the Swift Chat fixes together (push = auto-deploy; confirm `git log origin/main` on
     both repos) — until then a widget bot session shows a spinner with a disabled input.
  2. CQ server `.env` (VPN for SSH): set `SECRETS_KEY`, `docker compose -p cqv3 up -d`, then
     `GET /api/health` must report secrets sealed.
  3. Console → *AI providers*: a default `llm` connection exists and *Test connection* passes
     (otherwise every `/answer` degrades to refusal + handoff with an `llm_error` frame).
  4. Console → *Default bot*: greeting **and** refusal copy in en/ka/ru (code defaults are
     empty), disclosure mode, `answer_tenant_per_minute` / `answer_enduser_per_hour` (60/60).
  5. Console → *Tenants*: copy the pilot tenant's `client_id` uuid in **lower case** (Swift Chat
     rejects slugs).
  6. Pilot workspace → KB tab: share at least one document with the bot (`visibility=public`).
  7. Pilot workspace → BOT tab: languages, refusal copy per language, escalation keywords, answer
     policy, "about the business", time zone + opening hours, off-topic thresholds, tick
     Autopilot, Save (a 409 means no public document yet).
  8. Console → *Bot control* → *Chat connections* → New: **all four scopes** (`chat:turn`,
     `chat:suggest`, `chat:answer`, `chat:sync` — the GDPR purge needs `chat:sync`), tick the
     pilot workspace, copy the one-time `cqi_<key_id>.<secret>`. Later tenants get a **grant**
     on the same row (`POST /admin/integrations/{id}/grants`), never a new key.
  9. Console → *Bot control*: global pill *running*, pilot row autopilot ● and not Stopped.
  10. Swift Chat SuperAdmin dashboard → *CQ AI connection*: paste the `cqi_` key (stored
      encrypted in `PlatformSettings`; the `CQ_API_KEY` env var is only a one-time bootstrap
      import), base URL `https://ai.communiq.ge/api` → Test connection. Admin dashboard → *AI
      Assistant (CQ)*: paste the `client_id` → Save → Test connection (health ok +
      `autopilot_enabled: true`) → switch on *Let the bot answer first*.
  11. Probe from the widget: grounded question → bot answer with the disclosure line; "what day
      is it?" → the date, no handoff; an unrelated question → one-line redirect, no handoff (a
      warning on the 3rd, the cut-off copy from the 5th); a business question the documents do
      not cover → refusal + handoff, session in the operator queue with the summary in the
      copilot panel; "I want a human" → handoff notice + handoff; an operator reply after
      handoff → a copilot draft in ~1 s.
  12. Kill-switch drill: *Stop* on the pilot row → next customer message gets `503
      autopilot_disabled`, `[cq] circuit opened` in the Swift Chat log, refusal copy sent, new
      conversations go straight to humans; *Resume* → the half-open `GET /config` probe closes
      the circuit within 45 s. Separately flip the tenant's Autopilot toggle → expect `409
      autopilot_not_enabled` (bot paused, no circuit open).
  13. Confirm metering (`llm_usage.feature` in `autopilot | triage | copilot | handoff`) for the pilot
      tenant, and run Swift Chat's `scripts/validate-cq.ts` locally and record the real pass count.
- **2026-09-10 — Gemini speech-to-text, live and verified.** Google's dedicated ASR model
  `gemini-3.5-transcribe` (GA 2026-08-26) lives on the **Interactions API**, not
  `generateContent`, so the first adapter's connection failed its test; the console showed only
  "Failed" because the reason sat behind the ⓘ. Both are fixed (§4): the adapter routes by model
  id and a failed test now prints the provider's own sentence. **An operator added a real Google
  key and *Test connection* passed** — the first live verification of a non-founding provider.
  Not done: Gemini **text-to-speech** (Google has a TTS model; no adapter yet), and no Georgian
  call has been transcribed through it end to end, so diarization quality, word timings and the
  *36 თვემდე / 36 წლამდე* class of error are still unmeasured against Scribe.
- **2026-09-10 — the rubric stops re-judging what the product measures.** "Correctness of
  information" and "Courtesy & empathy" left the default rubric and came back as system
  dimensions fed by the fact-check and the tone analyser (§3, §4). The pipeline runs a
  text-only tone pass when the rubric asks for it; the on-demand re-score reads the stored
  `kb_check`/`semantic` rather than recomputing them, so one unit still buys one model call.
  The editor shows a measured row as measured: weight editable, name read-only, no delete.
  **Not done:** the raw-text scoring playgrounds (`/scoring/score-text`, the admin one) have no
  job row, so both system dimensions are always "—" there; and no Georgian call has yet been
  scored end to end with the new default, so the weights (30 fact-check / 15 courtesy) are a
  starting point, not a tuned one.
- **2026-09-10 — the voice-tone probe stopped lying.** The console reported a checkpoint that
  failed to load as "loads on first use". `services/sentiment.py::status()` is now the one
  answer (`disabled | unreachable | model_error | warming | ok`), the console shows
  `model_error` as an error, `/api/health` carries the state word, and the new Sentiment tab
  shows it to the workspace with who can fix it. Production currently reports **ok**, so a
  recording with no voice tone is failing downstream of the model — most often
  `no_timestamps`, i.e. a transcript with no per-turn timings.
- **2026-09-14 — the bot learns what is and is not its business.** From the first real pilot
  conversation (Swift Chat widget, an ISP knowledge base): the bot refused "what day is today?",
  spent a full answer on "list the planets" (follow-up window + a 0.35 `min_score`), and handed
  the customer to a human because it quoted the tenant's own "within 3 business days". Fixed
  together (§3, §4): own-score direct match, the triage call, `answer_policy`, business clock,
  per-conversation off-topic warning + cut-off, KB-backed commitments, symbol-first prices,
  escalation notices, `handoff_notice` for Swift Chat (whose failure handoffs are no longer
  silent). BOT tab + Default bot tab carry the new settings. **Deploy needs the image rebuild**
  (`tzdata`), which the webhook does. **Not done:** the thresholds (0.5 direct, 3/5 off-topic)
  are starting points, not measured; no Georgian conversation has been run through triage yet;
  a hospital-specific medical rule set is being decided separately.
- **2026-09-16 — a third answer policy, `open` ("Answer any question").** The owner switched a
  workspace to `general`, asked "how many planets are there?" and got the redirect — `general`
  only ever widened the `related` row, and what had been asked for was world knowledge with an
  off-topic limit. Under `open` an unrelated question gets a short general answer from the triage
  call and still counts toward the warning and the cut-off; `kb_only` and `general` are
  unchanged (§3, §4; contract `docs/CHAT_INTEGRATION.md` §5.2/§6, note in ADR-001's 2026-09-14
  addendum). **Not done:** no thresholds tuned for `open`, where the cut-off is now the spend cap.
- **2026-09-16 — AI usage down to the call.** The owner asked whether the chat bot's usage
  was tracked (it was, per workspace only) and for usage per recording per analyser and per
  chat question. Speech was never metered at all; now every transcription, synthesis and
  voice-tone run is a usage row beside the text-model calls, chat calls name their
  conversation and message, summaries name their row, and `/usage` became a four-tab report
  with filters and sorting (§3, §4). **Not done:** the Gemini Interactions API's usage block is
  read defensively (its field names are unconfirmed, so a Gemini transcription may show audio
  length but no tokens until checked against a real response); rows written before this change
  have no conversation, summary or speech data, so older periods look lighter than they were.
- **2026-11-19 — the bot gets its own, fast model.** The owner reported very slow bot replies.
  One customer message cost up to three model calls in a row (triage, answer, handover summary)
  on the deployment's call-analysis model (Opus), and Swift Chat waits for the whole answer.
  The bot now runs on `claude-haiku-4-5` by default (§4). **Not done:** Swift Chat still waits
  for the complete answer (no streaming to the customer); Haiku 5.5 is not the default because
  it thinks by default, which adds delay and generally cannot combine with the forced tool call,
  and the Anthropic adapter sends no thinking setting yet.
- **2026-11-20 — a NOC page.** The owner asked for one screen for everything worth monitoring.
  The Health tab already had host CPU/memory/disk/throughput and per-tenant load; what was
  missing was packet loss, the state of each AI provider connection, the dependencies, and whether
  the worker is alive at all. Built as §3/§4 describe: `/noc`, nav link for the superadmin,
  `services/noc.py`, the packet columns on `system_metrics`, the `worker_heartbeat` table, the
  in-api provider probe. `HealthTab` now shares `lib/usePoll.ts`. **Not done:** no alerting (the
  page is a board somebody has to look at — email/Telegram on a red check is the obvious next
  step), no persisted probe history, thresholds are constants, and `NOC_TLS_HOSTS` must be set in
  the server `.env` (e.g. `ai.communiq.ge`) before the certificate tile appears. Unverified in a
  browser: the page was type-checked, built and its API exercised by tests, not looked at.
  Four unrelated backend tests (`test_audio_convert` line-break message, three `test_llm_providers`
  stream-usage model names) already failed on `main` before this change.
- **2026-11-20 (later) — the NOC went live and keeps a month.** The owner found `/noc` needed a
  refresh (it polled every 10 s but nothing on the page ticked, so it looked dead) and asked for a
  month of history with a date picker. Built as §3 describes: the push stream + ticking clocks,
  `noc_snapshots` (≈2 KB a row after compression, ~90 MB a month at one a minute), the three
  history routes and the History mode. **Not done:** still no alerting; a snapshot is stored once
  a minute, so a spike shorter than that is only visible if it flipped the overall status; probe
  history is still memory-only. Verified at API level with a real uvicorn (stream cadence, storage,
  history and 401s); the page itself is type-checked and built, not looked at in a browser.
- **2026-11-20 — the bot's Georgian, after the move to Haiku.** The owner pasted a Haiku
  conversation ("ხელიანი ვარ დამეხმაროთ", a Black Sea tonnage off by nine orders of magnitude) and
  the fix had two halves. Model: the chat model went to `claude-sonnet-4-6` via the Default bot
  tab (no deploy) — the only larger model the Anthropic adapter takes as it is: it FORCES the tool
  (`tool_choice` tool) on every `call_tool`, which `claude-sonnet-5-5` / `claude-opus-5-5` reject
  with a 400 (every message would degrade to refusal + handoff), and Haiku 5.5 thinks by default
  inside the answer's 900-token cap. Code: the language is now decided per turn and empty copy
  boxes fall to the built-in text per language (§4). **Not done:** no model has been scored on
  Georgian (no Georgian benchmark exists for any Claude model; Anthropic's own table only shows
  smaller tiers losing more on low-resource languages); greetings/thanks are still model-written
  (a canned reply was dropped — Sonnet 4.6 writes them correctly and a pattern match can misfire);
  the language is not persisted on the conversation, so a Latin-script customer on a zero-token
  exit gets the widget's hint; Sonnet 4.6 runs at the API's default effort (the adapter sends
  none) and the copilot's 6 s timeout is unmeasured on it.
- **2026-09-15 - one click analyses a call end to end.** "Run all checks" transcribes first
  when nothing is loaded and runs summarise alongside the checks, with the score after
  fact-check and sentiment (section 3). New route `POST /summaries/from-recordings`; `POST
  /summaries` still takes files. **Not done:** the one-click flow handles one recording (a
  multi-file queue is refused with a pointer to Summarise), and a transcription that fails or is
  cancelled keeps its reserved unit, as every upload always has.
- **2026-11-03 — the CRM analyser (deployed 2026-11-08).** The owner asked for AI that
  labels a call and fills the tenant's own CRM form, configurable per workspace, with
  import/export and a default for everyone; a medical-insurance call centre's spreadsheet was
  the worked example (now the `insurance_ka` preset). Built as §3 describes. **Verified
  2026-11-04:** the 105 CRM backend tests including `tests/test_crm_api.py` against a real
  Postgres, the frontend tests, type-check, static build, and a browser pass over the console
  tab, the editor, fill, review/approve and History. A pre-deploy review then confirmed 24
  defects, all fixed with regression tests. The two that mattered let one workspace member
  freeze the single API worker: a workbook is now refused while it is read past the row caps and
  parsed in a thread (`crm_xlsx._rows`, `asyncio.to_thread`), and keyword lists are capped during
  the scan. Do not undo: a review PATCH carries **only the changed fields** (both
  `crm.py::review`, which merges over `final`, and `crmForm.ts::reviewValues`; sending the whole
  `final` puts a stale tab's copy over a colleague's correction), and `save_form` reads the
  default form **before** taking a connection (holding one while asking for another deadlocks the
  pool). **Verified with a real model 2026-11-09:** `backend/scripts/crm_scenarios.py` traces
  the call centre's spreadsheet to `insurance_ka` (`coverage`: 130 requirements, 0 gaps) and
  fills 23 written Georgian calls with the deployment's model (`run --from-settings`, on the
  server inside the api image): 19/23 → **23/23** after the preset's descriptions were
  sharpened. What the misses taught, do not undo: option descriptions decide most choices
  (reaction "monitoring" only when a follow-up is SAID; "% confirmed" only when a CLINIC calls;
  phone consult only when the doctor phones; a medicine-referral question is `medicines`), and
  agents' shorthand from a "how they write it now" column (`100%`, `50%`) must not become
  signal keywords — it drags every call that mentions a percentage. The calls were written by
  us and the form tuned on them, so real reviewed drafts are the honest accuracy measure.
  **Next:** the owner will supply customers' CRM field lists to turn into import files
  (`docs/CRM_FORMS.md` §Onboarding).
- **2026-11-09 — voice tone has a measurement, not yet a verdict.** The sidecar works (local
  and production), but its checkpoint was trained on acted English studio speech with four
  labels and has never been checked on Georgian phone calls; on calm IVR announcements it
  painted 3 of 13 turns "angry", one at 91 %. `backend/scripts/voice_tone_eval.py` builds a
  blind listening test from one workspace's real calls (`export`: clips + a sheet without the
  model's answers + a separate answer key) and scores it (`score`: agreement vs. an
  always-neutral baseline, kappa, precision/recall of "upset" by confidence). Read-only on the
  product. Until it is run, the tooltip calls voice tone an early-stage hint and nothing
  scores from it (the courtesy dimension reads the WORDS).
- **2026-11-09 — `/usage` turned into a billing report.** The owner asked for dollar costs
  from dynamic token prices so customers can be billed per workspace, per AI service and per
  recording; decisions: price at the time of the call, raw cost + markup, superadmin only, USD.
  Built as §3/§4 describe, plus the page now refuses tenants on the screen as well as the API.
  The slowness the owner reported in the filters could not be reproduced on production (every
  filter, tab and search under 0.3 s at ~900 calls). **Not done:** the price list starts
  EMPTY — every call reads "no price" until the operator enters real provider prices in
  *Prices & markup* (back-dated to cover history); no invoice export (CSV/PDF) yet; no GEL.
  Same day: the **official-price lookup** button (§3/§4), and the rule that a call is charged
  by tokens or by audio/characters, never both.
- **2026-11-29 — the Briano answer engine deployed, switched off everywhere.** Built from the
  swift-chat session's decision (design notes in the chat workspace,
  `docs/specs/briano/README.md`), as §3 describes. Every workspace stays on CQ until an
  operator switches it. **To switch one on:** connect as the operator → that workspace's BOT
  tab → *Answer engine* → Briano → REST URL, WebSocket URL, provider, token → Save → *Test
  connection* (both addresses must pass) → tick *Briano answers this workspace's customers* →
  Save → Autopilot on. On the CQ Chat droplet raise `CQ_TASK_CONCURRENCY` (e.g. 16). **To
  switch it off:** untick that box (settings kept) or *Remove engine* (settings and token
  deleted). **Not done:** no Briano
  test token yet, so nothing has talked to the real service; the insurer still has to decide
  the commitment policy, the link domains and where operator drafts come from; no price row for
  provider `briano`. If *Test connection* fails only at the WebSocket step on the first real
  try, Briano may refuse a socket for a conversation with no message yet — read its reason in
  the result before changing code.
- **2026-12-04 — first real Briano test.** Briano's dev server (address in the GPI workspace's engine
  settings, not in this public repo; WebSocket `wss://` on the same host, provider `gpi` = GPI
  Insurance's agent) saved in the GPI workspace, "Briano answers" unticked. *Test connection* passed (3.3 s, both addresses). 11
  questions in ka/ru/en from inside cq-api with CQ's own client: answers in the customer's
  language, typically 15-19 s, one 35 s (4 searches) — the owner raised `timeout_s` to 40, the
  maximum (CQ Chat stops at 45). Briano's OpenAPI (`/openapi.json`): thread `config` defaults
  `celery: true, socket: true` = the WebSocket flow CQ uses; leave them. Findings for
  Briano/GPI: two different hotline numbers in answers, a typo in the greeting, Markdown
  (`**bold**`, `[text](url)`) whose rendering per channel is unchecked. The owner asked to keep
  every Briano link (→ `allow_all_links`) and for the test chat + folded settings (§3), then
  that only Briano hands chats to a person (→ `handoff_mode: engine`, §3).
  **Not done:** the commitment policy for prices (default `handoff`), a full test through the
  CQ Chat widget in a test tenant, a price row for `briano`.
- **2026-12-01 — Ask the KB, CQ side.** The owner asked for an endpoint per workspace so
  operators can ask the knowledge base and copy or read the answer, first on TBC Pay's
  `/operator` page (a separate project; its session was not open, so that side is not built).
  Decided in a grilling session (all recommendations accepted, then "no sentence limits —
  some data is big"); built as §3 describes. **Not done:** the TBC Pay panel and its server
  relay; nothing has called it with a real model (tests fake the model); the console must give
  the workspace's chat connection `kb:ask` before anyone can use it; no price row needed (it
  bills as the bot's model).
- **2026-12-01 — the KB import scans before it imports.** The owner uploaded TBC Pay's receipt
  procedure (a confidential two-column Georgian PDF) and asked whether the import handles it: the
  text came out perfectly, but the plain chunker cut rules at page ends (rule N2's "not allowed"
  in one piece, its object in the next), and version-history / approval pages became pieces of
  names and dates. Built as §3 describes: cleaning + section-aware chunking, the pre-import scan
  with its dialog, and the restriction check in AI restructure. (The day before, 2026-11-30: the
  copilot's `maxItems: 4` (§4) — operator drafts had failed on every call since July.) **Not
  done:** the dialog was type-checked, built and its route tested, not clicked in a browser; no
  OCR (a scanned page is reported, not read); version-history detection is PDF-only, and Word's
  automatic numbering is not in the extracted text, so a DOCX is chunked by paragraphs; the
  restriction check counts words, so a rewrite that says "must not" as "is forbidden" in another
  wording can fail an AI import that was correct (the uploader can import without AI).
- **2026-12-02 — bulk analysis, at the provider's batch price.** The owner asked for bulk
  sending of audio for every analysis ("as I know when we send bulk it costs less"). Only the
  partner API's `/v1/analyses/batch` existed, live and full price. Decided (all four
  recommendations): workspace page + partner API, Economy (batch, 50 % off the AI text, within
  24 h) and Now, the customer's bill follows our cost with the usual markup, the same units per
  check. Built as §3 describes. **Not done:** batch mode for OpenAI / Gemini; the voice half of
  tone in bulk; no run has gone through a real Anthropic batch yet (tests use a fake provider).
- **2026-12-08 — call reports for tenant projects (first: IRAO).** The owner asked for one
  report page embedded in IRAO and every other tenant's project, with call metadata sent in
  bulk. Decided in a grilling session: supervisors only; iframe + one-time link; embedded only;
  ALL metadata incl. CRM, stored as sent; IRAO's nightly job sends yesterday's full day
  (metadata of every call + audio of a sample: every Nth call per operator, each operator at
  least once); checks semantic + score; bulk audio kept 90 days; go-live with a pilot (3 calls
  Now, 20 Economy) before the nightly job is switched on. Built as §3 describes; the IRAO side
  (metadata bulk, sampling, the iframe page, its deploy) was delegated to the Irao session.
  **Not done:** the CRM comparison (AI-filled CRM vs the operator's own CRM fields — both are
  now stored); operator access; reports for CQ's own workspace page.
- **2026-12-08 (later) — the report widget holds the settings; no audio outlives 90 days.** The
  owner rejected the split the first version made (IRAO had its own settings page, sampling and run
  bookkeeping). Decided in a second grilling, then corrected ("only one parameter stays in IRAO"):
  IRAO picks the calls with one setting and sends at a fixed 01:30; CQ's widget holds checks,
  mode, daily maximum (default 300), audio days, rubric, runs; `can_edit` per person; results
  stay in CQ; **no audio of any kind is kept longer than 90 days** and older audio was deleted
  after the deploy. Built as §3/§4 describe; the IRAO side (one-row `cq_config`, `CqIntake.php`,
  migration `m261208_120000_cq_intake` that drops the old CQ tables) was written from this
  session. **Not done:** no "analyse this call" on demand (the owner chose a fixed nightly time);
  the IRAO deploy (git pull, migrate, `cq.apiKey`) is the owner's; nothing has run end to end
  against IRAO's real PBX yet.
- **2026-12-10 — anonymous spend limits, addresses, and spend per visitor and account.** The
  owner asked for anonymous limits in the console, the IP of anonymous and registered users on
  record, and each one's tokens and price. The count limits already existed; decided by four
  questions: add token + dollar caps per address, the converter field, a block/own-limits rule
  per address and a total dollar cap; show it in the console lists and on `/usage`; keep a full
  sign-in history; erase addresses after 90 days and keep the cost. Built as §3/§4 describe.
  **Not done:** the three spend caps start at 0 (off) and nothing is capped until the operator
  sets numbers in *Anonymous limits*; rows written before this deploy have no address, so the
  Visitors list starts empty and older anonymous spend shows as "no address"; a rule is one
  address, not a range; failed sign-ins are not recorded; workspace (tenant) users' sign-ins
  are not recorded; the public page says nothing new about storing addresses.
- **2026-12-10 (later) — speech generation limits for visitors.** The owner asked to control
  how long a generated clip may be, how many characters, and the amount of audio per day.
  Built as §3/§4 describe: four limits in *Anonymous limits* (and per address), a live count on
  the public form, refusals in the visitor's language. Looked at in a browser on a local
  instance (console form and rule dialog, Visitors, Users + sign-in history, `/usage` by
  address, the public form's count and both refusal paths). **Not done:** all four start at 0
  (off); the seconds limit is an estimate until 20 clips have been generated after the deploy
  (clips stored before it have no measured length); the limits do not apply to registered
  accounts.
- **2026-12-10 (navigation) — a left sidebar with search replaces the top navigation for
  signed-in users.** The owner sent the operator's workspace page on an iPad: nine links in the
  top bar, then the workspace picker, eleven tab pills and nine KB sub-tabs, and asked for a
  left navigation that resolves the nesting, with a search of pages and features. Built as §3
  describes. Looked at in a browser on a local instance as the operator and as a registered
  account: 1280 / 1000 / 375 px wide, dark and light, en / ka / ru, fold and pin, search by
  keyboard across pages, switching inside a page without a reload, sign-out back to the
  visitor's top bar. What this first version left open was finished the same evening (next
  entry).
- **2026-12-10 (evening) — the same day's work, finished by parallel agents and reviewed.**
  The owner asked to finish the open items fast and deploy. Three builders worked in one tree
  with separate files and two reviewers read the two commits cold. Built: the recording-length
  limit (§3, §4); the address follows the screen, and search finds named features and scrolls
  to them (§3, 175 features in `lib/navFeatures.ts`). The reviews confirmed four defects in the
  anonymous limits (parallel requests passed every cap; the day counter was read-then-write;
  the 90-day erase missed `convert_batches.anon_key`; `visitors.user_spend` could not use its
  partial index) and ten in the navigation (no scroll to top on an in-page move; the frame did
  not follow sign-in and sign-out by itself; the drawer left the page behind it reachable and
  scrolling; Ctrl+K on other keyboard layouts and over dialogs; and smaller ones). All fixed
  with tests. Looked at in a browser on a local instance as the operator, as a workspace
  member and as a visitor: the address on every move, Back and Forward, a reload on a
  fragment, `?tab=` and `?ip=` links, a feature picked on the same page and across pages, the
  phone drawer, the member's sidebar (no *Ask the KB*, no *AI providers*, no platform pages),
  the new field saved from the console, and a 95 s file refused at a 1-minute limit without
  costing a unit. **Not done:** `max_audio_minutes` starts at 0 (off); the gate does not bound
  how many requests of one address may wait; a request cancelled during the provider call
  leaves no usage row, so the caps never see its cost; a fragment that names no screen at all
  (`/console#typo`) is left as typed; the search finds screens and named headings, not single
  records; the feature list is hand-kept (a renamed heading needs its row changed, the test
  only checks the key exists).
- **2026-12-10 (night) — the pages regrouped by purpose; the price lookup says why it failed.**
  The owner: the navigation was still bad in looks, logic and architecture; review every
  page's purpose, find what is doubled or shows almost the same, unite it, keep it simple.
  Three read-only audits (the workspace page; the console and AI setup; usage, NOC, account,
  the public page) found that the sidebar copied the page files. Rebuilt as §3 describes: two
  sides shown one at a time, groups by purpose, 13 console screens to 9, 9 KB sections to 6,
  Server health into Monitoring, emoji out, the set-up groups folded. Every old address still
  opens the right screen. In the same message every row of *Official prices* read "Page not
  read ... (LLMError)". The server's log needs the VPN, so the cause was found with one
  anonymous analysis on production: Anthropic was refusing every call at the account level
  (HTTP 400). That stops every Claude feature, not only the lookup, and only the account's
  owner can clear it; what code could fix is that the screen showed an exception's class name,
  and it now shows the provider's sentence (§3). Looked at in a browser on a local instance as
  the operator, a workspace member, a registered account and a visitor: both sides and the
  switch, every moved address (`/console#health`, `?tab=voices`, `?tab=storage`,
  `/workspace#kb/overview`), search by an old name and a feature picked from it, the phone
  drawer, light theme, Georgian. **Not done:** the folded screens are the old cards stacked
  on one screen, not redesigned; doubles the audits found and this round left: the account's
  *Text to Speech* and *Audio Converter* are second copies of the public page's panels, there
  are three rubric editors (workspace, account, console default) and two Histories, sentiment
  guidance is editable in *Analyse a call* and in *Sentiment*, a workspace's text key in *AI
  per workspace* and in its own *AI providers*, usage's *Recordings* / *Chat bot* / *All
  calls* could be one ledger, and the public page treats a signed-in operator as an anonymous
  visitor on its Transcribe and Sentiment tabs; `/workspace` still opens on the knowledge
  base although *Calls* is listed first; the guides' screenshots show the old navigation.
- **2026-12-11 — four doubles removed.** The owner picked four items from the previous
  entry's list: the account's *Text to Speech* and *Audio Converter* repeated the public
  page's panels, there were three rubric editors and two Histories, usage's *Recordings* /
  *Chat bot* / *All calls* could be one list, and `/workspace` opened on the knowledge base
  although *Calls* is listed first. Built as §3 describes: one component each for the speech
  form, the converter, the rubric editor and the history lists; usage's three lists are one
  screen with a switch; `/workspace` opens on *Analyse a call*; a registered account's
  sidebar has no *Public app* row. No backend file changed. Looked at in a browser on a local
  instance as the operator, a workspace owner, a workspace member, a registered account and a
  visitor: usage's switch, its old addresses and `?tab=calls&ip=`; the rubric in all three
  places (member read-only, owner save and reset with a wrong and then the right password,
  operator with no Reset, the console default, the account's first save); both Histories
  with a row opened in Analyse; a real conversion on the public page and in the account
  (plain ZIP link and 2 hours against a signed download and 6 days). **Not done:** no speech
  clip was generated (the local instance has no provider key; the request reached the
  provider step and its refusal was shown); the console's default rubric needs a page reload
  after a failed read; the account's history lists changed to the workspace's columns
  (status, source, a chip per analyser), and the status is the server's own word, not
  translated; the doubles the owner did not pick remain (sentiment guidance in *Analyse a
  call* and in *Sentiment*, a workspace's text key in two places, the public page treating a
  signed-in operator as a visitor on Transcribe and Sentiment); the guides' screenshots show
  the old navigation.
- **2026-12-21 — days sent again, and the CRM form in the report.** GPI's nightly sender made no
  request from 14 to 21 December; the owner asked for a way to send chosen past days, now or with
  the next nightly run, and for the missing CRM form. Built as §3 describes; the days are chosen in
  the tenant's own settings page. **Not done:** IRAO's project has no such page yet; why GPI's
  sender stopped is still being looked for on their server.
- **Deployed to the server:** the full app — audio analysis, TTS, KB + KB-admin console, fact-check,
  rubric scoring, the whole Next.js frontend — **including the QA fixes below** (pushed + deployed), plus the
  **registered auto-deploy webhook**. `origin/main` and the server are in sync.
- The **7 QA bug fixes** from the full local regression pass (now live):
  1. Malformed UUID in path/body → was **500**, now **400** (global `asyncpg.DataError` handler).
  2. `analyze.py` guarded `stt["text"]` (missing/None transcript no longer 500s + strands the job).
  3. `reembed_document` raises on embedding-count mismatch (was a silent partial re-embed).
  4. `save_config` retries on concurrent version `UniqueViolation` (was 500).
  5. The portal / KB console check `r.ok` + `Array.isArray` before `.map`/`.length`
     (expired-token/404 error body could crash the chunk/document views). Fixed on the legacy
     pages; the guard was carried into the React port, which is what still runs.
  6. KB bulk **retag** uses a brand modal instead of native `prompt()`.
  7. Added `toast.error` i18n key (EN/KA/RU).
- **Local QA is fully green** (see the pass/fail matrix in the session that produced these fixes):
  auth, isolation, KB import (all methods + PDF/DOCX), KB-admin console, fact-check, scoring,
  coexistence, TTS EN/RU/KA, anonymous quota, trilingual + theme + contrast + responsive.

---

## 7. Roadmap / remaining steps

See **`docs/ROADMAP.md`** for the prioritized list. Top items:
1. ~~Register the GitHub webhook~~ ✅ done — pushes auto-deploy.
2. ~~Push + deploy the QA-fix commits~~ ✅ done.
3. ~~HTTPS/TLS~~ ✅ done — `https://ai.communiq.ge`, Let's Encrypt in `cq-web` (see §5). The
   open item in its place is the **chat bot pilot go-live** — the operational checklist in §6.
4. **PII/PHI redaction** before transcripts go to Claude (compliance for banks/clinics).
5. **Production hardening** — lock CORS to real domains, rotate keys, add Alembic, add tests/CI.
6. *(optional)* the original spec's PHP `POST /calls` batch ingestion + audio storage (S3/Spaces) +
   background/batch workers.
7. *(optional polish)* bulk upload, richer exports, per-tenant stats dashboards, flagged-call alerts.

---

## 8. Run locally + test

**Prereqs:** Docker Desktop. A `.env` with real keys (copy `.env.example` → `.env`, fill
`ANTHROPIC_API_KEY`, `ELEVENLABS_API_KEY`, `SUPERADMIN_PASSWORD`, `ADMIN_TOKEN`, `JWT_SECRET`,
`SERVICE_API_KEY`). Ask the owner for working keys — **never commit `.env`.**

```bash
cp .env.example .env            # then fill in secrets
docker compose up -d --build    # brings up db + api + web + embeddings (cold start pulls BGE-M3 ~2GB)
docker compose ps               # all healthy?
curl localhost:8000/health      # {"status":"ok",...}
```

**URLs (local):**
- Public app (nginx): `http://localhost/`  ·  API direct: `http://localhost:8000/`
- Pages (clean URLs, no `.html`): `/` (public TTS + analyze), `/workspace` (portal + KB operator
  console), `/console` (superadmin), `/ai-config`, `/usage`, `/editor`, `/account`, `/copilot`.
  The old `.html` paths 301 to these, query string intact.
- API health `/health`; unified login `POST /auth/login`; superadmin uses `X-Admin-Token`.

**Inspect the DB:** `docker compose exec db psql -U cq -d cq` (user/db/pass all `cq` locally).

**Quick functional checks (patterns used in QA):**
- Login: `POST /auth/login {username,password}` → `scope`.
- Tenant API-key: send `X-API-Key: <client.api_key>` to `/kb/*`, `/analyze`.
- KB admin: superadmin `X-Admin-Token` to `/admin/kb/{tenant_id}/...`.
- Scoring config: `PUT /admin/scoring/{tenant_id}/config` or tenant `PUT /scoring/config`.
- Full pipeline: `POST /analyze` (multipart audio) as a tenant → response has `analysis` +
  `kb_check` + `scoring`.

**Dev conventions:**
- Python 3.11, FastAPI, **asyncpg raw SQL** (`$1` params, uuid PKs, timestamptz), pydantic-settings.
- Frontend is **Next.js, and only Next.js** — the migration finished and the vanilla stack was
  deleted (`frontend/public` is assets only: favicon, logos, the guides zip). All work goes in
  `frontend/next` (App Router, React 19, TypeScript, **static export** — no Node process in
  production; `try_files $uri $uri.html` gives the exported files clean URLs).
  **Read `docs/MIGRATION.md` before touching these pages** — it is the port's
  contract, and it lists the deliberate decisions a rewrite silently turns into regressions.
  Trilingual: every user-facing string needs `en/ka/ru` keys and
  `python3 scripts/check_i18n.py` must pass (it also reports keys still shared with the legacy
  stack — that count is **0** since the cutover, and anything above zero means one came back).
- New AI features: **forced tool-use + strict schema + array normalization**.
- New tenant-scoped queries: **always filter by `client_id`.**
- New DB columns/tables: idempotent (`ADD COLUMN IF NOT EXISTS`) in a `db/*.sql` applied by
  `migrate.py`.
- Keep secrets in `.env`; keep operational access notes in `docs/DEPLOYMENT.local.md` (git-ignored).

---
*Backend/deploy specifics also documented in `backend/CLAUDE.md` and `deploy/CLAUDE.md`.*
