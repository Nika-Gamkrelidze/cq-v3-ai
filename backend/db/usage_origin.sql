-- usage_origin.sql: where an AI call came from, and which bulk run it belonged to (2026-12-23).
--
-- The owner wants the real cost of each feature, split by how the work arrived: a person in the
-- workspace, the workspace API, an operator, an anonymous visitor, a chat connection (bot,
-- copilot, Ask the KB), a bulk run (Now or Economy), the report's nightly intake or its
-- rescore, or the worker with no request at all. `origin` says which; `run_id` names the
-- bulk run (bulk_runs.id, intake and rescore runs included) so one run or intake day can be
-- picked and costed on its own.
--
-- Written by llm._record from the request context (attribution.set_origin / set_run). Rows
-- that predate this get a best guess below; what cannot be told is 'unknown', never NULL, so
-- the backfill UPDATEs only ever scan rows that are still NULL (the partial index).
-- Idempotent; applied by migrate.py BEFORE pricing.sql (which must stay last).

ALTER TABLE llm_usage ADD COLUMN IF NOT EXISTS origin text;
ALTER TABLE llm_usage ADD COLUMN IF NOT EXISTS run_id uuid;
ALTER TABLE llm_batch_requests ADD COLUMN IF NOT EXISTS origin text;
ALTER TABLE llm_batch_requests ADD COLUMN IF NOT EXISTS run_id uuid;

CREATE INDEX IF NOT EXISTS idx_llm_usage_run ON llm_usage (run_id) WHERE run_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_llm_usage_origin_at ON llm_usage (origin, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_llm_usage_origin_todo ON llm_usage (created_at) WHERE origin IS NULL;

-- 1. A recording that went through a bulk run: the run, and the way it was run.
UPDATE llm_usage u
   SET run_id = i.run_id,
       origin = CASE r.origin WHEN 'intake' THEN 'report_intake'
                              WHEN 'rescore' THEN 'report_rescore'
                              ELSE CASE WHEN r.mode = 'economy' THEN 'bulk_economy' ELSE 'bulk_now' END END
  FROM bulk_items i JOIN bulk_runs r ON r.id = i.run_id
 WHERE u.origin IS NULL AND u.job_id = i.job_id AND u.client_id = i.client_id;

-- 2. Everything else, from who made the call.
UPDATE llm_usage SET origin = CASE
        WHEN batch                           THEN 'bulk_economy'
        WHEN actor = 'anonymous'             THEN 'public'
        WHEN actor IN ('superadmin', 'tenant:superadmin') THEN 'operator'
        WHEN actor LIKE 'integration:%'      THEN 'bot'
        WHEN actor = 'tenant:apikey'         THEN 'api'
        WHEN actor LIKE 'tenant:%' OR actor LIKE 'user:%' THEN 'app'
        WHEN actor IS NULL                   THEN 'background'
        ELSE 'unknown' END
 WHERE origin IS NULL;
