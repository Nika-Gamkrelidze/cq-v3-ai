/* The console's decisions, with no React and no DOM around them.
   =============================================================
   Everything here was a few lines inside a render function in `admin.html`, which is why none
   of it was ever tested: `killRowState` read two module-level variables, and the default-bot
   form's fill/save pair read and wrote twenty DOM ids. Pulled out, they are ordinary functions
   over ordinary values — and the rules inside them are the ones that must not drift, because
   each is a safe-direction default that reads like an arbitrary choice.

   `lib/__tests__/console.test.mts` covers them. */

import type {
  AiAssignment, AiConnection, AiEffective, AiLastTest, AiProviderEntry, Capability,
} from './api';

/* ---------------------------------------------------------------- kill switch */

export interface KillState {
  global_disabled: boolean;
  /** Client ids, as strings — the ids arrive as uuids and are compared against `String(x.id)`. */
  disabled_clients: string[];
}

export interface KillRow {
  id: string;
  name: string;
  /** The workspace's OWN `autopilot_enabled`, read from its chat config. */
  autopilot: boolean;
  /** False when that config could not be read — the row is shown, flagged, and still stoppable. */
  reachable: boolean;
}

/** The three states a row can be in, as a pill class plus the key that names it.

    Order matters and is the point of the function: a workspace whose own autopilot is OFF reads
    as "off" whatever the brake says, because telling an operator a bot is "stopped" when the
    customer never switched it on invites them to resume something that was never running. Only
    once the workspace has it on does the brake — global or per-client — become the answer. */
export function killRowState(row: KillRow, state: KillState): { cls: string; key: string } {
  if (!row.autopilot) return { cls: 'notinkb', key: 'kill.state.off' };
  if (state.global_disabled || state.disabled_clients.includes(row.id)) {
    return { cls: 'error', key: 'kill.state.stopped' };
  }
  return { cls: 'ready', key: 'kill.state.live' };
}

/** Add or remove one client from the brake list, without duplicating an id already on it. */
export function killListAfter(state: KillState, id: string, stop: boolean): string[] {
  const set = new Set(state.disabled_clients);
  if (stop) set.add(id); else set.delete(id);
  return [...set];
}

/* ------------------------------------------------------------- chat key state */

/** A secret has three terminal looks and one ordinary one.

    `expires` is the interesting one: it is the ROTATED-OUT key during its overlap window, still
    verifying, and it is the row an operator watches while the chat service switches over. Both
    `revoked` and an elapsed `expires_at` render as dead, but they are separate keys because
    "deactivated" and "the overlap ran out" are different things to have happened. */
export type KeyState = 'revoked' | 'expired' | 'expires' | 'live';

export function keyState(
  secret: { revoked_at?: string | null; expires_at?: string | null },
  now: number = Date.now(),
): KeyState {
  if (secret.revoked_at) return 'revoked';
  const exp = secret.expires_at ? new Date(secret.expires_at) : null;
  if (!exp || Number.isNaN(exp.getTime())) return 'live';
  return exp.getTime() <= now ? 'expired' : 'expires';
}

/* --------------------------------------------------- per-account limit overrides */

/** The four caps a registered account may have overridden, with the label each is shown under.
    Order is the order they appear in the dialog. */
export const OVERRIDE_KEYS: readonly (readonly [string, string])[] = [
  ['max_analyses_per_day', 'adm.maxanalyses'],
  ['max_audio_mb', 'adm.maxmb'],
  ['max_tts_per_day', 'adm.maxtts'],
  ['max_conversions_per_day', 'pb.reg.maxconv'],
] as const;

/** Read the override dialog back.

    THE PUT REPLACES THE BLOB, so this form is the whole truth for one account: a field left
    empty is not "unchanged", it is "use the tier's number", and the key is simply absent from
    the result. Anything that is neither empty nor a non-negative whole number fails the whole
    submit rather than being coerced — `services/limits.py` IGNORES a cap it cannot parse, which
    would leave the operator believing in a limit they never got. */
export function parseOverrides(raw: Readonly<Record<string, string>>): {
  ok: boolean;
  limits: Record<string, number>;
} {
  const limits: Record<string, number> = {};
  for (const [key] of OVERRIDE_KEYS) {
    const value = (raw[key] || '').trim();
    if (value === '') continue;                 // no override — the tier decides
    const n = parseInt(value, 10);
    if (!Number.isFinite(n) || n < 0) return { ok: false, limits: {} };
    limits[key] = n;
  }
  return { ok: true, limits };
}

/* ------------------------------------------- anonymous visitors and their spend */

/** The periods the visitors list and the accounts' spend can look back over, in days. Nothing
    older carries an address: the server erases them after 90 days. */
export const PERIODS = ['1', '7', '30', '90'] as const;
export const DEFAULT_PERIOD = '30';

/** US dollars, as the usage page prints them (`app/usage/logic.ts::usd`): whole cents from $1
    up, four decimals below a dollar (one call often costs a fraction of a cent), anything above
    zero but under $0.0001 as "<$0.0001" and not a zero that reads as free. Null is the app's
    "no value" glyph: no price is not the same as $0. */
export function usd(n: number | null | undefined): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return '\u2014';
  const abs = Math.abs(n);
  if (abs > 0 && abs < 0.0001) return '<$0.0001';
  const digits = abs >= 1 || abs === 0 ? 2 : 4;
  return n.toLocaleString('en-US', {
    style: 'currency', currency: 'USD', minimumFractionDigits: digits, maximumFractionDigits: digits,
  });
}

/** A dollar box of the limits form as the number to save: a comma is read as the decimal
    point, and anything that is not a non-negative number is 0, which the server reads as "no
    cap" (it refuses a negative one with a 422 that would say nothing useful here). */
export function moneyInput(raw: string): number {
  const n = Number((raw || '').trim().replace(',', '.'));
  return Number.isFinite(n) && n > 0 ? n : 0;
}

/** The limits one address may have its own value for, in the order the dialog shows them:
    [key, label, kind]. `money` takes a fraction; the rest are whole numbers.
    Mirrors `backend/app/services/visitors.py::RULE_LIMIT_KEYS`. */
export const IP_RULE_KEYS: readonly (readonly [string, string, 'int' | 'money'])[] = [
  ['max_analyses_per_day', 'adm.maxanalyses', 'int'],
  ['max_tts_per_day', 'adm.maxtts', 'int'],
  ['max_conversions_per_day', 'pb.reg.maxconv', 'int'],
  ['max_audio_mb', 'adm.maxmb', 'int'],
  ['max_audio_minutes', 'adm.maxaudiominutes', 'int'],
  ['max_tokens_per_day', 'adm.maxtokens', 'int'],
  ['max_usd_per_day', 'adm.maxusd', 'money'],
  ['max_tts_chars', 'adm.maxttschars', 'int'],
  ['max_tts_seconds', 'adm.maxttsseconds', 'int'],
  ['max_tts_chars_per_day', 'adm.maxttscharsday', 'int'],
  ['max_tts_minutes_per_day', 'adm.maxttsminutesday', 'int'],
] as const;

/** A whole-number limit box → what is sent: junk, a fraction's tail and a minus all read as
    0, which in this form means "no limit" (the server refuses a negative with a 422 whose
    field list is not a sentence). */
export function wholeInput(raw: string): number {
  return Math.max(parseInt((raw || '').trim(), 10) || 0, 0);
}

/** What the two per-clip limits come to in characters at `rate` characters a second: the
    tighter of the character limit and the seconds limit. 0 = no limit. Mirrors
    `backend/app/services/speech_limits.py::clip_chars_limit`, so the hint under the boxes
    names the number the server will enforce. */
export function clipCharsLimit(maxChars: number, maxSeconds: number, rate: number): number {
  const bySeconds = maxSeconds > 0 && rate > 0 ? Math.floor(maxSeconds * rate) : 0;
  const both = [maxChars, bySeconds].filter(v => v > 0);
  return both.length ? Math.min(...both) : 0;
}

/** The rule dialog's boxes for an existing rule (or empty ones for a new address). */
export function ruleFormOf(limits: Readonly<Record<string, number>> | null | undefined): Record<string, string> {
  return Object.fromEntries(IP_RULE_KEYS.map(([k]) => [k, String((limits || {})[k] ?? '')]));
}

/** Read the rule dialog back.

    THE PUT REPLACES THE BLOB, as with an account's overrides: an empty box is "the normal
    limit" and its key is simply absent; 0 is a real value, "no limit for this address". A box
    that holds anything else than a non-negative number (whole, except dollars) fails the whole
    submit: the limiter would not read it, and the operator would believe in a limit they
    never got. */
export function parseIpRule(raw: Readonly<Record<string, string>>): {
  ok: boolean;
  limits: Record<string, number>;
} {
  const limits: Record<string, number> = {};
  for (const [key, , kind] of IP_RULE_KEYS) {
    const value = (raw[key] || '').trim().replace(',', '.');
    if (value === '') continue;
    if (!(kind === 'money' ? /^\d+(\.\d+)?$/ : /^\d+$/).test(value)) return { ok: false, limits: {} };
    limits[key] = Number(value);
  }
  return { ok: true, limits };
}

/** Does this look like ONE IP address? Only to catch a typo, a host name or a range before
    the request: the server decides (and answers with a sentence when it disagrees). */
export function looksLikeIp(raw: string): boolean {
  const s = (raw || '').trim();
  const v4 = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(s);
  if (v4) return v4.slice(1).every(p => Number(p) <= 255);
  return s.length >= 2 && s.length <= 45 && s.includes(':') && /^[0-9a-fA-F:.]+$/.test(s);
}

/** What a rule says about an address, as the chip to show: blocked wins over own limits. */
export function ruleStatus(
  rule: { blocked: boolean; limits: Readonly<Record<string, number>> } | null | undefined,
): 'blocked' | 'own' | null {
  if (!rule) return null;
  if (rule.blocked) return 'blocked';
  return Object.keys(rule.limits || {}).length ? 'own' : null;
}

/** How to take a block off. A rule that neither blocks nor sets a limit is refused by the
    server (it would say nothing), so unblocking an address with no limits of its own REMOVES
    the rule; one that has limits keeps them. */
export function unblockVerb(rule: { limits: Readonly<Record<string, number>> }): 'delete' | 'put' {
  return Object.keys(rule.limits || {}).length ? 'put' : 'delete';
}

/** The visitors list's query string. `q` and the defaults are left out, so the first load is
    the bare path. */
export function visitorsQuery(p: {
  days: string; q: string; sort: string; dir: string; limit: number; offset: number;
}): string {
  const qs = new URLSearchParams();
  qs.set('days', p.days);
  if (p.q.trim()) qs.set('q', p.q.trim());
  qs.set('sort', p.sort);
  qs.set('dir', p.dir);
  qs.set('limit', String(p.limit));
  if (p.offset > 0) qs.set('offset', String(p.offset));
  return `?${qs.toString()}`;
}

/** Clicking a column header: the same column flips direction; a new one starts biggest or
    newest first, except the address, which starts in order. */
export function nextVisitorSort(
  cur: { key: string; dir: 'asc' | 'desc' }, key: string,
): { key: string; dir: 'asc' | 'desc' } {
  if (cur.key === key) return { key, dir: cur.dir === 'desc' ? 'asc' : 'desc' };
  return { key, dir: key === 'ip' ? 'asc' : 'desc' };
}

/** "1 to 50 of 312", as numbers. `to` never passes `total`; an empty list is 0 and 0. */
export function pageSpan(offset: number, limit: number, total: number): { from: number; to: number } {
  if (!total) return { from: 0, to: 0 };
  return { from: Math.min(offset + 1, total), to: Math.min(offset + limit, total) };
}

/** A browser's User-Agent as "Chrome 131, Windows": enough to tell a phone from a laptop and
    one browser from another in a sign-in history. The full string stays available as a tooltip.
    Order matters: Edge and Opera also say "Chrome", and Chrome also says "Safari". */
export function shortAgent(ua: string | null | undefined): string {
  const s = (ua || '').trim();
  if (!s) return '';
  const pick = (re: RegExp, name: string): string | null => {
    const m = re.exec(s);
    return m ? `${name} ${m[1]}` : null;
  };
  const browser = pick(/Edg(?:e|A|iOS)?\/(\d+)/, 'Edge') || pick(/OPR\/(\d+)/, 'Opera')
    || pick(/Firefox\/(\d+)/, 'Firefox') || pick(/(?:Chrome|CriOS)\/(\d+)/, 'Chrome')
    || (/Safari\//.test(s) ? pick(/Version\/(\d+)/, 'Safari') || 'Safari' : null);
  const os = /Windows/.test(s) ? 'Windows'
    : /Android/.test(s) ? 'Android'
      : /iPhone|iPad|iPod/.test(s) ? 'iOS'
        : /Mac OS X|Macintosh/.test(s) ? 'macOS'
          : /Linux/.test(s) ? 'Linux' : '';
  if (!browser) return os || (s.length > 40 ? `${s.slice(0, 40)}...` : s);
  return os ? `${browser}, ${os}` : browser;
}

/* -------------------------------------------------------------- the default bot */

export const BOT_LANGS = ['en', 'ka', 'ru'] as const;
export type BotLang = (typeof BOT_LANGS)[number];

/** The four rate caps, as [form field, the key they are stored under in `settings.limits`]. */
export const BOT_CAPS: readonly (readonly [string, string])[] = [
  ['tenant', 'tenant_per_minute'],
  ['enduser', 'enduser_per_hour'],
  ['answer_tenant', 'answer_tenant_per_minute'],
  ['answer_enduser', 'answer_enduser_per_hour'],
] as const;

export type DisclosureMode = 'first' | 'always' | 'off';
const DISCLOSURE_MODES: readonly string[] = ['first', 'always', 'off'];

type LangText = Record<string, string>;

/** The form, as the operator holds it: every number is the string that is in the input, because
    an emptied box has to stay empty rather than becoming a zero on the next render. */
export interface BotForm {
  persona: string;
  greeting: LangText;
  refusal: LangText;
  disclosure: LangText;
  languages: string[];
  escalation: string;
  minScore: string;
  minHits: string;
  topK: string;
  suggestions: string;
  maxChars: string;
  caps: Record<string, string>;
  disclosureMode: DisclosureMode;
  /** Answer policy, business scope, opening hours and off-topic handling — the half of the
      form the workspace BOT tab renders through the same components (see `ScopeForm`). */
  scope: ScopeForm;
  handoffSummary: boolean;
  /** The bot's own model id; empty means the deployment's fast default (`chat_model_default`). */
  chatModel: string;
}

/** What the route returns. Everything is optional because a server older than this console may
    not send a field, and `settings` is a free-form blob by design. */
export interface BotConfig {
  persona?: string | null;
  greeting?: unknown;
  refusal_copy?: unknown;
  languages?: unknown;
  canned?: unknown;
  min_score?: unknown;
  min_hits?: unknown;
  top_k?: unknown;
  suggestion_count?: unknown;
  settings?: unknown;
  /** `{refusal, off_topic_warning, off_topic_cutoff}`, each `{en, ka, ru}`: the engine's own
      wording, shown as the placeholder of the box that would override it. */
  builtin_copy?: unknown;
  chat_model_default?: string;
  source?: string;
  updated_at?: string | null;
  updated_by?: string | null;
}

const obj = (v: unknown): Record<string, unknown> =>
  v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : {};

const text = (v: unknown): string => (typeof v === 'string' ? v : '');

/** A number field's initial value: the stored one, or the built-in default spelled out.

    `??`, exactly as the legacy `$('db_minscore').value = dbCfg.min_score ?? 0.35` — so a stored
    **0** stays 0 rather than being replaced by the default a truthiness test would restore. */
const numText = (v: unknown, fallback: number): string =>
  v === null || v === undefined ? String(fallback) : String(v);

/** Fill the form from a config.

    Four defaults here are safe-direction choices, not conveniences:

      * an UNKNOWN disclosure mode falls back to disclosing (`first`), never to silence;
      * the answer policy is `kb_only` unless `answer_policy` says `general` or `open` or — on a
        config saved before that key existed — `allow_general_knowledge` is literally `true`
        (which reads as `general`, never `open`); a missing or unknown value must never switch a
        wider behaviour on (`answerPolicyOf`, below);
      * `handoff_summary` is the mirror image: on unless it is literally `false`;
      * a cap that is not set stays an EMPTY string, which is what "use the built-in" looks like
        in the box, rather than a zero that would read as "none allowed".

    `min_score` and friends are read from the TOP LEVEL and written back into `settings` — the
    server lifts those four knobs out of the blob on the way out (`chat_store._LIFTED_KNOBS`),
    so the flat field is the current value and the blob is where it lives. */
export function formFromConfig(cfg: BotConfig | null | undefined): BotForm {
  const c = obj(cfg);
  const s = obj(c.settings);
  const greeting = obj(c.greeting);
  const refusal = obj(c.refusal_copy);
  const disclosure = obj(s.disclosure);
  const limits = obj(s.limits);
  const langs = Array.isArray(c.languages) && c.languages.length
    ? (c.languages as unknown[]).map(String)
    : [...BOT_LANGS];

  const perLang = (src: Record<string, unknown>): LangText =>
    Object.fromEntries(BOT_LANGS.map(l => [l, text(src[l])]));

  const kw = (s as { escalation_keywords?: unknown }).escalation_keywords;

  return {
    persona: text(c.persona),
    greeting: perLang(greeting),
    refusal: perLang(refusal),
    disclosure: perLang(disclosure),
    languages: langs,
    escalation: Array.isArray(kw) ? kw.join(', ') : text(kw),
    minScore: numText(c.min_score, 0.35),
    minHits: numText(c.min_hits, 1),
    topK: numText(c.top_k, 8),
    suggestions: numText(c.suggestion_count, 2),
    maxChars: numText(s.max_reply_chars, 1200),
    caps: Object.fromEntries(BOT_CAPS.map(([field, key]) => {
      const v = limits[key];
      return [field, v === null || v === undefined ? '' : String(v)];
    })),
    disclosureMode: DISCLOSURE_MODES.includes(text(s.disclosure_mode))
      ? (s.disclosure_mode as DisclosureMode)
      : 'first',
    scope: scopeFormFrom(s),
    handoffSummary: s.handoff_summary !== false,
    chatModel: text(s.chat_model),
  };
}

const num = (raw: string, fallback: number): number => {
  const v = parseFloat(raw);
  return Number.isFinite(v) ? v : fallback;
};

const optInt = (raw: string): number | undefined => {
  const v = parseInt(raw, 10);
  return Number.isFinite(v) ? v : undefined;
};

/** Build the PUT body.

    Two rules that look like omissions and are not:

      * ONLY LANGUAGES WITH TEXT ARE SENT. An empty greeting/refusal/disclosure box means "use
        the built-in wording", and sending `''` would shadow that wording with silence for every
        workspace inheriting this default — which is never what an empty box means.
      * THE CAPS BLOB IS REBUILT, not spread from the previous one. A cap the operator cleared
        must go back to the built-in default, and spreading `prev.limits` would keep it alive as
        the number it used to be.

    Everything ELSE in `settings` IS spread from the previous blob, so a knob this form does not
    know about (a newer server's, or one only the tenant form writes) survives a save here. */
export function payloadFromForm(form: BotForm, cfg: BotConfig | null | undefined) {
  const c = obj(cfg);
  const prev = obj(c.settings);

  const nonEmpty = (src: LangText): LangText => {
    const out: LangText = {};
    for (const l of BOT_LANGS) {
      const v = (src[l] || '').trim();
      if (v) out[l] = v;
    }
    return out;
  };

  const limits: Record<string, number> = {};
  for (const [field, key] of BOT_CAPS) {
    const v = optInt(form.caps[field] || '');
    if (v !== undefined) limits[key] = v;
  }

  return {
    persona: form.persona.trim() || null,
    greeting: nonEmpty(form.greeting),
    refusal_copy: nonEmpty(form.refusal),
    languages: form.languages,
    canned: Array.isArray(c.canned) ? c.canned : [],
    // `mergeScope` adds policy, scope, hours and off-topic, and drops the legacy
    // `allow_general_knowledge` the `...prev` spread would otherwise carry forward.
    settings: mergeScope({
      ...prev,
      min_score: num(form.minScore, 0.35),
      min_hits: num(form.minHits, 1),
      top_k: num(form.topK, 8),
      suggestion_count: num(form.suggestions, 2),
      max_reply_chars: num(form.maxChars, 1200),
      escalation_keywords: form.escalation.split(',').map(s => s.trim()).filter(Boolean),
      handoff_summary: form.handoffSummary,
      chat_model: form.chatModel.trim(),
      disclosure_mode: form.disclosureMode,
      disclosure: nonEmpty(form.disclosure),
      limits,
    }, form.scope),
  };
}

/* ------------------------------------ answer policy, opening hours and off-topic

   The half of the bot form BOTH surfaces render through `components/bot/ScopeCards.tsx` — this
   console's Default bot tab and the workspace's BOT tab — so its rules live here once, where the
   node runner tests them. Flat keys inside `settings`; the server validates the same limits.

   Safe-direction rules, again:

     * THE POLICY FALLS BACK TO `kb_only`. `answer_policy` wins when it is one of the three
       known words (`ANSWER_POLICIES`); otherwise the legacy `allow_general_knowledge` decides,
       and only a literal `true` reads as `general` — the boolean predates `open`, so it never
       widens that far. A save writes `answer_policy` and DROPS the legacy key.
     * HOURS OFF IS `null`, not an empty week. Seven closed days is a valid configured week;
       "the bot has not been told" is the absence of the object.
     * A DAY WITH SEVERAL INTERVALS keeps the ones the form cannot show. The UI edits the first
       interval only; the rest (a split shift written through the API) ride along unchanged
       while the day stays open, and closing the day is the one way to drop them.
     * AN EMPTY COPY BOX MEANS THE BUILT-IN WORDING, so only languages with text are sent. */

/** Narrowest first, and the server's words exactly (`chat_store` refuses any other):
      * `kb_only` — the shared documents only; a related question they do not answer is
        refused and handed to a colleague;
      * `general` — documents first, a labelled general answer for RELATED questions; an
        unrelated one is still steered back on topic and counted;
      * `open` — as `general`, and an UNRELATED question gets a short general answer too. It is
        still counted, so the off-topic warning and stop thresholds are what bound it. */
export const ANSWER_POLICIES = ['kb_only', 'general', 'open'] as const;
export type AnswerPolicy = (typeof ANSWER_POLICIES)[number];

export function isAnswerPolicy(v: unknown): v is AnswerPolicy {
  return (ANSWER_POLICIES as readonly unknown[]).includes(v);
}

export const DAY_KEYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'] as const;
export type DayKey = (typeof DAY_KEYS)[number];

export const DEFAULT_TIMEZONE = 'Asia/Tbilisi';

/** Offered when the browser cannot list its zones (`Intl.supportedValuesOf` is missing). */
export const TIMEZONE_FALLBACK: readonly string[] = [
  'Asia/Tbilisi', 'UTC', 'Europe/London', 'Europe/Berlin', 'Europe/Moscow', 'Europe/Istanbul', 'Asia/Dubai',
];

/** The server's limits and code defaults, restated for `maxLength` / `min` / `max` and the
    pre-save check. */
export const SCOPE_LIMITS = {
  businessScope: 1000,
  hoursNote: 500,
  copy: 500,
  warnMax: 50,
  cutoffMax: 100,
  warnDefault: 3,
  cutoffDefault: 5,
} as const;

export interface HoursInterval {
  open: string;
  close: string;
}

export interface DayForm {
  open: boolean;
  /** `HH:MM`, as `<input type="time">` holds it. */
  from: string;
  to: string;
  /** Intervals after the first, as stored; sent back unchanged while `open` stays true. */
  rest: HoursInterval[];
}

/** The sub-form, as the person editing it holds it — numbers as the strings in their boxes. */
export interface ScopeForm {
  answerPolicy: AnswerPolicy;
  businessScope: string;
  timezone: string;
  /** "Tell the bot our opening hours". Off sends `opening_hours: null`. */
  hoursOn: boolean;
  /** Always a full week: the stored one, or Mon–Fri 09:00–18:00 when nothing is stored, so
      ticking `hoursOn` never shows seven blank rows. */
  days: Record<DayKey, DayForm>;
  hoursNote: string;
  warnAfter: string;
  cutoffAfter: string;
  offTopicWarning: LangText;
  offTopicCutoff: LangText;
}

/** `builtin_copy` from the config response, normalised to three strings per field. */
export interface BuiltinCopy {
  refusal: LangText;
  disclosure: LangText;
  offTopicWarning: LangText;
  offTopicCutoff: LangText;
}

/** What `checkScope` found: an i18n key, plus the day for an hours error. */
export interface ScopeError {
  key: string;
  day?: DayKey;
}

function langText(src: unknown): LangText {
  const o = obj(src);
  return Object.fromEntries(BOT_LANGS.map(l => [l, text(o[l])]));
}

function nonEmptyLang(src: LangText): LangText {
  const out: LangText = {};
  for (const l of BOT_LANGS) {
    const v = (src[l] || '').trim();
    if (v) out[l] = v;
  }
  return out;
}

export function answerPolicyOf(settings: unknown): AnswerPolicy {
  const s = obj(settings);
  if (isAnswerPolicy(s.answer_policy)) return s.answer_policy;
  // The legacy boolean predates `open`: at its widest it reads as `general`.
  return s.allow_general_knowledge === true ? 'general' : 'kb_only';
}

/** `HH:MM`, or '' for anything that is not a time. A stored `9:30` is padded rather than shown
    as an empty box that the next save would report as missing. */
function hhmm(v: unknown): string {
  const m = typeof v === 'string' ? /^(\d{1,2}):(\d{2})(?::\d{2})?$/.exec(v.trim()) : null;
  if (!m || Number(m[1]) > 23 || Number(m[2]) > 59) return '';
  return `${m[1].padStart(2, '0')}:${m[2]}`;
}

const OPENS = '09:00';
const CLOSES = '18:00';

/** Mon–Fri 09:00–18:00, the weekend closed. */
export function defaultWeek(): Record<DayKey, DayForm> {
  const week = {} as Record<DayKey, DayForm>;
  for (const d of DAY_KEYS) {
    week[d] = { open: d !== 'sat' && d !== 'sun', from: OPENS, to: CLOSES, rest: [] };
  }
  return week;
}

function weekFrom(hours: Record<string, unknown>): Record<DayKey, DayForm> {
  return Object.fromEntries(DAY_KEYS.map(d => {
    const list = Array.isArray(hours[d]) ? (hours[d] as unknown[]) : [];
    const spans = list
      .map(x => ({ open: hhmm(obj(x).open), close: hhmm(obj(x).close) }))
      .filter(x => x.open && x.close);
    // A missing day, like an empty list, is closed. It still carries 09:00–18:00 so ticking it
    // open starts from two filled boxes; a closed day is sent as [] whatever the boxes hold.
    if (!spans.length) return [d, { open: false, from: OPENS, to: CLOSES, rest: [] }];
    return [d, { open: true, from: spans[0].open, to: spans[0].close, rest: spans.slice(1) }];
  })) as Record<DayKey, DayForm>;
}

/** Fill the sub-form from a config's `settings` blob. */
export function scopeFormFrom(settings: unknown): ScopeForm {
  const s = obj(settings);
  const hours = s.opening_hours;
  const hoursOn = !!hours && typeof hours === 'object' && !Array.isArray(hours);
  return {
    answerPolicy: answerPolicyOf(s),
    businessScope: text(s.business_scope),
    timezone: text(s.timezone).trim() || DEFAULT_TIMEZONE,
    hoursOn,
    days: hoursOn ? weekFrom(obj(hours)) : defaultWeek(),
    hoursNote: text(s.hours_note),
    warnAfter: numText(s.off_topic_warn_after, SCOPE_LIMITS.warnDefault),
    cutoffAfter: numText(s.off_topic_cutoff_after, SCOPE_LIMITS.cutoffDefault),
    offTopicWarning: langText(s.off_topic_warning),
    offTopicCutoff: langText(s.off_topic_cutoff),
  };
}

/** The config response's `builtin_copy`, for placeholders. Blank when a server predates it. */
export function builtinCopyOf(cfg: unknown): BuiltinCopy {
  const b = obj(obj(cfg).builtin_copy);
  return {
    refusal: langText(b.refusal),
    disclosure: langText(b.disclosure),
    offTopicWarning: langText(b.off_topic_warning),
    offTopicCutoff: langText(b.off_topic_cutoff),
  };
}

/** An empty box is the default; anything else is taken as typed, so '2.5' fails the check
    rather than being rounded into a threshold nobody chose. */
function wholeOr(raw: string, fallback: number): number {
  const v = raw.trim();
  return v === '' ? fallback : Number(v);
}

/** The first thing the server would refuse, or null. Off-topic numbers first (they are one
    card), then the first open day without two different times. Close earlier than open is
    fine — it is past midnight. */
export function checkScope(form: ScopeForm): ScopeError | null {
  const warn = wholeOr(form.warnAfter, SCOPE_LIMITS.warnDefault);
  const cut = wholeOr(form.cutoffAfter, SCOPE_LIMITS.cutoffDefault);
  if (!Number.isInteger(warn) || warn < 0 || warn > SCOPE_LIMITS.warnMax
    || !Number.isInteger(cut) || cut < 0 || cut > SCOPE_LIMITS.cutoffMax) {
    return { key: 'bot.offtopic.range' };
  }
  if (warn > 0 && cut > 0 && cut <= warn) return { key: 'bot.offtopic.order' };
  if (form.hoursOn) {
    for (const d of DAY_KEYS) {
      const day = form.days[d];
      if (!day.open) continue;
      const from = hhmm(day.from);
      const to = hhmm(day.to);
      if (!from || !to || from === to) return { key: 'bot.hours.invalid', day: d };
    }
  }
  return null;
}

/** The sub-form's settings keys. Run `checkScope` first — this does not re-validate. */
export function scopeSettings(form: ScopeForm): Record<string, unknown> {
  const whole = (raw: string, fallback: number) => {
    const v = wholeOr(raw, fallback);
    return Number.isInteger(v) ? v : fallback;
  };
  return {
    // A word the server does not know is written as the narrowest policy, never passed through.
    answer_policy: isAnswerPolicy(form.answerPolicy) ? form.answerPolicy : 'kb_only',
    business_scope: form.businessScope.trim(),
    timezone: form.timezone.trim() || DEFAULT_TIMEZONE,
    opening_hours: form.hoursOn
      ? Object.fromEntries(DAY_KEYS.map(d => {
        const day = form.days[d];
        return [d, day.open ? [{ open: hhmm(day.from), close: hhmm(day.to) }, ...day.rest] : []];
      }))
      : null,
    hours_note: form.hoursNote.trim(),
    off_topic_warn_after: whole(form.warnAfter, SCOPE_LIMITS.warnDefault),
    off_topic_cutoff_after: whole(form.cutoffAfter, SCOPE_LIMITS.cutoffDefault),
    off_topic_warning: nonEmptyLang(form.offTopicWarning),
    off_topic_cutoff: nonEmptyLang(form.offTopicCutoff),
  };
}

/** A settings blob with the sub-form written into it and the legacy policy key removed —
    everything else in `settings` (the hidden engine knobs included) is left as it was. */
export function mergeScope(
  settings: Readonly<Record<string, unknown>>,
  form: ScopeForm,
): Record<string, unknown> {
  const out: Record<string, unknown> = { ...settings, ...scopeSettings(form) };
  delete out.allow_general_knowledge;
  return out;
}

/** The zones the picker offers: the browser's list (plus `UTC`, which V8 omits, and the
    default), or the short fallback — with a stored zone neither contains shown FIRST, so the
    picker states the truth instead of an empty trigger a save would overwrite. */
export function timezoneOptions(
  current: string,
  available: readonly string[] = supportedTimezones(),
): string[] {
  let list: string[];
  if (available.length) {
    list = [...available];
    for (const z of [DEFAULT_TIMEZONE, 'UTC']) if (!list.includes(z)) list.push(z);
    list.sort((a, b) => a.localeCompare(b));
  } else {
    list = [...TIMEZONE_FALLBACK];
  }
  const want = current.trim();
  if (want && !list.includes(want)) list.unshift(want);
  return list;
}

function supportedTimezones(): string[] {
  const intl = Intl as unknown as { supportedValuesOf?: (key: string) => string[] };
  if (typeof intl.supportedValuesOf !== 'function') return [];
  try {
    return intl.supportedValuesOf('timeZone');
  } catch {
    return [];
  }
}

/* ------------------------------------------------------------------- the source pill

   'demo' and 'builtin' both mean NOTHING IS SAVED HERE YET — the editor is showing a proposal
   (the demo tenant's rubric, or the code's own starter). Saying so in the pill is the difference
   between an operator editing the default and an operator believing they already have one. */

export const RUBRIC_SOURCE: Record<string, readonly [string, string]> = {
  stored: ['pb.src.stored', 'ready'],
  demo: ['pb.src.demo', 'processing'],
  builtin: ['pb.src.builtin', 'notinkb'],
};

export const BOT_SOURCE: Record<string, readonly [string, string]> = {
  stored: ['pb.defbot.source.stored', 'ready'],
  builtin: ['pb.defbot.source.builtin', 'notinkb'],
};

export function sourcePill(
  table: Record<string, readonly [string, string]>,
  source: string | undefined,
  fallback: string,
): { key: string; cls: string } {
  const [key, cls] = table[source || ''] || table[fallback];
  return { key, cls };
}

/* ----------------------------------------------------- the transcription defaults

   The four parameters handed to speech-to-text, as the console edits the DEPLOYMENT default —
   the bottom layer of `code defaults <- superadmin default <- workspace <- one recording`.

   Nothing here decides what the default IS. The server owns that (and the format default is an
   evidence question the backend settled against the real API), so every rule below is about not
   LOSING what the server said: an unknown language code or an unknown format is carried through
   rather than snapped to something this build happens to know about, because a console one
   deploy behind must not silently rewrite a newer server's setting on an unrelated save.

   The keyterm rules are the provider's, restated here so the operator learns about a bad term
   while typing it rather than after a failed save. The SERVER is still the authority — it
   validates the same four fields in one place — so these checks are deliberately no stricter
   than the documented limits: a UI that refuses something the API would accept is a bug the
   operator cannot work around, while the other way round costs one round trip and a message
   that names the field. */

/** The five ids, in the order the picker offers them: most faithful first, today's behaviour
    last. Each has `tr.format.<id>` for its name and `tr.format.<id>.desc` for the one-liner. */
export const AUDIO_FORMATS = ['original', 'flac_full', 'flac_16k', 'wav_16k', 'mp3_16k'] as const;
export type AudioFormat = (typeof AUDIO_FORMATS)[number];

/** ElevenLabs' documented ceilings: at most 1000 terms, each under 50 characters and at most
    five words. `<>{}[]` and a backslash are rejected by the API outright. */
export const KEYTERM_MAX = 1000;
export const KEYTERM_CHARS = 50;
export const KEYTERM_WORDS = 5;
const KEYTERM_BAD = /[<>{}[\]\\]/;

/** The card, as the operator holds it. `language` is '' for "detect automatically" — the same
    empty-means-absent convention the rest of this file uses — and `keyterms` is the raw
    textarea, so a half-typed line survives a re-render. */
export interface TrForm {
  language: string;
  diarize: boolean;
  keyterms: string;
  format: string;
}

/** What `GET /admin/transcription/defaults` returns. Every field is `unknown`: this console
    also has to open against a server that predates the route's newest field. */
export interface TrDefaults {
  language_code?: unknown;
  diarize?: unknown;
  keyterms?: unknown;
  audio_format?: unknown;
}

/** Fill the card from the route's answer.

    Two safe-direction defaults, and they point in opposite directions on purpose:

      * `diarize` is ON unless the server literally says `false`. It is what splits a call into
        turns, so a field that failed to arrive must not read as "speakers are not separated".
      * `audio_format` falls back to `mp3_16k` — TODAY'S actual behaviour — rather than to
        whatever this build believes the better default to be. A blank or absent value means
        the server did not tell us; showing the conversion that is really happening is the only
        honest answer, and the Save button is gated on a successful load anyway. */
export function formFromDefaults(d: TrDefaults | null | undefined): TrForm {
  const c = obj(d);
  return {
    language: text(c.language_code),
    diarize: c.diarize !== false,
    keyterms: (Array.isArray(c.keyterms) ? c.keyterms.map(String) : []).join('\n'),
    format: text(c.audio_format) || 'mp3_16k',
  };
}

/** The textarea, read as a list: one term per line, trimmed, blank lines dropped.

    Lines only — NOT commas. "One per line" is what the hint promises and what the placeholder
    shows, and splitting on commas as well would quietly turn a term that legitimately contains
    one into two terms the operator never wrote. */
export function parseKeyterms(raw: string): string[] {
  return raw.split('\n').map(s => s.trim()).filter(Boolean);
}

/** An i18n key plus its variables — never a sentence. The caller renders it with its own `t`,
    the way `lib/session.ts` hands back `keyForStatus`. */
export interface TrError {
  key: string;
  vars?: Record<string, string | number>;
}

/** The first thing wrong with the list, or null.

    FIRST, not all of them: the operator fixes one line and asks again, and a wall of messages
    about a paste that is wrong in twenty places is not more actionable than the first line of
    it. The offending term is always named, because in a thousand-line textarea "a key term is
    too long" without one is unactionable.

    Too MANY terms is reported through `tr.keyterms.count` — the same "{n} of {max} terms" the
    counter under the box already shows, rendered in the error colour. There is no dedicated
    string for it and inventing one on this page alone would leave the workspace and upload
    surfaces saying something different about the identical limit. */
export function checkKeyterms(terms: readonly string[]): TrError | null {
  if (terms.length > KEYTERM_MAX) {
    return { key: 'tr.keyterms.count', vars: { n: terms.length, max: KEYTERM_MAX } };
  }
  for (const term of terms) {
    if (KEYTERM_BAD.test(term)) return { key: 'tr.keyterms.badchars', vars: { term } };
    if (term.length > KEYTERM_CHARS || term.split(/\s+/).length > KEYTERM_WORDS) {
      return { key: 'tr.keyterms.toolong', vars: { term } };
    }
  }
  return null;
}

/** The PUT body. `null` — not `''` — is how "detect automatically" is spelled: the field is a
    hint the provider may be told to ignore, and an empty string is a language code nobody has. */
export function defaultsPayload(form: TrForm) {
  return {
    language_code: form.language.trim() || null,
    diarize: form.diarize,
    keyterms: parseKeyterms(form.keyterms),
    audio_format: form.format,
  };
}

/** The codes the language picker offers, in order: detect-automatically ('') first, then the
    catalogue, then — only when the saved code is not in it — the saved code itself.

    That last rung is the whole reason this is a function. `GET /languages` is the TTS
    catalogue (three entries today) while speech-to-text accepts far more, so an operator who
    set `pl` through the API would otherwise open a picker showing "Detect automatically" and
    save that over their setting without ever touching the control. Labels are resolved by the
    caller, which has `t`; this is only the ordering. */
export function languageCodes(rows: readonly { code?: unknown }[], current: string): string[] {
  const codes = rows.map(r => text(r.code)).filter(Boolean);
  const out = ['', ...codes];
  const want = current.trim();
  if (want && !out.includes(want)) out.push(want);
  return out;
}

/** The format ids the picker offers: the five known ones, plus a stored id this build does not
    know about, kept first so the box shows the truth instead of an empty trigger a Save would
    then write back as a format the server never chose. */
export function formatIds(current: string): string[] {
  const known: string[] = [...AUDIO_FORMATS];
  return current && !known.includes(current) ? [current, ...known] : known;
}

/* ----------------------------------------------------- the AI provider registry

   The registry tab and the per-workspace AI setup page both read the same three tables, and the
   rules below are the ones that must agree between them: which connection is "the default",
   how a model that is not in the catalogue is offered back, and — the one that matters — that a
   stored key is only ever REPLACED by a typed one or REMOVED by an explicit action, never
   cleared by an empty box. The key never comes back from the server, so the box is empty on
   every open; treating that as "clear it" would wipe a working credential on an unrelated edit,
   which is the same rule `IntegrationsTab` and the old AI setup page each kept by hand. */

/** The three capabilities, in the order every surface lists them. A VALUE here rather than in
    `api.ts` because this file is imported by the node test runner, which resolves no path alias
    and no extension-less specifier — so it must not import a value from anything that does. */
export const CAPABILITIES: readonly Capability[] = ['llm', 'stt', 'tts'] as const;

/** The sentinel the model picker uses for "type one in". Not a model id any provider has. */
export const MODEL_OTHER = '__other__';

/** Narrow an arbitrary string from the API to a capability, or null. */
export function asCapability(v: unknown): Capability | null {
  return typeof v === 'string' && (CAPABILITIES as readonly string[]).includes(v)
    ? (v as Capability)
    : null;
}

/** The connections, grouped by capability and ordered for a table: the default first, then the
    active ones by name, and the inactive ones last (also by name). A row whose capability this
    build does not know about is dropped rather than crashing the tab. */
export function groupConnections(list: readonly AiConnection[]): Record<Capability, AiConnection[]> {
  const out = { llm: [], stt: [], tts: [] } as Record<Capability, AiConnection[]>;
  for (const c of list) {
    const cap = asCapability(c.capability);
    if (cap) out[cap].push(c);
  }
  const rank = (c: AiConnection) => (c.is_default && c.is_active ? 0 : c.is_active ? 1 : 2);
  for (const cap of CAPABILITIES) {
    out[cap].sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name));
  }
  return out;
}

/** The default connection of a group, or null. An INACTIVE default is not a default: the
    resolver skips it, so the tab must say "no default" rather than show a dead row as one. */
export function defaultOf(group: readonly AiConnection[]): AiConnection | null {
  return group.find(c => c.is_default && c.is_active) || null;
}

/** The pill for a connection's last test: class plus the key that names it. */
export function testBadge(last: AiLastTest | null | undefined): { cls: string; key: string } {
  if (!last || typeof last.ok !== 'boolean') return { cls: 'notinkb', key: 'ai.test.never' };
  return last.ok ? { cls: 'ready', key: 'ai.test.ok' } : { cls: 'error', key: 'ai.test.fail' };
}

/* ---- the model picker ---- */

/** Split a stored model into what the picker shows: a known id selects itself; anything else
    that is non-empty selects "Other…" with the id in the text box; empty selects the empty
    option (the provider's default). */
export function modelPickFor(known: readonly string[], current: string | null | undefined): {
  pick: string;
  text: string;
} {
  const m = (current || '').trim();
  if (!m) return { pick: '', text: '' };
  if (known.includes(m)) return { pick: m, text: '' };
  return { pick: MODEL_OTHER, text: m };
}

/** Read the picker back. `null` is how "no model — use the provider default" is spelled on the
    wire; an "Other…" with nothing typed is the same thing, not an empty-string model id. */
export function modelFromPick(pick: string, text: string): string | null {
  const v = (pick === MODEL_OTHER ? text : pick).trim();
  return v || null;
}

/** The picker's options: the empty option, the known ids, and "Other…". Labels for the two
    non-model rows are passed in already translated, so this stays free of the dictionary. */
export function modelOptions(
  known: readonly string[],
  labels: { none: string; other: string },
): { value: string; label: string }[] {
  return [
    { value: '', label: labels.none },
    ...known.map(m => ({ value: m, label: m })),
    { value: MODEL_OTHER, label: labels.other },
  ];
}

/* ---- the connection form ---- */

/** The form as the operator holds it. `settings` is the extra per-provider fields (a TTS
    voice id), each as the string in its box. */
export interface ConnForm {
  name: string;
  provider: string;
  model: string | null;
  baseUrl: string;
  apiKey: string;
  clearKey: boolean;
  settings: Record<string, string>;
}

/** The extra settings fields a provider entry takes, with the TTS voice always present: the
    catalogue lists it, but a TTS connection with nowhere to put a voice id is unusable even
    when a server predates the field. */
export function settingsFields(cap: Capability, entry: AiProviderEntry | undefined): string[] {
  const fields = [...(entry?.fields || [])];
  if (cap === 'tts' && !fields.includes('voice_id')) fields.unshift('voice_id');
  return fields;
}

/** The POST/PUT body for a connection.

    Three rules, each the safe direction:

      * `api_key` is sent ONLY when one was typed. The box is empty on every open because the
        server never returns the key; an unconditional send would clear a working credential.
      * `clear_key` is sent only when the operator asked for it AND typed nothing — a typed key
        is a replacement, and sending both would be an ambiguous request the server may resolve
        either way.
      * `base_url` is sent only when the catalogue says the provider allows one. A provider
        without a gateway option has no use for the field, and a stale value carried from a
        previous provider choice must not be written under it.

    `settings` keeps only non-empty values, trimmed. */
export function connectionPayload(
  cap: Capability,
  form: ConnForm,
  entry: AiProviderEntry | undefined,
): Record<string, unknown> {
  const body: Record<string, unknown> = {
    name: form.name.trim(),
    capability: cap,
    provider: form.provider,
    model: form.model,
  };
  if (entry?.allows_base_url) body.base_url = form.baseUrl.trim() || null;
  const key = form.apiKey.trim();
  if (key) body.api_key = key;
  else if (form.clearKey) body.clear_key = true;
  const settings: Record<string, string> = {};
  for (const [k, v] of Object.entries(form.settings)) {
    const s = (v || '').trim();
    if (s) settings[k] = s;
  }
  body.settings = settings;
  return body;
}

/** The form for an existing connection (or a blank one for `null`), for one provider entry. */
export function formFromConnection(
  cap: Capability,
  c: AiConnection | null,
  entry: AiProviderEntry | undefined,
  fallbackProvider: string,
): ConnForm {
  const settings: Record<string, string> = {};
  const stored = (c?.settings && typeof c.settings === 'object' ? c.settings : {}) as Record<string, unknown>;
  for (const f of settingsFields(cap, entry)) {
    const v = stored[f];
    settings[f] = v === null || v === undefined ? '' : String(v);
  }
  return {
    name: c?.name || '',
    provider: c?.provider || fallbackProvider,
    model: c?.model || null,
    baseUrl: c?.base_url || '',
    apiKey: '',
    clearKey: false,
    settings,
  };
}

/* ---- assignments ---- */

/** The options for one capability's assignment picker on the AI setup page.

    The empty option is "follow the default", labelled with the default's name when there is
    one. Only ACTIVE connections are offered — a deactivated one cannot be resolved to, and
    offering it would save an assignment that silently falls through to the default. The one
    exception is the connection ALREADY assigned: if it has since been deactivated it is kept
    in the list, disabled, so the picker shows the truth ("assigned to X, which is off") rather
    than an empty trigger that a Save would write back as "default". */
export function assignmentOptions(
  group: readonly AiConnection[],
  assigned: string | null,
  labels: { default: (name: string | null) => string; connection: (c: AiConnection) => string },
): { value: string; label: string; disabled?: boolean }[] {
  const def = defaultOf(group);
  const out: { value: string; label: string; disabled?: boolean }[] = [
    { value: '', label: labels.default(def ? def.name : null) },
  ];
  for (const c of group) {
    if (c.is_active) out.push({ value: c.id, label: labels.connection(c) });
  }
  if (assigned && !out.some(o => o.value === assigned)) {
    const stale = group.find(c => c.id === assigned);
    out.push({
      value: assigned,
      label: stale ? labels.connection(stale) : assigned,
      disabled: true,
    });
  }
  return out;
}

/** The PUT body for a workspace's assignments: every capability, `null` for "default". Sending
    all three is deliberate — the route merges what it is given, and a capability left out of
    the body would keep whatever it had, which is not what a form that shows all three means. */
export function assignmentsPayload(
  picks: Readonly<Partial<Record<Capability, string>>>,
): Record<Capability, string | null> {
  const out = {} as Record<Capability, string | null>;
  for (const cap of CAPABILITIES) out[cap] = (picks[cap] || '').trim() || null;
  return out;
}

/** The picks a workspace's assignments load into: the assigned id, or '' for "default". */
export function picksFromAssignments(
  a: Readonly<Partial<Record<Capability, AiAssignment | null | undefined>>>,
): Record<Capability, string> {
  const out = {} as Record<Capability, string>;
  for (const cap of CAPABILITIES) out[cap] = a[cap]?.connection_id || '';
  return out;
}

const SOURCES: readonly string[] = ['byo', 'assigned', 'default', 'legacy'];

/** The i18n key for an effective source, for the "In effect" line. An unknown value from a
    newer server falls back to `legacy` rather than rendering a raw token as a sentence. */
export function sourceKey(source: string | null | undefined): string {
  return `ai.source.${SOURCES.includes(source || '') ? source : 'legacy'}`;
}

/** What a workspace runs on for one capability, as one short line: the connection's name when
    there is one, else the provider; then the model. `null` when nothing is known. */
export function effectiveLabel(eff: AiEffective | null | undefined): { head: string; model: string } | null {
  if (!eff) return null;
  const head = eff.connection?.name || eff.provider || '';
  if (!head && !eff.model) return null;
  return { head, model: eff.model || '' };
}
