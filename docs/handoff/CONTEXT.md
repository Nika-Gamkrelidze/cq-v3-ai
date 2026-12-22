# CQ AI session context (up to 2026-12-23)

Project overview, architecture and rules are in the repo's `CLAUDE.md` (read it; it is current
through the TTS limit). This file records what the CLAUDE.md does not: the state of the work.

## Done and live on production (main = `fc5f640`)
- Navigation, doubles removed, anonymous limits and speech limits, recording-length limit.
- GPI/IRAO call report widget, nightly intake, backfill of missed days and CRM form in the
  report, CQ-side "retry failed calls" (`aaf8df1`).
- **Custom parameters** (`metadata`) SwiftChat to CQ to Briano (`a35ca45`): `chat_metadata.py`,
  `docs/CHAT_INTEGRATION.md` section 5.2a.
- **Operator handover event for any bot** (`e9f7d37`): `{"event":"handover"}` frame on the answer
  socket, `POST /v1/chat/events`, CQ calls SwiftChat `POST /api/cq/inbound/events`
  (`services/bot_events.py`); address and key are entered in the console, Bot control, "callback"
  card. Until then `/v1/chat/events` for a real chat answers 409 `callback_not_configured`.
- **Interactive answers** (`reply.rich`, `services/rich_reply.py`, `docs/INTERACTIVE_MESSAGES.md`);
  vendor guide `docs/BOT_INTEGRATION_GUIDE.md`. SwiftChat draws web widget only.
- **TTS per-request character limit** (`fc5f640`): default 100 for visitors
  (`app_settings.anonymous.max_tts_chars`) and for registered accounts without a tenant
  (`app_settings.registered.max_tts_chars`), each editable on its own in the console, 0 = off,
  refusal code `tts_account_text_too_long` for accounts.

## Verified on production (anonymous only)
Routes exist and answer 401 without credentials, openapi has the new fields, console bundle has
the new card, `/health` ok. NOT verified (needs sign-in or SwiftChat live): metadata validation
and the Briano token pass-through, handover on a real Briano socket, `reply.rich` from a real
bot, summary generation, the CQ to SwiftChat call, and the TTS refusal and counter in a browser.
Production `/health` still says `secrets: plaintext` (SECRETS_KEY not set on the server).

## Open items for Nika
1. **Visitors' TTS limit is not active**: production already stores `max_tts_chars: 0` for
   visitors; set "Max characters / request" to 100 in console, Anonymous limits. Check the new
   field in the Users tab for registered accounts (should read 100 if never saved).
2. Enter SwiftChat's address and `cqi_` key in Bot control once SwiftChat is live; then test
   handover, taps and forms end to end.
3. Set `SECRETS_KEY` in the server `.env` so provider keys and the callback key get sealed.
4. GPI "sent nothing 14 to 21 Dec" cause is still open (the report from the other computer never
   arrived). IRAO backfill was offered, not done.
5. Optional extra interactive kinds (rating, multi-select, date picker) need SwiftChat work.
6. Cleanup not done: git worktrees `cq-wt-meta`, `cq-wt-bot`, `cq-wt-backfill`, `cq-wt-tts`,
   `cq-wt-handoff` (all merged or docs-only); GPI stash; four anonymous Docker volumes.

## CURRENT REQUEST, waiting for answers: better AI usage tracking and pricing
Nika wants very detailed usage tracking, history and reports: every task, every audio and every
feature tracked and reported separately, filterable, and reports that show what costs us most
compared with other features, to set prices from real cost per feature. **Not a go-ahead to push.**

What already exists (checked, no code changed): `llm_usage` has one row per AI call with workspace,
user, feature, provider, model, tokens, audio seconds, characters, IP, `job_id`, `summary_id`,
`conversation_id`, `turn_id`, `batch`, and stored `cost_usd` / `markup_pct` / `billed_usd` at the
price in force when the call ran. `/usage` has Overview, All calls (per call, per recording, per
conversation), Prices & markup, many filters, cost per audio minute. Code: `services/usage.py`
(GROUPS, filters), `usage_report.py`, `usage_drill.py`, `routers/usage_admin.py`, `pricing.py`,
frontend `app/usage/*`.

Gaps found: (1) no cost per call / per audio minute per feature, no share of total, no ranking;
(2) no origin field (workbench, bulk Economy/Now, partner API, report intake, rescore, bot,
operator) to filter by; (3) cannot filter by one bulk run or intake day; (4) no CSV export;
(5) costs are a floor wherever no price row exists (production's price list was not checked).

Questions put to Nika, **unanswered**, with my recommended answer in brackets:
Q1 a "Cost by feature" screen with calls, total, share, average per call, per audio minute,
median and p95 per recording, sorted by cost [yes]; Q2 an origin field on every usage row, as
filter and breakdown, old rows guessed [yes]; Q3 filter by a single bulk run / intake day with
cost per run [yes]; Q4 CSV export of the call log and the cost-by-feature table, superadmin only
[yes]; Q5 unpriced calls: banner only, Nika enters prices [banner only]; Q6 suggested price at a
margin [not now]. After the answers: build in a new worktree from `main`, test, commit, ask for a
separate yes before any push.

## Toolchain (Windows)
- Docker Desktop. Backend tests run in a container: image `cqv3-api-test` (build from
  `backend/`), network `cqtest-net`, Postgres container `cqtest-db` (pgvector image, user/db
  password `cq`). `tools/pt.sh <n> <pytest args>` runs tests on a fresh database `cqbf<n>`;
  split the suite into 4 parts and run them in parallel with different `<n>`. Pass test paths with
  forward slashes. Four tests already fail on `main`: `test_audio_convert` (2 line-break tests)
  and three `test_llm_providers` stream-usage tests.
- Frontend: `frontend/next`: `npx tsc --noEmit -p .`, `npm test`, `npm run build`,
  `python scripts/check_i18n.py` from the repo root. In a git worktree junction the main checkout's
  `node_modules` (`mklink /J`), remove it with `cmd //c rmdir` before deleting the worktree, never
  run `next dev` and `next build` together, and use the `C:\Users\NIKA\Development\...` casing.
- Files are CRLF; `tools/lib3.py` is an exact-match edit helper that preserves line endings
  (edit its `ROOT`). Never commit `.claude/launch.json` or `.env`.
- Deploy: push to `main` auto-deploys via the GitHub webhook (about 80 s). Needs Nika's yes each time.
- See `memory/local-toolchain-windows.md` and `memory/prod-deploy.md` for more.
