-- Ask the KB: an operator's own question to the workspace's knowledge base
-- (services/kb_ask.py, routers/kb_ask.py, GLOSSARY.md "Ask the KB").
--
-- One row per question. The question is stored MASKED (personal IDs, card numbers and IBANs are
-- replaced before the model or this table sees them) and for 30 days only (cq-worker's
-- retention_purge). The answer itself is not stored: the row exists to show the workspace which
-- questions its knowledge base could not answer, and to carry the operator's 👍/👎 and "copied".
-- The conversation is never stored either — the caller sends the last few exchanges itself.
-- Idempotent: applied on every api start by services/migrate.py.

CREATE TABLE IF NOT EXISTS kb_ask_questions (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    client_id        uuid NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    integration_id   uuid NULL,
    -- The caller's anonymous operator id, hashed: an id from the contact-centre system is
    -- theirs, not ours, and this table outlives nothing but it still should not hold it raw.
    operator_ref     text NULL,
    question         text NOT NULL,
    -- Lower-cased, whitespace-collapsed question: groups repeats on the Unanswered list.
    question_key     text NOT NULL,
    language         text NULL,
    -- answered | not_found | conflict | truncated | error | passages (AI summary switched off)
    outcome          text NOT NULL,
    source_documents uuid[] NOT NULL DEFAULT '{}',
    vote             smallint NULL CHECK (vote IN (-1, 1)),
    copied           boolean NOT NULL DEFAULT false,
    latency_ms       integer NULL,
    created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS kb_ask_questions_client_created
    ON kb_ask_questions (client_id, created_at DESC);
CREATE INDEX IF NOT EXISTS kb_ask_questions_created
    ON kb_ask_questions (created_at);

-- When the first words of the Reply went out, ms after the question arrived (2026-12-02). The
-- operator reads from this moment, not from `latency_ms` (the whole answer): it is the number
-- the "very fast" requirement is about. NULL when no Reply was streamed (not found, conflict,
-- an error, or a provider that sends the answer in one piece).
ALTER TABLE kb_ask_questions ADD COLUMN IF NOT EXISTS first_reply_ms integer NULL;

-- The workspace's switch for the AI summary (2026-12-07; services/kb_ask.py, KB tab → Ask the KB).
-- No row = on. Off: Ask the KB calls no model and returns the found passages themselves
-- (outcome 'passages'), so nothing an AI wrote reaches a customer from this workspace.
CREATE TABLE IF NOT EXISTS kb_ask_settings (
    client_id       uuid PRIMARY KEY REFERENCES clients(id) ON DELETE CASCADE,
    summary_enabled boolean NOT NULL DEFAULT true,
    updated_at      timestamptz NOT NULL DEFAULT now(),
    updated_by      text NULL
);
