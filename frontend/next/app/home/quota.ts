/* The anonymous allowance banner: `GET /limits` → what the line should say.
   =========================================================================
   Pure, so the one thing that is easy to get wrong here is testable: which of the four states
   a snapshot is in. Three of them look alike from the outside (a banner with a sentence in it)
   and one of them is new.

   WHAT THE BACKEND ACTUALLY RETURNS (`services/limits.py::snapshot`):

     * a tenant, an operator or an integration → `{anonymous:false, unlimited:true}`
     * a REGISTERED user → `{anonymous:false, registered:true, remaining:{…}}`
     * an anonymous visitor → `{anonymous:true, enabled, remaining:{analyses,tts,conversions}}`
     * an anonymous visitor the server CANNOT TELL APART from any other → the same shape with
       `enabled:false` AND `visitor_identified:false`, every remaining count 0.

   That last one is the state this port has to render differently from the legacy page, and
   the reason is a lie the legacy wording would now tell. `_unidentified_snapshot` sets
   `remaining` to zeroes because there is no per-visitor counter to read — not because this
   visitor has spent anything. It happens when `auth.visitor_key` withholds the address (the
   app is behind a NAT whose address is the deployment's own), and the anonymous tier then
   refuses every request with a 503 that says "temporarily unavailable on this server". So the
   banner must say the feature is off RIGHT NOW and not that an allowance ran out: one is a
   server condition an operator fixes, the other is a sentence that tells a first-time visitor
   they have already used something they have never used.

   The legacy page collapses both into `quota.disabled` ("Anonymous access is disabled"), which
   is at least not the allowance lie — but it points at the wrong remedy. `visitor_identified`
   is exactly the flag the backend added so this state is distinguishable from one unauthenticated
   GET, and it is additive: an older server that does not send it lands on `disabled`, as before. */

export interface LimitsSnapshot {
  anonymous?: boolean;
  enabled?: boolean;
  /** Present only on the anonymous snapshot, and only since the metering fix. Absent means
      "this server does not report it" — NOT `false`, which is why the test below is `=== false`. */
  visitor_identified?: boolean;
  max_conversions_per_day?: number;
  /** The longest recording one upload may be, in minutes (`services/upload_limits.py`).
      0 or absent = no limit. Only the anonymous snapshot carries it. */
  max_audio_minutes?: number;
  /** Present only when the operator set a speech limit for anonymous visitors
      (`services/speech_limits.py::snapshot`). A null inside it means "no limit of that kind". */
  speech?: {
    /** The most characters ONE clip may have: the tighter of the character limit and the
        clip-length limit turned into characters. */
    clip_chars?: number | null;
    clip_seconds?: number | null;
    /** What today still allows, in characters: the tighter of the daily character limit and
        the daily minutes turned into characters. */
    day_chars_left?: number | null;
  };
  remaining?: {
    analyses?: number | null;
    tts?: number | null;
    conversions?: number | null;
  };
}

/** One clause of the sentence: `<b>7</b> speech clips`. `left: null` is the API's "uncapped",
    rendered as ∞ — never as zero. */
export interface QuotaPart {
  left: number | null;
  labelKey: string;
}

export type QuotaView =
  /** Not an anonymous caller: no allowance to count down, so no banner at all. */
  | { kind: 'none' }
  /** The operator switched the anonymous tier off. */
  | { kind: 'disabled' }
  /** The server cannot meter anonymous visitors right now. Not the visitor's fault, and not
      an exhausted allowance — see the header of this file. */
  | { kind: 'unavailable' }
  | { kind: 'counts'; parts: QuotaPart[]; warn: boolean };

/** `signedIn` is "a token of ANY kind is in this tab", which is what decides whether the
    transcription tabs exist — and therefore whether quoting a transcription allowance is
    describing a door that is in the wall. Signed out those tabs are not rendered, so the
    banner does not mention them. */
export function quotaView(d: LimitsSnapshot | null, signedIn: boolean): QuotaView {
  if (!d || !d.anonymous) return { kind: 'none' };
  if (!d.enabled) return d.visitor_identified === false ? { kind: 'unavailable' } : { kind: 'disabled' };

  const rem = d.remaining || {};
  const parts: QuotaPart[] = [];
  if (signedIn) parts.push({ left: rem.analyses ?? null, labelKey: 'quota.analyses' });
  parts.push({ left: rem.tts ?? null, labelKey: 'quota.clips' });
  // `in`, not a truthiness test: `conversions` is ABSENT on a server that predates the
  // converter, and an absent key means "claim nothing", not "zero".
  if ('conversions' in rem) parts.push({ left: rem.conversions ?? null, labelKey: 'quota.conversions' });

  return { kind: 'counts', parts, warn: parts.some(p => p.left != null && p.left <= 0) };
}

/** The converter's own line, which counts FILES per day rather than batches — otherwise a
    visitor learns that detail from a refusal halfway through thirty files.
    `null` when the server names no cap: an absent number is neither zero nor infinity. */
export function conversionAllowance(d: LimitsSnapshot | null): { max: number; left: number } | null {
  const max = d && d.anonymous ? Number(d.max_conversions_per_day) : 0;
  if (!max || max <= 0) return null;
  const left = d?.remaining?.conversions ?? max;
  return { max, left };
}

/* ---------------- what an anonymous visitor may turn into speech ---------------- */

/** The numbers the text box counts against, or null when the server names none (a signed-in
    caller, an older server, or an operator who set no speech limit): then nothing is shown and
    nothing is checked here. `clip` and `dayLeft` are each null when that one is not limited. */
export function speechAllowance(d: LimitsSnapshot | null): { clip: number | null; dayLeft: number | null } | null {
  const s = d && d.anonymous ? d.speech : null;
  if (!s) return null;
  const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v : null);
  const clip = num(s.clip_chars);
  const dayLeft = num(s.day_chars_left);
  if (clip === null && dayLeft === null) return null;
  return { clip: clip === 0 ? null : clip, dayLeft };
}

/** Characters as the server counts them (Python `len`: code points, so an emoji is one and
    not the two UTF-16 units of `.length`). */
export const charCount = (text: string): number => Array.from(text).length;

/** Is this text over what the snapshot allows? The key of the sentence to show, or null.
    Only a first line of defence so a visitor is told while typing: the server decides, and its
    refusal carries the same codes. */
export function speechOver(
  a: { clip: number | null; dayLeft: number | null } | null, chars: number,
): 'clip' | 'day' | null {
  if (!a) return null;
  if (a.clip !== null && chars > a.clip) return 'clip';
  if (a.dayLeft !== null && chars > a.dayLeft) return 'day';
  return null;
}

/** The server's refusal codes for a speech limit (`speech_limits.decide`). A refusal with one
    of these is shown in the visitor's language with the numbers it carries; anything else
    keeps the server's own sentence. */
export const SPEECH_CODES = ['tts_text_too_long', 'tts_clip_too_long', 'tts_daily_chars', 'tts_daily_audio'] as const;

export function speechRefusalKey(code: unknown): string | null {
  return (SPEECH_CODES as readonly unknown[]).includes(code) ? `tts.err.${code as string}` : null;
}

/* ---------------- how long a recording a visitor may upload ---------------- */

/** The longest recording one upload may be, in whole minutes, or null when the server names
    no limit (a signed-in account, an older server, an operator who set none): then nothing is
    shown and nothing is checked here. */
export function uploadMinutes(d: LimitsSnapshot | null): number | null {
  const m = d && d.anonymous ? Number(d.max_audio_minutes) : 0;
  return Number.isFinite(m) && m >= 1 ? Math.floor(m) : null;
}

/** Is this file so clearly over the limit that sending it would only earn a refusal?
    `seconds` is what the BROWSER read from the file's header, which is a claim: a recording
    with no length in its header has none, and a header can be wrong. So only a length a fifth
    over the limit is refused on the page; anything closer is sent, and the server, which
    measures the audio itself, decides. */
export function uploadClearlyOver(limitMinutes: number | null, seconds: number | null): boolean {
  if (limitMinutes === null || seconds === null || !Number.isFinite(seconds)) return false;
  return seconds > limitMinutes * 60 * 1.2;
}

/** The server's refusal codes for the length of an upload (`upload_limits.decide`). */
export const UPLOAD_CODES = ['upload_too_long', 'upload_length_unknown'] as const;

export function uploadRefusalKey(code: unknown): string | null {
  return (UPLOAD_CODES as readonly unknown[]).includes(code) ? `stt.err.${code as string}` : null;
}

/** 754 → "12:34". A length said without words, so it reads the same in every language. */
export function clockLength(seconds: number): string {
  const whole = Number.isFinite(seconds) && seconds > 0 ? Math.round(seconds) : 0;
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
}

/** The numbers of a refusal as the sentence takes them: `{limit}` minutes, `{length}` m:ss. */
export function uploadRefusalVars(numbers: Record<string, number>): Record<string, string | number> {
  return { limit: numbers.limit_minutes ?? 0, length: clockLength(numbers.seconds ?? 0) };
}
