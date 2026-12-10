"""One metered request at a time per anonymous address (2026-12-10).

WHY. Every limit an anonymous visitor meets is asked BEFORE the work and counted from rows
written AFTER it: the spend caps read `llm_usage`, the speech limits read `tts_requests`, and
both rows exist only once the provider has answered. Ten `/tts` calls of 1,000 characters
sent at the same instant against a limit of 1,000 a day therefore all read 0 and all passed.
No statement can close that window: what a request costs is not known until it is done.

WHAT. A lock per `anon_key`, in this process. A request takes its address's lock before its
first check and gives it back when its rows are in the table, so the next request of that
address reads what this one spent. A second request from the same address WAITS; it is not
refused (the public page may send two side by side). Different addresses never wait for each
other: a limit for ONE address now holds exactly, while the all-visitors dollar cap
(`max_usd_total_per_day`) can still be crossed by one request per address that was in flight.

WHO. Only an anonymous visitor we can tell apart (`Principal.anon_key`). An account, a
workspace, the operator and an integration never take a lock, and a visitor with no key is
refused by `limits` (503) before anything is spent.

WHERE. Every anonymous door that pays a provider: `POST /tts`, `/transcribe`, `/analyze`,
`/sentiment` and `/recordings`, each as `async with anon_gate.turn(principal):` around the
whole handler (the upload length check runs inside it). `/recordings?stream=1` does its work
while the response is read, after the handler has returned, so there the stream keeps the turn
(`keep`) and stops its work before it gives the turn back. Not the audio converter: it pays
no provider, and its daily file count is one atomic statement (`limits.reserve`). Not the
routes behind `limits.require_feature` (score, tone, summarise): only an account or a
workspace reaches them.

THE RELEASE. `leave` first waits for the usage rows scheduled so far (`llm.usage_settled`:
`llm._record` writes them in a task of its own, so "the handler returned" is not yet "the row
is in the table"), then unlocks. It runs in a `finally` on every path. A request cancelled
while that wait is running hands the wait and the unlock to a task of its own; a stream that
is never read gives its turn back when the response object is dropped. The locks are counted:
an address nobody holds or waits for has no entry here.

ONE PROCESS. The api runs a single uvicorn worker (backend/Dockerfile). With more than one,
this would have to become a lock in Postgres (an advisory lock on the address).
"""
from __future__ import annotations

import asyncio
import contextlib
import itertools
import logging
import weakref

log = logging.getLogger("cq")

# How long `leave` waits for the usage rows before it unlocks anyway: a database that cannot
# take an INSERT for this long must not also stop every later request of the address.
SETTLE_TIMEOUT_S = 5.0


class _Entry:
    """One address: its lock, and how many requests hold it or wait for it."""
    __slots__ = ("lock", "users")

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.users = 0


class Turn:
    """One request's turn at its address's lock. Given back exactly once."""
    __slots__ = ("key", "_entry", "_loop", "_open", "_kept", "__weakref__")

    def __init__(self, key: str, entry: _Entry) -> None:
        self.key = key
        self._entry = entry
        self._loop = asyncio.get_running_loop()
        self._open = True
        self._kept = False             # a streamed response has taken it over (`keep`)


_entries: dict[str, _Entry] = {}
_late: set[asyncio.Task] = set()       # strong refs to the "finish the wait, then unlock" tasks


def key_of(principal) -> str | None:
    """The address whose lock this caller takes; None for everyone who takes none."""
    if getattr(principal, "kind", None) != "anonymous":
        return None
    return getattr(principal, "anon_key", None) or None


def busy() -> dict[str, int]:
    """`{address: requests holding or waiting}` right now. Empty when nothing is in flight;
    what the tests read to prove a turn was given back."""
    return {key: entry.users for key, entry in _entries.items()}


def _forget(key: str, entry: _Entry) -> None:
    entry.users -= 1
    if entry.users <= 0 and _entries.get(key) is entry:
        del _entries[key]


def _unlock(turn: Turn) -> None:
    """Give the lock back and drop the address's entry when nobody else wants it. Called
    exactly once per turn (`_open` is cleared by whoever gets here first)."""
    entry = turn._entry
    if entry.lock.locked():
        entry.lock.release()
    _forget(turn.key, entry)


async def enter(principal) -> Turn | None:
    """Wait for this address's turn. None (at once, nothing taken) for a caller that is not
    an anonymous visitor with an address."""
    key = key_of(principal)
    if key is None:
        return None
    entry = _entries.get(key)
    if entry is None:
        entry = _entries[key] = _Entry()
    entry.users += 1
    try:
        await entry.lock.acquire()
    except BaseException:
        _forget(key, entry)            # cancelled while waiting: it never held the lock
        raise
    return Turn(key, entry)


async def _settled() -> None:
    from . import llm                  # late: llm is heavy and this module is imported by routers
    await llm.usage_settled(SETTLE_TIMEOUT_S)


async def _settle_then_unlock(turn: Turn) -> None:
    try:
        await _settled()
    except Exception:  # noqa: BLE001 - the unlock below is what matters
        log.exception("anonymous gate: waiting for usage rows failed")
    finally:
        _unlock(turn)


def _unlock_later(turn: Turn) -> None:
    """Finish the wait for the usage rows and unlock in a task of its own: for a request
    that was cancelled while it was waiting, and for a stream that was never read."""
    try:
        task = asyncio.get_running_loop().create_task(_settle_then_unlock(turn))
    except RuntimeError:               # no loop to wait in: unlock now
        _unlock(turn)
        return
    _late.add(task)
    task.add_done_callback(_late.discard)


async def _give_back(turn: Turn) -> None:
    if not turn._open:
        return
    turn._open = False
    try:
        # Shielded: a cancelled request must not cancel the wait itself, only stop waiting
        # for it here.
        await asyncio.shield(_settled())
    except asyncio.CancelledError:
        _unlock_later(turn)
        raise
    except Exception:  # noqa: BLE001 - never keep an address locked over a failed wait
        log.exception("anonymous gate: waiting for usage rows failed")
        _unlock(turn)
    else:
        _unlock(turn)


async def leave(turn: Turn | None) -> None:
    """Give the turn back once this request's usage rows are in the table. A no-op for None
    (a caller that took no lock), for a turn already given back, and for one a streamed
    response has taken over."""
    if turn is None or turn._kept:
        return
    await _give_back(turn)


@contextlib.asynccontextmanager
async def turn(principal):
    """`async with anon_gate.turn(principal):` around a handler that spends. Yields the Turn
    (None for a caller that takes no lock) so a streamed response can `keep` it."""
    mine = await enter(principal)
    try:
        yield mine
    finally:
        await leave(mine)


# Turns a stream holds, by a number of their own (not `id()`: an id is reused once its
# object is gone, and a late finalizer must never find another request's turn under it).
_kept: dict[int, Turn] = {}
_tokens = itertools.count(1)


def _dropped(token: int, loop: asyncio.AbstractEventLoop) -> None:
    """The stream object was collected. A stream that ran has already given its turn back
    (then nothing is found here); one that was never started has not. Garbage collection can
    run in any thread, so the unlock is posted to the loop the turn belongs to."""
    def _now() -> None:
        mine = _kept.pop(token, None)
        if mine is not None and mine._open:
            mine._open = False
            _unlock_later(mine)
    with contextlib.suppress(RuntimeError):    # the loop is closed: nothing left to unlock
        loop.call_soon_threadsafe(_now)


def keep(mine: Turn | None, frames):
    """Hand a turn to a streamed response whose work happens while it is read, after the
    handler has returned. The stream gives the turn back when it ends, is closed or is
    cancelled; a stream that is never started gives it back when it is dropped. Returns the
    stream to send (`frames` itself when there is no turn)."""
    if mine is None:
        return frames
    mine._kept = True
    token = next(_tokens)
    _kept[token] = mine

    async def held():
        try:
            async for frame in frames:
                yield frame
        finally:
            _kept.pop(token, None)
            try:
                # Stop the work BEFORE the next request of the address is let in. A stream
                # closed while it waits at a `yield` leaves the inner one suspended, its work
                # still running, until the garbage collector gets to it; closing it here is
                # what cancels that work (recordings._stream). A no-op for a stream that ended.
                close = getattr(frames, "aclose", None)
                if close is not None:
                    await close()
            finally:
                await _give_back(mine)

    stream = held()
    weakref.finalize(stream, _dropped, token, mine._loop).atexit = False
    return stream
