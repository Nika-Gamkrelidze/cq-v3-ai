---
name: bulk-analysis
description: "Bulk analysis at the AI provider's batch price — built and deployed 2026-12-02 (main 7921c8d); IRAO is the first API client; design in docs/BULK_ANALYSIS.md"
metadata:
  node_type: memory
  type: project
  originSessionId: 643ca626-34ea-486b-87bc-f82e8022ca9e
  modified: 2026-12-02T06:35:13.864Z
---

On 2026-12-02 the user asked for bulk sending of audio for every analysis because "bulk costs less". Only the partner API's `/v1/analyses/batch` existed (live, full price, no summary/CRM).

The user said "yes to all" to four recommendations: workspace page + partner API; Economy (Anthropic Message Batches, 50 % off AI text, within 24 h) and Now (live); the customer's bill follows our cost plus the usual markup; the same plan units per check as the workbench.

Built the same day in four parts: `services/llm_batch.py` (batch scope at the `llm.call_tool` seam, requests stored by hash so a restart never pays twice, worker duties batch_flush/batch_poll), `ai_prices.batch_discount_pct` + `llm_usage.batch` in pricing, `services/bulk.py` + `routers/bulk.py` (/bulk and /v1/bulk, worker duty bulk_tick), workspace tab BulkTab.tsx.

**Why:** the batch discount applies only to AI text tokens; transcription costs the same.

**How to apply:** follow-ups not built in v1 — OpenAI/Gemini batch, the voice half of tone, no real Anthropic batch run yet (tests use a fake provider). Local DB tests on this Windows machine drop connections through Docker port forwarding; run them in a Linux container on a docker network with the DB (see [[local-toolchain-windows]]). See [[llm-chokepoint]], [[prod-deploy]].

Deployed 2026-12-02: main 7921c8d (feature) + ca934e8 (docs: an API key reads results at `GET /recordings/{job_id}`, `/summaries/{summary_id}`, `/recordings/{job_id}/crm`; `/v1/jobs` lacks `semantic`). The worker duties batch_flush / batch_poll / bulk_tick show in worker_heartbeat.

First client: the **Irao** session (Yii2 PHP project at C:/Users/NIKA/PhpstormProjects/irao, newirao.communiq.ge) was asked the same day to build the connection with the IRAO workspace's X-API-Key (slug `irao`). On that day the IRAO workspace had 0 KB documents (so `factcheck` → 409), an active rubric, and no CRM form of its own (it uses the default). Questions from that side come to the cq-v3-ai session.
