"""Calls a tenant's own system sends, and the report widget's settings (services/intake.py,
routers/reports.py, docs/REPORTS.md §1 and §5). Decided 2026-12-08: the tenant's system picks the
calls and sends metadata + audio; every analysis setting lives in the widget.

One flow against a real database, in fresh workspaces of this file's own (every count is exact):
metadata of a day with two picked calls → what is missing → the day marked complete → audio, a
re-send, the daily maximum → the Runs tab and the all-calls list → settings, rubric and re-score
from an editing link (and refused from a viewing one) → the console's link → isolation.
"""
import json
import uuid
from datetime import datetime, timedelta

import pytest

from app.config import settings
from app.services import bulk, call_meta, intake, media
from conftest import sql

TBILISI = intake.TZ


def test_picked_is_a_flag_not_a_field():
    n = call_meta.normalize({"external_ref": "x", "picked": True, "queue": "1"})
    assert n["values"]["picked"] is True and "picked" in n["present"] and n["fields"] == {}
    assert call_meta.normalize({"external_ref": "x", "picked": "false"})["values"]["picked"] is False
    assert "picked" not in call_meta.normalize({"external_ref": "x"})["present"]
    with pytest.raises(call_meta.MetaError):
        call_meta.normalize({"external_ref": "x", "picked": "maybe"})


@pytest.fixture
def media_tmp(tmp_path, monkeypatch):
    root = tmp_path / "media"
    root.mkdir()
    monkeypatch.setattr(media, "MEDIA_ROOT", root)
    return root


@pytest.fixture
def ws(api):
    suffix = uuid.uuid4().hex[:8]

    async def _setup(conn):
        out = {}
        for label in ("a", "b"):
            cid = await conn.fetchval(
                "INSERT INTO clients (slug, name, api_key) VALUES ($1,$2,$3) RETURNING id",
                f"intake-{label}-{suffix}", f"Intake {label}", f"tk-intake-{label}-{suffix}")
            out[label] = {"client_id": str(cid), "key": {"X-API-Key": f"tk-intake-{label}-{suffix}"}}
        return out

    data = sql(_setup)
    yield data
    for t in ("a", "b"):
        cid = uuid.UUID(data[t]["client_id"])
        for table in ("call_meta", "bulk_runs", "call_summaries", "audio_jobs", "scoring_configs"):
            sql(lambda c, tb=table: c.execute(f"DELETE FROM {tb} WHERE client_id = $1", cid))
        sql(lambda c: c.execute("DELETE FROM clients WHERE id = $1", cid))


def _link(api, key, **body):
    r = api.post("/v1/reports/links", headers=key, json=body)
    assert r.status_code == 200, r.text
    ticket = r.json()["url"].split("#t=", 1)[1]
    s = api.post("/reports/session", json={"ticket": ticket})
    assert s.status_code == 200, s.text
    return {"X-Report-Token": s.json()["token"]}, s.json()


def _audio(api, key, ref, body=b"ID3-not-really-audio"):
    return api.post("/v1/calls/audio", headers=key, data={"external_ref": ref},
                    files={"file": (f"{ref}.mp3", body, "audio/mpeg")})


def test_a_night_from_the_tenants_system_and_the_widget(api, ws, media_tmp):
    a, b = ws["a"], ws["b"]
    today = datetime.now(TBILISI).date()
    day = (today - timedelta(days=1)).isoformat()
    calls = [{"external_ref": f"n-{i}", "operator_id": op, "operator_name": name,
              "direction": "in", "call_started_at": f"{day}T{9 + i:02d}:00:00+04:00",
              "duration_s": 60 + i, "picked": i in (1, 2), "fields": {"reason": "claim"}}
             for i, (op, name) in enumerate([("7", "Nino"), ("7", "Nino"), ("8", "Giorgi"),
                                             ("8", "Giorgi")])]
    r = api.post("/v1/calls/meta", headers=a["key"], json={"calls": calls})
    assert r.status_code == 200 and r.json()["stored"] == 4, r.text

    # Nothing completed yet → no back-fill of days; the two picked calls lack their audio.
    miss = api.get("/v1/calls/missing", headers=a["key"]).json()
    assert miss["days"] == [] and [x["external_ref"] for x in miss["audio"]] == ["n-1", "n-2"]
    assert miss["audio"][0]["day"] == day

    # The day is complete. Future and nonsense days are refused.
    r = api.put(f"/v1/calls/days/{day}", headers=a["key"], json={"calls": 4, "picked": 2})
    assert r.status_code == 200 and r.json()["calls"] == 4, r.text
    assert api.put(f"/v1/calls/days/{(today + timedelta(days=1)).isoformat()}", headers=a["key"],
                   json={}).status_code == 400
    assert api.put("/v1/calls/days/yesterday", headers=a["key"], json={}).status_code == 400
    # A day completed four days ago makes the two days between it and yesterday "missing".
    old = (today - timedelta(days=4)).isoformat()
    api.put(f"/v1/calls/days/{old}", headers=a["key"], json={"calls": 0, "picked": 0})
    assert api.get("/v1/calls/missing", headers=a["key"]).json()["days"] == [
        (today - timedelta(days=3)).isoformat(), (today - timedelta(days=2)).isoformat()]

    # The widget: a viewing link cannot change settings, an editing one can (and must be valid).
    viewer, opened = _link(api, a["key"], user="viewer")
    assert opened["options"]["can_edit"] is False
    editor, opened = _link(api, a["key"], user="Nika", can_edit=True)
    assert opened["options"] == {"lang": "ka", "theme": "light", "weak_below": 70.0,
                                 "user": "Nika", "can_edit": True}
    cfg = api.get("/reports/settings", headers=viewer).json()
    assert (cfg["checks"], cfg["mode"], cfg["daily_max"], cfg["audio_days"], cfg["is_default"]) == \
        (["semantic", "score"], "economy", 300, 90, True)
    assert cfg["can_edit"] is False and cfg["changes"] == []
    assert api.put("/reports/settings", headers=viewer, json={"daily_max": 1}).status_code == 403
    assert api.put("/reports/settings", headers=editor, json={"checks": ["factcheck"]}).status_code == 409
    for bad in ({"daily_max": -1}, {"daily_max": 99999}, {"audio_days": 0}, {"audio_days": 91},
                {"mode": "later"}, {"checks": []}, {"checks": ["nope"]}):
        assert api.put("/reports/settings", headers=editor, json=bad).status_code == 400, bad
    r = api.put("/reports/settings", headers=editor, json={"daily_max": 1, "audio_days": 30,
                                                           "checks": ["score"], "mode": "now"})
    assert r.status_code == 200, r.text
    assert (r.json()["daily_max"], r.json()["audio_days"], r.json()["checks"], r.json()["mode"]) == \
        (1, 30, ["score"], "now")
    log = r.json()["changes"][0]
    assert log["actor"] == "Nika" and log["what"] == "settings"
    assert log["detail"]["daily_max"] == [300, 1] and log["detail"]["mode"] == ["economy", "now"]

    # Audio: the first is queued, a re-send is "already", the second is over the daily maximum.
    first = _audio(api, a["key"], "n-1")
    assert first.status_code == 201 and first.json()["status"] == "queued", first.text
    again = _audio(api, a["key"], "n-1")
    assert again.status_code == 200 and again.json()["status"] == "already"
    over = _audio(api, a["key"], "n-2")
    assert over.status_code == 200 and over.json()["status"] == "over_limit"
    assert _audio(api, a["key"], "").status_code == 400
    assert _audio(api, a["key"], "n-3", body=b"").status_code == 400
    assert api.post("/v1/calls/audio", data={"external_ref": "x"},
                    files={"file": ("x.mp3", b"x", "audio/mpeg")}).status_code in (401, 403)
    job = uuid.UUID(first.json()["job_id"])
    run = sql(lambda c: c.fetchrow(
        "SELECT r.origin, r.mode, r.checks, r.status, r.intake_day FROM bulk_runs r "
        "JOIN audio_jobs j ON j.batch_id = r.id WHERE j.id = $1", job))
    assert (run["origin"], run["mode"], list(run["checks"]), run["status"]) == \
        ("intake", "now", ["score"], "running")
    assert run["intake_day"] == today
    purge = sql(lambda c: c.fetchval("SELECT purge_after - now() FROM audio_jobs WHERE id = $1", job))
    assert timedelta(days=29) < purge < timedelta(days=31)
    meta = sql(lambda c: c.fetchrow("SELECT picked, job_id FROM call_meta WHERE client_id = $1 "
                                    "AND external_ref = 'n-1'", uuid.UUID(a["client_id"])))
    assert meta["picked"] is True and meta["job_id"] == job
    # Received (or refused for the maximum) is not missing: the sender is not asked again.
    assert api.get("/v1/calls/missing", headers=a["key"]).json()["audio"] == []

    # The Runs tab: per call day, what was declared, what arrived, how far it got.
    runs = api.get("/reports/runs", headers=viewer).json()["days"]
    yday = [d for d in runs if d["day"] == day][0]
    assert {k: yday[k] for k in ("calls", "picked", "received", "over_limit", "in_progress",
                                 "analysed", "missing")} == \
        {"calls": 4, "picked": 2, "received": 1, "over_limit": 1, "in_progress": 1,
         "analysed": 0, "missing": 0}
    assert yday["declared"]["calls"] == 4

    # Every call with its state; once the recording has a score it opens like any analysed call.
    def all_calls():
        rows = api.get("/reports/calls", headers=viewer,
                       params={"scope": "all", "from": day, "to": day, "sort": "old"}).json()["rows"]
        return {r["external_ref"]: r for r in rows}
    state = all_calls()
    assert {k: v["status"] for k, v in state.items()} == {
        "n-0": "not_picked", "n-1": "in_progress", "n-2": "over_limit", "n-3": "not_picked"}
    assert state["n-1"]["id"] is None
    scoring = {"weighted_total": 82, "config_version": 0, "dimensions": []}
    sql(lambda c: c.execute("UPDATE audio_jobs SET scoring = $2::jsonb, transcript = 'hello', "
                            "status = 'done' WHERE id = $1", job, json.dumps(scoring)))
    state = all_calls()
    assert state["n-1"]["status"] == "analysed" and state["n-1"]["id"] == str(job)
    assert state["n-1"]["score"] == 82
    assert api.get("/reports/calls", headers=viewer, params={"scope": "nope"}).status_code == 400

    # The rubric: read by anyone, saved by an editor, weights must total 100.
    rub = api.get("/reports/rubric", headers=viewer).json()
    assert rub["can_edit"] is False and rub["dimensions"]
    dims = [{"name": "Greeting", "guidance": "Says hello", "weight": 40},
            {"name": "Resolution", "weight": 60}]
    assert api.put("/reports/rubric", headers=viewer, json={"dimensions": dims}).status_code == 403
    assert api.put("/reports/rubric", headers=editor,
                   json={"dimensions": [{"name": "Only", "weight": 50}]}).status_code == 400
    saved = api.put("/reports/rubric", headers=editor, json={"dimensions": dims})
    assert saved.status_code == 200, saved.text
    names = [d["name"] for d in saved.json()["dimensions"]]
    assert names[:2] == ["Greeting", "Resolution"] and saved.json()["version"] == 1
    assert any(d.get("source") for d in saved.json()["dimensions"])   # measured rows stay, weight 0
    assert api.get("/reports/settings", headers=viewer).json()["changes"][0]["what"] == "rubric"

    # Re-score a period: from the stored transcript, one run at a time, editors only.
    body = {"from": day, "to": today.isoformat()}
    assert api.post("/reports/rescore", headers=viewer, json=body).status_code == 403
    started = api.post("/reports/rescore", headers=editor, json=body)
    assert started.status_code == 201 and started.json()["calls"] == 1, started.text
    assert api.post("/reports/rescore", headers=editor, json=body).status_code == 409
    assert api.post("/reports/rescore", headers=editor,
                    json={"from": "2020-01-01", "to": "2020-01-02"}).status_code in (400, 409)
    listed = api.get("/reports/rescore", headers=viewer).json()["runs"]
    assert listed[0]["calls"] == 1 and listed[0]["created_by"] == "Nika"
    item = sql(lambda c: c.fetchrow(
        "SELECT i.job_id, r.checks, r.origin FROM bulk_items i JOIN bulk_runs r ON r.id = i.run_id "
        "WHERE r.id = $1::uuid", started.json()["run_id"]))
    assert item["job_id"] == job and list(item["checks"]) == ["score"] and item["origin"] == "rescore"

    # CQ's console opens the same widget with edit rights; nobody else may ask for that link.
    admin = {"X-Admin-Token": settings.admin_token}
    link = api.post(f"/admin/reports/{a['client_id']}/link", headers=admin, json={"lang": "en"})
    assert link.status_code == 200, link.text
    opened = api.post("/reports/session", json={"ticket": link.json()["url"].split("#t=", 1)[1]}).json()
    assert opened["options"]["can_edit"] is True and opened["options"]["user"] == "CQ superadmin"
    assert api.post(f"/admin/reports/{a['client_id']}/link", headers=a["key"]).status_code == 401
    assert api.post(f"/admin/reports/{uuid.uuid4()}/link", headers=admin).status_code == 404

    # Isolation: the other workspace sees none of it.
    assert api.get("/v1/calls/missing", headers=b["key"]).json() == {"days": [], "audio": []}
    other, _ = _link(api, b["key"], can_edit=True)
    assert api.get("/reports/runs", headers=other).json()["days"] == []
    assert api.get("/reports/settings", headers=other).json()["is_default"] is True
    assert _audio(api, b["key"], "n-1").json()["status"] == "queued"   # its own n-1, its own run


def test_a_rescore_first_runs_the_measured_checks_a_call_is_missing(api, ws):
    """GPI, 2026-12-09: ten calls ran with tone + score; the fact-check was ticked after they
    finished. "Score a period again" re-scored from the stored results only, so the fact-check
    row said "not scored" for ever. Now a re-score runs the measured checks the Settings have
    ticked and the call lacks, one unit each, then scores; what the call has is kept."""
    a, b = ws["a"], ws["b"]
    today = datetime.now(TBILISI).date()
    words = {"speakers": [{"speaker": "speaker_0", "role": "agent", "voice": None,
                           "text": {"politeness": 90, "overall": "polite", "flags": [], "rationale": "r"}}]}
    voice_only = {"speakers": [{"speaker": "speaker_0", "role": "agent", "text": None,
                                "voice": {"voice": "calm"}}]}
    kb = {"accuracy_score": 80, "counts": {"supported": 4, "contradicted": 1}}
    scored = json.dumps({"weighted_total": 70, "dimensions": []})

    async def _setup(conn, cid, rows):
        doc = await conn.fetchval(
            "INSERT INTO kb_documents (client_id, doc_type, title, status) "
            "VALUES ($1, 'policy', 'Rules', 'ready') RETURNING id", cid)
        await conn.execute("INSERT INTO kb_chunks (document_id, client_id, content, chunk_index) "
                           "VALUES ($1, $2, 'A rule.', 0)", doc, cid)
        ids = []
        for i, (kb_check, semantic) in enumerate(rows):
            ids.append(await conn.fetchval(
                """INSERT INTO audio_jobs (client_id, status, filename, transcript, scoring,
                                           kb_check, semantic, created_at)
                   VALUES ($1, 'done', $2, 'Agent: hello.', $3::jsonb, $4::jsonb, $5::jsonb,
                           now() - make_interval(mins => $6))
                   RETURNING id""",
                cid, f"call-{i}.mp3", scored, json.dumps(kb_check) if kb_check else None,
                json.dumps(semantic) if semantic else None, 30 - i))
        return ids

    rows = [(kb, words), (None, voice_only), (None, None)]
    jobs = sql(lambda c: _setup(c, uuid.UUID(a["client_id"]), rows))
    editor, _ = _link(api, a["key"], user="Nika", can_edit=True)
    r = api.put("/reports/settings", headers=editor,
                json={"checks": ["factcheck", "semantic", "summary", "score"], "mode": "now"})
    assert r.status_code == 200, r.text
    body = {"from": (today - timedelta(days=1)).isoformat(), "to": today.isoformat()}
    started = api.post("/reports/rescore", headers=editor, json=body)
    assert started.status_code == 201, started.text
    assert (started.json()["calls"], started.json()["checks_added"], started.json()["stopped"]) ==         (3, 4, None)

    def items(run_id):
        run = sql(lambda c: c.fetchrow("SELECT checks FROM bulk_runs WHERE id = $1::uuid", run_id))
        got = sql(lambda c: c.fetch("SELECT job_id, checks FROM bulk_items WHERE run_id = $1::uuid",
                                    run_id))
        return list(run["checks"]), {g["job_id"]: bulk._checks_of(g["checks"]) for g in got}

    run_checks, by_job = items(started.json()["run_id"])
    # The summary is ticked too, but the score does not read it: a re-score never runs it.
    assert run_checks == ["factcheck", "semantic", "score"]
    # What the worker will run per call — the very line bulk._run_item uses.
    todo = {j: [c for c in bulk.FIRST if c in run_checks and not bulk._finished(by_job[j], c)]
            for j in jobs}
    assert todo == {jobs[0]: [], jobs[1]: ["factcheck", "semantic"],
                    jobs[2]: ["factcheck", "semantic"]}
    assert by_job[jobs[0]]["factcheck"]["error"].startswith("Kept")
    log = api.get("/reports/settings", headers=editor).json()["changes"][0]
    assert log["what"] == "rescore" and log["detail"]["checks_added"] == 4

    # A plan with 3 units left: call 0's score, call 1's score and fact-check; its tone check
    # is skipped (not paid for) and the run stops there — nothing is paid for and not run.
    jobs_b = sql(lambda c: _setup(c, uuid.UUID(b["client_id"]), rows))
    sql(lambda c: c.execute("UPDATE clients SET settings = COALESCE(settings, '{}'::jsonb) || "
                            "'{\"max_analyses_per_day\": 3}'::jsonb WHERE id = $1",
                            uuid.UUID(b["client_id"])))
    editor_b, _ = _link(api, b["key"], user="Nika", can_edit=True)
    assert api.put("/reports/settings", headers=editor_b,
                   json={"checks": ["factcheck", "semantic", "score"]}).status_code == 200
    started = api.post("/reports/rescore", headers=editor_b, json=body)
    assert started.status_code == 201, started.text
    out = started.json()
    assert (out["calls"], out["of"], out["checks_added"]) == (2, 3, 1) and out["stopped"]
    run_checks, by_job = items(out["run_id"])
    assert set(by_job) == {jobs_b[0], jobs_b[1]}
    assert [c for c in bulk.FIRST if c in run_checks and not bulk._finished(by_job[jobs_b[1]], c)]         == ["factcheck"]
    assert "limit" in by_job[jobs_b[1]]["semantic"]["error"]


# ---- days sent again on a person's request (2026-12-21) ----------------------------------------------
def _set(sql_text, *args):
    return sql(lambda c: c.execute(sql_text, *args))


def _again(api, key, ref, day, body=b"ID3-sent-again"):
    r = api.post("/v1/calls/audio", headers=key, data={"external_ref": ref, "backfill_day": day},
                 files={"file": (f"{ref}.mp3", body, "audio/mpeg")})
    return r.status_code, r.json()


def _meta(api, key, day, refs, picked=True):
    calls = [{"external_ref": x, "operator_id": "7", "picked": picked,
              "call_started_at": f"{day}T10:{i:02d}:00+04:00", "duration_s": 60}
             for i, x in enumerate(refs)]
    r = api.post("/v1/calls/meta", headers=key, json={"calls": calls})
    assert r.status_code == 200 and r.json()["stored"] == len(refs), r.text


def test_a_backfilled_day_has_its_own_run_and_maximum(api, ws, media_tmp):
    """GPI missed 14 to 20 December and wants them sent now. Seven days in one night must not
    share one day's maximum, nor use up the maximum of the night's own day."""
    a = ws["a"]
    today = datetime.now(TBILISI).date()
    d1, d2 = [(today - timedelta(days=n)).isoformat() for n in (3, 4)]
    editor, _ = _link(api, a["key"], user="Nika", can_edit=True)
    assert api.put("/reports/settings", headers=editor,
                   json={"daily_max": 2, "checks": ["semantic", "crm"], "mode": "now"}).status_code == 200
    for d, name in ((d1, "p"), (d2, "q")):
        _meta(api, a["key"], d, [f"{name}{i}" for i in range(3)])
    got = [_again(api, a["key"], f"p{i}", d1) for i in range(3)]
    assert [(s, b["status"]) for s, b in got] == [(201, "queued"), (201, "queued"), (200, "over_limit")]
    assert [_again(api, a["key"], f"q{i}", d2)[1]["status"] for i in range(3)] == \
        ["queued", "queued", "over_limit"]
    # The night's own calls still have their whole maximum, and an ordinary re-send is "already".
    y = (today - timedelta(days=1)).isoformat()
    _meta(api, a["key"], y, ["y0", "y1", "y2"])
    assert [_audio(api, a["key"], f"y{i}").json()["status"] for i in range(3)] == \
        ["queued", "queued", "over_limit"]
    assert _audio(api, a["key"], "p2").json()["status"] == "already"
    runs = sql(lambda c: c.fetch(
        "SELECT r.intake_day, r.backfill_day, r.mode, r.checks, r.status, "
        "count(*) FILTER (WHERE i.status = 'queued') AS queued FROM bulk_runs r "
        "JOIN bulk_items i ON i.run_id = r.id WHERE r.client_id = $1 GROUP BY r.id "
        "ORDER BY r.backfill_day NULLS LAST", uuid.UUID(a["client_id"])))
    assert [(str(r["backfill_day"]), str(r["intake_day"]), r["queued"]) for r in runs] == \
        [(d2, "None", 2), (d1, "None", 2), ("None", str(today), 2)]
    assert all(r["mode"] == "now" and list(r["checks"]) == ["semantic", "crm"]
               and r["status"] == "running" for r in runs)

    # Sent again tomorrow, or after the maximum was raised: what was refused goes in.
    assert _again(api, a["key"], "p2", d1)[1]["status"] == "over_limit"
    assert sql(lambda c: c.fetchval("SELECT count(*) FROM bulk_items WHERE client_id = $1 AND "
                                    "external_ref = 'p2'", uuid.UUID(a["client_id"]))) == 1
    assert api.put("/reports/settings", headers=editor, json={"daily_max": 50}).status_code == 200
    assert _again(api, a["key"], "p2", d1)[1]["status"] == "queued"
    assert _again(api, a["key"], "p2", d1)[1]["status"] == "already"      # it is on its way

    for bad in ("tomorrow", (today + timedelta(days=1)).isoformat()):
        assert _again(api, a["key"], "p0", bad)[0] == 400
    assert _again(api, ws["b"]["key"], "p0", d1)[1]["status"] == "queued"   # its own call, its own run


def test_a_backfill_runs_again_only_what_failed_or_is_missing(api, ws, media_tmp):
    """GPI, 10 to 14 December: the calls arrived and were transcribed, but the text model's account
    was empty, so every check failed; from the 20th the transcription failed too. Sending those
    days again must analyse them, and must not pay twice for what is already there."""
    a = ws["a"]
    cid = uuid.UUID(a["client_id"])
    day = (datetime.now(TBILISI).date() - timedelta(days=5)).isoformat()
    refs = ["ok", "checks", "stt", "silent", "gone", "crmonly", "busy"]
    editor, _ = _link(api, a["key"], user="Nika", can_edit=True)
    assert api.put("/reports/settings", headers=editor,
                   json={"checks": ["semantic", "summary", "crm", "score"]}).status_code == 200
    _meta(api, a["key"], day, refs)
    jobs = {}
    for ref in refs:
        r = _audio(api, a["key"], ref)
        assert r.status_code == 201, r.text
        jobs[ref] = uuid.UUID(r.json()["job_id"])
    words = json.dumps({"speakers": [{"role": "agent", "text": {"politeness": 90, "overall": "polite"}}]})
    card = json.dumps({"weighted_total": 80, "dimensions": []})
    failed = {"status": "error", "error": "Your credit balance is too low"}
    all_failed = json.dumps({c: failed for c in ("semantic", "summary", "crm", "score")})

    def item(ref, status, checks="{}", error=None):
        _set("UPDATE bulk_items SET status = $3, checks = $4::jsonb, error = $5, "
             "created_at = now() - interval '1 day' WHERE client_id = $1 AND external_ref = $2",
             cid, ref, status, checks, error)

    def job(ref, status="ready", transcript="Agent: hello.", semantic=None, scoring=None, error=None):
        _set("UPDATE audio_jobs SET status = $2, transcript = $3, semantic = $4::jsonb, "
             "scoring = $5::jsonb, error = $6 WHERE id = $1",
             jobs[ref], status, transcript, semantic, scoring, error)

    async def _crm(conn, ref):
        await conn.execute("INSERT INTO crm_results (client_id, job_id, form_key, form_version, result) "
                           "VALUES ($1, $2, 'f', 1, '{\"fields\": []}'::jsonb)", cid, jobs[ref])

    async def _sum(conn, ref):
        await conn.execute("INSERT INTO call_summaries (principal_type, client_id, job_ids, summary) "
                           "VALUES ('tenant', $1, ARRAY[$2::uuid], '{\"short_summary\": \"s\"}'::jsonb)",
                           cid, jobs[ref])
    # ok: everything is there. checks: transcribed, every check failed. stt: not transcribed.
    # silent: nobody spoke. gone: not transcribed, and its audio is no longer stored.
    # crmonly: analysed before the CRM form was ticked. busy: still being worked on.
    job("ok", semantic=words, scoring=card); sql(lambda c: _crm(c, "ok")); sql(lambda c: _sum(c, "ok"))
    item("ok", "done")
    job("checks"); item("checks", "done", all_failed)
    job("stt", "error", None, error="Transcription failed: credits"); item("stt", "error", error="Transcription failed: credits")
    job("silent", "ready", ""); item("silent", "error", error=bulk.NOTHING_SAID)
    job("gone", "error", None); item("gone", "error", error="Transcription failed: credits")
    _set("UPDATE audio_jobs SET audio_path = NULL WHERE id = $1", jobs["gone"])
    job("crmonly", semantic=words, scoring=card); sql(lambda c: _sum(c, "crmonly")); item("crmonly", "done")
    errors = api.get("/reports/runs", headers=editor).json()["days"][0]["errors"]
    assert {e["external_ref"] for e in errors} == {"checks", "stt", "silent", "gone"}

    counter = lambda: sql(lambda c: c.fetchval(
        "SELECT COALESCE(sum(n), 0) FROM usage_counters WHERE scope_key = $1", f"tenant:{cid}"))
    spent, start = {}, counter()
    out = {}
    for ref in refs:
        out[ref] = _again(api, a["key"], ref, day)
        now = counter()
        spent[ref], start = now - start, now
    assert {k: v[1]["status"] for k, v in out.items()} == {
        "ok": "already", "checks": "queued", "stt": "queued", "silent": "already",
        "gone": "queued", "crmonly": "queued", "busy": "already"}
    assert out["checks"][1]["again"] and out["checks"][1]["checks"] == ["semantic", "summary", "crm", "score"]
    assert out["crmonly"][1]["checks"] == ["crm"] and out["stt"][1]["again"] is True
    assert "again" not in out["gone"][1]
    # The stored recording is used again, so History has no second row; only the lost one is new.
    assert {r: out[r][1]["job_id"] == str(jobs[r]) for r in ("checks", "stt", "crmonly", "gone")} == \
        {"checks": True, "stt": True, "crmonly": True, "gone": False}
    # Paid: a unit per check that runs, one more where the call is transcribed.
    assert spent == {"ok": 0, "checks": 4, "stt": 5, "silent": 0, "gone": 5, "crmonly": 1, "busy": 0}
    stt = sql(lambda c: c.fetchrow("SELECT status, error FROM audio_jobs WHERE id = $1", jobs["stt"]))
    assert (stt["status"], stt["error"]) == (bulk.JOB_STATUS, None)

    # What the worker will run is exactly what was paid for.
    async def _todo(conn, ref):
        r = await conn.fetchrow(
            "SELECT i.status, i.checks, r.checks AS run_checks FROM bulk_items i JOIN bulk_runs r "
            "ON r.id = i.run_id WHERE i.client_id = $1 AND i.external_ref = $2 "
            "ORDER BY i.created_at DESC LIMIT 1", cid, ref)
        done = bulk._checks_of(r["checks"])
        return r["status"], [c for c in r["run_checks"] if not bulk._finished(done, c)]
    assert sql(lambda c: _todo(c, "crmonly")) == ("queued", ["crm"])
    assert sql(lambda c: _todo(c, "checks")) == ("queued", ["semantic", "summary", "crm", "score"])

    # The errors of before are gone from the Runs tab: the calls are being analysed again.
    row = api.get("/reports/runs", headers=editor).json()["days"][0]
    assert (row["received"], row["in_progress"], row["analysed"], row["failed"], row["check_errors"]) == \
        (7, 5, 1, 1, 0)
    assert [e["external_ref"] for e in row["errors"]] == ["silent"]


def test_a_new_tone_or_fact_check_scores_the_call_again(api, ws, media_tmp):
    a = ws["a"]
    cid = uuid.UUID(a["client_id"])
    day = (datetime.now(TBILISI).date() - timedelta(days=2)).isoformat()
    editor, _ = _link(api, a["key"], can_edit=True)
    assert api.put("/reports/settings", headers=editor,
                   json={"checks": ["semantic", "score"]}).status_code == 200
    _meta(api, a["key"], day, ["s1"])
    job = uuid.UUID(_audio(api, a["key"], "s1").json()["job_id"])
    _set("UPDATE audio_jobs SET transcript = 'x', scoring = '{\"weighted_total\": 5}'::jsonb WHERE id = $1", job)
    _set("UPDATE bulk_items SET status = 'done' WHERE client_id = $1", cid)
    assert _again(api, a["key"], "s1", day)[1]["checks"] == ["semantic", "score"]


def test_the_list_of_days_a_person_chooses_from(api, ws, media_tmp):
    a = ws["a"]
    today = datetime.now(TBILISI).date()
    d = [(today - timedelta(days=n)).isoformat() for n in range(5)]
    _meta(api, a["key"], d[2], ["l1", "l2"])
    api.put(f"/v1/calls/days/{d[2]}", headers=a["key"], json={"calls": 900, "picked": 2})
    _audio(api, a["key"], "l1")
    _set("UPDATE bulk_items SET status = 'error' WHERE client_id = $1", uuid.UUID(a["client_id"]))
    api.put(f"/v1/calls/days/{d[4]}", headers=a["key"], json={"calls": 0, "picked": 0})
    r = api.get("/v1/calls/days", headers=a["key"], params={"days": 4})
    assert r.status_code == 200, r.text
    rows = r.json()["days"]
    assert [x["day"] for x in rows] == d[1:] and [x["complete"] for x in rows] == [False, True, False, True]
    assert rows[1] == {"day": d[2], "complete": True, "calls": 900, "picked": 2, "received": 1,
                       "over_limit": 0, "analysed": 0, "failed": 1, "in_progress": 0,
                       "check_errors": 0, "missing": 1}
    assert len(api.get("/v1/calls/days", headers=a["key"]).json()["days"]) == 31
    assert api.get("/v1/calls/days", headers=a["key"], params={"days": 61}).status_code == 422
    assert api.get("/v1/calls/days").status_code in (401, 403)
    assert not any(x["complete"] for x in api.get("/v1/calls/days", headers=ws["b"]["key"]).json()["days"])


# ---- the call page shows what every ticked check produced (2026-12-21) ------------------------------
def test_the_call_page_shows_the_crm_form_the_summary_and_why_a_check_failed(api, ws, media_tmp):
    """The CRM form was ticked in Settings, filled and paid for, and shown nowhere in the report."""
    a, b = ws["a"], ws["b"]
    cid = uuid.UUID(a["client_id"])
    day = (datetime.now(TBILISI).date() - timedelta(days=1)).isoformat()
    editor, _ = _link(api, a["key"], can_edit=True)
    assert api.put("/reports/settings", headers=editor,
                   json={"checks": ["semantic", "summary", "crm"]}).status_code == 200
    _meta(api, a["key"], day, ["c1"])
    job = uuid.UUID(_audio(api, a["key"], "c1").json()["job_id"])

    def field(key, kind="text", value=None, **more):
        return {"key": key, "label": key.title(), "type": kind, "source": "ai", "required": False,
                "status": "filled" if value not in (None, "") else "empty", "value": value,
                "evidence": [], "options": None, "unit": "", **more}
    options = [{"key": "claim", "label": "Claim", "parent": None},
               {"key": "late", "label": "Late", "parent": "claim"},
               {"key": "other", "label": "Other", "parent": None}]
    result = {"form_key": "main", "form_version": 1, "form_name": "Insurance", "fields": [
        field("reason", "choice", "late", options=options, evidence=[{"quote": "still waiting"}]),
        field("amount", "money", 120, unit="GEL"), field("urgent", "boolean", False),
        field("email", "email", required=True), field("policy", source="external", status="external"),
        field("clinic", status="not_applicable")]}

    async def _store(conn):
        await conn.execute(
            "INSERT INTO crm_results (client_id, job_id, form_key, form_version, form_name, result, "
            "created_at) VALUES ($1, $2, 'main', 1, 'Old', '{\"fields\": []}'::jsonb, now() - interval '1 hour')",
            cid, job)
        await conn.execute(
            "INSERT INTO crm_results (client_id, job_id, form_key, form_version, form_name, result, final, "
            "status) VALUES ($1, $2, 'main', 1, 'Insurance', $3::jsonb, $4::jsonb, 'approved')",
            cid, job, json.dumps(result), json.dumps({"reason": "other", "amount": 120}))
        await conn.execute(
            "INSERT INTO call_summaries (principal_type, client_id, job_ids, summary) VALUES "
            "('tenant', $1, ARRAY[$2::uuid], $3::jsonb)", cid, job,
            json.dumps({"short_summary": "A late claim.", "key_points": ["Waiting"], "action_items": []}))
        await conn.execute("UPDATE audio_jobs SET transcript = 'x', status = 'ready' WHERE id = $1", job)
        await conn.execute(
            "UPDATE bulk_items SET status = 'done', checks = $2::jsonb WHERE client_id = $1", cid,
            json.dumps({"semantic": {"status": "error", "error": "Credit balance is too low"},
                        "crm": {"status": "done"}, "summary": {"status": "done"}}))
    # No score, tone or fact-check: the filled form alone makes it an analysed call one can open.
    sql(_store)
    rows = api.get("/reports/calls", headers=editor, params={"scope": "all"}).json()["rows"]
    assert [(r["external_ref"], r["status"], r["id"]) for r in rows] == [("c1", "analysed", str(job))]
    c = api.get(f"/reports/calls/{job}", headers=editor).json()
    assert c["summary"] == {"text": "A late claim.", "key_points": ["Waiting"], "action_items": []}
    assert c["failed_checks"] == [{"check": "semantic", "error": "Credit balance is too low"}]
    assert len(c["crm"]) == 1
    form = c["crm"][0]
    assert (form["form"], form["status"]) == ("Insurance", "approved")
    by_key = {f["key"]: f for f in form["fields"]}
    assert list(by_key) == ["reason", "amount", "urgent", "email", "policy"]   # not "clinic"
    # The reviewer's value wins and the model's quote does not stand beside it.
    assert (by_key["reason"]["value"], by_key["reason"]["edited"], by_key["reason"]["quote"]) == \
        ("Other", True, None)
    assert by_key["amount"]["value"] == "120 GEL" and by_key["amount"]["edited"] is False
    assert by_key["urgent"]["value"] is False
    assert by_key["email"]["value"] is None and by_key["email"]["missing"] is True
    assert by_key["policy"]["external"] is True and by_key["policy"]["missing"] is False
    # Before the review: the model's own value, as the whole path, with what was said.
    _set("UPDATE crm_results SET final = NULL, status = 'draft' WHERE client_id = $1", cid)
    first = api.get(f"/reports/calls/{job}", headers=editor).json()["crm"][0]["fields"][0]
    assert first["value"].endswith("Late") and "Claim" in first["value"] and first["quote"] == "still waiting"
    other, _ = _link(api, b["key"])
    assert api.get(f"/reports/calls/{job}", headers=other).status_code == 404


def test_a_later_success_clears_a_failed_check_from_the_call_page():
    from app.services import reports
    bad, ok = {"status": "error", "error": "x"}, {"status": "done"}
    assert reports._failed_checks([{"checks": {"crm": bad, "score": bad}},
                                   {"checks": json.dumps({"crm": ok})}]) == [{"check": "score", "error": "x"}]


# ---- failed calls, run again from CQ's side (2026-12-21) ---------------------------------------------------
def _failure_fixture(api, a, day, refs):
    """Calls that arrived and were then marked the way a dead AI account leaves them. -> the job
    ids and the small helpers that change them."""
    cid = uuid.UUID(a["client_id"])
    _meta(api, a["key"], day, refs)
    jobs = {}
    for ref in refs:
        r = _audio(api, a["key"], ref)
        assert r.status_code == 201, r.text
        jobs[ref] = uuid.UUID(r.json()["job_id"])

    def item(ref, status, checks="{}", error=None):
        _set("UPDATE bulk_items SET status = $3, checks = $4::jsonb, error = $5, "
             "created_at = now() - interval '1 day' WHERE client_id = $1 AND external_ref = $2",
             cid, ref, status, checks, error)

    def job(ref, status="ready", transcript="Agent: hello.", semantic=None, scoring=None, error=None):
        _set("UPDATE audio_jobs SET status = $2, transcript = $3, semantic = $4::jsonb, "
             "scoring = $5::jsonb, error = $6 WHERE id = $1",
             jobs[ref], status, transcript, semantic, scoring, error)
    return cid, jobs, item, job


def _units(cid):
    return sql(lambda c: c.fetchval(
        "SELECT COALESCE(sum(n), 0) FROM usage_counters WHERE scope_key = $1", f"tenant:{cid}"))


def test_failed_calls_are_listed_with_the_reason_and_run_again_from_cq(api, ws, media_tmp):
    """GPI, 10 to 14 December: the nightly sender delivered, the AI account was empty, and nothing
    in CQ said so except a count. The Runs tab names the reason, and an editor runs the calls
    again without the tenant sending a thing."""
    a = ws["a"]
    day = (datetime.now(TBILISI).date() - timedelta(days=5)).isoformat()
    refs = ["ok", "checks", "stt", "silent", "gone"]
    editor, _ = _link(api, a["key"], user="Nika", can_edit=True)
    viewer, _ = _link(api, a["key"], user="Ana")
    assert api.put("/reports/settings", headers=editor, json={
        "checks": ["semantic", "summary", "crm", "score"], "daily_max": 20}).status_code == 200
    cid, jobs, item, job = _failure_fixture(api, a, day, refs)
    words = json.dumps({"speakers": [{"role": "agent", "text": {"politeness": 90, "overall": "polite"}}]})
    card = json.dumps({"weighted_total": 80, "dimensions": []})
    credit = "Your credit balance is too low to access the Anthropic API. req_011CWxyz1"
    failed = {"status": "error", "error": credit}
    done = {"status": "done"}
    job("ok", semantic=words, scoring=card)
    item("ok", "done", json.dumps({c: done for c in ("semantic", "summary", "crm", "score")}))
    job("checks")
    item("checks", "done", json.dumps({c: failed for c in ("semantic", "summary", "crm", "score")}))
    job("stt", "error", None, error="Transcription failed: credits")
    item("stt", "error", error="Transcription failed: credits")
    job("silent", "ready", "")
    item("silent", "error", error=bulk.NOTHING_SAID)
    job("gone", "error", None)
    item("gone", "error", error="Transcription failed: credits")
    _set("UPDATE audio_jobs SET audio_path = NULL WHERE id = $1", jobs["gone"])
    for ref in ("ok",):
        _set("INSERT INTO crm_results (client_id, job_id, form_key, form_version, result) "
             "VALUES ($1, $2, 'f', 1, '{\"fields\": []}'::jsonb)", cid, jobs[ref])
        _set("INSERT INTO call_summaries (principal_type, client_id, job_ids, summary) "
             "VALUES ('tenant', $1, ARRAY[$2::uuid], '{\"short_summary\": \"s\"}'::jsonb)", cid, jobs[ref])

    def row():
        return next(d for d in api.get("/reports/runs", headers=editor).json()["days"] if d["day"] == day)

    # 1. The Runs tab says what went wrong, once, not once per call and not with a request id.
    r = row()
    assert (r["failed"], r["check_errors"]) == (3, 1)
    assert r["reasons"][0] == {"check": None, "error": "Transcription failed: credits", "calls": 2}
    by = {(x["check"], x["error"]): x["calls"] for x in r["reasons"]}
    assert by[("crm", "Your credit balance is too low to access the Anthropic API.")] == 1
    assert (None, bulk.NOTHING_SAID) in by

    # 2. Anyone can ask what a retry would do; nothing is started.
    plan = api.get("/reports/retry", headers=viewer, params={"days": day})
    assert plan.status_code == 200, plan.text
    plan = plan.json()
    assert (plan["calls"], plan["retryable"], plan["transcribe"]) == (4, 2, 1)
    assert plan["runs"] == {"semantic": 2, "summary": 2, "crm": 2, "score": 2}
    assert plan["units"] == 4 + 5 and plan["cannot"] == {"nothing_said": 1, "audio_gone": 1}
    assert api.get("/reports/retry", headers=viewer, params={"days": "tomorrow"}).status_code == 400
    assert api.get("/reports/retry", headers=viewer, params={"days": ","}).status_code == 400

    # 3. Only an editing link starts it, and it needs exactly one of days / calls.
    assert api.post("/reports/retry", headers=viewer, json={"days": [day]}).status_code == 403
    for bad in ({}, {"days": [day], "refs": ["x"]}, {"days": ["nope"]},
                {"days": [(datetime.now(TBILISI).date() + timedelta(days=1)).isoformat()]}):
        assert api.post("/reports/retry", headers=editor, json=bad).status_code == 400, bad
    before = _units(cid)
    out = api.post("/reports/retry", headers=editor, json={"days": [day]})
    assert out.status_code == 201, out.text
    out = out.json()
    assert (out["calls"], out["units"], out["remaining"], out["skipped"]) == (2, 9, 0, 0)
    assert out["cannot"] == {"nothing_said": 1, "audio_gone": 1}
    assert _units(cid) - before == 9                       # what was shown is what was paid

    # 4. The recording is the same one (History has no second row), the day's run holds the new
    #    items, and the Runs tab follows: two on their way, the two that cannot run are still there.
    items = sql(lambda c: c.fetch(
        "SELECT i.external_ref, i.status, i.job_id, i.checks, r.backfill_day::text AS bd, r.origin "
        "FROM bulk_items i JOIN bulk_runs r ON r.id = i.run_id WHERE i.client_id = $1 "
        "AND i.external_ref = ANY($2) ORDER BY i.created_at DESC LIMIT 2", cid, ["checks", "stt"]))
    assert {x["external_ref"] for x in items} == {"checks", "stt"}
    assert all(x["status"] == "queued" and x["bd"] == day and x["origin"] == "intake" for x in items)
    assert {x["external_ref"]: x["job_id"] for x in items} == {"checks": jobs["checks"], "stt": jobs["stt"]}
    stt = sql(lambda c: c.fetchrow("SELECT status, error FROM audio_jobs WHERE id = $1", jobs["stt"]))
    assert (stt["status"], stt["error"]) == (bulk.JOB_STATUS, None)
    r = row()
    assert (r["in_progress"], r["failed"], r["check_errors"], r["analysed"]) == (2, 2, 0, 1)
    assert {e["external_ref"] for e in r["errors"]} == {"silent", "gone"}

    # 5. A second press does nothing: the calls are on their way, and the rest cannot run.
    before = _units(cid)
    again = api.post("/reports/retry", headers=editor, json={"days": [day]})
    assert again.status_code == 200 and again.json()["calls"] == 0 and _units(cid) == before

    # 6. A call is run again by itself, and only for what failed: the CRM form, once more.
    job("checks", semantic=words, scoring=card)
    _set("INSERT INTO call_summaries (principal_type, client_id, job_ids, summary) "
         "VALUES ('tenant', $1, ARRAY[$2::uuid], '{\"short_summary\": \"s\"}'::jsonb)", cid, jobs["checks"])
    item("checks", "done", json.dumps({"semantic": done, "summary": done, "score": done, "crm": failed}))
    before = _units(cid)
    one = api.post("/reports/retry", headers=editor, json={"refs": ["checks"]})
    assert one.status_code == 201 and (one.json()["calls"], one.json()["units"]) == (1, 1)
    assert _units(cid) - before == 1
    newest = sql(lambda c: c.fetchrow(
        "SELECT i.status, i.checks FROM bulk_items i WHERE i.client_id = $1 AND i.external_ref = 'checks' "
        "ORDER BY i.created_at DESC LIMIT 1", cid))
    todo = [k for k, v in bulk._checks_of(newest["checks"]).items() if v.get("status") != "skipped"]
    assert newest["status"] == "queued" and todo == []        # the other three are marked kept
    assert api.post("/reports/retry", headers=editor, json={"refs": ["ok"]}).status_code == 400

    # 7. A retry is a call being analysed again, not a new call: it does not use up the day's maximum.
    assert api.put("/reports/settings", headers=editor, json={"daily_max": 3}).status_code == 200
    _meta(api, a["key"], day, ["fresh"])
    got = _again(api, a["key"], "fresh", day)
    assert got[1]["status"] == "queued", got       # 3 items in the day's run, 2 different calls, maximum 3

    # 8. The change is in the log, with the name from the link.
    log = api.get("/reports/settings", headers=editor).json()["changes"]
    mine = [c for c in log if c["what"] == "retry"]
    assert mine and mine[0]["actor"] == "Nika" and mine[0]["detail"]["calls"] in (1, 2)

    # 9. Another workspace sees none of it.
    other, _ = _link(api, ws["b"]["key"], can_edit=True)
    assert api.post("/reports/retry", headers=other, json={"refs": ["checks"]}).status_code == 400
    assert api.get("/reports/retry", headers=other, params={"days": day}).json()["calls"] == 0


def test_a_retry_that_loses_a_race_or_hits_the_plan_limit_leaves_nothing_behind(
        api, ws, media_tmp, monkeypatch):
    a = ws["a"]
    day = (datetime.now(TBILISI).date() - timedelta(days=3)).isoformat()
    editor, _ = _link(api, a["key"], can_edit=True)
    assert api.put("/reports/settings", headers=editor,
                   json={"checks": ["semantic", "score"]}).status_code == 200
    cid, jobs, item, job = _failure_fixture(api, a, day, ["r1", "r2", "r3", "race"])
    failed = json.dumps({c: {"status": "error", "error": "provider down"} for c in ("semantic", "score")})
    for ref in jobs:
        job(ref)
        item(ref, "done", failed)

    # A placeholder whose upload died long ago is no file: the call is still failed and runs.
    _set("INSERT INTO bulk_items (run_id, client_id, filename, external_ref, status, created_at) "
         "SELECT run_id, client_id, filename, external_ref, 'receiving', now() - interval '3 hours' "
         "FROM bulk_items WHERE client_id = $1 AND external_ref = 'r1'", cid)
    plan = api.get("/reports/retry", headers=editor, params={"days": day}).json()
    assert (plan["calls"], plan["retryable"]) == (4, 4)

    # Somebody else started 'race' between the plan and the placeholder: no second item, no unit.
    real = intake._needs

    async def racing(conn, client_id, job_ids, checks):
        out = await real(conn, client_id, job_ids, checks)
        await conn.execute(
            "INSERT INTO bulk_items (run_id, client_id, job_id, filename, external_ref, status) "
            "SELECT run_id, client_id, job_id, filename, external_ref, 'queued' FROM bulk_items "
            "WHERE client_id = $1 AND external_ref = 'race' ORDER BY created_at DESC LIMIT 1", cid)
        return out
    monkeypatch.setattr(intake, "_needs", racing)
    before = _units(cid)
    got = api.post("/reports/retry", headers=editor, json={"refs": ["race"]}).json()
    assert (got["calls"], got["skipped"]) == (0, 1) and _units(cid) == before
    monkeypatch.setattr(intake, "_needs", real)
    n = sql(lambda c: c.fetchval("SELECT count(*) FROM bulk_items WHERE client_id = $1 "
                                 "AND external_ref = 'race'", cid))
    assert n == 2

    # The plan's limit stops the rest, says why, and leaves no placeholder.
    from fastapi import HTTPException
    spent = {"n": 0}
    real_reserve = intake.limits.reserve

    async def limited(principal, kind, size=0):
        spent["n"] += 1
        if spent["n"] > 4:
            raise HTTPException(status_code=429, detail="The plan's limit is reached.")
        return await real_reserve(principal, kind, size)
    monkeypatch.setattr(intake.limits, "reserve", limited)
    got = api.post("/reports/retry", headers=editor, json={"refs": ["r1", "r2", "r3"]})
    assert got.status_code == 201, got.text
    got = got.json()
    assert (got["calls"], got["units"], got["stopped"]) == (2, 4, "The plan's limit is reached.")
    left = sql(lambda c: c.fetchval(
        "SELECT count(*) FROM bulk_items WHERE client_id = $1 AND status = 'receiving' "
        "AND created_at > now() - interval '1 hour'", cid))
    assert left == 0
    spent["n"] = 99
    none = api.post("/reports/retry", headers=editor, json={"refs": ["r3"]})
    assert none.status_code == 429 and "limit" in none.json()["detail"]
