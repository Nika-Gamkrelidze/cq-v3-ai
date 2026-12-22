"""Bulk analysis: many recordings, the same checks, optionally at the provider's batch price.

docs/BULK_ANALYSIS.md has the design and the owner's decisions (2026-12-02). In short:

* A RUN belongs to one workspace: a mode, the checks every file gets, and its files. Each file
  is an ordinary recording (`audio_jobs`, `batch_id` = the run), so its results land in History
  exactly like a hand-run check: `kb_check`, `semantic`, `scoring` on the row, a
  `call_summaries` row, a `crm_results` draft.
* The workspace (or the partner API) creates a run, adds files one per request — each file pays
  its plan units when it is added, the same units the workbench charges — and starts it.
* cq-worker runs the files (`tick`, a worker duty): transcribe (live, normal price), then the
  checks. In ECONOMY mode the checks run inside `llm_batch.scope()`, so every model call they
  make goes into the provider's half-price batch and the check waits for its answer; in NOW mode
  they run live, two files at a time.
* Nothing that matters lives only in memory: after a restart the worker picks up every
  unfinished file, skips the checks already done, and an analyser asking a question it already
  asked finds the stored answer (llm_batch) — nothing is paid twice.

Recording status: a bulk file waits as `waiting`, never `queued`/`transcribing`/`analyzing` —
the api's startup sweep (`analysis.sweep_stuck_jobs`) fails those as interrupted, which would
turn every waiting file of a run into an error on each deploy.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import uuid

from ..db import pool
from . import (analysis, attribution, call_meta, crm_extract, crm_store, factcheck, limits,
               llm_batch,
               media, scoring, scoring_store, semantic, sentiment_config, settings_store,
               transcription, voice)
from .auth import Principal

log = logging.getLogger("cq")

CHECKS = ("factcheck", "semantic", "summary", "crm", "score")
# The checks that run first, side by side; `score` runs after them because the rubric's measured
# rows read the fact-check and the tone this run has just stored.
FIRST = ("factcheck", "semantic", "summary", "crm")
MODES = ("economy", "now")
MAX_FILES = 200
MAX_BYTES = 100 * 1024 * 1024
TRANSCRIBE_AT_ONCE = 3
NOW_AT_ONCE = 2
JOB_STATUS = "waiting"
# Feature switches (limits.require_feature) per check, the ones the workbench routes check.
_GATES = {"semantic": "semantic", "summary": "summarise", "score": "score"}
OPEN_ITEM = ("queued", "transcribing", "checking")


class BulkError(Exception):
    """A request the caller got wrong or cannot make now; the router answers `status`."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _iso(v):
    return v.isoformat() if v else None


def _checks_of(raw) -> dict:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = {}
    return raw if isinstance(raw, dict) else {}


# ---- creating a run ------------------------------------------------------------------------------
async def _has_kb(client_id: str) -> bool:
    async with pool().acquire() as conn:
        return bool(await conn.fetchval(
            "SELECT EXISTS(SELECT 1 FROM kb_chunks WHERE client_id = $1)", client_id))


async def validate(principal: Principal, mode: str, checks) -> tuple[str, list[str]]:
    """(mode, checks in run order) — or BulkError for what the workspace cannot run. Shared by
    a bulk run and the report widget's settings (services/intake.py)."""
    mode = (mode or "").strip().lower()
    if mode not in MODES:
        raise BulkError(400, "Choose a mode: economy or now.")
    wanted = list(dict.fromkeys(str(c).strip().lower() for c in (checks or []) if str(c).strip()))
    unknown = [c for c in wanted if c not in CHECKS]
    if unknown:
        raise BulkError(400, f"Unknown check(s): {', '.join(unknown)}. "
                             f"Choose from {', '.join(CHECKS)}.")
    if not wanted:
        raise BulkError(400, "Choose at least one check.")
    for c in wanted:
        if c in _GATES:
            await limits.require_feature(principal, _GATES[c])
    if "factcheck" in wanted and not await _has_kb(principal.client_id):
        raise BulkError(409, "Fact-check needs a knowledge base, and this workspace has none yet.")
    if "score" in wanted:
        config = await scoring_store.get_active_config_for(principal)
        if not config.get("dimensions"):
            raise BulkError(409, "The scoring rubric has no dimensions yet.")
    return mode, [c for c in CHECKS if c in wanted]


async def create_run(principal: Principal, *, mode: str, checks: list[str], name: str | None,
                     actor: str | None, origin: str = "workspace") -> dict:
    """A new run, open for files. Refuses what the workspace cannot run, before any unit."""
    mode, ordered = await validate(principal, mode, checks)
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            """INSERT INTO bulk_runs (client_id, name, mode, checks, user_id, role, created_by,
                                      origin)
               VALUES ($1, $2, $3, $4, $5::uuid, $6, $7, $8) RETURNING *""",
            principal.client_id, (name or "").strip()[:200] or None, mode, ordered,
            principal.user_id if principal.kind == "tenant" else None, principal.role, actor,
            origin)
    return _run_view(row, {})


async def add_file(principal: Principal, run_id: str, *, filename: str | None,
                   content_type: str | None, data: bytes, actor: str | None,
                   external_ref: str | None = None, meta: str | None = None) -> dict:
    """Store one file of an open run as a recording, paying its units now: one for the upload
    and one per check — what the same work costs from the workbench. `meta` (JSON text) is the
    call's metadata for the reports; bad metadata is reported on the item, never refuses the file.
    The audio is kept for the workspace's `audio_days` (bulk_settings); the results stay."""
    if not data:
        raise BulkError(400, "Empty upload.")
    if len(data) > MAX_BYTES:
        raise BulkError(413, "Audio file exceeds the 100 MB limit.")
    async with pool().acquire() as conn:
        run = await conn.fetchrow(
            "SELECT id, status, checks FROM bulk_runs WHERE id = $1::uuid AND client_id = $2",
            run_id, principal.client_id)
        if run is None:
            raise BulkError(404, "Bulk run not found.")
        if run["status"] != "open":
            raise BulkError(409, "This run has started; files can no longer be added.")
        count = await conn.fetchval("SELECT count(*) FROM bulk_items WHERE run_id = $1", run["id"])
    if count >= MAX_FILES:
        raise BulkError(409, f"A run holds up to {MAX_FILES} files.")
    await limits.reserve(principal, "analyses", len(data))
    for _ in run["checks"]:
        await limits.reserve(principal, "analyses")
    filename = (filename or "audio").strip()[:255] or "audio"
    job_id = await analysis.create_job(
        filename=filename, content_type=content_type, size_bytes=len(data),
        client_id=principal.client_id, principal_kind="tenant", anon_key=None,
        status=JOB_STATUS, batch_id=str(run["id"]),
        # NOT the caller's external_ref: audio_jobs has a unique (client_id, external_ref) —
        # the partner /v1/analyses idempotency key — and the same call analysed again in a later
        # run is normal. The reference lives on the bulk item, where it is echoed back.
        external_ref=None, audio=data, user_id=None, source="audio",
        created_by=actor)
    async with pool().acquire() as conn:
        item = await conn.fetchrow(
            """INSERT INTO bulk_items (run_id, client_id, job_id, filename, size_bytes,
                                       external_ref)
               VALUES ($1, $2, $3::uuid, $4, $5, $6) RETURNING *""",
            run["id"], principal.client_id, job_id, filename, len(data),
            (external_ref or "").strip()[:200] or None)
        await apply_audio_days(conn, principal.client_id, job_id)
    try:
        parsed = call_meta.parse_form_meta(meta)
        meta_error = None
    except call_meta.MetaError as exc:
        parsed, meta_error = None, str(exc)
    try:
        meta_error = await call_meta.attach(str(principal.client_id), item["external_ref"],
                                            parsed, str(job_id)) or meta_error
    except Exception as exc:  # noqa: BLE001 — the file is stored and paid; metadata can be re-sent
        log.warning("bulk: metadata not stored for job %s: %s", job_id, exc)
        meta_error = "metadata could not be stored; send it again with POST /v1/calls/meta"
    out = _item_view(item)
    if meta_error:
        out["meta_error"] = meta_error
    return out


# ---- settings: how long the audio of a bulk-analysed call is kept ----------------------------------
DEFAULT_AUDIO_DAYS = 90          # decided 2026-12-07; transcripts, scores and metadata stay
MIN_AUDIO_DAYS = 7               # below a week an Economy run (up to 24 h) could lose its file
MAX_AUDIO_DAYS = media.MAX_DAYS  # no audio outlives 90 days (2026-12-08); no "forever"


async def apply_audio_days(conn, client_id: str, job_id: str) -> None:
    """Replace the global Storage deadline create_job wrote: a file a tenant's system sent (a
    bulk or intake file) follows the workspace's own `audio_days`, at most 90 days."""
    days = await conn.fetchval("SELECT audio_days FROM bulk_settings WHERE client_id = $1",
                               client_id)
    days = media.keep_days(DEFAULT_AUDIO_DAYS if days is None else int(days))
    await conn.execute(
        "UPDATE audio_jobs SET purge_after = now() + make_interval(days => $3) "
        "WHERE id = $1::uuid AND client_id = $2 AND audio_path IS NOT NULL",
        job_id, client_id, days)


async def get_settings(client_id: str) -> dict:
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            "SELECT audio_days, updated_at, updated_by FROM bulk_settings WHERE client_id = $1",
            client_id)
    if row is None:
        return {"audio_days": DEFAULT_AUDIO_DAYS, "updated_at": None, "updated_by": None}
    return {"audio_days": media.keep_days(int(row["audio_days"])),
            "updated_at": row["updated_at"].isoformat() if row["updated_at"] else None,
            "updated_by": row["updated_by"]}


async def set_settings(client_id: str, *, audio_days: int, actor: str) -> dict:
    """MIN_AUDIO_DAYS to 90. Applies to files added from now on."""
    if isinstance(audio_days, bool) or not MIN_AUDIO_DAYS <= int(audio_days) <= MAX_AUDIO_DAYS:
        raise BulkError(400, f"Keep the audio {MIN_AUDIO_DAYS} to {MAX_AUDIO_DAYS} days.")
    async with pool().acquire() as conn:
        await conn.execute(
            """INSERT INTO bulk_settings (client_id, audio_days, updated_at, updated_by)
               VALUES ($1, $2, now(), $3)
               ON CONFLICT (client_id) DO UPDATE SET audio_days = EXCLUDED.audio_days,
                   updated_at = now(), updated_by = EXCLUDED.updated_by""",
            client_id, audio_days, actor)
    return await get_settings(client_id)


async def start_run(principal: Principal, run_id: str) -> dict:
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            """UPDATE bulk_runs SET status = 'running', started_at = now()
                WHERE id = $1::uuid AND client_id = $2 AND status = 'open'
                  AND EXISTS (SELECT 1 FROM bulk_items i WHERE i.run_id = bulk_runs.id)
               RETURNING id""", run_id, principal.client_id)
    if row is None:
        current = await get_run(principal.client_id, run_id)
        if current is None:
            raise BulkError(404, "Bulk run not found.")
        if current["files"] == 0:
            raise BulkError(409, "Add at least one file first.")
        raise BulkError(409, "This run has already started.")
    return await get_run(principal.client_id, run_id)


async def cancel_run(principal: Principal, run_id: str) -> dict:
    """Stop a run. Files already finished keep their results; files not yet transcribed are not
    started. Answers already requested from a batch still arrive (and are billed), but no file
    of a cancelled run starts new work."""
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            """UPDATE bulk_runs SET status = 'cancelled', finished_at = now()
                WHERE id = $1::uuid AND client_id = $2 AND status IN ('open', 'running')
               RETURNING id""", run_id, principal.client_id)
        if row is not None:
            await conn.execute(
                """UPDATE bulk_items SET status = 'cancelled', finished_at = now()
                    WHERE run_id = $1 AND status = 'queued'""", row["id"])
    current = await get_run(principal.client_id, run_id)
    if current is None:
        raise BulkError(404, "Bulk run not found.")
    return current


# ---- reading -------------------------------------------------------------------------------------
_COUNTS = """
    count(i.id)                                                AS files,
    count(i.id) FILTER (WHERE i.status = 'done')               AS done,
    count(i.id) FILTER (WHERE i.status = 'error')              AS failed,
    count(i.id) FILTER (WHERE i.status IN ('queued', 'transcribing', 'checking')) AS pending,
    count(i.id) FILTER (WHERE i.status = 'cancelled')          AS cancelled,
    COALESCE(sum(i.size_bytes), 0)                             AS bytes
"""


def _run_view(row, counts) -> dict:
    return {"id": str(row["id"]), "name": row["name"], "mode": row["mode"],
            "checks": list(row["checks"] or []), "status": row["status"],
            "origin": row["origin"], "created_by": row["created_by"],
            "created_at": _iso(row["created_at"]), "started_at": _iso(row["started_at"]),
            "finished_at": _iso(row["finished_at"]),
            "files": int(counts.get("files") or 0), "done": int(counts.get("done") or 0),
            "failed": int(counts.get("failed") or 0), "pending": int(counts.get("pending") or 0),
            "cancelled": int(counts.get("cancelled") or 0), "bytes": int(counts.get("bytes") or 0)}


def _item_view(row) -> dict:
    return {"id": str(row["id"]), "job_id": str(row["job_id"]) if row["job_id"] else None,
            "filename": row["filename"], "size_bytes": int(row["size_bytes"] or 0),
            "external_ref": row["external_ref"], "status": row["status"],
            "checks": _checks_of(row["checks"]), "error": row["error"],
            "created_at": _iso(row["created_at"]), "finished_at": _iso(row["finished_at"])}


async def list_runs(client_id: str, limit: int = 50) -> list[dict]:
    limit = max(1, min(int(limit), 200))
    async with pool().acquire() as conn:
        rows = await conn.fetch(
            f"""SELECT r.*, {_COUNTS}
                  FROM bulk_runs r LEFT JOIN bulk_items i ON i.run_id = r.id
                 WHERE r.client_id = $1
                 GROUP BY r.id ORDER BY r.created_at DESC LIMIT $2""", client_id, limit)
    return [_run_view(r, dict(r)) for r in rows]


async def get_run(client_id: str, run_id: str) -> dict | None:
    try:
        rid = str(uuid.UUID(str(run_id)))
    except ValueError:
        return None
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            f"""SELECT r.*, {_COUNTS}
                  FROM bulk_runs r LEFT JOIN bulk_items i ON i.run_id = r.id
                 WHERE r.id = $1::uuid AND r.client_id = $2 GROUP BY r.id""", rid, client_id)
        if row is None:
            return None
        items = await conn.fetch(
            "SELECT * FROM bulk_items WHERE run_id = $1 AND client_id = $2 ORDER BY created_at",
            row["id"], client_id)
        # Economy runs: how many of this run's AI requests are still waiting in a batch.
        waiting = await conn.fetchrow(
            """SELECT count(*) FILTER (WHERE q.status = 'queued')    AS queued,
                      count(*) FILTER (WHERE q.status = 'submitted') AS in_batch,
                      count(*) FILTER (WHERE q.status = 'done')      AS answered
                 FROM llm_batch_requests q
                WHERE q.client_id = $1
                  AND q.job_id IN (SELECT job_id FROM bulk_items WHERE run_id = $2)""",
            client_id, row["id"])
    out = _run_view(row, dict(row))
    out["items"] = [_item_view(i) for i in items]
    out["ai_requests"] = {k: int(waiting[k] or 0) for k in ("queued", "in_batch", "answered")}
    return out


# ---- the worker ----------------------------------------------------------------------------------
_tasks: dict[str, asyncio.Task] = {}
_stt_slots: asyncio.Semaphore | None = None
_now_slots: asyncio.Semaphore | None = None


def _slots() -> tuple[asyncio.Semaphore, asyncio.Semaphore]:
    """Created on first use, inside the worker's own loop."""
    global _stt_slots, _now_slots
    if _stt_slots is None:
        _stt_slots = asyncio.Semaphore(TRANSCRIBE_AT_ONCE)
        _now_slots = asyncio.Semaphore(NOW_AT_ONCE)
    return _stt_slots, _now_slots


async def tick() -> int:
    """One worker pass: start a task for every unfinished file of a running run that has none,
    and close the runs with nothing left. -> files started."""
    for key, task in list(_tasks.items()):
        if task.done():
            _tasks.pop(key, None)
    async with pool().acquire() as conn:
        rows = await conn.fetch(
            """SELECT i.id, i.run_id, i.client_id, i.job_id, i.filename, i.status, i.checks,
                      r.mode, r.origin AS run_origin, r.checks AS run_checks, r.user_id, r.role,
                      r.created_by
                 FROM bulk_items i JOIN bulk_runs r ON r.id = i.run_id
                WHERE r.status = 'running'
                  AND i.status IN ('queued', 'transcribing', 'checking')
                ORDER BY i.created_at LIMIT 2000""")
        await conn.execute(
            """UPDATE bulk_runs r SET status = 'done', finished_at = now()
                WHERE r.status = 'running'
                  AND NOT EXISTS (SELECT 1 FROM bulk_items i
                                   WHERE i.run_id = r.id
                                     AND i.status IN ('queued', 'transcribing', 'checking'))""")
    started = 0
    for row in rows:
        key = str(row["id"])
        if key not in _tasks:
            _tasks[key] = asyncio.create_task(_run_item(dict(row)), name=f"bulk:{key}")
            started += 1
    return started


def run_origin(item: dict) -> str:
    """`llm_usage.origin` for the work of one bulk item (usage.ORIGINS)."""
    kind = item.get("run_origin")
    if kind == "intake":
        return "report_intake"
    if kind == "rescore":
        return "report_rescore"
    return "bulk_economy" if item.get("mode") == "economy" else "bulk_now"


def _principal(item: dict) -> Principal:
    """The workspace as the person who started the run: what the analysers' owner lookups
    (rubric, summaries) and the usage rows' actor read."""
    return Principal(kind="tenant", client_id=str(item["client_id"]),
                     user_id=str(item["user_id"]) if item.get("user_id") else None,
                     role=item.get("role") or "member", via="bulk")


async def _set_item(item_id: str, **fields) -> None:
    sets, args = [], [item_id]
    for col, val in fields.items():
        if col in ("started_at", "finished_at"):
            sets.append(f"{col} = COALESCE({col}, now())" if col == "started_at" else f"{col} = now()")
            continue
        args.append(val)
        sets.append(f"{col} = ${len(args)}")
    async with pool().acquire() as conn:
        await conn.execute(f"UPDATE bulk_items SET {', '.join(sets)} WHERE id = $1::uuid", *args)


async def _set_check(item_id: str, check: str, state: dict) -> None:
    async with pool().acquire() as conn:
        await conn.execute(
            """UPDATE bulk_items SET checks = checks || jsonb_build_object($2::text, $3::jsonb)
                WHERE id = $1::uuid""", item_id, check, json.dumps(state))


async def _job(job_id: str | None) -> dict | None:
    if not job_id:
        return None
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            """SELECT id, client_id, filename, content_type, language, transcript, segments,
                      audio_path, kb_check, semantic, created_at
                 FROM audio_jobs WHERE id = $1::uuid""", job_id)
    if row is None:
        return None
    data = dict(row)
    for k in ("segments", "kb_check", "semantic"):
        if isinstance(data.get(k), str):
            try:
                data[k] = json.loads(data[k])
            except ValueError:
                data[k] = None
    return data


def _stored_path(rel: str | None):
    if not rel:
        return None
    root = media.MEDIA_ROOT.resolve()
    target = (media.MEDIA_ROOT / rel).resolve()
    if root not in target.parents or not target.is_file():
        return None
    return target


async def _transcribe(item_id: str, job: dict) -> bool:
    stt_slots, _ = _slots()
    async with stt_slots:
        await _set_item(item_id, status="transcribing", started_at=True)
        job_id, client_id = str(job["id"]), str(job["client_id"])
        path = _stored_path(job["audio_path"])
        if path is None:
            await _fail_item(item_id, job_id, "The audio file is no longer stored.")
            return False
        audio = await asyncio.to_thread(path.read_bytes)
        try:
            settings = await transcription.resolve(client_id)
            stt = await voice.transcribe(client_id, audio, job["filename"], job["content_type"],
                                         transcription=settings)
        except Exception as exc:  # noqa: BLE001 — every STT failure fails this file only
            await _fail_item(item_id, job_id, f"Transcription failed: {exc}")
            return False
    transcript = stt.get("text") or ""
    segs, duration_s = analysis._timeline(stt, transcript)
    await analysis.mark_ready(job_id, transcript=transcript, language=stt.get("language_code"),
                              segments=segs, duration_s=duration_s)
    if not transcript.strip():
        await _set_item(item_id, status="error", error=NOTHING_SAID,
                        finished_at=True)
        return False
    return True


async def _fail_item(item_id: str, job_id: str | None, message: str) -> None:
    if job_id:
        await analysis.mark_error(job_id, message)
    await _set_item(item_id, status="error", error=message[:500], finished_at=True)


NOTHING_SAID = "Nothing was said in this recording."
NOTHING_TO_CHECK = "Nothing to check in this recording."


def _finished(checks: dict, name: str) -> bool:
    return (checks.get(name) or {}).get("status") in ("done", "error", "skipped")


async def _run_item(item: dict) -> None:
    item_id = str(item["id"])
    job_id = str(item["job_id"]) if item["job_id"] else None
    principal = _principal(item)
    attribution.set_job(job_id)
    attribution.set_actor(principal.audit_actor)
    # Costed as the way the run was run, whoever started it: the report's nightly intake and
    # its rescore are their own origins, a workspace or API run is Now or Economy.
    attribution.set_origin(run_origin(item))
    attribution.set_run(item.get("run_id"))
    try:
        job = await _job(job_id)
        if job is None:
            await _set_item(item_id, status="error", error="The recording was deleted.",
                            finished_at=True)
            return
        if not (job.get("transcript") or "").strip():
            if not await _transcribe(item_id, job):
                return
            job = await _job(job_id)
        await _set_item(item_id, status="checking", started_at=True)
        # Results the workbench labels with a person (summaries, CRM drafts) name whoever
        # started the run — the name stored with it, not a lookup made hours later.
        job["actor"] = item.get("created_by")
        done = _checks_of(item.get("checks"))
        wanted = list(item.get("run_checks") or [])
        economy = item.get("mode") == "economy"
        _, now_slots = _slots()
        gate = contextlib.nullcontext() if economy else now_slots
        async with gate:
            with (llm_batch.scope() if economy else contextlib.nullcontext()):
                first = [c for c in FIRST if c in wanted and not _finished(done, c)]
                await asyncio.gather(*(_check(item_id, c, principal, job) for c in first))
                if "score" in wanted and not _finished(done, "score"):
                    scored = await _job(job_id)
                    scored["actor"] = item.get("created_by")
                    await _check(item_id, "score", principal, scored)
        await _set_item(item_id, status="done", finished_at=True)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 — one file must never stop the run
        log.exception("bulk item %s failed", item_id)
        await _set_item(item_id, status="error", error=f"{type(exc).__name__}: {exc}"[:500],
                        finished_at=True)


async def _check(item_id: str, name: str, principal: Principal, job: dict) -> None:
    """Run one check and store its result where the workbench stores it. A failure is the
    check's, not the file's: the item records it and the other checks carry on."""
    await _set_check(item_id, name, {"status": "running"})
    try:
        state = await _RUNNERS[name](principal, job)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 — recorded on the item, shown on the run page
        log.warning("bulk check %s failed for job %s: %s", name, job.get("id"), exc)
        state = {"status": "error", "error": str(exc)[:500] or type(exc).__name__}
    await _set_check(item_id, name, state)


async def _llm_cfg() -> dict:
    return await settings_store.get_effective()


async def _store(job: dict, column: str, result: dict) -> None:
    await analysis._update(str(job["id"]), **{column: json.dumps(result)})


async def _run_factcheck(principal: Principal, job: dict) -> dict:
    if not await _has_kb(principal.client_id):
        return {"status": "skipped", "error": "No knowledge base."}
    cfg = await _llm_cfg()
    result = await factcheck.run_factcheck(
        job["transcript"], principal.client_id, cfg["anthropic_api_key"], cfg["llm_model"],
        segments=list(job.get("segments") or []))
    if result is None:
        return {"status": "skipped", "error": NOTHING_TO_CHECK}
    await _store(job, "kb_check", result)
    return {"status": "done"}


async def _run_semantic(principal: Principal, job: dict) -> dict:
    # Words only. The voice half runs on our own server (free, never batched) but decodes the
    # whole file; at bulk scale that is a separate decision (docs/BULK_ANALYSIS.md).
    cfg = await _llm_cfg()
    guidance = (await sentiment_config.get_tenant_config(principal.client_id)).get("guidance") or ""
    result = await semantic.analyse(
        segments=list(job.get("segments") or []), transcript=job["transcript"], audio=None,
        filename=job["filename"], content_type=job["content_type"], modes={"text"},
        api_key=cfg["anthropic_api_key"], model=cfg["llm_model"], guidance=guidance,
        client_id=principal.client_id, user_id=None, language=job.get("language"))
    await _store(job, "semantic", result)
    return {"status": "done"}


async def _run_summary(principal: Principal, job: dict) -> dict:
    # The workbench's own digest step, so a bulk summary is the same row History shows.
    from ..routers import recordings
    cfg = await _llm_cfg()
    rec = recordings._recording(str(job["id"]), filename=job["filename"],
                                language=job.get("language"), duration_s=None,
                                transcript=job["transcript"],
                                segs=list(job.get("segments") or []),
                                has_audio=bool(job.get("audio_path")))
    try:
        out = await recordings._summarise_and_record(principal, cfg, [rec], job.get("actor"))
    except recordings._Failed as exc:
        raise RuntimeError(exc.detail) from exc
    return {"status": "done", "summary_id": out["id"]}


async def _run_crm(principal: Principal, job: dict) -> dict:
    cfg = await _llm_cfg()
    form = await crm_store.primary_form(principal.client_id)
    result = await crm_extract.fill(
        form["definition"], form_key=form["form_key"], form_version=form["version"],
        transcript=job["transcript"], segments=list(job.get("segments") or []),
        api_key=cfg["anthropic_api_key"], model=cfg["llm_model"],
        client_id=principal.client_id, call_date=crm_extract.call_date_of(job.get("created_at")))
    saved = await crm_store.save_result(principal.client_id, str(job["id"]), result,
                                        job.get("actor"))
    return {"status": "done", "crm_result_id": str(saved.get("id") or "") or None}


async def _run_score(principal: Principal, job: dict) -> dict:
    cfg = await _llm_cfg()
    config = await scoring_store.get_active_config_for(principal)
    if not config.get("dimensions"):
        return {"status": "skipped", "error": "The scoring rubric has no dimensions."}
    result = await scoring.run_scoring(
        job["transcript"], config, cfg["anthropic_api_key"], cfg["llm_model"],
        client_id=principal.client_id, segments=list(job.get("segments") or []), user_id=None,
        kb_check=job.get("kb_check"), semantic=job.get("semantic"))
    if result is None:
        return {"status": "skipped", "error": "The scoring rubric has no usable dimensions."}
    await _store(job, "scoring", result)
    return {"status": "done"}


_RUNNERS = {"factcheck": _run_factcheck, "semantic": _run_semantic, "summary": _run_summary,
            "crm": _run_crm, "score": _run_score}
