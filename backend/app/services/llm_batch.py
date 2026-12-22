"""Batch mode for AI calls: the half-price path behind bulk analysis (docs/BULK_ANALYSIS.md).

Inside `scope()`, `llm.call_tool` does not call the model live. It hands the request here:

  call()   stores the request (db/llm_batch.sql) under a key that is a hash of the exact
           request, and waits for its answer. A request already answered returns at once; one
           already in a batch is waited for. So an analyser that runs again — the worker
           restarted mid-run — never pays twice and never loses a batch.
  flush()  (cq-worker duty) submits each workspace's queued requests as one provider batch.
  poll()   (cq-worker duty) asks about open batches; when one has ended it stores every answer,
           writes its usage row (`llm_usage.batch = true`, costed at the batch discount) and wakes
           the analysers waiting for it.

The analysers do not know any of this: they call `llm.call_tool` and get the same dict back,
hours later. A caller that reads the answer while it is written (`on_json` / `on_progress`) is
never batched, and a provider whose adapter has no batch mode is called live at the normal
price (llm.call_tool decides; see `batchable`).

No API key is stored: the workspace's key is resolved again when a batch is submitted or read.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import time
from contextvars import ContextVar

from ..db import pool
from . import attribution
from .providers.llm_base import LLMError, ToolResult

log = logging.getLogger("cq")

# A queued request waits this long for company before its workspace's batch is submitted: the
# files of a bulk run reach their checks over minutes (transcription comes first), and one batch
# per request would be correct but noisy.
FLUSH_AFTER_S = 20
MAX_PER_BATCH = 5_000
# An open batch is asked about at most this often.
POLL_EVERY_S = 60
# A waiting analyser re-reads its row this often — the wake-up comes from `poll()` in the same
# process; the re-read covers a wake-up that was missed or an answer stored by another process.
# Not shorter: a 200-file run has ~1,000 requests waiting at once.
RECHECK_S = 120
# A batch the provider refuses outright (a malformed request fails the whole create) is retried
# on the next ticks, then its requests fail with the provider's sentence — never forever.
MAX_SUBMIT_ATTEMPTS = 5
# The provider expires a batch after 24 h; past this, the wait is over whatever the row says.
MAX_WAIT_S = 26 * 3600

_SCOPE: ContextVar[str | None] = ContextVar("cq_llm_batch_scope", default=None)
_waiters: dict[str, list[asyncio.Future]] = {}


@contextlib.contextmanager
def scope(label: str = "bulk"):
    """Run the analysers inside this block in batch mode. A ContextVar, so it covers exactly
    the tasks created inside the block and nothing running beside it."""
    token = _SCOPE.set(label)
    try:
        yield
    finally:
        _SCOPE.reset(token)


def active() -> bool:
    return _SCOPE.get() is not None


def batchable(*, client_id: str | None, adapter, on_json, on_progress) -> bool:
    """Whether `llm.call_tool` hands this call here. A live reader needs the live call; a call
    with no workspace has nobody to batch under; an adapter without batch mode runs live."""
    return (active() and bool(client_id) and getattr(adapter, "supports_batch", False)
            and on_json is None and on_progress is None)


def request_key(client_id: str, job_id: str | None, feature: str, provider: str,
                params: dict) -> str:
    """The identity of one request: who, for which recording, which analyser, and the exact
    request. The same analyser asking the same question again finds its first answer."""
    blob = json.dumps({"c": str(client_id), "j": str(job_id or ""), "f": feature,
                       "p": provider, "r": params}, sort_keys=True, ensure_ascii=False,
                      default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# ---- one call ------------------------------------------------------------------------------------
_INSERT_SQL = """
    INSERT INTO llm_batch_requests
        (request_key, client_id, job_id, summary_id, feature, actor, provider, connection_id,
         byo, model, tool_name, max_tokens, params, origin, run_id)
    VALUES ($1, $2, $3::uuid, $4::uuid, $5, $6, $7, $8::uuid, $9, $10, $11, $12, $13::jsonb, $14, $15::uuid)
    ON CONFLICT (request_key) DO NOTHING
"""


def _uuid_or_none(value) -> str | None:
    from .llm import _uuid_or_none as conv      # one definition of "a uuid or nothing"
    return conv(value)


async def call(res, adapter, *, feature: str, client_id: str, actor: str | None,
               job_id: str | None, system: str, user: str, tool: dict, max_tokens: int,
               cache_system: bool) -> ToolResult:
    """Store (or find) this request and wait for its answer. Raises LLMError when the batch
    could not answer it. The usage row is written by `poll()` when the answer arrives."""
    params = adapter.batch_params(res, system=system, user=user, tool=tool,
                                  max_tokens=max_tokens, cache_system=cache_system)
    ctx_actor, ctx_job = attribution.current()
    job = job_id or ctx_job
    key = request_key(client_id, job, feature, res.provider, params)
    async with pool().acquire() as conn:
        await conn.execute(
            _INSERT_SQL, key, client_id, _uuid_or_none(job),
            _uuid_or_none(attribution.current_summary()), feature, actor or ctx_actor,
            res.provider, _uuid_or_none(res.connection_id), bool(res.byo), res.model or "",
            tool["name"], int(max_tokens), json.dumps(params, ensure_ascii=False),
            attribution.current_origin() or "bulk_economy", _uuid_or_none(attribution.current_run()))
        row = await conn.fetchrow(
            "SELECT id, status, result, error FROM llm_batch_requests WHERE request_key = $1", key)
        if row["status"] == "error":
            # A failed request is retried by asking again (the batch was not charged for it).
            # Bulk runs record a failed check and do not re-run it, so this is a deliberate retry.
            await conn.execute(
                """UPDATE llm_batch_requests
                      SET status = 'queued', error = NULL, batch_id = NULL, submitted_at = NULL,
                          created_at = now()
                    WHERE id = $1 AND status = 'error'""", row["id"])
            row = await conn.fetchrow(
                "SELECT id, status, result, error FROM llm_batch_requests WHERE id = $1", row["id"])
    return await _wait(str(row["id"]), row)


def _answer(row) -> ToolResult:
    raw = row["result"]
    data = json.loads(raw) if isinstance(raw, str) else (raw or {})
    return ToolResult(input=data.get("input"), usage=data.get("usage") or {},
                      stop_reason=data.get("stop_reason") or "", model=data.get("model") or "")


async def _wait(request_id: str, row) -> ToolResult:
    deadline = time.monotonic() + MAX_WAIT_S
    loop = asyncio.get_running_loop()
    while True:
        if row["status"] == "done":
            return _answer(row)
        if row["status"] == "error":
            raise LLMError(row["error"] or "The batch could not answer this request.")
        if time.monotonic() > deadline:
            raise LLMError("The batch did not answer within 24 hours.")
        fut = loop.create_future()
        _waiters.setdefault(request_id, []).append(fut)
        try:
            await asyncio.wait_for(asyncio.shield(fut), timeout=RECHECK_S)
        except asyncio.TimeoutError:
            pass
        finally:
            waiting = _waiters.get(request_id) or []
            if fut in waiting:
                waiting.remove(fut)
            if not waiting:
                _waiters.pop(request_id, None)
        async with pool().acquire() as conn:
            row = await conn.fetchrow(
                "SELECT id, status, result, error FROM llm_batch_requests WHERE id = $1::uuid",
                request_id)
        if row is None:
            raise LLMError("The batch request was removed before it was answered.")


def _wake(request_id: str) -> None:
    for fut in _waiters.pop(request_id, []):
        if not fut.done():
            fut.set_result(None)


# ---- the worker's two duties ---------------------------------------------------------------------
async def _resolve(client_id: str):
    """The workspace's text-AI connection and its adapter, resolved now — the key is never
    stored with a request."""
    from . import llm, settings_store
    cfg = await settings_store.get_effective()
    res = await llm._resolve(str(client_id), cfg.get("anthropic_api_key") or "",
                             cfg.get("llm_model") or "")
    return res, llm._adapter(res)


async def _fail(conn, ids: list, message: str, *, wake: bool = True) -> list:
    """Mark requests failed. `wake=False` inside a transaction: a waiter woken before the commit
    re-reads its row, still sees it queued, and goes back to sleep for RECHECK_S — the caller
    wakes them (`_wake_all`) once the transaction is over."""
    await conn.execute(
        """UPDATE llm_batch_requests SET status = 'error', error = $2, done_at = now()
            WHERE id = ANY($1::uuid[])""", ids, message[:500])
    if wake:
        _wake_all(ids)
    return list(ids)


def _wake_all(ids) -> None:
    for i in ids:
        _wake(str(i))


async def flush() -> int:
    """Submit every workspace's waiting requests, one batch per workspace. -> requests sent."""
    sent = 0
    async with pool().acquire() as conn:
        clients = await conn.fetch(
            """SELECT client_id FROM llm_batch_requests WHERE status = 'queued'
                GROUP BY client_id
               HAVING min(created_at) < now() - make_interval(secs => $1)
                   OR count(*) >= $2""", FLUSH_AFTER_S, MAX_PER_BATCH)
    for c in clients:
        client_id = c["client_id"]
        try:
            res, adapter = await _resolve(client_id)
        except Exception as exc:  # noqa: BLE001 — one workspace's config must not stop the rest
            log.warning("batch flush: cannot resolve the AI for %s: %s", client_id, exc)
            continue
        failed: list = []
        try:
            sent += await _submit_client(client_id, res, adapter, failed)
        finally:
            _wake_all(failed)                       # after the transaction has committed
    return sent


async def _submit_client(client_id, res, adapter, failed: list) -> int:
    """One workspace's queued requests as one batch, in one transaction. Requests it fails are
    appended to `failed`; the caller wakes their analysers after the commit."""
    from . import llm
    async with pool().acquire() as conn:
        async with conn.transaction():
            rows = await conn.fetch(
                """SELECT id, provider, params FROM llm_batch_requests
                    WHERE client_id = $1 AND status = 'queued'
                    ORDER BY created_at LIMIT $2
                    FOR UPDATE SKIP LOCKED""", client_id, MAX_PER_BATCH)
            if not rows:
                return 0
            stale = [r["id"] for r in rows if r["provider"] != res.provider]
            if stale or not adapter.supports_batch:
                # The workspace moved to another provider while these waited: their stored
                # request is in the old provider's dialect and cannot be sent to the new one.
                gone = [r["id"] for r in rows] if not adapter.supports_batch else stale
                failed += await _fail(conn, gone, "The workspace's AI provider changed while "
                                                  "this request waited; run the check again.",
                                      wake=False)
                rows = [r for r in rows if r["id"] not in set(gone)]
            if not rows:
                return 0
            lines = [(r["id"].hex, json.loads(r["params"]) if isinstance(r["params"], str)
                      else r["params"]) for r in rows]
            ids = [r["id"] for r in rows]
            try:
                provider_batch_id = await adapter.batch_submit(res, lines, opts=llm.CURATE)
            except LLMError as exc:
                log.warning("batch submit failed for %s (%d requests): %s",
                            client_id, len(rows), exc)
                await conn.execute(
                    "UPDATE llm_batch_requests SET submit_attempts = submit_attempts + 1 "
                    "WHERE id = ANY($1::uuid[])", ids)
                given_up = await conn.fetch(
                    "SELECT id FROM llm_batch_requests WHERE id = ANY($1::uuid[]) "
                    "AND submit_attempts >= $2", ids, MAX_SUBMIT_ATTEMPTS)
                if given_up:
                    failed += await _fail(conn, [r["id"] for r in given_up],
                                          f"The AI provider would not accept the batch: {exc}",
                                          wake=False)
                return 0                             # the rest stay queued; the next tick retries
            batch_id = await conn.fetchval(
                """INSERT INTO llm_batches (client_id, provider, provider_batch_id, request_count)
                   VALUES ($1, $2, $3, $4) RETURNING id""",
                client_id, res.provider, provider_batch_id, len(rows))
            # Whoever's key submitted it is who pays: the usage row follows the submission.
            await conn.execute(
                """UPDATE llm_batch_requests
                      SET status = 'submitted', batch_id = $2, submitted_at = now(),
                          connection_id = $3::uuid, byo = $4
                    WHERE id = ANY($1::uuid[])""",
                ids, batch_id, _uuid_or_none(res.connection_id), bool(res.byo))
    log.info("batch submitted | client=%s requests=%d provider_batch=%s",
             client_id, len(ids), provider_batch_id)
    return len(ids)


async def poll() -> int:
    """Read every open batch that is due; store the answers of those that ended. -> answers."""
    from . import llm
    answered = 0
    async with pool().acquire() as conn:
        batches = await conn.fetch(
            """SELECT id, client_id, provider, provider_batch_id, created_at FROM llm_batches
                WHERE status = 'submitted'
                  AND (last_polled_at IS NULL
                       OR last_polled_at < now() - make_interval(secs => $1))
                ORDER BY created_at""", POLL_EVERY_S)
    for b in batches:
        try:
            res, adapter = await _resolve(b["client_id"])
            status = await adapter.batch_status(res, b["provider_batch_id"], opts=llm.CURATE)
        except Exception as exc:  # noqa: BLE001 — try again next tick
            log.warning("batch poll failed for %s: %s", b["provider_batch_id"], exc)
            async with pool().acquire() as conn:
                await conn.execute("UPDATE llm_batches SET last_polled_at = now() WHERE id = $1",
                                   b["id"])
            continue
        async with pool().acquire() as conn:
            await conn.execute("UPDATE llm_batches SET last_polled_at = now() WHERE id = $1",
                               b["id"])
            if status == "in_progress":
                continue
            rows = await conn.fetch(
                """SELECT id, client_id, job_id, summary_id, feature, actor, provider,
                          connection_id, byo, model, tool_name, created_at, origin, run_id
                     FROM llm_batch_requests WHERE batch_id = $1 AND status = 'submitted'""",
                b["id"])
            if status == "failed":
                await _fail(conn, [r["id"] for r in rows],
                            "The provider no longer has this batch; run the check again.")
                await conn.execute(
                    "UPDATE llm_batches SET status = 'failed', ended_at = now() WHERE id = $1",
                    b["id"])
                continue
        answered += await _store_results(b, res, adapter, rows)
    return answered


async def _store_results(b, res, adapter, rows) -> int:
    from . import llm
    by_cid = {r["id"].hex: r for r in rows}
    names = {cid: r["tool_name"] for cid, r in by_cid.items()}
    seen: set[str] = set()
    async with pool().acquire() as conn:
        async for cid, result, err in adapter.batch_results(res, b["provider_batch_id"], names,
                                                            opts=llm.CURATE):
            row = by_cid.get(cid)
            if row is None or cid in seen:
                continue
            seen.add(cid)
            waited_ms = int((time.time() - row["created_at"].timestamp()) * 1000)
            if result is not None:
                await conn.execute(
                    """UPDATE llm_batch_requests SET status = 'done', result = $2::jsonb,
                              done_at = now() WHERE id = $1""",
                    row["id"], json.dumps(dict(result), ensure_ascii=False, default=str))
            else:
                await conn.execute(
                    """UPDATE llm_batch_requests SET status = 'error', error = $2,
                              done_at = now() WHERE id = $1""", row["id"], (err or "")[:500])
            llm._record(feature=row["feature"], client_id=str(row["client_id"]),
                        integration_id=None,
                        model=(result or {}).get("model") or row["model"],
                        usage=(result or {}).get("usage"), latency_ms=waited_ms,
                        ok=result is not None, actor=row["actor"],
                        job_id=str(row["job_id"]) if row["job_id"] else None,
                        summary_id=str(row["summary_id"]) if row["summary_id"] else None,
                        byo=bool(row["byo"]), provider=row["provider"],
                        connection_id=str(row["connection_id"]) if row["connection_id"] else None,
                        batch=True, origin=row["origin"] or "bulk_economy",
                        run_id=str(row["run_id"]) if row["run_id"] else None)
            _wake(str(row["id"]))
        missing = [r["id"] for cid, r in by_cid.items() if cid not in seen]
        if missing:
            await _fail(conn, missing, "The batch ended without an answer to this request.")
        await conn.execute(
            "UPDATE llm_batches SET status = 'ended', ended_at = now() WHERE id = $1", b["id"])
    log.info("batch ended | batch=%s answers=%d missing=%d", b["provider_batch_id"],
             len(seen), len(missing))
    return len(seen)
