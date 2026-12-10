-- visitors.sql: who spent what from where (2026-12-10).
--
-- The owner asked for three things at once: limits on what an anonymous visitor can cost, the
-- address of anonymous and registered users on record, and each one's tokens and dollar cost.
-- All three need the same missing fact: an AI usage row said "anonymous" and nothing else, so
-- every visitor on earth added up to one number.
--
--   * llm_usage.client_ip   the address the request arrived from (auth.client_ip), for every
--                           request-driven call; NULL for worker-driven ones (bulk, batch).
--   * app_users.signup_ip / last_login_ip, and user_logins: one row per sign-up and sign-in.
--   * anon_ip_rules         an operator's rule for one address: blocked, or its own limits.
--
-- Addresses are personal data. services/visitors.purge_ips erases them after 90 days
-- (visitors.IP_KEEP_DAYS, the owner's decision); tokens and cost stay for the totals.
-- Idempotent, applied by migrate.py BEFORE pricing.sql (which must stay last).

ALTER TABLE llm_usage ADD COLUMN IF NOT EXISTS client_ip text;

-- One visitor's spend today (the per-address caps) and the visitors list.
CREATE INDEX IF NOT EXISTS idx_llm_usage_anon_ip
    ON llm_usage (client_ip, created_at DESC) WHERE actor = 'anonymous';
-- Every visitor's spend today (the total cap).
CREATE INDEX IF NOT EXISTS idx_llm_usage_anon_at
    ON llm_usage (created_at) WHERE actor = 'anonymous';
-- One registered account's spend (the Users tab).
CREATE INDEX IF NOT EXISTS idx_llm_usage_user_actor
    ON llm_usage (actor, created_at DESC) WHERE actor LIKE 'user:%';
-- The 90-day erase: only rows that still carry an address.
CREATE INDEX IF NOT EXISTS idx_llm_usage_ip_at
    ON llm_usage (created_at) WHERE client_ip IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_audio_jobs_ip_at
    ON audio_jobs (created_at) WHERE client_ip IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_tts_requests_ip_at
    ON tts_requests (created_at) WHERE client_ip IS NOT NULL;

-- How long the generated clip plays, measured from the MP3 (speech_limits.mp3_seconds). It is
-- what the anonymous "minutes of speech a day" limit adds up, and what the deployment's own
-- characters-per-second rate is measured from. NULL = made before this column, or not an MP3.
ALTER TABLE tts_requests ADD COLUMN IF NOT EXISTS audio_seconds real;

ALTER TABLE app_users ADD COLUMN IF NOT EXISTS signup_ip     text;
ALTER TABLE app_users ADD COLUMN IF NOT EXISTS last_login_ip text;

-- No foreign key to app_users, like every other user_id column (db/workbench.sql): deleting an
-- account must not need this table, and the 90-day erase removes the rows anyway.
CREATE TABLE IF NOT EXISTS user_logins (
    id         bigserial PRIMARY KEY,
    user_id    uuid NOT NULL,
    kind       text NOT NULL DEFAULT 'login',      -- 'signup' | 'login'
    ip         text,
    user_agent text,
    at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_user_logins_user ON user_logins (user_id, at DESC);
CREATE INDEX IF NOT EXISTS idx_user_logins_at   ON user_logins (at);

-- `limits` holds only the keys the operator set for this address (visitors.RULE_LIMIT_KEYS);
-- a key that is absent means "the anonymous tier's value". An operator's rule is kept until
-- the operator removes it: it is their decision about an address, not a visitor's trace.
CREATE TABLE IF NOT EXISTS anon_ip_rules (
    ip         text PRIMARY KEY,
    blocked    boolean NOT NULL DEFAULT false,
    limits     jsonb   NOT NULL DEFAULT '{}'::jsonb,
    note       text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
