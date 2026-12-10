"""What an anonymous visitor may turn into speech (services/speech_limits.py, 2026-12-10).

Four limits, all off at 0: characters in one clip, the longest clip in seconds (estimated from
the text), characters per address per day, minutes of generated audio per address per day.
The rule itself (`decide`) is pure and tested without a database; the route test sends a real
`POST /tts` through the limiter with only the provider faked.
"""
from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from app.config import settings
from app.services import elevenlabs, limits, media, settings_store, speech_limits, visitors
from app.services.auth import Principal
from app.services.providers import tts_elevenlabs as el
from conftest import sql  # loop-independent SQL; see its module docstring

ADMIN = {"X-Admin-Token": settings.admin_token}
RACHEL = "21m00Tcm4TlvDq8ikWAM"
MARK = f"speechlimit-{uuid.uuid4().hex[:8]}"
RATE = speech_limits.DEFAULT_CHARS_PER_SECOND          # 16.67 characters a second
ANON_PIN = {
    "enabled": True, "max_analyses_per_day": 3, "max_audio_mb": 10, "max_tts_per_day": 50,
    "max_conversions_per_day": 60, "max_tokens_per_day": 0, "max_usd_per_day": 0,
    "max_usd_total_per_day": 0, "max_tts_chars": 0, "max_tts_seconds": 0,
    "max_tts_chars_per_day": 0, "max_tts_minutes_per_day": 0,
    "features": {"analyze": True, "tts": True, "kb": False},
}


# ---------------------------------------------------------------------------
# MP3 length
# ---------------------------------------------------------------------------
def _frames(n: int, *, header: bytes = b"\xff\xfb\x90\x00", length: int = 417) -> bytes:
    """`n` MPEG-1 Layer III frames at 128 kbit/s, 44.1 kHz (417 bytes, 1152 samples each)."""
    return (header + b"\x00" * (length - 4)) * n


def _clip(seconds: float) -> bytes:
    """An MP3 that plays for about `seconds`."""
    return _frames(max(int(round(seconds * 44100 / 1152)), 3))


def test_an_mp3_is_as_long_as_its_frames():
    assert speech_limits.mp3_seconds(_frames(100)) == pytest.approx(100 * 1152 / 44100, abs=0.01)
    assert speech_limits.mp3_seconds(_clip(30)) == pytest.approx(30, abs=0.05)


def test_an_id3_tag_and_stray_bytes_are_stepped_over():
    tag = b"ID3\x04\x00\x00\x00\x00\x00\x0a" + b"x" * 10          # a 10-byte tag body
    assert speech_limits.mp3_seconds(tag + _frames(50)) == pytest.approx(50 * 1152 / 44100, abs=0.01)
    assert speech_limits.mp3_seconds(b"\x00\x01junk" + _frames(50)) == pytest.approx(1.31, abs=0.01)


def test_mpeg2_frames_are_half_as_long():
    # MPEG-2 Layer III, 64 kbit/s, 22.05 kHz: 208 bytes and 576 samples a frame.
    data = _frames(100, header=b"\xff\xf3\x80\x00", length=208)
    assert speech_limits.mp3_seconds(data) == pytest.approx(100 * 576 / 22050, abs=0.01)


@pytest.mark.parametrize("data", [
    None, b"", b"ID3fake-mp3", b"RIFF" + b"\x00" * 4000, b"\xff" * 5000,
    b"<html>Bad gateway</html>" * 400, _frames(2),
])
def test_what_is_not_an_mp3_has_no_length(data):
    assert speech_limits.mp3_seconds(data) is None


def test_a_large_file_that_is_not_an_mp3_is_given_up_on_quickly():
    import time
    blob = (b"\xff\x00" * 1024 * 1024)            # 2 MB where every other byte looks like a start
    started = time.monotonic()
    assert speech_limits.mp3_seconds(blob) is None
    assert time.monotonic() - started < 1.0


# ---------------------------------------------------------------------------
# The rate
# ---------------------------------------------------------------------------
def test_the_rate_is_measured_only_from_enough_real_speech():
    default = speech_limits.DEFAULT_CHARS_PER_SECOND
    assert speech_limits._clamp_rate(13000, 1000, 40) == 13.0
    assert speech_limits._clamp_rate(13000, 1000, 19) == default      # too few clips
    assert speech_limits._clamp_rate(13000, 0, 40) == default
    assert speech_limits._clamp_rate(100, 1000, 40) == default        # 0.1 a second: not speech
    assert speech_limits._clamp_rate(90000, 1000, 40) == default      # 90 a second: not speech


# ---------------------------------------------------------------------------
# The rule (no I/O)
# ---------------------------------------------------------------------------
def _caps(**cfg):
    return speech_limits.caps_of(cfg)


def _decide(caps, chars, used_chars=0, used_seconds=0.0, rate=10.0):
    return speech_limits.decide(caps, chars=chars, rate=rate, used_chars=used_chars,
                                used_seconds=used_seconds)


def test_limits_read_as_whole_numbers_and_zero_means_none():
    assert _caps() == {"clip_chars": 0, "clip_seconds": 0, "day_chars": 0, "day_seconds": 0}
    assert _caps(max_tts_chars="500", max_tts_seconds=30.0, max_tts_chars_per_day=None,
                 max_tts_minutes_per_day=5) == {
        "clip_chars": 500, "clip_seconds": 30, "day_chars": 0, "day_seconds": 300}
    assert _caps(max_tts_chars=-5, max_tts_seconds="abc", max_tts_chars_per_day=True) == _caps()


def test_one_clip_is_bounded_by_the_tighter_of_characters_and_seconds():
    assert speech_limits.clip_chars_limit(_caps(), 10.0) == 0
    assert speech_limits.clip_chars_limit(_caps(max_tts_chars=500), 10.0) == 500
    assert speech_limits.clip_chars_limit(_caps(max_tts_seconds=30), 10.0) == 300
    assert speech_limits.clip_chars_limit(_caps(max_tts_chars=500, max_tts_seconds=30), 10.0) == 300
    assert speech_limits.clip_chars_limit(_caps(max_tts_chars=200, max_tts_seconds=30), 10.0) == 200


def test_nothing_set_allows_everything():
    assert _decide(_caps(), 5000, used_chars=10**6, used_seconds=10**6) is None


def test_a_text_over_the_character_limit_is_a_400_that_says_both_numbers():
    out = _decide(_caps(max_tts_chars=500), 501)
    assert out["status"] == 400
    assert out["body"]["code"] == "tts_text_too_long"
    assert (out["body"]["limit"], out["body"]["chars"]) == (500, 501)
    assert "500" in out["body"]["detail"] and "501" in out["body"]["detail"]
    assert _decide(_caps(max_tts_chars=500), 500) is None


def test_a_text_that_would_play_too_long_names_the_seconds_and_the_characters():
    caps = _caps(max_tts_seconds=30)                    # 300 characters at 10 a second
    out = _decide(caps, 301)
    assert out["status"] == 400 and out["body"]["code"] == "tts_clip_too_long"
    assert (out["body"]["seconds"], out["body"]["limit"], out["body"]["chars"]) == (30, 300, 301)
    assert _decide(caps, 300) is None
    # When the character limit is the tighter one, that is the reason given.
    assert _decide(_caps(max_tts_seconds=30, max_tts_chars=100), 150)["body"]["code"] == "tts_text_too_long"


def test_the_days_characters_refuse_only_what_does_not_fit():
    caps = _caps(max_tts_chars_per_day=1000)
    assert _decide(caps, 400, used_chars=600) is None                  # exactly the rest
    out = _decide(caps, 401, used_chars=600)
    assert out["status"] == 429 and out["body"]["code"] == "tts_daily_chars"
    assert (out["body"]["limit"], out["body"]["left"], out["body"]["chars"]) == (1000, 400, 401)
    assert _decide(caps, 1, used_chars=5000)["body"]["left"] == 0


def test_the_days_audio_counts_what_was_made_and_estimates_what_is_asked():
    caps = _caps(max_tts_minutes_per_day=2)             # 120 seconds
    assert _decide(caps, 200, used_seconds=100.0) is None              # needs 20 s, 20 s left
    out = _decide(caps, 210, used_seconds=100.0)
    assert out["status"] == 429 and out["body"]["code"] == "tts_daily_audio"
    assert (out["body"]["minutes"], out["body"]["left"], out["body"]["needs"]) == (2, 20, 21)
    assert _decide(caps, 10, used_seconds=500.0)["body"]["left"] == 0


def test_a_clip_limit_is_reported_before_a_daily_one():
    caps = _caps(max_tts_chars=100, max_tts_chars_per_day=50)
    assert _decide(caps, 500)["body"]["code"] == "tts_text_too_long"
    assert _decide(caps, 80)["body"]["code"] == "tts_daily_chars"


def test_the_four_limits_can_be_set_for_one_address():
    for key in speech_limits.KEYS:
        assert key in visitors.RULE_LIMIT_KEYS
    assert visitors.clean_rule_limits({"max_tts_chars": 300, "max_tts_minutes_per_day": 0}) == {
        "max_tts_chars": 300, "max_tts_minutes_per_day": 0}
    with pytest.raises(visitors.RuleError):
        visitors.clean_rule_limits({"max_tts_seconds": 2.5})


# ---------------------------------------------------------------------------
# With a database
# ---------------------------------------------------------------------------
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
    speech_limits.forget_rate()
    yield _set
    speech_limits.forget_rate()
    if prev is None:
        sql(lambda c: c.execute("DELETE FROM app_settings WHERE key = $1", key))
    else:
        sql(lambda c: c.execute("UPDATE app_settings SET value = $2::jsonb WHERE key = $1",
                                key, prev))


@pytest.fixture
def ip(api):
    """A documentation-range address of this test's own, and its rows removed afterwards."""
    addr = visitors.norm_ip(f"2001:db8:{(uuid.uuid4().int & 0xEFFF) | 0x1000:x}::5")
    yield addr

    async def _cleanup(conn):
        await conn.execute("DELETE FROM tts_requests WHERE client_ip = $1 OR text LIKE $2",
                           addr, f"{MARK}%")
        await conn.execute("DELETE FROM anon_usage WHERE anon_key = $1", addr)
        await conn.execute("DELETE FROM anon_ip_rules WHERE ip = $1", addr)
        await conn.execute("DELETE FROM llm_usage WHERE client_ip = $1", addr)
    sql(_cleanup)


def _made(addr: str, chars: int, seconds: float | None, *, kind: str = "anonymous",
          ago: str = "0 seconds") -> None:
    """One clip this address generated earlier, as `_record_tts` would have written it."""
    sql(lambda c: c.execute(
        f"""INSERT INTO tts_requests (principal_type, anon_key, client_ip, text, text_chars,
                                      audio_seconds, created_at)
            VALUES ($1, $2, $2, $3, $4, $5, now() - interval '{ago}')""",
        kind, addr, f"{MARK} earlier", chars, seconds))


def _check(addr: str, chars: int):
    return _with_db(lambda: speech_limits.check(
        Principal(kind="anonymous", via="none", anon_key=addr), chars))


def test_only_an_anonymous_visitor_is_asked(anon_cfg, ip):
    anon_cfg(max_tts_chars=10)
    assert _check(ip, 11)["body"]["code"] == "tts_text_too_long"
    for who in (Principal(kind="user", via="token", user_id=str(uuid.uuid4())),
                Principal(kind="superadmin", via="admin_token"),
                Principal(kind="anonymous", via="none", anon_key=None)):
        assert _with_db(lambda who=who: speech_limits.check(who, 5000)) is None


def test_the_day_adds_up_this_addresss_own_clips_since_midnight_utc(anon_cfg, ip):
    anon_cfg(max_tts_chars_per_day=1000, max_tts_minutes_per_day=2)
    other = visitors.norm_ip("2001:db8:ffff::77")
    _made(ip, 300, 20.0)
    _made(ip, 200, None)                    # length unknown: counted at the estimate, 12 s
    _made(ip, 900, 90.0, ago="2 days")      # another day
    _made(ip, 900, 90.0, kind="user")       # a signed-in caller on the same address
    _made(other, 900, 90.0)                 # another visitor
    try:
        used = _with_db(lambda: speech_limits.used_today(ip, RATE))
        assert used[0] == 500 and used[1] == pytest.approx(20.0 + 200 / RATE, abs=0.01)
        assert _check(ip, 500) is None                                  # 500 of 1000 left
        out = _check(ip, 501)
        assert out["body"]["code"] == "tts_daily_chars" and out["body"]["left"] == 500
        # 32 s used of 120: a text needing about 60 s fits, one needing about 90 s does not.
        anon_cfg(max_tts_minutes_per_day=2)
        assert _check(ip, 1000) is None
        out = _check(ip, 1500)
        assert out["body"]["code"] == "tts_daily_audio" and out["body"]["left"] == 88
    finally:
        sql(lambda c: c.execute("DELETE FROM tts_requests WHERE client_ip = $1", other))


def test_an_addresss_own_rule_replaces_the_tiers_speech_limits(api, anon_cfg, ip):
    anon_cfg(max_tts_chars=100)
    assert _check(ip, 150)["body"]["code"] == "tts_text_too_long"
    r = api.put(f"/admin/anonymous/ip-rules/{ip}", headers=ADMIN,
                json={"limits": {"max_tts_chars": 400}, "note": "a partner"})
    assert r.status_code == 200, r.text
    assert _check(ip, 150) is None
    assert _check(ip, 401)["body"]["limit"] == 400
    # An explicit 0 for the address = no limit for it.
    api.put(f"/admin/anonymous/ip-rules/{ip}", headers=ADMIN, json={"limits": {"max_tts_chars": 0}})
    assert _check(ip, 5000) is None


def test_the_rate_is_measured_on_this_deployments_clips(anon_cfg, ip):
    sql(lambda c: c.execute("DELETE FROM tts_requests WHERE text LIKE 'speechlimit-%'"))
    before = sql(lambda c: c.fetchval(
        "SELECT COUNT(*) FROM tts_requests WHERE audio_seconds > 0 AND text_chars > 0 "
        "AND created_at >= now() - interval '30 days'"))
    if before:
        pytest.skip("other clips with a measured length are in this database")
    for _ in range(20):
        _made(ip, 120, 10.0)                # 12 characters a second
    speech_limits.forget_rate()
    assert _with_db(speech_limits.chars_per_second) == pytest.approx(12.0)
    anon_cfg(max_tts_seconds=10)
    speech_limits.forget_rate()
    assert _check(ip, 120) is None
    assert _check(ip, 121)["body"]["limit"] == 120


def test_the_console_is_told_the_rate_and_whether_it_was_measured(api):
    out = api.get("/admin/anonymous/speech-rate", headers=ADMIN).json()
    assert set(out) == {"chars_per_second", "clips", "measured", "needs_clips"}
    assert out["needs_clips"] == 20 and 6 <= out["chars_per_second"] <= 30
    if out["clips"] < 20:
        assert out["measured"] is False
        # Unrounded, so the console's "one clip can have up to N characters" is the server's N.
        assert out["chars_per_second"] == speech_limits.DEFAULT_CHARS_PER_SECOND
        assert int(20 * out["chars_per_second"]) == speech_limits.clip_chars_limit(
            speech_limits.caps_of({"max_tts_seconds": 20}), speech_limits.DEFAULT_CHARS_PER_SECOND) == 333
    assert api.get("/admin/anonymous/speech-rate").status_code in (401, 403)


def test_the_limits_are_saved_from_the_console_and_shown_to_the_visitor(api, anon_cfg, ip):
    anon_cfg()
    assert "speech" not in api.get("/limits", headers={"X-Real-IP": ip}).json()
    r = api.put("/admin/anonymous-limits", headers=ADMIN, json={
        "max_tts_chars": 400, "max_tts_seconds": 60, "max_tts_chars_per_day": 2000,
        "max_tts_minutes_per_day": 3})
    assert r.status_code == 200, r.text
    saved = r.json()
    assert (saved["max_tts_chars"], saved["max_tts_seconds"], saved["max_tts_chars_per_day"],
            saved["max_tts_minutes_per_day"]) == (400, 60, 2000, 3)
    assert api.put("/admin/anonymous-limits", headers=ADMIN,
                   json={"max_tts_chars": -1}).status_code == 422
    _made(ip, 500, 40.0)
    speech = api.get("/limits", headers={"X-Real-IP": ip}).json()["speech"]
    assert speech["clip_chars"] == 400 and speech["clip_seconds"] == 60
    assert (speech["chars_per_day"], speech["chars_left"]) == (2000, 1500)
    assert (speech["minutes_per_day"], speech["seconds_left"]) == (3, 140)
    # One "left today" in characters: the tighter of 1,500 and 140 s at the rate in use.
    assert speech["day_chars_left"] == min(1500, int(140 * speech["chars_per_second"]))


# ---------------------------------------------------------------------------
# The route
# ---------------------------------------------------------------------------
@pytest.fixture
def provider(monkeypatch, tmp_path):
    """ElevenLabs answered by a function: every synthesis returns an MP3 of `seconds` length."""
    state = {"sent": [], "seconds": 12.0}

    async def _request(method, path, action, scope=None, *, timeout, **kw):
        if path == "/models":
            return type("R", (), {"json": lambda self: []})()
        state["sent"].append(kw.get("json"))
        return type("R", (), {"content": _clip(state["seconds"])})()

    async def _effective():
        return {"elevenlabs_api_key": "k", "tts_voice_id": RACHEL,
                "tts_model": "eleven_multilingual_v2"}

    async def _voice_config():
        return {"mode": "all", "voice_ids": []}

    monkeypatch.setattr(elevenlabs, "_request", _request)
    monkeypatch.setattr(settings_store, "get_effective", _effective)
    monkeypatch.setattr(settings_store, "get_voice_config", _voice_config)
    monkeypatch.setattr(media, "MEDIA_ROOT", tmp_path / "media")
    monkeypatch.setattr(el, "_models_cache", {})
    return state


def _say(api, addr: str, chars: int):
    text = (f"{MARK} " + "a" * chars)[:chars]
    return api.post("/tts", headers={"X-Real-IP": addr}, json={"text": text, "language_code": "en"})


def _clips_today(addr: str) -> int:
    return sql(lambda c: c.fetchval(
        "SELECT COALESCE(SUM(tts), 0) FROM anon_usage WHERE anon_key = $1", addr))


def test_a_refused_text_costs_nothing_and_a_made_clip_is_measured(api, anon_cfg, ip, provider):
    anon_cfg(max_tts_chars=100, max_tts_chars_per_day=150)

    r = _say(api, ip, 101)
    assert r.status_code == 400
    assert r.json()["code"] == "tts_text_too_long" and r.json()["limit"] == 100
    assert provider["sent"] == [] and _clips_today(ip) == 0     # no provider call, no clip spent

    r = _say(api, ip, 100)
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg"
    row = sql(lambda c: c.fetchrow(
        "SELECT text_chars, audio_seconds FROM tts_requests WHERE client_ip = $1", ip))
    assert row["text_chars"] == 100 and row["audio_seconds"] == pytest.approx(12.0, abs=0.05)
    assert _clips_today(ip) == 1

    r = _say(api, ip, 60)                                        # 50 left today
    assert r.status_code == 429
    assert r.json()["code"] == "tts_daily_chars" and r.json()["left"] == 50
    assert len(provider["sent"]) == 1 and _clips_today(ip) == 1
    assert _say(api, ip, 50).status_code == 200


def test_minutes_of_audio_a_day_stop_the_visitor(api, anon_cfg, ip, provider):
    anon_cfg(max_tts_minutes_per_day=1)
    provider["seconds"] = 50.0
    assert _say(api, ip, 100).status_code == 200                 # estimated 6 s; plays for 50 s
    r = _say(api, ip, 400)                                       # needs about 24 s; 10 s are left
    assert r.status_code == 429 and r.json()["code"] == "tts_daily_audio"
    assert r.json()["minutes"] == 1 and r.json()["left"] == 10
    assert len(provider["sent"]) == 1


def test_a_signed_in_operator_is_not_limited(api, anon_cfg, ip, provider):
    anon_cfg(max_tts_chars=10)
    r = api.post("/tts", headers={**ADMIN, "X-Real-IP": ip},
                 json={"text": f"{MARK} " + "b" * 200, "language_code": "en"})
    assert r.status_code == 200
