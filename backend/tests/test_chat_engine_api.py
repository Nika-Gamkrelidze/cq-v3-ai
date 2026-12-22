"""The answer engine end to end against a real Postgres: the superadmin routes, the autopilot
switch for a workspace with no published CQ document, and POST /v1/chat/answer answered by a
fake Briano client. Skips without a database, like every integration test here."""
import hashlib
import json
import secrets as pysecrets
import uuid

import pytest

from app.config import settings
from app.services import briano, chat_credentials, chat_engine, secrets
from conftest import sql

TOKEN = "tok_SECRET_api_7c6b5a4d3e2f"
ADMIN = {"X-Admin-Token": settings.admin_token}


@pytest.fixture(scope="module")
def ws(api):
    """A workspace with NO knowledge base at all and a chat credential granted to it."""
    suffix = uuid.uuid4().hex[:8]

    async def _setup(conn):
        cid = await conn.fetchval(
            "INSERT INTO clients (slug, name, api_key) VALUES ($1,$2,$3) RETURNING id",
            f"engine-{suffix}", "Engine insurer", f"tk-engine-{suffix}")
        key_id, secret = pysecrets.token_hex(8), pysecrets.token_urlsafe(32)
        integ = await conn.fetchval(
            "INSERT INTO integrations (name, kind, scopes, is_active) "
            "VALUES ($1,'chat',$2,true) RETURNING id",
            f"engine-{suffix}", list(chat_credentials.SCOPES))
        await conn.execute(
            "INSERT INTO integration_grants (integration_id, client_id, scopes, created_by) "
            "VALUES ($1,$2,$3,'test')", integ, cid, list(chat_credentials.SCOPES))
        await conn.execute(
            "INSERT INTO integration_secrets (integration_id, key_id, secret_hash, label) "
            "VALUES ($1,$2,$3,'test')", integ, key_id, hashlib.sha256(secret.encode()).hexdigest())
        return {"client_id": str(cid), "slug": f"engine-{suffix}", "integration": str(integ),
                "key": f"{chat_credentials.KEY_PREFIX}{key_id}.{secret}"}

    data = sql(_setup)
    try:
        yield data
    finally:
        sql(lambda c: c.execute("DELETE FROM clients WHERE id = $1",
                                uuid.UUID(data["client_id"])))
        sql(lambda c: c.execute("DELETE FROM integrations WHERE id = $1",
                                uuid.UUID(data["integration"])))


class _Fake:
    def __init__(self):
        self.threads = 0
        self.asks = []
        self.sockets = []

    async def create_thread(self, locale, *, timeout, metadata=None):
        self.threads += 1
        return f"thr_{self.threads}"

    async def check_socket(self, locale, thread_id, *, timeout):
        self.sockets.append(thread_id)

    async def ask(self, locale, thread_id, text, *, deadline):
        self.asks.append((thread_id, text))
        return briano.BrianoAnswer(text="Briano says: your trip is insured abroad.")


@pytest.fixture
def fake(monkeypatch):
    f = _Fake()
    monkeypatch.setattr(chat_engine, "client_factory", lambda engine: f)
    return f


def _engine_body(**over):
    body = {"engine": "briano", "enabled": True, "base_url": "https://api.briano.test",
            "ws_base_url": "wss://ws.briano.test", "provider": "cq", "token": TOKEN,
            "settings": {"timeout_s": 30}}
    body.update(over)
    return body


def test_engine_routes_are_superadmin_only(api, ws):
    tid = ws["client_id"]
    assert api.get(f"/admin/chat/{tid}/engine").status_code == 401
    assert api.put(f"/admin/chat/{tid}/engine", json=_engine_body()).status_code == 401
    assert api.post(f"/admin/chat/{tid}/engine/test").status_code == 401
    # A chat integration key is not an admin credential either.
    hdr = {"X-CQ-Key": ws["key"], "X-CQ-Tenant": ws["slug"]}
    assert api.get(f"/admin/chat/{tid}/engine", headers=hdr).status_code == 401


def test_a_workspace_with_no_row_runs_on_cq(api, ws):
    r = api.get(f"/admin/chat/{ws['client_id']}/engine", headers=ADMIN)
    assert r.status_code == 200
    assert r.json()["engine"] == "cq" and r.json()["enabled"] is False


def test_switching_briano_on_without_a_token_is_refused(api, ws):
    r = api.put(f"/admin/chat/{ws['client_id']}/engine", headers=ADMIN,
                json=_engine_body(token=None))
    assert r.status_code == 400 and r.json()["code"] == "invalid"


def test_the_token_is_write_only_and_sealed_at_rest(api, ws, monkeypatch):
    from cryptography.fernet import Fernet

    # Forced, not assumed: without a key the deployment stores plaintext and this test would
    # prove nothing. `secrets` reads the key from settings on every call.
    monkeypatch.setattr(settings, "secrets_key", Fernet.generate_key().decode())
    tid = ws["client_id"]
    r = api.put(f"/admin/chat/{tid}/engine", headers=ADMIN, json=_engine_body())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["token_set"] is True and body["token_hint"] == TOKEN[-4:]
    assert TOKEN not in r.text
    assert TOKEN not in api.get(f"/admin/chat/{tid}/engine", headers=ADMIN).text
    stored = sql(lambda c: c.fetchval(
        "SELECT token_enc FROM chat_engines WHERE client_id = $1", uuid.UUID(tid)))
    assert secrets.is_sealed(stored) and TOKEN not in stored
    assert secrets.open(stored) == TOKEN
    # Saving again without a token keeps the stored one.
    r = api.put(f"/admin/chat/{tid}/engine", headers=ADMIN, json=_engine_body(token=None))
    assert r.status_code == 200 and r.json()["token_set"] is True


def test_a_save_keeps_the_settings_it_does_not_send(api, ws):
    """The console card shows only some knobs; saving it must not reset the others."""
    tid = ws["client_id"]
    url = f"/admin/chat/{tid}/engine"
    api.put(url, headers=ADMIN, json=_engine_body(settings={"model_label": "briano-cx",
                                                            "timeout_s": 30}))
    r = api.put(url, headers=ADMIN, json=_engine_body(settings={"commitment_policy": "allow"}))
    s = r.json()["settings"]
    assert s["model_label"] == "briano-cx" and s["timeout_s"] == 30
    assert s["commitment_policy"] == "allow"
    r = api.put(url, headers=ADMIN, json=_engine_body(settings={"model_label": None}))
    assert r.json()["settings"]["model_label"] == "briano"          # null = back to default


def test_test_connection_uses_the_stored_settings(api, ws, fake):
    tid = ws["client_id"]
    api.put(f"/admin/chat/{tid}/engine", headers=ADMIN, json=_engine_body())
    r = api.post(f"/admin/chat/{tid}/engine/test", headers=ADMIN)
    assert r.status_code == 200 and r.json()["ok"] is True
    assert fake.threads == 1 and fake.sockets == ["thr_1"] and fake.asks == []


@pytest.mark.parametrize("step,code", [("rest", briano.UNAUTHORIZED),
                                       ("websocket", briano.WS_REJECTED)])
def test_test_connection_says_which_address_failed(api, ws, monkeypatch, step, code):
    class _Broken(_Fake):
        async def create_thread(self, locale, *, timeout, metadata=None):
            if step == "rest":
                raise briano.BrianoError(code, "refused")
            return await super().create_thread(locale, timeout=timeout)

        async def check_socket(self, locale, thread_id, *, timeout):
            assert step == "websocket", "the socket is not tried after the REST half failed"
            raise briano.BrianoError(code, "refused")

    monkeypatch.setattr(chat_engine, "client_factory", lambda engine: _Broken())
    tid = ws["client_id"]
    api.put(f"/admin/chat/{tid}/engine", headers=ADMIN, json=_engine_body())
    r = api.post(f"/admin/chat/{tid}/engine/test", headers=ADMIN)
    assert r.status_code == 200
    body = r.json()
    assert (body["ok"], body["step"], body["code"]) == (False, step, code)
    assert TOKEN not in r.text


def test_autopilot_needs_no_cq_document_when_briano_answers(api, ws):
    tid = ws["client_id"]
    api.put(f"/admin/chat/{tid}/engine", headers=ADMIN, json=_engine_body(enabled=False))
    off = api.put(f"/admin/chat/{tid}/autopilot", headers=ADMIN, json={"enabled": True})
    assert off.status_code == 409 and off.json()["code"] == "no_public_documents"
    api.put(f"/admin/chat/{tid}/engine", headers=ADMIN, json=_engine_body())
    on = api.put(f"/admin/chat/{tid}/autopilot", headers=ADMIN, json={"enabled": True})
    assert on.status_code == 200 and on.json()["autopilot_enabled"] is True


def test_the_public_bot_answers_through_briano(api, ws, fake):
    tid = ws["client_id"]
    api.put(f"/admin/chat/{tid}/engine", headers=ADMIN, json=_engine_body())
    assert api.put(f"/admin/chat/{tid}/autopilot", headers=ADMIN,
                   json={"enabled": True}).status_code == 200
    hdr = {"X-CQ-Key": ws["key"], "X-CQ-Tenant": ws["slug"],
           "X-CQ-Expect-Tenant": ws["client_id"]}
    ref = f"conv-{uuid.uuid4().hex[:8]}"
    responses = []
    for n, text in enumerate(("is my trip to Turkey insured?", "and my luggage?")):
        r = api.post("/v1/chat/answer", headers=hdr, json={
            "conversation_ref": ref, "content": text, "turn_ref": f"{ref}-{n}",
            "channel": "web", "locale": "en"})
        assert r.status_code == 200, r.text
        responses.append(r)
    first = responses[0].json()
    assert first["state"] == "ready"
    assert first["turn"]["reply"]["text"].startswith("Briano says: your trip is insured abroad.")
    assert first["turn"]["scope"]["source"] == "engine"
    # One Briano thread for the conversation, stored on it, reused for the second message.
    assert fake.threads == 1 and [a[0] for a in fake.asks] == ["thr_1", "thr_1"]
    meta = sql(lambda c: c.fetchval(
        "SELECT metadata FROM chat_conversations WHERE client_id = $1 AND external_ref = $2",
        uuid.UUID(tid), ref))
    meta = json.loads(meta) if isinstance(meta, str) else meta
    assert meta["engine"]["name"] == "briano" and meta["engine"]["thread_id"] == "thr_1"
    assert all(TOKEN not in r.text for r in responses)


def test_a_briano_that_never_answers_is_a_200_hand_over_inside_the_limit(api, ws, monkeypatch):
    """Through the real route: CQ Chat gives up at 45 s and opens its circuit on a timeout, so a
    silent Briano must come back as an ordinary answer with a hand-over, on time."""
    import asyncio
    import time

    class _Silent(_Fake):
        async def ask(self, locale, thread_id, text, *, deadline):
            await asyncio.sleep(max(0.0, deadline - time.monotonic()))
            raise briano.BrianoError(briano.TIMEOUT, "No answer from Briano in time.")

    monkeypatch.setattr(chat_engine, "client_factory", lambda engine: _Silent())
    tid = ws["client_id"]
    api.put(f"/admin/chat/{tid}/engine", headers=ADMIN,
            json=_engine_body(settings={"timeout_s": 5}))
    api.put(f"/admin/chat/{tid}/autopilot", headers=ADMIN, json={"enabled": True})
    hdr = {"X-CQ-Key": ws["key"], "X-CQ-Tenant": ws["slug"],
           "X-CQ-Expect-Tenant": ws["client_id"]}
    ref = f"conv-{uuid.uuid4().hex[:8]}"
    t = time.monotonic()
    r = api.post("/v1/chat/answer", headers=hdr, json={
        "conversation_ref": ref, "content": "hello?", "turn_ref": f"{ref}-0", "locale": "en"})
    elapsed = time.monotonic() - t
    assert r.status_code == 200, r.text
    turn = r.json()["turn"]
    assert turn["handoff"]["recommended"] is True
    assert turn["handoff"]["reason"] == "engine_timeout"
    assert 4.5 < elapsed < 8
    meta = sql(lambda c: c.fetchval(
        "SELECT metadata->'engine' FROM chat_conversations "
        "WHERE client_id = $1 AND external_ref = $2", uuid.UUID(tid), ref))
    meta = json.loads(meta) if isinstance(meta, str) else meta
    # Marked as Briano's (curation leaves it alone) and its thread retired after the timeout.
    assert meta == {"name": "briano"}


def test_deleting_the_engine_returns_the_workspace_to_cq(api, ws):
    tid = ws["client_id"]
    api.put(f"/admin/chat/{tid}/engine", headers=ADMIN, json=_engine_body())
    r = api.delete(f"/admin/chat/{tid}/engine", headers=ADMIN)
    assert r.status_code == 200 and r.json()["engine"] == "cq"
    assert sql(lambda c: c.fetchval(
        "SELECT count(*) FROM chat_engines WHERE client_id = $1", uuid.UUID(tid))) == 0


def test_an_unknown_workspace_is_a_404(api):
    r = api.get(f"/admin/chat/{uuid.uuid4()}/engine", headers=ADMIN)
    assert r.status_code == 404 and r.json()["code"] == "tenant_not_found"


# --------------------------------------------------------------------------- #
# The BOT tab's test chat and the engine state on the tab's own config read
def test_the_test_chat_is_superadmin_only(api, ws):
    tid = ws["client_id"]
    assert api.post(f"/admin/chat/{tid}/engine/try", json={"text": "hi"}).status_code == 401
    hdr = {"X-CQ-Key": ws["key"], "X-CQ-Tenant": ws["slug"]}
    assert api.post(f"/admin/chat/{tid}/engine/try", headers=hdr,
                    json={"text": "hi"}).status_code == 401
    r = api.post(f"/admin/chat/{uuid.uuid4()}/engine/try", headers=ADMIN, json={"text": "hi"})
    assert r.status_code == 404


def test_the_test_chat_works_before_briano_is_switched_on_and_stores_nothing(api, ws, fake):
    tid = ws["client_id"]
    api.put(f"/admin/chat/{tid}/engine", headers=ADMIN, json=_engine_body(enabled=False))

    def _counts(c):
        return c.fetchrow(
            "SELECT (SELECT count(*) FROM chat_conversations WHERE client_id = $1) AS conv, "
            "(SELECT count(*) FROM llm_usage WHERE client_id = $1) AS usage", uuid.UUID(tid))

    before = sql(_counts)
    r = api.post(f"/admin/chat/{tid}/engine/try", headers=ADMIN,
                 json={"text": "is my trip insured?"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["reply"].startswith("Briano says: your trip is insured abroad.")
    assert body["thread_id"] == "thr_1" and fake.asks == [("thr_1", "is my trip insured?")]
    assert body["live"]["engine_enabled"] is False and body["live"]["killed"] is False
    assert TOKEN not in r.text
    nxt = api.post(f"/admin/chat/{tid}/engine/try", headers=ADMIN,
                   json={"text": "and skiing?", "thread_id": body["thread_id"],
                         "replied_before": True})
    assert nxt.status_code == 200 and fake.threads == 1
    after = sql(_counts)
    assert (after["conv"], after["usage"]) == (before["conv"], before["usage"])


def test_the_test_chat_refuses_a_thread_id_that_is_not_an_id(api, ws, fake):
    tid = ws["client_id"]
    r = api.post(f"/admin/chat/{tid}/engine/try", headers=ADMIN,
                 json={"text": "hi", "thread_id": "../../etc?x=1"})
    assert r.status_code == 422


def test_the_bot_tab_config_says_which_engine_answers(api, ws):
    tid = ws["client_id"]
    tenant = {"X-API-Key": "tk-" + ws["slug"]}
    api.put(f"/admin/chat/{tid}/engine", headers=ADMIN, json=_engine_body(enabled=False))
    off = api.get("/chat/config", headers=tenant)
    assert off.status_code == 200, off.text
    assert off.json()["answer_engine"] == {"engine": "briano", "enabled": False,
                                           "handoff_mode": "cq"}
    api.put(f"/admin/chat/{tid}/engine", headers=ADMIN, json=_engine_body())
    on = api.get("/chat/config", headers=tenant).json()
    assert on["answer_engine"] == {"engine": "briano", "enabled": True, "handoff_mode": "cq"}
    assert TOKEN not in json.dumps(on) and "briano.test" not in json.dumps(on)


def test_the_tab_learns_when_only_briano_hands_over(api, ws):
    tid = ws["client_id"]
    tenant = {"X-API-Key": "tk-" + ws["slug"]}
    api.put(f"/admin/chat/{tid}/engine", headers=ADMIN,
            json=_engine_body(settings={"handoff_mode": "engine"}))
    assert api.get("/chat/config", headers=tenant).json()["answer_engine"]["handoff_mode"] == "engine"
    bad = api.put(f"/admin/chat/{tid}/engine", headers=ADMIN,
                  json=_engine_body(settings={"handoff_mode": "sometimes"}))
    assert bad.status_code == 400
    api.put(f"/admin/chat/{tid}/engine", headers=ADMIN,
            json=_engine_body(settings={"handoff_mode": None}))
