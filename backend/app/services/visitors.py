"""Visitors: what one address did and cost, an operator's rule for it, sign-in history, and
the erase of addresses after 90 days (db/visitors.sql, 2026-12-10).

Three questions the console could not answer before this module:

  * "What did this anonymous visitor cost us?"  `llm_usage` said only `actor = 'anonymous'`,
    so every visitor added up to one number. A usage row now carries `client_ip`
    (`attribution.set_ip`, written by `llm._record`), and `list_visitors` adds it up per
    address beside the day counters `anon_usage` already kept.
  * "Stop this one / give this one more."  `anon_ip_rules`: an address is blocked, or has its
    own values for the anonymous limits. `limits._anon_guard` reads it on every metered call.
  * "Where does this account sign in from?"  `user_logins`, one row per sign-up and sign-in.

ADDRESSES ARE PERSONAL DATA. `purge_ips` erases them after `IP_KEEP_DAYS` (90, the owner's
decision): from usage rows, recordings, TTS requests, the converter's batch rows, accounts,
the sign-in history and the per-address day counters. Tokens and cost stay, so the totals
stay true. An operator's rule is not a visitor's trace and is kept until the operator
removes it.

Everything here is superadmin-only at the router (`routers/visitors_admin.py`) except the three
functions `limits` calls (`rule_for`, `spend_today`, `spend_today_all`), which only read.
"""
import ipaddress
import json
import logging
from datetime import datetime, time, timedelta, timezone

from ..db import pool
from . import usage

log = logging.getLogger("cq")

IP_KEEP_DAYS = 90

# The anonymous limits one address may have its own value for. The switches (`enabled`,
# `features`) and the all-visitors total are not per address: a rule answers "how much may
# THIS visitor use", and "may they use it at all" is `blocked`.
RULE_LIMIT_KEYS = ("max_analyses_per_day", "max_tts_per_day", "max_conversions_per_day",
                   "max_audio_mb", "max_tokens_per_day", "max_usd_per_day",
                   # The longest recording the address may upload (services/upload_limits.py).
                   "max_audio_minutes",
                   # What the address may turn into speech (services/speech_limits.py).
                   "max_tts_chars", "max_tts_seconds", "max_tts_chars_per_day",
                   "max_tts_minutes_per_day")
_MONEY_KEYS = ("max_usd_per_day",)
NOTE_MAX = 300
USER_AGENT_MAX = 300
PERIODS = (1, 7, 30, 90)          # days the lists can look back over; nothing older has an address
DEFAULT_PERIOD = 30
MAX_LIMIT = 200

_ANON = "anonymous"


class RuleError(ValueError):
    """A rule the operator sent that cannot be stored; the message is for the operator."""


def norm_ip(raw) -> str:
    """One spelling per address, so a rule typed in the console matches the address a request
    arrives with (`2001:DB8::1` and `2001:db8::1` are the same visitor). Anything that is not
    an address comes back trimmed and unchanged: a lookup with it simply finds no rule."""
    text = str(raw or "").strip()
    try:
        return str(ipaddress.ip_address(text.split("%", 1)[0]))
    except ValueError:
        return text


def clean_ip(raw) -> str:
    """The address a rule is FOR, or RuleError. Stricter than `norm_ip`: a rule nobody can
    match (a typo, a host name, a range) would sit in the list looking like protection."""
    text = str(raw or "").strip()
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        raise RuleError("Enter one IP address, for example 203.0.113.7 (ranges are not supported).") from None


def clean_rule_limits(limits_in) -> dict:
    """Known keys only, whole non-negative numbers (dollars may have a fraction); null or ""
    drops the key, which means "use the anonymous tier's value". 0 is kept: no cap for this
    address. Refused loudly, as `admin._user_overrides` does, because a value the limiter
    cannot read would leave the operator believing in a cap they never got."""
    if limits_in is None:
        return {}
    if not isinstance(limits_in, dict):
        raise RuleError("`limits` must be an object.")
    out: dict = {}
    for key, value in limits_in.items():
        if key not in RULE_LIMIT_KEYS:
            raise RuleError(f"Unknown limit '{key}'. Allowed: {', '.join(RULE_LIMIT_KEYS)}")
        if value is None or value == "":
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            raise RuleError(f"{key} must be a non-negative number")
        if key in _MONEY_KEYS:
            out[key] = round(float(value), 4)
        elif float(value) != int(value):
            raise RuleError(f"{key} must be a whole number")
        else:
            out[key] = int(value)
    return out


def _limits_of(raw) -> dict:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = None
    return raw if isinstance(raw, dict) else {}


def _rule_out(row) -> dict:
    return {"ip": row["ip"], "blocked": bool(row["blocked"]), "limits": _limits_of(row["limits"]),
            "note": row["note"], "created_at": row["created_at"], "updated_at": row["updated_at"]}


# ---- rules -----------------------------------------------------------------
async def rule_for(ip: str | None) -> dict | None:
    """The operator's rule for this address, or None. One primary-key read per metered
    anonymous call: a block must hold from the next request, not from a cache's expiry."""
    key = norm_ip(ip)
    if not key:
        return None
    async with pool().acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM anon_ip_rules WHERE ip = $1", key)
    return _rule_out(row) if row else None


async def is_blocked(ip: str | None) -> bool:
    rule = await rule_for(ip)
    return bool(rule and rule["blocked"])


async def list_rules() -> list[dict]:
    async with pool().acquire() as conn:
        rows = await conn.fetch("SELECT * FROM anon_ip_rules ORDER BY updated_at DESC, ip")
    return [_rule_out(r) for r in rows]


async def put_rule(ip, *, blocked: bool, limits, note) -> dict:
    """Create or replace the rule for one address. `limits` REPLACES the stored blob (the
    console sends the whole form). A rule that neither blocks nor sets a limit says nothing,
    so it is refused: remove the rule instead."""
    key = clean_ip(ip)
    lim = clean_rule_limits(limits)
    if not blocked and not lim:
        raise RuleError("A rule must block the address or set at least one limit. "
                        "To go back to the normal limits, remove the rule.")
    text = (str(note or "").strip()[:NOTE_MAX]) or None
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO anon_ip_rules (ip, blocked, limits, note) VALUES ($1, $2, $3::jsonb, $4)
            ON CONFLICT (ip) DO UPDATE
                SET blocked = EXCLUDED.blocked, limits = EXCLUDED.limits, note = EXCLUDED.note,
                    updated_at = now()
            RETURNING *
            """, key, bool(blocked), json.dumps(lim), text)
    log.info("anonymous ip rule saved ip=%s blocked=%s limits=%s", key, bool(blocked), sorted(lim))
    return _rule_out(row)


async def delete_rule(ip) -> bool:
    async with pool().acquire() as conn:
        gone = await conn.fetchval("DELETE FROM anon_ip_rules WHERE ip = $1 RETURNING ip",
                                   norm_ip(ip))
    return gone is not None


# ---- today's spend (what the caps read) --------------------------------------
def day_start(now: datetime | None = None) -> datetime:
    """Midnight UTC of the current day: the spend caps' window, the same day
    `limits._bucket_label` counts in."""
    now = now or datetime.now(timezone.utc)
    return datetime.combine(now.astimezone(timezone.utc).date(), time.min, tzinfo=timezone.utc)


async def spend_today(ip: str) -> tuple[int, float]:
    """(tokens, dollars) one anonymous address has spent since midnight UTC. A call with no
    price in force adds its tokens and no dollars, as everywhere on /usage."""
    async with pool().acquire() as conn:
        row = await conn.fetchrow(
            f"""
            SELECT COALESCE(SUM({usage.tokens_sql('u')}), 0)::bigint AS tokens,
                   COALESCE(SUM(u.cost_usd), 0)::float8              AS usd
              FROM llm_usage u
             WHERE u.actor = '{_ANON}' AND u.client_ip = $1 AND u.created_at >= $2
            """, ip, day_start())
    return int(row["tokens"] or 0), float(row["usd"] or 0.0)


async def spend_today_all() -> float:
    """Dollars every anonymous visitor together has cost since midnight UTC."""
    async with pool().acquire() as conn:
        usd = await conn.fetchval(
            f"SELECT COALESCE(SUM(cost_usd), 0)::float8 FROM llm_usage "
            f"WHERE actor = '{_ANON}' AND created_at >= $1", day_start())
    return float(usd or 0.0)


# ---- the visitors list -------------------------------------------------------
def period_days(raw) -> int:
    try:
        days = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_PERIOD
    return days if days in PERIODS else DEFAULT_PERIOD


def _period_start(days: int) -> datetime:
    """`1` is today (from midnight UTC); N is today and the N-1 days before it, so the
    counters `anon_usage` keeps per whole day and the usage rows cover the same days."""
    return day_start() - timedelta(days=days - 1)


# Public sort key -> SQL over the list's own columns. Never interpolated from the request.
_VISITOR_SORTS = {
    "last_seen": "last_seen", "first_seen": "first_seen", "ip": "ip", "calls": "calls",
    "tokens": "tokens", "cost_usd": "cost_usd", "analyses": "analyses", "tts": "tts",
    "conversions": "conversions", "today_usd": "today_usd",
}

# One row per address: its AI calls (llm_usage) FULL JOINed to its day counters (anon_usage).
# Either side alone is a visitor: a refused upload counts a unit and makes no AI call; a call
# from before the counters' 90 days is gone on both sides. Plain equality in the join: both
# keys are NOT NULL here (Postgres refuses IS NOT DISTINCT FROM in a FULL JOIN).
# A day counter has no first-use time, only its last write (`updated_at`): on the earliest day
# that is still the right DAY, and a truer "first seen" than that day's midnight.
_VISITORS_CTE = f"""
    WITH u AS (
        SELECT u.client_ip AS ip, MIN(u.created_at) AS first_seen, MAX(u.created_at) AS last_seen,
               COUNT(*)::bigint AS calls, COUNT(*) FILTER (WHERE NOT u.ok)::bigint AS failed,
               COALESCE(SUM({usage.tokens_sql('u')}), 0)::bigint AS tokens,
               COALESCE(SUM(u.cost_usd), 0)::float8 AS cost_usd,
               COUNT(*) FILTER (WHERE u.cost_usd IS NULL)::bigint AS unpriced_calls,
               COALESCE(SUM({usage.tokens_sql('u')}) FILTER (WHERE u.created_at >= $2), 0)::bigint
                   AS today_tokens,
               COALESCE(SUM(u.cost_usd) FILTER (WHERE u.created_at >= $2), 0)::float8 AS today_usd
          FROM llm_usage u
         WHERE u.actor = '{_ANON}' AND u.client_ip IS NOT NULL AND u.created_at >= $1
         GROUP BY u.client_ip),
    c AS (
        SELECT a.anon_key AS ip, SUM(a.analyses)::bigint AS analyses, SUM(a.tts)::bigint AS tts,
               SUM(a.conversions)::bigint AS conversions,
               MIN(a.updated_at) AS first_at, MAX(a.updated_at) AS last_at
          FROM anon_usage a
         WHERE a.day >= ($1 AT TIME ZONE 'UTC')::date
         GROUP BY a.anon_key),
    v AS (
        SELECT COALESCE(u.ip, c.ip) AS ip,
               LEAST(u.first_seen, c.first_at)    AS first_seen,
               GREATEST(u.last_seen, c.last_at)   AS last_seen,
               COALESCE(u.calls, 0) AS calls, COALESCE(u.failed, 0) AS failed,
               COALESCE(u.tokens, 0) AS tokens, COALESCE(u.cost_usd, 0) AS cost_usd,
               COALESCE(u.unpriced_calls, 0) AS unpriced_calls,
               COALESCE(u.today_tokens, 0) AS today_tokens, COALESCE(u.today_usd, 0) AS today_usd,
               COALESCE(c.analyses, 0) AS analyses, COALESCE(c.tts, 0) AS tts,
               COALESCE(c.conversions, 0) AS conversions
          FROM u FULL JOIN c ON c.ip = u.ip)
"""


async def list_visitors(*, days=DEFAULT_PERIOD, q: str | None = None, sort: str | None = None,
                        dir_: str | None = None, limit=50, offset=0) -> dict:
    """Anonymous visitors over the last `days`, one row per address, with what each used and
    cost, today's spend (what the caps compare), and the operator's rule if there is one.
    `summary` is all visitors together: the period, and today against the total cap."""
    days = period_days(days)
    start, today = _period_start(days), day_start()
    key = sort if sort in _VISITOR_SORTS else "last_seen"
    direction = "asc" if dir_ == "asc" else "desc"
    try:
        lim = max(1, min(MAX_LIMIT, int(limit)))
    except (TypeError, ValueError):
        lim = 50
    try:
        off = max(0, int(offset))
    except (TypeError, ValueError):
        off = 0
    needle = (q or "").strip()
    like = usage_like(needle)

    async with pool().acquire() as conn:
        total = await conn.fetchval(
            f"{_VISITORS_CTE} SELECT COUNT(*) FROM v WHERE ($3 = '' OR v.ip ILIKE $4 ESCAPE '\\')",
            start, today, needle, like)
        rows = await conn.fetch(
            f"""{_VISITORS_CTE}
            SELECT v.*, r.blocked, r.limits, r.note
              FROM v LEFT JOIN anon_ip_rules r ON r.ip = v.ip
             WHERE ($3 = '' OR v.ip ILIKE $4 ESCAPE '\\')
             ORDER BY {_VISITOR_SORTS[key]} {direction} NULLS LAST, v.ip
             LIMIT $5 OFFSET $6""", start, today, needle, like, lim, off)
        summary = await conn.fetchrow(
            f"""{_VISITORS_CTE}
            SELECT COUNT(*)::bigint AS visitors,
                   COUNT(*) FILTER (WHERE v.last_seen >= $2)::bigint AS visitors_today,
                   COALESCE(SUM(v.calls), 0)::bigint AS calls,
                   COALESCE(SUM(v.tokens), 0)::bigint AS tokens,
                   COALESCE(SUM(v.cost_usd), 0)::float8 AS cost_usd,
                   COALESCE(SUM(v.unpriced_calls), 0)::bigint AS unpriced_calls,
                   COALESCE(SUM(v.today_tokens), 0)::bigint AS today_tokens,
                   COALESCE(SUM(v.today_usd), 0)::float8 AS today_usd
              FROM v""", start, today)
        # Calls with no address (written before 2026-12-10, or by a request whose address
        # could not be read) are anonymous spend all the same: say how much is not in the list.
        unknown = await conn.fetchrow(
            f"""
            SELECT COUNT(*)::bigint AS calls,
                   COALESCE(SUM({usage.tokens_sql('u')}), 0)::bigint AS tokens,
                   COALESCE(SUM(u.cost_usd), 0)::float8 AS cost_usd
              FROM llm_usage u
             WHERE u.actor = '{_ANON}' AND u.client_ip IS NULL AND u.created_at >= $1""", start)

    def _row(r) -> dict:
        out = {k: r[k] for k in ("ip", "first_seen", "last_seen", "calls", "failed", "tokens",
                                 "cost_usd", "unpriced_calls", "today_tokens", "today_usd",
                                 "analyses", "tts", "conversions")}
        out["rule"] = (None if r["blocked"] is None else
                       {"blocked": bool(r["blocked"]), "limits": _limits_of(r["limits"]),
                        "note": r["note"]})
        return out

    return {"days": days, "from": start, "today_from": today, "keep_days": IP_KEEP_DAYS,
            "total": int(total or 0), "limit": lim, "offset": off, "sort": key, "dir": direction,
            "summary": dict(summary), "no_address": dict(unknown),
            "rows": [_row(r) for r in rows]}


def usage_like(needle: str) -> str:
    """`needle` as an ILIKE pattern that matches it literally anywhere (%, _ and \\ escaped)."""
    esc = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{esc}%"


# ---- registered accounts -----------------------------------------------------
async def record_login(conn, user_id, *, ip: str | None, user_agent: str | None,
                       kind: str = "login") -> None:
    """One row of sign-in history, on the caller's connection. Never raises: a sign-in must
    not fail because its history row did."""
    ip = (ip or "").strip()
    try:
        await conn.execute(
            "INSERT INTO user_logins (user_id, kind, ip, user_agent) VALUES ($1, $2, $3, $4)",
            user_id, kind, ip if ip and ip != "unknown" else None,
            (user_agent or "").strip()[:USER_AGENT_MAX] or None)
    except Exception as exc:  # noqa: BLE001 — history is a record, not a gate
        log.warning("user_logins write failed for %s: %s", user_id, exc)


async def logins_of(user_id: str, limit: int = 100) -> list[dict]:
    async with pool().acquire() as conn:
        rows = await conn.fetch(
            "SELECT kind, ip, user_agent, at FROM user_logins WHERE user_id = $1 "
            "ORDER BY at DESC, id DESC LIMIT $2", user_id, max(1, min(int(limit), 500)))
    return [dict(r) for r in rows]


async def user_spend(user_ids: list, days=DEFAULT_PERIOD) -> dict[str, dict]:
    """`{user_id: {calls, tokens, cost_usd, unpriced_calls, last_call_at}}` over the last
    `days`, one query for any number of accounts. An account with no call is simply absent.

    The literal `LIKE 'user:%'` repeats what the array already says, on purpose: it is the
    predicate of the partial index `idx_llm_usage_user_actor` (db/visitors.sql), and the
    planner uses a partial index only when the query states its predicate; `= ANY($1)` alone
    does not, and the Users tab would scan every usage row of the period."""
    ids = [str(u) for u in user_ids]
    if not ids:
        return {}
    start = _period_start(period_days(days))
    async with pool().acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT u.actor, COUNT(*)::bigint AS calls,
                   COALESCE(SUM({usage.tokens_sql('u')}), 0)::bigint AS tokens,
                   COALESCE(SUM(u.cost_usd), 0)::float8 AS cost_usd,
                   COUNT(*) FILTER (WHERE u.cost_usd IS NULL)::bigint AS unpriced_calls,
                   MAX(u.created_at) AS last_call_at
              FROM llm_usage u
             WHERE u.actor = ANY($1::text[]) AND u.actor LIKE 'user:%'
               AND u.created_at >= $2
             GROUP BY u.actor""", [f"user:{i}" for i in ids], start)
    return {r["actor"][len("user:"):]: {k: r[k] for k in ("calls", "tokens", "cost_usd",
                                                           "unpriced_calls", "last_call_at")}
            for r in rows}


# ---- the 90-day erase --------------------------------------------------------
async def purge_ips(days: int = IP_KEEP_DAYS) -> dict:
    """Erase addresses older than `days` everywhere a request leaves one: usage rows,
    recordings, TTS requests and the converter's batch rows (address and `anon_key`, which
    for a visitor is the address), accounts, the sign-in history, the per-address day
    counters and sign-up counters. Tokens, cost and the rows themselves stay (the sign-in
    history and the per-address counters ARE the address, so those rows go). Run by the
    worker's `retention_purge`; safe to run any number of times."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=max(int(days), 1))
    out: dict[str, int] = {}

    def _n(status: str) -> int:
        try:
            return int(str(status).rsplit(" ", 1)[-1])
        except ValueError:
            return 0

    async with pool().acquire() as conn:
        for name, sql in (
            ("usage", "UPDATE llm_usage SET client_ip = NULL "
                      "WHERE client_ip IS NOT NULL AND created_at < $1"),
            ("recordings", "UPDATE audio_jobs SET client_ip = NULL "
                           "WHERE client_ip IS NOT NULL AND created_at < $1"),
            ("tts", "UPDATE tts_requests SET client_ip = NULL "
                    "WHERE client_ip IS NOT NULL AND created_at < $1"),
            # An anonymous row's `anon_key` IS the address (auth.visitor_key). The Storage
            # deadline strips it sooner on almost every row; this is the 90-day backstop.
            ("recording_keys", "UPDATE audio_jobs SET anon_key = NULL "
                               "WHERE anon_key IS NOT NULL AND created_at < $1"),
            ("tts_keys", "UPDATE tts_requests SET anon_key = NULL "
                         "WHERE anon_key IS NOT NULL AND created_at < $1"),
            # The converter's History row of a visitor's batch (routers/convert.py). The ZIP
            # itself is gone within hours; the row, and the address in it, stayed for good.
            ("convert_keys", "UPDATE convert_batches SET anon_key = NULL "
                             "WHERE anon_key IS NOT NULL AND created_at < $1"),
            ("logins", "DELETE FROM user_logins WHERE at < $1"),
            ("signup_ips", "UPDATE app_users SET signup_ip = NULL "
                           "WHERE signup_ip IS NOT NULL AND created_at < $1"),
            ("login_ips", "UPDATE app_users SET last_login_ip = NULL "
                          "WHERE last_login_ip IS NOT NULL "
                          "AND COALESCE(last_login_at, created_at) < $1"),
            ("day_counters", "DELETE FROM anon_usage WHERE day < ($1 AT TIME ZONE 'UTC')::date"),
            # The per-address sign-up counter (`anon:<ip>` in usage_counters, routers/auth.py).
            ("signup_counters", "DELETE FROM usage_counters "
                                "WHERE scope_key LIKE 'anon:%' AND updated_at < $1"),
        ):
            out[name] = _n(await conn.execute(sql, cutoff))
    if any(out.values()):
        log.info("address purge (older than %s days): %s", days,
                 ", ".join(f"{k}={v}" for k, v in out.items() if v))
    return out
