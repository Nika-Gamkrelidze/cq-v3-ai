"""Batch mode for AI calls (services/llm_batch.py, docs/BULK_ANALYSIS.md).

The rules that matter: inside `llm_batch.scope()` an analyser's `llm.call_tool` becomes a stored
request answered by a provider batch; a request asked again is answered from the store (never
paid twice); a live reader is never batched; a failed batch request is an LLMError for the
analyser; and a batch call is costed at the price row's batch discount.

Pure parts first; then the whole cycle against a real database, on the app's own loop
(`api.portal.call`, as test_noc_live does — the asyncpg pool belongs to that loop), with a fake
provider adapter.
"""
import asyncio
import json
import uuid

import pytest

from app.services import llm, llm_batch
from app.services.ai_resolve import Resolved
from app.services.providers.llm_base import TOOL_USE, LLMError, ToolResult
from conftest import sql

# Captured at import, before conftest's autouse `no_llm` replaces `llm.call_tool` with a tripwire
# for the test's duration — the same thing test_llm_providers does. These tests drive the real
# seam against a FAKE provider, so no model is ever reached.
_REAL_CALL_TOOL = llm.call_tool

TOOL = {"name": "submit", "description": "d", "strict": True,
        "input_schema": {"type": "object", "properties": {"n": {"type": "integer"}},
                         "required": ["n"], "additionalProperties": False}}


# ---- pure ----------------------------------------------------------------------------------------
def test_the_request_key_is_the_exact_request_for_this_recording_and_analyser():
    p = {"model": "m", "messages": [{"role": "user", "content": "x"}]}
    k = llm_batch.request_key("c", "j", "factcheck", "anthropic", p)
    assert k == llm_batch.request_key("c", "j", "factcheck", "anthropic", dict(p))
    assert k != llm_batch.request_key("c", "j2", "factcheck", "anthropic", p)
    assert k != llm_batch.request_key("c", "j", "scoring", "anthropic", p)
    assert k != llm_batch.request_key("c2", "j", "factcheck", "anthropic", p)
    assert k != llm_batch.request_key("c", "j", "factcheck", "anthropic",
                                      {**p, "max_tokens": 5})


class _Live:
    supports_batch = False


class _Batch:
    supports_batch = True


def test_only_a_scoped_workspace_call_with_no_live_reader_on_a_batch_provider_is_batched():
    assert not llm_batch.batchable(client_id="c", adapter=_Batch(), on_json=None, on_progress=None)
    with llm_batch.scope():
        assert llm_batch.batchable(client_id="c", adapter=_Batch(), on_json=None, on_progress=None)
        assert not llm_batch.batchable(client_id=None, adapter=_Batch(), on_json=None,
                                       on_progress=None)
        assert not llm_batch.batchable(client_id="c", adapter=_Live(), on_json=None,
                                       on_progress=None)
        assert not llm_batch.batchable(client_id="c", adapter=_Batch(), on_json=print,
                                       on_progress=None)
        assert not llm_batch.batchable(client_id="c", adapter=_Batch(), on_json=None,
                                       on_progress=print)
    assert not llm_batch.active()


def test_the_anthropic_batch_line_is_the_live_request():
    from app.services.providers.llm_anthropic import AnthropicAdapter
    a = AnthropicAdapter(lambda *a, **k: None)
    res = Resolved("llm", "anthropic", "claude-x", "k", None)
    live = a._request(res, system="sys", user="usr", tool=TOOL, max_tokens=77, cache_system=True)
    line = a.batch_params(res, system="sys", user="usr", tool=TOOL, max_tokens=77,
                          cache_system=True)
    assert line == live and json.loads(json.dumps(line)) == line
    assert line["tool_choice"] == {"type": "tool", "name": "submit"}
    # No system prompt: the SDK's NOT_GIVEN sentinel never reaches a stored, JSON request.
    bare = a.batch_params(res, system="", user="u", tool=TOOL, max_tokens=5, cache_system=False)
    assert "system" not in bare


# ---- the cycle, against a real database ---------------------------------------------------------
class FakeBatchAdapter:
    """A provider with a batch mode. Answers {"n": len(user)} for every request, or errors."""
    provider = "anthropic"
    label = "Fake"
    supports_batch = True

    def __init__(self):
        self.submitted: list[list[tuple[str, dict]]] = []
        self.status = "ended"
        self.fail_ids: set[str] = set()
        self.live_calls = 0
        self.refuse = False

    async def call_tool(self, res, **kw):
        self.live_calls += 1
        return ToolResult(input={"n": -1}, usage={"input_tokens": 1, "output_tokens": 1},
                          stop_reason=TOOL_USE, model="m")

    def batch_params(self, res, *, system, user, tool, max_tokens, cache_system):
        return {"model": res.model, "system": system, "user": user, "tool": tool["name"],
                "max_tokens": max_tokens}

    async def batch_submit(self, res, requests, *, opts):
        if self.refuse:
            raise LLMError("invalid_request: max_tokens too large")
        self.submitted.append(list(requests))
        return f"pb-{len(self.submitted)}"

    async def batch_status(self, res, batch_id, *, opts):
        return self.status

    async def batch_results(self, res, batch_id, tool_names, *, opts):
        lines = self.submitted[int(batch_id.split("-")[1]) - 1]
        for cid, params in lines:
            if params["user"] in self.fail_ids:
                yield cid, None, "overloaded"
            else:
                yield cid, ToolResult(input={"n": len(params["user"])},
                                      usage={"input_tokens": 1000, "output_tokens": 100},
                                      stop_reason=TOOL_USE, model="claude-fake"), ""


@pytest.fixture
def fake(api, seed, monkeypatch):
    adapter = FakeBatchAdapter()
    res = Resolved("llm", "anthropic", "claude-fake", "k", None)

    async def resolve(client_id, api_key, model):
        return res
    monkeypatch.setattr(llm, "_resolve", resolve)
    monkeypatch.setattr(llm, "_adapter", lambda r: adapter)
    monkeypatch.setattr(llm_batch, "FLUSH_AFTER_S", 0)
    monkeypatch.setattr(llm_batch, "POLL_EVERY_S", 0)
    client = seed["a"]["client_id"]
    yield adapter, client
    sql(lambda c: c.execute("DELETE FROM llm_usage WHERE client_id = $1 AND feature LIKE 'bt_%'",
                            uuid.UUID(client)))
    sql(lambda c: c.execute("DELETE FROM llm_batch_requests WHERE client_id = $1",
                            uuid.UUID(client)))
    sql(lambda c: c.execute("DELETE FROM llm_batches WHERE client_id = $1", uuid.UUID(client)))


def _ask(client, user, feature="bt_check", **kw):
    return _REAL_CALL_TOOL(feature=feature, client_id=client, api_key="k", model="m", system="s",
                           user=user, tool=TOOL, opts=llm.ANALYSIS, **kw)


async def _settle():
    """Let the fire-and-forget usage writes finish."""
    await asyncio.sleep(0)
    if llm._usage_tasks:
        await asyncio.gather(*list(llm._usage_tasks), return_exceptions=True)


def test_a_scoped_call_waits_for_its_batch_and_is_recorded_once_at_batch_price(api, fake):
    adapter, client = fake

    async def scenario():
        with llm_batch.scope():
            first = asyncio.create_task(_ask(client, "hello"))
            second = asyncio.create_task(_ask(client, "hi"))
        await asyncio.sleep(0.3)                           # both stored as queued requests
        assert not first.done() and adapter.live_calls == 0
        sent = await llm_batch.flush()
        answered = await llm_batch.poll()
        out = await asyncio.wait_for(asyncio.gather(first, second), 5)
        await _settle()
        # Asked again (a restart re-runs the analyser): answered from the store, nothing sent.
        with llm_batch.scope():
            again = await asyncio.wait_for(_ask(client, "hello"), 5)
        return sent, answered, out, again
    sent, answered, out, again = api.portal.call(scenario)

    assert (sent, answered) == (2, 2) and len(adapter.submitted) == 1
    assert out == [{"n": 5}, {"n": 2}] and again == {"n": 5}
    rows = sql(lambda c: c.fetch(
        "SELECT batch, ok, input_tokens, output_tokens, origin FROM llm_usage "
        "WHERE client_id = $1 AND feature = 'bt_check'", uuid.UUID(client)))
    assert len(rows) == 2, "one usage row per answer, none for the replay"
    assert all(r["batch"] and r["ok"] and r["input_tokens"] == 1000 for r in rows)
    # Written by the worker long after the request: the origin was stored with the request.
    assert all(r["origin"] == "bulk_economy" for r in rows)


def test_a_live_reader_inside_the_scope_is_called_live(api, fake):
    adapter, client = fake

    async def scenario():
        with llm_batch.scope():
            return await _ask(client, "x", stream=True, on_json=lambda piece: None)
    assert api.portal.call(scenario) == {"n": -1}
    assert adapter.live_calls == 1 and adapter.submitted == []


def test_a_failed_batch_request_is_an_llm_error_for_the_analyser(api, fake):
    adapter, client = fake
    adapter.fail_ids = {"boom"}

    async def scenario():
        with llm_batch.scope():
            t = asyncio.create_task(_ask(client, "boom", feature="bt_fail"))
        await asyncio.sleep(0.3)
        await llm_batch.flush()
        await llm_batch.poll()
        try:
            await asyncio.wait_for(t, 5)
        except LLMError as exc:
            await _settle()
            return str(exc)
        return None
    assert api.portal.call(scenario) == "overloaded"
    [row] = sql(lambda c: c.fetch(
        "SELECT batch, ok FROM llm_usage WHERE client_id = $1 AND feature = 'bt_fail'",
        uuid.UUID(client)))
    assert row["batch"] and row["ok"] is False


def test_an_open_batch_keeps_its_analysers_waiting(api, fake):
    adapter, client = fake
    adapter.status = "in_progress"

    async def scenario():
        with llm_batch.scope():
            t = asyncio.create_task(_ask(client, "wait", feature="bt_wait"))
        await asyncio.sleep(0.3)
        await llm_batch.flush()
        await llm_batch.poll()
        await asyncio.sleep(0.2)
        waiting = not t.done()
        t.cancel()
        return waiting
    assert api.portal.call(scenario) is True
    status = sql(lambda c: c.fetchval(
        "SELECT status FROM llm_batch_requests WHERE client_id = $1 AND feature = 'bt_wait'",
        uuid.UUID(client)))
    assert status == "submitted"


def test_a_batch_the_provider_refuses_fails_its_requests_after_a_few_tries(api, fake):
    adapter, client = fake
    adapter.refuse = True

    async def scenario():
        with llm_batch.scope():
            t = asyncio.create_task(_ask(client, "never", feature="bt_refused"))
        await asyncio.sleep(0.3)
        for _ in range(llm_batch.MAX_SUBMIT_ATTEMPTS):
            assert not t.done()
            await llm_batch.flush()
        try:
            await asyncio.wait_for(t, 5)
        except LLMError as exc:
            return str(exc)
        return None
    message = api.portal.call(scenario)
    assert message and "would not accept" in message and "max_tokens" in message
    assert adapter.submitted == []


def test_a_batch_call_costs_the_price_minus_the_batch_discount(api, seed):
    client = uuid.UUID(seed["a"]["client_id"])
    model = f"bt-model-{uuid.uuid4().hex[:8]}"

    async def run(c):
        await c.execute(
            """INSERT INTO ai_prices (provider, model, effective_from, input_per_mtok,
                                      output_per_mtok, created_by)
               VALUES ('anthropic', $1, now() - interval '1 day', 3, 15, 'test')""", model)
        out = []
        for batch in (False, True):
            out.append(await c.fetchval(
                """INSERT INTO llm_usage (client_id, feature, model, input_tokens, output_tokens,
                                          latency_ms, ok, provider, capability, batch)
                   VALUES ($1, 'bt_price', $2, 1000000, 100000, 1, true, 'anthropic', 'llm', $3)
                   RETURNING cost_usd""", client, model, batch))
        await c.execute("UPDATE ai_prices SET batch_discount_pct = 25 WHERE model = $1", model)
        # A price change re-costs through pricing.py in the app; here, touch the row's batch
        # flag to fire the trigger and read the cost at the new discount.
        out.append(await c.fetchval(
            """UPDATE llm_usage SET batch = true WHERE client_id = $1 AND model = $2 AND batch
               RETURNING cost_usd""", client, model))
        await c.execute("DELETE FROM llm_usage WHERE client_id = $1 AND model = $2", client, model)
        await c.execute("DELETE FROM ai_prices WHERE model = $1", model)
        return out
    live, batch, quarter_off = sql(run)
    assert float(live) == pytest.approx(3 + 1.5)          # 1M in x $3 + 100k out x $15
    assert float(batch) == pytest.approx(4.5 * 0.5)
    assert float(quarter_off) == pytest.approx(4.5 * 0.75)

