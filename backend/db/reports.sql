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

-- ---------------------------------------------------------------------------
-- 2026-12-08 redesign: every analysis setting lives in the report widget; the tenant's system
-- only sends metadata and the audio of the calls IT picked (docs/REPORTS.md §1, services/intake.py)
-- ---------------------------------------------------------------------------
-- Bulk audio: 7..90 days, no "forever" (media.MAX_DAYS). Old rows are brought into range, then
-- the old 0..3650 check is replaced.
UPDATE bulk_settings SET audio_days = 90 WHERE audio_days = 0 OR audio_days > 90;
UPDATE bulk_settings SET audio_days = 7 WHERE audio_days BETWEEN 1 AND 6;
ALTER TABLE bulk_settings DROP CONSTRAINT IF EXISTS bulk_settings_audio_days_check;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'bulk_settings_audio_days_range') THEN
        ALTER TABLE bulk_settings ADD CONSTRAINT bulk_settings_audio_days_range
            CHECK (audio_days >= 7 AND audio_days <= 90);
    END IF;
END $$;

-- The tenant marks the calls it picked for analysis; their audio follows (POST /v1/calls/audio).
-- A picked call with no audio within 7 days is listed by GET /v1/calls/missing.
ALTER TABLE call_meta ADD COLUMN IF NOT EXISTS picked boolean NOT NULL DEFAULT false;

-- A day the tenant's system says it has sent completely (PUT /v1/calls/days/{day}).
CREATE TABLE IF NOT EXISTS call_days (
    client_id   uuid NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    day         date NOT NULL,                 -- Tbilisi date of the calls
    calls       integer NOT NULL DEFAULT 0,    -- as the tenant counted them
    picked      integer NOT NULL DEFAULT 0,
    received_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (client_id, day)
);

-- The widget's analysis settings for the calls a tenant's system sends. No row = the defaults
-- (decided 2026-12-08: Economy, tone + score, at most 300 calls a day).
CREATE TABLE IF NOT EXISTS report_settings (
    client_id   uuid PRIMARY KEY REFERENCES clients(id) ON DELETE CASCADE,
    checks      text[] NOT NULL DEFAULT ARRAY['semantic', 'score']::text[],
    mode        text NOT NULL DEFAULT 'economy',
    daily_max   integer NOT NULL DEFAULT 300 CHECK (daily_max >= 0 AND daily_max <= 5000),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    updated_by  text NULL
);

-- Who changed what in the widget: settings, the rubric, a re-score. `actor` is the name the
-- tenant's server put in the link (or "CQ superadmin").
CREATE TABLE IF NOT EXISTS report_changes (
    id         bigserial PRIMARY KEY,
    client_id  uuid NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    at         timestamptz NOT NULL DEFAULT now(),
    actor      text NULL,
    what       text NOT NULL,                  -- settings | rubric | rescore
    detail     jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS report_changes_client ON report_changes (client_id, at DESC);

-- Intake runs: one bulk run per workspace per Tbilisi day of arrival, created by the first file
-- of that day (origin 'intake'); a re-score is a run of origin 'rescore'.
ALTER TABLE bulk_runs ADD COLUMN IF NOT EXISTS intake_day date NULL;
CREATE UNIQUE INDEX IF NOT EXISTS bulk_runs_intake_day ON bulk_runs (client_id, intake_day)
    WHERE origin = 'intake';
-- A day the tenant's system sends again (`backfill_day` on POST /v1/calls/audio) gets a run of its
-- own: origin 'intake' too, intake_day NULL (so it never touches the arrival day's run or its
-- maximum) and the CALLS' day here.
ALTER TABLE bulk_runs ADD COLUMN IF NOT EXISTS backfill_day date NULL;
CREATE INDEX IF NOT EXISTS bulk_runs_backfill_day ON bulk_runs (client_id, backfill_day)
    WHERE backfill_day IS NOT NULL;
-- Finding a call's intake file by the tenant's reference.
CREATE INDEX IF NOT EXISTS bulk_items_ref ON bulk_items (client_id, external_ref)
    WHERE external_ref IS NOT NULL;
