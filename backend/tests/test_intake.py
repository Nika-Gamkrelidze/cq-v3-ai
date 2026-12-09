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
        for table in ("call_meta", "bulk_runs", "audio_jobs", "scoring_configs"):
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
