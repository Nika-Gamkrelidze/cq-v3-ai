"""Bulk analysis (services/bulk.py, routers/bulk.py, docs/BULK_ANALYSIS.md).

What must hold: a run belongs to one workspace and nobody else can see or touch it; each file is
an ordinary recording that waits as `waiting` (the api's restart sweep must not fail it); the
worker transcribes it and runs exactly the run's checks, in Economy mode inside the batch scope
and in Now mode live; the score runs after — and reads — the fact-check and the tone; a check
that fails is that check's failure, not the file's; and a restarted file skips what is done.

Routes over HTTP; the worker on the app's own loop (`api.portal.call`), with transcription and
the analysers replaced by fakes — no model, no speech-to-text provider.
"""
import asyncio
import uuid

import pytest

from app.services import (analysis, bulk, crm_extract, factcheck, llm_batch, media, scoring,
                          semantic, voice)
from conftest import sql


def _key(seed, tenant="a"):
    return {"X-API-Key": seed[tenant]["api_key"]}


@pytest.fixture
def media_tmp(tmp_path, monkeypatch):
    root = tmp_path / "media"
    root.mkdir()
    monkeypatch.setattr(media, "MEDIA_ROOT", root)
    return root


@pytest.fixture
def runs(seed):
    yield
    for t in ("a", "b"):
        cid = uuid.UUID(seed[t]["client_id"])
        sql(lambda c: c.execute("DELETE FROM bulk_runs WHERE client_id = $1", cid))


def _new_run(api, seed, checks, mode="economy", files=1, tenant="a"):
    h = _key(seed, tenant)
    r = api.post("/bulk", headers=h, json={"mode": mode, "checks": checks, "name": "t"})
    assert r.status_code == 201, r.text
    run = r.json()
    for i in range(files):
        f = api.post(f"/bulk/{run['id']}/files", headers=h,
                     files={"file": (f"call{i}.mp3", b"ID3-not-really-audio", "audio/mpeg")},
                     data={"external_ref": f"ref-{i}"})
        assert f.status_code == 201, f.text
    return run


# ---- the routes ----------------------------------------------------------------------------------
def test_a_run_is_created_filled_started_and_only_its_workspace_sees_it(api, seed, media_tmp, runs):
    h = _key(seed)
    run = _new_run(api, seed, ["score", "factcheck", "factcheck", "crm"], files=2)
    assert run["checks"] == ["factcheck", "crm", "score"] and run["status"] == "open"

    got = api.get(f"/bulk/{run['id']}", headers=h).json()
    assert got["files"] == 2 and [i["external_ref"] for i in got["items"]] == ["ref-0", "ref-1"]
    job_id = got["items"][0]["job_id"]
    row = sql(lambda c: c.fetchrow("SELECT status, batch_id, audio_path FROM audio_jobs "
                                   "WHERE id = $1", uuid.UUID(job_id)))
    assert row["status"] == "waiting" and str(row["batch_id"]) == run["id"] and row["audio_path"]

    assert api.post(f"/bulk/{run['id']}/start", headers=h).json()["status"] == "running"
    late = api.post(f"/bulk/{run['id']}/files", headers=h,
                    files={"file": ("x.mp3", b"ID3", "audio/mpeg")})
    assert late.status_code == 409
    assert api.post(f"/bulk/{run['id']}/start", headers=h).status_code == 409

    assert api.get("/bulk", headers=h).json()["runs"][0]["id"] == run["id"]
    # Another workspace: not found, everywhere — never "forbidden", which would confirm the id.
    other = _key(seed, "b")
    assert api.get(f"/bulk/{run['id']}", headers=other).status_code == 404
    assert api.post(f"/bulk/{run['id']}/cancel", headers=other).status_code == 404
    assert api.post(f"/bulk/{run['id']}/files", headers=other,
                    files={"file": ("x.mp3", b"ID3", "audio/mpeg")}).status_code == 404
    assert all(r["id"] != run["id"] for r in api.get("/bulk", headers=other).json()["runs"])
    # The partner surface is the same routes.
    assert api.get(f"/v1/bulk/{run['id']}", headers=h).json()["id"] == run["id"]


def test_what_cannot_run_is_refused_before_anything_is_stored(api, seed, media_tmp, runs):
    h = _key(seed)
    assert api.post("/bulk", json={"mode": "now", "checks": ["crm"]}).status_code == 401
    assert api.post("/bulk", headers=h, json={"mode": "later", "checks": ["crm"]}).status_code == 400
    assert api.post("/bulk", headers=h, json={"mode": "now", "checks": []}).status_code == 400
    assert api.post("/bulk", headers=h, json={"mode": "now", "checks": ["magic"]}).status_code == 400
    empty = api.post("/bulk", headers=h, json={"mode": "now", "checks": ["crm"]}).json()
    assert api.post(f"/bulk/{empty['id']}/start", headers=h).status_code == 409
    assert api.post(f"/bulk/{empty['id']}/files", headers=h,
                    files={"file": ("x.mp3", b"", "audio/mpeg")}).status_code == 400


def test_a_restart_sweep_leaves_a_waiting_file_alone(api, seed, media_tmp, runs):
    run = _new_run(api, seed, ["crm"])
    job_id = api.get(f"/bulk/{run['id']}", headers=_key(seed)).json()["items"][0]["job_id"]
    api.portal.call(analysis.sweep_stuck_jobs)
    status = sql(lambda c: c.fetchval("SELECT status FROM audio_jobs WHERE id = $1",
                                      uuid.UUID(job_id)))
    assert status == "waiting"


# ---- the worker ----------------------------------------------------------------------------------
@pytest.fixture
def fakes(monkeypatch):
    """Transcription and every analyser replaced; each records whether it ran in batch mode."""
    seen: dict[str, list] = {"batch": [], "score_inputs": []}

    async def transcribe(client_id, audio, filename, content_type, transcription=None):
        if filename == "broken.mp3":
            raise RuntimeError("the provider refused the file")
        return {"text": "agent: hello\ncustomer: what is the fee?", "language_code": "ka"}

    async def run_factcheck(transcript, client_id, api_key, model, segments=None):
        seen["batch"].append(("factcheck", llm_batch.active()))
        return {"claims": [], "accuracy_score": 90}

    async def analyse(**kw):
        seen["batch"].append(("semantic", llm_batch.active()))
        return {"text": {"overall": "calm"}}

    async def fill(defn, **kw):
        seen["batch"].append(("crm", llm_batch.active()))
        return {"values": {}, "form_key": kw["form_key"], "form_version": kw["form_version"]}

    async def run_scoring(transcript, config, api_key, model, **kw):
        seen["batch"].append(("score", llm_batch.active()))
        seen["score_inputs"].append((kw.get("kb_check"), kw.get("semantic")))
        return {"dimensions": [], "weighted_total": 80}

    monkeypatch.setattr(voice, "transcribe", transcribe)
    monkeypatch.setattr(factcheck, "run_factcheck", run_factcheck)
    monkeypatch.setattr(semantic, "analyse", analyse)
    monkeypatch.setattr(crm_extract, "fill", fill)
    monkeypatch.setattr(scoring, "run_scoring", run_scoring)
    return seen


async def _drain():
    await bulk.tick()
    while bulk._tasks:
        await asyncio.gather(*list(bulk._tasks.values()), return_exceptions=True)
        await bulk.tick()


def _start_and_run(api, seed, run):
    assert api.post(f"/bulk/{run['id']}/start", headers=_key(seed)).status_code == 200
    api.portal.call(_drain)
    return api.get(f"/bulk/{run['id']}", headers=_key(seed)).json()


def test_economy_runs_every_check_in_batch_mode_and_scores_from_the_stored_results(
        api, seed, media_tmp, runs, fakes):
    run = _new_run(api, seed, ["factcheck", "semantic", "crm", "score"], files=2)
    done = _start_and_run(api, seed, run)

    assert done["status"] == "done" and done["done"] == 2
    for item in done["items"]:
        assert item["status"] == "done"
        assert {k: v["status"] for k, v in item["checks"].items()} == {
            "factcheck": "done", "semantic": "done", "crm": "done", "score": "done"}
    assert fakes["batch"] and all(active for _, active in fakes["batch"])
    # The score read what this run's fact-check and tone had just stored on the recording.
    assert fakes["score_inputs"] == [({"claims": [], "accuracy_score": 90},
                                      {"text": {"overall": "calm"}})] * 2
    job = sql(lambda c: c.fetchrow(
        "SELECT status, transcript, kb_check IS NOT NULL AS fc, scoring IS NOT NULL AS sc "
        "FROM audio_jobs WHERE id = $1", uuid.UUID(done["items"][0]["job_id"])))
    assert job["status"] == "ready" and "fee" in job["transcript"] and job["fc"] and job["sc"]


def test_now_mode_runs_live(api, seed, media_tmp, runs, fakes):
    run = _new_run(api, seed, ["factcheck", "score"], mode="now")
    _start_and_run(api, seed, run)
    assert fakes["batch"] and not any(active for _, active in fakes["batch"])


def test_a_failed_check_is_the_checks_and_a_failed_transcription_is_the_files(
        api, seed, media_tmp, runs, fakes, monkeypatch):
    async def bad_crm(defn, **kw):
        raise crm_extract.CrmError("the model refused")
    monkeypatch.setattr(crm_extract, "fill", bad_crm)

    h = _key(seed)
    run = _new_run(api, seed, ["crm", "factcheck"])
    bad = api.post(f"/bulk/{run['id']}/files", headers=h,
                   files={"file": ("broken.mp3", b"ID3", "audio/mpeg")})
    assert bad.status_code == 201
    done = _start_and_run(api, seed, run)

    good, broken = done["items"]
    assert good["status"] == "done"
    assert good["checks"]["crm"]["status"] == "error" and "refused" in good["checks"]["crm"]["error"]
    assert good["checks"]["factcheck"]["status"] == "done"
    assert broken["status"] == "error" and "refused the file" in broken["error"]
    status = sql(lambda c: c.fetchval("SELECT status FROM audio_jobs WHERE id = $1",
                                      uuid.UUID(broken["job_id"])))
    assert status == "error"
    assert done["status"] == "done" and done["failed"] == 1


def test_a_restarted_file_skips_what_is_done(api, seed, media_tmp, runs, fakes):
    run = _new_run(api, seed, ["factcheck", "crm"])
    item = api.get(f"/bulk/{run['id']}", headers=_key(seed)).json()["items"][0]
    # As if the worker stopped after the fact-check finished.
    sql(lambda c: c.execute(
        """UPDATE bulk_items SET status = 'checking',
                  checks = '{"factcheck": {"status": "done"}}'::jsonb WHERE id = $1""",
        uuid.UUID(item["id"])))
    _start_and_run(api, seed, run)
    assert [name for name, _ in fakes["batch"]] == ["crm"]


def test_cancel_stops_files_that_have_not_started(api, seed, media_tmp, runs, fakes):
    h = _key(seed)
    run = _new_run(api, seed, ["crm"], files=2)
    assert api.post(f"/bulk/{run['id']}/start", headers=h).status_code == 200
    cancelled = api.post(f"/bulk/{run['id']}/cancel", headers=h).json()
    assert cancelled["status"] == "cancelled" and cancelled["cancelled"] == 2
    api.portal.call(_drain)
    assert fakes["batch"] == []


def test_the_same_reference_can_be_analysed_again_in_another_run(api, seed, media_tmp, runs):
    # audio_jobs is unique on (workspace, external_ref) for the partner /v1/analyses idempotency;
    # a bulk reference must not collide with it, or analysing a call twice is a 500.
    first = _new_run(api, seed, ["crm"])
    again = _new_run(api, seed, ["crm"])
    h = _key(seed)
    refs = [api.get(f"/bulk/{r['id']}", headers=h).json()["items"][0]["external_ref"]
            for r in (first, again)]
    assert refs == ["ref-0", "ref-0"]
