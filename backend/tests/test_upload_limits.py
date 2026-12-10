"""How long a recording an anonymous visitor may upload (services/upload_limits.py, 2026-12-10).

One limit, off at 0: `max_audio_minutes`. The rule (`decide`) is pure and tested without
anything else; the length is read with the real ffmpeg on files this test generates (skipped
where ffmpeg is not installed); the route tests send real uploads through the four anonymous
doors with only the speech-to-text provider faked.
"""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import uuid

import pytest

from app.config import settings
from app.routers import recordings
from app.services import settings_store, upload_limits, visitors, voice
from app.services.auth import Principal
from conftest import sql  # loop-independent SQL; see its module docstring

ADMIN = {"X-Admin-Token": settings.admin_token}
ANON_PIN = {
    "enabled": True, "max_analyses_per_day": 3, "max_audio_mb": 10, "max_audio_minutes": 0,
    "max_tts_per_day": 50, "max_conversions_per_day": 60, "max_tokens_per_day": 0,
    "max_usd_per_day": 0, "max_usd_total_per_day": 0, "max_tts_chars": 0, "max_tts_seconds": 0,
    "max_tts_chars_per_day": 0, "max_tts_minutes_per_day": 0,
    "features": {"analyze": True, "tts": True, "kb": False},
}
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")


# ---------------------------------------------------------------------------
# The rule (no I/O)
# ---------------------------------------------------------------------------
def test_the_limit_is_whole_minutes_and_anything_else_is_no_limit():
    m = upload_limits.minutes_of
    assert m({"max_audio_minutes": 5}) == 5
    assert m({"max_audio_minutes": "12"}) == 12
    assert m({"max_audio_minutes": 3.0}) == 3
    for off in ({}, None, {"max_audio_minutes": 0}, {"max_audio_minutes": None},
                {"max_audio_minutes": ""}, {"max_audio_minutes": -4},
                {"max_audio_minutes": "soon"}, {"max_audio_minutes": True}):
        assert m(off) == 0


def test_with_the_limit_off_everything_passes_even_a_length_nobody_could_read():
    assert upload_limits.decide(0, 99999.0) is None
    assert upload_limits.decide(0, None) is None


def test_a_recording_up_to_the_limit_passes_and_a_longer_one_is_refused_with_the_numbers():
    assert upload_limits.decide(5, 12.0) is None
    assert upload_limits.decide(5, 300.0) is None
    # An encoder pads the last frame: a "five minute" MP3 is 5:00.05 and must pass.
    assert upload_limits.decide(5, 300.0 + upload_limits.GRACE_S) is None
    out = upload_limits.decide(5, 302.0)
    assert out["status"] == 413
    assert out["body"]["code"] == "upload_too_long"
    assert (out["body"]["limit_minutes"], out["body"]["seconds"]) == (5, 302)
    assert "5 minutes" in out["body"]["detail"] and "5 min 2 s" in out["body"]["detail"]


def test_a_length_that_could_not_be_read_is_refused_when_the_limit_is_on():
    out = upload_limits.decide(5, None)
    assert out["status"] == 400
    assert out["body"]["code"] == "upload_length_unknown"
    assert out["body"]["limit_minutes"] == 5 and "seconds" not in out["body"]


def test_the_english_sentence_says_a_length_the_way_a_person_would():
    assert upload_limits._spoken(40) == "40 s"
    assert upload_limits._spoken(600) == "10 min"
    assert upload_limits._spoken(75) == "1 min 15 s"
    # One minute is "1 minute", not "1 minutes".
    assert "up to 1 minute long" in upload_limits.decide(1, 95)["body"]["detail"]
    assert "up to 1 minute long" in upload_limits.decide(1, None)["body"]["detail"]


def test_one_address_may_have_its_own_value_in_whole_minutes():
    assert upload_limits.KEY in visitors.RULE_LIMIT_KEYS
    assert visitors.clean_rule_limits({"max_audio_minutes": 30}) == {"max_audio_minutes": 30}
    assert visitors.clean_rule_limits({"max_audio_minutes": 0}) == {"max_audio_minutes": 0}
    with pytest.raises(visitors.RuleError):
        visitors.clean_rule_limits({"max_audio_minutes": 2.5})
    assert settings_store.ANON_DEFAULTS["max_audio_minutes"] == 0       # off until set


# ---------------------------------------------------------------------------
# Reading the length (the real ffmpeg)
# ---------------------------------------------------------------------------
def _tone(tmp_path, name: str, seconds: int, *args: str, to_stdout: bool = False) -> bytes:
    """A sine tone `seconds` long, encoded with `args`, as bytes."""
    out = tmp_path / name
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
           f"sine=frequency=440:duration={seconds}", "-ac", "1", *args]
    if to_stdout:                  # a pipe cannot be seeked, so no length is written back
        out.write_bytes(subprocess.run([*cmd, "pipe:1"], check=True, capture_output=True).stdout)
    else:
        subprocess.run([*cmd, str(out)], check=True, capture_output=True)
    return out.read_bytes()


def _seconds(data: bytes, filename: str | None = None, content_type: str | None = None):
    return asyncio.run(upload_limits.audio_seconds(data, filename, content_type))


@needs_ffmpeg
def test_the_length_of_ordinary_recordings(tmp_path):
    mp3 = _tone(tmp_path, "a.mp3", 12, "-ar", "16000", "-b:a", "32k")
    wav = _tone(tmp_path, "a.wav", 12, "-ar", "8000")
    m4a = _tone(tmp_path, "a.m4a", 12, "-c:a", "aac", "-b:a", "32k")
    assert _seconds(mp3, "call.mp3", "audio/mpeg") == pytest.approx(12, abs=0.2)
    assert _seconds(wav, "call.wav", "audio/wav") == pytest.approx(12, abs=0.05)
    assert _seconds(m4a, "call.m4a", "audio/mp4") == pytest.approx(12, abs=0.2)
    # The name is not needed for a format that says what it is.
    assert _seconds(mp3) == pytest.approx(12, abs=0.2)


@needs_ffmpeg
def test_raw_gsm_is_read_by_its_name_or_by_its_content_type(tmp_path):
    gsm = _tone(tmp_path, "a.gsm", 12, "-ar", "8000", "-f", "gsm")
    assert _seconds(gsm, "pbx-0042.gsm", "application/octet-stream") == pytest.approx(12, abs=0.05)
    assert _seconds(gsm, "pbx-0042", "audio/x-gsm") == pytest.approx(12, abs=0.05)


@needs_ffmpeg
def test_the_length_is_what_plays_not_what_the_header_claims(tmp_path):
    # A browser's own recording: WebM written to a stream, so its header has no length.
    webm = _tone(tmp_path, "rec.webm", 12, "-c:a", "libopus", "-b:a", "12k", "-f", "webm",
                 to_stdout=True)
    assert _seconds(webm, "rec.webm", "audio/webm") == pytest.approx(12, abs=0.2)
    # An MP3 cut in half still carries the header of the whole file.
    mp3 = _tone(tmp_path, "b.mp3", 20, "-ar", "16000", "-b:a", "32k")
    half = mp3[:len(mp3) // 2]
    assert _seconds(half, "b.mp3", "audio/mpeg") == pytest.approx(10, abs=0.5)


@needs_ffmpeg
def test_what_has_no_sound_to_measure_has_no_length(tmp_path):
    video = tmp_path / "silent.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc=duration=2:size=160x120:rate=5", "-c:v", "mpeg4", str(video)],
                   check=True, capture_output=True)
    assert _seconds(video.read_bytes(), "silent.mp4", "video/mp4") is None
    assert _seconds(b"\x07" * 50_000, "noise.bin", "application/octet-stream") is None
    assert _seconds(b"minutes of the meeting\n", "notes.txt", "text/plain") is None
    assert _seconds(b"", "empty.mp3") is None
    assert _seconds(None) is None


@needs_ffmpeg
def test_an_odd_file_name_never_reaches_the_command_line(tmp_path):
    wav = _tone(tmp_path, "a.wav", 3, "-ar", "8000")
    for name in ("call.wav;rm -rf /", "../../etc/passwd", "a.b.c.d.e.f.g.h.wavvvvvvvvvvv",
                 "-i other.wav", "ზარი.wav", ""):
        assert _seconds(wav, name, "audio/wav") == pytest.approx(3, abs=0.05)
    assert upload_limits._suffix("call.MP3") == ".mp3"
    assert upload_limits._suffix("call.wav;rm") == ""
    assert upload_limits._suffix(None) == ""


def test_a_missing_ffmpeg_or_a_crash_is_an_unknown_length_not_an_error(monkeypatch):
    monkeypatch.setattr(upload_limits.shutil, "which", lambda _name: None)
    assert asyncio.run(upload_limits.audio_seconds(b"abc", "a.mp3")) is None
    monkeypatch.setattr(upload_limits.shutil, "which", lambda _name: "/usr/bin/ffmpeg")

    async def boom(*_a, **_k):
        raise OSError("no such device")
    monkeypatch.setattr(upload_limits, "_measure", boom)
    assert asyncio.run(upload_limits.audio_seconds(b"abc", "a.mp3")) is None


def test_the_clock_stops_a_measurement_that_hangs(monkeypatch):
    monkeypatch.setattr(upload_limits.shutil, "which", lambda _name: "/usr/bin/ffmpeg")
    monkeypatch.setattr(upload_limits, "_TIMEOUT_S", 0.05)

    async def hang(*_a, **_k):
        await asyncio.sleep(30)
    monkeypatch.setattr(upload_limits, "_measure", hang)
    assert asyncio.run(upload_limits.audio_seconds(b"abc", "a.mp3")) is None


# ---------------------------------------------------------------------------
# With the database: who is asked, and what a refusal costs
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
    yield _set
    if prev is None:
        sql(lambda c: c.execute("DELETE FROM app_settings WHERE key = $1", key))
    else:
        sql(lambda c: c.execute("UPDATE app_settings SET value = $2::jsonb WHERE key = $1",
                                key, prev))


@pytest.fixture
def ip(api):
    """A documentation-range address of this test's own, and its rows removed afterwards."""
    addr = visitors.norm_ip(f"2001:db8:{(uuid.uuid4().int & 0xEFFF) | 0x1000:x}::9")
    yield addr

    async def _cleanup(conn):
        await conn.execute("DELETE FROM audio_jobs WHERE anon_key = $1 OR client_ip = $1", addr)
        await conn.execute("DELETE FROM anon_usage WHERE anon_key = $1", addr)
        await conn.execute("DELETE FROM anon_ip_rules WHERE ip = $1", addr)
        await conn.execute("DELETE FROM llm_usage WHERE client_ip = $1", addr)
    sql(_cleanup)


def _visitor(addr: str | None) -> Principal:
    return Principal(kind="anonymous", via="none", anon_key=addr)


def _known_length(monkeypatch, seconds: float | None) -> list:
    """Make every recording `seconds` long (None = unreadable) and count the measurements."""
    calls: list = []

    async def fake(audio, filename=None, content_type=None):
        calls.append((len(audio), filename, content_type))
        return seconds
    monkeypatch.setattr(upload_limits, "audio_seconds", fake)
    return calls


def _check(who: Principal, audio: bytes = b"x" * 1000):
    return _with_db(lambda: upload_limits.check(who, audio, "call.mp3", "audio/mpeg"))


def _units(addr: str) -> int:
    return sql(lambda c: c.fetchval(
        "SELECT COALESCE(SUM(analyses), 0) FROM anon_usage WHERE anon_key = $1", addr)) or 0


def _jobs(addr: str) -> int:
    return sql(lambda c: c.fetchval(
        "SELECT COUNT(*) FROM audio_jobs WHERE anon_key = $1 OR client_ip = $1", addr))


def test_with_the_limit_off_nothing_is_measured(anon_cfg, ip, monkeypatch):
    calls = _known_length(monkeypatch, 99999.0)
    anon_cfg(max_audio_minutes=0)
    assert _check(_visitor(ip)) is None
    assert calls == []


def test_only_an_anonymous_visitor_we_can_tell_apart_is_asked(anon_cfg, ip, monkeypatch):
    calls = _known_length(monkeypatch, 600.0)
    anon_cfg(max_audio_minutes=5)
    assert _check(_visitor(ip))["body"]["code"] == "upload_too_long"
    assert len(calls) == 1
    for who in (Principal(kind="user", via="token", user_id=str(uuid.uuid4())),
                Principal(kind="tenant", via="api_key", client_id=str(uuid.uuid4())),
                Principal(kind="superadmin", via="admin_token"),
                _visitor(None)):
        assert _check(who) is None
    assert len(calls) == 1                      # nobody else's file was measured


def test_an_addresss_own_rule_replaces_the_tiers_value(api, anon_cfg, ip, monkeypatch):
    _known_length(monkeypatch, 600.0)           # a ten-minute recording
    anon_cfg(max_audio_minutes=5)
    assert _check(_visitor(ip))["body"]["limit_minutes"] == 5
    r = api.put(f"/admin/anonymous/ip-rules/{ip}", headers=ADMIN,
                json={"limits": {"max_audio_minutes": 30}, "note": "a partner"})
    assert r.status_code == 200, r.text
    assert _check(_visitor(ip)) is None
    # An explicit 0 for the address = no limit for it, and then nothing is measured either.
    api.put(f"/admin/anonymous/ip-rules/{ip}", headers=ADMIN,
            json={"limits": {"max_audio_minutes": 0}})
    calls = _known_length(monkeypatch, 99999.0)
    assert _check(_visitor(ip)) is None and calls == []
    # The other way round: no limit for the tier, a limit for this one address.
    anon_cfg(max_audio_minutes=0)
    api.put(f"/admin/anonymous/ip-rules/{ip}", headers=ADMIN,
            json={"limits": {"max_audio_minutes": 2}})
    _known_length(monkeypatch, 600.0)
    assert _check(_visitor(ip))["body"]["limit_minutes"] == 2


def test_nothing_is_measured_for_a_visitor_who_would_be_refused_anyway(api, anon_cfg, ip, monkeypatch):
    from fastapi import HTTPException

    calls = _known_length(monkeypatch, 600.0)
    # A file over the MB limit is left to `reserve`'s own 413.
    anon_cfg(max_audio_minutes=5, max_audio_mb=1)
    assert _check(_visitor(ip), b"x" * (1024 * 1024 + 1)) is None
    # A blocked address.
    anon_cfg(max_audio_minutes=5)
    api.put(f"/admin/anonymous/ip-rules/{ip}", headers=ADMIN, json={"blocked": True})
    with pytest.raises(HTTPException) as blocked:
        _check(_visitor(ip))
    assert blocked.value.status_code == 403
    api.delete(f"/admin/anonymous/ip-rules/{ip}", headers=ADMIN)
    # The day's allowance already used.
    sql(lambda c: c.execute(
        "INSERT INTO anon_usage (anon_key, day, analyses) VALUES ($1, CURRENT_DATE, 3) "
        "ON CONFLICT (anon_key, day) DO UPDATE SET analyses = 3", ip))
    with pytest.raises(HTTPException) as spent:
        _check(_visitor(ip))
    assert spent.value.status_code == 429
    # The tier switched off.
    anon_cfg(max_audio_minutes=5, enabled=False)
    with pytest.raises(HTTPException) as closed:
        _check(_visitor(ip))
    assert closed.value.status_code == 403
    assert calls == []


# ---------------------------------------------------------------------------
# The four doors
# ---------------------------------------------------------------------------
@pytest.fixture
def no_provider(monkeypatch):
    """Count the calls that would have gone to the speech-to-text provider, and answer them.

    `/recordings` first answers 502 on a deployment with no speech-to-text key (the test
    database has none), before the length is asked; that check is passed here so the test
    reaches the one it is about."""
    calls: list = []

    async def fake(client_id, audio, filename=None, content_type=None, **_kw):
        calls.append(filename)
        return {"text": "hello", "language_code": "en", "words": []}

    async def configured(*_needs):
        return await settings_store.get_effective()
    monkeypatch.setattr(voice, "transcribe", fake)
    monkeypatch.setattr(recordings, "_settings", configured)
    return calls


DOORS = ("/transcribe", "/analyze", "/sentiment", "/recordings")


@pytest.mark.parametrize("door", DOORS)
def test_a_recording_that_is_too_long_is_refused_at_every_anonymous_door_for_nothing(
        api, anon_cfg, ip, monkeypatch, no_provider, door):
    _known_length(monkeypatch, 754.4)
    anon_cfg(max_audio_minutes=5)
    r = api.post(door, headers={"X-Real-IP": ip},
                 files={"file": ("call.mp3", b"\xff\xfb\x90\x00" * 400, "audio/mpeg")})
    assert r.status_code == 413, r.text
    body = r.json()
    assert body["code"] == "upload_too_long"
    assert (body["limit_minutes"], body["seconds"]) == (5, 754)
    assert "12 min 34 s" in body["detail"]
    # It cost nothing: no unit of the day, no stored recording, no provider call.
    assert _units(ip) == 0 and _jobs(ip) == 0 and no_provider == []


@pytest.mark.parametrize("door", DOORS)
def test_a_recording_whose_length_cannot_be_read_is_refused_when_the_limit_is_on(
        api, anon_cfg, ip, monkeypatch, no_provider, door):
    _known_length(monkeypatch, None)
    anon_cfg(max_audio_minutes=5)
    r = api.post(door, headers={"X-Real-IP": ip},
                 files={"file": ("call.bin", b"\x01\x02\x03" * 500, "application/octet-stream")})
    assert r.status_code == 400, r.text
    assert r.json()["code"] == "upload_length_unknown" and r.json()["limit_minutes"] == 5
    assert _units(ip) == 0 and _jobs(ip) == 0 and no_provider == []


def test_a_recording_within_the_limit_goes_on_as_before(api, anon_cfg, ip, monkeypatch, no_provider):
    calls = _known_length(monkeypatch, 240.0)
    anon_cfg(max_audio_minutes=5)
    r = api.post("/transcribe", headers={"X-Real-IP": ip},
                 files={"file": ("call.mp3", b"\xff\xfb\x90\x00" * 400, "audio/mpeg")})
    assert r.status_code == 200, r.text
    assert r.json()["transcript"] == "hello"
    assert len(calls) == 1 and calls[0][1:] == ("call.mp3", "audio/mpeg")
    assert _units(ip) == 1 and no_provider == ["call.mp3"]


def test_a_signed_in_account_is_not_measured_at_the_door(api, anon_cfg, monkeypatch, no_provider):
    calls = _known_length(monkeypatch, 99999.0)
    anon_cfg(max_audio_minutes=1)
    r = api.post("/transcribe", headers=ADMIN,
                 files={"file": ("call.mp3", b"\xff\xfb\x90\x00" * 400, "audio/mpeg")})
    assert r.status_code == 200, r.text
    assert calls == []


@needs_ffmpeg
def test_a_real_file_through_the_real_measurement(api, anon_cfg, ip, no_provider, tmp_path):
    """Nothing faked but the provider: 75 seconds of GSM, as a PBX records it."""
    gsm = _tone(tmp_path, "pbx.gsm", 75, "-ar", "8000", "-f", "gsm")
    anon_cfg(max_audio_minutes=1)
    r = api.post("/transcribe", headers={"X-Real-IP": ip},
                 files={"file": ("pbx.gsm", gsm, "audio/x-gsm")})
    assert r.status_code == 413, r.text
    assert r.json()["code"] == "upload_too_long" and r.json()["seconds"] == 75
    assert _units(ip) == 0 and no_provider == []
    anon_cfg(max_audio_minutes=2)
    r = api.post("/transcribe", headers={"X-Real-IP": ip},
                 files={"file": ("pbx.gsm", gsm, "audio/x-gsm")})
    assert r.status_code == 200, r.text
    assert _units(ip) == 1 and no_provider == ["pbx.gsm"]


# ---------------------------------------------------------------------------
# The console saves it and the visitor is told
# ---------------------------------------------------------------------------
def test_the_limit_is_saved_from_the_console_and_shown_to_the_visitor(api, anon_cfg, ip):
    anon_cfg()
    assert api.get("/limits", headers={"X-Real-IP": ip}).json()["max_audio_minutes"] == 0
    r = api.put("/admin/anonymous-limits", headers=ADMIN, json={"max_audio_minutes": 15})
    assert r.status_code == 200, r.text
    assert r.json()["max_audio_minutes"] == 15
    assert api.get("/admin/anonymous-limits", headers=ADMIN).json()["max_audio_minutes"] == 15
    assert api.put("/admin/anonymous-limits", headers=ADMIN,
                   json={"max_audio_minutes": -1}).status_code == 422
    assert api.get("/limits", headers={"X-Real-IP": ip}).json()["max_audio_minutes"] == 15
    # The address's own value is the one its own page shows.
    api.put(f"/admin/anonymous/ip-rules/{ip}", headers=ADMIN,
            json={"limits": {"max_audio_minutes": 45}})
    assert api.get("/limits", headers={"X-Real-IP": ip}).json()["max_audio_minutes"] == 45
    # A visitor the server cannot tell apart is still told the tier's number.
    assert api.get("/limits").json().get("max_audio_minutes") in (15, None)


def test_the_rule_list_names_the_key_so_the_console_can_offer_it(api):
    rules = api.get("/admin/anonymous/ip-rules", headers=ADMIN).json()
    assert "max_audio_minutes" in rules["limit_keys"]
