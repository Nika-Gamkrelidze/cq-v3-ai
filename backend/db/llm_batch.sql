-- Batch mode for AI calls (services/llm_batch.py, docs/BULK_ANALYSIS.md).
--
-- A bulk run in Economy mode does not call the model live: each `llm.call_tool` inside it
-- becomes a stored REQUEST, submitted with others as one provider batch (half price, answered
-- within 24 h). The request row is the memory that survives a restart: its `request_key` is a
-- hash of the exact request, so an analyser that runs again finds its stored answer (done) or its
-- request still in a batch — never paying twice. No API key is stored anywhere here: the key is
-- resolved again for the workspace when a batch is submitted or read.
-- Idempotent: applied on every api start by services/migrate.py, BEFORE pricing.sql (which
-- reads llm_usage.batch).

CREATE TABLE IF NOT EXISTS llm_batches (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id         uuid NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    provider          text NOT NULL,
    provider_batch_id text NOT NULL,
    -- submitted | ended (answers stored) | failed
    status            text NOT NULL DEFAULT 'submitted',
    request_count     integer NOT NULL DEFAULT 0,
    error             text NULL,
    created_at        timestamptz NOT NULL DEFAULT now(),
    last_polled_at    timestamptz NULL,
    ended_at          timestamptz NULL
);

CREATE INDEX IF NOT EXISTS llm_batches_open ON llm_batches (status, last_polled_at);

CREATE TABLE IF NOT EXISTS llm_batch_requests (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    request_key    text NOT NULL UNIQUE,
    client_id      uuid NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    -- What the usage row will say (llm.py::_record), captured when the request was made: the
    -- answer is recorded later, by the worker, outside the request that caused it.
    job_id         uuid NULL,
    summary_id     uuid NULL,
    feature        text NOT NULL,
    actor          text NULL,
    provider       text NOT NULL,
    connection_id  uuid NULL,
    byo            boolean NOT NULL DEFAULT false,
    model          text NOT NULL,
    tool_name      text NOT NULL,
    max_tokens     integer NOT NULL,
    -- The Messages API request, exactly as a live call would send it (no key).
    params         jsonb NOT NULL,
    -- queued | submitted | done | error
    status         text NOT NULL DEFAULT 'queued',
    batch_id       uuid NULL REFERENCES llm_batches(id) ON DELETE SET NULL,
    -- Failed attempts to submit it; after llm_batch.MAX_SUBMIT_ATTEMPTS it fails instead of
    -- holding its whole workspace's queue on a batch the provider will never accept.
    submit_attempts integer NOT NULL DEFAULT 0,
    -- {input, stop_reason, usage, model} when done.
    result         jsonb NULL,
    error          text NULL,
    created_at     timestamptz NOT NULL DEFAULT now(),
    submitted_at   timestamptz NULL,
    done_at        timestamptz NULL
);

CREATE INDEX IF NOT EXISTS llm_batch_requests_queued
    ON llm_batch_requests (client_id, created_at) WHERE status = 'queued';
CREATE INDEX IF NOT EXISTS llm_batch_requests_batch ON llm_batch_requests (batch_id);
CREATE INDEX IF NOT EXISTS llm_batch_requests_job ON llm_batch_requests (job_id);

-- A call answered through a provider batch: costed at the price row's batch discount
-- (pricing.sql::usage_price).
ALTER TABLE llm_usage ADD COLUMN IF NOT EXISTS batch boolean NOT NULL DEFAULT false;
ALTER TABLE llm_batch_requests ADD COLUMN IF NOT EXISTS submit_attempts integer NOT NULL DEFAULT 0;
