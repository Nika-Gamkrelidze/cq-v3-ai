# Handoff, 2026-12-23: continue CQ AI work on the new computer

Written by Claude Code before the owner (Nika) moved to a new computer. Read this first, then
`CONTEXT.md` (full state) and `memory/` (the assistant's own project notes, copied here because
`~/.claude` does not travel through GitHub).

**This repo is public. No secrets are in these files and none may be added.**

## Rules that carry over (from Nika, verbatim intent)
- **Never push to `main` without Nika's explicit OK for that specific push.** A push to `main`
  auto-deploys production (https://ai.communiq.ge). Earlier approvals are used up.
- Push only the CQ v3 AI repo. GPI's and IRAO's projects are separate repos that Nika uploads by
  hand; never push them.
- Never sign in with a stored password, on production or on customers' servers. Production tests
  are anonymous only. Throwaway credentials on localhost are fine.
- SSH to the server needs the CQ VPN and is read-only queries only.
- Guides/UI text: synthetic data only, no company names in guides, no long dashes, simple natural
  Georgian; impolite = უხეში, rude = ძალიან უხეში, never უზრდელი.
- Commit messages end with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.

## Branches on origin (all pushed 2026-12-23)
| Branch | What it is |
|---|---|
| `main` | production. Last deploy: `fc5f640` (TTS per-request limit). Not touched by the move. |
| `feat/tts-request-limit` | `fc5f640`, already in `main` |
| `feat/bot-events` | `e9f7d37`, already in `main` (custom metadata, handover event, interactive answers) |
| `feat/custom-metadata` | `a35ca45`, already in `main` |
| `feat/backfill-crm-report` | `aaf8df1`, already in `main` |
| `feature/crm-analyser` | old, already in `main` |
| `feat/briano-answer-engine` | **new commit `f1c47fe`**: the parked uncommitted work from the main checkout. Much of it reached `main` separately inside `e9f7d37`; merging this branch will conflict. Treat as a reference, do not merge blindly. |
| `handoff/2026-12-23` | this documentation only, based on `main` |
| `fix/capability-aware-connection-test` | pre-existing remote branch, untouched |

## What GitHub does NOT carry (move by hand)
- `.env` files: none exist on the old computer's CQ checkout (only `.env.example`). Real keys live
  on the server (`/home/cqdeploy/cq-v3-ai/.env`) and with Nika. Ask Nika for working keys.
- `docs/DEPLOYMENT.local.md` (git-ignored, server access runbook): absent on the old checkout; get
  from Nika.
- `docker-compose.override.yml`, `.claude/launch.json` (git-ignored, dev only).
- Ignored build files: `node_modules/`, `__pycache__/`, `.pytest_cache/`, `tsconfig.tsbuildinfo`,
  `next-env.d.ts`, `.playwright-mcp/` (browser debug logs). Recreate with `npm ci` etc.
- Docker state on the old computer: image `cqv3-api-test`, container `cqtest-db`, network
  `cqtest-net` (test database), plus four unnamed Docker volumes (name prefixes `8ec4fa56`,
  `eb0ce100`, `15cd5d37`, `f3ebd7ea`) that were never inspected or deleted.
- Outside this repo: the **GPI** and **IRAO** project folders (their uncommitted changes are
  Nika's to upload; GPI also has an autostash `stash@{0}`), and **SwiftChat** at
  `D:\Development\swift-chat` with local-only branches `feat/bot-handover` and
  `feat/interactive-answers` (nothing pushed; they go to main only after CQ AI is live).
- Claude's memory folder `~/.claude/projects/...-cq-v3-ai/memory/` (copied into `memory/` here;
  copy back if you want it loaded automatically) and the full conversation transcript
  `~/.claude/projects/C--Users-NIKA-development-cq-v3-ai/643ca626-34ea-486b-87bc-f82e8022ca9e.jsonl`.
- SSH key `C:\Users\NIKA\.ssh\cq_deploy` and the CQ VPN profile.

## Setting up on the new computer
See `CONTEXT.md` section "Toolchain". `tools/pt.sh` and `tools/lib3.py` are the throwaway helpers
used for parallel test runs and CRLF-safe edits; their paths are hard-coded to the old machine.
