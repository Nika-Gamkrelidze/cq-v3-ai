"""Visitors (2026-12-10): what one address may cost, the operator's rule for it, the address
on usage rows and accounts, sign-in history, and the 90-day erase.

What is pinned, and from which direction:

  * pure: the spellings an address is stored under, what a rule may hold, how a cap is read;
  * `limits.reserve / check / require_feature / snapshot` directly, as an anonymous principal
    on a pool bound to the test's loop (`_with_db`; no keyless test can reach an anonymous
    metered route over HTTP — TTS needs ElevenLabs, the converter ffmpeg);
  * over HTTP: the console's routes (superadmin only), sign-up and sign-in, `/limits`,
    and the usage report's address filter.

No model is called. Every address is minted per test from the IPv6 documentation range and
every row it caused is deleted afterwards; the anonymous settings are pinned and restored.
"""
import asyncio
import inspect
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from app.config import settings
from app.services import attribution, auth, limits, llm, settings_store, usage, visitors
from app.services.auth import Principal
from conftest import sql  # loop-independent SQL; see its module docstring

ADMIN = {"X-Admin-Token": settings.admin_token}
ANON_PIN = {
    "enabled": True, "max_analyses_per_day": 3, "max_audio_mb": 10, "max_tts_per_day": 2,
    "max_conversions_per_day": 60, "max_tokens_per_day": 0, "max_usd_per_day": 0,
    "max_usd_total_per_day": 0, "features": {"analyze": True, "tts": True, "kb": False},
}
SPENT = "Daily anonymous limit reached. Sign in to continue."
POOL_SPENT = "Free use without an account is used up for today. Sign in to continue."
BLOCKED = "Access without an account is blocked for your network address."


def _with_db(coro_factory):
    """Run `coro_factory()` with an asyncpg pool bound to THIS loop, restoring the app's pool
    afterwards (it lives in the TestClient portal thread and cannot be awaited here)."""
    from app import db

    async def _run():
        prev = db._pool
        await db.connect()
        try:
            return await coro_factory()
        finally:
            await db.disconnect()
            db._pool = prev
    return asyncio.run(_run())


def _anon(ip: str) -> Principal:
    return Principal(kind="anonymous", via="none", anon_key=ip)


def _reserve(ip: str, kind: str = "tts", size: int = 0):
    return _with_db(lambda: limits.reserve(_anon(ip), kind, size))


def _refusal(fn) -> HTTPException:
    with pytest.raises(HTTPException) as exc:
        fn()
    return exc.value


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture
def anon_cfg(api):
    """Pin `app_settings.anonymous`; hand back a setter; restore what was there."""
    key = settings_store.ANON_KEY
    prev = sql(lambda c: c.fetchval("SELECT value FROM app_settings WHERE key = $1", key))

    def _set(**patch) -> dict:
        cfg = {**ANON_PIN, **patch}
        sql(lambda c: c.execute(
            "INSERT INTO app_settings (key, value, updated_at) VALUES ($1, $2::jsonb, now()) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
            key, json.dumps(cfg)))
        return cfg

    _set()
    yield _set
    if prev is None:
        sql(lambda c: c.execute("DELETE FROM app_settings WHERE key = $1", key))
    else:
        sql(lambda c: c.execute("UPDATE app_settings SET value = $2::jsonb WHERE key = $1",
                                key, prev))


@pytest.fixture
def mint(api):
    """Fresh addresses from 2001:db8::/32 (documentation, never a real visitor) sharing one
    random prefix per test, so a list can be searched down to this test's own rows."""
    # Each group starts with a non-zero digit: an address is stored in its shortest spelling
    # (`0a1b` becomes `a1b`), and the prefix has to survive that to be searchable.
    def group() -> str:
        return f"{(uuid.uuid4().int & 0xEFFF) | 0x1000:x}"
    prefix = f"2001:db8:{group()}:{group()}"
    made: list[str] = []

    def _mint() -> str:
        ip = visitors.norm_ip(f"{prefix}::{len(made) + 1:x}")
        made.append(ip)
        return ip

    _mint.prefix = prefix
    yield _mint

    async def _cleanup(conn):
        await conn.execute("DELETE FROM llm_usage WHERE client_ip = ANY($1::text[])", made)
        await conn.execute("DELETE FROM anon_usage WHERE anon_key = ANY($1::text[])", made)
        await conn.execute("DELETE FROM anon_ip_rules WHERE ip = ANY($1::text[])", made)
        await conn.execute("DELETE FROM usage_counters WHERE scope_key = ANY($1::text[])",
                           [f"anon:{i}" for i in made])
        ids = [r["id"] for r in await conn.fetch(
            "SELECT id FROM app_users WHERE signup_ip = ANY($1::text[]) "
            "OR email LIKE 'cq-vistest-%@example.test'", made)]
        await conn.execute("DELETE FROM user_logins WHERE user_id = ANY($1::uuid[]) "
                           "OR ip = ANY($2::text[])", ids, made)
        await conn.execute("DELETE FROM llm_usage WHERE actor = ANY($1::text[])",
                           [f"user:{i}" for i in ids])
        await conn.execute("DELETE FROM app_users WHERE id = ANY($1::uuid[])", ids)
    if made:
        sql(_cleanup)


def _spend(ip: str | None, *, tokens: int = 0, actor: str = "anonymous", model: str = "vis-model",
           provider: str = "vis-provider", ago: timedelta = timedelta(0), ok: bool = True,
           feature: str = "vis_test") -> None:
    """One AI call's usage row, as `llm._write_usage` would have written it."""
    sql(lambda c: c.execute(
        """INSERT INTO llm_usage (feature, model, input_tokens, latency_ms, ok, actor, provider,
                                  capability, client_ip, created_at)
           VALUES ($1, $2, $3, 1, $4, $5, $6, 'llm', $7, $8)""",
        feature, model, tokens, ok, actor, provider, ip, datetime.now(timezone.utc) - ago))


@pytest.fixture
def priced():
    """A model that costs $3 per million input tokens, under a provider of its own, so a usage
    row for it has a real `cost_usd` (the costing trigger sets it on insert)."""
    provider, model = f"visprov-{uuid.uuid4().hex[:8]}", f"vismodel-{uuid.uuid4().hex[:8]}"
    sql(lambda c: c.execute(
        """INSERT INTO ai_prices (provider, model, effective_from, input_per_mtok,
                                  output_per_mtok, created_by)
           VALUES ($1, $2, now() - interval '200 days', 3, 15, 'test')""", provider, model))
    yield {"provider": provider, "model": model}
    sql(lambda c: c.execute("DELETE FROM llm_usage WHERE provider = $1", provider))
    sql(lambda c: c.execute("DELETE FROM ai_prices WHERE provider = $1", provider))


def _rule(api, ip: str, **body):
    return api.put(f"/admin/anonymous/ip-rules/{ip}", json=body, headers=ADMIN)


# ---------------------------------------------------------------------------
# Pure
# ---------------------------------------------------------------------------
def test_an_address_has_one_spelling():
    assert visitors.norm_ip(" 2001:DB8::0001 ") == "2001:db8::1"
    assert visitors.norm_ip("203.0.113.7") == "203.0.113.7"
    assert visitors.norm_ip("fe80::1%eth0") == "fe80::1"
    # Not an address: unchanged, so a lookup with it simply finds no rule.
    assert visitors.norm_ip("testclient") == "testclient"
    assert visitors.norm_ip(None) == ""


@pytest.mark.parametrize("bad", ["", "office", "203.0.113.0/24", "203.0.113", "1.2.3.4, 5.6.7.8"])
def test_a_rule_is_for_one_real_address(bad):
    with pytest.raises(visitors.RuleError):
        visitors.clean_ip(bad)
    assert visitors.clean_ip("2001:DB8::A") == "2001:db8::a"


def test_rule_limits_keep_only_what_the_operator_set():
    out = visitors.clean_rule_limits({
        "max_tts_per_day": 5, "max_analyses_per_day": 0, "max_usd_per_day": 1.25,
        "max_tokens_per_day": None, "max_audio_mb": ""})
    assert out == {"max_tts_per_day": 5, "max_analyses_per_day": 0, "max_usd_per_day": 1.25}
    assert visitors.clean_rule_limits(None) == {}


@pytest.mark.parametrize("limits_in", [
    {"max_usd_total_per_day": 5},          # the all-visitors total is not a per-address value
    {"enabled": False},
    {"max_tts_per_day": -1},
    {"max_tts_per_day": 2.5},              # counts are whole
    {"max_tts_per_day": True},
    {"max_tts_per_day": "7"},
    ["max_tts_per_day"],
])
def test_a_rule_limit_the_limiter_could_not_read_is_refused(limits_in):
    with pytest.raises(visitors.RuleError):
        visitors.clean_rule_limits(limits_in)


@pytest.mark.parametrize("raw, expected", [
    (None, 0.0), ("", 0.0), (0, 0.0), (5, 5.0), ("2.5", 2.5), (-3, 0.0), ("abc", 0.0),
    (True, 0.0),
])
def test_a_spend_cap_is_a_number_or_off(raw, expected):
    assert limits._cap(raw) == expected


def test_an_address_takes_its_own_values_and_nothing_else():
    cfg = {"max_tts_per_day": 10, "max_usd_total_per_day": 50, "enabled": True}
    rule = {"blocked": False, "limits": {"max_tts_per_day": 0, "max_usd_total_per_day": 999,
                                         "enabled": False}}
    eff = limits._with_rule(cfg, rule)
    assert eff == {"max_tts_per_day": 0, "max_usd_total_per_day": 50, "enabled": True}
    assert limits._with_rule(cfg, None) is cfg
    assert limits._with_rule(cfg, {"blocked": True, "limits": {}}) is cfg


def test_the_period_is_one_of_the_offered_ones():
    assert [visitors.period_days(d) for d in (1, "7", 30, 90)] == [1, 7, 30, 90]
    assert visitors.period_days(365) == visitors.DEFAULT_PERIOD
    assert visitors.period_days("x") == visitors.DEFAULT_PERIOD


def test_every_request_publishes_its_address():
    """`resolve_principal` is the one place a request's address reaches the usage rows."""
    src = inspect.getsource(auth.resolve_principal)
    assert "attribution.set_ip(client_ip(request))" in src
    # Before the first credential check, so a refused credential cannot skip it.
    assert src.index("attribution.set_ip") < src.index("Credential exclusivity")


# ---------------------------------------------------------------------------
# The console's routes are the operator's alone
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("method, path", [
    ("get", "/admin/anonymous/visitors"),
    ("get", "/admin/anonymous/ip-rules"),
    ("get", "/admin/anonymous/speech-rate"),
    ("put", "/admin/anonymous/ip-rules/203.0.113.7"),
    ("delete", "/admin/anonymous/ip-rules/203.0.113.7"),
    ("get", f"/admin/users/{uuid.uuid4()}/logins"),
])
def test_visitor_routes_are_superadmin_only(api, seed, method, path):
    kw = {"json": {"blocked": True}} if method == "put" else {}
    assert getattr(api, method)(path, **kw).status_code == 401
    tenant = {"X-API-Key": seed["a"]["api_key"]}
    assert getattr(api, method)(path, headers=tenant, **kw).status_code == 401
    assert sql(lambda c: c.fetchval(
        "SELECT count(*) FROM anon_ip_rules WHERE ip = '203.0.113.7'")) == 0


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------
def test_a_blocked_address_is_refused_at_every_door(api, anon_cfg, mint):
    ip, other = mint(), mint()
    r = _rule(api, ip.upper(), blocked=True, note="  abuse  ")
    assert r.status_code == 200, r.text
    assert r.json()["ip"] == ip and r.json()["blocked"] is True and r.json()["note"] == "abuse"

    for call in (lambda: _reserve(ip, "tts"),
                 lambda: _with_db(lambda: limits.check(_anon(ip), "conversions")),
                 lambda: _with_db(lambda: limits.require_feature(_anon(ip), "score"))):
        exc = _refusal(call)
        assert exc.status_code == 403 and exc.detail == BLOCKED
    # Nothing was counted for a refused caller.
    assert sql(lambda c: c.fetchval(
        "SELECT count(*) FROM anon_usage WHERE anon_key = $1", ip)) == 0

    # The public page learns it from the banner's own shape, not from a broken request.
    snap = api.get("/limits", headers={"X-Real-IP": ip}).json()
    assert snap["anonymous"] is True and snap["enabled"] is False and snap["blocked"] is True
    # A blocked address cannot mint itself an account either.
    r = api.post("/auth/register", headers={"X-Real-IP": ip},
                 json={"email": f"cq-vistest-{uuid.uuid4().hex[:8]}@example.test",
                       "password": "long-enough-pw"})
    assert r.status_code == 403

    # The neighbour is untouched, and removing the rule lets the address back in.
    _reserve(other, "tts")
    assert "blocked" not in api.get("/limits", headers={"X-Real-IP": other}).json()
    assert api.delete(f"/admin/anonymous/ip-rules/{ip}", headers=ADMIN).status_code == 200
    _reserve(ip, "tts")
    assert api.delete(f"/admin/anonymous/ip-rules/{ip}", headers=ADMIN).status_code == 404


def test_an_address_with_its_own_limits_gets_them(api, anon_cfg, mint):
    ip, other = mint(), mint()
    assert _rule(api, ip, limits={"max_tts_per_day": 3, "max_audio_mb": 1}).status_code == 200

    for _ in range(3):
        _reserve(ip, "tts")
    assert _refusal(lambda: _reserve(ip, "tts")).status_code == 429
    for _ in range(2):                       # the tier's 2
        _reserve(other, "tts")
    assert _refusal(lambda: _reserve(other, "tts")).status_code == 429

    # The size cap is the address's own too; the tier's 10 MB applies to everyone else.
    two_mb = 2 * 1024 * 1024
    assert _refusal(lambda: _reserve(ip, "analyses", two_mb)).status_code == 413
    _reserve(other, "analyses", two_mb)

    snap = api.get("/limits", headers={"X-Real-IP": ip}).json()
    assert snap["max_tts_per_day"] == 3 and snap["max_audio_mb"] == 1
    assert snap["remaining"]["tts"] == 0 and snap["enabled"] is True

    # 0 = no cap for this address; the whole blob is replaced, so the size cap is gone.
    assert _rule(api, ip, limits={"max_tts_per_day": 0}).status_code == 200
    for _ in range(4):
        _reserve(ip, "tts")
    assert api.get("/limits", headers={"X-Real-IP": ip}).json()["max_audio_mb"] == 10

    rules = api.get("/admin/anonymous/ip-rules", headers=ADMIN).json()
    mine = [r for r in rules["rules"] if r["ip"] == ip]
    assert mine and mine[0]["limits"] == {"max_tts_per_day": 0} and mine[0]["blocked"] is False
    assert set(rules["limit_keys"]) == set(visitors.RULE_LIMIT_KEYS)


@pytest.mark.parametrize("ip, body", [
    ("203.0.113.9", {"blocked": False}),                               # says nothing
    ("203.0.113.9", {"blocked": False, "limits": {"max_tts_per_day": None}}),
    ("203.0.113.9", {"limits": {"max_usd_total_per_day": 5}}),         # not a per-address value
    ("203.0.113.9", {"limits": {"max_tts_per_day": -2}}),
    ("not-an-address", {"blocked": True}),
    ("203.0.113.0/24", {"blocked": True}),
])
def test_a_rule_that_cannot_work_is_refused_in_words(api, ip, body):
    r = _rule(api, ip, **body)
    assert r.status_code == 400 and r.json()["detail"]
    assert sql(lambda c: c.fetchval(
        "SELECT count(*) FROM anon_ip_rules WHERE ip = '203.0.113.9'")) == 0


# ---------------------------------------------------------------------------
# Spend caps
# ---------------------------------------------------------------------------
def test_a_token_cap_stops_the_address_that_spent_it(api, anon_cfg, mint):
    ip, other = mint(), mint()
    anon_cfg(max_tokens_per_day=1000, max_tts_per_day=0)
    _spend(ip, tokens=999)
    _spend(ip, tokens=5000, ago=timedelta(days=1, hours=1))    # yesterday does not count
    _spend(ip, tokens=5000, actor="user:" + str(uuid.uuid4())) # an account on the same address
    _reserve(ip, "tts")
    _spend(ip, tokens=1)                                        # now exactly at the cap
    exc = _refusal(lambda: _reserve(ip, "tts"))
    assert exc.status_code == 429 and exc.detail == SPENT
    assert _refusal(lambda: _with_db(lambda: limits.check(_anon(ip), "tts"))).detail == SPENT
    assert _refusal(lambda: _with_db(
        lambda: limits.require_feature(_anon(ip), "score"))).detail == SPENT
    _reserve(other, "tts")                                      # somebody else's allowance

    # An address with its own, larger cap is let through again; with 0, always.
    assert _rule(api, ip, limits={"max_tokens_per_day": 2000}).status_code == 200
    _reserve(ip, "tts")
    _spend(ip, tokens=5000)
    assert _refusal(lambda: _reserve(ip, "tts")).detail == SPENT
    assert _rule(api, ip, limits={"max_tokens_per_day": 0}).status_code == 200
    _reserve(ip, "tts")


def test_a_dollar_cap_reads_the_cost_of_the_calls(api, anon_cfg, mint, priced):
    ip = mint()
    anon_cfg(max_usd_per_day=5, max_tts_per_day=0)
    _spend(ip, tokens=1_000_000, **priced)            # $3
    assert _with_db(lambda: visitors.spend_today(ip)) == (1_000_000, pytest.approx(3.0))
    _reserve(ip, "tts")
    # A call with no price adds tokens and no dollars, as everywhere on /usage.
    _spend(ip, tokens=9_000_000, model="vis-unpriced", provider="vis-noprice")
    _reserve(ip, "tts")
    _spend(ip, tokens=700_000, **priced)              # $5.10 in all
    exc = _refusal(lambda: _reserve(ip, "tts"))
    assert exc.status_code == 429 and exc.detail == SPENT


def test_the_total_cap_closes_anonymous_use_for_everyone(api, anon_cfg, mint, priced):
    a, b = mint(), mint()
    before = _with_db(visitors.spend_today_all)
    anon_cfg(max_usd_total_per_day=before + 5, max_tts_per_day=0)
    _spend(a, tokens=1_000_000, **priced)             # +$3
    _reserve(b, "tts")
    _spend(a, tokens=1_000_000, **priced)             # +$6: over
    for ip in (a, b):
        exc = _refusal(lambda: _reserve(ip, "tts"))
        assert exc.status_code == 429 and exc.detail == POOL_SPENT
    # An address's own generous limits do not lift the total: it is everyone's ceiling.
    assert _rule(api, b, limits={"max_usd_per_day": 0, "max_tokens_per_day": 0}).status_code == 200
    assert _refusal(lambda: _reserve(b, "tts")).detail == POOL_SPENT
    # A signed-in caller is not an anonymous visitor.
    _with_db(lambda: limits.reserve(Principal(kind="superadmin", role="superadmin", via="admin"),
                                    "tts"))


def test_the_caps_are_settings_the_console_can_save(api, anon_cfg):
    r = api.put("/admin/anonymous-limits", headers=ADMIN, json={
        "max_conversions_per_day": 12, "max_tokens_per_day": 50000,
        "max_usd_per_day": 0.75, "max_usd_total_per_day": 20})
    assert r.status_code == 200, r.text
    got = api.get("/admin/anonymous-limits", headers=ADMIN).json()
    assert (got["max_conversions_per_day"], got["max_tokens_per_day"],
            got["max_usd_per_day"], got["max_usd_total_per_day"]) == (12, 50000, 0.75, 20)
    assert got["max_tts_per_day"] == ANON_PIN["max_tts_per_day"]        # untouched
    assert api.put("/admin/anonymous-limits", headers=ADMIN,
                   json={"max_usd_per_day": -1}).status_code == 422
    # The defaults: the converter keeps its old built-in 60, the spend caps start off.
    d = settings_store.ANON_DEFAULTS
    assert (d["max_conversions_per_day"], d["max_tokens_per_day"], d["max_usd_per_day"],
            d["max_usd_total_per_day"]) == (60, 0, 0, 0)


# ---------------------------------------------------------------------------
# The address on a usage row
# ---------------------------------------------------------------------------
def test_a_usage_row_carries_the_address_of_its_request(api, mint):
    ip = mint()
    feature = f"vis_addr_{uuid.uuid4().hex[:8]}"

    async def go():
        attribution.set_actor("anonymous")
        attribution.set_ip(ip)
        llm._record(feature=feature, client_id=None, integration_id=None, model="m",
                    usage={"input_tokens": 7}, latency_ms=1, ok=True)
        attribution.set_ip("unknown")           # a request with no socket peer
        llm._record(feature=feature, client_id=None, integration_id=None, model="m",
                    usage={"input_tokens": 8}, latency_ms=1, ok=True)
        await asyncio.gather(*list(llm._usage_tasks))
    _with_db(go)
    rows = sql(lambda c: c.fetch(
        "SELECT input_tokens, client_ip, actor FROM llm_usage WHERE feature = $1 "
        "ORDER BY input_tokens", feature))
    sql(lambda c: c.execute("DELETE FROM llm_usage WHERE feature = $1", feature))
    assert [(r["input_tokens"], r["client_ip"], r["actor"]) for r in rows] == [
        (7, ip, "anonymous"), (8, None, "anonymous")]


# ---------------------------------------------------------------------------
# The visitors list
# ---------------------------------------------------------------------------
def test_the_visitors_list_adds_up_per_address(api, anon_cfg, mint, priced):
    a, b, c = mint(), mint(), mint()
    _spend(a, tokens=1_000_000, **priced)                            # today, $3
    _spend(a, tokens=500, ok=False, ago=timedelta(days=2))           # no price, failed
    _spend(a, tokens=9, actor="user:" + str(uuid.uuid4()))           # not an anonymous call
    _spend(b, tokens=40, ago=timedelta(days=3))
    _spend(c, tokens=77, ago=timedelta(days=40))                     # outside 7 days
    sql(lambda conn: conn.execute(
        "INSERT INTO anon_usage (anon_key, day, analyses, tts, conversions) VALUES "
        "($1, CURRENT_DATE, 2, 1, 4), ($1, CURRENT_DATE - 1, 1, 0, 0), ($2, CURRENT_DATE, 0, 5, 0)",
        a, c))
    assert _rule(api, b, blocked=True, note="spam").status_code == 200
    anon_cfg(max_usd_total_per_day=40, max_usd_per_day=2)

    def get(**params):
        r = api.get("/admin/anonymous/visitors", headers=ADMIN,
                    params={"q": mint.prefix, **params})
        assert r.status_code == 200, r.text
        return r.json()

    out = get(days=7, sort="tokens")
    assert out["days"] == 7 and out["keep_days"] == 90 and out["total"] == 3
    assert [r["ip"] for r in out["rows"]] == [a, b, c]
    ra, rb, rc = out["rows"]
    assert (ra["calls"], ra["failed"], ra["tokens"], ra["unpriced_calls"]) == (2, 1, 1_000_500, 1)
    assert ra["cost_usd"] == pytest.approx(3.0) and ra["today_usd"] == pytest.approx(3.0)
    assert ra["today_tokens"] == 1_000_000
    assert (ra["analyses"], ra["tts"], ra["conversions"]) == (3, 1, 4) and ra["rule"] is None
    assert ra["first_seen"] < ra["last_seen"]
    assert rb["rule"] == {"blocked": True, "limits": {}, "note": "spam"}
    assert (rb["calls"], rb["tokens"], rb["analyses"]) == (1, 40, 0)
    # c made no AI call inside the period, but counted five TTS units today: still a visitor.
    assert (rc["calls"], rc["tokens"], rc["tts"]) == (0, 0, 5) and rc["last_seen"]
    assert out["caps"] == {"max_tokens_per_day": 0, "max_usd_per_day": 2,
                           "max_usd_total_per_day": 40}
    # The summary is every visitor, whatever the search box says.
    assert out["summary"]["visitors"] >= 3 and out["summary"]["tokens"] >= 1_000_540

    assert [r["ip"] for r in get(days=7, sort="ip", dir="asc")["rows"]] == sorted([a, b, c])
    page = get(days=7, sort="tokens", limit=1, offset=1)
    assert page["total"] == 3 and [r["ip"] for r in page["rows"]] == [b]
    # 90 days reaches the old call; "today" is only what happened since midnight UTC.
    assert {r["ip"]: r["tokens"] for r in get(days=90)["rows"]}[c] == 77
    today = {r["ip"] for r in get(days=1)["rows"]}
    assert a in today and b not in today
    # A sort the page did not offer falls back; it is never interpolated.
    assert get(days=7, sort="1; DROP TABLE llm_usage")["sort"] == "last_seen"


# ---------------------------------------------------------------------------
# Accounts: where they signed up and sign in from
# ---------------------------------------------------------------------------
def test_sign_up_and_sign_ins_are_on_record(api, mint):
    home, cafe = mint(), mint()
    email = f"cq-vistest-{uuid.uuid4().hex[:10]}@example.test"
    r = api.post("/auth/register", json={"email": email, "password": "long-enough-pw"},
                 headers={"X-Real-IP": home, "User-Agent": "Browser/1 " + "x" * 400})
    assert r.status_code == 200, r.text
    uid = r.json()["user"]["id"]

    # A wrong password leaves no trace; a right one from elsewhere moves "last" only.
    assert api.post("/auth/login", json={"username": email, "password": "wrong-password"},
                    headers={"X-Real-IP": cafe}).status_code == 401
    assert api.post("/auth/login", json={"username": email.upper(), "password": "long-enough-pw"},
                    headers={"X-Real-IP": cafe, "User-Agent": "Phone/2"}).status_code == 200

    _spend(cafe, tokens=1234, actor=f"user:{uid}")
    _spend(cafe, tokens=1, actor=f"user:{uid}", ago=timedelta(days=45))     # outside 30 days

    listed = api.get("/admin/users", headers=ADMIN, params={"q": cafe}).json()
    assert listed["days"] == 30 and listed["keep_days"] == 90
    assert [u["id"] for u in listed["users"]] == [uid]
    user = listed["users"][0]
    assert user["signup_ip"] == home and user["last_login_ip"] == cafe
    assert user["spend"]["calls"] == 1 and user["spend"]["tokens"] == 1234
    assert user["spend"]["unpriced_calls"] == 1 and user["spend"]["last_call_at"]
    wide = api.get("/admin/users", headers=ADMIN, params={"q": email, "days": 90}).json()
    assert wide["users"][0]["spend"]["tokens"] == 1235

    r = api.get(f"/admin/users/{uid}/logins", headers=ADMIN)
    assert r.status_code == 200, r.text
    logins = r.json()["logins"]
    assert [(x["kind"], x["ip"]) for x in logins] == [("login", cafe), ("signup", home)]
    assert logins[0]["user_agent"] == "Phone/2"
    assert len(logins[1]["user_agent"]) == visitors.USER_AGENT_MAX
    assert api.get(f"/admin/users/{uuid.uuid4()}/logins", headers=ADMIN).status_code == 404


# ---------------------------------------------------------------------------
# The 90-day erase
# ---------------------------------------------------------------------------
def test_addresses_older_than_90_days_are_erased_and_the_numbers_stay(api, mint):
    old_ip, new_ip = mint(), mint()
    uid_old, uid_new = uuid.uuid4(), uuid.uuid4()
    old, recent = timedelta(days=91), timedelta(days=89)
    _spend(old_ip, tokens=111, ago=old)
    _spend(new_ip, tokens=222, ago=recent)

    async def seed(conn):
        now = datetime.now(timezone.utc)
        for uid, ip, age in ((uid_old, old_ip, old), (uid_new, new_ip, recent)):
            await conn.execute(
                "INSERT INTO app_users (id, email, password_hash, created_at, last_login_at, "
                "signup_ip, last_login_ip) VALUES ($1, $2, 'x', $3, $3, $4, $4)",
                uid, f"cq-vistest-{uid.hex[:10]}@example.test", now - age, ip)
            await conn.execute(
                "INSERT INTO user_logins (user_id, kind, ip, at) VALUES ($1, 'login', $2, $3)",
                uid, ip, now - age)
            await conn.execute(
                "INSERT INTO anon_usage (anon_key, day, tts) VALUES ($1, ($2::timestamptz)::date, 1)",
                ip, now - age - timedelta(days=1))
            await conn.execute(
                "INSERT INTO usage_counters (scope_key, bucket, kind, n, updated_at) "
                "VALUES ($1, $2, 'registrations', 1, $3)",
                f"anon:{ip}", (now - age).strftime("%Y-%m-%d"), now - age)
    sql(seed)

    out = _with_db(visitors.purge_ips)
    assert out["usage"] >= 1 and out["logins"] >= 1 and out["day_counters"] >= 1
    assert out["signup_ips"] >= 1 and out["login_ips"] >= 1 and out["signup_counters"] >= 1

    async def read(conn):
        return {
            "usage": await conn.fetch(
                "SELECT input_tokens, client_ip FROM llm_usage WHERE feature = 'vis_test' "
                "AND input_tokens IN (111, 222) AND (client_ip = ANY($1::text[]) OR client_ip IS NULL) "
                "ORDER BY input_tokens", [old_ip, new_ip]),
            "users": await conn.fetch(
                "SELECT id, signup_ip, last_login_ip FROM app_users WHERE id = ANY($1::uuid[])",
                [uid_old, uid_new]),
            "logins": await conn.fetch(
                "SELECT user_id FROM user_logins WHERE user_id = ANY($1::uuid[])",
                [uid_old, uid_new]),
            "days": await conn.fetch(
                "SELECT anon_key FROM anon_usage WHERE anon_key = ANY($1::text[])",
                [old_ip, new_ip]),
            "counters": await conn.fetch(
                "SELECT scope_key FROM usage_counters WHERE scope_key = ANY($1::text[])",
                [f"anon:{old_ip}", f"anon:{new_ip}"]),
        }
    got = sql(read)
    sql(lambda c: c.execute(
        "DELETE FROM llm_usage WHERE feature = 'vis_test' AND input_tokens = 111 "
        "AND client_ip IS NULL"))
    sql(lambda c: c.execute("DELETE FROM app_users WHERE id = ANY($1::uuid[])",
                            [uid_old, uid_new]))
    sql(lambda c: c.execute("DELETE FROM user_logins WHERE user_id = ANY($1::uuid[])",
                            [uid_old, uid_new]))

    # The old call is still there with its tokens; only its address is gone.
    by_tokens = {r["input_tokens"]: r["client_ip"] for r in got["usage"]}
    assert by_tokens[222] == new_ip and by_tokens.get(111, "missing") is None
    users = {r["id"]: (r["signup_ip"], r["last_login_ip"]) for r in got["users"]}
    assert users[uid_old] == (None, None) and users[uid_new] == (new_ip, new_ip)
    assert [r["user_id"] for r in got["logins"]] == [uid_new]
    assert [r["anon_key"] for r in got["days"]] == [new_ip]
    assert [r["scope_key"] for r in got["counters"]] == [f"anon:{new_ip}"]
    # A second run finds nothing of ours left to erase.
    assert _with_db(visitors.purge_ips)["logins"] == 0


def test_an_operators_rule_is_not_a_trace_and_is_kept(api, mint):
    ip = mint()
    assert _rule(api, ip, blocked=True).status_code == 200
    sql(lambda c: c.execute(
        "UPDATE anon_ip_rules SET created_at = now() - interval '400 days', "
        "updated_at = now() - interval '400 days' WHERE ip = $1", ip))
    _with_db(visitors.purge_ips)
    assert _with_db(lambda: visitors.is_blocked(ip)) is True


# ---------------------------------------------------------------------------
# /usage narrows by address
# ---------------------------------------------------------------------------
def test_the_usage_filter_knows_the_address():
    f = usage.parse_filter(window="24h", ip="  203.0.113.7 ")
    assert f.ip == "203.0.113.7"
    where, args = usage.where_sql(f)
    assert "u.client_ip = $2" in where and args[1] == "203.0.113.7"
    assert "client_ip" not in usage.where_sql(f, skip=("ip",))[0]
    assert usage.parse_filter(window="24h", ip="").ip is None


def test_the_usage_report_narrows_and_groups_by_address(api, mint):
    a, b = mint(), mint()
    uid = str(uuid.uuid4())
    _spend(a, tokens=100)
    _spend(a, tokens=50, actor=f"user:{uid}")
    _spend(b, tokens=7)
    _spend(None, tokens=3, actor=f"user:{uid}")          # a worker-driven call: no address

    calls = api.get("/admin/usage/calls", headers=ADMIN, params={"ip": a, "window": "24h"}).json()
    assert calls["total"] == 2
    assert {r["client_ip"] for r in calls["rows"]} == {a}
    assert sorted(r["total_tokens"] for r in calls["rows"]) == [50, 100]
    # The search box finds an address too.
    found = api.get("/admin/usage/calls", headers=ADMIN,
                    params={"q": mint.prefix, "window": "24h"}).json()
    assert found["total"] == 3

    over = api.get("/admin/usage/overview", headers=ADMIN, params={"ip": a, "window": "24h"}).json()
    assert over["total"]["total_tokens"] == 150 and over["total"]["calls"] == 2
    assert [(r["ip"], r["kinds"], r["total_tokens"]) for r in over["by_ip"]] == [
        (a, ["anonymous", "user"], 150)]
    # Unfiltered, both addresses are in the breakdown and the address-less call is not.
    every = api.get("/admin/usage/overview", headers=ADMIN, params={"window": "24h"}).json()
    mine = {r["ip"]: r["total_tokens"] for r in every["by_ip"] if r["ip"] in (a, b)}
    assert mine == {a: 150, b: 7}
    assert all(r["ip"] for r in every["by_ip"])
    sql(lambda c: c.execute("DELETE FROM llm_usage WHERE feature = 'vis_test' AND actor = $1",
                            f"user:{uid}"))
