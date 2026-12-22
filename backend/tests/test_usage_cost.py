"""Cost by feature, origin, run and the CSV exports (2026-12-23).

The operator prices the product from these tables, so what is pinned is arithmetic: shares add
to 100, an average divides by PRICED calls only, a per-minute figure divides by the minutes of
the same period and workspace, a filter by origin or run narrows exactly, an unpriced call is a
floor and never a zero, and a CSV cannot run as a formula. Prices are rows of this test's own
provider, so nothing a developer's database holds can move a number.
"""
import asyncio
import csv
import io
import uuid
from datetime import timedelta

import pytest

from app.config import settings
from app.services import attribution, auth, bulk, llm, usage, usage_cost
from app.services.auth import Principal
from conftest import sql

ADMIN = {"X-Admin-Token": settings.admin_token}


# ---------------------------------------------------------------------------
# Pure
# ---------------------------------------------------------------------------
def test_origin_of_a_request():
    mk = lambda **k: Principal(**k)
    assert auth.origin_of(mk(kind="anonymous", via="none")) == "public"
    assert auth.origin_of(mk(kind="superadmin", via="admin_token")) == "operator"
    assert auth.origin_of(mk(kind="tenant", client_id="c", role="superadmin", via="token")) == "operator"
    assert auth.origin_of(mk(kind="tenant", client_id="c", role="apikey", via="apikey")) == "api"
    assert auth.origin_of(mk(kind="tenant", client_id="c", role="owner", via="token")) == "app"
    assert auth.origin_of(mk(kind="user", user_id="u", via="token")) == "app"
    assert auth.origin_of(mk(kind="integration", client_id="c", integration_id="i", via="cqkey")) == "bot"
    assert {auth.origin_of(mk(kind="anonymous", via="none"))} <= set(usage.ORIGINS)


def test_a_bulk_items_origin_is_the_way_its_run_ran():
    assert bulk.run_origin({"mode": "now", "run_origin": "workspace"}) == "bulk_now"
    assert bulk.run_origin({"mode": "economy", "run_origin": "api"}) == "bulk_economy"
    assert bulk.run_origin({"mode": "economy", "run_origin": "intake"}) == "report_intake"
    assert bulk.run_origin({"mode": "now", "run_origin": "rescore"}) == "report_rescore"


def test_record_writes_origin_and_run_from_the_request_context(monkeypatch):
    rows = []

    async def fake_write(row):
        rows.append(row)
    monkeypatch.setattr(llm, "_write_usage", fake_write)

    async def go():
        attribution.set_origin("bulk_now")
        attribution.set_run("11111111-1111-1111-1111-111111111111")
        llm._record(feature="scoring", client_id=None, integration_id=None, model="m",
                    latency_ms=1, ok=True)
        attribution.set_origin(None)
        attribution.set_run(None)
        llm._record(feature="scoring", client_id=None, integration_id=None, model="m",
                    latency_ms=1, ok=True)                 # the worker, no request
        llm._record(feature="scoring", client_id=None, integration_id=None, model="m",
                    latency_ms=1, ok=True, origin="bulk_economy",
                    run_id="22222222-2222-2222-2222-222222222222")   # a batch answer
        await asyncio.sleep(0.05)
    asyncio.run(go())
    assert [(r[-2], r[-1]) for r in rows] == [
        ("bulk_now", "11111111-1111-1111-1111-111111111111"),
        ("background", None),
        ("bulk_economy", "22222222-2222-2222-2222-222222222222")]


def test_the_filter_knows_origins_and_runs():
    f = usage.parse_filter(origin="bulk_now", run_id="11111111-1111-1111-1111-111111111111")
    where, args = usage.where_sql(f)
    assert "COALESCE(u.origin, 'unknown') = " in where and "u.run_id = " in where
    assert "bulk_now" in args
    with pytest.raises(usage.FilterError):
        usage.parse_filter(origin="nonsense")
    with pytest.raises(usage.FilterError):
        usage.parse_filter(run_id="not-a-uuid")


def test_csv_cells_cannot_run_as_formulas():
    assert usage_cost.cell("=HYPERLINK(\"x\")") == "'=HYPERLINK(\"x\")"
    assert usage_cost.cell("+1") == "'+1" and usage_cost.cell("@a") == "'@a"
    assert usage_cost.cell(-5) == "-5"                 # a number is not text
    assert usage_cost.cell(None) == "" and usage_cost.cell(True) == "true"
    assert usage_cost.csv_line(["a,b", 'q"q']) == '"a,b","q""q"\r\n'


# ---------------------------------------------------------------------------
# Seeded
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def world(api):
    sfx = uuid.uuid4().hex[:8]
    prov = f"costtest-{sfx}"

    async def _setup(conn):
        cid = await conn.fetchval(
            "INSERT INTO clients (slug, name, api_key) VALUES ($1,$2,$3) RETURNING id",
            f"usagecost-{sfx}", f"Usage cost {sfx}", f"usagecost-key-{sfx}")
        # $1000 / 1M input tokens, $2000 / 1M output; speech $36 / hour (= $0.01 a second).
        await conn.execute("""
            INSERT INTO ai_prices (provider, model, capability, effective_from, input_per_mtok,
                                   output_per_mtok, audio_per_hour)
            VALUES ($1, 'm-text', 'llm', now() - interval '30 days', 1000, 2000, NULL),
                   ($1, 'm-stt',  'stt', now() - interval '30 days', NULL, NULL, 36)""", prov)
        run = await conn.fetchval(
            "INSERT INTO bulk_runs (client_id, name, mode, checks, origin, status) "
            "VALUES ($1, $2, 'economy', '{score}', 'intake', 'done') RETURNING id", cid, f"run-{sfx}")
        jobs = []
        for n in range(3):
            jobs.append(await conn.fetchval(
                "INSERT INTO audio_jobs (filename, client_id, status) VALUES ($1,$2,'done') "
                "RETURNING id", f"=call-{n}-{sfx}.wav", cid))
        ins = """
            INSERT INTO llm_usage (client_id, feature, model, provider, capability, input_tokens,
                                   output_tokens, audio_seconds, ok, latency_ms, job_id, origin,
                                   run_id, actor, created_at)
            VALUES ($1,$2,$3,$4,$5,$6,$7,$8,true,10,$9,$10,$11,'tenant:owner', now() - interval '5 minutes')"""
        # Each recording: 120 s of speech ($1.20), a score (1000 in + 500 out = $2.00),
        # a summary ($1.00 for 500 in + 250 out ... see below). Jobs 0-1 came through the
        # intake run, job 2 from a person in the app.
        for i, job in enumerate(jobs):
            origin, rid = ("report_intake", run) if i < 2 else ("app", None)
            await conn.execute(ins, cid, "transcribe", "m-stt", prov, "stt", None, None, 120.0,
                               job, origin, rid)
            await conn.execute(ins, cid, "scoring", "m-text", prov, "llm", 1000, 500, None,
                               job, origin, rid)
        # One summary of job 0 whose model has no price (unpriced), and one chat call with none.
        await conn.execute(ins, cid, "summarise", "m-unpriced", prov, "llm", 100, 10, None,
                           jobs[0], "report_intake", run)
        await conn.execute(ins, cid, "autopilot", "m-text", prov, "llm", 1000, 0, None,
                           None, "bot", None)
        return {"cid": str(cid), "run": str(run), "prov": prov, "jobs": [str(j) for j in jobs]}

    data = sql(_setup)
    yield data

    async def _cleanup(conn):
        cid = uuid.UUID(data["cid"])
        await conn.execute("DELETE FROM llm_usage WHERE client_id = $1", cid)
        await conn.execute("DELETE FROM audio_jobs WHERE client_id = $1", cid)
        await conn.execute("DELETE FROM clients WHERE id = $1", cid)
        await conn.execute("DELETE FROM ai_prices WHERE provider = $1", data["prov"])
    sql(_cleanup)


def _get(api, path, **params):
    r = api.get(path, params=params, headers=ADMIN)
    assert r.status_code == 200, r.text
    return r


def test_cost_by_feature_arithmetic(api, world):
    body = _get(api, "/admin/usage/features", client_id=world["cid"]).json()
    groups = {g["group"]: g for g in body["groups"]}
    # transcription: 3 x 120 s at $0.01 / s; score: 3 x $2.00; summary and bot as below.
    assert groups["transcription"]["cost_usd"] == pytest.approx(3.6)
    assert groups["score"]["cost_usd"] == pytest.approx(3 * (1000 * 1000 + 500 * 2000) / 1e6)
    assert groups["bot"]["cost_usd"] == pytest.approx(1.0)
    # The summary's model has no price: a floor, never a zero cost in the average.
    s = groups["summary"]
    assert (s["calls"], s["priced_calls"], s["unpriced_calls"]) == (1, 0, 1)
    assert s["cost_usd"] == 0 and s["avg_cost_per_call"] is None
    t = body["totals"]
    assert t["unpriced_calls"] == 1 and t["calls"] == 8
    assert sum(g["share_pct"] for g in body["groups"]) == pytest.approx(100.0)
    assert [g["rank"] for g in body["groups"]] == list(range(1, len(body["groups"]) + 1))
    costs = [g["cost_usd"] for g in body["groups"]]
    assert costs == sorted(costs, reverse=True)
    assert body["unpriced_models"][0]["model"] == "m-unpriced"
    # An average divides by priced calls; per recording uses each recording's own sum.
    assert groups["score"]["avg_cost_per_call"] == pytest.approx(2.0)
    assert groups["score"]["recordings"] == 3
    assert groups["score"]["cost_per_recording"]["median"] == pytest.approx(2.0)
    # Per audio minute: score costs $6.00 over 6 minutes of transcribed speech.
    assert t["audio_minutes"] == pytest.approx(6.0)
    assert groups["score"]["cost_per_audio_minute"] == pytest.approx(1.0)
    assert groups["bot"]["cost_per_audio_minute"] is None          # not a function of length
    assert body["per_recording"]["recordings"] == 3
    assert body["per_recording"]["median"] == pytest.approx(3.2)   # $1.20 + $2.00


def test_a_feature_filter_keeps_the_same_minutes_denominator(api, world):
    body = _get(api, "/admin/usage/features", client_id=world["cid"], group="score").json()
    assert [g["group"] for g in body["groups"]] == ["score"]
    assert body["totals"]["audio_minutes"] == pytest.approx(6.0)
    assert body["groups"][0]["cost_per_audio_minute"] == pytest.approx(1.0)


def test_origin_and_run_narrow_exactly(api, world):
    cid = world["cid"]
    app_only = _get(api, "/admin/usage/features", client_id=cid, origin="app").json()
    assert app_only["totals"]["calls"] == 2 and app_only["totals"]["audio_minutes"] == pytest.approx(2.0)
    intake = _get(api, "/admin/usage/features", client_id=cid, run_id=world["run"]).json()
    assert intake["totals"]["calls"] == 5
    by_origin = {r["origin"]: r for r in _get(api, "/admin/usage/overview", client_id=cid).json()["by_origin"]}
    assert by_origin["report_intake"]["calls"] == 5 and by_origin["app"]["calls"] == 2
    assert by_origin["bot"]["calls"] == 1
    calls = _get(api, "/admin/usage/calls", client_id=cid, origin="bot").json()
    assert calls["total"] == 1 and calls["rows"][0]["origin"] == "bot"
    facets = _get(api, "/admin/usage/overview", client_id=cid).json()["facets"]["origins"]
    assert set(facets) == {"report_intake", "app", "bot"}
    assert api.get("/admin/usage/features", params={"origin": "zzz"}, headers=ADMIN).status_code == 400


def test_runs_list_costs_each_run(api, world):
    rows = _get(api, "/admin/usage/runs", client_id=world["cid"]).json()["rows"]
    assert len(rows) == 1
    r = rows[0]
    assert r["run_id"] == world["run"] and r["origin"] == "report_intake"
    assert r["recordings"] == 2 and r["calls"] == 5 and r["unpriced_calls"] == 1
    assert r["cost_usd"] == pytest.approx(2 * 1.2 + 2 * 2.0)
    assert r["cost_per_recording"] == pytest.approx(r["cost_usd"] / 2)
    assert r["cost_per_audio_minute"] == pytest.approx(r["cost_usd"] / 4)


def test_csv_exports(api, world):
    r = _get(api, "/admin/usage/calls.csv", client_id=world["cid"])
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    text = r.content.decode("utf-8")
    assert text.startswith("\ufeff")
    rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    header, body = rows[0], rows[1:]
    assert "client_ip" not in header and "cost_usd" in header and "origin" in header
    assert len(body) == 8
    names = [row[header.index("recording")] for row in body if row[header.index("recording")]]
    assert names and all(n.startswith("'=") for n in names)         # a formula stays text
    f = list(csv.reader(io.StringIO(_get(api, "/admin/usage/features.csv",
                                         client_id=world["cid"]).content.decode("utf-8").lstrip("\ufeff"))))
    assert f[0][0] == "level" and {"analyser", "feature"} <= {row[0] for row in f[1:]}
    assert sum(1 for row in f[1:] if row[0] == "analyser") == 4


def test_the_new_routes_are_superadmin_only(api):
    for path in ("features", "runs", "calls.csv", "features.csv"):
        assert api.get(f"/admin/usage/{path}").status_code == 401
        assert api.get(f"/admin/usage/{path}", headers={"X-Admin-Token": "wrong"}).status_code == 401


def test_rows_from_before_the_column_get_a_best_guess(api, world):
    """The migration's backfill: from the bulk run when there is one, else from who made the
    call; what cannot be told is 'unknown', never NULL (so the next start has nothing to scan)."""
    from pathlib import Path
    cid = uuid.UUID(world["cid"])
    script = (Path(usage_cost.__file__).parents[2] / "db" / "usage_origin.sql").read_text(encoding="utf-8")

    async def go(conn):
        ids = {}
        for label, actor, batch in (("anon", "anonymous", False), ("op", "tenant:superadmin", False),
                                    ("bot", "integration:abc", False), ("key", "tenant:apikey", False),
                                    ("user", "user:1", False), ("none", None, False),
                                    ("odd", "weird", False), ("batch", "tenant:owner", True)):
            ids[label] = await conn.fetchval(
                "INSERT INTO llm_usage (client_id, feature, model, ok, latency_ms, actor, batch) "
                "VALUES ($1,'scoring','m-text',true,1,$2,$3) RETURNING id", cid, actor, batch)
        # A recording that sits in the intake run: its row follows the run.
        item_job = uuid.UUID(world["jobs"][2])
        run = uuid.UUID(world["run"])
        await conn.execute("INSERT INTO bulk_items (run_id, client_id, job_id, filename) "
                           "VALUES ($1,$2,$3,'x.wav')", run, cid, item_job)
        ids["run"] = await conn.fetchval(
            "INSERT INTO llm_usage (client_id, feature, model, ok, latency_ms, job_id) "
            "VALUES ($1,'scoring','m-text',true,1,$2) RETURNING id", cid, item_job)
        await conn.execute(script)
        rows = await conn.fetch("SELECT id, origin, run_id FROM llm_usage WHERE id = ANY($1::uuid[])",
                                list(ids.values()))
        got = {r["id"]: (r["origin"], r["run_id"]) for r in rows}
        await conn.execute("DELETE FROM bulk_items WHERE job_id = $1", item_job)
        return {k: got[v] for k, v in ids.items()}, run
    got, run = sql(go)
    assert got["anon"][0] == "public" and got["op"][0] == "operator" and got["bot"][0] == "bot"
    assert got["key"][0] == "api" and got["user"][0] == "app" and got["none"][0] == "background"
    assert got["odd"][0] == "unknown" and got["batch"][0] == "bulk_economy"
    assert got["run"] == ("report_intake", run)
