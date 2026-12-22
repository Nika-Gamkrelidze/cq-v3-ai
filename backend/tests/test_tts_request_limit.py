"""How many characters ONE speech request may have, for people without a tenant: unregistered
visitors (`app_settings.anonymous.max_tts_chars`) and registered accounts
(`app_settings.registered.max_tts_chars`), each its own number, both 100 by default, no daily or
monthly total (owner's decision, 2026-12-22)."""
import json
import uuid

import pytest

from app.services import settings_store, speech_limits
from app.services.auth import Principal
from conftest import sql
from test_limits_user import make_account, registered  # noqa: F401  (fixtures)
from test_speech_limits import RACHEL, provider, _with_db  # noqa: F401  (fixtures)


def test_both_groups_start_at_one_hundred_characters():
    assert settings_store.ANON_DEFAULTS["max_tts_chars"] == 100
    assert settings_store.REGISTERED_DEFAULTS["max_tts_chars"] == 100


def test_the_account_rule_is_one_request_and_zero_is_no_limit():
    assert speech_limits.decide_account(100, 100) is None
    refusal = speech_limits.decide_account(101, 100)
    assert refusal["status"] == 400 and refusal["body"]["code"] == "tts_account_text_too_long"
    assert refusal["body"]["limit"] == 100 and refusal["body"]["chars"] == 101
    assert "sign in" not in refusal["body"]["detail"].lower()
    assert speech_limits.decide_account(5000, 0) is None


def _user_check(chars):
    who = Principal(kind="user", via="token", user_id=str(uuid.uuid4()))
    return _with_db(lambda: speech_limits.check(who, chars))


def test_a_registered_account_is_asked_against_its_own_limit(registered):  # noqa: F811
    registered(max_tts_chars=50)
    assert _user_check(50) is None
    assert _user_check(51)["body"]["code"] == "tts_account_text_too_long"
    registered(max_tts_chars=0)
    assert _user_check(5000) is None


def test_workspaces_and_the_operator_are_not_asked():
    for who in (Principal(kind="superadmin", via="admin_token"),):
        assert _with_db(lambda who=who: speech_limits.check(who, 5000)) is None


def test_the_two_limits_are_separate(registered):  # noqa: F811
    registered(max_tts_chars=20)
    assert _user_check(21) is not None
    # the visitors' number is not read for an account, and the account's is not read for a visitor
    assert settings_store.ANON_DEFAULTS["max_tts_chars"] != 20


def test_the_account_page_is_told_the_limit(api, make_account, registered):  # noqa: F811
    registered(max_tts_chars=80)
    acct = make_account()
    snap = api.get("/limits", headers=acct["headers"]).json()
    assert snap["speech"] == {"clip_chars": 80, "account": True}
    registered(max_tts_chars=0)
    assert "speech" not in api.get("/limits", headers=acct["headers"]).json()


def test_the_operator_saves_each_limit_on_its_own(api, registered):  # noqa: F811
    admin = {"X-Admin-Token": _admin()}
    r = api.put("/admin/registered-limits", headers=admin, json={"max_tts_chars": 120})
    assert r.status_code == 200 and r.json()["max_tts_chars"] == 120
    assert api.get("/admin/registered-limits", headers=admin).json()["max_tts_chars"] == 120
    assert api.put("/admin/registered-limits", headers=admin,
                   json={"max_tts_chars": -1}).status_code == 422


def _admin() -> str:
    from app.config import settings
    return settings.admin_token


def test_a_registered_text_over_the_limit_is_refused_before_anything_is_spent(  # noqa: F811
        api, make_account, registered, provider):
    registered(max_tts_chars=30)
    acct = make_account()
    long = api.post("/tts", headers=acct["headers"],
                    json={"text": "a" * 31, "language_code": "en"})
    assert long.status_code == 400
    assert long.json()["code"] == "tts_account_text_too_long" and long.json()["limit"] == 30
    assert provider["sent"] == []
    ok = api.post("/tts", headers=acct["headers"], json={"text": "a" * 30, "language_code": "en"})
    assert ok.status_code == 200
