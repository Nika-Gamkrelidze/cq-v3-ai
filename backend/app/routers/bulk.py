"""Bulk analysis — the HTTP side (services/bulk.py has the rules; docs/BULK_ANALYSIS.md the design).

  POST /bulk                     {mode: economy|now, checks: [...], name?} -> an open run
  POST /bulk/{id}/files          one file per request (multipart `file`, optional `external_ref`)
  POST /bulk/{id}/start          the worker begins; no more files after this
  POST /bulk/{id}/cancel         stop: files not yet transcribed are not started
  GET  /bulk                     the workspace's runs, newest first, with counts
  GET  /bulk/{id}                one run with every file and each check's state
  GET  /bulk/settings            how long the audio of bulk-analysed calls is kept (any member)
  PUT  /bulk/settings            change it (owner / API key / superadmin acting as the workspace)

A file may carry `meta` (form field, JSON): the call's metadata for the reports
(services/call_meta.py, docs/REPORTS.md §2). Bad metadata never refuses the file: the item says
`meta_error`.

Workspace principals only (owner, member, API key, the operator acting as the workspace). The
same routes are mounted under /v1 for the partner API (main.py): a server holding the workspace's
API key runs bulk analysis exactly as the page does.
"""
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from ..services import bulk
from ..services.auth import Principal, resolve_principal

router = APIRouter(tags=["bulk"])


def _workspace(principal: Principal = Depends(resolve_principal)) -> Principal:
    if principal.kind == "tenant" and principal.client_id:
        return principal
    if principal.kind == "anonymous":
        raise HTTPException(status_code=401, detail="Sign in to run a bulk analysis.")
    raise HTTPException(status_code=403, detail="Bulk analysis is for a workspace account.")


def _http(exc: bulk.BulkError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.detail)


async def _actor(principal: Principal) -> str | None:
    from .recordings import _actor_name
    return await _actor_name(principal)


class SettingsBody(BaseModel):
    audio_days: int


# Before /bulk/{run_id}: "settings" is not a run id.
@router.get("/bulk/settings")
async def get_settings(principal: Principal = Depends(_workspace)):
    return await bulk.get_settings(principal.client_id)


@router.put("/bulk/settings")
async def put_settings(body: SettingsBody, principal: Principal = Depends(_workspace)):
    if not principal.may_configure_workspace:
        raise HTTPException(status_code=403, detail="Only the workspace owner can change this.")
    try:
        return await bulk.set_settings(principal.client_id, audio_days=body.audio_days,
                                       actor=principal.audit_actor)
    except bulk.BulkError as exc:
        raise _http(exc) from exc


class RunBody(BaseModel):
    mode: str
    checks: list[str]
    name: str | None = None


@router.post("/bulk", status_code=201)
async def create_run(body: RunBody, principal: Principal = Depends(_workspace)):
    try:
        return await bulk.create_run(principal, mode=body.mode, checks=body.checks,
                                     name=body.name, actor=await _actor(principal),
                                     origin="api" if principal.via == "apikey" else "workspace")
    except bulk.BulkError as exc:
        raise _http(exc) from exc


@router.post("/bulk/{run_id}/files", status_code=201)
async def add_file(run_id: str, file: UploadFile = File(...),
                   external_ref: str | None = Form(default=None),
                   meta: str | None = Form(default=None),
                   principal: Principal = Depends(_workspace)):
    data = await file.read()
    try:
        return await bulk.add_file(principal, run_id, filename=file.filename,
                                   content_type=file.content_type, data=data,
                                   actor=await _actor(principal), external_ref=external_ref,
                                   meta=meta)
    except bulk.BulkError as exc:
        raise _http(exc) from exc


@router.post("/bulk/{run_id}/start")
async def start_run(run_id: str, principal: Principal = Depends(_workspace)):
    try:
        return await bulk.start_run(principal, run_id)
    except bulk.BulkError as exc:
        raise _http(exc) from exc


@router.post("/bulk/{run_id}/cancel")
async def cancel_run(run_id: str, principal: Principal = Depends(_workspace)):
    try:
        return await bulk.cancel_run(principal, run_id)
    except bulk.BulkError as exc:
        raise _http(exc) from exc


@router.get("/bulk")
async def list_runs(limit: int = 50, principal: Principal = Depends(_workspace)):
    return {"runs": await bulk.list_runs(principal.client_id, limit),
            "limits": {"max_files": bulk.MAX_FILES, "max_bytes": bulk.MAX_BYTES,
                       "checks": list(bulk.CHECKS), "modes": list(bulk.MODES)}}


@router.get("/bulk/{run_id}")
async def get_run(run_id: str, principal: Principal = Depends(_workspace)):
    run = await bulk.get_run(principal.client_id, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Bulk run not found.")
    return run
