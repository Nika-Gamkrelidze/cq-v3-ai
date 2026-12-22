"""What an anonymous visitor may turn into SPEECH: how much text, how long a clip, how much a day.

`limits.reserve(principal, "tts")` counts clips. A clip is anything from one word to the
product's 5,000 characters, so the count says little about what the day costs or how much
audio leaves the server. These four limits are about the speech itself (2026-12-10, owner's
request), every one 0 = off until the operator sets a number in *Anonymous limits*, and every
one may have its own value for one address (`anon_ip_rules`):

  * ``max_tts_chars``             characters in one clip
  * ``max_tts_seconds``           the longest clip, in seconds
  * ``max_tts_chars_per_day``     characters per address per day
  * ``max_tts_minutes_per_day``   minutes of generated audio per address per day

THE LENGTH OF A CLIP IS NOT KNOWN UNTIL IT EXISTS. So the two limits that are about audio
length are checked against an ESTIMATE made from the text before anything is generated
(characters / `chars_per_second()`), and that rate is measured on this deployment's own clips
once there are enough of them. The day's total is the opposite: it adds up what was really
generated (`tts_requests.audio_seconds`, measured from the MP3 by `mp3_seconds`), and only
the clip being asked for is estimated. A limit in seconds is therefore "about", and every
sentence that reaches a visitor or an operator says so.

A refusal here costs the visitor nothing: `routers/tts.py` asks before it reserves the day's
clip. The day is UTC, like every other anonymous counter. The checks read what finished
clips left in `tts_requests`; they do not lock. What makes a daily limit hold for requests
sent at the same instant is `anon_gate`: `/tts` runs one request at a time per anonymous
address, from this check until the clip's row is written, so the second request reads the
first one's clip. Different addresses run side by side; each has its own limits.
"""
from __future__ import annotations

import logging
import time

from ..db import pool
from . import visitors

log = logging.getLogger("cq")

KEYS = ("max_tts_chars", "max_tts_seconds", "max_tts_chars_per_day", "max_tts_minutes_per_day")

# The providers' own rule of thumb (ElevenLabs: 1,000 characters is about a minute of audio).
# Used until this deployment has measured its own.
DEFAULT_CHARS_PER_SECOND = 1000 / 60
# A measured rate outside this band is a measurement fault (a silent clip, a clip of digits
# read out one by one), not a speaking rate.
_RATE_MIN, _RATE_MAX = 6.0, 30.0
_RATE_MIN_CLIPS = 20
_RATE_DAYS = 30
_RATE_TTL_S = 600
_rate_cache: tuple[float, float] | None = None      # (expires_at monotonic, chars per second)


# ---------------------------------------------------------------------------
# How long is this MP3
# ---------------------------------------------------------------------------
_BITRATES_V1 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
_BITRATES_V2 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)
_SAMPLE_RATES = {3: (44100, 48000, 32000),       # MPEG 1
                 2: (22050, 24000, 16000),       # MPEG 2
                 0: (11025, 12000, 8000)}        # MPEG 2.5
_MAX_JUNK = 64 * 1024      # bytes that are not a frame before we call it "not an MP3"


def mp3_seconds(data: bytes | None) -> float | None:
    """The playing time of an MP3 (MPEG 1 / 2 / 2.5, Layer III), by walking its frames; None
    when it is not one. No subprocess and no library: both text-to-speech providers answer
    with an MP3, a frame header says how long the frame plays, and a five-minute clip is
    about 11,000 frames. A leading ID3 tag is skipped; bytes that are not a frame are stepped
    over, up to `_MAX_JUNK` of them (a WAV or an error page ends there, not after a scan of
    every byte)."""
    if not data or len(data) < 4:
        return None
    pos, n = 0, len(data)
    if data[:3] == b"ID3" and n >= 10:
        size = ((data[6] & 0x7F) << 21) | ((data[7] & 0x7F) << 14) | ((data[8] & 0x7F) << 7) | (data[9] & 0x7F)
        pos = 10 + size + (10 if data[5] & 0x10 else 0)
    seconds, frames, junk = 0.0, 0, 0
    while pos + 4 <= n:
        b1, b2 = data[pos + 1], data[pos + 2]
        length = 0
        if data[pos] == 0xFF and (b1 & 0xE0) == 0xE0:
            version, layer = (b1 >> 3) & 0x03, (b1 >> 1) & 0x03
            bitrate_i, rate_i, padding = (b2 >> 4) & 0x0F, (b2 >> 2) & 0x03, (b2 >> 1) & 0x01
            if version != 1 and layer == 1 and 0 < bitrate_i < 15 and rate_i < 3:
                rate = _SAMPLE_RATES[version][rate_i]
                if version == 3:
                    kbps, samples = _BITRATES_V1[bitrate_i], 1152
                else:
                    kbps, samples = _BITRATES_V2[bitrate_i], 576
                length = (samples // 8) * kbps * 1000 // rate + padding
                if length >= 4:
                    seconds += samples / rate
                    frames += 1
                    pos += length
                    continue
        # Not a frame here: jump to the next byte that could start one.
        nxt = data.find(b"\xff", pos + 1)
        if nxt < 0:
            break
        junk += nxt - pos
        if junk > _MAX_JUNK:
            break
        pos = nxt
    return round(seconds, 2) if frames >= 3 else None


# ---------------------------------------------------------------------------
# Characters a second, on this deployment
# ---------------------------------------------------------------------------
def _clamp_rate(chars: float, seconds: float, clips: int) -> float:
    """The measured rate when there is enough to measure and it is a speaking rate at all."""
    if clips < _RATE_MIN_CLIPS or seconds <= 0 or chars <= 0:
        return DEFAULT_CHARS_PER_SECOND
    rate = chars / seconds
    return rate if _RATE_MIN <= rate <= _RATE_MAX else DEFAULT_CHARS_PER_SECOND


async def _measure() -> tuple[float, int]:
    """→ (characters a second, clips measured): the rate of the last 30 days' clips whose
    length is known, or the rule of thumb when they are too few or give no speaking rate."""
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            f"""SELECT COALESCE(SUM(text_chars), 0)::float8 AS chars,
                       COALESCE(SUM(audio_seconds), 0)::float8 AS seconds,
                       COUNT(*)::bigint AS clips
                  FROM tts_requests
                 WHERE audio_seconds > 0 AND text_chars > 0
                   AND created_at >= now() - interval '{_RATE_DAYS} days'""")
    return _clamp_rate(row["chars"], row["seconds"], row["clips"]), int(row["clips"])


async def chars_per_second() -> float:
    """How many characters this deployment's voices speak in a second: measured over the last
    30 days of clips whose length is known, the providers' rule of thumb until there are 20.
    One number for every language on purpose: the page shows a visitor the same limit the
    server enforces, and a rate per language would need the language before the first
    keystroke. Cached for ten minutes; a database fault falls back to the rule of thumb."""
    global _rate_cache
    now = time.monotonic()
    if _rate_cache and _rate_cache[0] > now:
        return _rate_cache[1]
    rate = DEFAULT_CHARS_PER_SECOND
    try:
        rate, _ = await _measure()
    except Exception:  # noqa: BLE001 — an estimate must never fail a request
        log.exception("speech rate lookup failed; using the default")
    _rate_cache = (now + _RATE_TTL_S, rate)
    return rate


async def rate_info() -> dict:
    """For the console's hint under the speech limits: the rate a limit in seconds is turned
    into characters with, and whether it was measured here or is still the rule of thumb."""
    rate, clips = await _measure()
    # The rate is sent unrounded: the console multiplies it by the seconds box to show the
    # same character count `clip_chars_limit` enforces (a rounded 16.7 said 334 where the
    # server allows 333). It is rounded only where it is displayed.
    return {"chars_per_second": rate, "clips": clips,
            "measured": clips >= _RATE_MIN_CLIPS and rate != DEFAULT_CHARS_PER_SECOND,
            "needs_clips": _RATE_MIN_CLIPS}


def forget_rate() -> None:
    """Drop the cached rate (tests; nothing in the app needs it sooner than ten minutes)."""
    global _rate_cache
    _rate_cache = None


def estimate_seconds(chars: int, rate: float) -> float:
    return max(int(chars), 0) / (rate if rate > 0 else DEFAULT_CHARS_PER_SECOND)


# ---------------------------------------------------------------------------
# The limits as they apply to one address, and what it has used today
# ---------------------------------------------------------------------------
def _whole(raw) -> int:
    """A limit as a whole number; 0 (also absent, negative, not a number) = no limit."""
    if raw in (None, "") or isinstance(raw, bool):
        return 0
    try:
        return max(int(float(raw)), 0)
    except (TypeError, ValueError):
        log.warning("anonymous speech limit is not a number: %r; ignoring it", raw)
        return 0


def caps_of(cfg: dict) -> dict:
    """{clip_chars, clip_seconds, day_chars, day_seconds} from the (already per-address)
    anonymous settings. 0 = no limit."""
    return {"clip_chars": _whole(cfg.get("max_tts_chars")),
            "clip_seconds": _whole(cfg.get("max_tts_seconds")),
            "day_chars": _whole(cfg.get("max_tts_chars_per_day")),
            "day_seconds": _whole(cfg.get("max_tts_minutes_per_day")) * 60}


def clip_chars_limit(caps: dict, rate: float) -> int:
    """The most characters one clip may have under both per-clip limits; 0 = no limit. The
    seconds limit is turned into characters at the measured rate, so the page can count down
    one number while the visitor types."""
    by_seconds = int(caps["clip_seconds"] * rate) if caps["clip_seconds"] else 0
    both = [v for v in (caps["clip_chars"], by_seconds) if v > 0]
    return min(both) if both else 0


async def used_today(ip: str, rate: float) -> tuple[int, float]:
    """(characters, seconds of audio) this address has generated since midnight UTC. A clip
    whose length could not be measured counts at the estimate for its text."""
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            """SELECT COALESCE(SUM(text_chars), 0)::bigint AS chars,
                      COALESCE(SUM(audio_seconds), 0)::float8 AS seconds,
                      COALESCE(SUM(text_chars) FILTER (WHERE audio_seconds IS NULL), 0)::bigint
                          AS unmeasured_chars
                 FROM tts_requests
                WHERE principal_type = 'anonymous' AND client_ip = $1 AND created_at >= $2""",
            ip, visitors.day_start())
    return int(row["chars"]), float(row["seconds"]) + estimate_seconds(row["unmeasured_chars"], rate)


def _refusal(status: int, code: str, detail: str, **numbers) -> dict:
    return {"status": status, "body": {"detail": detail, "code": code, **numbers}}


def decide(caps: dict, *, chars: int, rate: float, used_chars: int, used_seconds: float) -> dict | None:
    """The whole rule, with no I/O: None = allowed, else {status, body} for the response.
    Per-clip limits first (400: this text can never pass), then the day (429: come back
    tomorrow or sign in). `body.code` is what the page translates; `detail` is the English
    sentence an API caller reads."""
    limit = clip_chars_limit(caps, rate)
    if limit and chars > limit:
        if caps["clip_chars"] and limit == caps["clip_chars"]:
            return _refusal(400, "tts_text_too_long",
                            f"Without an account one clip can have up to {limit:,} characters; "
                            f"this text has {chars:,}. Shorten it or sign in.",
                            limit=limit, chars=chars)
        return _refusal(400, "tts_clip_too_long",
                        f"Without an account one clip can be about {caps['clip_seconds']} seconds "
                        f"long, which is about {limit:,} characters; this text has {chars:,}. "
                        "Shorten it or sign in.",
                        limit=limit, chars=chars, seconds=caps["clip_seconds"])
    if caps["day_chars"]:
        left = max(caps["day_chars"] - used_chars, 0)
        if chars > left:
            return _refusal(429, "tts_daily_chars",
                            f"Without an account you can turn {caps['day_chars']:,} characters a "
                            f"day into speech; {left:,} are left today and this text has "
                            f"{chars:,}. Shorten it or sign in.",
                            limit=caps["day_chars"], left=left, chars=chars)
    if caps["day_seconds"]:
        left_s = max(caps["day_seconds"] - used_seconds, 0.0)
        needs = estimate_seconds(chars, rate)
        if needs > left_s:
            minutes = caps["day_seconds"] // 60
            return _refusal(429, "tts_daily_audio",
                            f"Without an account you can generate about {minutes} minutes of "
                            f"speech a day; about {int(left_s)} seconds are left today and this "
                            f"text needs about {int(round(needs))}. Shorten it or sign in.",
                            minutes=minutes, left=int(left_s), needs=int(round(needs)))
    return None


async def registered_clip_chars() -> int:
    """The most characters ONE speech request may have for a registered account without a
    tenant (`app_settings 'registered'.max_tts_chars`); 0 = no limit."""
    from . import settings_store
    return _whole((await settings_store.get_registered_config()).get("max_tts_chars"))


def decide_account(chars: int, limit: int) -> dict | None:
    """The registered account's whole rule: one request, no daily total."""
    if limit and chars > limit:
        return _refusal(400, "tts_account_text_too_long",
                        f"One clip can have up to {limit:,} characters; this text has "
                        f"{chars:,}. Shorten it.", limit=limit, chars=chars)
    return None


async def check(principal, chars: int) -> dict | None:
    """May this caller turn `chars` characters into one clip right now? None = yes. An
    anonymous visitor we can tell apart is asked against the anonymous limits, a registered
    account (no tenant) against its one per-request limit; workspaces and the operator have
    none here, and a visitor with no key is refused by `limits.reserve` (503) a line later."""
    if getattr(principal, "kind", None) == "user":
        refusal = decide_account(chars, await registered_clip_chars())
        if refusal:
            log.info("account speech limit user=%s chars=%s", principal.user_id, chars)
        return refusal
    if getattr(principal, "kind", None) != "anonymous" or not principal.anon_key:
        return None
    from . import limits            # late: limits imports this module for its snapshot
    caps = caps_of(await limits.address_settings(principal.anon_key))
    if not any(caps.values()):
        return None
    rate = await chars_per_second()
    used_chars, used_seconds = 0, 0.0
    if caps["day_chars"] or caps["day_seconds"]:
        used_chars, used_seconds = await used_today(principal.anon_key, rate)
    refusal = decide(caps, chars=chars, rate=rate, used_chars=used_chars, used_seconds=used_seconds)
    if refusal:
        log.info("anonymous speech limit %s ip=%s chars=%s", refusal["body"]["code"],
                 principal.anon_key, chars)
    return refusal


async def snapshot(anon_key: str, cfg: dict) -> dict | None:
    """The speech limits for the public page's banner and character counter, or None when
    none is set (then no query runs at all). `cfg` is already this address's settings."""
    caps = caps_of(cfg)
    if not any(caps.values()):
        return None
    rate = await chars_per_second()
    used_chars, used_seconds = 0, 0.0
    if caps["day_chars"] or caps["day_seconds"]:
        used_chars, used_seconds = await used_today(anon_key, rate)
    clip = clip_chars_limit(caps, rate)
    left_chars = max(caps["day_chars"] - used_chars, 0) if caps["day_chars"] else None
    left_seconds = max(int(caps["day_seconds"] - used_seconds), 0) if caps["day_seconds"] else None
    # What the day still allows in characters, whichever daily limit is tighter: the page
    # shows ONE "left today" number, and it must be the one the server will enforce.
    by_audio = int(left_seconds * rate) if left_seconds is not None else None
    day_left = min((v for v in (left_chars, by_audio) if v is not None), default=None)
    return {
        "clip_chars": clip or None,
        "clip_seconds": caps["clip_seconds"] or None,
        "chars_per_day": caps["day_chars"] or None,
        "chars_left": left_chars,
        "minutes_per_day": (caps["day_seconds"] // 60) or None,
        "seconds_left": left_seconds,
        "day_chars_left": day_left,
        "chars_per_second": round(rate, 2),
    }
