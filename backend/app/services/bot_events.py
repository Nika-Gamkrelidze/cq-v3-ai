"""Events from an integrated bot that arrive OUTSIDE a customer message: the operator hand-over.

Inside a turn the bot's hand-over reaches SwiftChat in the /answer envelope (`handoff`). A bot
that decides later (a socket event after the turn closed, a back-office process) calls CQ's
`POST /v1/chat/events`; unless the engine is answering that chat right now
(`chat_engine.note_handover`), CQ writes the summary and calls SwiftChat's
`POST /api/cq/inbound/events` (swiftchat-server/docs/BOT_HANDOVER.md). Contract for vendors:
docs/BOT_HANDOVER_GUIDE.md.

The address and key CQ uses to call SwiftChat are one platform setting (`app_settings
'chat_callback'`, key sealed, never returned): SwiftChat accepts the same `cqi_` key it uses
toward CQ. Nothing here raises to the caller; a failure is a result.
"""
import asyncio
import logging
from urllib.parse import urlsplit

import httpx

from . import secrets, settings_store

log = logging.getLogger("cq")

KEY = "chat_callback"
PATH = "/api/cq/inbound/events"
ATTEMPTS = 3
BACKOFF_S = (0.5, 1.5)
TIMEOUT_S = 8.0
LIMITS = {"reason": 200, "summary": 2000, "goal": 200, "message": 2000}


class CallbackError(ValueError):
    """A callback setting that cannot be saved (the text says why)."""


def _clean_base(value) -> str:
    base = str(value or "").strip().rstrip("/")
    if not base:
        return ""
    parts = urlsplit(base)
    local = (parts.hostname or "") in ("localhost", "127.0.0.1", "::1")
    if parts.scheme not in ("https", "http") or not parts.hostname or parts.username \
            or parts.query or parts.fragment or (parts.scheme == "http" and not local):
        raise CallbackError("The address must be https://host (no credentials, query or fragment).")
    return base


async def get() -> dict:
    """{base_url, key} with the key opened — for the sender only."""
    blob = await settings_store.get_blob(KEY)
    return {"base_url": str(blob.get("base_url") or ""), "key": secrets.open(blob.get("key") or "")}


async def public() -> dict:
    cfg = await get()
    key = cfg["key"]
    return {"base_url": cfg["base_url"], "key_set": bool(key), "key_hint": key[-4:] if key else None}


async def save(patch: dict) -> dict:
    """`base_url` replaces; `key` replaces when non-empty (null / absent keeps the stored one);
    `clear: true` removes both."""
    if patch.get("clear") is True:
        await settings_store.set_blob(KEY, {})
        return await public()
    blob = await settings_store.get_blob(KEY)
    out = {"base_url": str(blob.get("base_url") or ""), "key": blob.get("key") or ""}
    if "base_url" in patch and patch["base_url"] is not None:
        out["base_url"] = _clean_base(patch["base_url"])
    key = str(patch.get("key") or "").strip()
    if key:
        out["key"] = secrets.seal(key)
    await settings_store.set_blob(KEY, out)
    return await public()


def _body(event: dict) -> dict:
    out: dict = {"type": "handover"}
    for field in ("conversation_ref", "reason", "summary", "goal", "message"):
        value = event.get(field)
        if isinstance(value, str) and value.strip():
            out[field] = value.strip()[:LIMITS.get(field, 200)]
    return out


async def send_handover(client_id: str, event: dict, *, transport=None) -> dict:
    """Tell SwiftChat the bot hands this chat to a person.

    Returns `{ok, result, status, code}`: result `handed_off` | `noop` on success. Retries
    network errors and 5xx (the call is idempotent on SwiftChat's side); a 4xx is final.
    """
    cfg = await get()
    if not cfg["base_url"] or not cfg["key"]:
        return {"ok": False, "result": None, "status": None, "code": "callback_not_configured"}
    url = cfg["base_url"] + PATH
    headers = {"X-CQ-Key": cfg["key"], "X-CQ-Tenant": str(client_id).lower(),
               "Content-Type": "application/json"}
    body = _body(event)
    last = {"ok": False, "result": None, "status": None, "code": "callback_unreachable"}
    for attempt in range(ATTEMPTS):
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT_S, transport=transport) as http:
                resp = await http.post(url, json=body, headers=headers)
        except httpx.HTTPError as exc:
            log.warning("chat callback unreachable (%s)", type(exc).__name__)
            last = {"ok": False, "result": None, "status": None, "code": "callback_unreachable"}
        else:
            try:
                data = resp.json() if resp.content else {}
            except ValueError:
                data = {}
            data = data if isinstance(data, dict) else {}
            if resp.status_code == 200 and data.get("ok") is not False:
                return {"ok": True, "result": str(data.get("result") or "handed_off"),
                        "status": 200, "code": None}
            last = {"ok": False, "result": None, "status": resp.status_code,
                    "code": str(data.get("code") or f"http_{resp.status_code}")[:60]}
            if resp.status_code < 500:
                return last                      # 400 / 401 / 404: retrying cannot help
        if attempt < ATTEMPTS - 1:
            await asyncio.sleep(BACKOFF_S[min(attempt, len(BACKOFF_S) - 1)])
    return last
