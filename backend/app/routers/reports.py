"""Call reports: metadata in, an embedded read-only report out (docs/REPORTS.md).

  POST /v1/calls/meta              the tenant's server (workspace API key, or the owner): call
                                   metadata, up to 1,000 calls; stored exactly as sent.
  POST /v1/reports/links           the tenant's server: a one-time link for its report iframe.
  POST /reports/session            the report page: the link's ticket → a read-only session.
  POST /reports/session/refresh    the report page: renew the session while it is open.
  GET  /reports/options|summary|groups|calls|calls/{id}
                                   the report page, with `X-Report-Token`: that workspace only.
  GET  /reports/calls/{id}/audio?t=…  the player (an <audio> element cannot send a header).

The report routes accept ONLY a report session (services/report_auth.py), and a report session is
accepted nowhere else: it reads one workspace's report and cannot change anything.
"""
import logging

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from ..services import call_meta, report_auth, reports
from ..services.auth import Principal, resolve_principal
from .recordings import _media_type, _stored_file

log = logging.getLogger("cq")

router = APIRouter(tags=["reports"])


def _err(status: int, detail: str, code: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": detail, "code": code})


def _workspace_writer(p: Principal = Depends(resolve_principal)) -> Principal:
    """The workspace's API key, its owner, or the superadmin acting as it."""
    if not p.is_tenant:
        raise HTTPException(status_code=401, detail="Workspace API key required")
    if not p.may_configure_workspace:
        raise HTTPException(status_code=403,
                            detail="Only the workspace owner or its API key can do this.")
    return p


def _public_base(request: Request) -> str:
    """This deployment's public origin, as the caller reached it (nginx sets the headers)."""
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "https")
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") \
        or request.url.netloc
    return f"{proto.split(',')[0].strip()}://{host.split(',')[0].strip()}"


# ---- metadata -----------------------------------------------------------------------------------
@router.post("/v1/calls/meta")
async def post_call_meta(body: dict = Body(...), p: Principal = Depends(_workspace_writer)):
    try:
        return await call_meta.store_many(str(p.client_id), body.get("calls"))
    except call_meta.MetaError as exc:
        return _err(400, str(exc), "invalid")


# ---- links and sessions -------------------------------------------------------------------------
@router.post("/v1/reports/links")
async def post_report_link(request: Request, body: dict | None = Body(default=None),
                           p: Principal = Depends(_workspace_writer)):
    try:
        opts = report_auth.link_options(body)
    except ValueError as exc:
        return _err(400, str(exc), "invalid")
    ticket = report_auth.make_link_ticket(str(p.client_id), opts)
    log.info("report link for client=%s (%s) parent=%s user=%s", p.client_id, p.audit_actor,
             opts["parent_origin"], opts["user"])
    # The ticket rides in the fragment: a browser never sends it to a server or a log.
    return {"url": f"{_public_base(request)}/embed/report#t={ticket}",
            "expires_in": report_auth.TICKET_TTL_S}


class SessionIn(BaseModel):
    ticket: str = Field(min_length=1, max_length=4096)
    # Where the page found itself embedded (its parent's origin), when it could tell.
    parent: str | None = Field(default=None, max_length=300)


@router.post("/reports/session")
async def open_report_session(body: SessionIn):
    try:
        return await report_auth.open_session(body.ticket, body.parent)
    except report_auth.ReportAuthError as exc:
        return _err(exc.status, exc.detail, exc.code)


def _token(x_report_token: str | None = Header(default=None, alias="X-Report-Token")) -> str | None:
    return x_report_token


@router.post("/reports/session/refresh")
async def refresh_report_session(token: str | None = Depends(_token)):
    try:
        return await report_auth.refresh(token)
    except report_auth.ReportAuthError as exc:
        return _err(exc.status, exc.detail, exc.code)


def _session(token: str | None = Depends(_token)) -> dict:
    s = report_auth.read_session(token)
    if s is None:
        raise HTTPException(status_code=401, detail="The report session has ended. "
                                                    "Open the page again.")
    return s


def _filters(request: Request, s: dict) -> reports.Filters:
    weak = (s.get("opt") or {}).get("weak_below") or report_auth.DEFAULT_WEAK_BELOW
    try:
        return reports.parse_filters(request.query_params, weak)
    except reports.ReportError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---- the report ---------------------------------------------------------------------------------
@router.get("/reports/options")
async def report_options(s: dict = Depends(_session)):
    return await reports.options(s["cid"])


@router.get("/reports/summary")
async def report_summary(request: Request, s: dict = Depends(_session)):
    return await reports.summary(s["cid"], _filters(request, s))


@router.get("/reports/groups")
async def report_groups(request: Request, by: str = Query("operator", max_length=120),
                        s: dict = Depends(_session)):
    try:
        return await reports.groups(s["cid"], _filters(request, s), by)
    except reports.ReportError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/reports/calls")
async def report_calls(request: Request, sort: str = Query("new", max_length=20),
                       page: int = Query(1, ge=1, le=10_000), s: dict = Depends(_session)):
    try:
        return await reports.calls(s["cid"], _filters(request, s), sort=sort, page=page)
    except reports.ReportError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/reports/calls/{job_id}")
async def report_call(job_id: str, s: dict = Depends(_session)):
    weak = (s.get("opt") or {}).get("weak_below") or report_auth.DEFAULT_WEAK_BELOW
    out = await reports.call(s["cid"], job_id, float(weak))
    if out is None:
        raise HTTPException(status_code=404, detail="Call not found")
    if out.pop("has_audio"):
        out["audio_url"] = (f"/reports/calls/{out['id']}/audio?t="
                            f"{report_auth.audio_token(s['cid'], out['id'])}")
    else:
        out["audio_url"] = None
    return out


@router.get("/reports/calls/{job_id}/audio")
async def report_call_audio(job_id: str, t: str | None = Query(default=None, max_length=4096)):
    """The recording's bytes for the report's player. 404 for a token of another recording, an
    expired one, another workspace's call, and audio the retention purge took — the same answer."""
    cid = report_auth.read_audio(t, job_id)
    row = await reports.audio_row(cid, job_id) if cid else None
    path = _stored_file(row["audio_path"]) if row else None
    if path is None:
        raise HTTPException(status_code=404, detail="Audio not available")
    return FileResponse(path, media_type=_media_type(row["content_type"], path),
                        filename=row["filename"] or f"call-{job_id[:8]}{path.suffix}",
                        content_disposition_type="inline",
                        headers={"Cache-Control": "private, no-store"})
