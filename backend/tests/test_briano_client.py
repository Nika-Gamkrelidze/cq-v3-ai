"""The Briano transport (services/briano.py), against a fake REST server and a fake WebSocket.

No network, no database. Each test is one property of Briano's API that is easy to get wrong:
errors inside HTTP 200, the token in the WebSocket query string, one clock for the whole
exchange, and recovering an answer the socket did not deliver.
"""
import asyncio
import contextlib
import json

import httpx
import pytest

from app.services import briano

TOKEN = "tok_SECRET_9f8e7d6c5b4a3"
CFG = briano.BrianoConfig(base_url="https://api.briano.test", ws_base_url="wss://ws.briano.test",
                          token=TOKEN, provider="cq-provider")


def _run(coro):
    return asyncio.run(coro)


def _client(handler=None, ws=None) -> briano.BrianoClient:
    transport = httpx.MockTransport(handler) if handler else None
    return briano.BrianoClient(CFG, transport=transport, ws_connect=ws)


class _FakeSocket:
    def __init__(self, frames, delay: float = 0.0):
        self.frames = list(frames)
        self.delay = delay

    async def recv(self):
        if self.delay:
            await asyncio.sleep(self.delay)
        if not self.frames:
            raise ConnectionError("socket closed")
        frame = self.frames.pop(0)
        return frame if isinstance(frame, (str, bytes)) else json.dumps(frame)


def _ws(*sockets, urls: list | None = None):
    """A ws_connect that hands out the given sockets (or raises the given exceptions) in order."""
    queue = list(sockets)

    @contextlib.asynccontextmanager
    async def _connect(url, open_timeout):
        if urls is not None:
            urls.append(url)
        item = queue.pop(0)
        if isinstance(item, BaseException):
            raise item
        yield item

    return _connect


ANSWER_FRAME = {"message": {"id": "chat_message", "role": "assistant", "thread_id": "t1",
                            "content": ["Hello!", "How can I help you?"], "tool_calls": [],
                            "status": "completed"}, "status": "completed"}


# --------------------------------------------------------------------------- #
# REST
# --------------------------------------------------------------------------- #
def test_create_thread_sends_the_bearer_token_and_provider_and_returns_the_id():
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"data": {"id": "briano_abc"}})

    thread = _run(_client(handler).create_thread("en", timeout=5))
    assert thread == "briano_abc"
    assert seen["url"] == "https://api.briano.test/en/threads"
    assert seen["auth"] == f"Bearer {TOKEN}"
    assert seen["body"] == {"provider": "cq-provider"}


def test_an_error_inside_http_200_is_a_failure():
    def handler(request):
        return httpx.Response(200, json={"errors": "processing error"})

    with pytest.raises(briano.BrianoError) as exc:
        _run(_client(handler).send_message("en", "t1", "hi", timeout=5))
    assert exc.value.code == briano.FAILED


def test_an_unknown_or_expired_thread_has_its_own_code():
    def handler(request):
        return httpx.Response(400, json={"detail": "thread do not have provider"})

    with pytest.raises(briano.BrianoError) as exc:
        _run(_client(handler).send_message("en", "t1", "hi", timeout=5))
    assert exc.value.code == briano.THREAD_GONE


@pytest.mark.parametrize("status,code", [
    (401, briano.UNAUTHORIZED), (404, briano.BAD_LOCALE), (422, briano.BAD_REQUEST),
    (429, briano.RATE_LIMITED), (503, briano.FAILED)])
def test_http_statuses_map_to_stable_codes(status, code):
    def handler(request):
        return httpx.Response(status, json={"detail": "nope"})

    with pytest.raises(briano.BrianoError) as exc:
        _run(_client(handler).create_thread("en", timeout=5))
    assert exc.value.code == code


def test_an_error_that_echoes_the_token_does_not_carry_it():
    def handler(request):
        return httpx.Response(401, json={"detail": f"incorrect token {TOKEN} or provider"})

    with pytest.raises(briano.BrianoError) as exc:
        _run(_client(handler).create_thread("en", timeout=5))
    assert TOKEN not in str(exc.value)


def test_a_network_failure_is_a_network_code():
    def handler(request):
        raise httpx.ConnectError(f"cannot connect to https://api.briano.test?token={TOKEN}")

    with pytest.raises(briano.BrianoError) as exc:
        _run(_client(handler).create_thread("en", timeout=5))
    assert exc.value.code == briano.NETWORK
    assert TOKEN not in str(exc.value)


# --------------------------------------------------------------------------- #
# WebSocket
# --------------------------------------------------------------------------- #
def test_the_socket_answer_joins_content_in_order_and_skips_other_frames():
    urls: list = []
    ws = _ws(_FakeSocket(["not json", {"status": "in_progress"}, ANSWER_FRAME]), urls=urls)
    answer = _run(_client(ws=ws).receive_answer("ka", "t 1", timeout=5))
    assert answer.text == "Hello!\nHow can I help you?"
    assert answer.via == "ws"
    # The token travels in the query string (no "Bearer"), and the thread id is quoted.
    assert urls == [f"wss://ws.briano.test/ka/threads/ws/t%201?token={TOKEN}"]


@pytest.mark.parametrize("status,code", [("expired", briano.EXPIRED), ("failed", briano.FAILED)])
def test_briano_s_own_wait_running_out_or_failing(status, code):
    ws = _ws(_FakeSocket([{"errors": "connect to ai failed", "status": status}]))
    with pytest.raises(briano.BrianoError) as exc:
        _run(_client(ws=ws).receive_answer("en", "t1", timeout=5))
    assert exc.value.code == code


def test_a_refused_handshake_never_shows_the_url_with_the_token():
    url = f"wss://ws.briano.test/en/threads/ws/t1?token={TOKEN}"
    ws = _ws(RuntimeError(f"server rejected WebSocket connection to {url}: HTTP 403"))
    with pytest.raises(briano.BrianoError) as exc:
        _run(_client(ws=ws).receive_answer("en", "t1", timeout=5))
    assert exc.value.code == briano.WS_REJECTED
    assert TOKEN not in str(exc.value)


def test_a_slow_rest_call_is_bounded_in_total_not_per_phase():
    import time

    async def handler(request):
        await asyncio.sleep(3)
        return httpx.Response(200, json={"data": {"id": "late"}})

    t = time.monotonic()
    with pytest.raises(briano.BrianoError) as exc:
        _run(_client(handler).create_thread("en", timeout=0.4))
    assert exc.value.code == briano.TIMEOUT
    assert time.monotonic() - t < 1.5


def test_no_message_is_posted_with_no_time_left():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={})

    with pytest.raises(briano.BrianoError) as exc:
        _run(_client(handler).send_message("en", "t1", "hi", timeout=0))
    assert exc.value.code == briano.TIMEOUT and calls == []


def test_an_answer_in_hand_survives_a_slow_close():
    """The time limit covers the close handshake too, but an answer already received is kept."""
    @contextlib.asynccontextmanager
    async def _connect(url, open_timeout):
        try:
            yield _FakeSocket([ANSWER_FRAME])
        finally:
            await asyncio.sleep(5)            # a close that never completes in time

    answer = _run(_client(ws=_connect).receive_answer("en", "t1", timeout=0.5))
    assert answer.text.startswith("Hello!")


def test_our_deadline_ends_the_wait():
    ws = _ws(_FakeSocket([ANSWER_FRAME], delay=5))
    with pytest.raises(briano.BrianoError) as exc:
        _run(_client(ws=ws).receive_answer("en", "t1", timeout=0.6))
    assert exc.value.code == briano.TIMEOUT


# --------------------------------------------------------------------------- #
# One exchange
# --------------------------------------------------------------------------- #
def _rest(history: list | None = None, posts: list | None = None):
    def handler(request: httpx.Request):
        if request.method == "POST":
            if posts is not None:
                posts.append(json.loads(request.content))
            return httpx.Response(200, json={"message": {"role": "user", "status": "completed"}})
        return httpx.Response(200, json={"messages": history or []})
    return handler


def test_ask_posts_then_reads_the_socket():
    import time
    posts: list = []
    client = _client(_rest(posts=posts), _ws(_FakeSocket([ANSWER_FRAME])))
    answer = _run(client.ask("en", "t1", "hello", deadline=time.monotonic() + 5))
    assert posts == [{"text": "hello", "thread_id": "t1"}]
    assert answer.text.startswith("Hello!")


def test_an_answer_the_socket_missed_is_read_back_from_the_history():
    import time
    history = [
        {"role": "user", "content": ["older"]},
        {"role": "assistant", "content": ["older answer"], "status": "completed"},
        {"role": "user", "content": ["what does my policy cover?"]},
        {"role": "assistant", "content": ["Your policy covers X."], "status": "completed"},
    ]
    client = _client(_rest(history), _ws(_FakeSocket([])))     # closes with no frame
    answer = _run(client.ask("en", "t1", "what does my policy cover?",
                             deadline=time.monotonic() + 5))
    assert answer.text == "Your policy covers X."
    assert answer.via == "history"


def test_a_history_answer_to_a_different_question_is_never_used():
    import time
    history = [
        {"role": "user", "content": ["someone else's question"]},
        {"role": "assistant", "content": ["an answer to it"], "status": "completed"},
    ]
    client = _client(_rest(history), _ws(_FakeSocket([])))
    with pytest.raises(briano.BrianoError) as exc:
        _run(client.ask("en", "t1", "my question", deadline=time.monotonic() + 5))
    assert exc.value.code == briano.NO_ANSWER


def _real_server(handler):
    """A real websockets server on 127.0.0.1 — so the production `ws_connect` (the library call,
    its keyword arguments, its close handling) is exercised, not only the fake."""
    server_mod = pytest.importorskip("websockets.asyncio.server")
    return server_mod.serve(handler, "127.0.0.1", 0)


def test_the_real_websocket_client_reads_one_answer_and_sends_the_token_in_the_query():
    seen = {}

    async def handler(conn):
        seen["path"] = conn.request.path
        await conn.send(json.dumps(ANSWER_FRAME))
        await conn.close()

    async def _run():
        async with _real_server(handler) as server:
            port = server.sockets[0].getsockname()[1]
            cfg = briano.BrianoConfig(base_url="http://127.0.0.1:1",
                                      ws_base_url=f"ws://127.0.0.1:{port}", token=TOKEN)
            return await briano.BrianoClient(cfg).receive_answer("en", "t1", timeout=5)

    answer = _run_real(_run)
    assert answer.text == "Hello!\nHow can I help you?"
    assert seen["path"] == f"/en/threads/ws/t1?token={TOKEN}"


def test_the_real_websocket_closing_without_an_answer_is_no_answer():
    async def handler(conn):
        await conn.close()

    async def _run():
        async with _real_server(handler) as server:
            port = server.sockets[0].getsockname()[1]
            cfg = briano.BrianoConfig(base_url="http://127.0.0.1:1",
                                      ws_base_url=f"ws://127.0.0.1:{port}", token=TOKEN)
            return await briano.BrianoClient(cfg).receive_answer("en", "t1", timeout=5)

    with pytest.raises(briano.BrianoError) as exc:
        _run_real(_run)
    assert exc.value.code == briano.NO_ANSWER


def test_a_real_handshake_refusal_is_ws_rejected_without_the_token():
    pytest.importorskip("websockets")
    from websockets.datastructures import Headers
    from websockets.http11 import Response

    def refuse(conn, request):
        return Response(403, "Forbidden", Headers(), b"bad token")

    async def _run():
        server_mod = pytest.importorskip("websockets.asyncio.server")
        async with server_mod.serve(lambda c: None, "127.0.0.1", 0,
                                    process_request=refuse) as server:
            port = server.sockets[0].getsockname()[1]
            cfg = briano.BrianoConfig(base_url="http://127.0.0.1:1",
                                      ws_base_url=f"ws://127.0.0.1:{port}", token=TOKEN)
            return await briano.BrianoClient(cfg).receive_answer("en", "t1", timeout=5)

    with pytest.raises(briano.BrianoError) as exc:
        _run_real(_run)
    assert exc.value.code == briano.WS_REJECTED
    assert TOKEN not in str(exc.value)


def _run_real(factory):
    return asyncio.run(factory())


# --------------------------------------------------------------------------- #
# The connection test's socket check
# --------------------------------------------------------------------------- #
def test_the_socket_check_opens_the_thread_s_socket_and_reads_nothing():
    class _Unread:
        async def recv(self):
            raise AssertionError("the check must not wait for an answer: no message was sent")

    urls: list = []
    _run(_client(ws=_ws(_Unread(), urls=urls)).check_socket("ka", "t1", timeout=5))
    assert urls == [f"wss://ws.briano.test/ka/threads/ws/t1?token={TOKEN}"]


def test_a_socket_that_never_opens_fails_the_check_on_time():
    @contextlib.asynccontextmanager
    async def _connect(url, open_timeout):
        await asyncio.sleep(5)
        yield None

    with pytest.raises(briano.BrianoError) as exc:
        _run(_client(ws=_connect).check_socket("en", "t1", timeout=0.4))
    assert exc.value.code == briano.TIMEOUT


@pytest.mark.parametrize("close", ["slow", "broken"])
def test_a_bad_close_after_a_good_handshake_passes_the_check(close):
    @contextlib.asynccontextmanager
    async def _connect(url, open_timeout):
        try:
            yield None
        finally:
            if close == "broken":
                raise ConnectionError("close failed")
            await asyncio.sleep(5)

    _run(_client(ws=_connect).check_socket("en", "t1", timeout=0.4))


def test_the_socket_check_against_a_real_server():
    seen = {}

    async def handler(conn):
        seen["path"] = conn.request.path
        await conn.wait_closed()                  # Briano with no message yet: it just waits

    async def _check():
        async with _real_server(handler) as server:
            port = server.sockets[0].getsockname()[1]
            cfg = briano.BrianoConfig(base_url="http://127.0.0.1:1",
                                      ws_base_url=f"ws://127.0.0.1:{port}", token=TOKEN)
            await briano.BrianoClient(cfg).check_socket("en", "t1", timeout=5)

    _run_real(_check)
    assert seen["path"] == f"/en/threads/ws/t1?token={TOKEN}"


@pytest.mark.parametrize("target", ["refused", "nothing_listening"])
def test_the_socket_check_reports_a_real_failure_without_the_token(target):
    server_mod = pytest.importorskip("websockets.asyncio.server")
    from websockets.datastructures import Headers
    from websockets.http11 import Response

    def refuse(conn, request):
        return Response(404, "Not Found", Headers(), b"no such path")

    async def _check():
        async with server_mod.serve(lambda c: None, "127.0.0.1", 0,
                                    process_request=refuse) as server:
            port = server.sockets[0].getsockname()[1] if target == "refused" else 1
            cfg = briano.BrianoConfig(base_url="http://127.0.0.1:1",
                                      ws_base_url=f"ws://127.0.0.1:{port}", token=TOKEN)
            await briano.BrianoClient(cfg).check_socket("en", "t1", timeout=5)

    with pytest.raises(briano.BrianoError) as exc:
        _run_real(_check)
    assert exc.value.code == briano.WS_REJECTED
    assert TOKEN not in str(exc.value)


def test_redact_covers_every_form_of_the_token():
    text = (f"a {TOKEN} b token=abc&x=1 Bearer xyz "
            f"{briano.quote(TOKEN, safe='')}")
    out = briano.redact(text, TOKEN)
    assert TOKEN not in out and "abc" not in out and "xyz" not in out
