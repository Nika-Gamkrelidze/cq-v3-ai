-- Bulk analysis (services/bulk.py, routers/bulk.py, docs/BULK_ANALYSIS.md).
--
-- A run belongs to one workspace: a mode (economy = the AI work through the provider's half-price
-- batch, now = live at the normal price), the checks every file gets, and its files. Each file is
-- an ordinary recording (audio_jobs, batch_id = the run) so its results land in History exactly
-- like a hand-run one; the item row only says how far the run got with it and how each check
-- went. cq-worker runs the files; nothing here holds an API key.
-- Idempotent: applied on every api start by services/migrate.py.

CREATE TABLE IF NOT EXISTS bulk_runs (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id    uuid NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    name         text NULL,
    -- economy | now
    mode         text NOT NULL,
    -- ⊆ factcheck, semantic, summary, crm, score — fixed when the run is created.
    checks       text[] NOT NULL,
    -- open (files being added) | running | done | cancelled
    status       text NOT NULL DEFAULT 'open',
    -- Who started it: the tenant login (NULL for an API key or the operator) and a display name.
    user_id      uuid NULL,
    role         text NULL,
    created_by   text NULL,
    -- How the run was created: workspace | api
    origin       text NOT NULL DEFAULT 'workspace',
    created_at   timestamptz NOT NULL DEFAULT now(),
    started_at   timestamptz NULL,
    finished_at  timestamptz NULL
);

CREATE INDEX IF NOT EXISTS bulk_runs_client_created ON bulk_runs (client_id, created_at DESC);
CREATE INDEX IF NOT EXISTS bulk_runs_running ON bulk_runs (status) WHERE status = 'running';

CREATE TABLE IF NOT EXISTS bulk_items (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id       uuid NOT NULL REFERENCES bulk_runs(id) ON DELETE CASCADE,
    client_id    uuid NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    job_id       uuid NULL REFERENCES audio_jobs(id) ON DELETE SET NULL,
    filename     text NOT NULL,
    size_bytes   bigint NOT NULL DEFAULT 0,
    -- The caller's own reference for this file (partner API), echoed back.
    external_ref text NULL,
    -- queued | transcribing | checking | done | error (transcription failed)
    status       text NOT NULL DEFAULT 'queued',
    -- {check: {status: running|done|error|skipped, error?, summary_id?, crm_result_id?}}
    checks       jsonb NOT NULL DEFAULT '{}'::jsonb,
    error        text NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    started_at   timestamptz NULL,
    finished_at  timestamptz NULL
);

CREATE INDEX IF NOT EXISTS bulk_items_run ON bulk_items (run_id, created_at);
CREATE INDEX IF NOT EXISTS bulk_items_open ON bulk_items (status)
    WHERE status IN ('queued', 'transcribing', 'checking');
