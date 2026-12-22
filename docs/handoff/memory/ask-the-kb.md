---
name: ask-the-kb
description: "Ask the KB — operators ask the workspace KB from their own contact-centre app (TBC Pay /operator first); CQ side live 2026-12-01 (f28b87d), key management on the workspace page built; TBC Pay side waits for the TBCPAY session"
metadata:
  node_type: memory
  type: project
  originSessionId: 643ca626-34ea-486b-87bc-f82e8022ca9e
  modified: 2026-12-01T22:58:07.566Z
---

On 2026-12-01 the user asked for a per-workspace endpoint so operators can paste a customer's question and copy or read the answer, integrated into TBC Pay's `/operator` page (a Yii2 PHP project; "very fast", must not disturb that page). Grilled with /grill-with-docs; the user accepted every recommendation, then dropped the length limits ("some data is big"). Terms in the repo's GLOSSARY.md, contract in docs/ASK_THE_KB.md, rules in CLAUDE.md §3.

Deployed 2026-12-01 as main f28b87d. A `kb:ask`-only connection "TBC Pay — Ask the KB" (integration 4ac0eefc-85e5-4152-9a6c-91332fb2dcf3, workspace 5354fe89-5a8e-4631-a34d-d1920ef7531d) was created in the console at the user's request (option b); its key was left in the console dialog for the user to copy — I never read it.

Then the user asked for generate/regenerate of the key on the workspace page: decided superadmin ONLY (not the owner), KB tab sub-tab "Ask the KB", regenerate keeps the old key 24 h + "Stop the old key now", reuse the existing connection. Deployed 2026-12-01 as 5d360eb.

2026-12-02: the user asked why the key needs a tenant id too ("one token should be enough") and said do it: `X-CQ-Tenant` became OPTIONAL for a kb:ask-only key with exactly one active grant (`chat_credentials._RESOLVE_SOLE_SQL`); chat-bot keys still require it. The TBC Pay side then needs only baseUrl + key.

2026-12-07: the user asked for the AI summary (Reply + Operator steps) to be switchable per workspace by the tenant admin (owner); asked what the operator should get when it is off, chose **"only the found passages"** (no AI call, no Reply, no steps). Built as `kb_ask_settings.summary_enabled` + `GET/PUT /kb/ask/settings` + KB tab card AskSummary; `done` now carries `summary`, new outcome `passages`, sources carry `text`. Contract change is additive: the TBCPAY session still has to be told (not yet sent as of writing).

**Why:** the user said where TBC Pay keeps the key in Yii2 params is for the TBCPAY session to decide ("it knows better where those credentials are stored").

**How to apply:** the TBCPAY session is a saved Claude Desktop session (local_076fb159-4d98-4312-83bb-37930cee9c61, project C:\Users\NIKA\PhpstormProjects\tbcpay). ListAgents does NOT show it while it is not running — find it with the ccd_session_mgmt list_sessions tool and message it by its local_ id (that starts it). On 2026-12-01 it was sent the full handover (docs/ASK_THE_KB_CLIENT_PROMPT.md, below the line) and asked to reply with a plan (panel placement, params file/names, SSE relay). See [[prod-deploy]], [[llm-chokepoint]].
