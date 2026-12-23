"""The bot's hand-over to a person (docs/BOT_INTEGRATION_GUIDE.md §2): the event frame on the answer
socket, what CQ makes of it, the late-event route and the call to the chat service."""
import asyncio
import contextlib
import json
import uuid

import httpx
import pytest

from app.services import bot_events, briano, chat, chat_engine
from conftest import chat_route_present
from test_briano_client import ANSWER_FRAME, _client, _FakeSocket, _run, _ws

EVENT = {"event": "handover", "reason": "customer_requested",
         "message": "I'm connecting you with a colleague.", "goal": "Cancel a policy"}


# ---- the frame -------------------------------------------------------------------------------------
def test_the_event_frame_is_read_bounded_and_plain():
    got = briano.parse_handover_event({**EVENT, "reason": "x" * 500, "message": "m" * 5000})
    assert len(got["reason"]) == 200 and len(got["message"]) == 2000
    assert briano.parse_handover_event({"event": "handover"}) == {
        "reason": "bot_handover", "message": "", "goal": "", "summary": ""}
    assert briano.parse_handover_event({"event": "typing"}) is None
    assert briano.parse_handover_event(["handover"]) is None
    assert briano.parse_handover_event({"event": "handover", "reason": 7, "message": {"a": 1}}) == {
        "reason": "bot_handover", "message": "", "goal": "", "summary": ""}


def test_an_event_before_the_answer_travels_with_it():
    sock = _FakeSocket([EVENT, ANSWER_FRAME])
    got = _run(_client(ws=_ws(sock)).receive_answer("en", "t1", timeout=5))
    assert got.text == "Hello!\nHow can I help you?" or "Hello!" in got.text
    assert got.handover and got.handover["goal"] == "Cancel a policy"


def test_an_event_with_no_answer_stands_on_its_own(monkeypatch):
    monkeypatch.setattr(briano, "EVENT_GRACE_S", 0.05)
    sock = _FakeSocket([EVENT], delay=0)
    got = _run(_client(ws=_ws(sock)).receive_answer("en", "t1", timeout=5))
    assert got.text == "" and got.handover["message"].startswith("I'm connecting")


def test_a_socket_without_an_event_is_unchanged():
    got = _run(_client(ws=_ws(_FakeSocket([ANSWER_FRAME]))).receive_answer("en", "t1", timeout=5))
    assert got.handover is None


def test_an_event_right_behind_the_answer_is_not_missed():
    got = _run(_client(ws=_ws(_FakeSocket([ANSWER_FRAME, EVENT]))).receive_answer(
        "en", "t1", timeout=5))
    assert got.text.startswith("Hello!") and got.handover["goal"] == "Cancel a policy"


def test_a_socket_left_open_after_the_answer_costs_only_the_short_look(monkeypatch):
    monkeypatch.setattr(briano, "AFTER_ANSWER_GRACE_S", 0.05)

    class _Open(_FakeSocket):
        async def recv(self):
            if not self.frames:
                await asyncio.sleep(30)
            return await super().recv()

    async def _go():
        return await asyncio.wait_for(
            _client(ws=_ws(_Open([ANSWER_FRAME]))).receive_answer("en", "t1", timeout=20), 2)
    got = _run(_go())
    assert got.text.startswith("Hello!") and got.handover is None


def test_the_answer_and_the_event_may_share_one_frame():
    got = _run(_client(ws=_ws(_FakeSocket([{**ANSWER_FRAME, "event": "handover",
                                            "reason": "asked"}]))).receive_answer(
        "en", "t1", timeout=5))
    assert got.text.startswith("Hello!") and got.handover["reason"] == "asked"
    assert got.handover["message"] == ""


def test_an_error_after_the_event_does_not_lose_it():
    got = _run(_client(ws=_ws(_FakeSocket([EVENT, {"errors": "connect to ai failed",
                                                   "status": "failed"}]))).receive_answer(
        "en", "t1", timeout=5))
    assert got.text == "" and got.handover["message"].startswith("I'm connecting")


def test_a_close_that_times_out_after_event_and_answer_keeps_both():
    @contextlib.asynccontextmanager
    async def _slow_close(url, open_timeout):
        yield _FakeSocket([EVENT, ANSWER_FRAME])
        await asyncio.sleep(5)

    got = _run(_client(ws=_slow_close).receive_answer("en", "t1", timeout=0.2))
    assert got.text.startswith("Hello!") and got.handover["goal"] == "Cancel a policy"


def test_an_event_without_words_waits_longer_for_the_bot_to_write(monkeypatch):
    monkeypatch.setattr(briano, "EVENT_GRACE_S", 0.02)
    monkeypatch.setattr(briano, "EVENT_NO_WORDS_GRACE_S", 2)
    sock = _FakeSocket([{"event": "handover"}, ANSWER_FRAME], delay=0.1)
    got = _run(_client(ws=_ws(sock)).receive_answer("en", "t1", timeout=5))
    assert got.text.startswith("Hello!") and got.handover


# ---- an event over HTTP while the engine is still answering ----------------------------------------
@pytest.fixture
def engine_run(monkeypatch):
    """`run(ask)`: one `chat_engine.answer` whose engine behaves as `ask`; no database."""
    async def _none(*a, **kw):
        return None
    for name in ("get_thread", "save_thread", "mark_engine"):
        monkeypatch.setattr(chat_engine.chat_engine_store, name, _none)
    monkeypatch.setattr(chat_engine.llm, "record_usage", lambda **kw: None)

    def _go(ask):
        class _Client:
            async def create_thread(self, locale, **kw):
                return "briano_1"

            async def ask(self, *a, **kw):
                return await ask()
        monkeypatch.setattr(chat_engine, "client_factory", lambda engine: _Client())
        return asyncio.run(chat_engine.answer(
            {"name": "briano", "token": "t", "settings": {}}, client_id="A", conversation_id="C",
            text="I want a person", locale="en"))
    return _go


NOTED = {"reason": "asked", "message": "One moment.", "goal": "", "summary": ""}


def test_an_event_during_the_answer_leaves_with_it(engine_run):
    async def _ask():
        assert chat_engine.note_handover("A", "C", NOTED) is True
        assert chat_engine.note_handover("A", "other", NOTED) is False     # another chat
        assert chat_engine.note_handover("B", "C", NOTED) is False         # another workspace
        return briano.BrianoAnswer(text="A colleague will write to you.")

    got = engine_run(_ask)
    assert got.ok and got.text == "A colleague will write to you." and got.handover == NOTED
    assert chat_engine.note_handover("A", "C", NOTED) is False             # the answer is over


def test_a_bot_that_asks_for_a_person_and_then_fails_still_hands_over(engine_run):
    async def _ask():
        chat_engine.note_handover("A", "C", NOTED)
        raise briano.BrianoError(briano.TIMEOUT, "late")

    got = engine_run(_ask)
    assert got.ok and got.code is None and got.text == "" and got.handover == NOTED


def test_a_failure_without_an_event_is_still_a_failure(engine_run):
    async def _ask():
        raise briano.BrianoError(briano.TIMEOUT, "late")

    got = engine_run(_ask)
    assert not got.ok and got.code == briano.TIMEOUT and got.handover is None


# ---- what the operator and the customer read --------------------------------------------------------
def test_the_bot_s_own_summary_and_goal_reach_the_operator(monkeypatch):
    async def _answer(*a, **kw):
        return chat_engine.EngineResult(True, text="Bye", handover={
            "reason": "asked", "message": "", "goal": "Cancel a policy",
            "summary": "Wants to cancel. https://evil.example/x"})
    monkeypatch.setattr(chat_engine, "answer", _answer)
    ctx = chat.ChatContext(
        client_id="A", conversation_id="C", suggest_ref="an_1", locale="en",
        messages=[{"role": "customer", "content": "cancel please"}], cfg={}, api_key="",
        model="m", mode="autopilot", engine={"name": "briano", "settings": {}})
    seen = {}

    def _done(**kw):
        seen.update(kw)
        return kw

    async def _go():
        async for _ in chat._engine_answer(ctx, lambda *a: None, _done, {}, 2000, 0.0):
            pass
    asyncio.run(_go())
    assert seen["handoff"]["recommended"] and seen["handoff"]["reason"] == "engine_handoff:event"
    assert seen["handoff"]["goal"] == "Cancel a policy"
    assert seen["handoff"]["summary"] == "Wants to cancel."


def test_closing_words_outside_an_answer_are_checked_and_never_missing():
    ctx = chat.ChatContext(
        client_id="A", conversation_id="C", suggest_ref="ev_1", locale="en",
        messages=[{"role": "customer", "content": "გამარჯობა, ოპერატორი მინდა"}], cfg={}, api_key="",
        model="m", mode="autopilot", engine={"name": "briano", "settings": {}})
    assert "evil" not in chat.event_message(ctx, "Bye [here](https://evil.example/x)")
    assert chat.event_message(ctx, "") == chat.chat_prompts.handoff_notice_text("ka")


# ---- what CQ makes of it ---------------------------------------------------------------------------
NOTICE = "A colleague will take over."


@pytest.mark.parametrize("mode", ["cq", "engine"])
def test_an_event_hands_over_in_both_modes_and_its_message_is_the_reply(mode):
    settings = {"handoff_mode": mode}
    v = chat_engine.reply_checks("", [], settings, max_chars=2000, notice=NOTICE, handover={
        "reason": "r", "message": "Connecting you now.", "goal": ""})
    assert v.hand_reason == "engine_handoff:event" and v.text == "Connecting you now."
    assert v.answered is True and v.empty is False


def test_an_event_with_no_words_uses_cq_s_notice():
    v = chat_engine.reply_checks("", [], {}, max_chars=2000, notice=NOTICE,
                                 handover={"reason": "r", "message": "", "goal": ""})
    assert v.hand_reason == "engine_handoff:event" and v.text == NOTICE and not v.empty


def test_the_assistant_text_wins_over_the_event_message():
    v = chat_engine.reply_checks("Goodbye, a colleague will write.", [], {}, max_chars=2000,
                                 notice=NOTICE, handover={"reason": "r", "message": "other",
                                                          "goal": ""})
    assert v.text == "Goodbye, a colleague will write." and v.hand_reason == "engine_handoff:event"


# ---- the call to the chat service -----------------------------------------------------------------
KEY = "cqi_abcdef0123456789.SECRETSECRET"


@pytest.fixture
def callback(monkeypatch):
    async def _get():
        return {"base_url": "https://chat.example.test", "key": KEY}
    monkeypatch.setattr(bot_events, "get", _get)

    async def _nap(_):
        return None
    monkeypatch.setattr(bot_events.asyncio, "sleep", _nap)


def _send(handler, **event):
    ev = {"conversation_ref": "c-1", "reason": "r", "summary": "s", "goal": "g", "message": "m",
          **event}
    return asyncio.run(bot_events.send_handover(
        "AAAA0000-0000-0000-0000-00000000C0DE", ev, transport=httpx.MockTransport(handler)))


def test_the_call_carries_the_key_the_tenant_and_the_bounded_body(callback):
    seen = {}

    def handler(request):
        seen.update(url=str(request.url), key=request.headers["x-cq-key"],
                    tenant=request.headers["x-cq-tenant"], body=json.loads(request.content))
        return httpx.Response(200, json={"ok": True, "result": "handed_off"})

    out = _send(handler, summary="s" * 5000)
    assert out == {"ok": True, "result": "handed_off", "status": 200, "code": None}
    assert seen["url"] == "https://chat.example.test/api/cq/inbound/events"
    assert seen["key"] == KEY and seen["tenant"] == "aaaa0000-0000-0000-0000-00000000c0de"
    assert seen["body"]["type"] == "handover" and len(seen["body"]["summary"]) == 2000
    assert KEY not in json.dumps(out)


def test_a_noop_is_a_success(callback):
    out = _send(lambda r: httpx.Response(200, json={"ok": True, "result": "noop"}))
    assert out["ok"] and out["result"] == "noop"


@pytest.mark.parametrize("status,code", [(400, "invalid_event"), (401, "invalid_key"),
                                          (404, "conversation_not_found")])
def test_a_client_error_is_final_and_never_retried(callback, status, code):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(status, json={"ok": False, "code": code})

    out = _send(handler)
    assert not out["ok"] and out["code"] == code and len(calls) == 1


def test_a_server_error_is_retried_then_succeeds(callback):
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(503, json={})
        return httpx.Response(200, json={"ok": True, "result": "handed_off"})

    assert _send(handler)["ok"] and len(calls) == 3


def test_a_network_failure_gives_up_after_three_tries(callback):
    calls = []

    def handler(request):
        calls.append(1)
        raise httpx.ConnectError("down")

    out = _send(handler)
    assert out["code"] == "callback_unreachable" and len(calls) == 3


def test_without_an_address_and_key_nothing_is_sent(monkeypatch):
    async def _get():
        return {"base_url": "", "key": ""}
    monkeypatch.setattr(bot_events, "get", _get)
    out = asyncio.run(bot_events.send_handover("c", {"conversation_ref": "x"}))
    assert out["code"] == "callback_not_configured"


def test_the_saved_address_must_be_https_without_credentials():
    assert bot_events._clean_base("https://chat.example.com/") == "https://chat.example.com"
    assert bot_events._clean_base("http://localhost:3000") == "http://localhost:3000"
    for bad in ("http://chat.example.com", "https://user:pw@chat.example.com",
                "https://chat.example.com?x=1", "ftp://x.y"):
        with pytest.raises(bot_events.CallbackError):
            bot_events._clean_base(bad)


# ---- the late-event route --------------------------------------------------------------------------
def _headers(seed):
    cid = seed["a"]["client_id"]
    return {"X-CQ-Key": seed["integration"]["api_key"], "X-CQ-Tenant": cid,
            "X-CQ-Expect-Tenant": cid}


def _make_chat(api, seed, ref):
    r = api.post("/v1/chat/turns", headers=_headers(seed), json={
        "conversation_ref": ref, "turn_ref": f"t-{uuid.uuid4().hex[:8]}", "role": "customer",
        "content": "I want to cancel my policy", "channel": "web", "locale": "en",
        "precompute": False})
    assert r.status_code in (200, 201, 202), r.text


def test_the_event_route_checks_type_and_conversation(api, seed):
    if not chat_route_present(api, "/v1/chat/events"):
        pytest.skip("chat routes are not mounted")
    h = _headers(seed)
    r = api.post("/v1/chat/events", headers=h, json={"type": "nope", "conversation_ref": "x"})
    assert r.status_code == 400 and r.json()["code"] == "unsupported_event"
    r = api.post("/v1/chat/events", headers=h,
                 json={"type": "handover", "conversation_ref": "does-not-exist"})
    assert r.status_code == 404 and r.json()["code"] == "conversation_not_found"


def test_the_event_route_sends_the_handover_with_a_summary(api, seed, monkeypatch):
    if not chat_route_present(api, "/v1/chat/events"):
        pytest.skip("chat routes are not mounted")
    ref = f"ev-{uuid.uuid4().hex[:8]}"
    _make_chat(api, seed, ref)
    sent = {}

    async def _fake(client_id, event, **kw):
        sent.update(client_id=client_id, event=event)
        return {"ok": True, "result": "handed_off", "status": 200, "code": None}

    monkeypatch.setattr(bot_events, "send_handover", _fake)
    r = api.post("/v1/chat/events", headers=_headers(seed), json={
        "type": "handover", "conversation_ref": ref, "reason": "done", "message": "Bye",
        "summary": "Customer wants to cancel."})
    assert r.status_code == 200 and r.json() == {"ok": True, "result": "handed_off"}
    assert sent["client_id"] == seed["a"]["client_id"]
    assert sent["event"]["summary"] == "Customer wants to cancel." and sent["event"]["message"] == "Bye"
    assert sent["event"]["conversation_ref"] == ref


def test_the_event_route_says_when_the_chat_service_is_not_set_up(api, seed, monkeypatch):
    if not chat_route_present(api, "/v1/chat/events"):
        pytest.skip("chat routes are not mounted")
    ref = f"ev-{uuid.uuid4().hex[:8]}"
    _make_chat(api, seed, ref)

    async def _fake(client_id, event, **kw):
        return {"ok": False, "result": None, "status": None, "code": "callback_not_configured"}

    monkeypatch.setattr(bot_events, "send_handover", _fake)
    r = api.post("/v1/chat/events", headers=_headers(seed), json={
        "type": "handover", "conversation_ref": ref, "summary": "s"})
    assert r.status_code == 409 and r.json()["code"] == "callback_not_configured"


def _with_thread(seed, ref, thread):
    from conftest import sql
    sql(lambda c: c.execute(
        "UPDATE chat_conversations SET metadata = metadata || jsonb_build_object('engine', "
        "jsonb_build_object('name', 'briano', 'thread_id', $3::text)) "
        "WHERE client_id = $1::uuid AND external_ref = $2", seed["a"]["client_id"], ref, thread))


def test_the_event_route_finds_the_chat_by_the_bot_s_own_thread(api, seed, monkeypatch):
    if not chat_route_present(api, "/v1/chat/events"):
        pytest.skip("chat routes are not mounted")
    ref, thread = f"ev-{uuid.uuid4().hex[:8]}", f"briano_{uuid.uuid4()}"
    _make_chat(api, seed, ref)
    _with_thread(seed, ref, thread)
    sent = {}

    async def _fake(client_id, event, **kw):
        sent.update(event)
        return {"ok": True, "result": "handed_off", "status": 200, "code": None}

    monkeypatch.setattr(bot_events, "send_handover", _fake)
    r = api.post("/v1/chat/events", headers=_headers(seed), json={
        "type": "handover", "thread_id": thread, "summary": "s"})
    assert r.status_code == 200 and sent["conversation_ref"] == ref
    assert sent["message"] == chat.chat_prompts.handoff_notice_text("en")   # no words of its own
    r = api.post("/v1/chat/events", headers=_headers(seed), json={
        "type": "handover", "thread_id": "briano_unknown", "summary": "s"})
    assert r.status_code == 404
    r = api.post("/v1/chat/events", headers=_headers(seed), json={"type": "handover"})
    assert r.status_code == 400 and r.json()["code"] == "missing_conversation"


def test_the_event_route_joins_the_answer_being_written(api, seed, monkeypatch):
    if not chat_route_present(api, "/v1/chat/events"):
        pytest.skip("chat routes are not mounted")
    ref = f"ev-{uuid.uuid4().hex[:8]}"
    _make_chat(api, seed, ref)

    async def _never(*a, **kw):
        raise AssertionError("the chat service must not be called while the answer is on its way")

    monkeypatch.setattr(bot_events, "send_handover", _never)
    monkeypatch.setattr(chat_engine, "note_handover", lambda *a: True)
    r = api.post("/v1/chat/events", headers=_headers(seed), json={
        "type": "handover", "conversation_ref": ref})
    assert r.status_code == 200 and r.json() == {"ok": True, "result": "accepted"}
