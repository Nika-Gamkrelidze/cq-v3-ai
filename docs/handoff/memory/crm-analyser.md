---
name: crm-analyser
description: CRM analyser feature (fill a tenant's CRM form from a call) — built 2026-11-03, deployed to production 2026-11-08 (commit 72db9e6); next step is generating import files from customers' CRM specs
metadata:
  type: project
---

Built 2026-11-03 at the user's request after they approved the architecture (forms per tenant, many forms, one primary; typed fields; sources ai/derived/external/fixed; option trees + keywords; `when`; `filter_by` dependent dropdowns; code-rendered templates; draft -> approved review; JSON + XLSX import/export with preview; superadmin default form). The user's decisions: review step yes; on demand only, as its own section in Analyse a call (NOT inside "All at once"); external fields left blank; single language per form; unlimited forms per tenant, one by default.

**Why:** call-QA customers want the CRM entry filled automatically, each with their own CRM fields.

**How to apply:** the format reference is `docs/CRM_FORMS.md`. The user will later send their customers' CRM form codes / field lists and wants CRM-form import files generated from them — follow that doc's "Onboarding" section, use the CRM's own field codes as `key`s, and validate with `crm_form.normalize_definition` before handing files over. DB integration tests and a browser pass ran clean 2026-11-04; Deployed 2026-11-08; a real model had still never filled a form at deploy time (no local provider key) — the user was asked to try one Georgian call. CLAUDE.md §6 still said "NOT yet deployed" at that point. Related: [[prod-deploy]], [[local-toolchain-windows]], [[llm-chokepoint]].
