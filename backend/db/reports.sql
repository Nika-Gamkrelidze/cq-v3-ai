-- Call reports (docs/REPORTS.md; services/call_meta.py, services/reports.py, services/report_auth.py).
--
-- `call_meta` is what a tenant's own system knows about a call — operator, queue, direction, start
-- time, duration, and ANY other field (CRM included) in `fields`, stored exactly as sent. One row
-- per (workspace, the tenant's call id). It is written by `POST /v1/calls/meta` (many calls at once,
-- also calls CQ never analyses) and by the `meta` field of a bulk file, and points at the analysed
-- recording when there is one (`job_id`). The embedded report reads it beside audio_jobs.
-- Idempotent: applied on every api start by services/migrate.py.

CREATE TABLE IF NOT EXISTS call_meta (
    client_id       uuid NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    external_ref    text NOT NULL,
    operator_id     text NULL,
    operator_name   text NULL,
    queue           text NULL,
    queue_name      text NULL,
    direction       text NULL,              -- in | out
    call_started_at timestamptz NULL,
    duration_s      integer NULL,
    fields          jsonb NOT NULL DEFAULT '{}'::jsonb,
    -- The analysed recording of this call (the newest one when it was analysed twice).
    job_id          uuid NULL REFERENCES audio_jobs(id) ON DELETE SET NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (client_id, external_ref)
);

CREATE INDEX IF NOT EXISTS call_meta_started ON call_meta (client_id, call_started_at);
CREATE INDEX IF NOT EXISTS call_meta_operator ON call_meta (client_id, operator_id);
CREATE INDEX IF NOT EXISTS call_meta_job ON call_meta (job_id) WHERE job_id IS NOT NULL;

-- One-time report links (`POST /v1/reports/links`): a link's nonce is written here when it is
-- used, so it opens a report once. Rows older than a day are deleted on the next use.
CREATE TABLE IF NOT EXISTS report_link_uses (
    nonce     text PRIMARY KEY,
    client_id uuid NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    used_at   timestamptz NOT NULL DEFAULT now()
);

-- How long the AUDIO of a bulk-analysed call is kept (decided 2026-12-07: 90 days; transcripts,
-- scores and metadata stay). 0 = forever. Applied when the file is added (audio_jobs.purge_after);
-- the worker's retention_purge then deletes only the file for a workspace's recording.
CREATE TABLE IF NOT EXISTS bulk_settings (
    client_id   uuid PRIMARY KEY REFERENCES clients(id) ON DELETE CASCADE,
    audio_days  integer NOT NULL DEFAULT 90 CHECK (audio_days >= 0 AND audio_days <= 3650),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    updated_by  text NULL
);
