---
name: gpi-backfill
description: "Backfill of missed days (GPI page + CQ intake) and the CRM form in the embedded report, built 2026-12-21; not deployed yet; why GPI stopped sending 14-21 Dec is still open"
metadata:
  type: project
---

Nika asked (2026-12-21) to choose past days and send them again, "now" or "with the next scheduled run", with exactly the saved settings, days in parallel and beside the nightly run; and to fix the CRM form missing from the embedded report.

**CQ half:** commit 022dad7 on branch `feat/backfill-crm-report`, worktree `C:\Users\NIKA\development\cq-wt-backfill` (its `frontend/next/node_modules` is a junction: `cmd //c rmdir` it before deleting the worktree). NOT pushed: needs Nika's OK ([[no-push-without-nika]]). `backfill_day` on `/v1/calls/audio`, `GET /v1/calls/days`, own run + own daily maximum per day, only failed/missing checks re-run; call page shows CRM form, summary, failed checks.

**GPI half:** uncommitted in `gpinew` (Nika uploads by hand): `api/actions/CqBackfill.php`, third part „გამოტოვებული დღეები“ on the Settings page, max 3 days at once, state in `frontend/web/cq-backfill.json` (never upload it, nor `cq-config.json`). `stash@{0}: autostash` there is mine (the state before the pull). Real GPI code against the real new CQ: 14/14.

**Why it was needed (read-only facts):** GPI's server made no sending request from 14 Dec 01:31 to 21 Dec 14:51 while its report links worked, so the fault is on GPI's side; exact cause unknown, waiting for the report of Nika's session on the other computer (it has the SFTP access). 14 to 20 Dec were then marked complete with 0-2 recordings a day (a department/operator filter is saved there). Anthropic credit ran out 10 Dec, Gemini prepay 20 Dec.

**How to apply:** order = CQ deploy, GPI upload, clear the filter, top up both accounts, then backfill 14-20 Dec and 10-14 Dec. IRAO has no backfill page yet; the two tenant projects are normally kept the same, see [[call-reports]].

**2026-12-21 later:** CQ-side retry of failed calls built (commit aaf8df1 on top of 022dad7, branch feat/backfill-crm-report in worktree cq-wt-backfill, NOT pushed): Runs tab shows why calls failed and an editing link runs them again from stored audio/transcript (`GET|POST /reports/retry`, REPORTS.md §5.1). Still waiting for Nika's OK to push CQ to main.
