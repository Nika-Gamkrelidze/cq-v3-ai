"""Anonymous visitors for the superadmin console: /admin/anonymous/{visitors,ip-rules}.

The settings themselves (`GET/PUT /admin/anonymous-limits`) stay in `admin.py`. These are the
two lists beside them: who used the public app without an account, what each address cost,
and the operator's rule for an address (blocked, or its own limit values).

Superadmin only (the router dependency). Addresses are personal data: nothing here is ever
served to a tenant, and they are erased after 90 days (`visitors.purge_ips`).
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..services import settings_store, speech_limits, visitors
from .admin import require_admin

router = APIRouter(prefix="/admin/anonymous", tags=["admin"],
                   dependencies=[Depends(require_admin)])


@router.get("/visitors")
async def list_visitors(days: int = visitors.DEFAULT_PERIOD, q: str | None = None,
                        sort: str | None = None, dir: str | None = None,
                        limit: int = 50, offset: int = 0):
    """One row per address over the last `days` (1 = today, 7, 30, 90): first and last seen,
    AI calls, tokens, cost, the day counters, today's spend and the rule. `caps` are the
    anonymous tier's spend caps, so the page can show today against them."""
    out = await visitors.list_visitors(days=days, q=q, sort=sort, dir_=dir, limit=limit,
                                       offset=offset)
    cfg = await settings_store.get_anonymous_config()
    out["caps"] = {k: cfg.get(k) or 0 for k in ("max_tokens_per_day", "max_usd_per_day",
                                               "max_usd_total_per_day")}
    return out


@router.get("/speech-rate")
async def speech_rate():
    """How many characters a second of generated speech is on this deployment: what a clip
    limit in seconds is turned into characters with (`speech_limits.chars_per_second`), and
    whether it was measured here or is still the providers' rule of thumb."""
    return await speech_limits.rate_info()


@router.get("/ip-rules")
async def list_rules():
    return {"rules": await visitors.list_rules(), "limit_keys": list(visitors.RULE_LIMIT_KEYS)}


class RuleBody(BaseModel):
    blocked: bool = False
    # Only the keys the operator sets (visitors.RULE_LIMIT_KEYS); the whole blob is replaced.
    limits: dict | None = None
    note: str | None = None


@router.put("/ip-rules/{ip:path}")
async def put_rule(ip: str, body: RuleBody):
    """Create or replace the rule for ONE address. `{ip:path}` because an IPv6 address is
    full of colons and a client may leave them unescaped."""
    try:
        return await visitors.put_rule(ip, blocked=body.blocked, limits=body.limits,
                                       note=body.note)
    except visitors.RuleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/ip-rules/{ip:path}")
async def delete_rule(ip: str):
    if not await visitors.delete_rule(ip):
        raise HTTPException(status_code=404, detail="No rule for that address")
    return {"ip": visitors.norm_ip(ip), "deleted": True}
