"""The answer-engine settings (services/chat_engine_store.py): validation, defaults, and the
static tenant-scoping guard. No database."""
from pathlib import Path

import pytest

import test_chat_store_sql as guard
from app.services import chat_engine_store as store

STORE = Path(__file__).resolve().parent.parent / "app" / "services" / "chat_engine_store.py"


def test_every_statement_in_the_engine_store_names_client_id(monkeypatch):
    """The same guard chat_store.py has, pointed at this module: every query is tenant-scoped."""
    monkeypatch.setattr(guard, "STORE", STORE)
    calls = guard._query_calls()
    assert calls, "no queries found — the guard would be vacuous"
    for func, line, sql in calls:
        assert sql is not None, f"{func} line {line}: SQL is not a readable literal"
        assert "client_id" in sql, f"{func} line {line}: statement without client_id"


@pytest.mark.parametrize("url", ["https://api.briano.ai", "https://api.briano.ai/v1/",
                                 "http://localhost:8099"])
def test_rest_urls_that_are_accepted(url):
    assert store.validate_base_url(url, field="base_url", schemes=("https", "http")) == \
        url.rstrip("/")


@pytest.mark.parametrize("url", ["", "ftp://x.ai", "http://api.briano.ai", "https://u:p@x.ai",
                                 "https://x.ai/?token=1", "api.briano.ai"])
def test_rest_urls_that_are_refused(url):
    with pytest.raises(ValueError):
        store.validate_base_url(url, field="base_url", schemes=("https", "http"))


def test_websocket_urls_need_wss_except_on_localhost():
    assert store.validate_base_url("wss://ws.briano.ai", field="w", schemes=("wss", "ws"))
    assert store.validate_base_url("ws://127.0.0.1:9", field="w", schemes=("wss", "ws"))
    with pytest.raises(ValueError):
        store.validate_base_url("ws://ws.briano.ai", field="w", schemes=("wss", "ws"))


def test_settings_are_checked_key_by_key():
    ok = store.validate_settings({
        "timeout_s": 30, "thread_ttl_hours": 12, "default_locale": "en",
        "locale_map": {"KA": "ka", "ru": ""}, "commitment_policy": "Allow",
        "allowed_url_hosts": ["www.Insurer.ge", "insurer.ge", "claims.insurer.ge"],
        "handoff_phrases": [" operator ", ""], "model_label": "briano-cx"})
    assert ok["locale_map"] == {"ka": "ka"}
    assert ok["commitment_policy"] == "allow"
    assert ok["allowed_url_hosts"] == ["insurer.ge", "claims.insurer.ge"]
    assert ok["handoff_phrases"] == ["operator"]


@pytest.mark.parametrize("bad", [
    {"timeout_s": 60},                     # beyond CQ Chat's 45 s wait
    {"timeout_s": True},
    {"thread_ttl_hours": 48},              # Briano keeps threads ~24 h
    {"commitment_policy": "maybe"},
    {"allowed_url_hosts": ["10.0.0.1"]},
    {"allowed_url_hosts": ["not a host"]},
    {"locale_map": {"de": "de"}},
    {"search_type": "bm25"},
    {"timeot_s": 30},                      # a typo must not silently keep the default
])
def test_settings_that_are_refused(bad):
    with pytest.raises(ValueError):
        store.validate_settings(bad)


def test_effective_settings_fill_every_default():
    eff = store.effective_settings('{"timeout_s": 20}')
    assert eff["timeout_s"] == 20
    assert eff["commitment_policy"] == "handoff"
    assert eff["allowed_url_hosts"] == []


def test_the_console_description_never_carries_a_token():
    row = {"engine": "briano", "enabled": True, "base_url": "https://a.ai",
           "ws_base_url": "wss://a.ai", "provider": "p", "token_enc": "enc:v1:SEALED",
           "token_hint": "9f8e", "settings": "{}", "updated_at": None, "updated_by": "x"}
    out = store._describe(row)
    assert out["token_set"] is True and out["token_hint"] == "9f8e"
    assert "SEALED" not in str(out) and "token_enc" not in out
