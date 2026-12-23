"""Persistence for the conversational-AI tables (chat_conversations, chat_turns,
copilot_suggestions, copilot_feedback, chat_configs), tenant-scoped by client_id.

Every function here takes `client_id` first and every statement filters on it. That is
not a style preference: the chat site is a single integration acting for many tenants,
so the tenant is chosen per request (X-CQ-Tenant, verified against integration_grants)
rather than being implied by the credential. A query that forgets the filter would not
fail loudly — it would quietly answer one bank's customer out of another bank's KB.
The DB backstops us with composite FKs on (conversation_id, client_id) and
(turn_id, client_id), but those only catch a mismatched pair, never a missing WHERE.

Idempotency is a first-class concern rather than an afterthought: the chat site retries,
and a retried send must not double-run an LLM turn or double-count a suggestion. The
partial unique indexes in db/chat.sql — (client_id, turn_ref), (client_id, idempotency_key),
(client_id, suggest_ref) — are the arbiter; every write here is `ON CONFLICT DO NOTHING`
followed by a read, and reports `is_new=False` on replay so callers can skip the work.

asyncpg hands back jsonb as `str` unless a codec is registered (the house workaround, see
settings_store._load_key), so this module decodes on read and json.dumps on write, always.
"""
import copy
import json
import logging
import re
import time
import uuid
from datetime import datetime, timezone

import asyncpg

from ..config import settings as config_settings
from ..db import pool
from . import chat_copy, chat_hours, settings_store

log = logging.getLogger("cq")

# The code floor under every chat config: the operator's stored default (see
# get_default_chat_config) lays over this, and a tenant's own row lays over that. Centralised
# here on purpose: gate() and the routers both read min_score/min_hits, and two independently
# invented default sets would mean the refusal threshold silently differs between the copilot
# and the public autopilot. autopilot_enabled stays False — a model speaking to an end
# customer with no human in the loop is opt-in, per tenant, forever.
CHAT_CONFIG_DEFAULTS: dict = {
    "version": 0,
    "persona": None,
    "greeting": {},
    "refusal_copy": {},
    "languages": ["en", "ka", "ru"],
    "canned": [],
    "autopilot_enabled": False,
    "min_score": 0.35,
    "min_hits": 1,
    "top_k": 8,
    "suggestion_count": 2,
    "settings": {},
    "is_active": False,
}

# How long a suggestion may sit in 'running' before the sweeper calls it dead.
STALE_SUGGESTION_S = 120


def _json(value) -> dict | list:
    """jsonb → python. asyncpg returns jsonb as str with no codec registered."""
    if value is None:
        return {}
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return {}


def _citations_from(retrieval: dict | None) -> list[dict]:
    """Flatten retrieve_ranked() hits into the Turn envelope's citation shape.

    Numbered from 1 because the numbers are what the model cites in prose ("[1]"), and
    what the operator UI renders next to a passage card.
    """
    hits = (retrieval or {}).get("hits") or []
    return [
        {
            "n": i + 1,
            "document_id": str(h.get("document_id") or ""),
            "chunk_id": str(h.get("chunk_id") or ""),
            "title": h.get("title") or "",
            "score": h.get("score"),
        }
        for i, h in enumerate(hits)
    ]


def _grounding_from(retrieval: dict | None, grounded: bool) -> dict:
    r = retrieval or {}
    hits = r.get("hits") or []
    return {
        "grounded": bool(grounded),
        "method": r.get("method") or "none",
        "top_score": r.get("top_score"),
        "hit_count": len(hits),
        "kb_present": bool(r.get("kb_present")),
    }


# ---------------------------------------------------------------------------
# Conversations
# ---------------------------------------------------------------------------
async def upsert_conversation(
    client_id: str,
    external_ref: str,
    *,
    channel: str = "web",
    locale: str | None = None,
    mode: str = "assist",
    customer_ref: str | None = None,
) -> str:
    """Get-or-create the mirror row for a chat-site thread; returns its uuid.

    The mirror is derived and lossy — the chat site stays the system of record — so an
    upsert only refreshes the cheap descriptive fields. It never resets `state` or
    `mined_through`: those are ours, and clobbering the watermark would make the nightly
    curation miner re-do a tenant's whole day on the next inbound message.
    """
    if not client_id or not external_ref:
        raise ValueError("client_id and external_ref are required")
    async with pool().acquire() as conn:
        return str(await conn.fetchval(
            """
            INSERT INTO chat_conversations
                (client_id, external_ref, channel, locale, end_user_ref, metadata, updated_at)
            VALUES ($1, $2, $3, $4, $5, $6::jsonb, now())
            ON CONFLICT (client_id, external_ref) DO UPDATE SET
                channel      = EXCLUDED.channel,
                locale       = COALESCE(EXCLUDED.locale, chat_conversations.locale),
                end_user_ref = COALESCE(EXCLUDED.end_user_ref, chat_conversations.end_user_ref),
                metadata     = chat_conversations.metadata || EXCLUDED.metadata,
                updated_at   = now()
            RETURNING id
            """,
            client_id, external_ref, channel or "web", locale, customer_ref,
            json.dumps({"mode": mode or "assist"}),
        ))


async def find_conversation(client_id: str, *, external_ref: str | None = None,
                            thread_id: str | None = None) -> dict | None:
    """`{"id", "external_ref", "locale"}` of this workspace's chat, or None (never creates one).

    By our reference, or by the bot's own thread: a bot vendor knows a chat only by the thread it
    gave us, so a hand-over it sends names that. Only the chat's CURRENT thread is stored, so a
    retired one (login or logout, an expired one) finds nothing."""
    async with pool().acquire() as conn:
        if thread_id:
            row = await conn.fetchrow(
                """
                SELECT id, external_ref, locale FROM chat_conversations
                 WHERE client_id = $1::uuid AND metadata->'engine'->>'thread_id' = $2
                 ORDER BY updated_at DESC LIMIT 1
                """, client_id, thread_id)
        else:
            row = await conn.fetchrow(
                "SELECT id, external_ref, locale FROM chat_conversations "
                "WHERE client_id = $1::uuid AND external_ref = $2", client_id, external_ref)
    return ({"id": str(row["id"]), "external_ref": row["external_ref"], "locale": row["locale"]}
            if row else None)


async def set_custom(client_id: str, conversation_id: str, custom: dict) -> None:
    """Replace the conversation's stored custom parameters (`metadata->'custom'`; {} clears).
    The parameters a Briano workspace sends on are already removed (chat_metadata.split)."""
    async with pool().acquire() as conn:
        await conn.execute(
            """
            UPDATE chat_conversations
               SET metadata = CASE WHEN $3::jsonb = '{}'::jsonb
                                   THEN COALESCE(metadata, '{}'::jsonb) - 'custom'
                                   ELSE COALESCE(metadata, '{}'::jsonb)
                                        || jsonb_build_object('custom', $3::jsonb) END,
                   updated_at = now()
             WHERE client_id = $1::uuid AND id = $2::uuid
            """, client_id, conversation_id, json.dumps(custom, ensure_ascii=False))


async def purge_conversation(client_id: str, external_ref: str) -> int:
    """GDPR erase: drop the thread and (by cascade) its turns, suggestions and feedback.

    Scoped by client_id even though external_ref is the chat site's own id — that id is
    only unique *within* a tenant, so an unscoped delete would erase a namesake thread
    belonging to somebody else.
    """
    if not client_id or not external_ref:
        return 0
    async with pool().acquire() as conn:
        res = await conn.execute(
            "DELETE FROM chat_conversations WHERE client_id = $1 AND external_ref = $2",
            client_id, external_ref)
    try:
        return int(res.split()[-1])
    except (ValueError, IndexError):
        return 0


# ---------------------------------------------------------------------------
# Turns
# ---------------------------------------------------------------------------
async def append_turn(
    client_id: str,
    conversation_id: str,
    *,
    turn_ref: str | None = None,
    idempotency_key: str | None = None,
    role: str,
    content: str,
    lang: str | None = None,
    source: str = "live",
    grounded: bool | None = None,
    retrieval: dict | None = None,
) -> tuple[str, bool]:
    """Append one message to the mirror. Returns (turn_id, is_new).

    `is_new=False` means this exact turn was already stored — the caller must NOT re-run
    the pipeline for it. Two independent unique indexes can claim the row (turn_ref, and
    the partial one on idempotency_key), so the INSERT uses a bare `ON CONFLICT DO NOTHING`:
    naming one inference target would let a replay that reuses the other key slip through
    as a duplicate. The follow-up SELECT prefers the idempotency key, because that is the
    identifier the retrying HTTP client actually holds.

    Grounding telemetry is written even when no Claude call happened — that is what makes
    a deterministic refusal auditable and free.
    """
    if not client_id or not conversation_id:
        raise ValueError("client_id and conversation_id are required")
    ref = turn_ref or f"cq-{uuid.uuid4().hex}"
    g = _grounding_from(retrieval, bool(grounded))
    meta = {"source": source or "live"}
    async with pool().acquire() as conn:
        async with conn.transaction():
            new_id = await conn.fetchval(
                """
                INSERT INTO chat_turns
                    (client_id, conversation_id, turn_ref, role, content, locale,
                     grounded, method, top_score, hit_count, citations,
                     idempotency_key, metadata)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::jsonb, $12, $13::jsonb)
                ON CONFLICT DO NOTHING
                RETURNING id
                """,
                client_id, conversation_id, ref, role, content, lang,
                g["grounded"], g["method"], g["top_score"], g["hit_count"],
                json.dumps(_citations_from(retrieval)),
                idempotency_key, json.dumps(meta),
            )
            if new_id is not None:
                # Only a genuinely new message moves the miner's watermark input.
                await conn.execute(
                    """
                    UPDATE chat_conversations SET last_message_at = now(), updated_at = now()
                    WHERE client_id = $1 AND id = $2
                    """,
                    client_id, conversation_id)
                return str(new_id), True
            if idempotency_key:
                existing = await conn.fetchval(
                    "SELECT id FROM chat_turns WHERE client_id = $1 AND idempotency_key = $2",
                    client_id, idempotency_key)
                if existing is not None:
                    return str(existing), False
            existing = await conn.fetchval(
                "SELECT id FROM chat_turns WHERE client_id = $1 AND turn_ref = $2",
                client_id, ref)
    if existing is None:
        # DO NOTHING fired but neither key finds a row: the only way that happens is a
        # constraint we do not know about, so fail loudly rather than return a bogus id.
        raise RuntimeError(f"chat turn {ref} conflicted but could not be re-read")
    return str(existing), False


async def recent_turns(client_id: str, conversation_id: str, limit: int = 8) -> list[dict]:
    """The rolling window handed to the model, oldest-first.

    Fetched newest-first so the LIMIT keeps the *latest* turns, then reversed in python —
    an ORDER BY ASC with a LIMIT would hand back the beginning of the thread instead.
    """
    if not client_id or not conversation_id:
        return []
    async with pool().acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, turn_ref, role, content, locale, grounded, method, top_score,
                   hit_count, citations, metadata, created_at
            FROM chat_turns
            WHERE client_id = $1 AND conversation_id = $2
            ORDER BY created_at DESC, id DESC
            LIMIT $3
            """,
            client_id, conversation_id, max(1, int(limit or 8)))
    out = [
        {
            "id": str(r["id"]),
            "turn_ref": r["turn_ref"],
            "role": r["role"],
            "content": r["content"] or "",
            "lang": r["locale"],
            "grounded": r["grounded"],
            "method": r["method"],
            "top_score": r["top_score"],
            "hit_count": r["hit_count"],
            "citations": _json(r["citations"]) or [],
            "metadata": _json(r["metadata"]) or {},
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
        }
        for r in rows
    ]
    out.reverse()
    return out


async def get_conversation_context(client_id: str, conversation_id: str) -> dict:
    """What the public bot needs about one conversation beyond its turns: the off-topic count
    so far, and the tenant's name and industry for the triage prompt.

    One statement, filtered on the conversation's client_id; `clients` is reached only through
    that same column, so the JOIN cannot land on another tenant's row. A missing conversation
    is not an error — it reads as a fresh conversation of an unnamed business.
    """
    out = {"off_topic_count": 0, "business_name": None, "industry": None, "custom": {}}
    if not client_id or not conversation_id:
        return out
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT cv.metadata, cl.name, cl.industry
            FROM chat_conversations cv JOIN clients cl ON cl.id = cv.client_id
            WHERE cv.client_id = $1 AND cv.id = $2
            """,
            client_id, conversation_id)
    if not row:
        return out
    meta = _json(row["metadata"]) or {}
    try:
        out["off_topic_count"] = max(0, int(meta.get("off_topic_count") or 0))
    except (TypeError, ValueError, AttributeError):
        pass
    out["business_name"] = row["name"]
    out["industry"] = row["industry"]
    custom = meta.get("custom")
    out["custom"] = custom if isinstance(custom, dict) else {}
    return out


async def set_off_topic_count(client_id: str, conversation_id: str, count: int) -> None:
    """Record a conversation's off-topic count in `chat_conversations.metadata`.

    The absolute value the engine computed rather than an increment: the chat site serialises
    turns per conversation, and a replayed answer hands back its stored envelope without running
    the engine again, so a turn is counted once either way. `upsert_conversation` merges metadata
    with `||` and never writes this key, so an inbound message cannot reset it.
    """
    if not client_id or not conversation_id:
        return
    async with pool().acquire() as conn:
        await conn.execute(
            """
            UPDATE chat_conversations
               SET metadata = COALESCE(metadata, '{}'::jsonb)
                              || jsonb_build_object('off_topic_count', $3::integer),
                   updated_at = now()
             WHERE client_id = $1 AND id = $2
            """,
            client_id, conversation_id, max(0, int(count)))


# ---------------------------------------------------------------------------
# Copilot suggestions
# ---------------------------------------------------------------------------
async def claim_suggestion(
    client_id: str,
    suggest_ref: str,
    conversation_id: str,
    turn_id: str | None = None,
    *,
    locale: str | None = None,
    mode: str | None = None,
    integration_id: str | None = None,
) -> tuple[str, bool]:
    """Stake the 'running' row for a generation. Returns (id, is_new).

    This is the concurrency guard, not a bookkeeping insert: `is_new=False` means another
    worker (or a retried request) already owns this suggest_ref, and this caller must not
    start a second Claude generation for it.

    `locale`/`mode`/`integration_id` are stored because the row is the ONLY thing a later
    `GET /stream` (or a `regenerate`) has to reconstruct the request from — the HTTP call that
    supplied them is long gone by then, and a generation that has to guess the caller's
    language is a generation in the wrong language.
    """
    if not client_id or not suggest_ref:
        raise ValueError("client_id and suggest_ref are required")
    async with pool().acquire() as conn:
        new_id = await conn.fetchval(
            """
            INSERT INTO copilot_suggestions
                (client_id, suggest_ref, conversation_id, turn_id, state,
                 locale, mode, integration_id)
            VALUES ($1, $2, $3, $4, 'running', $5, $6, $7)
            ON CONFLICT (client_id, suggest_ref) DO NOTHING
            RETURNING id
            """,
            client_id, suggest_ref, conversation_id, turn_id,
            locale, mode, integration_id)
        if new_id is not None:
            return str(new_id), True
        existing = await conn.fetchval(
            "SELECT id FROM copilot_suggestions WHERE client_id = $1 AND suggest_ref = $2",
            client_id, suggest_ref)
    if existing is None:
        raise RuntimeError(f"suggestion {suggest_ref} conflicted but could not be re-read")
    return str(existing), False


async def finish_suggestion(
    client_id: str,
    suggest_ref: str,
    *,
    envelope: dict,
    state: str = "ready",
    latency_ms: int | None = None,
) -> None:
    """Land a completed generation. `state` is 'ready' or 'refused' (a refusal is a
    successful, deliberate outcome — the gate declined before any Claude call, and the
    row still carries its grounding so the refusal is auditable).

    The envelope the engine built is stored WHOLE and the indexed columns are projected out
    of it, rather than each caller assembling both halves. That is what makes the three read
    paths (blocking GET, SSE replay, live `done`) return the same bytes: there is one
    producer of a Turn object — `chat.build_turn_envelope` — and this function only files it.
    Reconstructing an envelope from the columns instead would silently drop the fields no
    column exists for (turn_ref, conversation_ref, channel, locale, reason, reply).

    The end-to-end latency is folded into `stages` rather than getting its own column:
    stages is already the per-phase timing blob the ADR's latency budget is tuned from,
    and one shape beats two places to look.
    """
    if not client_id or not suggest_ref:
        raise ValueError("client_id and suggest_ref are required")
    env = dict(envelope or {})
    usage = env.get("usage") or {}
    st = dict(usage.get("latency_ms") or {})
    if latency_ms is not None:
        st["total_ms"] = int(latency_ms)
    async with pool().acquire() as conn:
        await conn.execute(
            """
            UPDATE copilot_suggestions
               SET state = $3, tier1 = $4::jsonb, suggestions = $5::jsonb,
                   citations = $6::jsonb, grounding = $7::jsonb, handoff = $8::jsonb,
                   stages = $9::jsonb, envelope = $10::jsonb,
                   model = $11, error = NULL, completed_at = now()
             WHERE client_id = $1 AND suggest_ref = $2
            """,
            client_id, suggest_ref, state,
            json.dumps(env.get("tier1") or []),
            json.dumps(env.get("suggestions") or []),
            json.dumps(env.get("citations") or []),
            json.dumps(env.get("grounding") or {}),
            json.dumps(env.get("handoff") or {}),
            json.dumps(st), json.dumps(env),
            usage.get("model"),
        )


async def fail_suggestion(client_id: str, suggest_ref: str, error: str) -> None:
    """Terminal failure. Only a 'running' row is moved, so a late-arriving error from a
    retried worker cannot overwrite an answer that already landed."""
    if not client_id or not suggest_ref:
        return
    async with pool().acquire() as conn:
        await conn.execute(
            """
            UPDATE copilot_suggestions
               SET state = 'error', error = $3, completed_at = now()
             WHERE client_id = $1 AND suggest_ref = $2 AND state = 'running'
            """,
            client_id, suggest_ref, (error or "")[:2000])


async def get_suggestion(client_id: str, suggest_ref: str) -> dict | None:
    """The warm path: one indexed SELECT on (client_id, suggest_ref)."""
    if not client_id or not suggest_ref:
        return None
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT id, client_id, conversation_id, turn_id, suggest_ref, state, grounding,
                   tier1, suggestions, citations, handoff, stages, envelope, model, error,
                   locale, mode, integration_id, created_at, completed_at
            FROM copilot_suggestions
            WHERE client_id = $1 AND suggest_ref = $2
            """,
            client_id, suggest_ref)
    if not row:
        return None
    return {
        "id": str(row["id"]),
        "client_id": str(row["client_id"]),
        "conversation_id": str(row["conversation_id"]) if row["conversation_id"] else None,
        "turn_id": str(row["turn_id"]) if row["turn_id"] else None,
        "suggest_ref": row["suggest_ref"],
        "state": row["state"],
        "grounding": _json(row["grounding"]) or {},
        "tier1": _json(row["tier1"]) or [],
        "suggestions": _json(row["suggestions"]) or [],
        "citations": _json(row["citations"]) or [],
        "handoff": _json(row["handoff"]) or {},
        "stages": _json(row["stages"]) or {},
        "envelope": _json(row["envelope"]) or {},
        "model": row["model"],
        "error": row["error"],
        "locale": row["locale"],
        "mode": row["mode"],
        "integration_id": str(row["integration_id"]) if row["integration_id"] else None,
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
        "completed_at": row["completed_at"].isoformat() if row["completed_at"] else None,
    }


async def record_feedback(
    client_id: str,
    suggest_ref: str,
    *,
    variant_index: int | None,
    action: str,
    final_text: str | None = None,
) -> None:
    """Log what the operator actually did with a card.

    `suggestion_id` is resolved through a client-scoped sub-select rather than trusted
    from the caller, so a feedback row can never be attached to another tenant's
    suggestion. A NULL result is fine and deliberate: feedback survives its suggestion
    being reaped, and `suggest_ref` is retained as the durable join key.
    """
    if not client_id or not suggest_ref:
        return
    async with pool().acquire() as conn:
        await conn.execute(
            """
            INSERT INTO copilot_feedback
                (client_id, suggestion_id, suggest_ref, suggestion_index, action, final_text)
            VALUES (
                $1,
                (SELECT id FROM copilot_suggestions WHERE client_id = $1 AND suggest_ref = $2),
                $2, $3, $4, $5)
            """,
            client_id, suggest_ref,
            None if variant_index is None else int(variant_index),
            action, final_text)


async def reap_stale_suggestions(older_than_s: int = STALE_SUGGESTION_S) -> int:
    """Sweep generations abandoned by a crash or a restart. Returns the row count.

    NOT client-scoped, and the one function here that isn't: it is a maintenance pass over
    the whole in-flight set, served by the partial index on (created_at) WHERE state='running'.
    Two properties keep that safe, and both are load-bearing:

      * it touches ONLY copilot_suggestions. Contrast analysis.sweep_stuck_jobs(), which
        blanket-UPDATEs audio_jobs with no client and no age filter on every boot — and
        every push to main restarts the API. That is exactly why the chat state vocabulary
        ('running'/'ready'/'refused'/'error'/'expired') is deliberately disjoint from
        ('queued','transcribing','analyzing'): no janitor can reach across.
      * it has an AGE filter. A restart must not error out a generation that started 200 ms
        ago in another worker.

    RETURNING client_id so a caller can log which tenants were affected — this module's
    every statement names the column, including the one that does not filter on it.
    """
    ttl = max(30, int(older_than_s or STALE_SUGGESTION_S))
    async with pool().acquire() as conn:
        rows = await conn.fetch(
            """
            UPDATE copilot_suggestions
               SET state = 'error',
                   error = 'Generation abandoned (worker restart or timeout).',
                   completed_at = now()
             WHERE state = 'running'
               AND created_at < now() - make_interval(secs => $1::double precision)
            RETURNING client_id
            """,
            float(ttl))
    if rows:
        log.info("reaped %d stale copilot suggestions (ttl %ss)", len(rows), ttl)
    return len(rows)


# ---------------------------------------------------------------------------
# The platform-wide DEFAULT chat config — what every tenant inherits
#
# CHAT_CONFIG_DEFAULTS above is code, and code ships with a deploy. The baseline a new
# workspace starts from (refusal copy, disclosure line, thresholds, rate caps) is a product
# decision the operator revises far more often than we redeploy, so — exactly like the default
# scoring rubric — it lives in one `app_settings` blob the console edits. It is NOT tenant
# data: it goes through settings_store rather than raw SQL here, because every statement in
# this module is required to name client_id (tests/test_chat_store_sql.py) and there is no
# tenant to name.
#
# The 5 s cache mirrors the kill switch, and for the same reason: get_chat_config() sits in
# front of every chat turn, and a value that changes a few times a year must not cost a DB
# round-trip per message — while a superadmin who just saved must see it land within seconds.
# ---------------------------------------------------------------------------
DEFAULT_CHAT_CONFIG_KEY = "default_chat_config"
DEFAULT_CHAT_CONFIG_TTL_S = 5.0

SUPPORTED_LANGUAGES = ("en", "ka", "ru")
# Kept literal rather than imported from chat_prompts: that module pulls in retrieval, and a
# persistence layer importing the prompt layer for one three-word tuple is the wrong direction.
_DISCLOSURE_MODES = ("first", "always", "off")
# The knobs lifted out of `settings` to the top level. Only these — an arbitrary settings key
# must never be able to shadow a structural field like `autopilot_enabled` or `languages`.
_LIFTED_KNOBS = ("min_score", "min_hits", "top_k", "suggestion_count")

# (fetched_at, value). Per-process, which is correct for a single uvicorn worker.
_default_cache: tuple[float, dict] | None = None


def _lang_map(value, field: str) -> dict:
    """Validate the `{lang: text}` shape greeting, refusal_copy and settings.disclosure share.

    Empty strings are kept on purpose: for disclosure "present but empty" is how a tenant
    says "this channel discloses in its own chrome", and the operator may want the same
    suppression as the default.
    """
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object keyed by language (en, ka, ru)")
    out: dict = {}
    for k, v in value.items():
        lang = str(k).strip().lower()
        if lang not in SUPPORTED_LANGUAGES:
            raise ValueError(f"{field}.{k}: unsupported language (expected one of en, ka, ru)")
        if v is None:
            v = ""
        if not isinstance(v, str):
            raise ValueError(f"{field}.{lang} must be a string")
        out[lang] = v
    return out


def _as_int(value, field: str, lo: int, hi: int | None = None) -> int:
    """An integer in [lo, hi]. Bools are refused even though python calls them ints — a
    `true` landing in top_k is a form-wiring bug, not a request for one passage."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value):
        raise ValueError(f"{field} must be a whole number")
    n = int(value)
    if n < lo or (hi is not None and n > hi):
        rng = f"at least {lo}" if hi is None else f"between {lo} and {hi}"
        raise ValueError(f"{field} must be {rng}")
    return n


def _validated_default_settings(settings) -> dict:
    """The `settings` blob of the default, checked key by key.

    Unknown keys pass through untouched — the engine reads settings through `_cfg` and a
    validator that only knows today's keys must not become the reason tomorrow's knob needs a
    deploy. Known keys are range-checked because a default is inherited by EVERY tenant: a
    typo'd min_score of 35 would silently refuse every question on every bot at once.
    """
    if settings is None:
        return {}
    if not isinstance(settings, dict):
        raise ValueError("settings must be an object")
    out = dict(settings)
    # A default can never switch a bot on. Stripped rather than rejected so a form that
    # round-trips the whole config shape does not have to special-case one field.
    out.pop("autopilot_enabled", None)

    if out.get("min_score") is not None:
        v = out["min_score"]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= float(v) <= 1:
            raise ValueError("settings.min_score must be a number between 0 and 1")
        out["min_score"] = float(v)
    if out.get("min_hits") is not None:
        out["min_hits"] = _as_int(out["min_hits"], "settings.min_hits", 0)
    if out.get("top_k") is not None:
        out["top_k"] = _as_int(out["top_k"], "settings.top_k", 1, 50)
    if out.get("suggestion_count") is not None:
        out["suggestion_count"] = _as_int(out["suggestion_count"], "settings.suggestion_count", 1, 5)
    if out.get("max_reply_chars") is not None:
        out["max_reply_chars"] = _as_int(out["max_reply_chars"], "settings.max_reply_chars",
                                         100, 5000)
    if out.get("limits") is not None:
        limits = out["limits"]
        if not isinstance(limits, dict):
            raise ValueError("settings.limits must be an object")
        out["limits"] = {str(k): _as_int(v, f"settings.limits.{k}", 0)
                         for k, v in limits.items() if v is not None}
    if out.get("disclosure_mode") is not None:
        mode = str(out["disclosure_mode"]).strip().lower()
        if mode not in _DISCLOSURE_MODES:
            raise ValueError("settings.disclosure_mode must be one of first, always, off")
        out["disclosure_mode"] = mode
    if out.get("disclosure") is not None:
        out["disclosure"] = _lang_map(out["disclosure"], "settings.disclosure")
    for flag in ("allow_general_knowledge", "handoff_summary"):
        if out.get(flag) is not None and not isinstance(out[flag], bool):
            raise ValueError(f"settings.{flag} must be true or false")
    if out.get("escalation_keywords") is not None:
        kws = out["escalation_keywords"]
        if not isinstance(kws, list) or not all(isinstance(k, str) for k in kws):
            raise ValueError("settings.escalation_keywords must be a list of strings")
        out["escalation_keywords"] = [k.strip() for k in kws if k.strip()]
    return _validated_scope_settings(out)


ANSWER_POLICIES = ("kb_only", "general", "open")
_MODEL_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@-]{0,99}")
_EMERGENCY_NUMBER_RE = re.compile(r"\+?\d[\d \-]{0,14}")
_COPY_LIMIT = 500


def _validated_scope_settings(settings) -> dict:
    """The answer-policy, business-hours and off-topic knobs — checked on EVERY save, the
    tenant's included.

    The rest of a tenant's settings blob has always been free-form. These are not allowed to be,
    because each reaches the public bot on its next message with nothing in between: an unknown
    time zone would put a wrong clock in every prompt, a cut-off at or below the warning would
    stop the bot before it ever warned, and an unknown policy would silently read as kb_only.
    Returns a copy; keys this function does not know pass through untouched.
    """
    if settings is None:
        return {}
    if not isinstance(settings, dict):
        raise ValueError("settings must be an object")
    out = dict(settings)

    if out.get("answer_policy") is not None:
        policy = str(out["answer_policy"]).strip().lower()
        if policy not in ANSWER_POLICIES:
            raise ValueError("settings.answer_policy must be one of kb_only, general, open")
        out["answer_policy"] = policy

    for key, limit in (("business_scope", 1000), ("hours_note", chat_hours.MAX_NOTE_CHARS)):
        if out.get(key) is not None:
            if not isinstance(out[key], str):
                raise ValueError(f"settings.{key} must be text")
            if len(out[key].strip()) > limit:
                raise ValueError(f"settings.{key} must be at most {limit} characters")
            out[key] = out[key].strip()

    if out.get("timezone") is not None:
        out["timezone"] = chat_hours.validate_timezone(out["timezone"])
    if out.get("opening_hours") is not None:
        out["opening_hours"] = chat_hours.validate_opening_hours(out["opening_hours"])

    warn = cutoff = None
    if out.get("off_topic_warn_after") is not None:
        warn = out["off_topic_warn_after"] = _as_int(
            out["off_topic_warn_after"], "settings.off_topic_warn_after", 0, 50)
    if out.get("off_topic_cutoff_after") is not None:
        cutoff = out["off_topic_cutoff_after"] = _as_int(
            out["off_topic_cutoff_after"], "settings.off_topic_cutoff_after", 0, 100)
    if warn and cutoff and cutoff <= warn:
        raise ValueError("settings.off_topic_cutoff_after must be larger than "
                         "settings.off_topic_warn_after (or 0 to never stop)")
    for key in ("off_topic_warning", "off_topic_cutoff"):
        if out.get(key) is not None:
            copy_map = _lang_map(out[key], f"settings.{key}")
            for lang, text in copy_map.items():
                if len(text) > _COPY_LIMIT:
                    raise ValueError(f"settings.{key}.{lang} must be at most {_COPY_LIMIT} "
                                     "characters")
            out[key] = copy_map

    if out.get("direct_min_score") is not None:
        v = out["direct_min_score"]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= float(v) <= 1:
            raise ValueError("settings.direct_min_score must be a number between 0 and 1")
        out["direct_min_score"] = float(v)
    if (out.get("handoff_on_kb_commitments") is not None
            and not isinstance(out["handoff_on_kb_commitments"], bool)):
        raise ValueError("settings.handoff_on_kb_commitments must be true or false")
    if out.get("emergency_number") is not None:
        number = str(out["emergency_number"]).strip()
        if not _EMERGENCY_NUMBER_RE.fullmatch(number):
            raise ValueError("settings.emergency_number must be a phone number such as 112")
        out["emergency_number"] = number
    if out.get("chat_model") is not None:
        model = str(out["chat_model"]).strip()
        if model and not _MODEL_ID_RE.fullmatch(model):
            raise ValueError("settings.chat_model must be a model id such as claude-haiku-4-5")
        if model:
            out["chat_model"] = model
        else:
            # Empty means "inherit" at every layer. Stored as "", it would shadow the layer
            # below it in `_merge_settings` instead.
            out.pop("chat_model")
    return out


def _validated_languages(languages) -> list[str]:
    if not isinstance(languages, (list, tuple)):
        raise ValueError("languages must be a list")
    langs: list[str] = []
    for x in languages:
        lang = str(x).strip().lower()
        if lang and lang not in SUPPORTED_LANGUAGES:
            raise ValueError(f"languages: unsupported language {lang!r} (expected en, ka, ru)")
        if lang and lang not in langs:
            langs.append(lang)
    if not langs:
        raise ValueError("languages must include at least one of en, ka, ru")
    return langs


def _default_config_from(stored: dict) -> dict:
    """CHAT_CONFIG_DEFAULTS with the stored default blob laid over it — one flat dict in the
    same shape get_chat_config() returns, so the console can drive both from one form."""
    stored = stored or {}
    settings_blob = dict(stored.get("settings") or {})
    cfg = dict(CHAT_CONFIG_DEFAULTS)
    cfg.update({
        "persona": stored.get("persona") or None,
        "greeting": dict(stored.get("greeting") or {}),
        "refusal_copy": dict(stored.get("refusal_copy") or {}),
        "languages": list(stored.get("languages") or []) or list(CHAT_CONFIG_DEFAULTS["languages"]),
        "canned": list(stored.get("canned") or []),
        "settings": settings_blob,
        "updated_at": stored.get("updated_at"),
        "updated_by": stored.get("updated_by"),
        "source": "stored" if stored else "builtin",
        "is_default": True,
        # What a customer reads when a copy box is left empty — the console shows it as the
        # placeholder, so "empty" never looks like "silent". Rides along on tenant configs too.
        "builtin_copy": chat_copy.builtin_copy(),
        # What an empty "Chat model" box resolves to — the console shows it as the placeholder.
        "chat_model_default": config_settings.chat_llm_model,
        # What a workspace with no model of its own runs on: the Default bot tab's choice, else
        # the deployment's. The BOT tab shows a workspace's own value only when it differs.
        "chat_model_inherited": settings_blob.get("chat_model") or config_settings.chat_llm_model,
    })
    for knob in _LIFTED_KNOBS:
        if settings_blob.get(knob) is not None:
            cfg[knob] = settings_blob[knob]
    # Pinned last, unconditionally: a default is not a tenant row. It has no version, it is
    # not an "active" config, and it can never be the thing that lets a bot talk to the public.
    cfg["version"] = 0
    cfg["autopilot_enabled"] = False
    cfg["is_active"] = False
    return cfg


async def get_default_chat_config(*, force: bool = False) -> dict:
    """The baseline every tenant inherits, cached for 5 seconds.

    `source` is "stored" once a superadmin has saved one and "builtin" before that, so the
    console can say what it is showing. Returns a copy — get_chat_config() merges tenant
    values into what it gets back, and a caller mutating the cached object would leak one
    tenant's persona into the next tenant's request.
    """
    global _default_cache
    now = time.monotonic()
    if not force and _default_cache and (now - _default_cache[0]) < DEFAULT_CHAT_CONFIG_TTL_S:
        return copy.deepcopy(_default_cache[1])
    cfg = _default_config_from(await settings_store.get_blob(DEFAULT_CHAT_CONFIG_KEY))
    _default_cache = (now, cfg)
    return copy.deepcopy(cfg)


async def set_default_chat_config(
    *,
    persona: str | None = None,
    greeting: dict | None = None,
    refusal_copy: dict | None = None,
    languages: list[str] | None = None,
    canned: list | None = None,
    settings: dict | None = None,
    updated_by: str = "superadmin",
) -> dict:
    """Replace the stored default and drop the cache. Raises ValueError with a message an
    operator can act on; the router turns that into a 400.

    There is deliberately no `autopilot_enabled` parameter: switching a public bot on is a
    per-tenant act with its own guard (routers/admin.put_chat_config), and nothing that
    applies to every workspace at once may do it.
    """
    global _default_cache
    if persona is not None and not isinstance(persona, str):
        raise ValueError("persona must be text")
    if canned is not None and not isinstance(canned, list):
        raise ValueError("canned must be a list")
    blob = {
        "persona": (persona or "").strip() or None,
        "greeting": _lang_map(greeting, "greeting"),
        "refusal_copy": _lang_map(refusal_copy, "refusal_copy"),
        "languages": _validated_languages(languages if languages is not None
                                          else CHAT_CONFIG_DEFAULTS["languages"]),
        "canned": list(canned or []),
        "settings": _validated_default_settings(settings),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "updated_by": (updated_by or "superadmin").strip() or "superadmin",
    }
    await settings_store.set_blob(DEFAULT_CHAT_CONFIG_KEY, blob)
    _default_cache = None
    log.info("default chat config saved by %s", blob["updated_by"])
    return await get_default_chat_config(force=True)


def _merge_copy(default: dict, tenant: dict) -> dict:
    """Per-language merge for greeting / refusal_copy: the tenant wins only where it actually
    wrote something. A console form that saves three fields with one filled in must not
    blank the other two languages back to nothing."""
    out = dict(default or {})
    for lang, text in (tenant or {}).items():
        if isinstance(text, str) and text.strip():
            out[lang] = text
    return out


def _merge_settings(default: dict, tenant: dict) -> dict:
    """Tenant settings over the default's, with `limits` and `disclosure` merged one level
    deeper — a tenant given a bespoke per-minute cap must keep inheriting the default's
    per-hour one, and a tenant with Georgian disclosure copy must keep the default English.
    A tenant's explicit None is "unset", as everywhere in settings_store, not a shadow."""
    tenant = {k: v for k, v in (tenant or {}).items() if v is not None}
    out = {**(default or {}), **tenant}
    # The off-topic copy merges per language like the disclosure; `opening_hours` deliberately
    # does not — a week is replaced whole, never stitched from two businesses' timetables.
    for key in ("limits", "disclosure", "off_topic_warning", "off_topic_cutoff"):
        base, over = (default or {}).get(key), tenant.get(key)
        if isinstance(base, dict) and isinstance(over, dict):
            out[key] = {**base, **over}
    return out


# ---------------------------------------------------------------------------
# Per-tenant chat config
# ---------------------------------------------------------------------------
async def get_chat_config(client_id: str) -> dict:
    """CHAT_CONFIG_DEFAULTS <- the stored default <- the tenant's active row. Never None.

    The tuning knobs the gate reads (min_score, min_hits, top_k, suggestion_count) live in
    the `settings` jsonb and are lifted to the top level here, so callers see one flat dict
    and no caller has to re-invent a threshold. They are lifted from the MERGED settings, so
    a tenant that never touched min_score runs on the operator's default, not the code's.

    The tenant row overrides field by field, never wholesale: an empty persona, an empty
    greeting in one language or an absent settings key all mean "inherit". `autopilot_enabled`
    is the one exception — it comes from the tenant row alone, because the default is pinned
    off and nothing inherited may switch a public bot on. `is_default` tells the console
    whether it is looking at inheritance or at the tenant's own saved version.
    """
    cfg = await get_default_chat_config()
    if not client_id:
        return cfg
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT version, persona, greeting, refusal_copy, languages, canned,
                   autopilot_enabled, settings, is_active, updated_at, updated_by
            FROM chat_configs
            WHERE client_id = $1 AND is_active
            ORDER BY version DESC LIMIT 1
            """,
            client_id)
    if not row:
        return cfg
    merged_settings = _merge_settings(cfg["settings"], _json(row["settings"]) or {})
    persona = (row["persona"] or "").strip()
    # `source` describes the default layer (stored | builtin); next to a tenant's own row it
    # would read as a claim about that row, so it stays only on inherited configs.
    cfg.pop("source", None)
    cfg.update({
        "version": row["version"],
        "persona": persona or cfg["persona"],
        "greeting": _merge_copy(cfg["greeting"], _json(row["greeting"]) or {}),
        "refusal_copy": _merge_copy(cfg["refusal_copy"], _json(row["refusal_copy"]) or {}),
        "languages": list(row["languages"] or []) or cfg["languages"],
        "canned": (_json(row["canned"]) or []) or cfg["canned"],
        "autopilot_enabled": bool(row["autopilot_enabled"]),
        "settings": merged_settings,
        "is_active": bool(row["is_active"]),
        "is_default": False,
        "updated_at": row["updated_at"].isoformat() if row["updated_at"] else None,
        "updated_by": row["updated_by"],
    })
    for knob in _LIFTED_KNOBS:
        if merged_settings.get(knob) is not None:
            cfg[knob] = merged_settings[knob]
    return cfg


async def save_chat_config(
    client_id: str,
    *,
    persona: str | None = None,
    greeting: dict | None = None,
    refusal_copy: dict | None = None,
    languages: list[str] | None = None,
    canned: list | None = None,
    autopilot_enabled: bool = False,
    settings: dict | None = None,
    updated_by: str = "superadmin",
) -> dict:
    """Persist a NEW active version and return the merged effective config.

    Versioned-and-superseded rather than updated in place, exactly like scoring_configs: the
    refusal copy is lawyer-reviewed text and `autopilot_enabled` decides whether a model talks
    to end customers unsupervised, so "what was this tenant configured to say last Tuesday" has
    to be answerable. `uq_chat_configs_active` enforces one active row, so the deactivate and
    the insert share a transaction — and a concurrent save colliding on
    UNIQUE (client_id, version) is retried rather than 500'd (the same failure scoring_store
    had to fix).
    """
    if not client_id:
        raise ValueError("client_id is required")
    langs = [str(x).strip().lower() for x in (languages or []) if str(x).strip()]
    # The knobs a bad value would break on the very next customer message get the default's
    # checks here too; everything else in a tenant's blob stays as free-form as it always was.
    settings = _validated_scope_settings(settings)
    for _attempt in range(3):
        try:
            async with pool().acquire() as conn:
                async with conn.transaction():
                    next_ver = await conn.fetchval(
                        "SELECT COALESCE(MAX(version), 0) + 1 FROM chat_configs "
                        "WHERE client_id = $1", client_id)
                    await conn.execute(
                        "UPDATE chat_configs SET is_active = false, updated_at = now() "
                        "WHERE client_id = $1 AND is_active", client_id)
                    await conn.execute(
                        """
                        INSERT INTO chat_configs
                            (client_id, version, persona, greeting, refusal_copy, languages,
                             canned, autopilot_enabled, settings, is_active,
                             updated_at, updated_by)
                        VALUES ($1,$2,$3,$4::jsonb,$5::jsonb,$6,$7::jsonb,$8,$9::jsonb,true,
                                now(),$10)
                        """,
                        client_id, next_ver, (persona or "").strip() or None,
                        json.dumps(greeting or {}), json.dumps(refusal_copy or {}),
                        langs or CHAT_CONFIG_DEFAULTS["languages"],
                        json.dumps(canned or []), bool(autopilot_enabled),
                        json.dumps(settings or {}), updated_by)
            break
        except asyncpg.UniqueViolationError:
            if _attempt == 2:
                raise
    return await get_chat_config(client_id)


async def set_autopilot(client_id: str, enabled: bool, *, updated_by: str = "superadmin") -> dict:
    """Flip ONLY `autopilot_enabled` on a tenant, as a new active version, and return the
    merged effective config.

    This exists so the console's Bot control switch has a writer. Calling save_chat_config
    with just `autopilot_enabled` looks the same and is not, because of two traps:

      T1. save_chat_config writes a WHOLE version from its arguments. Whatever the caller does
          not send becomes the body model's default (persona None, greeting {}, refusal copy
          {}, canned [], settings {}), so a switch that sends one field erases the tenant's
          persona, lawyer-reviewed refusal copy, canned replies and tuning knobs.
      T2. Reading get_chat_config and writing it back is no fix either. That read is MERGED:
          an empty persona, an empty language, empty canned/languages or an absent settings
          key mean "inherit the default bot", and the merge fills them in. Writing the merged
          values back freezes today's default into the tenant's row, so the next Default bot
          edit silently stops reaching this tenant. save_chat_config also cannot store an
          empty `languages` array at all (it substitutes the code defaults).

    So the new version is copied from the tenant's RAW active row, in SQL, column for column —
    an empty array stays empty and a NULL persona stays NULL — and only the switch changes.
    A tenant with no row gets one whose every field is the inherit value, so switching the
    bot on does not also detach the tenant from the default.

    A switch already in the requested position writes nothing: a double click (or two
    operators) must not mint versions that make "what changed last Tuesday" harder to read.
    Same transaction shape and UniqueViolation retry as save_chat_config.
    """
    if not client_id:
        raise ValueError("client_id is required")
    enabled = bool(enabled)
    for _attempt in range(3):
        try:
            async with pool().acquire() as conn:
                async with conn.transaction():
                    current = await conn.fetchrow(
                        "SELECT version, autopilot_enabled FROM chat_configs "
                        "WHERE client_id = $1 AND is_active "
                        "ORDER BY version DESC LIMIT 1", client_id)
                    if current is not None and bool(current["autopilot_enabled"]) == enabled:
                        break
                    next_ver = await conn.fetchval(
                        "SELECT COALESCE(MAX(version), 0) + 1 FROM chat_configs "
                        "WHERE client_id = $1", client_id)
                    # The copy source is the row THIS UPDATE deactivated (and therefore holds
                    # locked), not the row the SELECT above saw. If another save committed in
                    # between, copying the SELECT's row would quietly undo it; this way we copy
                    # the newest committed version, or — if the other writer's row was never
                    # in our scan — deactivate nothing, and the INSERT below collides with its
                    # active row on uq_chat_configs_active and goes round the retry instead.
                    source_ver = await conn.fetchval(
                        "UPDATE chat_configs SET is_active = false, updated_at = now() "
                        "WHERE client_id = $1 AND is_active RETURNING version", client_id)
                    if source_ver is not None:
                        # INSERT ... SELECT rather than a Python round trip: no jsonb decode and
                        # re-encode, no `or default` substitution — the stored values move as-is.
                        await conn.execute(
                            """
                            INSERT INTO chat_configs
                                (client_id, version, persona, greeting, refusal_copy, languages,
                                 canned, autopilot_enabled, settings, is_active,
                                 updated_at, updated_by)
                            SELECT client_id, $2::integer, persona, greeting, refusal_copy,
                                   languages, canned, $3::boolean, settings, true,
                                   now(), $4::text
                            FROM chat_configs
                            WHERE client_id = $1 AND version = $5::integer
                            """,
                            client_id, next_ver, enabled, updated_by, source_ver)
                    else:
                        # Every field at its inherit value (see get_chat_config): NULL persona,
                        # empty copy maps, EMPTY languages, empty canned, empty settings.
                        await conn.execute(
                            """
                            INSERT INTO chat_configs
                                (client_id, version, persona, greeting, refusal_copy, languages,
                                 canned, autopilot_enabled, settings, is_active,
                                 updated_at, updated_by)
                            VALUES ($1, $2, NULL, '{}'::jsonb, '{}'::jsonb, '{}'::text[],
                                    '[]'::jsonb, $3, '{}'::jsonb, true, now(), $4)
                            """,
                            client_id, next_ver, enabled, updated_by)
            break
        except asyncpg.UniqueViolationError:
            if _attempt == 2:
                raise
    return await get_chat_config(client_id)
