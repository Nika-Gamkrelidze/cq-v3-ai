"""Persistence for a workspace's answer engine (`chat_engines`) and the per-conversation engine
thread (`chat_conversations.metadata->'engine'`). Tenant-scoped by client_id in every statement,
exactly like chat_store.py (and checked the same way, tests/test_chat_engine_store_sql.py).

Two kinds of reader, kept apart on purpose:

* `describe()` is what the superadmin console sees: everything except the token, plus
  `token_set` and the last four characters. No route ever returns the token.
* `load_active()` is what the answer path sees: the opened token, but only for an engine that
  is enabled and complete. A sealed token this deployment cannot open (SECRETS_KEY changed or
  missing) is reported as `error`, never as "no engine" — falling back to CQ's own pipeline
  would quietly answer an insurer's customers from a knowledge base they never filled in.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

from ..db import pool
from . import chat_metadata, rich_reply, secrets

log = logging.getLogger("cq")

ENGINE_CQ = "cq"
ENGINE_BRIANO = "briano"
ENGINES = (ENGINE_CQ, ENGINE_BRIANO)

COMMITMENT_POLICIES = ("handoff", "withhold", "allow")
# Who hands a chat to a person: "cq" = CQ's rules ("talk to a person" words, figures and
# promises) AND the engine's signals; "engine" = only the engine (its listed phrases/tools) —
# the insurer's own agent decides. An engine failure hands over under both.
HANDOFF_MODES = ("cq", "engine")

# Every knob the Briano engine reads, with its default. `describe()` returns the effective
# values so the console can show what an empty field means.
SETTINGS_DEFAULTS: dict = {
    # CQ Chat gives up on /v1/chat/answer at 45 s; this leaves room for CQ's own steps and the
    # hand-over. Briano itself would wait ~2 minutes.
    "timeout_s": 35,
    # Briano keeps a thread ~24 h; a new one is started before that.
    "thread_ttl_hours": 23,
    # The `{locale}` path segment. Briano answers in the language the customer writes in, so one
    # fixed value works for every language; `locale_map` can send ka/ru/en to their own segment.
    "default_locale": "en",
    "locale_map": {},
    # What a reply carrying a figure, %, refund, guarantee or deadline does:
    #   handoff  — sent, and the conversation goes to a person (CQ's own rule, the safe default);
    #   withhold — not sent; the hand-over notice goes instead;
    #   allow    — sent, no hand-over (Briano is the insurer's own vetted agent).
    # "you are covered"-style assurances hand off under every policy.
    "commitment_policy": "handoff",
    # "cq" | "engine" — see HANDOFF_MODES. Under "engine" neither CQ's escalation words nor
    # `commitment_policy` hand over; only `handoff_phrases` / `handoff_tools` (and failures) do.
    "handoff_mode": "cq",
    # Interactive messages (docs/INTERACTIVE_MESSAGES.md): which block types of the engine's
    # `actions` reach the customer (choices, cards, links, form — a form asks for personal data,
    # so it is not in the default), which action types mean "a person should take over", and
    # whether the flag `skip_ai_answer: true` means that too (its meaning is unconfirmed).
    "rich_types": ["choices", "cards", "links"],
    "handoff_actions": ["handoff"],
    "handoff_on_skip": False,
    # Hosts whose links may reach the customer (and their subdomains). Every other URL is removed.
    "allowed_url_hosts": [],
    # True: every http(s) link the engine writes reaches the customer, whatever its host (the
    # insurer vouches for its own agent's links). `allowed_url_hosts` is then not consulted.
    "allow_all_links": False,
    # Phrases in a Briano reply that mean "a person should take over" (Briano has no hand-over
    # field). Case-insensitive substring match.
    "handoff_phrases": [],
    # Names in `tool_calls` that mean the same.
    "handoff_tools": [],
    # Briano's thread options; empty = Briano's own defaults (vector_search, chat).
    "search_type": "",
    "thread_type": "",
    # The model name usage rows carry, so /usage can price Briano calls.
    "model_label": "briano",
    # {Briano metadata key: name of the custom parameter the customer's website passes}. The value
    # goes to Briano (a number as text) when a thread is created and is never stored (services/
    # chat_metadata.py). {} = send nothing. Briano names only `token`, "the user's token".
    "metadata_map": {"token": "token"},
}

_LOCALE_RE = re.compile(r"[a-z]{2}(?:[-_][A-Za-z]{2})?")
_HOST_RE = re.compile(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_PROVIDER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,99}")
_MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@-]{0,99}")
_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
MAX_LIST = 50
MAX_PHRASE = 200
MAX_TOKEN = 4096


def _json(value) -> dict:
    if isinstance(value, dict):
        return value
    try:
        out = json.loads(value) if value else {}
    except (TypeError, ValueError):
        return {}
    return out if isinstance(out, dict) else {}


# ---------------------------------------------------------------------------
# Validation (pure)
# ---------------------------------------------------------------------------
def validate_base_url(value, *, field: str, schemes: tuple[str, str]) -> str:
    """An https:// (or wss://) base with no query, fragment or credentials, trailing slash
    removed. The plain scheme (http/ws) is accepted for a local mock only."""
    secure, plain = schemes
    text = str(value or "").strip().rstrip("/")
    if not text:
        raise ValueError(f"{field} is required")
    parts = urlsplit(text)
    host = (parts.hostname or "").lower()
    if parts.scheme not in (secure, plain) or not host:
        raise ValueError(f"{field} must start with {secure}://")
    if parts.scheme == plain and host not in _LOCAL_HOSTS:
        raise ValueError(f"{field} must use {secure}:// (plain {plain}:// only for localhost)")
    if parts.query or parts.fragment or parts.username or parts.password:
        raise ValueError(f"{field} must not contain a query, a fragment or credentials")
    return text


def _host(value, field: str) -> str:
    host = str(value or "").strip().lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ValueError(f"{field}: {host!r} is an IP address; list domain names only")
    if not _HOST_RE.fullmatch(host):
        raise ValueError(f"{field}: {value!r} is not a domain name such as example.ge")
    return host


def _str_list(value, field: str, *, item=None) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"{field} must be a list of text")
    out: list[str] = []
    for v in value:
        v = v.strip()
        if not v:
            continue
        if len(v) > MAX_PHRASE:
            raise ValueError(f"{field}: each entry must be at most {MAX_PHRASE} characters")
        v = item(v) if item else v
        if v not in out:
            out.append(v)
    if len(out) > MAX_LIST:
        raise ValueError(f"{field}: at most {MAX_LIST} entries")
    return out


def _number(value, field: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a number")
    if not lo <= float(value) <= hi:
        raise ValueError(f"{field} must be between {lo:g} and {hi:g}")
    return float(value)


def _action_type(value, field: str) -> str:
    v = str(value or "").strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", v):
        raise ValueError(f"{field}: {value!r} is not an action type such as handoff")
    return v


def _locale(value, field: str) -> str:
    text = str(value or "").strip()
    if not _LOCALE_RE.fullmatch(text):
        raise ValueError(f"{field} must be a locale such as en or ka")
    return text


def validate_settings(settings) -> dict:
    """The engine's `settings` blob, checked key by key; unknown keys are refused (a typo here
    would silently leave a customer-facing default in place). Returns only the keys given."""
    if settings is None:
        return {}
    if not isinstance(settings, dict):
        raise ValueError("settings must be an object")
    unknown = sorted(set(settings) - set(SETTINGS_DEFAULTS))
    if unknown:
        raise ValueError(f"settings: unknown key(s) {', '.join(unknown)}")
    out: dict = {}
    for key, value in settings.items():
        if value is None:
            continue
        f = f"settings.{key}"
        if key == "timeout_s":
            out[key] = _number(value, f, 5, 40)
        elif key == "thread_ttl_hours":
            out[key] = _number(value, f, 1, 24)
        elif key == "default_locale":
            out[key] = _locale(value, f)
        elif key == "locale_map":
            if not isinstance(value, dict):
                raise ValueError(f"{f} must be an object such as {{\"ka\": \"ka\"}}")
            out[key] = {}
            for k, v in value.items():
                lang = str(k).strip().lower()
                if lang not in ("en", "ka", "ru"):
                    raise ValueError(f"{f}: {k!r} is not one of en, ka, ru")
                if str(v or "").strip():
                    out[key][lang] = _locale(v, f"{f}.{lang}")
        elif key == "handoff_mode":
            mode = str(value).strip().lower()
            if mode not in HANDOFF_MODES:
                raise ValueError(f"{f} must be one of {', '.join(HANDOFF_MODES)}")
            out[key] = mode
        elif key == "commitment_policy":
            policy = str(value).strip().lower()
            if policy not in COMMITMENT_POLICIES:
                raise ValueError(f"{f} must be one of {', '.join(COMMITMENT_POLICIES)}")
            out[key] = policy
        elif key == "allowed_url_hosts":
            out[key] = _str_list(value, f, item=lambda h: _host(h, f))
        elif key == "rich_types":
            if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
                raise ValueError(f"{f} must be a list such as [\"choices\", \"cards\"]")
            types = [v.strip().lower() for v in value if v.strip()]
            bad = sorted(set(types) - set(rich_reply.TYPES))
            if bad:
                raise ValueError(f"{f}: unknown type(s) {', '.join(bad)} "
                                 f"(choose from {', '.join(rich_reply.TYPES)})")
            out[key] = list(dict.fromkeys(types))
        elif key == "handoff_actions":
            out[key] = _str_list(value, f, item=lambda a: _action_type(a, f))
        elif key == "handoff_on_skip":
            if not isinstance(value, bool):
                raise ValueError(f"{f} must be true or false")
            out[key] = value
        elif key == "allow_all_links":
            if not isinstance(value, bool):
                raise ValueError(f"{f} must be true or false")
            out[key] = value
        elif key in ("handoff_phrases", "handoff_tools"):
            out[key] = _str_list(value, f)
        elif key == "search_type":
            v = str(value).strip()
            if v and v not in ("vector_search", "assistant"):
                raise ValueError(f"{f} must be vector_search or assistant (or empty)")
            out[key] = v
        elif key == "thread_type":
            v = str(value).strip()
            if v and v not in ("chat", "assistant"):
                raise ValueError(f"{f} must be chat or assistant (or empty)")
            out[key] = v
        elif key == "metadata_map":
            try:
                out[key] = chat_metadata.validate_map(value)
            except ValueError as exc:
                raise ValueError(f"{f} {exc}") from exc
        elif key == "model_label":
            v = str(value).strip()
            if not _MODEL_RE.fullmatch(v):
                raise ValueError(f"{f} must be a short name such as briano")
            out[key] = v
    return out


def effective_settings(stored) -> dict:
    """SETTINGS_DEFAULTS with the stored values laid over them."""
    out = json.loads(json.dumps(SETTINGS_DEFAULTS))
    for key, value in _json(stored).items():
        if key in out and value is not None:
            out[key] = value
    return out


def _validate_token(token: str) -> str:
    token = token.strip()
    if len(token) > MAX_TOKEN or any(c.isspace() for c in token):
        raise ValueError("token must be a single line with no spaces")
    return token


# ---------------------------------------------------------------------------
# chat_engines
# ---------------------------------------------------------------------------
async def _row(client_id: str):
    async with pool().acquire() as conn:
        return await conn.fetchrow(
            """
            SELECT engine, enabled, base_url, ws_base_url, provider, token_enc, token_hint,
                   settings, updated_at, updated_by
            FROM chat_engines WHERE client_id = $1::uuid
            """, client_id)


def _describe(row) -> dict:
    if row is None:
        return {"engine": ENGINE_CQ, "enabled": False, "base_url": None, "ws_base_url": None,
                "provider": None, "token_set": False, "token_hint": None,
                "settings": effective_settings({}), "updated_at": None, "updated_by": None,
                "engines": list(ENGINES), "defaults": dict(SETTINGS_DEFAULTS)}
    return {
        "engine": row["engine"],
        "enabled": bool(row["enabled"]),
        "base_url": row["base_url"],
        "ws_base_url": row["ws_base_url"],
        "provider": row["provider"],
        "token_set": bool(row["token_enc"]),
        "token_hint": row["token_hint"] if row["token_enc"] else None,
        "settings": effective_settings(row["settings"]),
        "updated_at": row["updated_at"].isoformat() if row["updated_at"] else None,
        "updated_by": row["updated_by"],
        "engines": list(ENGINES),
        "defaults": dict(SETTINGS_DEFAULTS),
    }


async def describe(client_id: str) -> dict:
    """The console's view. Never carries the token."""
    return _describe(await _row(client_id))


def is_complete(row) -> bool:
    return bool(row and row["base_url"] and row["ws_base_url"] and row["token_enc"])


async def engine_state(client_id: str) -> dict:
    """`{"engine": "cq" | "briano", "enabled": bool}` — which engine is chosen for this
    workspace and whether it answers customers. No URL, provider or token: the BOT tab of every
    reader (owners included) uses it to fold away settings the chosen engine does not use;
    `handoff_mode` says whether CQ's "talk to a person" words still apply."""
    row = await _row(client_id)
    if row is None:
        return {"engine": ENGINE_CQ, "enabled": False, "handoff_mode": "cq"}
    return {"engine": row["engine"],
            "enabled": bool(row["enabled"] and row["engine"] != ENGINE_CQ and is_complete(row)),
            "handoff_mode": effective_settings(row["settings"]).get("handoff_mode") or "cq"}


async def answers_elsewhere(client_id: str) -> bool:
    """True when another engine answers this workspace's public bot — which is what lets its
    autopilot be switched on without a published CQ document."""
    row = await _row(client_id)
    return bool(row and row["enabled"] and row["engine"] != ENGINE_CQ and is_complete(row))


async def save(client_id: str, *, engine: str, enabled: bool, base_url: str | None,
               ws_base_url: str | None, provider: str | None, token: str | None,
               settings: dict | None, updated_by: str = "superadmin") -> dict:
    """Write the workspace's engine. `token`: None keeps the stored one, "" removes it.

    `settings` is MERGED over the stored blob: a key sent replaces the stored value, a key sent
    as null goes back to its default, and a key not sent is kept — so a form that shows only some
    knobs (the console card) cannot reset the others by saving.

    `enabled` with an incomplete Briano configuration is refused, so the switch can never point
    customers at an engine that cannot be reached. Raises ValueError for the router's 400.
    """
    engine = str(engine or ENGINE_CQ).strip().lower()
    if engine not in ENGINES:
        raise ValueError(f"engine must be one of {', '.join(ENGINES)}")
    clean = validate_settings(settings)
    cleared = [k for k, v in (settings or {}).items() if v is None]
    if engine == ENGINE_BRIANO:
        base_url = validate_base_url(base_url, field="base_url", schemes=("https", "http"))
        ws_base_url = validate_base_url(ws_base_url, field="ws_base_url", schemes=("wss", "ws"))
        provider = str(provider or "").strip() or None
        if provider and not _PROVIDER_RE.fullmatch(provider):
            raise ValueError("provider must be a short value such as briano")
    else:
        base_url = str(base_url or "").strip().rstrip("/") or None
        ws_base_url = str(ws_base_url or "").strip().rstrip("/") or None
        provider = str(provider or "").strip() or None

    token_enc = token_hint = None
    keep_token = token is None
    if not keep_token and token.strip():
        token = _validate_token(token)
        token_enc = secrets.seal(token)
        token_hint = token[-4:] if len(token) >= 8 else None

    async with pool().acquire() as conn:
        async with conn.transaction():
            current = await conn.fetchrow(
                "SELECT token_enc, token_hint, settings FROM chat_engines "
                "WHERE client_id = $1::uuid FOR UPDATE", client_id)
            if keep_token and current is not None:
                token_enc, token_hint = current["token_enc"], current["token_hint"]
            merged = {**(_json(current["settings"]) if current is not None else {}), **clean}
            for key in cleared:
                merged.pop(key, None)
            if enabled and engine != ENGINE_CQ and not (base_url and ws_base_url and token_enc):
                raise ValueError("Cannot switch Briano on without the REST URL, the WebSocket "
                                 "URL and a token.")
            await conn.execute(
                """
                INSERT INTO chat_engines (client_id, engine, enabled, base_url, ws_base_url,
                                          provider, token_enc, token_hint, settings,
                                          updated_at, updated_by)
                VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8, $9::jsonb, now(), $10)
                ON CONFLICT (client_id) DO UPDATE SET
                    engine = EXCLUDED.engine, enabled = EXCLUDED.enabled,
                    base_url = EXCLUDED.base_url, ws_base_url = EXCLUDED.ws_base_url,
                    provider = EXCLUDED.provider, token_enc = EXCLUDED.token_enc,
                    token_hint = EXCLUDED.token_hint, settings = EXCLUDED.settings,
                    updated_at = now(), updated_by = EXCLUDED.updated_by
                """,
                client_id, engine, bool(enabled and engine != ENGINE_CQ), base_url, ws_base_url,
                provider, token_enc, token_hint, json.dumps(merged),
                (updated_by or "superadmin").strip() or "superadmin")
    log.info("chat engine saved client=%s engine=%s enabled=%s by=%s",
             client_id, engine, bool(enabled), updated_by)
    return await describe(client_id)


async def delete(client_id: str) -> None:
    """Back to CQ's own pipeline; the stored token is destroyed with the row."""
    async with pool().acquire() as conn:
        await conn.execute("DELETE FROM chat_engines WHERE client_id = $1::uuid", client_id)


def _loaded(row, *, require_enabled: bool, client_id: str = "") -> dict | None:
    if row is None or row["engine"] == ENGINE_CQ:
        return None
    if require_enabled and not row["enabled"]:
        return None
    out = {"name": row["engine"], "base_url": row["base_url"],
           "ws_base_url": row["ws_base_url"], "provider": row["provider"],
           "settings": effective_settings(row["settings"]), "token": "", "error": None}
    if not is_complete(row):
        out["error"] = "incomplete"
        return out
    try:
        out["token"] = secrets.open(row["token_enc"])
    except secrets.SecretsError as exc:
        log.error("chat engine token unreadable client=%s: %s", client_id, exc)
        out["error"] = "token_unreadable"
    if not out["token"] and not out["error"]:
        out["error"] = "incomplete"
    return out


async def load_active(client_id: str) -> dict | None:
    """The engine that answers this workspace's public bot, token opened — or None for CQ's own
    pipeline. A broken configuration comes back with `error` set (see the module docstring)."""
    return _loaded(await _row(client_id), require_enabled=True, client_id=client_id)


async def load_for_test(client_id: str) -> dict | None:
    """Like `load_active` but enabled or not: the console tests a connection before switching
    it on."""
    return _loaded(await _row(client_id), require_enabled=False, client_id=client_id)


# ---------------------------------------------------------------------------
# The per-conversation thread (chat_conversations.metadata->'engine')
# ---------------------------------------------------------------------------
async def metadata_map(client_id: str) -> dict:
    """The parameters this workspace's Briano engine sends on (and so CQ does not store):
    `{Briano key: parameter name}`, empty unless Briano is the chosen, enabled engine."""
    row = await _row(client_id)
    if row is None or row["engine"] != ENGINE_BRIANO or not row["enabled"]:
        return {}
    return dict(effective_settings(row["settings"]).get("metadata_map") or {})


async def get_thread(client_id: str, conversation_id: str) -> dict | None:
    """`{"name", "thread_id", "thread_at" (datetime), "locale", "meta"}` or None. `meta` is
    the fingerprint of the metadata the thread was created with ('' = none)."""
    if not client_id or not conversation_id:
        return None
    async with pool().acquire() as conn:
        raw = await conn.fetchval(
            "SELECT metadata->'engine' FROM chat_conversations "
            "WHERE client_id = $1::uuid AND id = $2::uuid", client_id, conversation_id)
    state = _json(raw)
    thread_id = state.get("thread_id")
    if not isinstance(thread_id, str) or not thread_id:
        return None
    try:
        at = datetime.fromisoformat(str(state.get("thread_at")))
    except (TypeError, ValueError):
        at = None
    if at is not None and at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return {"name": state.get("name"), "thread_id": thread_id, "thread_at": at,
            "locale": state.get("locale"), "meta": str(state.get("meta") or "")}


async def mark_engine(client_id: str, conversation_id: str, *, name: str,
                      drop_thread: bool) -> None:
    """Record that `name` served this conversation even though no thread may have been saved
    (Briano unreachable, a bad token, a busy conversation) — the mark the curation miner reads.

    `drop_thread` also retires the conversation's thread: after an exchange that may have left a
    message unanswered on Briano's side, that late answer must not be delivered on the NEXT
    message's socket (Briano's socket carries no message id to tell them apart), so the next
    message starts a fresh thread."""
    async with pool().acquire() as conn:
        await conn.execute(
            """
            UPDATE chat_conversations
               SET metadata = COALESCE(metadata, '{}'::jsonb) || jsonb_build_object('engine',
                       CASE WHEN $4::boolean THEN jsonb_build_object('name', $3::text)
                            ELSE COALESCE(metadata->'engine', '{}'::jsonb)
                                 || jsonb_build_object('name', $3::text) END),
                   updated_at = now()
             WHERE client_id = $1::uuid AND id = $2::uuid
            """, client_id, conversation_id, name, bool(drop_thread))


async def save_thread(client_id: str, conversation_id: str, *, name: str, thread_id: str,
                      locale: str, at: datetime | None = None, meta: str = "") -> None:
    """Record the conversation's engine thread. Also the mark the curation miner reads to leave
    this conversation's bot turns out of CQ's knowledge-gap mining (they were never CQ's)."""
    at = at or datetime.now(timezone.utc)
    state = {"name": name, "thread_id": thread_id, "thread_at": at.isoformat(), "locale": locale,
             "meta": meta}
    async with pool().acquire() as conn:
        await conn.execute(
            """
            UPDATE chat_conversations
               SET metadata = COALESCE(metadata, '{}'::jsonb)
                              || jsonb_build_object('engine', $3::jsonb),
                   updated_at = now()
             WHERE client_id = $1::uuid AND id = $2::uuid
            """, client_id, conversation_id, json.dumps(state))
