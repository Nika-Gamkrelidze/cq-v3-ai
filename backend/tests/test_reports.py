"""Call reports (docs/REPORTS.md): metadata in (services/call_meta.py), one-time links and the
report's own session (services/report_auth.py), the numbers (services/reports.py) and the routes
(routers/reports.py). Pure parts first, then one end-to-end flow against a real database: metadata
for four calls, three of them analysed through bulk, a link, a session, and every report view.
"""
import json
import shutil
import subprocess
import time
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.services import auth, call_meta, media, report_auth, reports
from conftest import sql

TBILISI = ZoneInfo("Asia/Tbilisi")


# ---- metadata: what is accepted, and how ----------------------------------------------------------
def test_standard_fields_are_typed_and_everything_else_goes_in_fields_as_sent():
    n = call_meta.normalize({
        "external_ref": 1733563200, "operator_id": 1042, "operator_name": " Nino ",
        "queue": "500", "direction": "Inbound", "call_started_at": "2026-12-07T10:15:00+04:00",
        "duration_s": "245.4", "policy": "AB-1", "fields": {"reason": "claim", "policy": "AB-2",
                                                            "nested": {"a": [1, 2]}}})
    assert n["external_ref"] == "1733563200"
    assert n["values"]["operator_id"] == "1042" and n["values"]["operator_name"] == "Nino"
    assert n["values"]["direction"] == "in" and n["values"]["duration_s"] == 245
    assert n["values"]["call_started_at"].utcoffset() == timedelta(hours=4)
    # `fields` wins over a same-named top-level key; nothing is masked or changed.
    assert n["fields"] == {"policy": "AB-2", "reason": "claim", "nested": {"a": [1, 2]}}
    assert set(n["present"]) == {"operator_id", "operator_name", "queue", "direction",
                                 "call_started_at", "duration_s"}


def test_a_start_time_without_a_zone_is_tbilisi_time_and_null_deletes_a_field():
    n = call_meta.normalize({"external_ref": "x", "call_started_at": "2026-12-07 10:15:00",
                             "operator_name": None, "fields": {"old": None, "new": 1}})
    assert n["values"]["call_started_at"] == datetime(2026, 12, 7, 10, 15, tzinfo=TBILISI)
    assert n["values"]["operator_name"] is None and "operator_name" in n["present"]
    assert n["fields"] == {"new": 1} and n["deleted"] == ["old"]


@pytest.mark.parametrize("record, word", [
    ({}, "external_ref"), ({"external_ref": ""}, "external_ref"),
    ({"external_ref": "x" * 201}, "external_ref"), ({"external_ref": "x", "direction": "up"}, "direction"),
    ({"external_ref": "x", "duration_s": -1}, "duration_s"),
    ({"external_ref": "x", "duration_s": True}, "duration_s"),
    ({"external_ref": "x", "call_started_at": "yesterday"}, "call_started_at"),
    ({"external_ref": "x", "operator_id": {"a": 1}}, "operator_id"),
    ({"external_ref": "x", "fields": ["a"]}, "fields"),
    ({"external_ref": "x", "fields": {"big": "x" * 40_000}}, "fields"),
    ("not an object", "object"),
])
def test_bad_metadata_names_the_field(record, word):
    with pytest.raises(call_meta.MetaError) as exc:
        call_meta.normalize(record)
    assert word in str(exc.value)


def test_a_bulk_file_meta_field_must_be_a_json_object():
    assert call_meta.parse_form_meta(None) is None and call_meta.parse_form_meta(" ") is None
    assert call_meta.parse_form_meta('{"operator_id": "7"}') == {"operator_id": "7"}
    for bad in ("[1]", "{nope", '"text"'):
        with pytest.raises(call_meta.MetaError):
            call_meta.parse_form_meta(bad)


# ---- links and sessions: separate from every other credential --------------------------------------
def test_link_options_are_checked():
    opts = report_auth.link_options({"parent_origin": "https://NewIrao.communiq.ge/",
                                     "lang": "EN", "weak_below": 65, "user": "ika"})
    assert opts == {"parent_origin": "https://newirao.communiq.ge", "lang": "en",
                    "theme": "light", "weak_below": 65.0, "user": "ika", "can_edit": False}
    assert report_auth.link_options(None)["lang"] == "ka"
    assert report_auth.link_options({"can_edit": True})["can_edit"] is True
    for bad in ({"parent_origin": "javascript:alert(1)"}, {"parent_origin": "https://a.ge/path"},
                {"lang": "de"}, {"theme": "blue"}, {"weak_below": 0}, {"weak_below": True},
                {"can_edit": "yes"}, {"can_edit": 1}):
        with pytest.raises(ValueError):
            report_auth.link_options(bad)


def test_report_tokens_are_never_a_workspace_login_and_never_each_other():
    ticket = report_auth.make_link_ticket("c1", report_auth.link_options({}))
    audio = report_auth.audio_token("c1", "job-1")
    assert auth.verify_token(ticket) is None and auth.verify_token(audio) is None
    assert report_auth.read_session(ticket) is None and report_auth.read_session(audio) is None
    assert report_auth.read_audio(audio, "job-1") == "c1"
    assert report_auth.read_audio(audio, "job-2") is None
    # A workspace login token is not a report session either.
    assert report_auth.read_session(auth.make_token({"client_id": "c1"})) is None
    assert report_auth.read_session("garbage") is None and report_auth.read_session(None) is None


def test_an_expired_token_is_refused(monkeypatch):
    token = report_auth.audio_token("c1", "j")
    later = time.time() + 10_000
    monkeypatch.setattr(report_auth.time, "time", lambda: later)
    assert report_auth.read_audio(token, "j") is None


def test_report_filters_default_to_the_last_30_days_and_refuse_nonsense():
    f = reports.parse_filters({}, 70)
    assert (f.end - f.start).days == 29 and f.weak_below == 70.0
    prev = f.previous()
    assert prev.end == f.start - timedelta(days=1) and (prev.end - prev.start).days == 29
    for bad in ({"from": "2026-13-01"}, {"from": "2026-12-08", "to": "2026-12-01"},
                {"from": "2024-01-01", "to": "2026-12-01"}, {"direction": "up"}):
        with pytest.raises(reports.ReportError):
            reports.parse_filters(bad, 70)


# ---- end to end against a real database -------------------------------------------------------------
def _key(seed, tenant="a"):
    return {"X-API-Key": seed[tenant]["api_key"]}


@pytest.fixture
def media_tmp(tmp_path, monkeypatch):
    root = tmp_path / "media"
    root.mkdir()
    monkeypatch.setattr(media, "MEDIA_ROOT", root)
    return root


@pytest.fixture
def seed(api):
    """Two FRESH workspaces of this file's own: other tests write recordings for the shared
    tenants, and every count below must be exact."""
    suffix = uuid.uuid4().hex[:8]

    async def _setup(conn):
        out = {}
        for label in ("a", "b"):
            cid = await conn.fetchval(
                "INSERT INTO clients (slug, name, api_key) VALUES ($1,$2,$3) RETURNING id",
                f"rep-{label}-{suffix}", f"Reports {label}", f"tk-rep-{label}-{suffix}")
            out[label] = {"client_id": str(cid), "api_key": f"tk-rep-{label}-{suffix}"}
        return out

    data = sql(_setup)
    yield data
    for t in ("a", "b"):
        cid = uuid.UUID(data[t]["client_id"])
        sql(lambda c: c.execute("DELETE FROM call_meta WHERE client_id = $1", cid))
        sql(lambda c: c.execute("DELETE FROM bulk_runs WHERE client_id = $1", cid))
        sql(lambda c: c.execute("DELETE FROM audio_jobs WHERE client_id = $1", cid))
        sql(lambda c: c.execute("DELETE FROM clients WHERE id = $1", cid))


@pytest.fixture
def clean():
    yield


def _scoring(total, greeting):
    return {"weighted_total": total, "scored_weight": 100, "unscored": [],
            "dimensions": [{"key": "greeting", "name": "Greeting", "score": greeting, "weight": 40},
                           {"key": "resolution", "name": "Resolution", "score": total, "weight": 60},
                           {"key": "kb_factcheck", "name": "Correct information", "score": None,
                            "weight": 0, "source": "kb_factcheck"}]}


def _semantic(agent_tone, politeness, customer_tone="neutral"):
    return {"summary": "x", "speakers": [
        {"speaker": "speaker_0", "role": "agent",
         "text": {"overall": agent_tone, "politeness": politeness, "flags": [], "rationale": "r"}},
        {"speaker": "speaker_1", "role": "customer",
         "text": {"overall": customer_tone, "politeness": 70, "flags": [], "rationale": "r"}}]}


def _session(api, seed, tenant="a", **body):
    r = api.post("/v1/reports/links", headers=_key(seed, tenant), json=body)
    assert r.status_code == 200, r.text
    url = r.json()["url"]
    assert "/embed/report#t=" in url and r.json()["expires_in"] == 60
    ticket = url.split("#t=", 1)[1]
    s = api.post("/reports/session", json={"ticket": ticket, "parent": body.get("parent_origin")})
    assert s.status_code == 200, s.text
    return {"X-Report-Token": s.json()["token"]}, ticket, s.json()


def test_metadata_bulk_files_and_the_whole_report(api, seed, media_tmp, clean):
    h = _key(seed)
    day = (datetime.now(TBILISI) - timedelta(days=1)).date().isoformat()
    calls = [
        {"external_ref": "r-c1", "operator_id": "7", "operator_name": "Nino", "queue": "500",
         "queue_name": "Claims", "direction": "in", "call_started_at": f"{day}T10:00:00+04:00",
         "duration_s": 120, "fields": {"reason": "claim", "notes": "long text " * 30}},
        {"external_ref": "r-c2", "operator_id": "7", "operator_name": "Nino", "queue": "500",
         "direction": "in", "call_started_at": f"{day}T11:00:00+04:00", "fields": {"reason": "price"}},
        {"external_ref": "r-c3", "operator_id": "8", "operator_name": "Giorgi", "queue": "600",
         "direction": "out", "call_started_at": f"{day}T12:00:00+04:00", "reason": "claim"},
        {"external_ref": "r-c4", "operator_id": "8", "operator_name": "Giorgi", "queue": "600",
         "direction": "in", "call_started_at": f"{day}T13:00:00+04:00", "fields": {"reason": "claim"}},
        {"external_ref": "", "operator_id": "9"},
        {"external_ref": "r-bad", "direction": "sideways"},
    ]
    r = api.post("/v1/calls/meta", headers=h, json={"calls": calls})
    assert r.status_code == 200, r.text
    assert r.json()["received"] == 6 and r.json()["stored"] == 4
    assert [e["index"] for e in r.json()["errors"]] == [4, 5]
    assert api.post("/v1/calls/meta", json={"calls": []}).status_code in (401, 403)
    assert api.post("/v1/calls/meta", headers=h, json={"calls": "x"}).status_code == 400

    # An update: a sent field replaces, `fields` merges, null deletes.
    api.post("/v1/calls/meta", headers=h, json={"calls": [
        {"external_ref": "r-c1", "queue_name": "Claims desk", "fields": {"notes": None, "vip": True}}]})
    row = sql(lambda c: c.fetchrow("SELECT * FROM call_meta WHERE client_id = $1 AND external_ref = 'r-c1'",
                                   uuid.UUID(seed["a"]["client_id"])))
    assert row["queue_name"] == "Claims desk" and row["operator_name"] == "Nino"
    assert json.loads(row["fields"]) == {"reason": "claim", "vip": True}

    # Three of the calls are analysed through bulk; one file carries its own meta, one bad meta.
    run = api.post("/bulk", headers=h, json={"mode": "economy", "checks": ["score"], "name": "t"}).json()
    jobs = {}
    for ref, meta in (("r-c1", None), ("r-c2", "{not json"), ("r-c3", json.dumps({"fields": {"channel": "phone"}}))):
        data = {"external_ref": ref, **({"meta": meta} if meta else {})}
        f = api.post(f"/bulk/{run['id']}/files", headers=h, data=data,
                     files={"file": (f"{ref}.mp3", b"ID3-not-really-audio", "audio/mpeg")})
        assert f.status_code == 201, f.text
        jobs[ref] = f.json()["job_id"]
        assert ("meta_error" in f.json()) is (ref == "r-c2")
    linked = sql(lambda c: c.fetch("SELECT external_ref, job_id::text AS j, fields FROM call_meta "
                                   "WHERE client_id = $1 AND job_id IS NOT NULL ORDER BY 1",
                                   uuid.UUID(seed["a"]["client_id"])))
    assert {r["external_ref"]: r["j"] for r in linked} == jobs
    assert json.loads([r for r in linked if r["external_ref"] == "r-c3"][0]["fields"]) == \
        {"reason": "claim", "channel": "phone"}
    purge = sql(lambda c: c.fetchval("SELECT purge_after - now() FROM audio_jobs WHERE id = $1",
                                     uuid.UUID(jobs["r-c1"])))
    assert timedelta(days=89) < purge < timedelta(days=91)

    for ref, total, greet, tone, pol in (("r-c1", 90, 80, "polite", 95), ("r-c2", 60, 50, "rude", 20),
                                         ("r-c3", 75, 70, "neutral", 70)):
        sql(lambda c, j=jobs[ref], t=total, g=greet, to=tone, p=pol: c.execute(
            "UPDATE audio_jobs SET scoring = $2::jsonb, semantic = $3::jsonb, "
            "transcript = 'hello', status = 'done' WHERE id = $1",
            uuid.UUID(j), json.dumps(_scoring(t, g)), json.dumps(_semantic(to, p))))

    hdr, ticket, opened = _session(api, seed, parent_origin="https://irao.example", weak_below=70,
                                   lang="ka", user="ika")
    assert opened["options"] == {"lang": "ka", "theme": "light", "weak_below": 70.0,
                                 "user": "ika", "can_edit": False}
    # The link works once; a fresh one refuses another site; a report token is nothing else.
    assert api.post("/reports/session", json={"ticket": ticket}).json()["code"] == "link_used"
    url = api.post("/v1/reports/links", headers=h, json={"parent_origin": "https://irao.example"}).json()["url"]
    wrong = api.post("/reports/session", json={"ticket": url.split("#t=")[1], "parent": "https://evil.example"})
    assert wrong.status_code == 403
    assert api.get("/bulk", headers={"Authorization": f"Bearer {hdr['X-Report-Token']}"}).status_code == 401
    assert api.get("/reports/summary", headers=h).status_code == 401
    assert api.post("/reports/session/refresh", headers=hdr).status_code == 200

    s = api.get("/reports/summary", headers=hdr).json()
    assert (s["calls"], s["calls_analysed"], s["analysed"], s["weak"], s["rude"]) == (4, 3, 3, 1, 1)
    assert s["avg_score"] == 75.0 and s["agent_tone"] == {"polite": 1, "rude": 1, "neutral": 1}

    ops_r = api.get("/reports/groups", headers=hdr, params={"by": "operator"})
    assert ops_r.status_code == 200, ops_r.text
    ops = ops_r.json()
    by_op = {r["key"]: r for r in ops["rows"]}
    assert (by_op["7"]["calls"], by_op["7"]["analysed"], by_op["7"]["avg_score"], by_op["7"]["weak"]) == (2, 2, 75.0, 1)
    assert (by_op["8"]["calls"], by_op["8"]["analysed"], by_op["8"]["label"]) == (2, 1, "Giorgi")
    assert by_op["7"]["dimensions"]["greeting"] == 65.0
    assert [d["key"] for d in ops["dimensions"]][:2] == ["greeting", "resolution"]
    assert "kb_factcheck" not in by_op["7"]["dimensions"]           # not scored on any call

    reasons = api.get("/reports/groups", headers=hdr, params={"by": "field:reason"}).json()
    by_reason = {r["key"]: r for r in reasons["rows"]}
    assert by_reason["claim"]["analysed"] == 2 and by_reason["claim"]["avg_score"] == 82.5
    assert by_reason["claim"]["calls"] == 3 and by_reason["price"]["avg_score"] == 60.0
    days = api.get("/reports/groups", headers=hdr, params={"by": "day"}).json()["rows"]
    assert [d["key"] for d in days] == [day] and days[0]["analysed"] == 3
    assert api.get("/reports/groups", headers=hdr, params={"by": "nope"}).status_code == 400

    weak = api.get("/reports/calls", headers=hdr, params={"weak": "1"}).json()
    assert weak["total"] == 1 and weak["rows"][0]["external_ref"] == "r-c2"
    claims = api.get("/reports/calls", headers=hdr, params={"field": "reason", "value": "claim",
                                                            "sort": "score_desc"}).json()
    assert [r["external_ref"] for r in claims["rows"]] == ["r-c1", "r-c3"]
    assert api.get("/reports/calls", headers=hdr, params={"operator": "8"}).json()["total"] == 1

    opts = api.get("/reports/options", headers=hdr).json()
    assert {o["id"] for o in opts["operators"]} == {"7", "8"}
    fields = {f["key"]: f for f in opts["fields"]}
    assert "reason" in fields and "notes" not in fields               # long text is not a filter
    assert {v["value"] for v in fields["reason"]["values"]} == {"claim", "price"}

    one = api.get(f"/reports/calls/{jobs['r-c1']}", headers=hdr).json()
    assert one["meta"]["operator_name"] == "Nino" and one["meta"]["fields"]["vip"] is True
    assert one["scorecard"]["weighted_total"] == 90 and one["weak"] is False
    assert one["tone"]["speakers"][0]["overall"] == "polite"
    audio = api.get(one["audio_url"])
    assert audio.status_code == 200 and audio.content == b"ID3-not-really-audio"
    other = one["audio_url"].replace(jobs["r-c1"], jobs["r-c2"], 1)
    assert api.get(other).status_code == 404

    # Another workspace's session sees none of it.
    hb, _, _ = _session(api, seed, tenant="b")
    assert api.get(f"/reports/calls/{jobs['r-c1']}", headers=hb).status_code == 404
    assert api.get("/reports/summary", headers=hb).json()["analysed"] == 0


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_a_raw_gsm_recording_plays_in_the_report_as_mp3(api, seed, media_tmp, clean):
    """2026-12-09: GPI's PBX records raw GSM 6.10; no browser decodes it, so the player stayed at
    0:00 and greyed. The report's audio link now serves an MP3 copy made on the first request."""
    gsm = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=duration=3",
                          "-ar", "8000", "-ac", "1", "-c:a", "gsm", "-f", "gsm", "-"],
                         capture_output=True, check=True).stdout
    h = _key(seed)
    run = api.post("/bulk", headers=h, json={"mode": "economy", "checks": ["score"], "name": "g"}).json()
    f = api.post(f"/bulk/{run['id']}/files", headers=h, data={"external_ref": "g-1"},
                 files={"file": ("q-505111-20261208-150500.gsm", gsm, "audio/x-gsm")})
    assert f.status_code == 201, f.text
    hdr, _, _ = _session(api, seed)
    one = api.get(f"/reports/calls/{f.json()['job_id']}", headers=hdr).json()

    audio = api.get(one["audio_url"])
    assert audio.status_code == 200, audio.text
    assert audio.headers["content-type"] == "audio/mpeg"
    assert "q-505111-20261208-150500.mp3" in audio.headers["content-disposition"]
    assert audio.content[:3] == b"ID3" or audio.content[0] == 0xFF
    part = api.get(one["audio_url"], headers={"Range": "bytes=0-99"})   # the player seeks
    assert part.status_code == 206 and part.content == audio.content[:100]

    stored = [p for p in media_tmp.rglob("*") if p.is_file()]
    assert sorted(p.name.split(".", 1)[1] for p in stored) == ["gsm", "gsm.play.mp3"]
    original = next(p for p in stored if p.suffix == ".gsm")
    assert original.read_bytes() == gsm                                 # the original is kept as sent


def test_the_audio_keeping_setting(api, seed, media_tmp, clean):
    """7 to 90 days; "keep forever" (0) is gone since 2026-12-08 — no audio outlives 90 days."""
    h = _key(seed)
    assert api.get("/bulk/settings", headers=h).json()["audio_days"] == 90
    for bad in (3, 0, 91, 3650):
        assert api.put("/bulk/settings", headers=h, json={"audio_days": bad}).status_code == 400
    assert api.put("/bulk/settings", headers=h, json={"audio_days": 30}).json()["audio_days"] == 30
    run = api.post("/bulk", headers=h, json={"mode": "economy", "checks": ["score"]}).json()
    f = api.post(f"/bulk/{run['id']}/files", headers=h,
                 files={"file": ("a.mp3", b"ID3-x", "audio/mpeg")}).json()
    purge = sql(lambda c: c.fetchval("SELECT purge_after - now() FROM audio_jobs WHERE id = $1",
                                     uuid.UUID(f["job_id"])))
    assert timedelta(days=29) < purge < timedelta(days=31)
    assert api.get("/bulk/settings", headers=_key(seed, "b")).json()["audio_days"] == 90


def test_no_audio_is_kept_longer_than_90_days():
    from app.services import settings_store
    assert media.keep_days(0) == 90 and media.keep_days(None) == 90
    assert media.keep_days(3650) == 90 and media.keep_days(30) == 30
    left = media.deadline(0) - datetime.now(timezone.utc)
    assert timedelta(days=89, hours=23) < left <= timedelta(days=90)
    for bad in (0, 91, -1, True, "x"):
        with pytest.raises(ValueError):
            settings_store._retention_days(bad)
    assert settings_store._retention_days(90) == 90
    # A value stored before the rule: "forever" and longer read as 90.
    assert settings_store._stored_retention_days(0) == 90
    assert settings_store._stored_retention_days(400) == 90
    assert settings_store._stored_retention_days(30) == 30


def test_the_storage_setting_refuses_more_than_90_days(api):
    from app.config import settings
    h = {"X-Admin-Token": settings.admin_token}
    before = api.get("/admin/storage", headers=h).json()["retention_days"]
    try:
        for bad in (0, 91, 3650):
            assert api.put("/admin/storage", headers=h, json={"retention_days": bad}).status_code == 400
        assert api.put("/admin/storage", headers=h, json={"retention_days": 45}).json() == {"retention_days": 45}
    finally:
        api.put("/admin/storage", headers=h, json={"retention_days": before})


def test_old_audio_gets_a_90_day_deadline_on_startup(api, seed):
    """db/media.sql: a file stored before the rule ("forever" or longer) gets created_at + 90 days;
    one already inside the cap is left alone."""
    from app.services import migrate
    cid = uuid.UUID(seed["a"]["client_id"])

    async def _rows(conn):
        ids = []
        for age, purge in ((120, None), (10, None), (10, "far"), (10, "near")):
            ids.append(await conn.fetchval(
                """INSERT INTO audio_jobs (client_id, principal_type, filename, status, audio_path,
                                           created_at, purge_after)
                   VALUES ($1, 'tenant', 'old.mp3', 'done', '2026/01/x.mp3',
                           now() - make_interval(days => $2),
                           CASE $3::text WHEN 'far' THEN now() + interval '400 days'
                                         WHEN 'near' THEN now() + interval '5 days' END)
                   RETURNING id""", cid, age, purge))
        await migrate._apply(conn, "media.sql")
        return [await conn.fetchval("SELECT purge_after - created_at FROM audio_jobs WHERE id = $1", i)
                for i in ids]

    forever_old, forever_new, far, near = sql(_rows)
    assert forever_old == timedelta(days=90) and forever_new == timedelta(days=90)
    assert far == timedelta(days=90)
    assert near < timedelta(days=20)                     # already inside the cap: untouched
