---
name: llm-chokepoint
description: All Claude traffic in cq-v3-ai must go through services/llm.py — tenant AI overrides and usage attribution are applied only there
metadata: 
  node_type: memory
  type: project
  originSessionId: 643ca626-34ea-486b-87bc-f82e8022ca9e
  modified: 2026-09-05T23:02:52.285Z
---

In cq-v3-ai, `services/llm.py` (`call_tool` and `stream_text`) is the ONLY way to reach
Anthropic. Two policies are applied there and nowhere else:

- **`ai_config.overlay(client_id, api_key, model)`** — swaps in a tenant's own model / key /
  base_url. New AI code that builds its own `anthropic.AsyncAnthropic` would silently ignore
  every tenant's configuration while appearing to work.
- **`attribution.current()`** — the ContextVar-supplied `actor` and `job_id` on the
  `llm_usage` row. Set in three places: `auth.resolve_principal` (via `_remember`, on every
  return path), `analysis.create_job`, and `recordings._load`.

**Why ambient rather than parameters:** ~15 call sites sit several frames below the request;
threading two arguments through all of them means any forgotten site records an unattributed
row that looks identical to a correct one.

`llm._record` is fire-and-forget AND is called from an `except` handler, so a signature
mismatch there replaces the real API error with a TypeError and takes every forced-tool
feature down at once. That actually shipped (commit a9bba6a, live until d08ab96).
`backend/tests/test_llm_usage_record.py` now guards it statically.

Related: [[prod-deploy]]
