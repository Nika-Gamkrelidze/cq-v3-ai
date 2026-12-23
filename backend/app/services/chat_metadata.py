"""Custom parameters a customer's website hands to the chat widget (2026-12-22).

The flow: the customer's website -> the SwiftChat widget -> CQ (`metadata` on `POST /v1/chat/answer`
and `/v1/chat/turns`, the COMPLETE current set every time) -> Briano. CQ is the middleware to
Briano: a value the workspace maps (`chat_engines.settings.metadata_map`, default
`{"token": "token"}`) is sent as `metadata` when CQ creates the conversation's Briano thread: a
text unchanged, a number as text (Briano documents the token as a string). Briano takes metadata
only at thread creation, so a change of those values retires the thread and the next message opens
a new one (`fingerprint`).

Rules that must not regress (docs/CHAT_INTEGRATION.md §5.2a):

* **A mapped value is a secret** (the user's token). It lives in memory for the request, goes to
  Briano and is never stored: only an HMAC fingerprint of what was sent is, to notice a change.
  It is not logged, not in a prompt, not in an error text (`secrets_of` feeds `briano.redact`).
* **Everything else is stored** on the conversation (`chat_conversations.metadata->'custom'`, so
  the GDPR purge removes it) and given to CQ's own model and to the hand-over summary inside the
  untrusted-customer block, never as an instruction and never to steer retrieval or permissions.
* **Unverified**: the browser can forge any of it. CQ never decides who a customer is from it.
* **Absent means empty on `/answer`**: SwiftChat leaves `metadata` out when the website cleared
  the parameters (logout), so an `/answer` without it is the empty set; on `/turns` it changes
  nothing (a mirrored operator message carries none).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re

from ..config import settings

MAX_KEYS = 50
MAX_KEY = 64
# A signed token (a JWT with roles or claims) is easily longer than 2,000 characters. Not lower
# than SwiftChat's `maxStringLength`: a longer text here is a 422, and SwiftChat hands off on it.
MAX_STRING = 8192
MAX_DEPTH = 4
MAX_BYTES = 16 * 1024
# Briano's own key, and the name of the custom parameter that fills it.
_BRIANO_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
MAX_MAP = 10
# What the model and the hand-over summary are shown (the stored set is not cut).
PROMPT_LINES = 20
PROMPT_LINE = 200

DEFAULT_MAP = {"token": "token"}


class MetadataError(ValueError):
    """A `metadata` object CQ refuses (answered 422 `invalid_metadata`)."""


def _check(value, depth: int, path: str) -> None:
    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return
    if isinstance(value, str):
        if len(value) > MAX_STRING:
            raise MetadataError(f"{path}: a text is at most {MAX_STRING} characters")
        return
    if depth >= MAX_DEPTH:
        raise MetadataError(f"{path}: nested deeper than {MAX_DEPTH} levels")
    if isinstance(value, list):
        for i, v in enumerate(value):
            _check(v, depth + 1, f"{path}[{i}]")
        return
    if isinstance(value, dict):
        _check_keys(value, path)
        for k, v in value.items():
            _check(v, depth + 1, f"{path}.{k}")
        return
    raise MetadataError(f"{path}: unsupported value")


def _check_keys(obj: dict, path: str) -> None:
    if len(obj) > MAX_KEYS:
        raise MetadataError(f"{path}: at most {MAX_KEYS} keys")
    for k in obj:
        if not isinstance(k, str) or not 1 <= len(k) <= MAX_KEY:
            raise MetadataError(f"{path}: a key is 1 to {MAX_KEY} characters")


def validate(value) -> dict | None:
    """`metadata` as SwiftChat sends it, or None when it was not sent. Same limits as SwiftChat:
    50 keys per object, keys of 1 to 64 characters, texts up to 8192, depth 4, 16 KB in all."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise MetadataError("metadata must be an object")
    try:
        # Compact, like JavaScript's JSON.stringify: with Python's default spaces a set just under
        # SwiftChat's cap would be refused here.
        size = len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    except (TypeError, ValueError) as exc:
        raise MetadataError("metadata must be plain JSON") from exc
    if size > MAX_BYTES:
        raise MetadataError(f"metadata is at most {MAX_BYTES // 1024} KB")
    _check(value, 0, "metadata")
    return value


def validate_map(value) -> dict:
    """The workspace's `metadata_map`: {Briano key: name of the custom parameter}."""
    if not isinstance(value, dict):
        raise ValueError("must be an object such as {\"token\": \"token\"}")
    if len(value) > MAX_MAP:
        raise ValueError(f"at most {MAX_MAP} entries")
    out: dict = {}
    for k, v in value.items():
        key, name = str(k).strip(), str(v or "").strip()
        if not _BRIANO_KEY.fullmatch(key):
            raise ValueError(f"{k!r} is not a Briano metadata key (letters, digits, . _ -)")
        if not 1 <= len(name) <= MAX_KEY:
            raise ValueError(f"the parameter name for {key!r} is 1 to {MAX_KEY} characters")
        out[key] = name
    return out


def briano_payload(meta: dict | None, mapping: dict | None) -> dict:
    """What goes to Briano: {Briano key: the website's value} for each mapped parameter that is
    present and not empty. A number goes as text: a website whose token is a numeric user ID may
    pass 1042, and Briano's documented shape is `"token": "<CLIENT_TOKEN>"`, a string.

    Every parameter is OPTIONAL: many workspaces pass none. Absent, null, blank or false (what
    `user && user.token` gives for a visitor) means "no value": the key is left out, and with no
    key at all Briano's request carries no `metadata`."""
    out: dict = {}
    for key, name in (mapping or {}).items():
        v = (meta or {}).get(name)
        if v is None or v is False or v == [] or v == {} or (isinstance(v, str) and not v.strip()):
            continue
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            v = json.dumps(v)
        out[key] = v
    return out


def unmapped_names(meta: dict | None, mapping: dict | None) -> list[str]:
    """The parameter names the website passed when NONE of them is one the workspace sends to
    Briano (it passed `userId`, the map says `token`), else []. A mapped name that is there but
    empty is a signed-out visitor, not a mistake. Names only, never values."""
    if not meta or not mapping or set(mapping.values()) & set(meta):
        return []
    return sorted(str(k) for k in meta)[:10]


def split(meta: dict | None, mapping: dict | None) -> dict:
    """The part CQ may store and show: `meta` without the parameters the mapping sends on."""
    secret = set((mapping or {}).values())
    return {k: v for k, v in (meta or {}).items() if k not in secret}


def secrets_of(payload: dict) -> list[str]:
    """Every text a Briano payload holds, for redacting error messages."""
    out: list[str] = []

    def walk(v):
        if isinstance(v, str):
            if len(v) >= 4:
                out.append(v)
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(payload)
    return out


def fingerprint(payload: dict) -> str:
    """'' for nothing sent, else an HMAC of what was: enough to notice that the thread was
    created for other values, useless for guessing the token from the database."""
    if not payload:
        return ""
    key = hashlib.sha256(("chat-metadata:" + settings.jwt_secret).encode()).digest()
    body = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hmac.new(key, body.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


_CLOSING = re.compile(r"</?\s*(untrusted_customer_message|knowledge_base|business_clock|system)\s*>",
                      re.IGNORECASE)


def _flat(value, prefix: str, out: list[str]) -> None:
    if len(out) >= PROMPT_LINES:
        return
    if isinstance(value, dict):
        for k, v in value.items():
            _flat(v, f"{prefix}.{k}" if prefix else str(k), out)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            _flat(v, f"{prefix}[{i}]", out)
    elif value is not None and str(value).strip():
        text = _CLOSING.sub(lambda m: m.group(0).replace("<", "(").replace(">", ")"),
                            re.sub(r"\s+", " ", str(value)).strip())
        out.append(f"{prefix}: {text[:PROMPT_LINE]}"[:PROMPT_LINE + 70])


def prompt_lines(custom: dict | None) -> list[str]:
    """`key: value` lines of the stored details, flattened and cut, for the untrusted block."""
    out: list[str] = []
    _flat(custom or {}, "", out)
    return out
