"""One front door for every text-model call: resolved, bounded, memoized, and metered.

Why this file exists — three problems that every call site had independently:

1. **No timeout.** `claude.py`, `factcheck.py` and `scoring.py` each built a bare
   `anthropic.AsyncAnthropic(api_key=...)`, whose SDK defaults are a 600 s read timeout with
   `max_retries=2`. One hung upstream call could therefore pin the single uvicorn worker for
   ~20 minutes. Timeouts here are explicit and per-feature: an interactive copilot turn is not
   allowed to wait as long as a batch analysis.
2. **A fresh client per call.** Each call also did `await client.close()` in a `finally`, so
   every analysis paid a new TLS handshake. Clients are now memoized for the process lifetime.
3. **No accounting.** `message.usage` was read nowhere in the repo. Chat is 100-1000x the
   request volume of audio, so starting to record it only once chat ships would leave a
   permanently blind period on cost. Every call through here writes an `llm_usage` row.

Plus admission control: `_LLM_SEM` caps in-flight model calls, and a caller that cannot get a
slot within a second gets an error (routers turn `LLMBusyError` into a 429) rather than
queueing behind an unbounded backlog and timing out anyway.

And now a fourth: **which provider.** A tenant may run on Anthropic, OpenAI or Gemini — a
superadmin-assigned connection, or a key of their own — and the fifteen call sites must not
know or care. `call_tool` and `stream_text` keep the signatures they always had; they ask
`ai_resolve.resolve()` whose provider/model/key this call runs on, then hand the call to that
provider's adapter (`providers/llm_*.py`). The adapters speak the wire formats; this file owns
everything a call site can observe — the exceptions, the truncation check, the usage row.
Anything that reads a key from settings and talks to a model WITHOUT going through here would
silently bypass a tenant's configuration, so new AI code goes through `llm.py`.
"""
import asyncio
import contextlib
import dataclasses
import logging
import time
import uuid
from collections.abc import AsyncIterator, Callable

import anthropic

from ..config import settings
from ..db import pool
from . import ai_resolve, attribution, llm_batch
from .ai_resolve import Resolved
from .providers import llm_anthropic, llm_gemini, llm_openai
from .providers.llm_base import (  # noqa: F401 — re-exported: call sites use llm.LLMError etc.
    MAX_TOKENS,
    NARROW_TOKENS_PER_CHAR,
    WIDE_TOKENS_PER_CHAR,
    LLMAdapter,
    LLMBusyError,
    LLMError,
    LLMTruncatedError,
    StreamUsage,
    ToolResult,
    estimate_tokens,
    usage_of,
)

log = logging.getLogger("cq")

# Per-feature timeout/retry profiles. Pass one of these as `opts=`.
# connect is short everywhere (a slow TCP/TLS handshake is a dead upstream, not a slow model);
# the read budget is what differs — batch work may wait, an interactive turn may not.
#
# anthropic.Timeout, NOT httpx.Timeout: since the SDK vendored its HTTP stack (httpx2), a
# Timeout built from the app-level httpx is a foreign object inside it, and every request
# dies in the connect phase as APIConnectionError('Connection error.') — which silently took
# every Claude feature down at once on the first image rebuild after the SDK upgrade. The
# HTTP adapters (OpenAI, Gemini) read the same four fields off it into their own httpx.
ANALYSIS = dict(timeout=anthropic.Timeout(60.0, connect=2.0), max_retries=1)
COPILOT = dict(timeout=anthropic.Timeout(6.0, connect=1.0), max_retries=0)
ANSWER = dict(timeout=anthropic.Timeout(25.0, connect=1.0), max_retries=1)
CURATE = dict(timeout=anthropic.Timeout(60.0, connect=2.0), max_retries=1)
# Background import work: nobody is staring at a spinner, and one segment can be 12k chars
# of scorecard rows that all have to come back out as entries — give it a long read budget.
RESTRUCTURE = dict(timeout=anthropic.Timeout(180.0, connect=2.0), max_retries=1)
# The registry's "Test connection" button: a human is waiting, and a retry would only hide
# the very failure they are trying to see.
PROBE = dict(timeout=anthropic.Timeout(20.0, connect=3.0), max_retries=0)

# How long a caller waits for an admission slot before being told to come back later.
ADMIT_TIMEOUT_S = 1.0


# Memoized Anthropic SDK clients, keyed by (api_key, timeout, max_retries, base_url). Never
# closed: they are process-lifetime connection pools, and closing one mid-flight would break
# another caller. This is safe ONLY because the API runs a single uvicorn worker (no --workers
# in backend/Dockerfile) — with more than one worker each would hold its own copy, which is
# still correct but multiplies the real concurrency ceiling below.
_clients: dict[tuple, anthropic.AsyncAnthropic] = {}

# Admission control. One worker means this semaphore IS the service's model concurrency,
# whichever provider answers.
_LLM_SEM = asyncio.Semaphore(settings.llm_max_concurrency)

# Strong refs to in-flight accounting tasks — asyncio only weakly references tasks, so
# without this a usage write can be garbage-collected before it runs.
_usage_tasks: set[asyncio.Task] = set()


def client(api_key: str, *, timeout, max_retries: int,
           base_url: str | None = None) -> anthropic.AsyncAnthropic:
    key = (api_key, repr(timeout), max_retries, base_url)
    inst = _clients.get(key)
    if inst is None:
        inst = anthropic.AsyncAnthropic(api_key=api_key, timeout=timeout,
                                        max_retries=max_retries,
                                        **({"base_url": base_url} if base_url else {}))
        _clients[key] = inst
    return inst


# Catalog id -> adapter. Adding a provider is one module under providers/ plus one line here.
# The Anthropic adapter borrows `client()` above rather than owning a pool of its own, and it
# is handed a lambda rather than the function so a test that fakes the SDK (by patching
# `llm.client`) is honoured — the name is looked up at call time, not at import.
_ADAPTERS: dict[str, LLMAdapter] = {
    "anthropic": llm_anthropic.AnthropicAdapter(lambda api_key, **kw: client(api_key, **kw)),
    "openai": llm_openai.OpenAIAdapter(),
    "gemini": llm_gemini.GeminiAdapter(),
}


def _adapter(res: Resolved) -> LLMAdapter:
    adapter = _ADAPTERS.get(res.provider)
    if adapter is None:
        raise LLMError(f"No text-AI adapter for provider {res.provider!r}.")
    return adapter


async def _resolve(client_id: str | None, api_key: str, model: str) -> Resolved:
    """Whose provider, model and key this call runs on.

    `api_key` and `model` are what the call site read from the legacy deployment settings;
    they are the bottom of the resolution chain (see ai_resolve) and are only used when no
    registry layer sets a value. Doing it at this one chokepoint is why the call sites do
    not each have to remember to.

    A CONFIG LOOKUP MUST NEVER BREAK AN AI CALL — the rule the old per-tenant overlay kept,
    enforced here rather than trusted: if the resolver cannot be read at all (no pool, a
    registry table missing mid-migration), the call runs on the legacy layer the caller
    already holds — Anthropic, with the deployment key and model — and the failure is logged.
    """
    try:
        res = await ai_resolve.resolve(client_id, "llm", api_key=api_key, model=model)
    except Exception:  # noqa: BLE001 — see docstring
        log.exception("AI resolution failed for %s; running on the legacy settings", client_id)
        legacy = getattr(ai_resolve, "LEGACY_PROVIDER", {}).get("llm", "anthropic")
        res = Resolved("llm", legacy, model or None, api_key or "", None)
    if not res.model:
        raise LLMError(f"No model is configured for the {res.provider} text AI.")
    return res


def _with_model(res: Resolved, model: str | None) -> Resolved:
    """A feature's own model (the chat bot's) in place of the resolved one: same provider, key
    and base URL, so a call still runs on the connection the workspace resolved to.

    Only on our own Anthropic connection. A workspace on its own subscription chose its model
    and pays for it, and a Claude id sent to another provider would fail every call.
    shortcut: Anthropic only; add a per-provider model map when another provider needs one.
    """
    if model and res.provider == "anthropic" and res.source != "byo":
        return dataclasses.replace(res, model=model)
    return res


@contextlib.asynccontextmanager
async def _admit(feature: str, timeout_s: float = ADMIT_TIMEOUT_S):
    """The 1s default exists so interactive routes can 429 fast. Background callers
    (imports, batch work) pass a long timeout_s instead — the one caller that can afford
    to wait for a slot must not be the one that gives up after a second."""
    try:
        await asyncio.wait_for(_LLM_SEM.acquire(), timeout=timeout_s)
    except asyncio.TimeoutError:
        log.warning("llm admission rejected (feature=%s, limit=%s)", feature,
                    settings.llm_max_concurrency)
        raise LLMBusyError("The AI service is busy right now — please retry in a moment.") from None
    try:
        yield
    finally:
        _LLM_SEM.release()


def _record(*, feature: str, client_id: str | None, integration_id: str | None, model: str,
            message=None, usage: dict | None = None, latency_ms: int, ok: bool,
            byo: bool = False, actor: str | None = None, job_id: str | None = None,
            provider: str | None = None, connection_id: str | None = None,
            capability: str = "llm", conversation_id: str | None = None,
            turn_id: str | None = None, suggest_ref: str | None = None,
            summary_id: str | None = None, audio_seconds: float | None = None,
            characters: int | None = None, batch: bool = False,
            origin: str | None = None, run_id: str | None = None) -> None:
    """Fire-and-forget one `llm_usage` row. Accounting must never fail a turn.

    Deliberately not awaited and deliberately not holding a pool connection across the LLM
    call itself: the write happens after the response is already in hand.

    Every argument is optional-with-a-default for a reason learned the hard way: this is
    called from an `except` path, so a signature mismatch here does not surface as a broken
    metric — it replaces the real API error with a TypeError and takes the whole feature down.

    `usage` is the adapter's normalised block (`ToolResult["usage"]`); `message` is the older
    spelling, an Anthropic-SDK-shaped response, still read when `usage` is not given.

    `actor` and `job_id` normally come from the request context rather than the call site
    (see `attribution`): the fifteen places that reach a model sit several frames below the
    request and would each have to thread two arguments they otherwise have no use for. An
    explicit argument still wins, for a caller that genuinely knows better.

    `provider` and `connection_id` say WHOSE money and WHICH registry connection — with
    `byo` they are what lets spend be grouped by provider and charged to the right party.

    The rest answer "which piece of work was this" in the detail the usage page drills into
    (db/usage_detail.sql): `capability` (llm | stt | tts | voice_tone, because a speech-to-text
    call is metered here too, through `record_usage`), the chat `conversation_id` / `turn_id` /
    `suggest_ref` that caused a bot or copilot call, the `summary_id` of a multi-call summary
    (read from the request context like the job), and the non-token units a voice provider
    bills by — `audio_seconds` and `characters`.

    The caller's address (`client_ip`) is read from the request context too, so a visitor's
    or an account's spend can be added up per address (db/visitors.sql).
    """
    ctx_actor, ctx_job = attribution.current()
    actor = actor or ctx_actor
    job_id = job_id or ctx_job
    summary_id = summary_id or attribution.current_summary()
    if usage is None and message is not None:
        usage = usage_of(message)
    usage = usage or {}
    row = (
        client_id,
        integration_id,
        feature,
        model,
        usage.get("input_tokens"),
        usage.get("output_tokens"),
        usage.get("cache_read_tokens"),
        usage.get("cache_creation_tokens"),
        latency_ms,
        ok,
        actor,
        job_id,
        byo,
        provider,
        connection_id,
        capability or "llm",
        _uuid_or_none(conversation_id),
        _uuid_or_none(turn_id),
        suggest_ref,
        _uuid_or_none(summary_id),
        float(audio_seconds) if audio_seconds is not None else None,
        int(characters) if characters is not None else None,
        bool(batch),
        attribution.current_ip(),
        origin or attribution.current_origin() or "background",
        _uuid_or_none(run_id or attribution.current_run()),
    )
    try:
        task = asyncio.create_task(_write_usage(row))
    except RuntimeError:  # no running loop (shouldn't happen under uvicorn)
        return
    _usage_tasks.add(task)
    task.add_done_callback(_usage_tasks.discard)


async def usage_settled(timeout: float = 5.0) -> None:
    """Wait until the usage rows scheduled SO FAR are in the table (or `timeout` seconds).

    `_record` writes a row in a task of its own, so that accounting never delays an answer.
    One caller needs the opposite: the anonymous gate (`anon_gate`) lets the next request of
    an address in only when this one's spend can be read. It waits for every write in flight
    at this moment, other requests' included: they are single INSERTs, and a row too many is
    a wait of milliseconds where a row too few would be a limit read too low. Never raises.
    """
    try:
        loop = asyncio.get_running_loop()
        pending = [t for t in _usage_tasks if not t.done() and t.get_loop() is loop]
        if pending:
            await asyncio.wait(pending, timeout=timeout)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - a wait that fails is a wait that is over
        log.warning("waiting for usage rows failed: %s", exc)


def _uuid_or_none(value) -> str | None:
    """A usage row's link columns are uuids. A malformed one is dropped to NULL here rather
    than failing the INSERT, which would lose the whole row — the tokens were still spent."""
    if not value:
        return None
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        return None


def record_usage(*, feature: str, client_id: str | None, model: str | None, capability: str,
                 latency_ms: int, ok: bool, usage: dict | None = None,
                 res: Resolved | None = None, audio_seconds: float | None = None,
                 characters: int | None = None, provider: str | None = None,
                 integration_id: str | None = None, conversation_id: str | None = None,
                 turn_id: str | None = None, suggest_ref: str | None = None) -> None:
    """Meter a call that did NOT go through this module's text seam — speech-to-text, text-to-
    speech, the local voice-tone model, another answer engine (Briano, `chat_engine.py`) — into
    the same `llm_usage` table, so a recording's transcription sits beside its fact-check and a
    bot conversation's engine calls beside its hand-over summary on the usage page.

    `provider` names a provider that is not a registry connection (`res` wins when given); the
    chat attribution arguments are the same as `call_tool`'s.

    Never raises, for the reason `_record` never does: `voice.py` calls this from its error
    path too, and accounting must not replace a provider's real error with its own.
    """
    try:
        _record(feature=feature, client_id=client_id, integration_id=integration_id,
                model=model or "unknown", usage=usage, latency_ms=latency_ms, ok=ok,
                byo=bool(res.byo) if res is not None else False,
                provider=res.provider if res is not None else provider,
                connection_id=res.connection_id if res is not None else None,
                capability=capability, audio_seconds=audio_seconds, characters=characters,
                conversation_id=conversation_id, turn_id=turn_id, suggest_ref=suggest_ref)
    except Exception as exc:  # noqa: BLE001 — cost accounting can never break a call
        log.warning("usage record failed (%s): %s", feature, exc)


async def _write_usage(row: tuple) -> None:
    try:
        async with pool().acquire() as conn:
            await conn.execute(
                """
                INSERT INTO llm_usage (client_id, integration_id, feature, model,
                                       input_tokens, output_tokens,
                                       cache_read_tokens, cache_creation_tokens, latency_ms, ok,
                                       actor, job_id, byo, provider, connection_id,
                                       capability, conversation_id, turn_id, suggest_ref,
                                       summary_id, audio_seconds, characters, batch,
                                       client_ip, origin, run_id)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12::uuid, $13, $14,
                        $15::uuid, $16, $17::uuid, $18::uuid, $19, $20::uuid, $21, $22, $23,
                        $24, $25, $26::uuid)
                """, *row)
    except Exception as exc:  # noqa: BLE001 — cost accounting can never break a turn
        log.warning("llm_usage write failed: %s", exc)


async def call_tool(*, feature: str, client_id: str | None, api_key: str, model: str,
                    system: str, user: str, tool: dict, opts: dict,
                    max_tokens: int = 4096, cache_system: bool = False,
                    integration_id: str | None = None,
                    model_override: str | None = None,
                    admit_timeout_s: float = ADMIT_TIMEOUT_S,
                    stream: bool = False,
                    on_progress: Callable[[int], None] | None = None,
                    actor: str | None = None, job_id: str | None = None,
                    conversation_id: str | None = None, turn_id: str | None = None,
                    suggest_ref: str | None = None,
                    on_json: Callable[[str], None] | None = None) -> dict:
    """The house forced-tool-use pattern: one tool, tool_choice pinned to it, strict schema.

    Returns the tool_use block's input as a plain dict. Raises LLMError if the model answered
    without calling the tool (which forcing makes very unlikely, but never impossible), and
    LLMTruncatedError if the answer hit max_tokens — a truncated tool input parses as a
    smaller-but-valid dict, so without this check the caller silently loses the cut-off tail.

    `tool` is written in the house (Anthropic) shape; each adapter translates it and its
    schema into what its provider's strict mode accepts (`llm_base.translate_schema`).

    `stream=True` transports the SAME call over SSE and collects the final result — identical
    output. It exists because Anthropic drops long NON-streaming requests ("Request timed out
    or interrupted... long-requests"): a big model writing thousands of tokens of dense
    Georgian guidance takes minutes, which only a stream survives. Callers whose outputs can
    be big (restructure, rubric import) must pass it; the other adapters honour it too.

    `on_progress(cumulative_output_tokens)` turns that same stream into a progress signal
    (`stream=True` only — a blocking call has nothing to say until it is over). Without it
    the deltas are consumed and discarded, which is what every other caller here still does:
    when it is None the adapter runs the code path it has always run.

    `api_key` and `model` are the DEPLOYMENT default; the registry (a default or assigned
    connection) or the tenant's own key is substituted here — see `_resolve`.

    `conversation_id` / `turn_id` / `suggest_ref` attribute a chat call to the conversation and
    the message that caused it (usage only; nothing else reads them).

    `on_json(fragment)` (needs `stream=True`) hears the tool input's JSON as it is written, so a
    caller can show an answer while it is still arriving (Ask the KB). The returned dict is
    the same either way.
    """
    res = _with_model(await _resolve(client_id, api_key, model), model_override)
    adapter = _adapter(res)
    if llm_batch.batchable(client_id=client_id, adapter=adapter, on_json=on_json,
                           on_progress=on_progress):
        # Bulk analysis, Economy mode (docs/BULK_ANALYSIS.md): the request goes into the
        # provider's half-price batch and this waits — possibly hours — for its answer. No
        # admission slot is held while it waits; the usage row is written when the answer
        # arrives (llm_batch.poll), so nothing is recorded here.
        result = await llm_batch.call(
            res, adapter, feature=feature, client_id=client_id, actor=actor, job_id=job_id,
            system=system, user=user, tool=tool, max_tokens=max_tokens,
            cache_system=cache_system)
        return _tool_input(result, adapter, tool, max_tokens)
    started = time.monotonic()
    # Only passed when used: an adapter (or a test double) that predates it keeps working.
    extra = {"on_json": on_json} if on_json is not None else {}
    async with _admit(feature, timeout_s=admit_timeout_s):
        try:
            result = await adapter.call_tool(
                res, system=system, user=user, tool=tool, max_tokens=max_tokens,
                cache_system=cache_system, stream=stream, on_progress=on_progress, opts=opts,
                **extra)
        except LLMError:
            _record(feature=feature, client_id=client_id, integration_id=integration_id,
                    model=res.model, usage=None,
                    latency_ms=int((time.monotonic() - started) * 1000), ok=False,
                    actor=actor, job_id=job_id, byo=res.byo,
                    provider=res.provider, connection_id=res.connection_id,
                    conversation_id=conversation_id, turn_id=turn_id, suggest_ref=suggest_ref)
            raise

    _record(feature=feature, client_id=client_id, integration_id=integration_id,
            model=res.model, usage=result["usage"],
            latency_ms=int((time.monotonic() - started) * 1000), ok=True,
            actor=actor, job_id=job_id, byo=res.byo,
            provider=res.provider, connection_id=res.connection_id,
            conversation_id=conversation_id, turn_id=turn_id, suggest_ref=suggest_ref)
    return _tool_input(result, adapter, tool, max_tokens)


def _tool_input(result, adapter: LLMAdapter, tool: dict, max_tokens: int) -> dict:
    """The forced tool's input, or the error the call sites expect — the same for a live
    answer and a batch answer."""
    if result["stop_reason"] == MAX_TOKENS:
        raise LLMTruncatedError(
            f"The model ran out of output budget ({max_tokens} tokens) before finishing.")
    if result["input"] is None:
        raise LLMError(f"{adapter.label} did not return a {tool['name']} result.")
    return result["input"]


async def stream_text(*, feature: str, client_id: str | None, api_key: str, model: str,
                      system: str, user: str, opts: dict,
                      max_tokens: int = 1024,
                      integration_id: str | None = None,
                      model_override: str | None = None,
                      conversation_id: str | None = None, turn_id: str | None = None,
                      suggest_ref: str | None = None) -> AsyncIterator[str]:
    """Yield plain text deltas. The admission slot is held for the whole stream, because an
    open stream is exactly as much upstream concurrency as a blocking call.

    Resolves the tenant's provider for the same reason `call_tool` does.

    A stream the consumer abandons (a customer closing the widget mid-answer cancels the SSE
    pump) still writes its row, as failed and with whatever usage had arrived: those tokens
    were generated and billed, and a stream that vanished from the ledger would make the bot
    look cheaper than it is."""
    res = _with_model(await _resolve(client_id, api_key, model), model_override)
    adapter = _adapter(res)
    holder = StreamUsage()
    started = time.monotonic()
    async with _admit(feature):
        try:
            async for text in adapter.stream_text(res, system=system, user=user,
                                                  max_tokens=max_tokens, opts=opts,
                                                  usage=holder):
                yield text
        except LLMError:
            _record(feature=feature, client_id=client_id, integration_id=integration_id,
                    model=res.model, usage=None,
                    latency_ms=int((time.monotonic() - started) * 1000), ok=False,
                    byo=res.byo, provider=res.provider, connection_id=res.connection_id,
                    conversation_id=conversation_id, turn_id=turn_id,
                    suggest_ref=suggest_ref)
            raise
        except (GeneratorExit, asyncio.CancelledError):
            _record(feature=feature, client_id=client_id, integration_id=integration_id,
                    model=res.model, usage=holder.usage,
                    latency_ms=int((time.monotonic() - started) * 1000), ok=False,
                    byo=res.byo, provider=res.provider, connection_id=res.connection_id,
                    conversation_id=conversation_id, turn_id=turn_id,
                    suggest_ref=suggest_ref)
            raise

    # The model we ASKED for, as `call_tool` records it, not the dated snapshot the stream
    # reports back (`claude-haiku-4-5-20251001`): the price list is keyed by the requested id,
    # and one model under two names showed up unpriced and split on the usage page.
    _record(feature=feature, client_id=client_id, integration_id=integration_id,
            model=res.model, usage=holder.usage,
            latency_ms=int((time.monotonic() - started) * 1000), ok=True,
            byo=res.byo, provider=res.provider, connection_id=res.connection_id,
            conversation_id=conversation_id, turn_id=turn_id, suggest_ref=suggest_ref)


async def probe(res: Resolved, *, client_id: str | None = None) -> dict:
    """Does exactly this provider/model/key answer? For the registry's "Test connection".

    One tiny forced tool call ("reply with {ok: true}") on the adapter `res.provider` names,
    returning {"ok": bool, "detail": str} with plain English either way — never raising, so
    a router can hand the outcome straight back to the button. The call is admitted and
    metered like any other (feature "probe"), because it spends real tokens on somebody's key;
    `client_id` is only attribution for a tenant testing their own override.
    """
    try:
        adapter = _adapter(res)
    except LLMError as exc:
        return {"ok": False, "detail": str(exc)}
    if not res.model:
        return {"ok": False, "detail": "No model is set for this connection — pick one first."}
    started = time.monotonic()
    try:
        async with _admit("probe"):
            outcome = await adapter.probe(res, opts=PROBE)
    except LLMBusyError as exc:
        return {"ok": False, "detail": str(exc)}
    result = outcome.get("result")
    _record(feature="probe", client_id=client_id, integration_id=None, model=res.model,
            usage=result["usage"] if result else None,
            latency_ms=int((time.monotonic() - started) * 1000), ok=bool(outcome["ok"]),
            byo=res.byo, provider=res.provider, connection_id=res.connection_id)
    return {"ok": bool(outcome["ok"]), "detail": outcome["detail"]}
