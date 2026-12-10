"""Requests sent together by one anonymous address (2026-12-10).

Four things the anonymous limits got wrong under concurrency or over time, each pinned here:

  * the day counter (`limits.reserve`) read, compared and then wrote, so N requests sent
    together at `used = limit - 1` all passed. It is one statement now;
  * the limits that are read from rows a finished request leaves behind (spend from
    `llm_usage`, speech from `tts_requests`) were all read as 0 by requests sent together.
    `anon_gate` runs one metered request at a time per anonymous address;
  * the day was the process's LOCAL date; it is the UTC date;
  * the 90-day erase of addresses missed the converter's batch rows, and the Users tab's
    spend query could not use its index (tests/test_visitors.py holds the neighbours).

The gate's own rules are tested with no database; the counter with real concurrent calls
against the real database; the doors with real requests sent from two threads.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import gc
import json
import os
import threading
import time
import uuid

import pytest
from fastapi import HTTPException

from app.config import settings
from app.routers import recordings
from app.services import (anon_gate, elevenlabs, limits, llm, media, sentiment,
                          settings_store, visitors, voice)
from app.services.auth import Principal
from app.services.providers import tts_elevenlabs as el
from conftest import sql  # loop-independent SQL; see its module docstring

ADMIN = {"X-Admin-Token": settings.admin_token}
RACHEL = "21m00Tcm4TlvDq8ikWAM"
MARK = f"anongate-{uuid.uuid4().hex[:8]}"
ANON_PIN = {
    "enabled": True, "max_analyses_per_day": 50, "max_audio_mb": 10, "max_audio_minutes": 0,
    "max_tts_per_day": 50, "max_conversions_per_day": 60, "max_tokens_per_day": 0,
    "max_usd_per_day": 0, "max_usd_total_per_day": 0, "max_tts_chars": 0, "max_tts_seconds": 0,
    "max_tts_chars_per_day": 0, "max_tts_minutes_per_day": 0,
    "features": {"analyze": True, "tts": True, "kb": False},
}


def _visitor(addr: str | None) -> Principal:
    return Principal(kind="anonymous", via="none", anon_key=addr)


def _addr() -> str:
    return visitors.norm_ip(f"2001:db8:{(uuid.uuid4().int & 0xEFFF) | 0x1000:x}::7")


# ---------------------------------------------------------------------------
# The gate itself (no database)
# ---------------------------------------------------------------------------
class _Work:
    """What the 'handlers' of these tests do: count how many run at once."""

    def __init__(self) -> None:
        self.active = 0
        self.most = 0
        self.order: list[str] = []

    async def run(self, who, name: str, seconds: float = 0.05) -> None:
        async with anon_gate.turn(who):
            self.active += 1
            self.most = max(self.most, self.active)
            self.order.append(name)
            try:
                await asyncio.sleep(seconds)
            finally:
                self.active -= 1


def test_only_an_anonymous_visitor_with_an_address_takes_a_lock():
    assert anon_gate.key_of(_visitor("203.0.113.7")) == "203.0.113.7"
    for who in (_visitor(None), _visitor(""),
                Principal(kind="user", via="token", user_id=str(uuid.uuid4())),
                Principal(kind="tenant", via="api_key", client_id=str(uuid.uuid4())),
                Principal(kind="superadmin", via="admin_token"),
                Principal(kind="integration", via="integration"), None):
        assert anon_gate.key_of(who) is None

    async def go():
        seen = []
        for who in (Principal(kind="user", via="token", user_id=str(uuid.uuid4())),
                    Principal(kind="superadmin", via="admin_token"), _visitor(None)):
            async with anon_gate.turn(who) as mine:
                seen.append((mine, dict(anon_gate.busy())))
        return seen
    assert asyncio.run(go()) == [(None, {})] * 3


def test_requests_of_one_address_run_one_after_the_other_in_the_order_they_came():
    ip = _addr()

    async def go():
        work = _Work()
        tasks = [asyncio.create_task(work.run(_visitor(ip), str(n))) for n in range(5)]
        await asyncio.sleep(0.01)
        waiting = dict(anon_gate.busy())
        await asyncio.gather(*tasks)
        return work, waiting
    work, waiting = asyncio.run(go())
    assert work.most == 1
    assert work.order == ["0", "1", "2", "3", "4"]
    assert waiting == {ip: 5}                       # one holds it, four wait: nobody is refused
    assert anon_gate.busy() == {}                   # and nothing is left behind


def test_different_addresses_do_not_wait_for_each_other():
    async def go():
        work = _Work()
        await asyncio.gather(*(work.run(_visitor(_addr()), str(n)) for n in range(4)))
        return work
    assert asyncio.run(go()).most == 4
    assert anon_gate.busy() == {}


def test_a_handler_that_raises_gives_the_turn_back():
    ip = _addr()

    async def go():
        with pytest.raises(HTTPException):
            async with anon_gate.turn(_visitor(ip)):
                raise HTTPException(status_code=502, detail="the provider failed")
        after_error = dict(anon_gate.busy())
        async with anon_gate.turn(_visitor(ip)):    # the address is not locked out
            held = dict(anon_gate.busy())
        return after_error, held
    after_error, held = asyncio.run(go())
    assert after_error == {} and held == {ip: 1}
    assert anon_gate.busy() == {}


def test_a_request_that_stops_waiting_leaves_no_trace_and_the_next_one_gets_in():
    ip = _addr()

    async def go():
        work = _Work()
        first = asyncio.create_task(work.run(_visitor(ip), "first", 0.1))
        await asyncio.sleep(0.01)
        gone = asyncio.create_task(work.run(_visitor(ip), "gone"))
        third = asyncio.create_task(work.run(_visitor(ip), "third"))
        await asyncio.sleep(0.01)
        gone.cancel()                               # the client went away while waiting
        with pytest.raises(asyncio.CancelledError):
            await gone
        counted = dict(anon_gate.busy())
        await asyncio.gather(first, third)
        return work, counted
    work, counted = asyncio.run(go())
    assert counted == {ip: 2}
    assert work.order == ["first", "third"] and work.most == 1
    assert anon_gate.busy() == {}


def test_a_request_cancelled_in_the_middle_gives_the_turn_back():
    ip = _addr()

    async def go():
        work = _Work()
        first = asyncio.create_task(work.run(_visitor(ip), "first", 30))
        await asyncio.sleep(0.01)
        second = asyncio.create_task(work.run(_visitor(ip), "second"))
        await asyncio.sleep(0.01)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        await asyncio.wait_for(second, 2)
        return work
    assert asyncio.run(go()).order == ["first", "second"]
    assert anon_gate.busy() == {}


def _pending_usage_row() -> tuple[asyncio.Event, asyncio.Task]:
    """A usage row that is scheduled but not in the table yet, as `llm._record` leaves one."""
    written = asyncio.Event()
    task = asyncio.create_task(written.wait())
    llm._usage_tasks.add(task)
    task.add_done_callback(llm._usage_tasks.discard)
    return written, task


def test_the_turn_is_given_back_only_when_the_usage_rows_are_written():
    ip = _addr()

    async def run():
        seen: list[str] = []
        box: dict = {}

        async def first():
            async with anon_gate.turn(_visitor(ip)):
                seen.append("first spent")
                box["written"], _ = _pending_usage_row()    # scheduled; not in the table yet

        async def second():
            async with anon_gate.turn(_visitor(ip)):
                seen.append("second reads the spend")

        one = asyncio.create_task(first())
        await asyncio.sleep(0.01)
        two = asyncio.create_task(second())
        await asyncio.sleep(0.1)
        before = list(seen)                         # first's handler is done; its row is not
        held = dict(anon_gate.busy())
        box["written"].set()                        # the row lands
        await asyncio.wait_for(asyncio.gather(one, two), 2)
        return before, held, seen
    before, held, seen = asyncio.run(run())
    assert before == ["first spent"] and held == {ip: 2}
    assert seen == ["first spent", "second reads the spend"]
    assert anon_gate.busy() == {}


def test_a_request_cancelled_while_its_rows_are_written_still_keeps_the_next_one_waiting():
    ip = _addr()

    async def run():
        seen: list[str] = []
        box: dict = {}

        async def first():
            async with anon_gate.turn(_visitor(ip)):
                box["written"], _ = _pending_usage_row()

        async def second():
            async with anon_gate.turn(_visitor(ip)):
                seen.append("second")

        one = asyncio.create_task(first())
        await asyncio.sleep(0.01)
        two = asyncio.create_task(second())
        await asyncio.sleep(0.05)
        one.cancel()                                # cancelled inside the wait for its row
        with pytest.raises(asyncio.CancelledError):
            await one
        await asyncio.sleep(0.05)
        before = (list(seen), dict(anon_gate.busy()))
        box["written"].set()
        await asyncio.wait_for(two, 2)
        await asyncio.sleep(0)
        return before, seen
    before, seen = asyncio.run(run())
    assert before == ([], {ip: 2})                  # still locked: the row was not written
    assert seen == ["second"]
    assert anon_gate.busy() == {}


def test_a_usage_row_that_never_lands_does_not_lock_the_address_for_good(monkeypatch):
    ip = _addr()
    monkeypatch.setattr(anon_gate, "SETTLE_TIMEOUT_S", 0.05)

    async def run():
        async with anon_gate.turn(_visitor(ip)):
            _written, task = _pending_usage_row()
        left = dict(anon_gate.busy())
        task.cancel()
        return left
    assert asyncio.run(run()) == {}


# ---- a streamed response keeps the turn -------------------------------------
async def _frames(log: list[str], n: int = 3):
    try:
        for i in range(n):
            await asyncio.sleep(0.01)
            yield f"frame {i}"
    finally:
        log.append("stream closed")


def test_a_caller_with_no_turn_gets_its_own_stream_back():
    async def go():
        frames = _frames([])
        same = anon_gate.keep(None, frames)
        await frames.aclose()
        return same is frames
    assert asyncio.run(go()) is True


def test_a_stream_keeps_the_turn_until_it_has_been_read():
    ip = _addr()

    async def go():
        log: list[str] = []
        async with anon_gate.turn(_visitor(ip)) as mine:
            stream = anon_gate.keep(mine, _frames(log))
        after_handler = dict(anon_gate.busy())      # the handler returned; the work has not run
        waiter = asyncio.create_task(_Work().run(_visitor(ip), "next"))
        got = [frame async for frame in stream]
        await asyncio.wait_for(waiter, 2)
        return after_handler, got, log
    after_handler, got, log = asyncio.run(go())
    assert after_handler == {ip: 1}
    assert got == ["frame 0", "frame 1", "frame 2"] and log == ["stream closed"]
    assert anon_gate.busy() == {} and anon_gate._kept == {}


def test_a_stream_closed_half_way_gives_the_turn_back():
    ip = _addr()

    async def go():
        log: list[str] = []
        async with anon_gate.turn(_visitor(ip)) as mine:
            stream = anon_gate.keep(mine, _frames(log, 50))
        first = await stream.__anext__()
        held = dict(anon_gate.busy())
        await stream.aclose()                       # the client went away
        return first, held, log
    first, held, log = asyncio.run(go())
    assert first == "frame 0" and held == {ip: 1} and log == ["stream closed"]
    assert anon_gate.busy() == {} and anon_gate._kept == {}


def test_a_closed_stream_stops_its_work_before_the_next_request_is_let_in():
    ip = _addr()

    async def go():
        log: list[str] = []
        async with anon_gate.turn(_visitor(ip)) as mine:
            stream = anon_gate.keep(mine, _frames(log, 50))

        async def next_request():
            async with anon_gate.turn(_visitor(ip)):
                log.append("next request let in")
        waiter = asyncio.create_task(next_request())
        await stream.__anext__()
        await stream.aclose()                       # closed while it waits at a yield
        await asyncio.wait_for(waiter, 2)
        return log
    assert asyncio.run(go()) == ["stream closed", "next request let in"]
    assert anon_gate.busy() == {} and anon_gate._kept == {}


def test_a_stream_cancelled_while_it_is_read_gives_the_turn_back():
    ip = _addr()

    async def go():
        log: list[str] = []
        async with anon_gate.turn(_visitor(ip)) as mine:
            stream = anon_gate.keep(mine, _frames(log, 500))

        async def read():
            async for _frame in stream:
                pass
        reader = asyncio.create_task(read())
        await asyncio.sleep(0.03)
        reader.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reader
        await asyncio.sleep(0.01)
        return log
    assert asyncio.run(go()) == ["stream closed"]
    assert anon_gate.busy() == {} and anon_gate._kept == {}


def test_a_stream_that_is_never_read_gives_the_turn_back_when_it_is_dropped():
    ip = _addr()

    async def go():
        async with anon_gate.turn(_visitor(ip)) as mine:
            stream = anon_gate.keep(mine, _frames([]))
        held = dict(anon_gate.busy())
        del stream, mine                            # the response was never sent
        gc.collect()
        for _ in range(5):
            await asyncio.sleep(0.01)
        return held
    assert asyncio.run(go()) == {ip: 1}
    assert anon_gate.busy() == {} and anon_gate._kept == {}


# ---------------------------------------------------------------------------
# With the database
# ---------------------------------------------------------------------------
def _with_db(coro_factory):
    """Run `coro_factory()` with an asyncpg pool bound to THIS loop, restoring the app's pool
    afterwards (it lives in the TestClient portal thread and cannot be awaited here)."""
    from app import db

    async def _run():
        prev = db._pool
        await db.connect()
        try:
            return await coro_factory()
        finally:
            await db.disconnect()
            db._pool = prev
    return asyncio.run(_run())


@pytest.fixture
def anon_cfg(api):
    """Pin `app_settings.anonymous`; hand back a setter; restore what was there."""
    key = settings_store.ANON_KEY
    prev = sql(lambda c: c.fetchval("SELECT value FROM app_settings WHERE key = $1", key))

    def _set(**patch) -> dict:
        cfg = {**ANON_PIN, **patch}
        sql(lambda c: c.execute(
            "INSERT INTO app_settings (key, value, updated_at) VALUES ($1, $2::jsonb, now()) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
            key, json.dumps(cfg)))
        return cfg

    _set()
    yield _set
    if prev is None:
        sql(lambda c: c.execute("DELETE FROM app_settings WHERE key = $1", key))
    else:
        sql(lambda c: c.execute("UPDATE app_settings SET value = $2::jsonb WHERE key = $1",
                                key, prev))


@pytest.fixture
def mint(api):
    """Addresses of this test's own (documentation range), and their rows removed afterwards."""
    made: list[str] = []

    def _mint() -> str:
        made.append(_addr())
        return made[-1]
    yield _mint

    async def _cleanup(conn):
        await conn.execute("DELETE FROM tts_requests WHERE client_ip = ANY($1::text[]) "
                           "OR text LIKE $2", made, f"{MARK}%")
        await conn.execute("DELETE FROM audio_jobs WHERE anon_key = ANY($1::text[]) "
                           "OR client_ip = ANY($1::text[])", made)
        await conn.execute("DELETE FROM anon_usage WHERE anon_key = ANY($1::text[])", made)
        await conn.execute("DELETE FROM anon_ip_rules WHERE ip = ANY($1::text[])", made)
        await conn.execute("DELETE FROM llm_usage WHERE client_ip = ANY($1::text[])", made)
    sql(_cleanup)


def _counted(addr: str, col: str = "analyses") -> int:
    return sql(lambda c: c.fetchval(
        f"SELECT COALESCE(SUM({col}), 0) FROM anon_usage WHERE anon_key = $1", addr)) or 0


def _reserve_together(addr: str, kind: str, n: int) -> list:
    async def go():
        who = _visitor(addr)
        return await asyncio.gather(*(limits.reserve(who, kind) for _ in range(n)),
                                    return_exceptions=True)
    return _with_db(go)


@pytest.mark.parametrize("kind,col,key", [
    ("analyses", "analyses", "max_analyses_per_day"),
    ("tts", "tts", "max_tts_per_day"),
    ("conversions", "conversions", "max_conversions_per_day"),
])
def test_requests_sent_together_cannot_pass_the_day_counter(anon_cfg, mint, kind, col, key):
    """The statement decides, not a gate: `limits.reserve` is called directly, 20 at once."""
    ip = mint()
    anon_cfg(**{key: 3})
    out = _reserve_together(ip, kind, 20)
    refused = [e for e in out if isinstance(e, HTTPException)]
    assert [e for e in out if e is not None and not isinstance(e, HTTPException)] == []
    assert len([e for e in out if e is None]) == 3 and len(refused) == 17
    assert {e.status_code for e in refused} == {429}
    assert {e.detail for e in refused} == {"Daily anonymous limit reached (3). Sign in to continue."}
    assert _counted(ip, col) == 3                    # a refused request is not counted

    # One short of the limit, then five together: exactly one more passes.
    other = mint()
    assert _reserve_together(other, kind, 2) == [None, None]
    out = _reserve_together(other, kind, 5)
    assert len([e for e in out if e is None]) == 1 and _counted(other, col) == 3


def test_zero_is_no_limit_and_is_still_counted(anon_cfg, mint):
    ip = mint()
    anon_cfg(max_analyses_per_day=0)
    assert _reserve_together(ip, "analyses", 12) == [None] * 12
    assert _counted(ip) == 12


def test_a_negative_limit_refuses_everything_as_it_always_has(anon_cfg, mint):
    ip = mint()
    anon_cfg(max_analyses_per_day=-1)
    out = _reserve_together(ip, "analyses", 3)
    assert all(isinstance(e, HTTPException) and e.status_code == 429 for e in out)
    assert _counted(ip) == 0


def test_an_addresss_own_limit_is_the_one_the_statement_counts_against(api, anon_cfg, mint):
    ip = mint()
    anon_cfg(max_analyses_per_day=1)
    r = api.put(f"/admin/anonymous/ip-rules/{ip}", headers=ADMIN,
                json={"limits": {"max_analyses_per_day": 4}})
    assert r.status_code == 200, r.text
    out = _reserve_together(ip, "analyses", 10)
    assert len([e for e in out if e is None]) == 4 and _counted(ip) == 4


# ---- the day is the UTC day --------------------------------------------------
@pytest.fixture
def far_zones():
    """Run a block in two time zones as far from UTC as there are. At any instant the local
    date of at least one of them differs from the UTC date."""
    prev = os.environ.get("TZ")

    def _in(zone: str):
        os.environ["TZ"] = zone
        time.tzset()
    yield _in
    if prev is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = prev
    time.tzset()


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs time.tzset")
def test_an_anonymous_day_is_the_utc_day_whatever_time_zone_the_server_is_in(
        anon_cfg, mint, far_zones):
    local_differs = []
    for zone in ("Pacific/Kiritimati", "Pacific/Pago_Pago"):        # UTC+14 and UTC-11
        far_zones(zone)
        utc_day = dt.datetime.now(dt.timezone.utc).date()
        local_differs.append(dt.date.today() != utc_day)
        assert limits._today() == utc_day
        ip = mint()
        assert _reserve_together(ip, "analyses", 1) == [None]
        day = sql(lambda c: c.fetchval("SELECT day FROM anon_usage WHERE anon_key = $1", ip))
        assert day == utc_day
        # The door without a till and the banner read the same day's row.
        anon_cfg(max_analyses_per_day=1)
        with pytest.raises(HTTPException) as spent:
            _with_db(lambda: limits.check(_visitor(ip), "analyses"))
        assert spent.value.status_code == 429
        snap = _with_db(lambda: limits.snapshot(_visitor(ip)))
        assert snap["used"]["analyses"] == 1 and snap["remaining"]["analyses"] == 0
        anon_cfg()
    assert any(local_differs)       # the test means something: a local date was another day


# ---------------------------------------------------------------------------
# The doors: real requests sent together from two threads
# ---------------------------------------------------------------------------
def _together(*calls):
    """Run the calls at the same moment, each in a thread of its own; their results in order."""
    gate = threading.Barrier(len(calls))
    out: list = [None] * len(calls)

    def _run(i: int, call) -> None:
        gate.wait(timeout=10)
        try:
            out[i] = call()
        except Exception as exc:  # noqa: BLE001 - the assertion below shows it
            out[i] = exc
    threads = [threading.Thread(target=_run, args=(i, c)) for i, c in enumerate(calls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    return out


def _idle(seconds: float = 2.0) -> dict:
    """The gate's entries once it has had a moment to give the last turn back."""
    deadline = time.monotonic() + seconds
    while anon_gate.busy() and time.monotonic() < deadline:
        time.sleep(0.01)
    return anon_gate.busy()


class _Provider:
    """A provider that takes a moment to answer and counts how many calls it has at once."""

    def __init__(self, delay: float = 0.25) -> None:
        self.delay = delay
        self.active = 0
        self.most = 0
        self.calls = 0
        self.seen_busy: list[dict] = []

    async def answer(self) -> None:
        self.calls += 1
        self.active += 1
        self.most = max(self.most, self.active)
        self.seen_busy.append(dict(anon_gate.busy()))
        try:
            await asyncio.sleep(self.delay)
        finally:
            self.active -= 1


@pytest.fixture
def stt(monkeypatch):
    """Speech-to-text answered by a function that records a usage row of `tokens` tokens,
    the way `voice.transcribe` does: scheduled, not awaited."""
    provider = _Provider()
    provider.tokens = 600
    provider.fail = False

    async def fake(client_id, audio, filename=None, content_type=None, **_kw):
        await provider.answer()
        if provider.fail:
            raise RuntimeError("the provider said no")
        llm.record_usage(feature="transcribe", client_id=None, model="fake-stt",
                         capability="stt", latency_ms=1, ok=True, provider="fake",
                         usage={"input_tokens": provider.tokens, "output_tokens": 0})
        return {"text": "hello", "language_code": "en", "words": []}

    async def configured(*_needs):
        return await settings_store.get_effective()

    async def no_sidecar(*_a, **_kw):
        return None                 # the voice-tone sidecar cannot run here (3 s of waiting)
    monkeypatch.setattr(voice, "transcribe", fake)
    monkeypatch.setattr(recordings, "_settings", configured)
    monkeypatch.setattr(sentiment, "prosody", no_sidecar)
    return provider


def _upload(api, door: str, addr: str | None, headers: dict | None = None):
    h = dict(headers or {})
    if addr:
        h["X-Real-IP"] = addr
    return api.post(door, headers=h,
                    files={"file": ("call.mp3", b"\xff\xfb\x90\x00" * 400, "audio/mpeg")})


@pytest.mark.parametrize("door", ["/transcribe", "/sentiment", "/recordings"])
def test_two_uploads_sent_together_cannot_both_pass_a_token_cap_only_one_fits_under(
        api, anon_cfg, mint, stt, door):
    ip = mint()
    anon_cfg(max_tokens_per_day=500)                # one call spends 600
    a, b = _together(lambda: _upload(api, door, ip), lambda: _upload(api, door, ip))
    assert sorted([a.status_code, b.status_code]) == [200, 429], (a.text, b.text)
    refused = a if a.status_code == 429 else b
    assert refused.json()["detail"] == "Daily anonymous limit reached. Sign in to continue."
    assert stt.calls == 1 and stt.most == 1         # the second never reached the provider
    assert _counted(ip) == 1                        # and did not use up a unit of the day
    assert _idle() == {}


def test_two_uploads_of_one_address_reach_the_provider_one_at_a_time(api, anon_cfg, mint, stt):
    ip = mint()
    anon_cfg()                                      # no cap: both pass, one after the other
    a, b = _together(lambda: _upload(api, "/transcribe", ip),
                     lambda: _upload(api, "/transcribe", ip))
    assert (a.status_code, b.status_code) == (200, 200), (a.text, b.text)
    assert stt.calls == 2 and stt.most == 1
    assert stt.seen_busy[0] == {ip: 2}              # the second WAITED: it was not refused
    assert _idle() == {}


def test_uploads_of_different_addresses_run_side_by_side(api, anon_cfg, mint, stt):
    one, two = mint(), mint()
    anon_cfg(max_tokens_per_day=500)
    a, b = _together(lambda: _upload(api, "/transcribe", one),
                     lambda: _upload(api, "/transcribe", two))
    assert (a.status_code, b.status_code) == (200, 200), (a.text, b.text)
    assert stt.most == 2
    assert _idle() == {}


def test_a_signed_in_caller_never_takes_the_lock(api, anon_cfg, mint, stt):
    ip = mint()
    anon_cfg(max_tokens_per_day=500)
    a, b = _together(lambda: _upload(api, "/transcribe", ip, ADMIN),
                     lambda: _upload(api, "/transcribe", ip, ADMIN))
    assert (a.status_code, b.status_code) == (200, 200), (a.text, b.text)
    assert stt.most == 2 and stt.seen_busy == [{}, {}]


@pytest.mark.parametrize("door", ["/transcribe", "/analyze", "/sentiment", "/recordings"])
def test_a_door_whose_provider_fails_gives_the_turn_back(api, anon_cfg, mint, stt, door):
    ip = mint()
    anon_cfg()
    stt.fail = True
    r = _upload(api, door, ip)
    assert r.status_code == 502, r.text
    assert stt.seen_busy == [{ip: 1}]               # the handler held the turn
    assert _idle() == {}                            # and gave it back when it raised
    stt.fail = False
    assert _upload(api, "/transcribe", ip).status_code == 200      # not locked out
    assert _idle() == {}


def test_a_refused_request_gives_the_turn_back(api, anon_cfg, mint, stt):
    ip = mint()
    anon_cfg(max_analyses_per_day=1)
    assert _upload(api, "/transcribe", ip).status_code == 200
    assert _upload(api, "/transcribe", ip).status_code == 429
    assert _idle() == {}
    anon_cfg(enabled=False)
    assert _upload(api, "/transcribe", ip).status_code == 403
    assert _idle() == {}


def test_a_streamed_upload_keeps_the_turn_until_the_stream_has_been_read(api, anon_cfg, mint, stt):
    ip = mint()
    anon_cfg(max_tokens_per_day=500)
    r = api.post("/recordings?stream=1", headers={"X-Real-IP": ip},
                 files={"file": ("call.mp3", b"\xff\xfb\x90\x00" * 400, "audio/mpeg")})
    assert r.status_code == 200, r.text
    assert "event: done" in r.text
    assert stt.seen_busy == [{ip: 1}]               # the work ran after the handler returned,
    assert _idle() == {}                            # still inside the turn; then it was given back
    # Its 600 tokens are in the table by then: the next request is refused.
    assert _upload(api, "/recordings", ip).status_code == 429
    assert _idle() == {}


# ---- text to speech ----------------------------------------------------------
def _frames_mp3(n: int) -> bytes:
    return (b"\xff\xfb\x90\x00" + b"\x00" * 413) * n


@pytest.fixture
def tts(monkeypatch, tmp_path):
    """ElevenLabs answered by a function that takes a moment: every clip plays for
    `provider.seconds` (5 unless a test says otherwise)."""
    provider = _Provider()
    provider.seconds = 5.0

    async def _request(method, path, action, scope=None, *, timeout, **kw):
        if path == "/models":
            return type("R", (), {"json": lambda self: []})()
        await provider.answer()
        return type("R", (), {"content": _frames_mp3(round(provider.seconds / 0.026122))})()

    async def _effective():
        return {"elevenlabs_api_key": "k", "tts_voice_id": RACHEL,
                "tts_model": "eleven_multilingual_v2"}

    async def _voice_config():
        return {"mode": "all", "voice_ids": []}

    monkeypatch.setattr(elevenlabs, "_request", _request)
    monkeypatch.setattr(settings_store, "get_effective", _effective)
    monkeypatch.setattr(settings_store, "get_voice_config", _voice_config)
    monkeypatch.setattr(media, "MEDIA_ROOT", tmp_path / "media")
    monkeypatch.setattr(el, "_models_cache", {})
    return provider


def _say(api, addr: str, chars: int, headers: dict | None = None):
    text = (f"{MARK} " + "a" * chars)[:chars]
    return api.post("/tts", headers={**(headers or {}), "X-Real-IP": addr},
                    json={"text": text, "language_code": "en"})


def test_two_clips_sent_together_cannot_both_pass_a_daily_limit_only_one_fits_under(
        api, anon_cfg, mint, tts):
    ip = mint()
    anon_cfg(max_tts_chars_per_day=1000)
    a, b = _together(lambda: _say(api, ip, 600), lambda: _say(api, ip, 600))
    assert sorted([a.status_code, b.status_code]) == [200, 429], (a.text[:200], b.text[:200])
    refused = a if a.status_code == 429 else b
    assert refused.json()["code"] == "tts_daily_chars" and refused.json()["left"] == 400
    assert tts.calls == 1 and tts.most == 1
    assert _counted(ip, "tts") == 1                 # the refused text cost no clip of the day
    made = sql(lambda c: c.fetchval(
        "SELECT COALESCE(SUM(text_chars), 0) FROM tts_requests WHERE client_ip = $1", ip))
    assert made == 600
    assert _idle() == {}


def test_ten_clips_sent_together_stay_inside_the_days_characters(api, anon_cfg, mint, tts):
    ip = mint()
    tts.delay = 0.05
    anon_cfg(max_tts_chars_per_day=1000)
    out = _together(*[lambda: _say(api, ip, 300) for _ in range(10)])
    codes = sorted(r.status_code for r in out)
    assert codes == [200] * 3 + [429] * 7, codes    # 3 x 300 fit under 1,000; the fourth does not
    assert tts.calls == 3 and tts.most == 1
    made = sql(lambda c: c.fetchval(
        "SELECT COALESCE(SUM(text_chars), 0) FROM tts_requests WHERE client_ip = $1", ip))
    assert made == 900
    assert _idle() == {}


def test_the_days_minutes_of_audio_hold_for_clips_sent_together(api, anon_cfg, mint, tts):
    ip = mint()
    anon_cfg(max_tts_minutes_per_day=1)
    # A clip of 600 characters is estimated at 36 s before it is made and plays for 40 s once
    # it is: the first fits in the day's 60 s, and the second (40 made + 36 asked) does not.
    # Sent together, both used to read "0 s made today".
    tts.seconds = 40.0
    a, b = _together(lambda: _say(api, ip, 600), lambda: _say(api, ip, 600))
    assert sorted([a.status_code, b.status_code]) == [200, 429], (a.text[:200], b.text[:200])
    refused = a if a.status_code == 429 else b
    assert refused.json()["code"] == "tts_daily_audio"
    assert tts.calls == 1
    assert _idle() == {}


def test_a_signed_in_caller_is_not_held_at_the_speech_door(api, anon_cfg, mint, tts):
    ip = mint()
    anon_cfg(max_tts_chars_per_day=1000)
    a, b = _together(lambda: _say(api, ip, 600, ADMIN), lambda: _say(api, ip, 600, ADMIN))
    assert (a.status_code, b.status_code) == (200, 200), (a.text[:200], b.text[:200])
    assert tts.most == 2 and tts.seen_busy == [{}, {}]


def test_a_speech_provider_that_fails_gives_the_turn_back(api, anon_cfg, mint, tts, monkeypatch):
    ip = mint()
    anon_cfg()

    async def broken(method, path, action, scope=None, *, timeout, **kw):
        if path == "/models":
            return type("R", (), {"json": lambda self: []})()
        raise RuntimeError("the provider said no")
    monkeypatch.setattr(elevenlabs, "_request", broken)
    assert _say(api, ip, 50).status_code == 502
    assert _idle() == {}


# ---------------------------------------------------------------------------
# The erase and the index (the two that are not about concurrency)
# ---------------------------------------------------------------------------
def test_the_converters_batch_rows_lose_their_address_after_90_days(api, mint):
    old_ip, new_ip = mint(), mint()
    tokens = {name: f"{MARK}-{name}" for name in ("old", "new", "account")}
    uid = uuid.uuid4()

    async def seed(conn):
        for name, ip, days in (("old", old_ip, 91), ("new", new_ip, 89)):
            await conn.execute(
                "INSERT INTO convert_batches (token, principal_type, anon_key, format, "
                "file_count, total_bytes, created_at) "
                f"VALUES ($1, 'anonymous', $2, 'wav_8k', 2, 1234, now() - interval '{days} days')",
                tokens[name], ip)
        # A signed-in caller's old batch has no address to erase and is left as it is.
        await conn.execute(
            "INSERT INTO convert_batches (token, principal_type, user_id, format, file_count, "
            "total_bytes, created_at) VALUES ($1, 'user', $2, 'wav_8k', 1, 10, "
            "now() - interval '400 days')", tokens["account"], uid)
    sql(seed)
    try:
        out = _with_db(visitors.purge_ips)
        rows = {r["token"]: r for r in sql(lambda c: c.fetch(
            "SELECT token, anon_key, user_id, file_count, total_bytes FROM convert_batches "
            "WHERE token = ANY($1::text[])", list(tokens.values())))}
    finally:
        sql(lambda c: c.execute("DELETE FROM convert_batches WHERE token = ANY($1::text[])",
                                list(tokens.values())))
    assert out["convert_keys"] >= 1
    assert rows[tokens["old"]]["anon_key"] is None
    assert (rows[tokens["old"]]["file_count"], rows[tokens["old"]]["total_bytes"]) == (2, 1234)
    assert rows[tokens["new"]]["anon_key"] == new_ip            # inside the 90 days: kept
    assert rows[tokens["account"]]["user_id"] == uid
    assert "convert_batches" in visitors.purge_ips.__doc__ or "converter" in visitors.purge_ips.__doc__


def test_the_users_tab_spend_query_can_use_its_index(api):
    """`idx_llm_usage_user_actor` is a PARTIAL index (`WHERE actor LIKE 'user:%'`): the planner
    uses it only for a query that states the predicate. With sequential scans switched off it
    is chosen when the query says so, and cannot be when it does not."""
    actors = [f"user:{uuid.uuid4()}"]
    start = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30)

    async def plans(conn):
        async with conn.transaction():
            await conn.execute("SET LOCAL enable_seqscan = off")
            await conn.execute("SET LOCAL enable_bitmapscan = on")
            stated = await conn.fetch(
                "EXPLAIN SELECT count(*) FROM llm_usage u WHERE u.actor = ANY($1::text[]) "
                "AND u.actor LIKE 'user:%' AND u.created_at >= $2", actors, start)
            bare = await conn.fetch(
                "EXPLAIN SELECT count(*) FROM llm_usage u WHERE u.actor = ANY($1::text[]) "
                "AND u.created_at >= $2", actors, start)
        return ("\n".join(r[0] for r in stated), "\n".join(r[0] for r in bare))
    stated, bare = sql(plans)
    assert "idx_llm_usage_user_actor" in stated, stated
    assert "idx_llm_usage_user_actor" not in bare, bare
    # And the query the Users tab runs is the one that states it.
    import inspect
    assert "u.actor LIKE 'user:%'" in inspect.getsource(visitors.user_spend)


def test_the_users_tab_spend_is_still_only_the_accounts_asked_for(api, mint):
    ip = mint()
    mine, other = uuid.uuid4(), uuid.uuid4()

    async def seed(conn):
        for actor, tokens in ((f"user:{mine}", 40), (f"user:{mine}", 2), (f"user:{other}", 9),
                              ("anonymous", 500)):
            await conn.execute(
                "INSERT INTO llm_usage (feature, model, input_tokens, ok, actor, client_ip) "
                "VALUES ('gate_test', 'm', $1, true, $2, $3)", tokens, actor, ip)
    sql(seed)
    got = _with_db(lambda: visitors.user_spend([mine], 1))
    assert set(got) == {str(mine)}
    assert (got[str(mine)]["calls"], got[str(mine)]["tokens"]) == (2, 42)
    assert _with_db(lambda: visitors.user_spend([], 1)) == {}
