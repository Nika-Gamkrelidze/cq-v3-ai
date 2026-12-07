"""The BOT tab's test chat for another answer engine (Briano), and "keep every link".

`chat.preview_engine` (what the operator sees), `chat_engine.try_answer` (the engine call with the
thread kept by the browser), `chat_engine.reply_checks` (the one rule the public bot and the test
chat share) and the `allow_all_links` setting. No database: Briano is the fake client from
test_chat_engine.py and nothing here may write a conversation or a usage row.
"""
import asyncio

import pytest

from app.services import briano, chat, chat_engine, chat_engine_store, llm

from tests.test_chat_engine import DISCLOSURE, TOKEN, FakeBriano, _engine

CFG = {"autopilot_enabled": False,
       "settings": {"disclosure": {"en": DISCLOSURE}, "disclosure_mode": "first"}}


@pytest.fixture
def fake(monkeypatch):
    f = FakeBriano()
    monkeypatch.setattr(chat_engine, "client_factory", lambda engine: f)

    def _no_usage(**kw):
        raise AssertionError("the test chat recorded a usage row")

    async def _no_store(*a, **kw):
        raise AssertionError("the test chat touched the conversation tables")

    monkeypatch.setattr(llm, "record_usage", _no_usage)
    for name in ("get_thread", "save_thread", "mark_engine"):
        monkeypatch.setattr(chat_engine_store, name, _no_store)
    return f


def _preview(text, *, engine=None, cfg=None, thread_id=None, replied_before=False):
    return asyncio.run(chat.preview_engine(
        cfg if cfg is not None else CFG, engine if engine is not None else _engine(), text,
        thread_id=thread_id, locale="en", replied_before=replied_before))


# --------------------------------------------------------------------------- #
# The test chat shows what the customer would read
def test_the_reply_carries_the_disclosure_on_the_first_answer_only(fake):
    first = _preview("what does my travel policy cover?")
    assert first["reply"].startswith("Your travel policy covers")
    assert first["reply"].endswith(DISCLOSURE)
    assert first["answered"] is True and first["handoff"] == {"recommended": False, "reason": None}
    again = _preview("and abroad?", thread_id=first["thread_id"], replied_before=True)
    assert DISCLOSURE not in again["reply"]


def test_the_thread_comes_back_and_is_reused(fake):
    first = _preview("hello")
    assert first["thread_id"] == "thr_1" and fake.threads == 1
    _preview("next", thread_id=first["thread_id"])
    assert fake.threads == 1 and fake.asks[-1][1] == "thr_1"


def test_asking_for_a_person_is_answered_by_cq_without_asking_briano(fake):
    out = _preview("I want to talk to a real person")
    assert fake.asks == []
    assert out["handoff"]["recommended"] and out["handoff"]["reason"].startswith("escalation:")
    assert out["engine_ms"] is None


def test_a_figure_shows_the_hand_over_the_customer_would_get(fake):
    fake.answers = ["Car insurance starts from 2% of the car's value."]
    out = _preview("how much is car insurance?")
    assert out["reply"].startswith("Car insurance starts from 2%")
    assert out["handoff"] == {"recommended": True, "reason": "commitment:percentage"}


def test_withhold_shows_the_notice_and_keeps_briano_s_text_for_the_operator(fake):
    fake.answers = ["It costs 80 GEL a month."]
    out = _preview("price?", engine=_engine(commitment_policy="withhold"))
    assert "80 GEL" not in out["reply"]
    assert out["original"] == "It costs 80 GEL a month." and out["answered"] is False


def test_a_briano_failure_is_shown_with_its_reason_and_the_token_never_appears(fake):
    fake.errors = [briano.BrianoError(briano.TIMEOUT, f"no answer, token={TOKEN}")]
    out = _preview("hello")
    assert out["handoff"]["reason"] == "engine_timeout" and out["error"]["code"] == "timeout"
    assert TOKEN not in repr(out)
    # A timeout may leave an answer in flight: the next message starts a new thread.
    assert out["thread_id"] is None


def test_a_refused_message_keeps_its_thread(fake):
    fake.errors = [briano.BrianoError(briano.RATE_LIMITED, "slow down")]
    out = _preview("hello", thread_id="thr_keep")
    assert out["thread_id"] == "thr_keep"


def test_a_thread_briano_forgot_is_replaced_once(fake):
    fake.errors = [briano.BrianoError(briano.THREAD_GONE, "thread do not have provider")]
    out = _preview("hello", thread_id="thr_old")
    assert out["answered"] and out["thread_id"] == "thr_1"


def test_no_saved_engine_is_a_clear_result_not_a_crash(fake):
    out = asyncio.run(chat.preview_engine(CFG, None, "hello", thread_id=None, locale="en",
                                          replied_before=False))
    assert out["error"]["code"] == chat_engine.CONFIG and out["handoff"]["recommended"]


def test_the_test_chat_and_the_public_bot_share_one_rule():
    settings = {**chat_engine_store.effective_settings({}), "commitment_policy": "allow"}
    v = chat_engine.reply_checks("You are covered for this.", [], settings,
                                 max_chars=1200, notice="N")
    assert v.hand_reason == "commitment:assurance" and v.answered is True
    empty = chat_engine.reply_checks("![x](https://a.b/c.png)", [], settings,
                                     max_chars=1200, notice="N")
    assert empty.empty and empty.text == "N"


# --------------------------------------------------------------------------- #
# "Keep every link Briano sends"
def test_every_http_link_survives_with_allow_all_links():
    text = ("Buy [online](https://mygpi.ge/ka-GE/travel) or see https://gpi.ge/x and "
            "www.partner.example/page.")
    out = chat_engine.clean_reply(text, allowed_hosts=[], max_chars=2000, allow_all_links=True)
    assert "online (https://mygpi.ge/ka-GE/travel)" in out
    assert "https://gpi.ge/x" in out and "www.partner.example/page" in out


def test_allow_all_links_still_drops_scripts_credentials_and_images():
    text = ("[click](javascript:alert(1)) [me](https://user:pw@evil.example/) "
            "![logo](https://cdn.example/logo.png) [mail](mailto:a@b.ge)")
    out = chat_engine.clean_reply(text, allowed_hosts=[], max_chars=2000, allow_all_links=True)
    assert "javascript" not in out and "user:pw" not in out and "logo.png" not in out
    assert "mailto" not in out and "click" in out and "mail" in out


def test_allow_all_links_reaches_the_public_bot_through_the_shared_rule():
    settings = {**chat_engine_store.effective_settings({}), "allow_all_links": True}
    v = chat_engine.reply_checks("See https://mygpi.ge/buy", [], settings,
                                 max_chars=1200, notice="N")
    assert "https://mygpi.ge/buy" in v.text


def test_allow_all_links_is_off_by_default_and_must_be_a_boolean():
    assert chat_engine_store.SETTINGS_DEFAULTS["allow_all_links"] is False
    assert chat_engine_store.validate_settings({"allow_all_links": True}) == {"allow_all_links": True}
    with pytest.raises(ValueError):
        chat_engine_store.validate_settings({"allow_all_links": "yes"})


# --------------------------------------------------------------------------- #
# "Only Briano hands the chat to a person" (handoff_mode: engine)
ONLY_BRIANO = {"handoff_mode": "engine"}


def test_only_briano_asking_for_a_person_goes_to_briano_not_to_a_person(fake):
    fake.answers = ["I cannot transfer you from this chat; please call 032 2 505 111."]
    out = _preview("I want to talk to a real person", engine=_engine(**ONLY_BRIANO))
    assert fake.asks and out["handoff"] == {"recommended": False, "reason": None}
    assert out["reply"].startswith("I cannot transfer you")


def test_only_briano_figures_and_promises_do_not_hand_over(fake):
    fake.answers = ["From 80 GEL a month, 2% a year, and you are covered abroad."]
    for policy in ("handoff", "withhold", "allow"):
        out = _preview("price?", engine=_engine(commitment_policy=policy, **ONLY_BRIANO))
        assert out["handoff"]["recommended"] is False and "80 GEL" in out["reply"], policy


def test_only_briano_its_listed_phrase_or_tool_still_hands_over(fake):
    fake.answers = ["Let me connect you with an operator."]
    out = _preview("help", engine=_engine(handoff_phrases=["connect you with an operator"],
                                          **ONLY_BRIANO))
    assert out["handoff"] == {"recommended": True, "reason": "engine_handoff:phrase"}
    fake.tool_calls = [{"type": "function_call", "function": {"name": "transfer_to_human"}}]
    fake.answers = ["One moment."]
    out = _preview("help", engine=_engine(handoff_tools=["transfer_to_human"], **ONLY_BRIANO))
    assert out["handoff"]["reason"] == "engine_handoff:tool"
    assert out["tool_names"] == ["transfer_to_human"]


def test_only_briano_a_briano_failure_still_hands_over(fake):
    fake.errors = [briano.BrianoError(briano.TIMEOUT, "slow")]
    out = _preview("hello", engine=_engine(**ONLY_BRIANO))
    assert out["handoff"] == {"recommended": True, "reason": "engine_timeout"}


def test_handoff_mode_is_cq_by_default_and_validated():
    assert chat_engine_store.SETTINGS_DEFAULTS["handoff_mode"] == "cq"
    assert chat_engine_store.validate_settings({"handoff_mode": "Engine"}) == {"handoff_mode": "engine"}
    with pytest.raises(ValueError):
        chat_engine_store.validate_settings({"handoff_mode": "both"})
