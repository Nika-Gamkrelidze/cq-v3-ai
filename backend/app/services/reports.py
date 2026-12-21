"""The embedded call report's numbers (docs/REPORTS.md §4; routers/reports.py).

Two sets of calls, both scoped by `client_id` in every query:

* **calls** — the tenant's metadata (`call_meta`): every call it told us about, analysed or not.
  This is the "of N calls" denominator.
* **analysed** — this workspace's recordings with an analysis result (score, tone, fact-check, a
  summary of that one call, or a filled CRM form), each joined to its metadata when it has some. A
  recording analysed by hand in the workbench is included too; it has no operator ("—").

A call's date is its own start time (`call_started_at`, else the upload time) in Tbilisi time. A
"weak call" scores below the line the tenant's link set. "Rude" counts calls whose agent tone was
impolite, rude or aggressive (services/semantic.py TONES). Nothing here writes.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from ..db import pool
from . import crm_extract, crm_store

TZ_NAME = "Asia/Tbilisi"
TZ = ZoneInfo(TZ_NAME)
DEFAULT_DAYS = 30
MAX_RANGE_DAYS = 366
PAGE_SIZE = 50
MAX_GROUPS = 500
RUDE = ["impolite", "rude", "aggressive"]
FIELD_MAX_VALUES = 50
FIELD_MAX_LEN = 100
MAX_FIELD_KEYS = 40
OPTIONS_DAYS = 90
SORTS = {
    "new": "at DESC, id",
    "old": "at ASC, id",
    "score_asc": "score ASC NULLS LAST, at DESC, id",
    "score_desc": "score DESC NULLS LAST, at DESC, id",
}
_KEY_RE = re.compile(r"[^\x00-\x1f]{1,100}")


class ReportError(ValueError):
    """A bad filter; the message names it."""


@dataclass
class Filters:
    start: date
    end: date                       # inclusive
    weak_below: float = 70.0
    operator: str | None = None     # "" = calls with no operator
    queue: str | None = None
    direction: str | None = None
    field: str | None = None
    value: str | None = None
    weak_only: bool = False

    def bounds(self) -> tuple[datetime, datetime]:
        return (datetime.combine(self.start, time.min, TZ),
                datetime.combine(self.end + timedelta(days=1), time.min, TZ))

    def previous(self) -> "Filters":
        days = (self.end - self.start).days + 1
        return Filters(**{**self.__dict__, "start": self.start - timedelta(days=days),
                          "end": self.start - timedelta(days=1)})


def _day(value: str | None, name: str) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ReportError(f"{name} must be a date such as 2026-12-07") from None


def _text(value: str | None, name: str) -> str | None:
    if value is None:
        return None
    if len(value) > 200:
        raise ReportError(f"{name} is too long")
    return value


def parse_filters(params, weak_below: float) -> Filters:
    """Query parameters → Filters. Default: the last 30 days, today included (Tbilisi)."""
    today = datetime.now(TZ).date()
    end = _day(params.get("to"), "to") or today
    start = _day(params.get("from"), "from") or end - timedelta(days=DEFAULT_DAYS - 1)
    if start > end:
        raise ReportError("from must not be after to")
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        raise ReportError(f"a report covers at most {MAX_RANGE_DAYS} days")
    direction = params.get("direction") or None
    if direction not in (None, "in", "out", "-"):
        raise ReportError("direction must be in or out")
    field = _text(params.get("field") or None, "field")
    if field is not None and not _KEY_RE.fullmatch(field):
        raise ReportError("field is not a field name")
    return Filters(start=start, end=end, weak_below=float(weak_below),
                   operator=_text(params.get("operator"), "operator"),
                   queue=_text(params.get("queue"), "queue"),
                   direction=direction, field=field,
                   value=_text(params.get("value"), "value") if field else None,
                   weak_only=str(params.get("weak") or "").lower() in ("1", "true", "yes"))


class _Q:
    """Positional parameters for one statement."""

    def __init__(self) -> None:
        self.args: list = []

    def p(self, value) -> str:
        self.args.append(value)
        return f"${len(self.args)}"


_ANALYSED = """
a AS (
    SELECT j.id, COALESCE(m.call_started_at, j.created_at) AS at, m.external_ref,
           m.operator_id, COALESCE(NULLIF(m.operator_name, ''), m.operator_id) AS operator_name,
           m.queue, COALESCE(NULLIF(m.queue_name, ''), m.queue) AS queue_name, m.direction,
           COALESCE(m.fields, '{{}}'::jsonb) AS fields,
           COALESCE(m.duration_s, round(j.duration_s)::int) AS duration_s,
           CASE WHEN jsonb_typeof(j.scoring -> 'weighted_total') = 'number'
                THEN (j.scoring ->> 'weighted_total')::numeric END AS score,
           CASE WHEN jsonb_typeof(j.kb_check -> 'accuracy_score') = 'number'
                THEN (j.kb_check ->> 'accuracy_score')::numeric END AS accuracy,
           sp.agent_tone, sp.agent_politeness, sp.customer_tone,
           j.scoring, j.audio_path IS NOT NULL AS has_audio
      FROM audio_jobs j
      LEFT JOIN call_meta m ON m.client_id = j.client_id AND m.job_id = j.id
      LEFT JOIN LATERAL (
          SELECT max(s -> 'text' ->> 'overall') FILTER (WHERE s ->> 'role' = 'agent') AS agent_tone,
                 max(CASE WHEN s ->> 'role' = 'agent'
                               AND jsonb_typeof(s -> 'text' -> 'politeness') = 'number'
                          THEN (s -> 'text' ->> 'politeness')::numeric END) AS agent_politeness,
                 max(s -> 'text' ->> 'overall') FILTER (WHERE s ->> 'role' = 'customer') AS customer_tone
            FROM jsonb_array_elements(CASE WHEN jsonb_typeof(j.semantic -> 'speakers') = 'array'
                                           THEN j.semantic -> 'speakers' ELSE '[]'::jsonb END) s
      ) sp ON true
     WHERE j.client_id = {c}::uuid
       AND (j.scoring IS NOT NULL OR j.semantic IS NOT NULL OR j.kb_check IS NOT NULL
            OR j.id IN (SELECT cr.job_id FROM crm_results cr
                         WHERE cr.client_id = {c}::uuid AND cr.job_id IS NOT NULL)
            OR j.id IN (SELECT cs.job_ids[1] FROM call_summaries cs
                         WHERE cs.client_id = {c}::uuid AND cardinality(cs.job_ids) = 1))
       AND COALESCE(m.call_started_at, j.created_at) >= {s}
       AND COALESCE(m.call_started_at, j.created_at) < {e}
)"""

_CALLS = """
m AS (
    SELECT cm.*, COALESCE(cm.call_started_at, cm.created_at) AS at
      FROM call_meta cm
     WHERE cm.client_id = {c}::uuid
       AND COALESCE(cm.call_started_at, cm.created_at) >= {s}
       AND COALESCE(cm.call_started_at, cm.created_at) < {e}
)"""


def _where(q: _Q, f: Filters, t: str, *, scored: bool) -> str:
    """The filters on alias `t` (a = analysed, m = calls). The weak filter applies only to
    analysed calls."""
    parts = ["true"]
    for col, value in (("operator_id", f.operator), ("queue", f.queue)):
        if value is not None:
            parts.append(f"{t}.{col} IS NULL" if value == "" else f"{t}.{col} = {q.p(value)}")
    if f.direction == "-":
        parts.append(f"{t}.direction IS NULL")
    elif f.direction:
        parts.append(f"{t}.direction = {q.p(f.direction)}")
    if f.field:
        k = q.p(f.field)
        if f.value in (None, ""):
            parts.append(f"NOT ({t}.fields ? {k})")
        else:
            parts.append(f"{t}.fields ->> {k} = {q.p(f.value)}")
    if scored and f.weak_only:
        parts.append(f"{t}.score < {q.p(f.weak_below)}")
    return " AND ".join(parts)


def _ctes(q: _Q, client_id: str, f: Filters, *, calls: bool) -> str:
    s, e = f.bounds()
    c, ps, pe = q.p(client_id), q.p(s), q.p(e)
    parts = [_ANALYSED.format(c=c, s=ps, e=pe),
             f"af AS (SELECT * FROM a WHERE {_where(q, f, 'a', scored=True)})"]
    if calls:
        parts += [_CALLS.format(c=c, s=ps, e=pe),
                  f"mf AS (SELECT * FROM m WHERE {_where(q, f, 'm', scored=False)})"]
    return "WITH " + ",\n".join(parts)


def _num(value, digits: int = 1):
    return None if value is None else round(float(value), digits)


# ---- the overview ----------------------------------------------------------------------------------
async def _totals(conn, client_id: str, f: Filters) -> dict:
    q = _Q()
    ctes = _ctes(q, client_id, f, calls=True)
    weak = q.p(f.weak_below)
    rude = q.p(RUDE)
    row = await conn.fetchrow(f"""{ctes}
        SELECT (SELECT count(*) FROM mf) AS calls,
               (SELECT count(*) FROM mf WHERE job_id IS NOT NULL) AS calls_analysed,
               count(*) AS analysed,
               count(score) AS scored,
               avg(score) AS avg_score,
               count(*) FILTER (WHERE score < {weak}) AS weak,
               count(*) FILTER (WHERE agent_tone = ANY({rude}::text[])) AS rude,
               avg(agent_politeness) AS politeness,
               avg(accuracy) AS accuracy, count(accuracy) AS fact_checked,
               avg(duration_s) AS avg_duration_s
          FROM af""", *q.args)
    return dict(row)


async def summary(client_id: str, f: Filters) -> dict:
    async with pool().acquire() as conn:
        now = await _totals(conn, client_id, f)
        before = await _totals(conn, client_id, f.previous())
        q = _Q()
        ctes = _ctes(q, client_id, f, calls=False)
        tones = await conn.fetch(f"""{ctes}
            SELECT 'agent' AS who, agent_tone AS tone, count(*) AS n FROM af
             WHERE agent_tone IS NOT NULL GROUP BY 2
            UNION ALL
            SELECT 'customer', customer_tone, count(*) FROM af
             WHERE customer_tone IS NOT NULL GROUP BY 2""", *q.args)
    out = {k: (int(v) if k in ("calls", "calls_analysed", "analysed", "scored", "weak", "rude",
                               "fact_checked") else _num(v)) for k, v in now.items()}
    out["previous"] = {"analysed": int(before["analysed"]), "avg_score": _num(before["avg_score"]),
                       "weak": int(before["weak"]), "calls": int(before["calls"])}
    out["agent_tone"] = {r["tone"]: int(r["n"]) for r in tones if r["who"] == "agent"}
    out["customer_tone"] = {r["tone"]: int(r["n"]) for r in tones if r["who"] == "customer"}
    out["range"] = {"from": f.start.isoformat(), "to": f.end.isoformat()}
    out["weak_below"] = f.weak_below
    return out


# ---- grouped tables (operators, queues, direction, day, any field) ----------------------------------
def _group_exprs(q: _Q, by: str) -> tuple[str, str, str, str]:
    """(key on af, label on af, key on mf, label on mf)."""
    if by == "operator":
        return ("operator_id", "max(operator_name)", "operator_id",
                "max(COALESCE(NULLIF(operator_name, ''), operator_id))")
    if by == "queue":
        return ("queue", "max(queue_name)", "queue", "max(COALESCE(NULLIF(queue_name, ''), queue))")
    if by == "direction":
        return ("direction", "max(direction)", "direction", "max(direction)")
    if by == "day":
        day = f"to_char((at AT TIME ZONE '{TZ_NAME}')::date, 'YYYY-MM-DD')"
        return (day, f"max({day})", day, f"max({day})")
    if by.startswith("field:"):
        key = by[len("field:"):]
        if not _KEY_RE.fullmatch(key):
            raise ReportError("not a field name")
        k = q.p(key)
        return (f"fields ->> {k}", f"max(fields ->> {k})", f"fields ->> {k}", f"max(fields ->> {k})")
    raise ReportError("by must be operator, queue, direction, day or field:<name>")


async def _group_rows(conn, client_id: str, f: Filters, by: str) -> list[dict]:
    q = _Q()
    ctes = _ctes(q, client_id, f, calls=True)
    ka, la, km, lm = _group_exprs(q, by)
    weak, rude = q.p(f.weak_below), q.p(RUDE)
    rows = await conn.fetch(f"""{ctes},
        g AS (SELECT {ka} AS k, {la} AS label, count(*) AS analysed, avg(score) AS avg_score,
                     count(score) AS scored,
                     count(*) FILTER (WHERE score < {weak}) AS weak,
                     count(*) FILTER (WHERE agent_tone = ANY({rude}::text[])) AS rude,
                     avg(agent_politeness) AS politeness, avg(accuracy) AS accuracy,
                     avg(duration_s) AS avg_duration_s
                FROM af GROUP BY 1),
        u AS (SELECT {km} AS k, {lm} AS label, count(*) AS calls FROM mf GROUP BY 1)
        SELECT COALESCE(g.k, u.k) AS k, COALESCE(g.label, u.label) AS label,
               COALESCE(u.calls, 0) AS calls, COALESCE(g.analysed, 0) AS analysed,
               COALESCE(g.scored, 0) AS scored, g.avg_score, COALESCE(g.weak, 0) AS weak,
               COALESCE(g.rude, 0) AS rude, g.politeness, g.accuracy, g.avg_duration_s
          -- A FULL JOIN needs a plain equality: chr(1) stands for "no value" on both sides.
          FROM g FULL OUTER JOIN u ON COALESCE(g.k, chr(1)) = COALESCE(u.k, chr(1))
         ORDER BY {"1" if by == "day" else "analysed DESC, calls DESC, 2"}
         LIMIT {MAX_GROUPS}""", *q.args)
    return [dict(r) for r in rows]


async def _dimensions(conn, client_id: str, f: Filters, by: str) -> list[dict]:
    q = _Q()
    ctes = _ctes(q, client_id, f, calls=False)
    ka, _, _, _ = _group_exprs(q, by)
    return [dict(r) for r in await conn.fetch(f"""{ctes}
        SELECT {ka.replace('at AT', 'af.at AT') if by == 'day' else ka} AS k,
               d ->> 'key' AS dim, max(d ->> 'name') AS name,
               avg((d ->> 'score')::numeric) AS avg, count(*) AS n
          FROM af, jsonb_array_elements(CASE WHEN jsonb_typeof(af.scoring -> 'dimensions') = 'array'
                                             THEN af.scoring -> 'dimensions'
                                             ELSE '[]'::jsonb END) d
         WHERE jsonb_typeof(d -> 'score') = 'number'
         GROUP BY 1, 2""", *q.args)]


async def groups(client_id: str, f: Filters, by: str) -> dict:
    async with pool().acquire() as conn:
        rows = await _group_rows(conn, client_id, f, by)
        before = {r["k"]: r for r in await _group_rows(conn, client_id, f.previous(), by)}
        dims = await _dimensions(conn, client_id, f, by)
    # The dimensions in the order the most calls were scored on them.
    seen: dict[str, dict] = {}
    for d in dims:
        entry = seen.setdefault(d["dim"], {"key": d["dim"], "name": d["name"], "n": 0})
        entry["n"] += int(d["n"])
        entry["name"] = entry["name"] or d["name"]
    columns = sorted(seen.values(), key=lambda x: -x["n"])
    by_key: dict = {}
    for d in dims:
        by_key.setdefault(d["k"], {})[d["dim"]] = _num(d["avg"])
    out = []
    for r in rows:
        prev = before.get(r["k"])
        out.append({
            "key": r["k"], "label": r["label"] or r["k"],
            "calls": int(r["calls"]), "analysed": int(r["analysed"]), "scored": int(r["scored"]),
            "avg_score": _num(r["avg_score"]), "weak": int(r["weak"]), "rude": int(r["rude"]),
            "politeness": _num(r["politeness"]), "accuracy": _num(r["accuracy"]),
            "avg_duration_s": _num(r["avg_duration_s"], 0),
            "prev_avg_score": _num(prev["avg_score"]) if prev else None,
            "dimensions": by_key.get(r["k"], {}),
        })
    return {"by": by, "rows": out,
            "dimensions": [{"key": c["key"], "name": c["name"]} for c in columns],
            "range": {"from": f.start.isoformat(), "to": f.end.isoformat()},
            "weak_below": f.weak_below}


# ---- the calls list and one call -----------------------------------------------------------------------
SCOPES = ("analysed", "all")
# Every call the tenant told us about (scope=all): the reference breaks ties, a call that was not
# analysed has no recording id.
SORTS_ALL = {k: v.replace(", id", ", external_ref") for k, v in SORTS.items()}
_IN_PROGRESS = ("receiving", "queued", "transcribing", "checking")


def _call_status(row) -> str:
    """Where a call stands: analysed · in_progress · failed · over_limit (CQ's daily maximum) ·
    waiting_audio (picked, audio not here yet) · not_picked."""
    if row["id"] is not None:
        return "analysed"
    item = row["item_status"]
    if item in _IN_PROGRESS:
        return "in_progress"
    if item in ("error", "done"):
        return "failed"
    if item == "over_limit":
        return "over_limit"
    return "waiting_audio" if row["picked"] else "not_picked"


async def _all_calls(client_id: str, f: Filters, *, sort: str, page: int) -> dict:
    q = _Q()
    ctes = _ctes(q, client_id, f, calls=True)
    weak = q.p(f.weak_below)
    only_weak = f"WHERE score < {weak}" if f.weak_only else ""
    async with pool().acquire() as conn:
        rows = await conn.fetch(f"""{ctes},
            x AS (
                SELECT mf.external_ref, mf.at, mf.operator_id,
                       COALESCE(NULLIF(mf.operator_name, ''), mf.operator_id) AS operator_name,
                       mf.queue, COALESCE(NULLIF(mf.queue_name, ''), mf.queue) AS queue_name,
                       mf.direction, mf.duration_s, mf.picked,
                       a.id, a.score, a.accuracy, a.agent_tone, a.customer_tone,
                       a.agent_politeness, COALESCE(a.has_audio, false) AS has_audio,
                       it.status AS item_status
                  FROM mf
                  LEFT JOIN a ON a.id = mf.job_id
                  LEFT JOIN LATERAL (
                      SELECT b.status FROM bulk_items b
                        JOIN bulk_runs r ON r.id = b.run_id AND r.origin = 'intake'
                       WHERE b.client_id = mf.client_id AND b.external_ref = mf.external_ref
                       ORDER BY b.created_at DESC LIMIT 1) it ON true)
            SELECT *, score < {weak} AS weak, count(*) OVER () AS total
              FROM x {only_weak} ORDER BY {SORTS_ALL[sort]}
             LIMIT {PAGE_SIZE} OFFSET {(page - 1) * PAGE_SIZE}""", *q.args)
    total = int(rows[0]["total"]) if rows else 0
    return {"page": page, "page_size": PAGE_SIZE, "total": total, "scope": "all", "rows": [{
        "id": str(r["id"]) if r["id"] else None, "at": r["at"].astimezone(TZ).isoformat(),
        "external_ref": r["external_ref"], "operator_id": r["operator_id"],
        "operator_name": r["operator_name"], "queue": r["queue"], "queue_name": r["queue_name"],
        "direction": r["direction"], "duration_s": r["duration_s"], "score": _num(r["score"]),
        "weak": bool(r["weak"]), "accuracy": _num(r["accuracy"]), "agent_tone": r["agent_tone"],
        "customer_tone": r["customer_tone"], "politeness": _num(r["agent_politeness"]),
        "has_audio": bool(r["has_audio"]), "status": _call_status(r),
    } for r in rows]}


async def calls(client_id: str, f: Filters, *, sort: str = "new", page: int = 1,
                scope: str = "analysed") -> dict:
    if sort not in SORTS:
        raise ReportError("sort must be new, old, score_asc or score_desc")
    if scope not in SCOPES:
        raise ReportError("scope must be analysed or all")
    page = max(1, min(int(page), 10_000))
    if scope == "all":
        return await _all_calls(client_id, f, sort=sort, page=page)
    q = _Q()
    ctes = _ctes(q, client_id, f, calls=False)
    weak = q.p(f.weak_below)
    async with pool().acquire() as conn:
        rows = await conn.fetch(f"""{ctes}
            SELECT id, at, external_ref, operator_id, operator_name, queue, queue_name, direction,
                   duration_s, score, score < {weak} AS weak, accuracy, agent_tone, customer_tone,
                   agent_politeness, has_audio, count(*) OVER () AS total
              FROM af ORDER BY {SORTS[sort]}
             LIMIT {PAGE_SIZE} OFFSET {(page - 1) * PAGE_SIZE}""", *q.args)
    total = int(rows[0]["total"]) if rows else 0
    return {"page": page, "page_size": PAGE_SIZE, "total": total, "scope": "analysed", "rows": [{
        "id": str(r["id"]), "at": r["at"].astimezone(TZ).isoformat(),
        "external_ref": r["external_ref"], "operator_id": r["operator_id"],
        "operator_name": r["operator_name"], "queue": r["queue"], "queue_name": r["queue_name"],
        "direction": r["direction"], "duration_s": r["duration_s"], "score": _num(r["score"]),
        "weak": bool(r["weak"]), "accuracy": _num(r["accuracy"]), "agent_tone": r["agent_tone"],
        "customer_tone": r["customer_tone"], "politeness": _num(r["agent_politeness"]),
        "has_audio": bool(r["has_audio"]), "status": "analysed",
    } for r in rows]}


def _json(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def _scorecard(scoring) -> dict | None:
    s = _json(scoring)
    if not isinstance(s, dict):
        return None
    dims = []
    for d in s.get("dimensions") or []:
        if not isinstance(d, dict):
            continue
        dims.append({k: d.get(k) for k in ("key", "name", "score", "weight", "rationale",
                                           "evidence", "source", "why")})
    return {"weighted_total": s.get("weighted_total"), "scored_weight": s.get("scored_weight"),
            "unscored": s.get("unscored") or [], "dimensions": dims}


def _tone(semantic) -> dict | None:
    s = _json(semantic)
    if not isinstance(s, dict):
        return None
    speakers = []
    for sp in s.get("speakers") or []:
        if not isinstance(sp, dict):
            continue
        text = sp.get("text") if isinstance(sp.get("text"), dict) else {}
        speakers.append({"speaker": sp.get("speaker"), "role": sp.get("role"),
                         "overall": text.get("overall"), "politeness": text.get("politeness"),
                         "flags": text.get("flags") or [], "rationale": text.get("rationale")})
    return {"summary": s.get("summary"), "speakers": speakers}


def _factcheck(kb_check) -> dict | None:
    k = _json(kb_check)
    if not isinstance(k, dict):
        return None
    claims = [c for c in (k.get("claims") or []) if isinstance(c, dict)]
    counts: dict[str, int] = {}
    for c in claims:
        verdict = str(c.get("verdict") or "").upper()
        counts[verdict] = counts.get(verdict, 0) + 1
    return {"accuracy_score": k.get("accuracy_score"), "counts": counts,
            "claims": [{k2: c.get(k2) for k2 in ("claim", "verdict", "rationale")}
                       for c in claims[:50]]}


def _texts(value) -> list[str]:
    return [str(v) for v in value if str(v or "").strip()] if isinstance(value, list) else []


def _summary(summary) -> dict | None:
    s = _json(summary)
    if not isinstance(s, dict):
        return None
    out = {"text": str(s.get("short_summary") or "").strip(),
           "key_points": _texts(s.get("key_points")), "action_items": _texts(s.get("action_items"))}
    return out if any(out.values()) else None


def _crm_form(row: dict) -> dict | None:
    """One filled CRM form as the call page shows it: the reviewer's value where there is one
    (`crm_results.final`), else the model's. Fields whose condition does not hold for this call
    are left out. A yes/no value is a boolean for the page to word; everything else is text."""
    result = row.get("result")
    if not isinstance(result, dict):
        return None
    final = row.get("final") if isinstance(row.get("final"), dict) else {}
    fields = []
    for item in result.get("fields") or []:
        if not isinstance(item, dict) or not item.get("key") or item.get("status") == "not_applicable":
            continue
        value = final.get(item["key"], item.get("value"))
        edited = item["key"] in final and value != item.get("value")
        empty = value in (None, "", [])
        if item.get("type") == "boolean" and not empty:
            shown = bool(value)
        else:
            shown = None if empty else crm_extract.display(crm_extract._field_of(item), value)
        quotes = [e.get("quote") for e in item.get("evidence") or [] if isinstance(e, dict)]
        fields.append({
            "key": item["key"], "label": item.get("label") or item["key"], "value": shown,
            "external": item.get("source") == "external",
            "missing": bool(item.get("required")) and empty and item.get("source") != "external",
            "edited": edited, "quote": next((q for q in quotes if q), None) if not edited else None})
    return {"form": row.get("form_name") or result.get("form_name"), "status": row["status"],
            "filled_at": row["created_at"], "reviewed_at": row["reviewed_at"], "fields": fields}


def _failed_checks(items) -> list[dict]:
    """The checks of this call that ended in an error and were not put right by a later run, with
    the reason: a missing card on the call page must say why."""
    last: dict[str, dict] = {}
    for item in items:                                   # oldest first
        for name, state in (_json(item["checks"]) or {}).items():
            if isinstance(state, dict):
                last[name] = state
    return [{"check": name, "error": state.get("error") or ""}
            for name, state in last.items() if state.get("status") == "error"]


async def call(client_id: str, job_id: str, weak_below: float) -> dict | None:
    async with pool().acquire() as conn:
        r = await conn.fetchrow(
            """
            SELECT j.id, j.filename, j.language, j.duration_s, j.transcript, j.segments,
                   j.scoring, j.semantic, j.kb_check, j.created_at,
                   j.audio_path IS NOT NULL AS has_audio,
                   m.external_ref, m.operator_id, m.operator_name, m.queue, m.queue_name,
                   m.direction, m.call_started_at, m.duration_s AS meta_duration_s, m.fields
              FROM audio_jobs j
              LEFT JOIN call_meta m ON m.client_id = j.client_id AND m.job_id = j.id
             WHERE j.id = $1::uuid AND j.client_id = $2::uuid
            """, job_id, client_id)
        if r is None:
            return None
        summary = await conn.fetchval(
            "SELECT summary FROM call_summaries WHERE client_id = $1::uuid "
            "AND job_ids = ARRAY[$2::uuid] ORDER BY created_at DESC LIMIT 1", client_id, job_id)
        items = await conn.fetch(
            "SELECT checks FROM bulk_items WHERE client_id = $1::uuid AND job_id = $2::uuid "
            "ORDER BY created_at", client_id, job_id)
    forms = [_crm_form(f) for f in await crm_store.latest_results(client_id, job_id)]
    segments = []
    for seg in _json(r["segments"]) or []:
        if isinstance(seg, dict):
            segments.append({k: seg.get(k) for k in ("speaker", "start", "end", "text")})
    card = _scorecard(r["scoring"])
    score = card.get("weighted_total") if card else None
    at = r["call_started_at"] or r["created_at"]
    return {
        "id": str(r["id"]), "at": at.astimezone(TZ).isoformat(), "language": r["language"],
        "duration_s": r["meta_duration_s"] if r["meta_duration_s"] is not None else r["duration_s"],
        "meta": {"external_ref": r["external_ref"], "operator_id": r["operator_id"],
                 "operator_name": r["operator_name"], "queue": r["queue"],
                 "queue_name": r["queue_name"], "direction": r["direction"],
                 "fields": _json(r["fields"]) or {}},
        "score": score, "weak": isinstance(score, (int, float)) and score < weak_below,
        "scorecard": card, "tone": _tone(r["semantic"]), "factcheck": _factcheck(r["kb_check"]),
        "summary": _summary(summary), "crm": [f for f in forms if f],
        "failed_checks": _failed_checks(items),
        "transcript": r["transcript"] or "", "segments": segments, "has_audio": r["has_audio"],
    }


async def audio_row(client_id: str, job_id: str):
    async with pool().acquire() as conn:
        return await conn.fetchrow(
            "SELECT id, filename, content_type, audio_path FROM audio_jobs "
            "WHERE id = $1::uuid AND client_id = $2::uuid", job_id, client_id)


# ---- what the filters can offer --------------------------------------------------------------------------
async def options(client_id: str) -> dict:
    """Operators, queues and the fields that can group or filter (short values, at most 50 different
    ones), from the last OPTIONS_DAYS days of metadata."""
    since = datetime.now(TZ) - timedelta(days=OPTIONS_DAYS)
    async with pool().acquire() as conn:
        ops = await conn.fetch(
            """SELECT operator_id AS id,
                      max(COALESCE(NULLIF(operator_name, ''), operator_id)) AS name, count(*) AS n
                 FROM call_meta WHERE client_id = $1::uuid AND operator_id IS NOT NULL
                  AND COALESCE(call_started_at, created_at) >= $2
                GROUP BY 1 ORDER BY 2 LIMIT 1000""", client_id, since)
        queues = await conn.fetch(
            """SELECT queue AS id, max(COALESCE(NULLIF(queue_name, ''), queue)) AS name,
                      count(*) AS n
                 FROM call_meta WHERE client_id = $1::uuid AND queue IS NOT NULL
                  AND COALESCE(call_started_at, created_at) >= $2
                GROUP BY 1 ORDER BY 2 LIMIT 500""", client_id, since)
        keys = await conn.fetch(
            """SELECT e.key, count(*) AS n
                 FROM call_meta m, jsonb_each(m.fields) e
                WHERE m.client_id = $1::uuid AND COALESCE(m.call_started_at, m.created_at) >= $2
                  AND jsonb_typeof(e.value) IN ('string', 'number', 'boolean')
                GROUP BY 1
               HAVING count(DISTINCT e.value) <= $3
                  AND max(length(e.value #>> '{}')) <= $4
                ORDER BY 2 DESC, 1 LIMIT $5""",
            client_id, since, FIELD_MAX_VALUES, FIELD_MAX_LEN, MAX_FIELD_KEYS)
        names = [k["key"] for k in keys]
        values = await conn.fetch(
            """SELECT e.key, e.value #>> '{}' AS v, count(*) AS n
                 FROM call_meta m, jsonb_each(m.fields) e
                WHERE m.client_id = $1::uuid AND COALESCE(m.call_started_at, m.created_at) >= $2
                  AND e.key = ANY($3::text[])
                GROUP BY 1, 2 ORDER BY 1, 3 DESC""", client_id, since, names) if names else []
    by_key: dict[str, list] = {}
    for v in values:
        by_key.setdefault(v["key"], []).append({"value": v["v"], "n": int(v["n"])})
    return {"operators": [{"id": r["id"], "name": r["name"], "n": int(r["n"])} for r in ops],
            "queues": [{"id": r["id"], "name": r["name"], "n": int(r["n"])} for r in queues],
            "fields": [{"key": k, "values": by_key.get(k, [])} for k in names]}
