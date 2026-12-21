"""Call reports: metadata and audio in, an embedded report (and its settings) out
(docs/REPORTS.md).

The tenant's server (workspace API key, or the owner):
  POST /v1/calls/meta              call metadata, up to 1,000 calls; stored exactly as sent.
  PUT  /v1/calls/days/{day}        "every call of this day has been sent".
  GET  /v1/calls/missing           what CQ still lacks from the last 7 days (days, picked audio).
  POST /v1/calls/audio             the audio of one picked call (services/intake.py).
  POST /v1/reports/links           a one-time link for its report iframe (`can_edit` per person).
The superadmin:
  POST /admin/reports/{tenant_id}/link   the same link for CQ's console ("Open report").
The report page, with `X-Report-Token` (that workspace only):
  POST /reports/session[/refresh]  the link's ticket → a session; renew it.
  GET  /reports/options|summary|groups|calls|calls/{id}|runs
  GET  /reports/settings|rubric|rescore|retry      and, when the link allows editing:
  PUT  /reports/settings|rubric, POST /reports/rescore, POST /reports/retry (failed calls again)
  GET  /reports/calls/{id}/audio?t=…  the player (an <audio> element cannot send a header).

The report routes accept ONLY a report session (services/report_auth.py), and a report session is
accepted nowhere else. A session reads one workspace's report; it changes that workspace's
analysis settings and rubric only when the tenant's server said `can_edit` for that person.
"""
import logging

from fastapi import (APIRouter, Body, Depends, File, Form, Header, HTTPException, Query, Request,
                     UploadFile)
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from ..db import pool
from ..services import call_meta, intake, playable, report_auth, reports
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


@router.put("/v1/calls/days/{day}")
async def put_call_day(day: str, body: dict | None = Body(default=None),
                       p: Principal = Depends(_workspace_writer)):
    try:
        return await intake.mark_day(str(p.client_id), day, body)
    except intake.IntakeError as exc:
        return _err(exc.status, exc.detail, exc.code)


@router.get("/v1/calls/missing")
async def get_missing(p: Principal = Depends(_workspace_writer)):
    return await intake.missing(str(p.client_id))


@router.get("/v1/calls/days")
async def get_days(days: int = Query(default=31, ge=1, le=intake.MAX_LIST_DAYS),
                   p: Principal = Depends(_workspace_writer)):
    return await intake.day_list(str(p.client_id), days)


@router.post("/v1/calls/audio")
async def post_call_audio(file: UploadFile = File(...),
                          external_ref: str | None = Form(default=None),
                          meta: str | None = Form(default=None),
                          backfill_day: str | None = Form(default=None),
                          p: Principal = Depends(_workspace_writer)):
    data = await file.read()
    try:
        status, out = await intake.add_audio(
            p, external_ref=external_ref, filename=file.filename,
            content_type=file.content_type, data=data, meta=meta, actor=p.audit_actor,
            backfill_day=backfill_day)
    except intake.IntakeError as exc:
        return _err(exc.status, exc.detail, exc.code)
    return JSONResponse(status_code=status, content=out)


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


@router.post("/admin/reports/{tenant_id}/link")
async def admin_report_link(tenant_id: str, request: Request,
                            body: dict | None = Body(default=None),
                            p: Principal = Depends(resolve_principal)):
    """CQ's console: open any workspace's widget, with edit rights, outside a tenant's app."""
    if not p.is_superadmin:
        raise HTTPException(status_code=401, detail="Superadmin required")
    async with pool().acquire() as conn:
        ok = await conn.fetchval("SELECT 1 FROM clients WHERE id = $1::uuid", tenant_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Tenant not found")
    body = body or {}
    try:
        opts = report_auth.link_options({"lang": body.get("lang") or "en",
                                         "theme": body.get("theme") or "light",
                                         "user": "CQ superadmin", "can_edit": True})
    except ValueError as exc:
        return _err(400, str(exc), "invalid")
    ticket = report_auth.make_link_ticket(tenant_id, opts)
    log.info("report link for client=%s by the superadmin", tenant_id)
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
                       page: int = Query(1, ge=1, le=10_000),
                       scope: str = Query("analysed", max_length=20), s: dict = Depends(_session)):
    try:
        return await reports.calls(s["cid"], _filters(request, s), sort=sort, page=page,
                                   scope=scope)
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
    # A PBX codec no browser decodes (GPI's raw GSM) is played from an MP3 copy (services/playable).
    play, converted = await playable.for_player(path, row["content_type"])
    if converted:
        return FileResponse(play, media_type="audio/mpeg",
                            filename=playable.player_name(row["filename"], f"call-{job_id[:8]}"),
                            content_disposition_type="inline",
                            headers={"Cache-Control": "private, no-store"})
    return FileResponse(path, media_type=_media_type(row["content_type"], path),
                        filename=row["filename"] or f"call-{job_id[:8]}{path.suffix}",
                        content_disposition_type="inline",
                        headers={"Cache-Control": "private, no-store"})


# ---- the widget's own tabs: runs, settings, rubric, re-score -------------------------------------------
def _editor(s: dict = Depends(_session)) -> dict:
    """A session whose link allows changing the settings (`can_edit`)."""
    if not (s.get("opt") or {}).get("can_edit"):
        raise HTTPException(status_code=403, detail="This report link can only view.")
    return s


def _intake_err(exc: intake.IntakeError) -> JSONResponse:
    return _err(exc.status, exc.detail, exc.code)


@router.get("/reports/runs")
async def report_runs(days: int = Query(intake.RUNS_DAYS, ge=1, le=60),
                      s: dict = Depends(_session)):
    return await intake.runs(s["cid"], days)


@router.get("/reports/settings")
async def report_settings(s: dict = Depends(_session)):
    out = await intake.get_settings(s["cid"])
    out["changes"] = await intake.changes(s["cid"])
    out["can_edit"] = bool((s.get("opt") or {}).get("can_edit"))
    return out


@router.put("/reports/settings")
async def put_report_settings(body: dict = Body(...), s: dict = Depends(_editor)):
    try:
        out = await intake.set_settings(s["cid"], body, report_auth.actor(s["opt"]))
    except intake.IntakeError as exc:
        return _intake_err(exc)
    out["changes"] = await intake.changes(s["cid"])
    out["can_edit"] = True
    return out


class RubricDimension(BaseModel):
    key: str | None = None
    name: str = Field(max_length=200)
    description: str | None = Field(default="", max_length=4000)
    guidance: str | None = Field(default="", max_length=4000)
    weight: float = 0.0
    source: str | None = None        # a measured (system) dimension's marker; must round-trip


class RubricIn(BaseModel):
    dimensions: list[RubricDimension] = Field(max_length=40)
    rubric: str | None = Field(default="", max_length=8000)


@router.get("/reports/rubric")
async def report_rubric(s: dict = Depends(_session)):
    out = await intake.get_rubric(s["cid"])
    out["can_edit"] = bool((s.get("opt") or {}).get("can_edit"))
    return out


@router.put("/reports/rubric")
async def put_report_rubric(body: RubricIn, s: dict = Depends(_editor)):
    try:
        out = await intake.set_rubric(s["cid"], [d.model_dump() for d in body.dimensions],
                                      body.rubric or "", report_auth.actor(s["opt"]))
    except intake.IntakeError as exc:
        return _intake_err(exc)
    out["can_edit"] = True
    return out


@router.get("/reports/retry")
async def report_retry_plan(days: str = Query(..., max_length=1000), s: dict = Depends(_session)):
    """What retrying the failed calls of these days (YYYY-MM-DD, comma separated) would do."""
    try:
        return await intake.retry_plan(s["cid"], days=[d for d in days.split(",") if d.strip()])
    except intake.IntakeError as exc:
        return _intake_err(exc)


class RetryIn(BaseModel):
    days: list[str] | None = Field(default=None, max_length=intake.MAX_RETRY_DAYS)
    refs: list[str] | None = Field(default=None, max_length=intake.MAX_RETRY_REFS)


@router.post("/reports/retry")
async def post_retry(body: RetryIn, s: dict = Depends(_editor)):
    """Run the failed calls of the chosen days, or the chosen calls, again from CQ's side."""
    try:
        out = await intake.retry_calls(s["cid"], days=body.days, refs=body.refs,
                                       actor=report_auth.actor(s["opt"]))
    except intake.IntakeError as exc:
        return _intake_err(exc)
    return JSONResponse(status_code=201 if out["calls"] else 200, content=out)


@router.get("/reports/rescore")
async def report_rescores(s: dict = Depends(_session)):
    return {"runs": await intake.rescores(s["cid"])}


class RescoreIn(BaseModel):
    from_: str = Field(alias="from", max_length=10)
    to: str = Field(max_length=10)


@router.post("/reports/rescore")
async def post_rescore(body: RescoreIn, s: dict = Depends(_editor)):
    try:
        out = await intake.start_rescore(s["cid"], body.from_, body.to,
                                         report_auth.actor(s["opt"]))
    except intake.IntakeError as exc:
        return _intake_err(exc)
    return JSONResponse(status_code=201, content=out)
