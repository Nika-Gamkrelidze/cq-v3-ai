"""Call metadata from a tenant's own system (docs/REPORTS.md §1-2; table `call_meta`).

What the tenant knows about a call — operator, queue, direction, start time, duration, and any
other field (CRM included) — stored EXACTLY as sent (decided 2026-12-07: no masking; the tenant
decides what it sends). One row per (workspace, the tenant's call id = `external_ref`).

Update rules: a standard field that is SENT (even as null) replaces the stored value; one that is
not sent keeps it. `fields` is merged key by key, and a key sent as null is deleted. So metadata can
arrive before or after the audio, be corrected later, and a whole day can be re-sent safely.

Linking: a row points at the newest analysed recording of the same call — a bulk file with the
same `external_ref` (bulk_items) or a partner analysis with that `external_ref` (audio_jobs) —
whichever arrives first and whatever the order.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from ..db import pool

STANDARD = ("operator_id", "operator_name", "queue", "queue_name", "direction",
            "call_started_at", "duration_s")
# Not metadata about the call but about its analysis: the tenant's system picked this call and
# will send its audio (docs/REPORTS.md §1). Stored in its own column, never in `fields`.
PICKED = "picked"
MAX_CALLS = 1000
MAX_REF = 200
MAX_ID = 100
MAX_NAME = 200
MAX_FIELDS_BYTES = 32_768
MAX_DURATION_S = 86_400
# A start time without a zone is a Georgian contact centre's local time.
LOCAL_TZ = ZoneInfo("Asia/Tbilisi")
_DIRECTIONS = {"in": "in", "inbound": "in", "incoming": "in",
               "out": "out", "outbound": "out", "outgoing": "out"}


class MetaError(ValueError):
    """One call's metadata cannot be stored; the message names the field."""


def _scalar_text(value, field: str, limit: int) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise MetaError(f"{field} must be text or a number")
    if isinstance(value, float):
        if not math.isfinite(value):
            raise MetaError(f"{field} must be a finite number")
        value = int(value) if value.is_integer() else value
    text = str(value).strip()
    if len(text) > limit:
        raise MetaError(f"{field} is longer than {limit} characters")
    return text or None


def _started(value) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise MetaError("call_started_at must be an ISO 8601 time")
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            raise MetaError("call_started_at is not a valid time") from None
    if not isinstance(value, str):
        raise MetaError("call_started_at must be an ISO 8601 time")
    text = value.strip()
    try:
        when = datetime.fromisoformat(text.replace(" ", "T", 1) if "T" not in text else text)
    except ValueError:
        raise MetaError("call_started_at must be an ISO 8601 time, e.g. "
                        "2026-12-07T10:15:00+04:00") from None
    return when if when.tzinfo else when.replace(tzinfo=LOCAL_TZ)


def _duration(value) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise MetaError("duration_s must be a number of seconds")
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        raise MetaError("duration_s must be a number of seconds") from None
    if not math.isfinite(seconds) or seconds < 0 or seconds > MAX_DURATION_S:
        raise MetaError(f"duration_s must be between 0 and {MAX_DURATION_S}")
    return int(round(seconds))


def normalize(record, *, external_ref: str | None = None) -> dict:
    """One call's metadata → `{external_ref, values, present, fields, deleted}`. Raises MetaError.

    `present` lists the standard fields that were sent (they replace the stored value even when
    null); `fields` are the other keys to set and `deleted` the ones sent as null."""
    if not isinstance(record, dict):
        raise MetaError("each call must be an object")
    ref = external_ref if external_ref is not None else record.get("external_ref")
    ref = _scalar_text(ref, "external_ref", MAX_REF) if ref is not None else None
    if not ref:
        raise MetaError("external_ref is required")
    values: dict = {}
    present: list[str] = []
    for key in STANDARD:
        if key not in record:
            continue
        raw = record[key]
        if key in ("operator_id", "queue"):
            value = _scalar_text(raw, key, MAX_ID)
        elif key in ("operator_name", "queue_name"):
            value = _scalar_text(raw, key, MAX_NAME)
        elif key == "direction":
            value = None
            if raw is not None and str(raw).strip() != "":
                value = _DIRECTIONS.get(str(raw).strip().lower())
                if value is None:
                    raise MetaError("direction must be in or out")
        elif key == "call_started_at":
            value = _started(raw)
        else:
            value = _duration(raw)
        values[key] = value
        present.append(key)
    if PICKED in record:
        raw = record[PICKED]
        if raw is None:
            values[PICKED] = False
        elif isinstance(raw, bool):
            values[PICKED] = raw
        elif isinstance(raw, (int, str)) and str(raw).strip().lower() in ("0", "1", "true", "false"):
            values[PICKED] = str(raw).strip().lower() in ("1", "true")
        else:
            raise MetaError("picked must be true or false")
        present.append(PICKED)
    # Any other top-level key is a field too; `fields` itself wins over a same-named top-level key.
    extra = {k: v for k, v in record.items()
             if k not in STANDARD and k not in ("external_ref", "fields", PICKED)}
    given = record.get("fields")
    if given is not None and not isinstance(given, dict):
        raise MetaError("fields must be an object")
    merged = {**extra, **(given or {})}
    fields = {str(k): v for k, v in merged.items() if v is not None}
    deleted = [str(k) for k, v in merged.items() if v is None]
    try:
        size = len(json.dumps(fields, ensure_ascii=False, default=str).encode("utf-8"))
    except (TypeError, ValueError):
        raise MetaError("fields must be plain JSON") from None
    if size > MAX_FIELDS_BYTES:
        raise MetaError(f"fields are larger than {MAX_FIELDS_BYTES // 1024} KB")
    return {"external_ref": ref, "values": values, "present": present, "fields": fields,
            "deleted": deleted}


_UPSERT = """
INSERT INTO call_meta (client_id, external_ref, operator_id, operator_name, queue, queue_name,
                       direction, call_started_at, duration_s, fields, job_id, picked)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb, $13::uuid, COALESCE($14::boolean, false))
ON CONFLICT (client_id, external_ref) DO UPDATE SET
    operator_id     = CASE WHEN 'operator_id'     = ANY($11) THEN EXCLUDED.operator_id     ELSE call_meta.operator_id END,
    operator_name   = CASE WHEN 'operator_name'   = ANY($11) THEN EXCLUDED.operator_name   ELSE call_meta.operator_name END,
    queue           = CASE WHEN 'queue'           = ANY($11) THEN EXCLUDED.queue           ELSE call_meta.queue END,
    queue_name      = CASE WHEN 'queue_name'      = ANY($11) THEN EXCLUDED.queue_name      ELSE call_meta.queue_name END,
    direction       = CASE WHEN 'direction'       = ANY($11) THEN EXCLUDED.direction       ELSE call_meta.direction END,
    call_started_at = CASE WHEN 'call_started_at' = ANY($11) THEN EXCLUDED.call_started_at ELSE call_meta.call_started_at END,
    duration_s      = CASE WHEN 'duration_s'      = ANY($11) THEN EXCLUDED.duration_s      ELSE call_meta.duration_s END,
    picked          = CASE WHEN 'picked'          = ANY($11) THEN EXCLUDED.picked          ELSE call_meta.picked END,
    fields          = (call_meta.fields || EXCLUDED.fields) - $12::text[],
    job_id          = COALESCE(EXCLUDED.job_id, call_meta.job_id),
    updated_at      = now()
"""

# The newest analysed recording of each call: a bulk file with this reference, or a partner
# analysis (`/v1/analyses`) that carried it. Both are this workspace's only.
_LINK = """
UPDATE call_meta m SET job_id = n.job_id, updated_at = now()
FROM (
    SELECT DISTINCT ON (ref) ref, job_id FROM (
        SELECT b.external_ref AS ref, b.job_id, b.created_at
          FROM bulk_items b
         WHERE b.client_id = $1 AND b.external_ref = ANY($2::text[]) AND b.job_id IS NOT NULL
        UNION ALL
        SELECT j.external_ref, j.id, j.created_at
          FROM audio_jobs j
         WHERE j.client_id = $1 AND j.external_ref = ANY($2::text[])
    ) x ORDER BY ref, created_at DESC
) n
WHERE m.client_id = $1 AND m.external_ref = n.ref AND m.job_id IS DISTINCT FROM n.job_id
"""


def _row(client_id: str, n: dict, job_id: str | None = None) -> tuple:
    v = n["values"]
    return (client_id, n["external_ref"], v.get("operator_id"), v.get("operator_name"),
            v.get("queue"), v.get("queue_name"), v.get("direction"), v.get("call_started_at"),
            v.get("duration_s"), json.dumps(n["fields"], ensure_ascii=False, default=str),
            n["present"], n["deleted"], job_id, v.get(PICKED))


async def store_many(client_id: str, calls) -> dict:
    """`POST /v1/calls/meta`: store what can be stored, name what cannot. Never raises for one
    bad call."""
    if not isinstance(calls, list):
        raise MetaError("calls must be a list")
    if len(calls) > MAX_CALLS:
        raise MetaError(f"at most {MAX_CALLS} calls per request")
    rows, refs, errors, seen = [], [], [], {}
    for i, record in enumerate(calls):
        try:
            n = normalize(record)
        except MetaError as exc:
            ref = record.get("external_ref") if isinstance(record, dict) else None
            errors.append({"index": i, "external_ref": ref if isinstance(ref, (str, int)) else None,
                           "error": str(exc)})
            continue
        if n["external_ref"] in seen:          # the same call twice in one request: the last wins
            rows[seen[n["external_ref"]]] = None
        seen[n["external_ref"]] = len(rows)
        rows.append(_row(client_id, n))
        refs.append(n["external_ref"])
    rows = [r for r in rows if r is not None]
    if rows:
        async with pool().acquire() as conn:
            async with conn.transaction():
                await conn.executemany(_UPSERT, rows)
                await conn.execute(_LINK, client_id, list(dict.fromkeys(refs)))
    return {"received": len(calls), "stored": len(rows), "errors": errors}


async def attach(client_id: str, external_ref: str | None, meta, job_id: str) -> str | None:
    """A bulk file's `meta` (or none): store it under the file's reference and point it at the
    new recording. Without a reference the recording's own id is the key, so the metadata is not
    lost. Returns an error sentence for metadata that could not be stored (the file is kept)."""
    ref = (external_ref or "").strip()[:MAX_REF] or f"job:{job_id}"
    try:
        n = normalize(meta if meta is not None else {}, external_ref=ref)
    except MetaError as exc:
        n, error = normalize({}, external_ref=ref), str(exc)
    else:
        error = None
    if meta is None and not external_ref:
        return None                                   # nothing to record, nothing to link
    async with pool().acquire() as conn:
        await conn.execute(_UPSERT, *_row(client_id, n, job_id))
    return error


def parse_form_meta(raw: str | None):
    """The `meta` form field of a bulk file: a JSON object, or None. Raises MetaError."""
    if raw is None or not raw.strip():
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        raise MetaError("meta must be a JSON object") from None
    if not isinstance(value, dict):
        raise MetaError("meta must be a JSON object")
    return value
