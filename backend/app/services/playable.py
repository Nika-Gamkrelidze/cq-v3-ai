"""A stored recording in a form the browser's <audio> player can play.

Speech-to-text providers read almost anything; browsers do not. A contact centre's PBX often
records in a telephony codec - GPI's Asterisk writes raw GSM 6.10 (`.gsm`, `audio/x-gsm`) - and
no browser decodes that: the player stays at 0:00 / 0:00, greyed, and cannot be clicked
(reported 2026-12-09 on the embedded call report; the bytes themselves were served correctly).

So the players' routes (`/reports/calls/{id}/audio`, `/recordings/{id}/audio`) ask `for_player`
for the file to serve: the stored file itself when browsers play its format, otherwise a small
MP3 copy made with ffmpeg on the first request and kept beside the original
(`<original><media.PLAY_SUFFIX>`). The copy shares the original's life: `media.delete`, which
the retention purge calls, removes both, so the 90-day rule (media.MAX_DAYS) holds for it too.

Never blocks the player: if ffmpeg is missing or cannot read the file, the original is served,
which is exactly what happened before this module existed.
"""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import struct
from pathlib import Path

from .media import PLAY_SUFFIX, PLAY_PART_SUFFIX

log = logging.getLogger("cq")

# Containers every current browser plays (Chrome, Edge, Firefox, Safari): served as stored.
_PLAYS = {".mp3", ".m4a", ".aac", ".mp4", ".ogg", ".oga", ".opus", ".webm", ".flac"}
# WAV is a container: browsers play PCM and float in it, not GSM, A-law/mu-law, ADPCM, ...
_WAV_PCM = {1, 3}           # WAVE_FORMAT_PCM, WAVE_FORMAT_IEEE_FLOAT
_WAV_EXTENSIBLE = 0xFFFE    # the real codec is in the sub-format GUID's first two bytes
# Raw GSM has no header, so ffmpeg must be told what it is when the name does not say.
_GSM_TYPES = {"audio/x-gsm", "audio/gsm"}

# 16 kHz mono 32 kbit/s: MPEG-2 Layer III, which every browser decodes (8 kHz would be MPEG-2.5,
# which not all do), about 1 MB for four minutes. Phone audio has nothing above 4 kHz anyway.
_ARGS = ("-vn", "-ac", "1", "-ar", "16000", "-b:a", "32k", "-f", "mp3")
_TIMEOUT_S = 120
_SLOTS = asyncio.Semaphore(2)          # conversions at once in this process
# One conversion per file (the api runs ONE uvicorn worker): path -> [lock, requests using it].
_LOCKS: dict[str, list] = {}


def copy_path(path: Path) -> Path:
    """Where the playable copy of `path` lives."""
    return path.with_name(path.name + PLAY_SUFFIX)


def _wav_codec(path: Path) -> int | None:
    """The format tag of a RIFF/WAVE file's `fmt ` chunk, or None when it cannot be read."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
                return None
            for _ in range(64):          # a few chunks (LIST, fact, ...) may come first
                chunk = f.read(8)
                if len(chunk) < 8:
                    return None
                cid, size = chunk[:4], struct.unpack("<I", chunk[4:])[0]
                if cid == b"fmt ":
                    body = f.read(min(size, 40))
                    if len(body) < 2:
                        return None
                    tag = struct.unpack("<H", body[:2])[0]
                    if tag == _WAV_EXTENSIBLE and len(body) >= 26:
                        tag = struct.unpack("<H", body[24:26])[0]
                    return tag
                f.seek(size + (size & 1), os.SEEK_CUR)
    except OSError:
        return None
    return None


def browser_plays(path: Path) -> bool:
    """True when browsers can play the stored file as it is."""
    ext = path.suffix.lower()
    if ext in _PLAYS:
        return True
    if ext == ".wav":
        return _wav_codec(path) in _WAV_PCM
    return False


async def _convert(src: Path, dest: Path, content_type: str | None) -> bool:
    part = dest.with_name(src.name + PLAY_PART_SUFFIX)
    hint = ("-f", "gsm") if (src.suffix.lower() != ".gsm"
                             and (content_type or "").split(";")[0].strip().lower() in _GSM_TYPES) else ()
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-nostdin", "-y", "-v", "error", *hint, "-i", str(src), *_ARGS, str(part),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        try:
            _, err = await asyncio.wait_for(proc.communicate(), timeout=_TIMEOUT_S)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise RuntimeError("timed out")
        if proc.returncode != 0:
            raise RuntimeError((err or b"").decode(errors="replace")[-300:].strip() or "ffmpeg failed")
        if not part.is_file() or part.stat().st_size == 0:
            raise RuntimeError("no output")
        os.replace(part, dest)           # readers see the whole file or none
        return True
    except Exception as exc:  # noqa: BLE001 - the player falls back to the original
        log.warning("playable: could not convert %s for the player (%s)", src.name, exc)
        return False
    finally:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass


async def for_player(path: Path, content_type: str | None = None) -> tuple[Path, bool]:
    """The file the player should get, and whether it is the MP3 copy (served as audio/mpeg)."""
    if browser_plays(path):
        return path, False
    dest = copy_path(path)
    if dest.is_file():
        return dest, True
    if shutil.which("ffmpeg") is None:
        return path, False
    key = str(path)
    entry = _LOCKS.setdefault(key, [asyncio.Lock(), 0])
    entry[1] += 1
    try:
        async with entry[0]:
            if dest.is_file():           # another request made it while this one waited
                return dest, True
            async with _SLOTS:
                made = await _convert(path, dest, content_type)
    finally:
        entry[1] -= 1
        if entry[1] == 0:                # the last one out forgets the file
            _LOCKS.pop(key, None)
    return (dest, True) if made else (path, False)


def player_name(filename: str | None, fallback: str) -> str:
    """The download name of the copy: the recording's own name with .mp3."""
    stem = (filename or "").rsplit("/", 1)[-1]
    stem = stem.rsplit(".", 1)[0] if "." in stem else stem
    return (stem or fallback) + ".mp3"
