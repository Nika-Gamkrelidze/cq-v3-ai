"""The hand-over over real connections: the real app and Postgres, the real Briano client, and a
stand-in bot that speaks its REST API and WebSocket on localhost. Also the other side of it: a
workspace whose bot never hands over, or whose key cannot, behaves as it always did."""
import dataclasses
import hashlib
import json
import secrets as pysecrets
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.config import settings
from app.services import bot_events, briano, chat_credentials, chat_engine
from conftest import sql

ADMIN = {"X-Admin-Token": settings.admin_token}
EVENT = {"event": "handover", "message": "I'm connecting you with a colleague.",
         "reason": "customer_requested", "goal": "Cancel a policy",
         "summary": "Has car insurance and wants to cancel it."}
OLD_SCOPES = [s for s in chat_credentials.SCOPES if s != "chat:event"]


def _answer(text="You can cancel at any time."):
    return {"message": {"id": "chat_message", "role": "assistant", "content": [text],
                        "tool_calls": [], "status": "completed"}, "status": "completed"}


class _Bot:
    """One stand-in vendor. `script(bot, thread_id)` yields what its socket sends."""

    def __init__(self):
        from websockets.sync.server import serve

        self.script = lambda bot, thread: [_answer()]
        self.seen: list[str] = []
        bot = self

        class _Rest(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"] or 0)) or "{}")
                bot.seen.append(self.path)
                out = json.dumps({"success": True, "data": {"id": f"thr_{uuid.uuid4().hex}"}}
                                 if self.path.endswith("/threads")
                                 else {"success": True, "echo": body}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *a):
                pass

        def _socket(ws):
            thread = ws.request.path.split("/threads/ws/")[1].split("?")[0]
            for frame in bot.script(bot, thread):
                ws.send(json.dumps(frame))

        self.rest = ThreadingHTTPServer(("127.0.0.1", 0), _Rest)
        self.ws = serve(_socket, "127.0.0.1", 0)
        for server in (self.rest, self.ws):
            threading.Thread(target=server.serve_forever, daemon=True).start()

    def client(self, engine):
        cfg = chat_engine._briano_client(engine).cfg
        return briano.BrianoClient(dataclasses.replace(
            cfg, base_url=f"http://127.0.0.1:{self.rest.server_address[1]}",
            ws_base_url=f"ws://127.0.0.1:{self.ws.socket.getsockname()[1]}"))

    def close(self):
        self.rest.shutdown()
        self.ws.shutdown()


@pytest.fixture
def bot(monkeypatch):
    b = _Bot()
    monkeypatch.setattr(chat_engine, "client_factory", b.client)
    yield b
    b.close()


@pytest.fixture(scope="module")
def ws(api):
    """A workspace answered by a bot, with two keys: the chat service's own, issued before
    `chat:event` existed, and a vendor's that can only hand chats over."""
    suffix = uuid.uuid4().hex[:8]

    async def _setup(conn):
        cid = await conn.fetchval(
            "INSERT INTO clients (slug, name, api_key) VALUES ($1,$2,$3) RETURNING id",
            f"live-{suffix}", "Live insurer", f"tk-live-{suffix}")
        out = {"client_id": str(cid), "slug": f"live-{suffix}", "integrations": []}
        for name, scopes in (("chat", OLD_SCOPES), ("vendor", ["chat:event"])):
            key_id, secret = pysecrets.token_hex(8), pysecrets.token_urlsafe(32)
            integ = await conn.fetchval(
                "INSERT INTO integrations (name, kind, scopes, is_active) "
                "VALUES ($1,'chat',$2,true) RETURNING id", f"live-{name}-{suffix}", scopes)
            await conn.execute(
                "INSERT INTO integration_grants (integration_id, client_id, scopes, created_by) "
                "VALUES ($1,$2,$3,'test')", integ, cid, scopes)
            await conn.execute(
                "INSERT INTO integration_secrets (integration_id, key_id, secret_hash, label) "
                "VALUES ($1,$2,$3,'test')", integ, key_id,
                hashlib.sha256(secret.encode()).hexdigest())
            out[name] = {"X-CQ-Key": f"{chat_credentials.KEY_PREFIX}{key_id}.{secret}",
                         "X-CQ-Tenant": out["slug"], "X-CQ-Expect-Tenant": out["client_id"]}
            out["integrations"].append(integ)
        return out

    data = sql(_setup)
    r = api.put(f"/admin/chat/{data['client_id']}/engine", headers=ADMIN, json={
        "engine": "briano", "enabled": True, "base_url": "https://api.briano.test",
        "ws_base_url": "wss://ws.briano.test", "provider": "cq", "token": "tok_live_test_1234",
        "settings": {"timeout_s": 30}})
    assert r.status_code == 200, r.text
    assert api.put(f"/admin/chat/{data['client_id']}/autopilot", headers=ADMIN,
                   json={"enabled": True}).status_code == 200
    try:
        yield data
    finally:
        sql(lambda c: c.execute("DELETE FROM clients WHERE id = $1", uuid.UUID(data["client_id"])))
        sql(lambda c: c.execute("DELETE FROM integrations WHERE id = ANY($1)",
                                data["integrations"]))


@pytest.fixture
def no_callback(monkeypatch):
    async def _never(*a, **kw):
        raise AssertionError("the chat service was called outside the answer")

    monkeypatch.setattr(bot_events, "send_handover", _never)


def _ask(api, ws, text="I want to cancel my policy", ref=None):
    ref = ref or f"live-{uuid.uuid4().hex[:8]}"
    r = api.post("/v1/chat/answer", headers=ws["chat"], json={
        "conversation_ref": ref, "content": text, "turn_ref": f"t-{uuid.uuid4().hex[:8]}",
        "channel": "web", "locale": "en"})
    assert r.status_code == 200, r.text
    return r.json()["turn"]


# ---- a workspace that never hands over -------------------------------------------------------------
def test_a_bot_that_never_hands_over_keeps_its_chat(api, ws, bot, no_callback):
    """The chat service's old key, no Bot control address, no event: two plain answers."""
    ref = f"live-{uuid.uuid4().hex[:8]}"
    for text in ("is my trip insured?", "and my luggage?"):
        turn = _ask(api, ws, text, ref)
        assert turn["reply"]["text"].startswith("You can cancel at any time.")
        assert not (turn["handoff"] or {}).get("recommended")
    assert sum(p.endswith("/threads") for p in bot.seen) == 1      # one thread, reused
    assert chat_engine._ANSWERING == {}


# ---- way A: the socket -----------------------------------------------------------------------------
@pytest.mark.parametrize("frames, words", [
    ([EVENT, _answer("Goodbye from the bot.")], "Goodbye from the bot."),
    ([_answer("Goodbye from the bot."), EVENT], "Goodbye from the bot."),
    ([EVENT], EVENT["message"]),
])
def test_the_socket_event_hands_the_chat_over(api, ws, bot, no_callback, frames, words):
    bot.script = lambda b, thread: frames
    turn = _ask(api, ws)
    assert turn["reply"]["text"].startswith(words)
    assert turn["handoff"]["recommended"] is True
    assert turn["handoff"]["goal"] == EVENT["goal"]
    assert turn["handoff"]["summary"] == EVENT["summary"]


# ---- way B: the vendor's HTTP call, made while it answers ------------------------------------------
def test_the_http_call_during_the_answer_hands_over_with_the_reply(api, ws, bot, no_callback):
    calls = []

    def _script(b, thread):
        r = api.post("/v1/chat/events", headers=ws["vendor"], json={
            "type": "handover", "thread_id": thread, "summary": EVENT["summary"]})
        calls.append((r.status_code, r.json()))
        return [_answer("A colleague will help you.")]

    bot.script = _script
    turn = _ask(api, ws)
    assert calls == [(200, {"ok": True, "result": "accepted"})]
    assert turn["reply"]["text"].startswith("A colleague will help you.")
    assert turn["handoff"]["recommended"] is True
    assert turn["handoff"]["summary"] == EVENT["summary"]


# ---- the vendor's key ------------------------------------------------------------------------------
def test_the_vendor_key_can_only_hand_over(api, ws, bot):
    for path, body in (
            ("answer", {"conversation_ref": "x", "content": "hi", "turn_ref": "t", "locale": "en"}),
            ("turns", {"conversation_ref": "x", "content": "hi", "turn_ref": "t",
                       "role": "customer"})):
        r = api.post(f"/v1/chat/{path}", headers=ws["vendor"], json=body)
        assert r.status_code == 401, (path, r.status_code, r.text)
    assert api.get("/v1/chat/config", headers=ws["vendor"]).status_code == 401
    r = api.post("/v1/chat/events", headers=ws["vendor"],
                 json={"type": "handover", "thread_id": "unknown"})
    assert r.status_code == 404
