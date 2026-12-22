"""What each feature really costs us, per call, per recording and per audio minute; what a bulk
run cost; and the CSV exports of both and of the call log (superadmin only, see the router).

Built for pricing (2026-12-23): the operator needs "what does one fact-check cost, and what
share of the bill is it" to set prices, so every number here is one a price sheet is made of.

Rules that must not regress:
  * Money is the STORED `cost_usd` (db/pricing.sql), at the price in force when the call ran.
    A call with no price has cost NULL: it adds nothing and is counted in `unpriced_calls`, so
    every figure here is a FLOOR while `unpriced_calls > 0` (the page says so, and names the
    models, so the operator knows which price to enter). Never 0 for "unknown".
  * An average per call divides by the PRICED calls only: unpriced calls would otherwise drag
    the average toward zero and make a feature look cheaper than it is.
  * Cost per audio minute divides by the minutes of recordings actually transcribed in the
    same period and workspace/origin/run (the group, feature, provider and model filters are
    left off the denominator, or filtering to "summary" would divide by nothing). Only the
    groups that are a function of how long a call is get one (`usage.PER_MINUTE_COST_GROUPS`);
    speech synthesis, the bot and knowledge-base work do not.
  * Per-recording statistics (median, 95th percentile) are over recordings that have at least
    one priced call in the group; a summary of several calls belongs to no recording and so
    has none.
"""
import csv
import io
from datetime import date, datetime
from decimal import Decimal

from ..db import pool
from . import usage, usage_report

# What the exports will never exceed in one file; the response says when it stopped there.
MAX_EXPORT_ROWS = 200_000
MAX_RUNS = 200

_FLOAT_KEYS = ("cost_usd", "billed_usd")


def _f(value) -> float | None:
    return float(value) if value is not None else None


def _ratio(num, den) -> float | None:
    return (float(num) / float(den)) if den else None


def _group_row(group: str, rows: list[dict], total_cost: float, minutes: float) -> dict:
    """One analyser group: its features' sums, plus every derived number."""
    cost = sum(float(r["cost_usd"]) for r in rows)
    billed = sum(float(r["billed_usd"]) for r in rows)
    calls = sum(int(r["calls"]) for r in rows)
    priced = sum(int(r["priced_calls"]) for r in rows)
    return {
        "group": group,
        "calls": calls, "failed": sum(int(r["failed"]) for r in rows),
        "priced_calls": priced, "unpriced_calls": calls - priced,
        "cost_usd": cost, "billed_usd": billed, "margin_usd": billed - cost,
        "share_pct": (cost / total_cost * 100) if total_cost else None,
        "avg_cost_per_call": _ratio(cost, priced),
        "total_tokens": sum(int(r["total_tokens"]) for r in rows),
        "recordings": None,                     # filled from the per-recording query
        "calls_per_recording": None,
        "cost_per_audio_minute": (_ratio(cost, minutes)
                                  if group in usage.PER_MINUTE_COST_GROUPS else None),
        "features": [_feature_row(r, total_cost, minutes, group) for r in rows],
    }


def _feature_row(r: dict, total_cost: float, minutes: float, group: str) -> dict:
    cost = float(r["cost_usd"])
    priced = int(r["priced_calls"])
    return {
        "feature": r["feature"], "calls": int(r["calls"]), "failed": int(r["failed"]),
        "priced_calls": priced, "unpriced_calls": int(r["calls"]) - priced,
        "cost_usd": cost, "billed_usd": float(r["billed_usd"]),
        "share_pct": (cost / total_cost * 100) if total_cost else None,
        "avg_cost_per_call": _ratio(cost, priced),
        "cost_per_audio_minute": (_ratio(cost, minutes)
                                  if group in usage.PER_MINUTE_COST_GROUPS else None),
    }


async def by_feature(f: usage.UsageFilter) -> dict:
    """The "Cost by feature" report: one row per analyser group (with its features inside),
    biggest cost first, with each one's share, cost per call, per recording and per audio minute."""
    where, args = usage.where_sql(f)
    grp, prov = usage.group_sql(), usage.provider_sql()
    # The minutes denominator leaves out every filter that picks a feature or a model.
    d_where, d_args = usage.where_sql(
        f, skip=("group", "feature", "capability", "provider", "model", "status"))

    async with pool().acquire() as conn:
        feats = await conn.fetch(f"""
            SELECT {grp} AS "group", u.feature,
                   COUNT(*)::bigint                                   AS calls,
                   COUNT(*) FILTER (WHERE NOT u.ok)::bigint           AS failed,
                   COUNT(*) FILTER (WHERE u.cost_usd IS NOT NULL)::bigint AS priced_calls,
                   COALESCE(SUM(u.cost_usd), 0)::numeric(20,6)        AS cost_usd,
                   COALESCE(SUM(u.billed_usd), 0)::numeric(20,6)      AS billed_usd,
                   COALESCE(SUM({usage.tokens_sql()}), 0)::bigint     AS total_tokens
              FROM {usage.PRICED} u WHERE {where}
             GROUP BY 1, 2""", *args)

        # Per recording, per analyser: the cost each recording caused in that analyser.
        per_rec = await conn.fetch(f"""
            WITH per AS (
                SELECT {grp} AS grp, u.job_id, SUM(u.cost_usd) AS c, COUNT(*) AS n
                  FROM {usage.PRICED} u WHERE {where} AND u.job_id IS NOT NULL
                 GROUP BY 1, 2)
            SELECT grp AS "group", COUNT(*)::bigint AS recordings, SUM(n)::bigint AS calls,
                   AVG(c)::float8 AS avg_cost,
                   percentile_cont(0.5)  WITHIN GROUP (ORDER BY c)::float8 AS median_cost,
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY c)::float8 AS p95_cost
              FROM per GROUP BY grp""", *args)

        # The whole analysis of one recording (the groups that are a function of its length).
        cost_groups = ", ".join(f"'{g}'" for g in usage.PER_MINUTE_COST_GROUPS)
        whole = await conn.fetchrow(f"""
            WITH per AS (
                SELECT u.job_id, SUM(u.cost_usd) AS c
                  FROM {usage.PRICED} u
                 WHERE {where} AND u.job_id IS NOT NULL AND {grp} IN ({cost_groups})
                 GROUP BY 1)
            SELECT COUNT(*) FILTER (WHERE c IS NOT NULL)::bigint AS recordings,
                   AVG(c)::float8 AS avg_cost,
                   percentile_cont(0.5)  WITHIN GROUP (ORDER BY c)::float8 AS median_cost,
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY c)::float8 AS p95_cost
              FROM per""", *args)

        denom = await conn.fetchrow(f"""
            SELECT COALESCE(SUM(u.audio_seconds), 0)::float8 AS seconds,
                   COUNT(DISTINCT u.job_id)::bigint           AS recordings
              FROM {usage.PRICED} u
             WHERE {d_where} AND {grp} = '{usage.PER_MINUTE_AUDIO_GROUP}' AND u.ok""", *d_args)

        # Which models still have no price, so the banner can say what to enter.
        unpriced = await conn.fetch(f"""
            SELECT {prov} AS provider, u.model, COUNT(*)::bigint AS calls
              FROM {usage.PRICED} u WHERE {where} AND u.cost_usd IS NULL
             GROUP BY 1, 2 ORDER BY calls DESC LIMIT 20""", *args)

    minutes = float(denom["seconds"]) / 60
    by_group: dict[str, list[dict]] = {}
    for r in feats:
        by_group.setdefault(r["group"], []).append(dict(r))
    total_cost = sum(float(r["cost_usd"]) for rs in by_group.values() for r in rs)
    total_billed = sum(float(r["billed_usd"]) for rs in by_group.values() for r in rs)
    total_calls = sum(int(r["calls"]) for rs in by_group.values() for r in rs)
    priced_calls = sum(int(r["priced_calls"]) for rs in by_group.values() for r in rs)

    groups = []
    for g, rows in by_group.items():
        rows.sort(key=lambda r: float(r["cost_usd"]), reverse=True)
        groups.append(_group_row(g, rows, total_cost, minutes))
    rec = {r["group"]: r for r in per_rec}
    for g in groups:
        stats = rec.get(g["group"])
        if stats:
            g["recordings"] = int(stats["recordings"])
            g["calls_per_recording"] = _ratio(stats["calls"], stats["recordings"])
            g["cost_per_recording"] = {"avg": stats["avg_cost"], "median": stats["median_cost"],
                                       "p95": stats["p95_cost"]}
    groups.sort(key=lambda g: (g["cost_usd"], g["calls"]), reverse=True)
    for rank, g in enumerate(groups, 1):
        g["rank"] = rank

    return {
        **usage.range_of(f),
        "totals": {
            "calls": total_calls, "priced_calls": priced_calls,
            "unpriced_calls": total_calls - priced_calls,
            "cost_usd": total_cost, "billed_usd": total_billed,
            "margin_usd": total_billed - total_cost,
            "audio_minutes": minutes, "recordings_transcribed": int(denom["recordings"]),
            "cost_per_audio_minute": _ratio(
                sum(g["cost_usd"] for g in groups if g["group"] in usage.PER_MINUTE_COST_GROUPS),
                minutes),
        },
        "per_recording": {
            "recordings": int(whole["recordings"] or 0), "avg": whole["avg_cost"],
            "median": whole["median_cost"], "p95": whole["p95_cost"]},
        "groups": groups,
        "unpriced_models": [usage.record(r) for r in unpriced],
    }


# --- runs -----------------------------------------------------------------------------------

RUN_SORTS = {"recent": "MAX(u.created_at)", "cost": "SUM(u.cost_usd)",
             "calls": "COUNT(*)", "recordings": "COUNT(DISTINCT u.job_id)"}


async def runs(f: usage.UsageFilter, *, sort: str | None = None) -> dict:
    """The bulk runs (workspace, API, the report's nightly intake and rescore) whose AI work is
    in the range, each with what it cost and what that is per recording, so one run or one
    intake day can be costed and then opened (`run_id` filter)."""
    page = usage.page_params(sort, "desc", MAX_RUNS, 0, RUN_SORTS, "recent")
    where, args = usage.where_sql(f)
    async with pool().acquire() as conn:
        rows = await conn.fetch(f"""
            SELECT u.run_id, r.name, r.origin AS run_origin, r.mode, r.intake_day,
                   r.backfill_day, r.status, r.created_at AS run_created_at, r.client_id,
                   c.name AS tenant_name,
                   (SELECT COUNT(*) FROM bulk_items i WHERE i.run_id = r.id)::bigint AS files,
                   COUNT(*)::bigint                                  AS calls,
                   COUNT(DISTINCT u.job_id)::bigint                  AS recordings,
                   COUNT(*) FILTER (WHERE u.cost_usd IS NULL)::bigint AS unpriced_calls,
                   COALESCE(SUM(u.cost_usd), 0)::numeric(20,6)       AS cost_usd,
                   COALESCE(SUM(u.billed_usd), 0)::numeric(20,6)     AS billed_usd,
                   COALESCE(SUM({usage.tokens_sql()}), 0)::bigint    AS total_tokens,
                   COALESCE(SUM(u.audio_seconds) FILTER (
                       WHERE {usage.group_sql()} = '{usage.PER_MINUTE_AUDIO_GROUP}' AND u.ok),
                       0)::float8                                    AS audio_seconds,
                   MAX(u.created_at)                                 AS last_call
              FROM {usage.PRICED} u
              JOIN bulk_runs r ON r.id = u.run_id AND r.client_id = u.client_id
              LEFT JOIN clients c ON c.id = r.client_id
             WHERE {where} AND u.run_id IS NOT NULL
             GROUP BY u.run_id, r.id, c.id
             ORDER BY {page['order_sql']}
             LIMIT {MAX_RUNS}""", *args)
    out = []
    for r in rows:
        d = usage.record(r)
        d["cost_per_recording"] = _ratio(d["cost_usd"], d["recordings"])
        d["cost_per_audio_minute"] = _ratio(d["cost_usd"], d["audio_seconds"] / 60) \
            if d["audio_seconds"] else None
        # The word the page shows: how the run was run.
        d["origin"] = ("report_intake" if d["run_origin"] == "intake"
                       else "report_rescore" if d["run_origin"] == "rescore"
                       else "bulk_economy" if d["mode"] == "economy" else "bulk_now")
        out.append(d)
    return {**usage.range_of(f), "sort": page["sort"], "rows": out,
            "truncated": len(out) >= MAX_RUNS}


# --- CSV ------------------------------------------------------------------------------------

def cell(value) -> str:
    """One CSV cell. A text that a spreadsheet would run as a formula (a file name or a user
    name is somebody else's text) is prefixed so it stays text."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (int, float)):
        return repr(value) if isinstance(value, float) else str(value)
    if isinstance(value, Decimal):
        return format(value, "f")
    text = str(value)
    if text[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def csv_line(values) -> str:
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\r\n").writerow([cell(v) for v in values])
    return buf.getvalue()


CALL_CSV_COLUMNS = (
    ("time", "created_at"), ("workspace", "tenant_name"), ("workspace_id", "client_id"),
    ("origin", "origin"), ("run_id", "run_id"), ("analyser", "group"), ("feature", "feature"),
    ("kind", "capability"), ("provider", "provider"), ("model", "model"),
    ("input_tokens", "input_tokens"), ("output_tokens", "output_tokens"),
    ("cache_read_tokens", "cache_read_tokens"), ("cache_creation_tokens", "cache_creation_tokens"),
    ("audio_seconds", "audio_seconds"), ("characters", "characters"),
    ("latency_ms", "latency_ms"), ("ok", "ok"), ("own_key", "byo"), ("user", "actor"),
    ("recording_id", "job_id"), ("recording", "filename"),
    ("conversation_id", "conversation_id"), ("summary_id", "summary_id"),
    ("cost_usd", "cost_usd"), ("markup_pct", "markup_pct"), ("billed_usd", "billed_usd"),
)


async def calls_csv(f: usage.UsageFilter):
    """The filtered call log as CSV text chunks, newest first, at most `MAX_EXPORT_ROWS` rows.
    The address (`client_ip`) is personal data and is deliberately NOT exported."""
    where, args = usage.where_sql(f)
    yield "\ufeff" + csv_line([name for name, _ in CALL_CSV_COLUMNS])
    async with pool().acquire() as conn:
        async with conn.transaction():
            async for rec in conn.cursor(f"""
                    SELECT {usage_report.call_columns()} {usage_report._CALL_FROM}
                     WHERE {where} ORDER BY u.created_at DESC, u.id
                     LIMIT {MAX_EXPORT_ROWS}""", *args, prefetch=500):
                row = dict(rec)
                yield csv_line([row.get(key) for _, key in CALL_CSV_COLUMNS])


FEATURE_CSV_HEADER = (
    "level", "analyser", "feature", "rank", "calls", "failed", "priced_calls", "unpriced_calls",
    "cost_usd", "share_pct", "avg_cost_per_call", "cost_per_audio_minute", "recordings",
    "calls_per_recording", "cost_per_recording_avg", "cost_per_recording_median",
    "cost_per_recording_p95", "billed_usd", "margin_usd", "total_tokens")


def features_csv(report: dict) -> str:
    """The cost-by-feature table as CSV: one row per analyser, then one per feature in it."""
    out = ["\ufeff" + csv_line(FEATURE_CSV_HEADER)]
    for g in report["groups"]:
        per = g.get("cost_per_recording") or {}
        out.append(csv_line([
            "analyser", g["group"], "", g["rank"], g["calls"], g["failed"], g["priced_calls"],
            g["unpriced_calls"], g["cost_usd"], g["share_pct"], g["avg_cost_per_call"],
            g["cost_per_audio_minute"], g["recordings"], g["calls_per_recording"],
            per.get("avg"), per.get("median"), per.get("p95"), g["billed_usd"],
            g["margin_usd"], g["total_tokens"]]))
        for r in g["features"]:
            out.append(csv_line([
                "feature", g["group"], r["feature"], "", r["calls"], r["failed"],
                r["priced_calls"], r["unpriced_calls"], r["cost_usd"], r["share_pct"],
                r["avg_cost_per_call"], r["cost_per_audio_minute"], "", "", "", "", "",
                r["billed_usd"], "", ""]))
    return "".join(out)
