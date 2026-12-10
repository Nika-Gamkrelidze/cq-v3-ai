"""Anthropic (Claude) — the house provider, moved here from services/llm.py unchanged in
behaviour: the same request kwargs, prompt caching via the block-form system prompt, and the
streaming transport that long outputs need.

The SDK client comes from a factory the front door hands in (`llm.client`), because llm.py owns
the memoized, process-lifetime client pool and because a test that fakes the SDK patches that
one name. This module never builds an `AsyncAnthropic` itself.
"""
from __future__ import annotations

from collections.abc import AsyncIterator, Callable

import anthropic

from ..ai_resolve import Resolved
from .llm_base import (
    END_TURN,
    MAX_TOKENS,
    TOOL_USE,
    LLMAdapter,
    LLMError,
    ProgressMeter,
    StreamUsage,
    ToolResult,
    usage_of,
)

ClientFactory = Callable[..., anthropic.AsyncAnthropic]


def _system_param(system: str, cache_system: bool):
    """System prompt as-is, or as a single cacheable block.

    Prompt caching needs the block form; keep the plain string by default so every existing
    call site sends byte-identical requests to what it sent before.
    """
    if not system:
        return anthropic.NOT_GIVEN
    if not cache_system:
        return system
    return [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]


def _sdk_timeout(value):
    """The SDK must be handed ITS OWN Timeout type.

    Since the SDK vendored its HTTP stack (httpx2), a Timeout built from the app-level httpx
    is a foreign object inside it, and every request dies in the connect phase as
    APIConnectionError('Connection error.') — which silently took every Claude feature down
    at once on the first image rebuild after the SDK upgrade. The call sites pass
    `anthropic.Timeout` profiles already; this converts anything else (llm_base's provider-
    neutral PROBE_OPTS, a bare number) rather than trusting the caller.
    """
    if value is None or isinstance(value, anthropic.Timeout):
        return value
    if isinstance(value, (int, float)):
        return anthropic.Timeout(float(value), connect=2.0)
    return anthropic.Timeout(connect=getattr(value, "connect", 2.0),
                             read=getattr(value, "read", 60.0),
                             write=getattr(value, "write", 60.0),
                             pool=getattr(value, "pool", 60.0))


async def _stream_progress(st, meter: ProgressMeter) -> None:
    """Drain a message stream, reporting cumulative output tokens as they are produced.

    WHICH EVENT, and why: a forced tool call writes its answer as `content_block_delta`
    events carrying `input_json_delta.partial_json` — fragments of the tool input's JSON, a
    few characters at a time. That is the only per-token signal this kind of call emits. The
    API's exact figure lives in `message_delta.usage.output_tokens` (cumulative, per the
    streaming docs), but the same docs promise only "one or more" `message_delta` events and
    a plain tool call sends one, after the last content block — exact, and far too late to
    move a progress bar with. So the fragments are measured with `estimate_tokens`, and the
    exact figure is folded in if it does arrive early, taking whichever source has seen more
    so the number can never run backwards.

    Matching the RAW event types also avoids double counting: the Python SDK's stream yields
    its own synthesized `text` / `input_json` events interleaved with the raw ones, and both
    describe the same bytes.

    Returns as soon as the meter reports its callback dead — `get_final_message()` drains
    whatever is left, so a broken bar costs the bar and not the call.
    """
    async for event in st:
        etype = getattr(event, "type", None)
        if etype == "content_block_delta":
            delta = getattr(event, "delta", None)
            part = getattr(delta, "partial_json", None)
            if part:
                meter.add_json(part)            # the tool input, as it is written
            else:
                meter.add_text(getattr(delta, "text", None))
        elif etype == "message_delta":
            meter.exact(getattr(getattr(event, "usage", None), "output_tokens", None))
        if meter.dead:
            return


def _wrap(exc: anthropic.APIError) -> LLMError:
    """The provider's refusal as an LLMError a person can read.

    The SDK's own text is `Error code: 400 - {'type': 'error', 'error': {...}}`: the sentence
    that matters ("Your credit balance is too low ...") sits inside a printed dict, and that
    is what every screen showed. When the body carries Anthropic's sentence, the message is
    that sentence, followed by where it came from. Anything else (a timeout, a dropped
    connection, a body in another shape) keeps the SDK's wording.
    """
    body = getattr(exc, "body", None)
    err = body.get("error") if isinstance(body, dict) else None
    said = err.get("message") if isinstance(err, dict) else None
    if isinstance(said, str) and said.strip():
        status = getattr(exc, "status_code", None)
        where = f"Anthropic, HTTP {status}" if isinstance(status, int) else "Anthropic"
        return LLMError(f"{said.strip()} ({where})")
    return LLMError(getattr(exc, "message", None) or str(exc))


class AnthropicAdapter(LLMAdapter):
    provider = "anthropic"
    label = "Anthropic"

    def __init__(self, client_factory: ClientFactory) -> None:
        self._client_factory = client_factory

    def _client(self, res: Resolved, opts: dict) -> anthropic.AsyncAnthropic:
        opts = dict(opts or {})
        if "timeout" in opts:
            opts["timeout"] = _sdk_timeout(opts["timeout"])
        return self._client_factory(res.api_key, base_url=res.base_url, **opts)

    async def call_tool(self, res: Resolved, *, system: str, user: str, tool: dict,
                        max_tokens: int, cache_system: bool, stream: bool,
                        on_progress: Callable[[int], None] | None,
                        opts: dict, on_json: Callable[[str], None] | None = None) -> ToolResult:
        """`stream=True` transports the SAME call over SSE and collects the final message —
        the result is identical. It exists because Anthropic drops long NON-streaming
        requests ("Request timed out or interrupted... long-requests"): a big model writing
        thousands of tokens of dense Georgian guidance takes minutes, which only a stream
        survives. With no `on_progress` the deltas are consumed by the SDK and discarded —
        the code path every caller has always run."""
        cl = self._client(res, opts)
        # A caller reading the answer AS IT IS WRITTEN (`on_json`: Ask the KB's Reply) needs
        # `eager_input_streaming`. Without it the API buffers and validates each tool-input
        # parameter before sending any of it, so the whole Reply arrived in one piece after
        # ~14 s on Haiku (2026-12-02) and the "word by word" stream never moved. Everyone else
        # keeps the buffered, server-validated request they always sent.
        sent_tool = {**tool, "eager_input_streaming": True} if (stream and on_json) else tool
        kwargs = self._request(res, system=system, user=user, tool=sent_tool,
                               max_tokens=max_tokens, cache_system=cache_system)
        try:
            if stream:
                async with cl.messages.stream(**kwargs) as st:
                    if on_progress is not None or on_json is not None:
                        await _stream_progress(st, ProgressMeter(on_progress, on_json))
                    message = await st.get_final_message()
            else:
                message = await cl.messages.create(**kwargs)
        except anthropic.APIError as exc:
            raise _wrap(exc) from exc
        except ValueError as exc:
            # Eager streaming hands over the model's JSON unvalidated; the SDK raises ValueError
            # (from the stream) for JSON it cannot parse at all. Only that error, and only here —
            # an API error above keeps its own type.
            raise LLMError(f"The model's answer was not valid JSON: {exc}") from exc
        return _tool_result(message, tool["name"], res.model)

    @staticmethod
    def _request(res: Resolved, *, system: str, user: str, tool: dict, max_tokens: int,
                 cache_system: bool) -> dict:
        """The Messages API request of one forced tool call — the ONE place it is built, so a
        batch line is exactly the request a live call sends."""
        return dict(
            model=res.model,
            max_tokens=max_tokens,
            system=_system_param(system, cache_system),
            tools=[tool],
            tool_choice={"type": "tool", "name": tool["name"]},
            messages=[{"role": "user", "content": user}],
        )

    # ---- batch mode (bulk analysis, services/llm_batch.py) ---------------------------------
    supports_batch = True

    def batch_params(self, res: Resolved, *, system: str, user: str, tool: dict,
                     max_tokens: int, cache_system: bool) -> dict:
        params = self._request(res, system=system, user=user, tool=tool,
                               max_tokens=max_tokens, cache_system=cache_system)
        if params["system"] is anthropic.NOT_GIVEN:
            del params["system"]                       # a sentinel, not JSON
        return params

    async def batch_submit(self, res: Resolved, requests: list[tuple[str, dict]],
                           *, opts: dict) -> str:
        cl = self._client(res, opts)
        try:
            batch = await cl.messages.batches.create(
                requests=[{"custom_id": cid, "params": params} for cid, params in requests])
        except anthropic.APIError as exc:
            raise _wrap(exc) from exc
        return str(batch.id)

    async def batch_status(self, res: Resolved, batch_id: str, *, opts: dict) -> str:
        cl = self._client(res, opts)
        try:
            batch = await cl.messages.batches.retrieve(batch_id)
        except anthropic.NotFoundError:
            return "failed"
        except anthropic.APIError as exc:
            raise _wrap(exc) from exc
        return "ended" if batch.processing_status == "ended" else "in_progress"

    async def batch_results(self, res: Resolved, batch_id: str, tool_names: dict[str, str],
                            *, opts: dict):
        cl = self._client(res, opts)
        try:
            lines = await cl.messages.batches.results(batch_id)
            async for line in lines:
                cid = str(line.custom_id)
                outcome = line.result
                kind = getattr(outcome, "type", "")
                if kind == "succeeded":
                    yield cid, _tool_result(outcome.message, tool_names.get(cid, ""),
                                            res.model), ""
                elif kind == "errored":
                    err = getattr(getattr(outcome, "error", None), "error", None) \
                        or getattr(outcome, "error", None)
                    yield cid, None, (getattr(err, "message", None) or str(err) or "errored")
                else:                                  # canceled | expired
                    yield cid, None, f"The batch request was {kind or 'not answered'}."
        except anthropic.APIError as exc:
            raise _wrap(exc) from exc


    async def stream_text(self, res: Resolved, *, system: str, user: str, max_tokens: int,
                          opts: dict, usage: StreamUsage) -> AsyncIterator[str]:
        cl = self._client(res, opts)
        try:
            async with cl.messages.stream(
                model=res.model,
                max_tokens=max_tokens,
                system=_system_param(system, False),
                messages=[{"role": "user", "content": user}],
            ) as stream:
                async for text in stream.text_stream:
                    yield text
                message = await stream.get_final_message()
        except anthropic.APIError as exc:
            raise _wrap(exc) from exc
        usage.model = getattr(message, "model", None) or res.model
        usage.usage = usage_of(message)
        usage.stop_reason = getattr(message, "stop_reason", None)


def _tool_result(message, tool_name: str, model: str | None) -> ToolResult:
    """A Messages API response -> the forced tool's input, usage and stop reason. Shared by the
    live call and the batch results, so both read an answer the same way."""
    stop = getattr(message, "stop_reason", None)
    found: dict | None = None
    for block in getattr(message, "content", None) or []:
        if getattr(block, "type", None) == "tool_use" and getattr(block, "name", None) == tool_name:
            # Unvalidated (eager) input can come back as a partial object, never a non-dict
            # we would crash on; every eager caller normalises each field, and a cut-off
            # answer is still caught by stop_reason below.
            found = dict(block.input) if isinstance(block.input, dict) else {}
            break
    if stop == "max_tokens":
        stop = MAX_TOKENS
    elif found is not None:
        stop = TOOL_USE
    else:
        stop = stop or END_TURN
    return ToolResult(input=found, usage=usage_of(message), stop_reason=stop,
                      model=getattr(message, "model", None) or model or "")
