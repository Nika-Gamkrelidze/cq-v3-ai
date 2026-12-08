"""One-time report links and the embedded report's own read-only session (docs/REPORTS.md §3).

A tenant's SERVER asks for a link with its workspace API key (`POST /v1/reports/links`). The link
carries a signed ticket in its URL fragment (never sent to any server, never in a log) that works
ONCE within TICKET_TTL_S: the report page exchanges it for a session token, kept in the page's
memory, which reads that workspace's report and nothing else, for SESSION_TTL_S, renewable while
the page is open up to MAX_SESSION_S. Audio is fetched by an <audio> element, which cannot send a
header, so each call's audio gets its own short token bound to that recording.

These tokens are signed with a key DERIVED from the deployment secret for this purpose only, so no
report token can ever be accepted by `auth.verify_token` as a workspace login — and the routes
that accept report tokens (routers/reports.py) accept nothing else.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time

from ..config import settings
from ..db import pool

TICKET_TTL_S = 60
SESSION_TTL_S = 3600
MAX_SESSION_S = 12 * 3600
AUDIO_TTL_S = 900
LANGS = ("ka", "en", "ru")
THEMES = ("light", "dark")
DEFAULT_WEAK_BELOW = 70
_ORIGIN_RE = re.compile(r"https?://[A-Za-z0-9.-]+(?::\d{1,5})?")


class ReportAuthError(Exception):
    def __init__(self, status: int, detail: str, code: str):
        super().__init__(detail)
        self.status, self.detail, self.code = status, detail, code


def _key() -> bytes:
    return hashlib.sha256(f"{settings.jwt_secret}:cq-report-embed:v1".encode()).digest()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sign(payload: dict) -> str:
    raw = _b64(json.dumps(payload, separators=(",", ":")).encode())
    return f"{raw}.{_b64(hmac.new(_key(), raw.encode(), hashlib.sha256).digest())}"


def _read(token: str | None, typ: str) -> dict | None:
    if not token or not isinstance(token, str) or len(token) > 4096:
        return None
    try:
        raw, sig = token.split(".")
        expected = _b64(hmac.new(_key(), raw.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(_unb64(raw))
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or payload.get("typ") != typ:
        return None
    if int(payload.get("exp") or 0) < int(time.time()):
        return None
    return payload


def link_options(body: dict | None) -> dict:
    """What a tenant may say about its report: where it is embedded, language, theme, the weak-call
    line, who opens it, and whether that person may change the analysis settings and the rubric
    (`can_edit`, default false — decided 2026-12-08: the tenant's server decides per person).
    Raises ValueError naming the field."""
    body = body or {}
    origin = body.get("parent_origin")
    if origin is not None and origin != "":
        origin = str(origin).strip().rstrip("/")
        if not _ORIGIN_RE.fullmatch(origin):
            raise ValueError("parent_origin must be an origin such as https://example.ge")
        origin = origin.lower()
    else:
        origin = None
    lang = str(body.get("lang") or "ka").strip().lower()
    if lang not in LANGS:
        raise ValueError("lang must be ka, en or ru")
    theme = str(body.get("theme") or "light").strip().lower()
    if theme not in THEMES:
        raise ValueError("theme must be light or dark")
    weak = body.get("weak_below", DEFAULT_WEAK_BELOW)
    if isinstance(weak, bool) or not isinstance(weak, (int, float)) or not 1 <= weak <= 100:
        raise ValueError("weak_below must be a number from 1 to 100")
    user = body.get("user")
    user = str(user).strip()[:100] if user not in (None, "") else None
    can_edit = body.get("can_edit", False)
    if not isinstance(can_edit, bool):
        raise ValueError("can_edit must be true or false")
    return {"parent_origin": origin, "lang": lang, "theme": theme, "weak_below": float(weak),
            "user": user, "can_edit": can_edit}


def make_link_ticket(client_id: str, options: dict) -> str:
    return _sign({"typ": "link", "cid": str(client_id), "nonce": secrets.token_urlsafe(16),
                  "exp": int(time.time()) + TICKET_TTL_S, "opt": options})


def _session(client_id: str, options: dict, started: int) -> dict:
    now = int(time.time())
    exp = min(now + SESSION_TTL_S, started + MAX_SESSION_S)
    token = _sign({"typ": "session", "cid": client_id, "iat0": started, "exp": exp,
                   "opt": options})
    return {"token": token, "expires_in": exp - now, "options": _public(options)}


def _public(options: dict) -> dict:
    out = {k: options.get(k) for k in ("lang", "theme", "weak_below", "user")}
    out["can_edit"] = bool(options.get("can_edit"))
    return out


def actor(options: dict) -> str:
    """The name a change made in the widget is logged under: the person the tenant's server named
    in the link, else "report link"."""
    return (options.get("user") or "report link")[:100]


async def _active(conn, client_id: str) -> str | None:
    return await conn.fetchval("SELECT name FROM clients WHERE id = $1::uuid AND is_active",
                               client_id)


async def open_session(ticket: str | None, parent: str | None) -> dict:
    """A link's ticket → a session. Once only; refused inside a site other than the one the
    tenant named (when the page could tell where it is)."""
    payload = _read(ticket, "link")
    if payload is None:
        raise ReportAuthError(401, "This report link has expired. Open the page again.",
                              "link_expired")
    opts = payload.get("opt") or {}
    want = opts.get("parent_origin")
    got = (parent or "").strip().rstrip("/").lower() or None
    if want and got and got != want:
        raise ReportAuthError(403, "This report cannot be shown inside this site.",
                              "wrong_parent")
    async with pool().acquire() as conn:
        name = await _active(conn, payload["cid"])
        if not name:
            raise ReportAuthError(401, "This workspace is not active.", "workspace_inactive")
        used = await conn.fetchval(
            "INSERT INTO report_link_uses (nonce, client_id) VALUES ($1, $2::uuid) "
            "ON CONFLICT (nonce) DO NOTHING RETURNING nonce", payload["nonce"], payload["cid"])
        await conn.execute("DELETE FROM report_link_uses WHERE used_at < now() - interval '1 day'")
    if used is None:
        raise ReportAuthError(401, "This report link was already used. Open the page again.",
                              "link_used")
    out = _session(payload["cid"], opts, int(time.time()))
    out["workspace"] = name
    return out


async def refresh(token: str | None) -> dict:
    payload = _read(token, "session")
    if payload is None:
        raise ReportAuthError(401, "The report session has ended. Open the page again.",
                              "session_expired")
    started = int(payload.get("iat0") or 0)
    if started + MAX_SESSION_S <= int(time.time()):
        raise ReportAuthError(401, "The report session has ended. Open the page again.",
                              "session_expired")
    async with pool().acquire() as conn:
        if not await _active(conn, payload["cid"]):
            raise ReportAuthError(401, "This workspace is not active.", "workspace_inactive")
    return _session(payload["cid"], payload.get("opt") or {}, started)


def read_session(token: str | None) -> dict | None:
    """`{cid, opt}` of a valid session token, or None."""
    payload = _read(token, "session")
    return {"cid": payload["cid"], "opt": payload.get("opt") or {}} if payload else None


def audio_token(client_id: str, job_id: str) -> str:
    return _sign({"typ": "audio", "cid": client_id, "job": job_id,
                  "exp": int(time.time()) + AUDIO_TTL_S})


def read_audio(token: str | None, job_id: str) -> str | None:
    """The workspace an audio token was issued for, when it was issued for THIS recording."""
    payload = _read(token, "audio")
    if payload is None or payload.get("job") != job_id:
        return None
    return payload["cid"]
