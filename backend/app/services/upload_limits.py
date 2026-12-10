"""How LONG a recording an anonymous visitor may upload (2026-12-10, owner's request).

`max_audio_mb` bounds the size of an upload, and size says little about length: a phone call
in a telephony codec (GSM 13 kbit/s, Opus 8 to 12 kbit/s) is about 100 KB a minute, so the
default 10 MB admits well over an hour, and speech-to-text is paid for by the length. This is
the limit on the length itself:

  * ``max_audio_minutes``   the longest recording one upload may be, in minutes. 0 = off.

Like every anonymous limit it may have its own value for one address (`anon_ip_rules`), and it
is asked only of an anonymous visitor we can tell apart: accounts, workspaces and the operator
are not limited by it.

WHERE IT IS ASKED. At every anonymous door that sends an uploaded recording to an AI provider:
`POST /transcribe`, `/analyze`, `/sentiment` and `/recordings`. Not the audio converter: it
pays no provider, and its own daily file count is its limit. The check runs BEFORE
`limits.reserve`, so a refused file costs the visitor no daily unit and us no tokens.

HOW THE LENGTH IS READ. Not from the container's header: a header is a claim (an MP3 cut in
half still says its old length, a browser's own WebM recording says nothing, a VBR MP3 with no
header is guessed from its bitrate). ffmpeg walks the audio packets without decoding them
(`-c copy -f null`) and the time it reaches is the length: about 60 ms for a file of a few MB.
Only when that pass reaches no time at all is the audio decoded. Raw GSM has no header, so its
name or content type tells ffmpeg what it is, as `playable.py` does.

WHEN THE LENGTH CANNOT BE READ and the limit is on, the upload is REFUSED: the anonymous tier
fails closed. The visitor can convert the file to MP3 or WAV with the converter on the same
page, or sign in. With the limit off nothing is measured and no process is started.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import tempfile

log = logging.getLogger("cq")

KEY = "max_audio_minutes"

# An encoder pads the last frame: a "5 minute" MP3 is 5:00.05. One second of grace keeps a
# limit of 5 minutes meaning "a five-minute recording passes".
GRACE_S = 1.0
# One clock for the whole measurement, the wait for a free slot included.
_TIMEOUT_S = 20
_AT_ONCE = 2                           # measurements at once in this process
_GSM_TYPES = {"audio/x-gsm", "audio/gsm"}
_EXT_RE = re.compile(r"^\.[a-z0-9]{1,8}$")
_TIME_RE = re.compile(rb"^out_time_(?:us|ms)=(\d+)\s*$", re.M)   # both are microseconds


def minutes_of(cfg: dict) -> int:
    """The limit in whole minutes from the (already per-address) anonymous settings; 0 (also
    absent, negative, not a number) = no limit."""
    raw = (cfg or {}).get(KEY)
    if raw in (None, "") or isinstance(raw, bool):
        return 0
    try:
        return max(int(float(raw)), 0)
    except (TypeError, ValueError):
        log.warning("anonymous %s is not a number: %r; ignoring it", KEY, raw)
        return 0


# ---------------------------------------------------------------------------
# How long does this recording play
# ---------------------------------------------------------------------------
_slots: tuple | None = None            # (event loop, its semaphore)


def _free_slot() -> asyncio.Semaphore:
    """The semaphore of the running loop, made on first use: a semaphore belongs to the loop
    it first waited in, and the tests run this from more than one."""
    global _slots
    loop = asyncio.get_running_loop()
    if _slots is None or _slots[0] is not loop:
        _slots = (loop, asyncio.Semaphore(_AT_ONCE))
    return _slots[1]


def _suffix(filename: str | None) -> str:
    """The file's own extension when it is a plain one: ffmpeg reads a headerless format
    (raw GSM) by its name. Anything odd is dropped rather than put into a path."""
    ext = os.path.splitext(filename or "")[1].lower()
    return ext if _EXT_RE.match(ext) else ""


def _write(fd: int, data: bytes) -> None:
    with os.fdopen(fd, "wb") as f:
        f.write(data)


async def _reached(path: str, hint: tuple[str, ...], *, decode: bool) -> float | None:
    """The time ffmpeg reaches at the end of the first audio stream, in seconds; None when it
    reads no audio. `decode=False` walks the packets only."""
    codec = () if decode else ("-c", "copy")
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-nostdin", "-v", "error", "-nostats", "-progress", "pipe:1",
        *hint, "-i", path, "-map", "0:a:0", *codec, "-f", "null", "-",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        out, _ = await proc.communicate()
    except BaseException:
        # Cancelled by the clock (or the request went away): do not leave ffmpeg running.
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        await proc.wait()
        raise
    if proc.returncode != 0:
        return None
    times = _TIME_RE.findall(out or b"")
    if not times:
        return None
    seconds = int(times[-1]) / 1_000_000
    return seconds if seconds > 0 else None


async def _measure(audio: bytes, filename: str | None, content_type: str | None) -> float | None:
    ext = _suffix(filename)
    kind = (content_type or "").split(";")[0].strip().lower()
    hint = ("-f", "gsm") if (ext != ".gsm" and kind in _GSM_TYPES) else ()
    fd, path = tempfile.mkstemp(prefix="cq-length-", suffix=ext)
    try:
        await asyncio.to_thread(_write, fd, audio)
        async with _free_slot():
            seconds = await _reached(path, hint, decode=False)
            if seconds is None:
                seconds = await _reached(path, hint, decode=True)
        return seconds
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


async def audio_seconds(audio: bytes | None, filename: str | None = None,
                        content_type: str | None = None) -> float | None:
    """How long the recording plays, in seconds; None when that cannot be read (not audio, a
    video with no sound, ffmpeg missing, the clock ran out). Never raises."""
    if not audio or shutil.which("ffmpeg") is None:
        return None
    try:
        return await asyncio.wait_for(_measure(audio, filename, content_type), timeout=_TIMEOUT_S)
    except asyncio.TimeoutError:
        log.warning("upload length: gave up on %r after %s s (%s bytes)",
                    filename, _TIMEOUT_S, len(audio))
        return None
    except Exception as exc:  # noqa: BLE001 - an unreadable length is an answer, not a crash
        log.warning("upload length: could not read %r (%s)", filename, exc)
        return None


# ---------------------------------------------------------------------------
# The rule
# ---------------------------------------------------------------------------
def _refusal(status: int, code: str, detail: str, **numbers) -> dict:
    return {"status": status, "body": {"detail": detail, "code": code, **numbers}}


def _spoken(seconds: int) -> str:
    """75 -> "1 min 15 s", 600 -> "10 min", 40 -> "40 s"."""
    m, s = divmod(max(int(seconds), 0), 60)
    if not m:
        return f"{s} s"
    return f"{m} min {s} s" if s else f"{m} min"


def _minutes(n: int) -> str:
    """"1 minute", "5 minutes": the limit as an API caller reads it."""
    return f"{n} minute" if n == 1 else f"{n} minutes"


def decide(limit_minutes: int, seconds: float | None) -> dict | None:
    """The whole rule, with no I/O: None = allowed, else {status, body} for the response.
    `seconds` is the measured length, None when it could not be read. `body.code` is what the
    page translates; `detail` is the English sentence an API caller reads."""
    if not limit_minutes or limit_minutes <= 0:
        return None
    if seconds is None:
        return _refusal(400, "upload_length_unknown",
                        "The length of this recording could not be read, and without an "
                        f"account a recording can be up to {_minutes(limit_minutes)} long. "
                        "Convert it to MP3 or WAV and send it again, or sign in.",
                        limit_minutes=limit_minutes)
    if seconds > limit_minutes * 60 + GRACE_S:
        length = int(round(seconds))
        return _refusal(413, "upload_too_long",
                        f"Without an account a recording can be up to {_minutes(limit_minutes)} "
                        f"long; this one is {_spoken(length)}. Send a shorter one or sign in.",
                        limit_minutes=limit_minutes, seconds=length)
    return None


async def check(principal, audio: bytes, filename: str | None = None,
                content_type: str | None = None) -> dict | None:
    """May this caller upload this recording? None = yes, else {status, body}.

    Only an anonymous visitor we can tell apart is asked (a visitor with no key is refused by
    `limits.reserve` with its 503 a line later). Nothing is measured for somebody who would be
    refused anyway: a file over the MB limit is left to `reserve`'s own 413, and `limits.check`
    raises for a closed tier, a blocked address, a spent allowance or a spent day, exactly as
    `reserve` words it. So ffmpeg runs only for an upload that would otherwise go to the
    provider."""
    if getattr(principal, "kind", None) != "anonymous" or not principal.anon_key:
        return None
    from . import limits            # late: limits imports this module for its snapshot
    cfg = await limits.address_settings(principal.anon_key)
    limit = minutes_of(cfg)
    if not limit:
        return None
    try:
        mb = int(cfg.get("max_audio_mb") or 0)
    except (TypeError, ValueError):
        mb = 0
    if mb and len(audio or b"") > mb * 1024 * 1024:
        return None
    await limits.check(principal, "analyses")
    seconds = await audio_seconds(audio, filename, content_type)
    refusal = decide(limit, seconds)
    if refusal:
        log.info("anonymous upload refused %s ip=%s seconds=%s limit_minutes=%s",
                 refusal["body"]["code"], principal.anon_key,
                 None if seconds is None else int(round(seconds)), limit)
    return refusal
