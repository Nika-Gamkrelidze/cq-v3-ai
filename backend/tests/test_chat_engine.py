"""The public bot on another answer engine (Briano): `chat.run_answer` step 4 and
`services/chat_engine.py`, one claim per test.

Driven through the engine generator directly, like test_autopilot.py, with no database: the
thread store, the usage writer, retrieval and the kill switch are stubbed, and Briano itself is a
fake client. conftest's autouse `no_llm` stays in force — CQ's own models must not be called on
this path except for a hand-over summary, which falls back to the plain summary when it fails.
"""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.routers import chat as chat_router
from app.services import (briano, chat, chat_engine, chat_engine_store, chat_prompts, llm,
                          settings_store)

TOKEN = "tok_SECRET_51e2d3c4b5a6"
DISCLOSURE = "You are chatting with an AI assistant."
CONV = "00000000-0000-0000-0000-00000000e001"
CLIENT = "00000000-0000-0000-0000-00000000c0de"


def _engine(**settings) -> dict:
    return {"name": "briano", "base_url": "https://api.briano.test",
            "ws_base_url": "wss://ws.briano.test", "provider": None, "token": TOKEN,
            "settings": {**chat_engine_store.effective_settings({}), **settings}, "error": None}


def _ctx(text: str = "what does my travel policy cover?", *, engine: dict | None = None,
         cfg: dict | None = None, conversation_id: str = CONV,
         history: list | None = None) -> chat.ChatContext:
    base_cfg = {"autopilot_enabled": True,
                "settings": {"disclosure": {"en": DISCLOSURE}, "disclosure_mode": "always"}}
    return chat.ChatContext(
        client_id=CLIENT, conversation_id=conversation_id, suggest_ref="an_test", locale="en",
        messages=[*(history or []), {"role": "customer", "content": text}],
        cfg=cfg if cfg is not None else base_cfg, api_key="not-a-key", model="test-model",
        mode="autopilot", channel="web", turn_ref="t-1", conversation_ref="conv-1",
        turn_id="00000000-0000-0000-0000-0000000000a1",
        engine=engine if engine is not None else _engine())


class FakeBriano:
    """Stands in for briano.BrianoClient: records threads and asks, answers in order."""

    def __init__(self) -> None:
        self.answers: list[str] = ["Your travel policy covers medical costs abroad."]
        self.errors: list = []
        self.tool_calls: list = []
        self.actions: list = []
        self.skip_ai_answer = False
        self.threads = 0
        self.thread_metadata: list = []     # what each create_thread was given
        self.asks: list[tuple] = []
        self.delay = 0.0
        self.active = 0
        self.max_active = 0

    async def create_thread(self, locale, *, timeout, metadata=None):
        self.thread_metadata.append(metadata)
        self.threads += 1
        return f"thr_{self.threads}"

    async def ask(self, locale, thread_id, text, *, deadline):
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            self.asks.append((locale, thread_id, text))
            if self.errors:
                err = self.errors.pop(0)
                if err is not None:
                    raise err
            text_out = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
            return briano.BrianoAnswer(text=text_out, tool_calls=list(self.tool_calls),
                                       actions=list(self.actions),
                                       skip_ai_answer=self.skip_ai_answer)
        finally:
            self.active -= 1


@pytest.fixture
def env(monkeypatch):
    threads: dict = {}

    async def _get_thread(client_id, conversation_id):
        return threads.get(conversation_id)

    async def _save_thread(client_id, conversation_id, *, name, thread_id, locale, at=None,
                           meta=""):
        threads[conversation_id] = {"name": name, "thread_id": thread_id, "locale": locale,
                                    "thread_at": at or datetime.now(timezone.utc), "meta": meta}

    marks: list = []

    async def _mark_engine(client_id, conversation_id, *, name, drop_thread):
        marks.append((conversation_id, name, drop_thread))
        state = threads.get(conversation_id) or {}
        threads[conversation_id] = ({"name": name} if drop_thread
                                    else {**state, "name": name})

    monkeypatch.setattr(chat_engine_store, "get_thread", _get_thread)
    monkeypatch.setattr(chat_engine_store, "save_thread", _save_thread)
    monkeypatch.setattr(chat_engine_store, "mark_engine", _mark_engine)

    usage: list = []
    monkeypatch.setattr(llm, "record_usage", lambda **kw: usage.append(kw))

    fake = FakeBriano()
    monkeypatch.setattr(chat_engine, "client_factory", lambda engine: fake)

    async def _no_retrieval(*a, **kw):
        raise AssertionError("CQ retrieval ran for a workspace answered by another engine")

    monkeypatch.setattr(chat, "retrieve_ranked", _no_retrieval)

    kill = {"global_disabled": False, "disabled_clients": []}

    async def _kill(*, force: bool = False):
        return dict(kill)

    monkeypatch.setattr(settings_store, "get_autopilot_kill_switch", _kill)
    return SimpleNamespace(fake=fake, threads=threads, usage=usage, kill=kill, marks=marks)


def _drain(ctx):
    async def _run():
        return [(e.name, e.data) async for e in chat.run_answer(ctx)]
    return asyncio.run(_run())


def _done(events):
    assert events and events[-1][0] == "done", [n for n, _ in events]
    return events[-1][1]


# --------------------------------------------------------------------------- #
# The happy path
# --------------------------------------------------------------------------- #
def test_the_engine_reply_reaches_the_customer_with_cq_s_disclosure(env):
    events = _drain(_ctx())
    turn = _done(events)
    assert turn["reply"]["text"] == (
        "Your travel policy covers medical costs abroad.\n\n" + DISCLOSURE)
    assert turn["handoff"]["recommended"] is False
    assert turn["grounding"]["reason"] == chat.REASON_ENGINE
    assert turn["scope"]["source"] == "engine" and turn["scope"]["engine"] == "briano"
    assert turn["scope"]["answered"] is True
    # An answered engine turn is `ready`, not a refusal, to the chat site.
    assert chat_router._state_for(turn) == "ready"
    assert env.fake.asks == [("en", "thr_1", "what does my travel policy cover?")]


def test_each_engine_exchange_is_metered_as_an_autopilot_call(env):
    _drain(_ctx())
    assert len(env.usage) == 1
    row = env.usage[0]
    assert row["feature"] == "autopilot" and row["provider"] == "briano"
    assert row["model"] == "briano" and row["ok"] is True
    assert row["characters"] == len("Your travel policy covers medical costs abroad.")
    assert row["conversation_id"] == CONV and row["suggest_ref"] == "an_test"


# --------------------------------------------------------------------------- #
# CQ's front steps still win
# --------------------------------------------------------------------------- #
def test_the_kill_switch_stops_the_engine_too(env):
    env.kill["global_disabled"] = True
    turn = _done(_drain(_ctx()))
    assert turn["grounding"]["reason"] == chat.REASON_KILLED
    assert env.fake.asks == [] and env.usage == []


def test_a_workspace_with_autopilot_off_never_reaches_the_engine(env):
    turn = _done(_drain(_ctx(cfg={"autopilot_enabled": False})))
    assert turn["grounding"]["reason"] == chat.REASON_DISABLED
    assert env.fake.asks == []


def test_asking_for_a_person_hands_over_without_asking_the_engine(env):
    turn = _done(_drain(_ctx("I want to talk to a human please")))
    assert turn["handoff"]["recommended"] is True
    assert turn["handoff"]["reason"].startswith("escalation")
    assert env.fake.asks == []


# --------------------------------------------------------------------------- #
# Failures are hand-overs, never errors
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("code", [briano.TIMEOUT, briano.UNAUTHORIZED, briano.EXPIRED,
                                  briano.NO_ANSWER, briano.RATE_LIMITED])
def test_an_engine_failure_is_a_200_hand_over(env, code):
    env.fake.errors = [briano.BrianoError(code, "nope")]
    events = _drain(_ctx())
    turn = _done(events)
    assert turn["handoff"]["recommended"] is True
    assert turn["handoff"]["reason"] == f"engine_{code}"
    assert turn["reply"]["text"].startswith(chat_prompts.handoff_notice_text("en"))
    assert chat_router._state_for(turn) == "refused"
    assert [d["code"] for n, d in events if n == "error"] == [f"engine_{code}"]
    # A failed exchange is still a metered call.
    assert env.usage and env.usage[0]["ok"] is False


def test_a_broken_configuration_hands_over_without_building_a_client(env, monkeypatch):
    def _boom(engine):
        raise AssertionError("a client was built for an engine whose token cannot be read")

    monkeypatch.setattr(chat_engine, "client_factory", _boom)
    engine = _engine()
    engine.update(token="", error="token_unreadable")
    turn = _done(_drain(_ctx(engine=engine)))
    assert turn["handoff"]["reason"] == "engine_config"
    assert env.usage == []


def test_the_token_never_reaches_the_envelope_or_the_events(env):
    env.fake.errors = [RuntimeError(f"socket to wss://x/?token={TOKEN} failed {TOKEN}")]
    events = _drain(_ctx())
    assert TOKEN not in json.dumps(events, default=str)


def test_the_token_never_reaches_the_logs(env, caplog):
    env.fake.errors = [RuntimeError(f"socket to wss://x/?token={TOKEN} failed")]
    with caplog.at_level("DEBUG"):
        _drain(_ctx())
    assert "failed" in caplog.text            # the failure WAS logged …
    assert TOKEN not in caplog.text           # … without the token


def test_the_engine_gets_this_request_s_own_text(env):
    """Two deliveries close together can each see the other's turn as the newest in the mirror;
    the engine must post the message THIS request carries."""
    ctx = _ctx("message B, the newest turn in the mirror")
    ctx.envelope = {"text": "message A, this request"}
    _drain(ctx)
    assert env.fake.asks[0][2] == "message A, this request"


def test_after_a_timeout_the_next_message_starts_a_new_thread(env):
    """A message we stopped waiting for may still be answered by Briano; that late answer must
    not arrive on the next message's socket, so the thread is retired."""
    env.fake.errors = [briano.BrianoError(briano.TIMEOUT, "late")]
    _drain(_ctx("first"))
    assert env.marks == [(CONV, "briano", True)]
    _drain(_ctx("second"))
    assert [a[1] for a in env.fake.asks] == ["thr_1", "thr_2"]


def test_a_message_briano_refused_keeps_its_thread(env):
    env.fake.errors = [briano.BrianoError(briano.RATE_LIMITED, "slow down")]
    _drain(_ctx("first"))
    assert env.marks == [(CONV, "briano", False)]
    _drain(_ctx("second"))
    assert [a[1] for a in env.fake.asks] == ["thr_1", "thr_1"]


def test_a_broken_engine_still_marks_the_conversation_as_its_own(env):
    """No thread was ever created, but the bot turn was still the engine's hand-over, not a CQ
    knowledge-base gap — the curation miner reads this mark."""
    engine = _engine()
    engine.update(token="", error="incomplete")
    _drain(_ctx(engine=engine))
    assert env.marks == [(CONV, "briano", False)]


def test_an_empty_engine_reply_hands_over(env):
    env.fake.answers = ["   "]
    turn = _done(_drain(_ctx()))
    assert turn["handoff"]["reason"] == "engine_empty"
    assert turn["scope"]["answered"] is False


# --------------------------------------------------------------------------- #
# Threads
# --------------------------------------------------------------------------- #
def test_one_thread_per_conversation_is_reused(env):
    _drain(_ctx("first question"))
    _drain(_ctx("second question"))
    assert env.fake.threads == 1
    assert [a[1] for a in env.fake.asks] == ["thr_1", "thr_1"]


def test_a_thread_past_its_ttl_is_replaced(env):
    env.threads[CONV] = {"name": "briano", "thread_id": "thr_old", "locale": "en",
                         "thread_at": datetime.now(timezone.utc) - timedelta(hours=30)}
    _drain(_ctx())
    assert env.fake.asks[0][1] == "thr_1"
    assert env.threads[CONV]["thread_id"] == "thr_1"


def test_a_thread_briano_no_longer_knows_is_replaced_once(env):
    env.threads[CONV] = {"name": "briano", "thread_id": "thr_old", "locale": "en",
                         "thread_at": datetime.now(timezone.utc)}
    env.fake.errors = [briano.BrianoError(briano.THREAD_GONE, "thread do not have provider")]
    turn = _done(_drain(_ctx()))
    assert turn["handoff"]["recommended"] is False
    assert [a[1] for a in env.fake.asks] == ["thr_old", "thr_1"]
    assert env.threads[CONV]["thread_id"] == "thr_1"


def test_a_new_thread_that_is_gone_at_once_is_not_retried_forever(env):
    env.fake.errors = [briano.BrianoError(briano.THREAD_GONE, "gone")]
    turn = _done(_drain(_ctx()))
    assert turn["handoff"]["reason"] == "engine_thread_gone"
    assert len(env.fake.asks) == 1


def test_messages_of_one_conversation_go_to_the_engine_one_at_a_time(env):
    env.fake.delay = 0.2

    async def _two():
        args = dict(client_id=CLIENT, text="q", locale="en")
        return await asyncio.gather(
            chat_engine.answer(_engine(), conversation_id=CONV, **args),
            chat_engine.answer(_engine(), conversation_id=CONV, **args))

    results = asyncio.run(_two())
    assert all(r.ok for r in results)
    assert env.fake.max_active == 1


def test_different_conversations_do_not_wait_for_each_other(env):
    env.fake.delay = 0.2

    async def _two():
        args = dict(client_id=CLIENT, text="q", locale="en")
        return await asyncio.gather(
            chat_engine.answer(_engine(), conversation_id=CONV, **args),
            chat_engine.answer(_engine(), conversation_id=CONV[:-1] + "2", **args))

    asyncio.run(_two())
    assert env.fake.max_active == 2


def test_a_message_stuck_behind_a_slow_one_is_busy_within_the_budget(env):
    env.fake.delay = 1.0

    async def _two():
        args = dict(client_id=CLIENT, conversation_id=CONV, text="q", locale="en")
        first = asyncio.create_task(chat_engine.answer(_engine(), **args))
        await asyncio.sleep(0.05)
        second = await chat_engine.answer(_engine(timeout_s=0.3), **args)
        await first
        return second

    second = asyncio.run(_two())
    assert second.ok is False and second.code == chat_engine.BUSY
    assert chat_engine._LOCKS == {}


# --------------------------------------------------------------------------- #
# CQ's output checks on the engine's reply
# --------------------------------------------------------------------------- #
def test_links_survive_only_for_the_workspace_s_own_hosts():
    text = ("See [our site](https://www.insurer.ge/travel) or https://claims.insurer.ge/form, "
            "not https://evil.example/x or (https://insurer.ge.evil.example/).")
    out = chat_engine.clean_reply(text, allowed_hosts=["insurer.ge"], max_chars=1000)
    assert "our site (https://www.insurer.ge/travel)" in out
    assert "https://claims.insurer.ge/form" in out
    assert "evil" not in out


def test_with_no_allowed_host_every_link_is_removed():
    out = chat_engine.clean_reply("Go to [here](https://insurer.ge/a) or www.insurer.ge now",
                                  allowed_hosts=[], max_chars=1000)
    assert "insurer.ge" not in out and "here" in out


def test_a_figure_in_the_reply_hands_over_under_the_default_policy(env):
    env.fake.answers = ["The deductible is 150 GEL."]
    turn = _done(_drain(_ctx()))
    assert turn["reply"]["text"].startswith("The deductible is 150 GEL.")
    assert turn["handoff"]["recommended"] is True
    assert turn["handoff"]["reason"] == "commitment:money"


def test_a_slow_hand_over_summary_is_cut_off_inside_the_turn_budget(env, monkeypatch):
    """CQ Chat stops waiting at 45 s: after the engine, the summary call may not run long."""
    import time

    async def _slow_summary(**kw):
        assert kw.get("feature") == "handoff", kw.get("feature")
        await asyncio.sleep(5)
        return {"summary": "too late", "customer_goal": "x"}

    monkeypatch.setattr(llm, "call_tool", _slow_summary, raising=False)
    monkeypatch.setattr(chat, "ENGINE_SUMMARY_MAX_S", 0.2)
    env.fake.answers = ["The deductible is 150 GEL."]
    t = time.monotonic()
    turn = _done(_drain(_ctx("what is my deductible?")))
    assert time.monotonic() - t < 2
    assert turn["handoff"]["reason"] == "commitment:money"
    assert turn["handoff"]["summary"] == "what is my deductible?"


def test_no_summary_call_when_the_engine_used_up_the_budget(env, monkeypatch):
    async def _never(**kw):
        raise AssertionError("a summary call was made with no time left")

    monkeypatch.setattr(llm, "call_tool", _never, raising=False)
    ctx = _ctx()
    ctx.prep_ms = int((chat.ENGINE_TURN_BUDGET_S - 1) * 1000)   # the router already used ~39 s
    env.fake.answers = ["The deductible is 150 GEL."]
    turn = _done(_drain(ctx))
    assert turn["handoff"]["recommended"] is True


def test_withhold_sends_the_hand_over_notice_instead_of_a_figure(env):
    env.fake.answers = ["The deductible is 150 GEL."]
    turn = _done(_drain(_ctx(engine=_engine(commitment_policy="withhold"))))
    assert "150" not in turn["reply"]["text"]
    assert turn["reply"]["text"].startswith(chat_prompts.handoff_notice_text("en"))
    assert turn["handoff"]["recommended"] is True and turn["scope"]["answered"] is False


def test_allow_trusts_figures_but_never_an_assurance(env):
    env.fake.answers = ["The deductible is 150 GEL.", "Don't worry, you are covered."]
    first = _done(_drain(_ctx(engine=_engine(commitment_policy="allow"))))
    assert first["handoff"]["recommended"] is False
    second = _done(_drain(_ctx(engine=_engine(commitment_policy="allow"))))
    assert second["handoff"]["recommended"] is True
    assert second["handoff"]["reason"] == "commitment:assurance"


def test_a_phrase_the_workspace_listed_hands_over(env):
    env.fake.answers = ["I will transfer you to an operator now."]
    turn = _done(_drain(_ctx(engine=_engine(handoff_phrases=["transfer you to an operator"]))))
    assert turn["handoff"]["recommended"] is True
    assert turn["handoff"]["reason"] == "engine_handoff:phrase"


def test_a_tool_call_the_workspace_listed_hands_over(env):
    env.fake.tool_calls = [{"function": {"name": "Handoff_To_Human"}}]
    turn = _done(_drain(_ctx(engine=_engine(handoff_tools=["handoff_to_human"]))))
    assert turn["handoff"]["reason"] == "engine_handoff:tool"


def test_the_path_locale_follows_the_map_then_the_default():
    s = {"default_locale": "en", "locale_map": {"ka": "ka"}}
    assert chat_engine.path_locale(s, "ka") == "ka"
    assert chat_engine.path_locale(s, "ru") == "en"
    assert chat_engine.path_locale({}, "ru") == "en"



# --------------------------------------------------------------------------- #
# The public bot when only the engine hands chats to a person (handoff_mode: engine)
def test_only_the_engine_hands_over_so_a_request_for_a_person_reaches_briano(env):
    env.fake.answers = ["Please call our hotline; I cannot transfer you from this chat."]
    events = _drain(_ctx("I want to talk to a real person",
                         engine=_engine(handoff_mode="engine")))
    done = _done(events)
    assert env.fake.asks and done["handoff"]["recommended"] is False
    assert done["reply"]["text"].startswith("Please call our hotline")


def test_only_the_engine_hands_over_so_a_figure_is_sent_without_a_person(env):
    env.fake.answers = ["Car insurance costs 48 GEL a month."]
    done = _done(_drain(_ctx("price?", engine=_engine(handoff_mode="engine",
                                                      commitment_policy="withhold"))))
    assert "48 GEL" in done["reply"]["text"] and done["handoff"]["recommended"] is False


def test_only_the_engine_hands_over_but_a_failure_still_goes_to_a_person(env):
    env.fake.errors = [briano.BrianoError(briano.TIMEOUT, "slow")]
    done = _done(_drain(_ctx("hello", engine=_engine(handoff_mode="engine"))))
    assert done["handoff"]["recommended"] is True
