"""Calls a tenant's own system sends for analysis, and the report widget's settings
(docs/REPORTS.md §1 and §5; routers/reports.py).

Decided with the owner on 2026-12-08, after a first version had put settings, sampling and run
bookkeeping into the tenant's project: the tenant's system keeps ONE setting — how many calls a
day it picks for analysis (every Nth call of each operator, at least one each) — and a nightly
sender. Everything else lives here and in the widget:

* **settings** (`report_settings`, no row = the defaults): which checks run, Economy or Now, and
  CQ's own maximum calls a day — a safety net against a sender that sends far more than meant.
  How long the audio is kept is the workspace's `bulk_settings.audio_days` (7..90).
* **intake**: the sender posts the metadata of EVERY call of a day (the picked ones marked
  `picked: true`, services/call_meta.py), says the day is complete (`call_days`), then uploads the
  audio of each picked call. Each file becomes an item of the workspace's intake run of that
  arrival day (`bulk_runs.origin = 'intake'`), which cq-worker runs like any bulk run.
* **missing**: what CQ still lacks from the last 7 days — whole days, and picked calls whose audio
  never arrived. The sender asks every night and re-sends; it keeps no bookkeeping of its own.
* **backfill** (2026-12-21): a person at the tenant's system sends chosen past days again, with
  today's settings. Such audio carries `backfill_day`: the day gets a run and a daily maximum of
  its own, so ten days sent together do not share one day's 300, and a call that arrived before
  but failed (or lacks a check that is ticked now) is analysed again instead of answering
  "already" (`_redo_checks`). `day_list` is the table that person chooses from.
* **retry** (2026-12-21): calls that arrived but could not be analysed (no credit at the AI
  provider, a provider outage, a transcription that failed) are listed on the Runs tab with the
  reason, and an editor runs them again from CQ's side: the stored recording or transcript is
  used, only what failed or is missing runs, nothing is re-sent by the tenant. A retry is an
  item in the run of the call's day, so every count of the Runs tab follows it.
* **runs**: per call day, what arrived and how far the analysis got (the widget's Runs tab).
* **re-score**: score a period again with the current rubric, from the stored transcripts.
* **changes**: who changed what in the widget.

Every query is scoped by `client_id`.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from ..db import pool
from . import analysis, bulk, call_meta, limits, scoring_store
from .auth import Principal

log = logging.getLogger("cq")

TZ_NAME = "Asia/Tbilisi"
TZ = ZoneInfo(TZ_NAME)
ORIGIN = "intake"
RESCORE = "rescore"
DEFAULTS = {"checks": ["semantic", "score"], "mode": "economy", "daily_max": 300}
MAX_DAILY = 5000
MISSING_DAYS = 7
MAX_LIST_DAYS = 60
MAX_MISSING_AUDIO = 1000
RUNS_DAYS = 14
MAX_RESCORE = 2000
STALE_RECEIVING = "1 hour"     # an upload that died between its two steps is re-requested
MAX_RETRY = 1000               # calls started again by one press (the rest stays for the next)
MAX_RETRY_DAYS = 62
MAX_RETRY_REFS = 200
MAX_FAILED = 5000              # failed calls read at once
REASON_LEN = 160


class IntakeError(Exception):
    def __init__(self, status: int, detail: str, code: str = "invalid"):
        super().__init__(detail)
        self.status, self.detail, self.code = status, detail, code


def _iso(v):
    return v.isoformat() if v else None


def today() -> date:
    return datetime.now(TZ).date()


def _start_of(day: date) -> datetime:
    return datetime.combine(day, time.min, TZ)


def workspace(client_id: str, via: str = "report") -> Principal:
    """The workspace as a principal, for the rules that take one (feature switches, units, the
    rubric). An owner-shaped principal of THAT workspace only."""
    return Principal(kind="tenant", client_id=str(client_id), role="owner", via=via)


def _from_bulk(exc: bulk.BulkError) -> IntakeError:
    return IntakeError(exc.status, exc.detail)


# ---- settings ---------------------------------------------------------------------------------------
async def get_settings(client_id: str) -> dict:
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            "SELECT checks, mode, daily_max, updated_at, updated_by FROM report_settings "
            "WHERE client_id = $1", client_id)
    audio = await bulk.get_settings(client_id)
    out = dict(DEFAULTS) if row is None else {
        "checks": list(row["checks"] or []), "mode": row["mode"], "daily_max": int(row["daily_max"])}
    out.update({"audio_days": audio["audio_days"], "is_default": row is None,
                "updated_at": _iso(row["updated_at"]) if row else None,
                "updated_by": row["updated_by"] if row else None,
                "limits": {"checks": list(bulk.CHECKS), "modes": list(bulk.MODES),
                           "max_daily": MAX_DAILY, "min_audio_days": bulk.MIN_AUDIO_DAYS,
                           "max_audio_days": bulk.MAX_AUDIO_DAYS}})
    return out


def _whole(value, name: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value:
        raise IntakeError(400, f"{name} must be a whole number")
    if not low <= int(value) <= high:
        raise IntakeError(400, f"{name} must be from {low} to {high}")
    return int(value)


async def set_settings(client_id: str, body: dict, actor: str) -> dict:
    """Change what was sent; the rest stays. Refuses checks the workspace cannot run (no knowledge
    base for a fact-check, no rubric for a score, a feature switched off). Logged in
    `report_changes`. Applies to calls that arrive from now on."""
    if not isinstance(body, dict):
        raise IntakeError(400, "Send the settings as an object")
    before = await get_settings(client_id)
    try:
        mode, checks = await bulk.validate(workspace(client_id), body.get("mode", before["mode"]),
                                           body.get("checks", before["checks"]))
    except bulk.BulkError as exc:
        raise _from_bulk(exc) from exc
    except HTTPException as exc:                     # a feature switched off for the workspace
        raise IntakeError(exc.status_code, str(exc.detail)) from exc
    daily_max = _whole(body.get("daily_max", before["daily_max"]), "daily_max", 0, MAX_DAILY)
    audio_days = before["audio_days"]
    if "audio_days" in body:
        audio_days = _whole(body["audio_days"], "audio_days", bulk.MIN_AUDIO_DAYS,
                            bulk.MAX_AUDIO_DAYS)
    after = {"checks": checks, "mode": mode, "daily_max": daily_max, "audio_days": audio_days}
    changed = {k: [before[k], v] for k, v in after.items() if before[k] != v}
    if not changed:
        return before
    if "audio_days" in changed:
        await bulk.set_settings(client_id, audio_days=audio_days, actor=actor)
    async with pool().acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                """INSERT INTO report_settings (client_id, checks, mode, daily_max, updated_at,
                                               updated_by)
                   VALUES ($1, $2, $3, $4, now(), $5)
                   ON CONFLICT (client_id) DO UPDATE SET checks = EXCLUDED.checks,
                       mode = EXCLUDED.mode, daily_max = EXCLUDED.daily_max,
                       updated_at = now(), updated_by = EXCLUDED.updated_by""",
                client_id, checks, mode, daily_max, actor)
            await _log(conn, client_id, actor, "settings", changed)
    return await get_settings(client_id)


async def _log(conn, client_id: str, actor: str | None, what: str, detail: dict) -> None:
    await conn.execute(
        "INSERT INTO report_changes (client_id, actor, what, detail) VALUES ($1, $2, $3, $4::jsonb)",
        client_id, actor, what, json.dumps(detail, ensure_ascii=False, default=str))


async def log_change(client_id: str, actor: str | None, what: str, detail: dict) -> None:
    async with pool().acquire() as conn:
        await _log(conn, client_id, actor, what, detail)


async def changes(client_id: str, limit: int = 30) -> list[dict]:
    async with pool().acquire() as conn:
        rows = await conn.fetch(
            "SELECT at, actor, what, detail FROM report_changes WHERE client_id = $1 "
            "ORDER BY at DESC, id DESC LIMIT $2", client_id, max(1, min(int(limit), 200)))
    out = []
    for r in rows:
        detail = r["detail"]
        if isinstance(detail, str):
            try:
                detail = json.loads(detail)
            except ValueError:
                detail = {}
        out.append({"at": _iso(r["at"]), "actor": r["actor"], "what": r["what"],
                    "detail": detail or {}})
    return out


# ---- the rubric (the widget's Rubric tab) -------------------------------------------------------------
async def get_rubric(client_id: str) -> dict:
    return await scoring_store.get_active_config_for(workspace(client_id))


async def set_rubric(client_id: str, dimensions: list[dict], rubric: str, actor: str) -> dict:
    """A new active version of the workspace's rubric (the store's own rules: weights total 100,
    the measured dimensions keep their name and only take a weight). Old scorecards keep the
    version they were scored with (`config_version`) until someone re-scores a period."""
    try:
        saved = await scoring_store.save_config(client_id, dimensions, rubric or "", actor)
    except ValueError as exc:
        raise IntakeError(400, str(exc)) from exc
    await log_change(client_id, actor, "rubric", {"version": saved.get("version")})
    return saved


# ---- intake: metadata days, audio, what is missing ---------------------------------------------------
def _parse_day(value: str) -> date:
    try:
        day = date.fromisoformat(str(value))
    except ValueError:
        raise IntakeError(400, "day must be a date such as 2026-12-07") from None
    if day > today():
        raise IntakeError(400, "day cannot be in the future")
    return day


async def mark_day(client_id: str, day: str, body: dict | None) -> dict:
    """The sender says it has sent the metadata of every call of `day` (Tbilisi date)."""
    body = body or {}
    d = _parse_day(day)
    calls = _whole(body.get("calls", 0), "calls", 0, 1_000_000)
    picked = _whole(body.get("picked", 0), "picked", 0, 1_000_000)
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            """INSERT INTO call_days (client_id, day, calls, picked, received_at)
               VALUES ($1, $2, $3, $4, now())
               ON CONFLICT (client_id, day) DO UPDATE SET calls = EXCLUDED.calls,
                   picked = EXCLUDED.picked, received_at = now()
               RETURNING day, calls, picked, received_at""", client_id, d, calls, picked)
    return {"day": row["day"].isoformat(), "calls": row["calls"], "picked": row["picked"],
            "received_at": _iso(row["received_at"])}


# An intake file of this call that counts as received: anything but an upload that died between
# its two steps more than an hour ago.
_RECEIVED = f"""
    EXISTS (SELECT 1 FROM bulk_items b JOIN bulk_runs r ON r.id = b.run_id
             WHERE b.client_id = m.client_id AND b.external_ref = m.external_ref
               AND r.origin = '{ORIGIN}'
               AND NOT (b.status = 'receiving' AND b.created_at < now() - interval '{STALE_RECEIVING}'))
"""


async def missing(client_id: str) -> dict:
    """What CQ still lacks from the last MISSING_DAYS days: days whose metadata was never marked
    complete (only after the first day this workspace ever completed — a new sender does not
    back-fill a week), and picked calls whose audio never arrived."""
    now_day = today()
    since = now_day - timedelta(days=MISSING_DAYS)
    async with pool().acquire() as conn:
        first = await conn.fetchval("SELECT min(day) FROM call_days WHERE client_id = $1",
                                    client_id)
        marked = {r["day"] for r in await conn.fetch(
            "SELECT day FROM call_days WHERE client_id = $1 AND day >= $2", client_id, since)}
        audio = await conn.fetch(
            f"""SELECT m.external_ref,
                       (COALESCE(m.call_started_at, m.created_at) AT TIME ZONE '{TZ_NAME}')::date
                           AS day
                  FROM call_meta m
                 WHERE m.client_id = $1 AND m.picked AND m.job_id IS NULL
                   AND COALESCE(m.call_started_at, m.created_at) >= $2
                   AND COALESCE(m.call_started_at, m.created_at) < $3
                   AND NOT {_RECEIVED}
                 ORDER BY 2, 1 LIMIT {MAX_MISSING_AUDIO}""",
            client_id, _start_of(since), _start_of(now_day))
    days = []
    if first is not None:
        d = max(first, since)
        while d < now_day:
            if d not in marked:
                days.append(d.isoformat())
            d += timedelta(days=1)
    return {"days": days,
            "audio": [{"external_ref": r["external_ref"], "day": r["day"].isoformat()}
                      for r in audio]}


async def day_list(client_id: str, days: int = 31) -> dict:
    """The last `days` days before today, newest first, every date included: was the day marked
    complete, and what CQ has of it. The tenant's page for sending past days again reads it."""
    days = max(1, min(int(days), MAX_LIST_DAYS))
    now_day = today()
    since = now_day - timedelta(days=days)
    async with pool().acquire() as conn:
        counted = {r["day"]: r for r in await conn.fetch(_RUNS, client_id, _start_of(since))}
        declared = {r["day"]: r for r in await conn.fetch(
            "SELECT day, calls, picked FROM call_days WHERE client_id = $1 AND day >= $2",
            client_id, since)}
    out = []
    for back in range(1, days + 1):
        d = now_day - timedelta(days=back)
        c, k = counted.get(d), declared.get(d)
        row = {key: int(c[key] or 0) if c else 0 for key in _DAY_COUNTS}
        if k is not None:
            row["calls"] = max(row["calls"], int(k["calls"]))
        out.append({"day": d.isoformat(), "complete": k is not None, **row})
    return {"days": out}


async def _backfill_run(conn, client_id: str, day: date, mode: str, checks: list[str],
                        actor: str | None):
    """The run of a day being sent again: one per day of calls, per day it is sent, per setting (a
    run's checks are fixed, and a backfill uses the settings of the moment). Caller holds the
    workspace's intake lock."""
    row = await conn.fetchrow(
        f"""SELECT id, checks FROM bulk_runs
             WHERE client_id = $1 AND origin = '{ORIGIN}' AND backfill_day = $2 AND mode = $3
               AND checks = $4::text[] AND created_at >= $5 AND status <> 'cancelled'
             ORDER BY created_at DESC LIMIT 1""",
        client_id, day, mode, checks, _start_of(today()))
    if row is not None:
        return row
    return await conn.fetchrow(
        f"""INSERT INTO bulk_runs (client_id, name, mode, checks, role, created_by, origin,
                                   backfill_day, status, started_at)
            VALUES ($1, $2, $3, $4::text[], 'owner', $5, '{ORIGIN}', $6, 'running', now())
            RETURNING id, checks""",
        client_id, f"Calls of {day.isoformat()} sent again", mode, checks, actor, day)


async def _needs(conn, client_id: str, job_ids: list, checks: list[str]) -> dict[str, dict]:
    """What each stored call still needs of `checks`, by job id (any number of calls, four
    queries): {"why": None | "gone" | "audio_gone", "transcribe": bool, "run": [checks]}.
    "gone" = the recording row was deleted; "audio_gone" = no transcript and no stored audio, so
    nothing can be read again. An empty "run" = nothing is missing."""
    ids = list(dict.fromkeys(str(j) for j in job_ids if j))
    out: dict[str, dict] = {j: {"why": "gone", "transcribe": False, "run": []} for j in ids}
    if not ids:
        return out
    jobs = await conn.fetch(
        f"""SELECT j.id, COALESCE(btrim(j.transcript), '') <> '' AS transcribed,
                   j.audio_path IS NOT NULL AS has_audio, j.scoring IS NOT NULL AS has_score,
                   {_HAS_CHECK_SQL["factcheck"]} AS has_factcheck,
                   {_HAS_CHECK_SQL["semantic"]} AS has_semantic
              FROM audio_jobs j WHERE j.client_id = $1::uuid AND j.id = ANY($2::uuid[])""",
        client_id, ids)
    crm = {str(r["job_id"]) for r in await conn.fetch(
        "SELECT DISTINCT job_id FROM crm_results WHERE client_id = $1::uuid "
        "AND job_id = ANY($2::uuid[])", client_id, ids)}
    summary = {str(r["j"]) for r in await conn.fetch(
        "SELECT job_ids[1] AS j FROM call_summaries WHERE client_id = $1::uuid "
        "AND cardinality(job_ids) = 1 AND job_ids[1] = ANY($2::uuid[])", client_id, ids)}
    nothing = {str(r["job_id"]) for r in await conn.fetch(
        "SELECT DISTINCT job_id FROM bulk_items WHERE client_id = $1::uuid "
        "AND job_id = ANY($2::uuid[]) AND checks -> 'factcheck' ->> 'error' = $3",
        client_id, ids, bulk.NOTHING_TO_CHECK)}
    for job in jobs:
        key = str(job["id"])
        if not job["transcribed"]:
            out[key] = ({"why": None, "transcribe": True, "run": list(checks)} if job["has_audio"]
                        else {"why": "audio_gone", "transcribe": False, "run": []})
            continue
        has = {"factcheck": job["has_factcheck"], "semantic": job["has_semantic"],
               "score": job["has_score"], "crm": key in crm, "summary": key in summary}
        run = [c for c in checks if not has[c] and not (c == "factcheck" and key in nothing)]
        # The score reads the fact-check and the tone check: a new one of either makes it stale.
        if "score" in checks and "score" not in run and any(c in run for c in MEASURED):
            run.append("score")
        out[key] = {"why": None, "transcribe": False, "run": run}
    return out


async def _redo_checks(conn, client_id: str, job_id, checks: list[str]) -> dict | None:
    """What a call that arrived before still needs of today's `checks`: {"transcribe": bool,
    "run": [checks]}. None = its recording cannot be used (deleted, or no transcript and no stored
    audio), so the file just sent is taken as a new one. An empty "run" = nothing is missing."""
    if job_id is None:
        return None
    need = (await _needs(conn, client_id, [job_id], checks)).get(str(job_id))
    if need is None or need["why"]:
        return None
    return {"transcribe": need["transcribe"], "run": need["run"]}


async def _intake_run(conn, client_id: str, day: date, mode: str, checks: list[str],
                      actor: str | None):
    """The workspace's intake run of arrival day `day`: created by the first file, re-opened when
    the worker closed it between two files. Caller holds the workspace's intake lock."""
    row = await conn.fetchrow(
        f"SELECT id, checks FROM bulk_runs WHERE client_id = $1 AND origin = '{ORIGIN}' "
        "AND intake_day = $2", client_id, day)
    if row is not None:
        return row
    return await conn.fetchrow(
        f"""INSERT INTO bulk_runs (client_id, name, mode, checks, role, created_by, origin,
                                   intake_day, status, started_at)
            VALUES ($1, $2, $3, $4, 'owner', $5, '{ORIGIN}', $6, 'running', now())
            RETURNING id, checks""",
        client_id, f"Calls received {day.isoformat()}", mode, checks, actor, day)


async def add_audio(principal: Principal, *, external_ref: str | None, filename: str | None,
                    content_type: str | None, data: bytes, meta: str | None,
                    actor: str | None, backfill_day: str | None = None) -> tuple[int, dict]:
    """One picked call's audio → (HTTP status, body).

    201 queued · 200 already (this call's audio arrived before — re-sending is safe) · 200
    over_limit (the widget's maximum calls a day is reached: the call is recorded, not analysed,
    and not asked for again). Units are paid as a bulk file pays them (one for the upload, one
    per check); a plan limit (429) leaves nothing behind, so the call is listed as missing and
    the sender tries again the next night.

    With `backfill_day` (the calls' own day, sent again on a person's request) the file belongs to
    that day's run and maximum, and a call that arrived before is not simply "already": what
    failed, was refused by the maximum, or is ticked now and missing is run again from the stored
    recording (201, `again: true`), one unit per check, plus one when it must be transcribed
    again. The new file is dropped then."""
    client_id = str(principal.client_id)
    ref = (external_ref or "").strip()[:call_meta.MAX_REF]
    if not ref:
        raise IntakeError(400, "external_ref is required")
    if not data:
        raise IntakeError(400, "Empty upload.")
    if len(data) > bulk.MAX_BYTES:
        raise IntakeError(413, "Audio file exceeds the 100 MB limit.")
    try:
        parsed = call_meta.parse_form_meta(meta)
        meta_error = None
    except call_meta.MetaError as exc:
        parsed, meta_error = None, str(exc)
    settings = await get_settings(client_id)
    try:                                   # before the lock: these read through other connections
        mode, checks = await bulk.validate(principal, settings["mode"], settings["checks"])
    except bulk.BulkError as exc:
        raise _from_bulk(exc) from exc
    filename = (filename or "audio").strip()[:255] or "audio"
    day = today()
    refill = _parse_day(backfill_day) if (backfill_day or "").strip() else None
    redo = None                            # a call of before, analysed again: {transcribe, run}
    async with pool().acquire() as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", f"intake:{client_id}")
            await conn.execute(
                f"""DELETE FROM bulk_items b USING bulk_runs r
                     WHERE r.id = b.run_id AND r.origin = '{ORIGIN}' AND b.client_id = $1
                       AND b.external_ref = $2 AND b.status = 'receiving'
                       AND b.created_at < now() - interval '{STALE_RECEIVING}'""", client_id, ref)
            prior = await conn.fetchrow(
                f"""SELECT b.id, b.status, b.job_id, b.error FROM bulk_items b
                      JOIN bulk_runs r ON r.id = b.run_id AND r.origin = '{ORIGIN}'
                     WHERE b.client_id = $1 AND b.external_ref = $2
                     ORDER BY b.created_at DESC LIMIT 1""", client_id, ref)
            if refill and prior is not None and (
                    prior["status"] == "over_limit"
                    or (prior["status"] in ("done", "error")
                        and prior["error"] != bulk.NOTHING_SAID)):
                redo = await _redo_checks(conn, client_id, prior["job_id"], checks)
                again = redo is None or bool(redo["run"])
            else:
                again = False
            if prior is not None and not again:
                return 200, {"status": "already", "item_id": str(prior["id"]),
                             "item_status": prior["status"],
                             "job_id": str(prior["job_id"]) if prior["job_id"] else None}
            if refill:
                run = await _backfill_run(conn, client_id, refill, mode, checks, actor)
                used = await conn.fetchval(
                    f"""SELECT count(DISTINCT i.external_ref) FROM bulk_items i
                         JOIN bulk_runs r ON r.id = i.run_id
                         WHERE r.client_id = $1 AND r.origin = '{ORIGIN}' AND r.backfill_day = $2
                           AND i.created_at >= $3 AND i.status <> 'over_limit'""",
                    client_id, refill, _start_of(day))
            else:
                run = await _intake_run(conn, client_id, day, mode, checks, actor)
                used = await conn.fetchval(
                    f"""SELECT count(*) FROM bulk_items i JOIN bulk_runs r ON r.id = i.run_id
                         WHERE r.client_id = $1 AND r.origin = '{ORIGIN}' AND r.intake_day = $2
                           AND i.status <> 'over_limit'""", client_id, day)
            if used >= settings["daily_max"]:
                if prior is not None:      # refused before, or its results of before stay
                    return 200, {"status": "over_limit", "item_id": str(prior["id"]),
                                 "daily_max": settings["daily_max"]}
                item = await conn.fetchval(
                    """INSERT INTO bulk_items (run_id, client_id, filename, size_bytes, external_ref,
                                               status, error, finished_at)
                       VALUES ($1, $2, $3, $4, $5, 'over_limit', $6, now()) RETURNING id""",
                    run["id"], client_id, filename, len(data), ref,
                    f"Over the maximum of {settings['daily_max']} calls a day.")
                return 200, {"status": "over_limit", "item_id": str(item),
                             "daily_max": settings["daily_max"]}
            item_id = await conn.fetchval(
                """INSERT INTO bulk_items (run_id, client_id, filename, size_bytes, external_ref,
                                           status)
                   VALUES ($1, $2, $3, $4, $5, 'receiving') RETURNING id""",
                run["id"], client_id, filename, len(data), ref)
    to_run = redo["run"] if redo else list(run["checks"])
    try:
        if redo is None or redo["transcribe"]:
            await limits.reserve(principal, "analyses", len(data))
        for _ in to_run:
            await limits.reserve(principal, "analyses")
    except Exception:
        async with pool().acquire() as conn:
            await conn.execute("DELETE FROM bulk_items WHERE id = $1 AND client_id = $2",
                               item_id, client_id)
        raise
    states = {}
    if redo:
        job_id = str(prior["job_id"])
        states = {c: {"status": "skipped", "error": KEPT} for c in run["checks"] if c not in to_run}
    else:
        job_id = await analysis.create_job(
            filename=filename, content_type=content_type, size_bytes=len(data),
            client_id=client_id, principal_kind="tenant", anon_key=None, status=bulk.JOB_STATUS,
            batch_id=str(run["id"]), external_ref=None, audio=data, user_id=None, source="audio",
            created_by=actor)
    async with pool().acquire() as conn:
        if redo is None:
            await bulk.apply_audio_days(conn, client_id, job_id)
        elif redo["transcribe"]:
            await conn.execute("UPDATE audio_jobs SET status = $3, error = NULL "
                               "WHERE id = $1::uuid AND client_id = $2::uuid",
                               job_id, client_id, bulk.JOB_STATUS)
        await conn.execute("UPDATE bulk_items SET job_id = $2::uuid, status = 'queued', "
                           "checks = $4::jsonb WHERE id = $1 AND client_id = $3",
                           item_id, job_id, client_id, json.dumps(states))
        await conn.execute("UPDATE bulk_runs SET status = 'running', finished_at = NULL, "
                           "started_at = COALESCE(started_at, now()) "
                           "WHERE id = $1 AND client_id = $2", run["id"], client_id)
    try:
        meta_error = await call_meta.attach(client_id, ref, {**(parsed or {}), "picked": True},
                                            str(job_id)) or meta_error
    except Exception as exc:  # noqa: BLE001 — the file is stored and paid; metadata can be re-sent
        log.warning("intake: metadata not stored for job %s: %s", job_id, exc)
        meta_error = "metadata could not be stored; send it again with POST /v1/calls/meta"
    out = {"status": "queued", "item_id": str(item_id), "job_id": str(job_id)}
    if redo:
        out.update({"again": True, "checks": to_run})
    if meta_error:
        out["meta_error"] = meta_error
    return 201, out


# ---- the Runs tab ------------------------------------------------------------------------------------
_DAY_COUNTS = ("calls", "picked", "received", "over_limit", "analysed", "failed", "in_progress",
               "check_errors", "missing")
_RUNS = f"""
WITH m AS (
    SELECT external_ref, picked, job_id,
           (COALESCE(call_started_at, created_at) AT TIME ZONE '{TZ_NAME}')::date AS day
      FROM call_meta
     WHERE client_id = $1 AND COALESCE(call_started_at, created_at) >= $2
),
it AS (
    SELECT DISTINCT ON (b.external_ref) b.external_ref, b.status, b.checks, b.error
      FROM bulk_items b JOIN bulk_runs r ON r.id = b.run_id AND r.origin = '{ORIGIN}'
     WHERE b.client_id = $1 AND b.external_ref IN (SELECT external_ref FROM m)
     ORDER BY b.external_ref, b.created_at DESC
)
SELECT m.day,
       count(*)                                                               AS calls,
       count(*) FILTER (WHERE m.picked)                                       AS picked,
       count(it.external_ref) FILTER (WHERE it.status <> 'over_limit')        AS received,
       count(*) FILTER (WHERE it.status = 'over_limit')                       AS over_limit,
       count(*) FILTER (WHERE it.status = 'done')                             AS analysed,
       count(*) FILTER (WHERE it.status = 'error')                            AS failed,
       count(*) FILTER (WHERE it.status IN ('receiving', 'queued', 'transcribing', 'checking'))
                                                                              AS in_progress,
       count(*) FILTER (WHERE it.status = 'done' AND jsonb_path_exists(
                               it.checks, '$.* ? (@.status == "error")'))     AS check_errors,
       count(*) FILTER (WHERE m.picked AND it.external_ref IS NULL AND m.job_id IS NULL)
                                                                              AS missing
  FROM m LEFT JOIN it ON it.external_ref = m.external_ref
 GROUP BY 1
"""

# The calls that arrived and could not be analysed: a call's NEWEST file is the failed one (an
# error that a retry or a backfill has since put right is not listed), and a placeholder whose
# upload died an hour ago is no file. $2/$3 bound the call's day, $4 = only these calls (or NULL).
_FAILED = f"""
WITH it AS (
    SELECT DISTINCT ON (b.external_ref) b.id, b.external_ref, b.status, b.error, b.checks,
           b.job_id, b.filename, b.size_bytes, b.created_at, m.operator_name, m.operator_id,
           (COALESCE(m.call_started_at, m.created_at, b.created_at) AT TIME ZONE '{TZ_NAME}')::date
               AS day
      FROM bulk_items b
      JOIN bulk_runs r ON r.id = b.run_id AND r.origin = '{ORIGIN}'
      LEFT JOIN call_meta m ON m.client_id = b.client_id AND m.external_ref = b.external_ref
     WHERE b.client_id = $1 AND b.external_ref IS NOT NULL
       AND NOT (b.status = 'receiving' AND b.created_at < now() - interval '{STALE_RECEIVING}')
       AND COALESCE(m.call_started_at, m.created_at, b.created_at) >= $2
       AND COALESCE(m.call_started_at, m.created_at, b.created_at) < $3
       AND ($4::text[] IS NULL OR b.external_ref = ANY($4::text[]))
     ORDER BY b.external_ref, b.created_at DESC
)
SELECT id, day, external_ref, operator_name, operator_id, status, error, checks, job_id, filename,
       size_bytes
  FROM it
 WHERE status = 'error' OR (status = 'done' AND jsonb_path_exists(
           checks, '$.* ? (@.status == "error")'))
 ORDER BY created_at DESC LIMIT {MAX_FAILED}
"""


def _checks_json(raw) -> dict:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def _failed_of(row) -> dict[str, str | None]:
    """The checks of a failed call that errored: {check: the provider's sentence}."""
    return {k: (v or {}).get("error") for k, v in _checks_json(row["checks"]).items()
            if isinstance(v, dict) and v.get("status") == "error"}


_REQUEST_ID = re.compile(r"\b(?:req|request)_[A-Za-z0-9]+\b")


def _clean(text) -> str:
    """One provider sentence, comparable between calls: no request ids, one line."""
    return re.sub(r"\s+", " ", _REQUEST_ID.sub("", str(text or ""))).strip()[:REASON_LEN]


def _reasons(rows) -> list[dict]:
    """Why the calls failed, most common first: {check (None = the call itself), error, calls}."""
    groups: dict[tuple, int] = {}
    for r in rows:
        if r["status"] == "error":
            keys = [(None, _clean(r["error"]))]
        else:
            keys = [(c, _clean(e)) for c, e in _failed_of(r).items()]
        for key in keys:
            groups[key] = groups.get(key, 0) + 1
    ranked = sorted(groups.items(), key=lambda kv: -kv[1])
    return [{"check": c, "error": e, "calls": n} for (c, e), n in ranked[:5]]


async def runs(client_id: str, days: int = RUNS_DAYS) -> dict:
    """Per call day (Tbilisi), newest first: what the sender declared, what arrived, how far the
    analysis got, and the latest errors."""
    days = max(1, min(int(days), 60))
    since = today() - timedelta(days=days - 1)
    async with pool().acquire() as conn:
        counted = {r["day"]: dict(r) for r in await conn.fetch(_RUNS, client_id, _start_of(since))}
        declared = {r["day"]: r for r in await conn.fetch(
            "SELECT day, calls, picked, received_at FROM call_days "
            "WHERE client_id = $1 AND day >= $2", client_id, since)}
        errors = await conn.fetch(_FAILED, client_id, _start_of(since),
                                  _start_of(today() + timedelta(days=1)), None)
    by_day: dict[date, list] = {}
    rows_of: dict[date, list] = {}
    for e in errors:
        rows_of.setdefault(e["day"], []).append(e)
        by_day.setdefault(e["day"], []).append({
            "external_ref": e["external_ref"],
            "operator": e["operator_name"] or e["operator_id"],
            "error": e["error"] if e["status"] == "error" else None,
            "checks": _failed_of(e)})
    out = []
    d = today()
    while d >= since:
        c, k = counted.get(d), declared.get(d)
        if c or k:
            row = {key: int((c or {}).get(key) or 0) for key in _DAY_COUNTS}
            row.update({"day": d.isoformat(),
                        "declared": None if k is None else {
                            "calls": k["calls"], "picked": k["picked"],
                            "received_at": _iso(k["received_at"])},
                        "errors": by_day.get(d, [])[:20],
                        "error_calls": len(rows_of.get(d, [])),
                        "reasons": _reasons(rows_of.get(d, []))})
            out.append(row)
        d -= timedelta(days=1)
    return {"days": out, "since": since.isoformat()}


# ---- retry the calls that failed ------------------------------------------------------------------------
# Decided 2026-12-21 (GPI): the tenant's system delivered, but CQ could not analyse a call (no credit at
# the AI provider, an outage), so the Runs tab shows those calls with the reason and an editor runs them
# again from here. Nothing is re-sent: the stored recording or transcript is read again, only what failed or
# is missing runs (`_needs`), and the call's newest file decides whether it is "failed" at all.
def _selection(days, refs) -> tuple[list[date], list[str]]:
    ds = sorted({_parse_day(d) for d in (days or [])})
    rs = sorted({str(r).strip()[:call_meta.MAX_REF] for r in (refs or []) if str(r).strip()})
    if bool(ds) == bool(rs):
        raise IntakeError(400, "Choose days or calls, one of the two.", "selection")
    if len(ds) > MAX_RETRY_DAYS:
        raise IntakeError(400, f"Choose at most {MAX_RETRY_DAYS} days.", "selection")
    if len(rs) > MAX_RETRY_REFS:
        raise IntakeError(400, f"Choose at most {MAX_RETRY_REFS} calls.", "selection")
    return ds, rs


async def _validated(principal: Principal, settings: dict) -> tuple[str, list[str]]:
    try:
        return await bulk.validate(principal, settings["mode"], settings["checks"])
    except bulk.BulkError as exc:
        raise _from_bulk(exc) from exc
    except HTTPException as exc:
        raise IntakeError(exc.status_code, str(exc.detail)) from exc


async def _candidates(conn, client_id: str, days: list[date], refs: list[str]) -> list:
    """The failed calls of the chosen days (or the chosen calls), oldest day first."""
    if days:
        since, until = _start_of(min(days)), _start_of(max(days) + timedelta(days=1))
    else:
        since, until = _start_of(date(2000, 1, 1)), _start_of(today() + timedelta(days=1))
    rows = await conn.fetch(_FAILED, client_id, since, until, refs or None)
    keep = set(days)
    rows = [r for r in rows if not keep or r["day"] in keep]
    return sorted(rows, key=lambda r: (r["day"], r["external_ref"]))


def _decide(row, needs: dict) -> tuple[str | None, dict | None]:
    """(why this call cannot run again | None, what it needs)."""
    if row["status"] == "error" and row["error"] == bulk.NOTHING_SAID:
        return "nothing_said", None          # a good transcription of silence: the same again
    need = needs.get(str(row["job_id"])) if row["job_id"] else None
    if need is None:
        return "gone", None
    if need["why"]:
        return need["why"], None
    if not need["run"]:
        return "nothing_to_run", None        # what failed is no longer ticked in Settings
    return None, need


async def retry_plan(client_id: str, *, days=None, refs=None) -> dict:
    """What a retry of these days would do, before anyone presses the button: calls that can
    run again, why the others cannot, what runs, and the units it uses."""
    ds, rs = _selection(days, refs)
    settings = await get_settings(client_id)
    mode, checks = await _validated(workspace(client_id), settings)
    async with pool().acquire() as conn:
        rows = await _candidates(conn, client_id, ds, rs)
        needs = await _needs(conn, client_id, [r["job_id"] for r in rows if r["job_id"]], checks)
    runs: dict[str, int] = {}
    cannot: dict[str, int] = {}
    ok = transcribe = units = 0
    for r in rows:
        why, need = _decide(r, needs)
        if why:
            cannot[why] = cannot.get(why, 0) + 1
            continue
        ok += 1
        transcribe += 1 if need["transcribe"] else 0
        units += len(need["run"]) + (1 if need["transcribe"] else 0)
        for c in need["run"]:
            runs[c] = runs.get(c, 0) + 1
    return {"calls": len(rows), "retryable": ok, "transcribe": transcribe, "runs": runs,
            "units": units, "cannot": cannot, "mode": mode, "checks": list(checks),
            "reasons": _reasons(rows), "cap": MAX_RETRY}


async def retry_calls(client_id: str, *, days=None, refs=None, actor: str | None) -> dict:
    """Run the failed calls of the chosen days (or the chosen calls) again, with the settings of
    this moment. One new item per call in the run of the call's day; the recording row is the
    same, so History has no second row. A plan limit stops the rest with its own sentence."""
    ds, rs = _selection(days, refs)
    principal = workspace(client_id)
    settings = await get_settings(client_id)
    mode, checks = await _validated(principal, settings)
    async with pool().acquire() as conn:
        rows = await _candidates(conn, client_id, ds, rs)
        needs = await _needs(conn, client_id, [r["job_id"] for r in rows if r["job_id"]], checks)
    todo, cannot = [], {}
    for r in rows:
        why, need = _decide(r, needs)
        if why:
            cannot[why] = cannot.get(why, 0) + 1
        else:
            todo.append((r, need))
    if not rows:
        raise IntakeError(400, "No failed calls to try again.", "empty")
    remaining = max(0, len(todo) - MAX_RETRY)
    started = units = skipped = 0
    stopped = None
    for row, need in todo[:MAX_RETRY]:
        ref = row["external_ref"]
        async with pool().acquire() as conn:
            async with conn.transaction():
                await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))",
                                   f"intake:{client_id}")
                await conn.execute(
                    f"""DELETE FROM bulk_items b USING bulk_runs r
                         WHERE r.id = b.run_id AND r.origin = '{ORIGIN}' AND b.client_id = $1
                           AND b.external_ref = $2 AND b.status = 'receiving'
                           AND b.created_at < now() - interval '{STALE_RECEIVING}'""",
                    client_id, ref)
                newest = await conn.fetchval(
                    f"""SELECT b.id FROM bulk_items b
                          JOIN bulk_runs r ON r.id = b.run_id AND r.origin = '{ORIGIN}'
                         WHERE b.client_id = $1 AND b.external_ref = $2
                         ORDER BY b.created_at DESC LIMIT 1""", client_id, ref)
                if newest != row["id"]:        # another press, or the sender, got there first
                    skipped += 1
                    continue
                run = await _backfill_run(conn, client_id, row["day"], mode, checks, actor)
                item_id = await conn.fetchval(
                    """INSERT INTO bulk_items (run_id, client_id, job_id, filename, size_bytes,
                                               external_ref, status)
                       VALUES ($1, $2, $3, $4, $5, $6, 'receiving') RETURNING id""",
                    run["id"], client_id, row["job_id"], row["filename"] or "call",
                    row["size_bytes"] or 0, ref)
        try:
            if need["transcribe"]:
                await limits.reserve(principal, "analyses", int(row["size_bytes"] or 0))
            for _ in need["run"]:
                await limits.reserve(principal, "analyses")
        except Exception as exc:  # noqa: BLE001 — the placeholder must not outlive a refusal
            async with pool().acquire() as conn:
                await conn.execute("DELETE FROM bulk_items WHERE id = $1 AND client_id = $2",
                                   item_id, client_id)
            if isinstance(exc, HTTPException):
                stopped = str(exc.detail)
                break
            raise
        states = {c: {"status": "skipped", "error": KEPT}
                  for c in run["checks"] if c not in need["run"]}
        async with pool().acquire() as conn:
            if need["transcribe"]:
                await conn.execute("UPDATE audio_jobs SET status = $3, error = NULL "
                                   "WHERE id = $1::uuid AND client_id = $2::uuid",
                                   row["job_id"], client_id, bulk.JOB_STATUS)
            await conn.execute("UPDATE bulk_items SET status = 'queued', checks = $3::jsonb "
                               "WHERE id = $1 AND client_id = $2",
                               item_id, client_id, json.dumps(states))
            await conn.execute("UPDATE bulk_runs SET status = 'running', finished_at = NULL, "
                               "started_at = COALESCE(started_at, now()) "
                               "WHERE id = $1 AND client_id = $2", run["id"], client_id)
        started += 1
        units += len(need["run"]) + (1 if need["transcribe"] else 0)
    if started or stopped:
        async with pool().acquire() as conn:
            await _log(conn, client_id, actor, "retry",
                       {"days": [d.isoformat() for d in ds] or None, "calls": started,
                        "units": units, "stopped": stopped})
    if not started and stopped:
        raise IntakeError(429, stopped, "limit")
    return {"calls": started, "units": units, "retryable": len(todo), "cannot": cannot,
            "skipped": skipped, "remaining": remaining, "stopped": stopped}


# ---- re-score a period -------------------------------------------------------------------------------
# The checks the rubric's measured rows read (scoring.SYSTEM_DIMENSIONS): the fact-check feeds
# "Knowledge Base fact check", the tone check "Courtesy & empathy".
MEASURED = ("factcheck", "semantic")
KEPT = "Kept: the call already has it."

_HAS_CHECK_SQL = {
    "factcheck": "j.kb_check IS NOT NULL",
    # The WORDS judged, i.e. some speaker has a `text` verdict: a voice-only tone pass from
    # the workbench has no politeness for the courtesy row to read.
    "semantic": """EXISTS (SELECT 1 FROM jsonb_array_elements(
                       CASE WHEN jsonb_typeof(j.semantic -> 'speakers') = 'array'
                            THEN j.semantic -> 'speakers' ELSE '[]'::jsonb END) sp
                    WHERE jsonb_typeof(sp -> 'text') = 'object')""",
}


async def start_rescore(client_id: str, start: str, end: str, actor: str) -> dict:
    """Score again, with the current rubric, every call of the period that was scored before,
    from its stored transcript (the audio may be gone). A run of origin 'rescore' does the work,
    so cq-worker treats it like any bulk run (Economy or Now from the settings).

    A call that lacks a measured check the Settings have ticked (MEASURED) gets it first, since
    the score reads it: calls analysed before the fact-check was ticked would otherwise keep a
    "not scored" row through every re-score, with no way to fill it (GPI, 2026-12-09). One unit
    per call, plus one per check added; a check the plan's limit cannot pay for is skipped.
    """
    try:
        s, e = date.fromisoformat(start), date.fromisoformat(end)
    except (TypeError, ValueError):
        raise IntakeError(400, "from and to must be dates such as 2026-12-07") from None
    if s > e:
        raise IntakeError(400, "from must not be after to")
    if (e - s).days > 366:
        raise IntakeError(400, "Choose at most a year.")
    principal = workspace(client_id)
    settings = await get_settings(client_id)
    fill = [c for c in MEASURED if c in settings["checks"]]
    if "factcheck" in fill and not await bulk._has_kb(client_id):
        fill.remove("factcheck")      # ticked, then the knowledge base was emptied
    try:
        mode, run_checks = await bulk.validate(principal, settings["mode"], [*fill, "score"])
    except bulk.BulkError as exc:
        raise _from_bulk(exc) from exc
    except HTTPException as exc:
        raise IntakeError(exc.status_code, str(exc.detail)) from exc
    async with pool().acquire() as conn:
        busy = await conn.fetchval(
            f"SELECT 1 FROM bulk_runs WHERE client_id = $1 AND origin = '{RESCORE}' "
            "AND status IN ('open', 'running') LIMIT 1", client_id)
        if busy:
            raise IntakeError(409, "A re-score is still running. Wait until it has finished.",
                              "busy")
        has = "".join(f", {_HAS_CHECK_SQL[c]} AS has_{c}" for c in fill)
        jobs = await conn.fetch(
            f"""SELECT j.id, j.filename{has} FROM audio_jobs j
                 LEFT JOIN call_meta m ON m.client_id = j.client_id AND m.job_id = j.id
                WHERE j.client_id = $1::uuid AND j.scoring IS NOT NULL
                  AND COALESCE(j.transcript, '') <> ''
                  AND COALESCE(m.call_started_at, j.created_at) >= $2
                  AND COALESCE(m.call_started_at, j.created_at) < $3
                ORDER BY COALESCE(m.call_started_at, j.created_at)
                LIMIT $4""",
            client_id, _start_of(s), _start_of(e + timedelta(days=1)), MAX_RESCORE + 1)
    if not jobs:
        raise IntakeError(400, "No scored calls in this period.", "empty")
    if len(jobs) > MAX_RESCORE:
        raise IntakeError(400, f"More than {MAX_RESCORE} calls in this period. "
                               "Choose a shorter period.", "too_many")
    async with pool().acquire() as conn:
        run = await conn.fetchval(
            f"""INSERT INTO bulk_runs (client_id, name, mode, checks, role, created_by, origin,
                                       status)
                VALUES ($1, $2, $3, $4::text[], 'owner', $5, '{RESCORE}', 'open')
                RETURNING id""",
            client_id, f"Re-score {s.isoformat()} to {e.isoformat()}", mode, run_checks, actor)
    added, filled, stopped = 0, 0, None
    for j in jobs:
        try:
            await limits.reserve(principal, "analyses")          # the score
        except HTTPException as exc:
            stopped = str(exc.detail)
            break
        # Checks the call already has are marked finished, so the worker runs only the rest.
        states = {c: {"status": "skipped", "error": KEPT}
                  for c in fill if j[f"has_{c}"]}
        for c in fill:
            if c in states:
                continue
            if stopped is None:
                try:
                    await limits.reserve(principal, "analyses")
                    filled += 1
                    continue
                except HTTPException as exc:
                    stopped = str(exc.detail)
            states[c] = {"status": "skipped", "error": "Not run: the plan's limit is reached."}
        async with pool().acquire() as conn:
            await conn.execute(
                "INSERT INTO bulk_items (run_id, client_id, job_id, filename, checks) "
                "VALUES ($1, $2, $3, $4, $5::jsonb)",
                run, client_id, j["id"], j["filename"] or "call", json.dumps(states))
        added += 1
        if stopped:
            break
    async with pool().acquire() as conn:
        if added:
            await conn.execute("UPDATE bulk_runs SET status = 'running', started_at = now() "
                               "WHERE id = $1 AND client_id = $2", run, client_id)
        else:
            await conn.execute("UPDATE bulk_runs SET status = 'cancelled', finished_at = now() "
                               "WHERE id = $1 AND client_id = $2", run, client_id)
        await _log(conn, client_id, actor, "rescore",
                   {"from": s.isoformat(), "to": e.isoformat(), "calls": added,
                    "checks_added": filled, "stopped": stopped})
    if not added:
        raise IntakeError(429, stopped or "The plan's limit is reached.", "limit")
    return {"run_id": str(run), "calls": added, "of": len(jobs), "checks_added": filled,
            "stopped": stopped}


async def rescores(client_id: str, limit: int = 5) -> list[dict]:
    async with pool().acquire() as conn:
        rows = await conn.fetch(
            f"""SELECT r.id, r.name, r.status, r.mode, r.created_by, r.created_at, r.finished_at,
                       count(i.id) AS calls,
                       count(i.id) FILTER (WHERE i.status = 'done') AS done,
                       count(i.id) FILTER (WHERE i.status = 'error') AS failed
                  FROM bulk_runs r LEFT JOIN bulk_items i ON i.run_id = r.id
                 WHERE r.client_id = $1 AND r.origin = '{RESCORE}'
                 GROUP BY r.id ORDER BY r.created_at DESC LIMIT $2""",
            client_id, max(1, min(int(limit), 20)))
    return [{"id": str(r["id"]), "name": r["name"], "status": r["status"], "mode": r["mode"],
             "created_by": r["created_by"], "created_at": _iso(r["created_at"]),
             "finished_at": _iso(r["finished_at"]), "calls": int(r["calls"]),
             "done": int(r["done"]), "failed": int(r["failed"])} for r in rows]
