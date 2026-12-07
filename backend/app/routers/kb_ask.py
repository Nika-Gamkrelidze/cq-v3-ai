"""Ask the KB — the HTTP side (services/kb_ask.py has the rules; docs/ASK_THE_KB.md the contract).

  POST /v1/ask                    a chat connection with `kb:ask` (X-CQ-Key; X-CQ-Tenant optional
                                  for a kb:ask-only key with one workspace — chat_credentials
                                  `_RESOLVE_SOLE_SQL`), from
                                  the workspace's contact-centre SERVER. `stream` (default true)
                                  answers as Server-Sent Events: sources -> reply* -> done;
                                  false returns the `done` payload plus `sources` as JSON.
  POST /v1/ask/{id}/feedback      👍/👎 and "copied", same credential, same workspace only.
  GET  /kb/ask/unanswered         the workspace's Unanswered questions (owner, members, the
                                  superadmin acting as the workspace) — never the chat connection.
  GET  /kb/ask/settings           the AI-summary switch: read by any member, changed (PUT) by the
  PUT  /kb/ask/settings           owner / API key / superadmin acting as the workspace.
  GET  /kb/ask/access             the workspace's Ask the KB key: status and key ids, never a
  POST /kb/ask/access             secret; generate / regenerate (old key lives one more day);
  POST /kb/ask/access/stop-old    revoke the old keys now. SUPERADMIN acting as the workspace only.

The credential decides everything: there is no client id anywhere in a request body or path.
`kb:ask` is issued per workspace by the superadmin (console → Bot control → Chat connections);
removing it switches Ask the KB off for that workspace. The bot's emergency stop does NOT
touch it (decided 2026-12-01: operators keep their help when the public bot is stopped).
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from ..db import pool
from ..services import chat_credentials, kb_ask, limits
from ..services.auth import Principal, resolve_principal
from .chat import require_chat
from .kb import require_tenant

log = logging.getLogger("cq")

router = APIRouter(tags=["kb-ask"])

SCOPE = "kb:ask"


class HistoryItem(BaseModel):
    question: str = Field(min_length=1, max_length=kb_ask.MAX_QUESTION_CHARS)
    reply: str = Field(default="", max_length=kb_ask.MAX_HISTORY_REPLY_CHARS)


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=kb_ask.MAX_QUESTION_CHARS)
    # The last exchanges of this operator's panel, oldest first; more than three are ignored.
    history: list[HistoryItem] = Field(default_factory=list, max_length=10)
    # The caller's anonymous operator id (never a name). Hashed before it is stored.
    operator_ref: str | None = Field(default=None, max_length=128)
    stream: bool = True


class FeedbackIn(BaseModel):
    vote: int | None = Field(default=None, ge=-1, le=1)     # 1 👍, -1 👎, 0 clears
    copied: bool | None = None


def _err(status: int, detail: str, code: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": detail, "code": code})


async def _reserve(p: Principal, operator_ref: str | None) -> JSONResponse | None:
    """60 a minute per workspace, 20 a minute per operator; a 429 names which (`code`)."""
    try:
        await limits.reserve_counter(f"tenant:{p.client_id}", "kb_ask",
                                     kb_ask.WORKSPACE_PER_MINUTE, bucket="minute")
    except HTTPException as exc:
        if exc.status_code != 429:
            raise
        return _err(429, "Too many questions for this workspace this minute.",
                    "rate_limited_workspace")
    op = kb_ask.hash_operator(p.integration_id, operator_ref)
    if op:
        try:
            await limits.reserve_counter(f"kbask-operator:{op}", "kb_ask",
                                         kb_ask.OPERATOR_PER_MINUTE, bucket="minute")
        except HTTPException as exc:
            if exc.status_code != 429:
                raise
            return _err(429, "Too many questions from this operator this minute.",
                        "rate_limited_operator")
    return None


@router.post("/v1/ask")
async def ask(body: AskIn, p: Principal = Depends(require_chat(SCOPE))):
    refused = await _reserve(p, body.operator_ref)
    if refused is not None:
        return refused
    one = kb_ask.Ask(client_id=str(p.client_id), question=body.question,
                     history=[h.model_dump() for h in body.history],
                     operator_ref=body.operator_ref,
                     integration_id=str(p.integration_id) if p.integration_id else None)

    if body.stream:
        async def events():
            async for name, data in kb_ask.run(one):
                yield kb_ask.sse(name, data)
        return StreamingResponse(events(), media_type="text/event-stream", headers={
            "Cache-Control": "no-cache, no-transform",
            # nginx must pass each piece on as it arrives, not hold the answer back.
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        })

    sources: list = []
    done: dict = {}
    async for name, data in kb_ask.run(one):
        if name == "sources":
            sources = data.get("sources") or []
        elif name == "done":
            done = data
    if done.get("reason") == "llm_busy":
        return _err(429, "The AI is busy; try again in a moment.", "llm_busy")
    return {**done, "sources": sources}


@router.post("/v1/ask/{question_id}/feedback")
async def feedback(question_id: str, body: FeedbackIn,
                   p: Principal = Depends(require_chat(SCOPE))):
    if not await kb_ask.feedback(str(p.client_id), question_id, vote=body.vote,
                                 copied=body.copied):
        raise HTTPException(status_code=404, detail="No such question in this workspace.")
    return {"ok": True}


@router.get("/kb/ask/unanswered")
async def unanswered(days: int = Query(kb_ask.RETENTION_DAYS, ge=1, le=kb_ask.RETENTION_DAYS),
                     client_id: str = Depends(require_tenant),
                     p: Principal = Depends(resolve_principal)):
    # The owner and the superadmin (decided 2026-12-01), not every member: the list is the
    # workspace's own operators' questions.
    if not p.may_configure_workspace:
        raise HTTPException(status_code=403,
                            detail="Only the workspace owner can see unanswered questions.")
    return await kb_ask.unanswered(client_id, days)


class SettingsIn(BaseModel):
    summary_enabled: bool


@router.get("/kb/ask/settings")
async def get_ask_settings(client_id: str = Depends(require_tenant),
                           p: Principal = Depends(resolve_principal)):
    """The workspace's Ask the KB switches (today: the AI summary). Any member can read."""
    return await kb_ask.get_settings(client_id)


@router.put("/kb/ask/settings")
async def put_ask_settings(body: SettingsIn, client_id: str = Depends(require_tenant),
                           p: Principal = Depends(resolve_principal)):
    """Turn the AI summary on or off for this workspace. Owner (or the API key, or the
    superadmin acting as the workspace) — `may_configure_workspace`, the rule every workspace
    setting follows. Off: Ask the KB calls no AI and returns the found passages."""
    if not p.may_configure_workspace:
        raise HTTPException(status_code=403,
                            detail="Only the workspace owner can change this setting.")
    out = await kb_ask.set_settings(client_id, summary_enabled=body.summary_enabled,
                                    actor=p.audit_actor)
    log.info("kb_ask summary %s for client=%s by %s",
             "on" if body.summary_enabled else "off", client_id, p.audit_actor)
    return out


# ---- The workspace's Ask the KB key (KB tab → Ask the KB; superadmin acting as the workspace) ---
# Decided 2026-12-01: ONLY the superadmin, never the workspace's own owner or members — the same
# rule as the console's Chat connections, of which this key is one row (chat_credentials).
def require_operator(p: Principal = Depends(resolve_principal)) -> Principal:
    if not p.is_operator:
        raise HTTPException(status_code=403,
                            detail="Only the CommuniQ superadmin can manage this key.")
    return p


def _base_url(request: Request) -> str:
    """What the contact-centre server puts in front of /v1/ask: this deployment's public /api."""
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "https").split(",")[0]
    host = request.headers.get("host") or request.url.netloc
    return f"{proto.strip()}://{host}/api"


async def _workspace_name(client_id: str) -> str:
    async with pool().acquire() as conn:
        return await conn.fetchval("SELECT name FROM clients WHERE id = $1", client_id) or ""


@router.get("/kb/ask/access")
async def get_access(request: Request, p: Principal = Depends(require_operator)):
    out = await chat_credentials.kb_ask_access(str(p.client_id))
    return {**out, "tenant_id": str(p.client_id), "base_url": _base_url(request)}


@router.post("/kb/ask/access")
async def generate_access(request: Request, p: Principal = Depends(require_operator)):
    """Generate the first key, or regenerate (the old key keeps working for one day). The
    plaintext is in THIS response only; CQ stores its hash."""
    cid = str(p.client_id)
    made = await chat_credentials.kb_ask_generate(cid, await _workspace_name(cid))
    log.info("kb_ask access key %s for client=%s (integration %s)",
             "regenerated" if made["regenerated"] else "generated", cid, made["integration_id"])
    return {**made, "tenant_id": cid, "base_url": _base_url(request),
            "warning": "Store this key now — it is shown once and cannot be recovered."}


@router.post("/kb/ask/access/stop-old")
async def stop_old_access(p: Principal = Depends(require_operator)):
    revoked = await chat_credentials.kb_ask_stop_old(str(p.client_id))
    log.info("kb_ask access: %s old key(s) revoked for client=%s", revoked, p.client_id)
    return {"revoked": revoked}
