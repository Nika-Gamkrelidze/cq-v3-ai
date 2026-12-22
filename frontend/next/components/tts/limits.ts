/* What an anonymous visitor may turn into speech, and how a refusal is read.
   ======================================================================
   Pure, no React. Used by `./TtsPanel.tsx`; the numbers come from `GET /limits` → `speech`
   (`services/speech_limits.py::snapshot` on the server), which only an ANONYMOUS snapshot
   carries. Accounts, workspaces and the operator are not limited by it, so on the account
   page there is nothing to count and nothing is shown.

   Everything here is a first line of defence so a visitor is told while typing. The server
   decides, and its refusal carries the same codes. */

/** The `speech` part of `GET /limits`. A null inside it means "no limit of that kind". */
export interface SpeechLimits {
  /** The most characters ONE clip may have: the tighter of the character limit and the
      clip-length limit turned into characters. */
  clip_chars?: number | null;
  clip_seconds?: number | null;
  /** True in a registered account's snapshot: its one limit is per request, worded without "sign in". */
  account?: boolean;
  /** What today still allows, in characters: the tighter of the daily character limit and
      the daily minutes turned into characters. */
  day_chars_left?: number | null;
}

/** As much of `GET /limits` as the speech form reads. The public page's full snapshot type
    (`app/home/quota.ts::LimitsSnapshot`) fits it. */
export interface SpeechSnapshot {
  anonymous?: boolean;
  speech?: SpeechLimits;
}

export interface SpeechAllowance {
  clip: number | null;
  dayLeft: number | null;
  /** The limit belongs to a registered account (its refusal text does not say "sign in"). */
  account?: boolean;
}

/** The numbers the text box counts against, or null when the server names none (a signed-in
    caller, an older server, or an operator who set no speech limit): then nothing is shown and
    nothing is checked here. `clip` and `dayLeft` are each null when that one is not limited. */
export function speechAllowance(d: SpeechSnapshot | null | undefined): SpeechAllowance | null {
  const s = d && (d.anonymous || d.speech?.account) ? d.speech : null;
  if (!s) return null;
  const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v : null);
  const clip = num(s.clip_chars);
  const dayLeft = num(s.day_chars_left);
  if (clip === null && dayLeft === null) return null;
  return { clip: clip === 0 ? null : clip, dayLeft, account: s.account === true };
}

/** Characters as the server counts them (Python `len`: code points, so an emoji is one and
    not the two UTF-16 units of `.length`). */
export const charCount = (text: string): number => Array.from(text).length;

/** Is this text over what the snapshot allows? Which limit, or null. The clip limit is named
    before the day's: it is the one shortening the text can always fix. */
export function speechOver(a: SpeechAllowance | null, chars: number): 'clip' | 'day' | null {
  if (!a) return null;
  if (a.clip !== null && chars > a.clip) return 'clip';
  if (a.dayLeft !== null && chars > a.dayLeft) return 'day';
  return null;
}

/** The server's refusal codes for a speech limit (`speech_limits.decide`). A refusal with one
    of these is shown in the visitor's language with the numbers it carries; anything else
    keeps the server's own sentence. */
export const SPEECH_CODES = ['tts_text_too_long', 'tts_account_text_too_long', 'tts_clip_too_long', 'tts_daily_chars', 'tts_daily_audio'] as const;

export function speechRefusalKey(code: unknown): string | null {
  return (SPEECH_CODES as readonly unknown[]).includes(code) ? `tts.err.${code as string}` : null;
}

/** What a refused `POST /tts` said, read out of its JSON body.

    `detail` is the server's own sentence and only ever a string here: FastAPI's validation
    refusal sends a LIST there, and showing that would print "[object Object]". `code` is the
    machine word of a limit and `numbers` the figures sent beside it (`{detail, code, limit:
    333, chars: 400}`). A body that is not an object at all (an nginx page, `null`) is an empty
    refusal, never a crash. */
export function ttsRefusal(body: unknown): { detail: string; code: string | null; numbers: Record<string, number> } {
  const numbers: Record<string, number> = {};
  if (!body || typeof body !== 'object' || Array.isArray(body)) return { detail: '', code: null, numbers };
  const d = body as Record<string, unknown>;
  for (const [k, v] of Object.entries(d)) if (typeof v === 'number') numbers[k] = v;
  return {
    detail: typeof d.detail === 'string' ? d.detail : '',
    code: typeof d.code === 'string' && d.code ? d.code : null,
    numbers,
  };
}
