-- CQ v3 AI — per-workspace answer engine for the public bot (idempotent; applied on API startup).
--
-- A workspace's public bot (POST /v1/chat/answer) is answered by CQ's own pipeline unless a row
-- here names another engine and is enabled. Today the only other engine is Briano (briano.ai),
-- an insurer's customer-service agent reached over its own REST + WebSocket API. CQ still runs
-- its off switches, "get me a human" escalation, AI disclosure, hand-over summary, output checks
-- and metering around it (services/chat.py `run_answer`, services/chat_engine.py).
--
-- Superadmin-only data: the row holds a third party's access token (sealed by services/secrets.py,
-- never returned by any route) and decides who speaks to members of the public. No tenant route
-- and no chat integration key reads or writes it.
--
-- The per-conversation Briano thread is NOT here: it lives in chat_conversations.metadata->'engine'
-- (services/chat_engine_store.py), so a GDPR purge of the conversation removes it too.
CREATE TABLE IF NOT EXISTS chat_engines (
    client_id uuid PRIMARY KEY REFERENCES clients(id) ON DELETE CASCADE,
    engine text NOT NULL DEFAULT 'cq',              -- cq | briano
    enabled boolean NOT NULL DEFAULT false,         -- false = configured, not answering yet
    base_url text,                                  -- REST base (https://)
    ws_base_url text,                               -- WebSocket base (wss://)
    provider text,                                  -- the provider value bound to the token
    token_enc text,                                 -- sealed enc:v1:…; NULL = no token stored
    token_hint text,                                -- last 4 characters, for display only
    settings jsonb NOT NULL DEFAULT '{}'::jsonb,    -- timeout, locale, output policy
    updated_at timestamptz NOT NULL DEFAULT now(),
    updated_by text
);
