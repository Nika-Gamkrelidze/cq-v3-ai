"""services/playable.py: the players get a format browsers decode (2026-12-09: GPI's PBX records raw
GSM, and the embedded report's player stayed at 0:00, greyed). No database; the conversion tests
need ffmpeg and skip without it."""
import asyncio
import shutil
import struct
import subprocess

import pytest

from app.services import media, playable

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg/ffprobe not installed")


def _wav(path, tag, extensible_sub=None):
    """A RIFF/WAVE header with the given format tag (and a LIST chunk before `fmt `)."""
    fmt = struct.pack("<HHIIHH", tag, 1, 8000, 16000, 2, 16)
    if extensible_sub is not None:
        fmt += struct.pack("<HHI", 22, 16, 4) + struct.pack("<H", extensible_sub) + b"\x00" * 14
    body = b"WAVE" + b"LIST" + struct.pack("<I", 4) + b"INFO" + b"fmt " + struct.pack("<I", len(fmt)) + fmt
    body += b"data" + struct.pack("<I", 4) + b"\x00\x00\x00\x00"
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
    return path


def _gsm(path, seconds=2):
    """A real raw GSM 6.10 file, like Asterisk writes."""
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "lavfi", "-i",
                    f"sine=frequency=440:duration={seconds}", "-ar", "8000", "-ac", "1",
                    "-c:a", "gsm", "-f", "gsm", str(path)], check=True)
    return path


def _probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,sample_rate:format=duration",
                          "-of", "default=nw=1", str(path)], capture_output=True, text=True, check=True).stdout
    return dict(line.split("=", 1) for line in out.split())


def test_what_browsers_play_as_stored(tmp_path):
    for ext in (".mp3", ".m4a", ".aac", ".mp4", ".ogg", ".oga", ".opus", ".webm", ".flac", ".MP3"):
        assert playable.browser_plays(tmp_path / f"a{ext}"), ext
    for ext in (".gsm", ".amr", ".wma", ".3gp", ".bin", ".aiff", ".mov", ""):
        assert not playable.browser_plays(tmp_path / f"a{ext}"), ext


def test_a_wav_is_judged_by_its_codec(tmp_path):
    assert playable.browser_plays(_wav(tmp_path / "pcm.wav", 1))
    assert playable.browser_plays(_wav(tmp_path / "float.wav", 3))
    assert playable.browser_plays(_wav(tmp_path / "ext.wav", 0xFFFE, extensible_sub=1))
    assert not playable.browser_plays(_wav(tmp_path / "gsm.wav", 0x31))      # Asterisk "wav49"
    assert not playable.browser_plays(_wav(tmp_path / "ulaw.wav", 7))
    assert not playable.browser_plays(_wav(tmp_path / "alaw.wav", 6))
    assert not playable.browser_plays(_wav(tmp_path / "ext-ulaw.wav", 0xFFFE, extensible_sub=7))
    (tmp_path / "junk.wav").write_bytes(b"not a riff file at all")
    assert not playable.browser_plays(tmp_path / "junk.wav")
    (tmp_path / "short.wav").write_bytes(b"RIFF")
    assert not playable.browser_plays(tmp_path / "short.wav")


def test_a_playable_file_is_served_as_it_is_and_ffmpeg_never_runs(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(asyncio, "create_subprocess_exec", lambda *a, **k: called.append(a))
    f = tmp_path / "x.mp3"
    f.write_bytes(b"ID3")
    assert asyncio.run(playable.for_player(f, "audio/mpeg")) == (f, False)
    assert called == [] and not playable.copy_path(f).exists()


def test_without_ffmpeg_the_original_is_served(tmp_path, monkeypatch):
    monkeypatch.setattr(playable.shutil, "which", lambda name: None)
    f = tmp_path / "x.gsm"
    f.write_bytes(b"\xd9" * 330)
    assert asyncio.run(playable.for_player(f, "audio/x-gsm")) == (f, False)


@needs_ffmpeg
def test_raw_gsm_becomes_an_mp3_copy_beside_it_once(tmp_path, monkeypatch):
    src = _gsm(tmp_path / "rec.gsm", seconds=3)
    before = src.read_bytes()
    path, converted = asyncio.run(playable.for_player(src, "audio/x-gsm"))
    assert converted and path == tmp_path / ("rec.gsm" + media.PLAY_SUFFIX)
    info = _probe(path)
    assert info["codec_name"] == "mp3" and info["sample_rate"] == "16000"
    assert abs(float(info["duration"]) - 3.0) < 0.2
    assert not list(tmp_path.glob("*.part")) and src.read_bytes() == before   # original untouched

    calls = []
    real = asyncio.create_subprocess_exec
    monkeypatch.setattr(asyncio, "create_subprocess_exec", lambda *a, **k: calls.append(a) or real(*a, **k))
    assert asyncio.run(playable.for_player(src, "audio/x-gsm")) == (path, True)
    assert calls == []                                    # the copy is reused, not made again


@needs_ffmpeg
def test_gsm_stored_without_its_extension_is_read_by_its_type(tmp_path):
    raw = _gsm(tmp_path / "tmp.gsm").read_bytes()
    src = tmp_path / "rec.bin"
    src.write_bytes(raw)
    path, converted = asyncio.run(playable.for_player(src, "audio/x-gsm"))
    assert converted and _probe(path)["codec_name"] == "mp3"


@needs_ffmpeg
def test_a_wav49_recording_is_converted(tmp_path):
    src = tmp_path / "rec.wav"
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1",
                    "-ar", "8000", "-ac", "1", "-c:a", "gsm_ms", str(src)], check=True)
    assert not playable.browser_plays(src)
    path, converted = asyncio.run(playable.for_player(src, "audio/wav"))
    assert converted and _probe(path)["codec_name"] == "mp3"


@needs_ffmpeg
def test_a_file_ffmpeg_cannot_read_falls_back_to_the_original(tmp_path):
    src = tmp_path / "rec.amr"
    src.write_bytes(b"this is not audio")
    assert asyncio.run(playable.for_player(src, "audio/amr")) == (src, False)
    assert not playable.copy_path(src).exists() and not list(tmp_path.glob("*.part"))


@needs_ffmpeg
def test_requests_at_the_same_moment_convert_once(tmp_path, monkeypatch):
    src = _gsm(tmp_path / "rec.gsm")
    calls = []
    real = asyncio.create_subprocess_exec
    monkeypatch.setattr(asyncio, "create_subprocess_exec", lambda *a, **k: calls.append(a) or real(*a, **k))

    async def many():
        return await asyncio.gather(*(playable.for_player(src, "audio/x-gsm") for _ in range(5)))

    results = asyncio.run(many())
    assert len(calls) == 1
    assert all(r == (playable.copy_path(src), True) for r in results)
    assert playable._LOCKS == {}                          # nothing left behind per file


def test_deleting_a_recording_deletes_its_playable_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "MEDIA_ROOT", tmp_path)
    rel = "2026/12/0b5c3f2e-1111-4222-8333-944455556666.gsm"
    orig = tmp_path / rel
    orig.parent.mkdir(parents=True)
    orig.write_bytes(b"gsm")
    copy = orig.with_name(orig.name + media.PLAY_SUFFIX)
    part = orig.with_name(orig.name + media.PLAY_PART_SUFFIX)
    copy.write_bytes(b"mp3")
    part.write_bytes(b"half")
    other = orig.with_name("0b5c3f2e-1111-4222-8333-000000000000.gsm" + media.PLAY_SUFFIX)
    other.write_bytes(b"someone else's")
    assert media.delete(rel)
    assert not orig.exists() and not copy.exists() and not part.exists()
    assert other.exists()


def test_the_copy_has_the_recordings_name_with_mp3():
    assert playable.player_name("q-505111-20261208-150500-1796727852.1588511.gsm", "call-x") \
        == "q-505111-20261208-150500-1796727852.1588511.mp3"
    assert playable.player_name(None, "call-1234") == "call-1234.mp3"
    assert playable.player_name("noext", "f") == "noext.mp3"
