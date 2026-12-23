"""Interactive messages from another answer engine (Briano): services/rich_reply.py and the places
that carry it — Briano's frame, `chat_engine.reply_checks`, the public bot's envelope and the
operator's test chat. Contract: docs/INTERACTIVE_MESSAGES.md. No database: Briano is the fake from
test_chat_engine.py.
"""
import asyncio
import json

import pytest

from app.services import briano, chat, chat_engine, chat_engine_store, rich_reply
from tests.test_chat_engine import FakeBriano, _ctx, _done, _drain, _engine, env  # noqa: F401


def _norm(actions, **kw):
    kw.setdefault("url_ok", lambda u: u.startswith(("https://gpi.ge", "https://cdn.gpi.ge",
                                                    "http://gpi.ge")))
    return rich_reply.normalize(actions, **kw)


# ---- choices (follow-up options / quick replies) ---------------------------------------------------
def test_choices_keep_a_label_and_the_text_a_tap_sends_back():
    r = _norm([{"type": "choices", "id": "kind", "prompt": "Which insurance?",
                "options": ["Travel", {"id": "health", "label": "Health", "value": "Health insurance"},
                            {"label": "travel"}, {"label": ""}, 7]}])
    assert r.blocks == [{"type": "choices", "id": "kind", "prompt": "Which insurance?",
                         "options": [{"label": "Travel", "value": "Travel"},
                                     {"label": "Health", "value": "Health insurance", "id": "health"}]}]
    assert r.payload() == {"version": 1, "blocks": r.blocks}


def test_choices_are_bounded_and_a_block_with_nothing_usable_is_dropped_with_a_reason():
    many = [{"label": f"Option {i}"} for i in range(30)]
    block = _norm([{"type": "choices", "options": many}]).blocks[0]
    assert len(block["options"]) == rich_reply.MAX_OPTIONS
    long = _norm([{"type": "choices", "options": [{"label": "x" * 100}]}]).blocks[0]
    assert len(long["options"][0]["label"]) == rich_reply.LABEL and long["options"][0]["label"].endswith("…")
    empty = _norm([{"type": "choices", "options": [{"label": " "}]}])
    assert empty.blocks == [] and empty.payload() is None and empty.dropped


# ---- cards (carousel, product lists) -----------------------------------------------------------------
def test_cards_keep_images_and_buttons_the_workspace_allows():
    r = _norm([{"type": "cards", "layout": "list", "items": [
        {"title": "GPI Exclusive", "subtitle": "Health", "description": "Three packages",
         "image_url": "https://cdn.gpi.ge/a.png", "image_alt": "logo",
         "buttons": [{"label": "View", "url": "https://gpi.ge/exclusive"},
                     {"label": "Ask more", "value": "Tell me more about Exclusive"},
                     {"label": "Evil", "url": "https://evil.example/x"},
                     {"label": "Third", "value": "x"}, {"label": "Fourth", "value": "y"}]}]}])
    card = r.blocks[0]["items"][0]
    assert r.blocks[0]["layout"] == "list" and card["image_url"] == "https://cdn.gpi.ge/a.png"
    # Three buttons at most; the one to a host the workspace does not allow does not count.
    assert card["buttons"] == [{"label": "View", "url": "https://gpi.ge/exclusive"},
                               {"label": "Ask more", "value": "Tell me more about Exclusive"},
                               {"label": "Third", "value": "x"}]
    assert any("link not allowed" in d for d in r.dropped)


def test_a_card_keeps_its_text_when_its_image_is_not_allowed():
    r = _norm([{"type": "cards", "items": [
        {"title": "Plain http", "image_url": "http://gpi.ge/a.png"},
        {"title": "Other host", "image_url": "https://evil.example/a.png"},
        {"title": "Script", "image_url": "javascript:alert(1)"},
        {"subtitle": "no title"}]}])
    items = r.blocks[0]["items"]
    assert [c["title"] for c in items] == ["Plain http", "Other host", "Script"]
    assert all("image_url" not in c for c in items)
    assert r.blocks[0]["layout"] == "carousel"
    assert sum("image not allowed" in d for d in r.dropped) == 3
    assert any("without a title" in d for d in r.dropped)


def test_a_product_card_carries_a_price_and_a_page_to_open():
    r = _norm([{"type": "cards", "items": [
        {"title": "Travel", "price": " from  120 ₾ ", "url": "https://gpi.ge/travel"},
        {"title": "Number", "price": 120},
        {"title": "Elsewhere", "url": "https://evil.example/x"},
        {"title": "Long", "price": "9" * 80}]}])
    travel, number, elsewhere, long = r.blocks[0]["items"]
    assert travel == {"title": "Travel", "price": "from 120 ₾", "url": "https://gpi.ge/travel"}
    assert number == {"title": "Number"} and elsewhere == {"title": "Elsewhere"}
    assert len(long["price"]) == rich_reply.PRICE
    assert any("price must be text" in d for d in r.dropped)
    assert any("'Elsewhere': link not allowed" in d for d in r.dropped)


def test_a_list_price_is_said_in_words_but_is_not_a_promise():
    cards = [{"type": "cards", "items": [{"title": "Travel", "price": "120 GEL",
                                          "url": "https://gpi.ge/travel"}]}]
    for text in ("", "Here is what fits you."):
        v = _checks(text=text, actions=cards, commitment_policy="handoff")
        assert v.hand_reason is None and v.rich["blocks"][0]["items"][0]["price"] == "120 GEL"
    assert _checks(text="", actions=cards).text.splitlines() == [
        "Travel — 120 GEL", "https://gpi.ge/travel"]
    # The same figure in the bot's own sentence still follows the workspace's policy.
    assert _checks(text="It costs 120 GEL.", actions=cards,
                   commitment_policy="handoff").hand_reason.startswith("commitment:")


# ---- links ---------------------------------------------------------------------------------------------
def test_links_must_pass_the_workspace_link_rule():
    r = _norm([{"type": "links", "links": [{"label": "Buy online", "url": "https://gpi.ge/buy"},
                                           {"label": "Bad", "url": "https://evil.example"},
                                           {"label": "", "url": "https://gpi.ge"},
                                           {"label": "Mail", "url": "mailto:a@b.ge"}]}])
    assert r.blocks == [{"type": "links", "links": [{"label": "Buy online", "url": "https://gpi.ge/buy"}]}]
    assert _norm([{"type": "links", "links": [{"label": "x", "url": "https://evil.example"}]}]).blocks == []


# ---- forms: personal data, so off until the workspace asks ---------------------------------------------
FORM = {"type": "form", "id": "claim", "title": "Report a claim", "submit_label": "Send",
        "fields": [{"key": "full_name", "label": "Full name", "type": "text", "required": True},
                   {"key": "kind", "label": "Kind", "type": "select",
                    "options": ["Car", {"label": "Home", "value": "home"}]},
                   {"key": "Bad Key", "label": "x"}, {"key": "full_name", "label": "dup"},
                   {"key": "pw", "label": "Password", "type": "password"},
                   {"key": "empty_select", "label": "Empty", "type": "select", "options": []}]}


def test_a_form_is_dropped_unless_the_workspace_switched_it_on():
    off = _norm([FORM])
    assert off.blocks == [] and any("switched off" in d for d in off.dropped)
    on = _norm([FORM], enabled_types=("form",)).blocks[0]
    assert [f["key"] for f in on["fields"]] == ["full_name", "kind"]
    assert on["fields"][0]["required"] is True and on["fields"][1]["required"] is False
    assert on["fields"][1]["options"] == [{"label": "Car", "value": "Car"},
                                          {"label": "Home", "value": "home"}]
    assert on["title"] == "Report a claim" and on["submit_label"] == "Send" and on["id"] == "claim"


# ---- the carrier: unknown, hand-over, caps, plain text -------------------------------------------------
def test_unknown_types_are_ignored_and_a_handoff_action_is_not_a_block():
    r = _norm([{"type": "handoff", "reason": "customer_requested"}, {"type": "carousel3d"},
               {"nope": 1}, "text", {"type": "choices", "options": ["A"]}])
    assert [b["type"] for b in r.blocks] == ["choices"]
    assert r.seen == ["handoff", "carousel3d", "choices"]
    assert any("carousel3d" in d for d in r.dropped) and not any("handoff" in d for d in r.dropped)
    assert _norm("not a list").blocks == [] and _norm(None).blocks == []


def test_at_most_five_blocks_and_nothing_raises():
    block = {"type": "links", "links": [{"label": "a", "url": "https://gpi.ge"}]}
    r = _norm([block] * 9)
    assert len(r.blocks) == rich_reply.MAX_BLOCKS and any("more than" in d for d in r.dropped)


def test_text_is_plain_bounded_and_free_of_control_and_bidi_characters():
    nasty = "Buy‮ now\x00\x07 <script>alert(1)</script>​"
    opt = _norm([{"type": "choices", "options": [{"label": nasty}]}]).blocks[0]["options"][0]
    assert opt["label"] == "Buy now <script>alert(1)</script>"      # kept as TEXT: a renderer must escape
    assert "‮" not in opt["label"] and "\x00" not in opt["label"]


def test_fallback_text_says_the_blocks_in_words():
    blocks = _norm([{"type": "choices", "prompt": "Which?", "options": ["A", "B"]},
                    {"type": "cards", "items": [{"title": "T", "subtitle": "S",
                                                 "buttons": [{"label": "Go", "url": "https://gpi.ge/x"}]}]},
                    {"type": "links", "links": [{"label": "Buy", "url": "https://gpi.ge/b"}]}]).blocks
    assert rich_reply.fallback_text(blocks).splitlines() == [
        "Which?", "• A", "• B", "T — S", "Go: https://gpi.ge/x", "Buy: https://gpi.ge/b"]


# ---- Briano's frame and history carry the fields ---------------------------------------------------------
def _frame(**message):
    return json.dumps({"status": "completed", "message": {
        "role": "assistant", "status": "completed", "content": ["Pick one"], **message}})


def test_the_websocket_frame_carries_actions_and_the_skip_flag():
    client = briano.BrianoClient(briano.BrianoConfig(base_url="https://a.test",
                                                     ws_base_url="wss://a.test", token="t"))
    got = client._read_frame(_frame(actions=[{"type": "choices", "options": ["A"]}],
                                    skip_ai_answer=True))
    assert got.text == "Pick one" and got.actions == [{"type": "choices", "options": ["A"]}]
    assert got.skip_ai_answer is True
    plain = client._read_frame(_frame(actions="nope", skip_ai_answer="yes"))
    assert plain.actions == [] and plain.skip_ai_answer is False


def test_an_answer_of_items_only_is_recovered_from_the_history():
    msgs = [{"role": "user", "content": ["hi"]},
            {"role": "assistant", "status": "completed", "content": [],
             "actions": [{"type": "handoff"}]}]
    got = briano.answer_after_last_user(msgs, "hi")
    assert got is not None and got.text == "" and got.actions == [{"type": "handoff"}]


# ---- reply_checks: what CQ passes on ---------------------------------------------------------------------
def _settings(**over):
    return {**chat_engine_store.effective_settings({}), "allowed_url_hosts": ["gpi.ge"], **over}


def _checks(text="Which insurance?", actions=None, skip=False, **over):
    return chat_engine.reply_checks(text, [], _settings(**over), max_chars=1200, notice="NOTICE",
                                    actions=actions, skip_ai_answer=skip)


def test_the_text_stays_and_the_blocks_ride_beside_it():
    v = _checks(actions=[{"type": "choices", "options": ["Travel", "Health"]}])
    assert v.text == "Which insurance?" and v.rich["blocks"][0]["type"] == "choices"
    assert v.hand_reason is None and v.seen == ["choices"]


def test_links_in_blocks_follow_the_same_switch_as_links_in_the_text():
    action = [{"type": "links", "links": [{"label": "Other", "url": "https://other.example/x"}]}]
    assert _checks(actions=action).rich is None
    v = _checks(actions=action, allow_all_links=True)
    assert v.rich["blocks"][0]["links"][0]["url"] == "https://other.example/x"


def test_the_workspace_chooses_which_types_reach_the_customer():
    cards = [{"type": "cards", "items": [{"title": "T"}]}]
    assert _checks(actions=cards, rich_types=["choices"]).rich is None
    assert _checks(actions=cards).rich is not None
    assert _checks(actions=[FORM]).rich is None                    # forms are off by default
    assert _checks(actions=[FORM], rich_types=["form"]).rich["blocks"][0]["type"] == "form"


def test_an_answer_of_items_only_gets_a_text_made_from_them():
    v = _checks(text="", actions=[{"type": "choices", "prompt": "Which?", "options": ["A", "B"]}])
    assert v.text == "Which?\n• A\n• B" and v.hand_reason is None and not v.empty


def test_a_handoff_action_hands_the_chat_over_in_both_modes():
    for mode in ("cq", "engine"):
        v = _checks(text="I will connect you with a colleague.", actions=[{"type": "handoff"}],
                    handoff_mode=mode)
        assert v.hand_reason == "engine_handoff:action" and v.text.startswith("I will connect")
    silent = _checks(text="", actions=[{"type": "handoff"}])
    assert silent.hand_reason == "engine_handoff:action" and silent.text == "NOTICE" and not silent.empty
    assert _checks(text="", actions=[]).empty                        # nothing at all is a failure


def test_which_action_types_mean_a_hand_over_is_the_workspace_s_list():
    other = [{"type": "transfer_to_human"}]
    assert _checks(actions=other).hand_reason is None
    assert _checks(actions=other, handoff_actions=["transfer_to_human"]).hand_reason == \
        "engine_handoff:action"
    assert _checks(actions=[{"type": "handoff"}], handoff_actions=["transfer_to_human"]).hand_reason is None


def test_the_skip_flag_hands_over_only_when_the_workspace_says_it_means_that():
    assert _checks(skip=True).hand_reason is None
    assert _checks(skip=True, handoff_on_skip=True).hand_reason == "engine_handoff:skip"


def test_a_withheld_reply_takes_its_items_with_it():
    v = _checks(text="It costs 80 GEL.", commitment_policy="withhold",
                actions=[{"type": "choices", "options": ["Buy"]}])
    assert v.text == "NOTICE" and v.rich is None


def test_the_settings_are_validated():
    ok = chat_engine_store.validate_settings({"rich_types": ["Choices", "form", "choices"],
                                              "handoff_actions": ["Handoff", "transfer_to_human"],
                                              "handoff_on_skip": True})
    assert ok == {"rich_types": ["choices", "form"], "handoff_actions": ["handoff", "transfer_to_human"],
                  "handoff_on_skip": True}
    for bad in ({"rich_types": ["carousel3d"]}, {"rich_types": "choices"},
                {"handoff_actions": ["not valid"]}, {"handoff_on_skip": "yes"}):
        with pytest.raises(ValueError):
            chat_engine_store.validate_settings(bad)
    d = chat_engine_store.SETTINGS_DEFAULTS
    assert d["rich_types"] == ["choices", "cards", "links"] and d["handoff_actions"] == ["handoff"]
    assert d["handoff_on_skip"] is False


# ---- the public bot's envelope and the test chat -----------------------------------------------------------
def test_the_envelope_carries_rich_beside_the_text(env):  # noqa: F811
    env.fake.answers = ["Which insurance do you need?"]
    env.fake.actions = [{"type": "choices", "id": "kind", "options": ["Travel", "Health"]}]
    reply = _done(_drain(_ctx()))["reply"]
    assert reply["text"].startswith("Which insurance do you need?")
    assert reply["rich"]["version"] == 1 and reply["rich"]["blocks"][0]["options"][0]["label"] == "Travel"


def test_an_ordinary_answer_has_no_rich_key_at_all(env):  # noqa: F811
    assert "rich" not in _done(_drain(_ctx()))["reply"]


def test_a_handoff_action_reaches_the_envelope_as_a_handoff(env):  # noqa: F811
    env.fake.answers = ["I will connect you with a colleague."]
    env.fake.actions = [{"type": "handoff", "reason": "customer_requested"}]
    done = _done(_drain(_ctx("I want a person", engine=_engine(handoff_mode="engine"))))
    assert done["handoff"]["recommended"] is True
    assert done["handoff"]["reason"] == "engine_handoff:action"
    assert done["reply"]["text"].startswith("I will connect you")


def test_the_test_chat_shows_what_cq_understood_and_what_it_dropped(env):  # noqa: F811
    env.fake.actions = [{"type": "choices", "options": ["A"]}, {"type": "carousel3d"}]
    out = asyncio.run(chat.preview_engine({}, _engine(), "hi", thread_id=None, locale="en",
                                          replied_before=False))
    assert out["rich"]["blocks"][0]["type"] == "choices"
    assert out["actions_seen"] == ["choices", "carousel3d"]
    assert any("carousel3d" in d for d in out["dropped"])
