/* What the two history lists decide, with no React around them.
   =============================================================
   "Recordings" and "Summaries" are the same two lists on a workspace's History tab and on a
   registered account's: the same routes (`GET /recordings`, `GET /summaries`) answer both,
   scoped by who is asking. They were two implementations until 2026-12-11, and the copies
   disagreed on small things that were nobody's decision (one printed 119.7 s as "1:60", one
   called an audio row with no file name a "pasted transcript", one read a body that was not a
   list as an empty history). The rules both mounts now share are here, as plain functions
   `lib/__tests__/historyLists.test.mts` can call.

   No runtime import, on purpose: the tests run this file through Node's own type stripping,
   which cannot resolve the `@/` alias. */

/** A row of `GET /recordings`. Only the fields a list renders. */
export interface HistoryRecording {
  id: string;
  filename?: string | null;
  /** `text` for a pasted transcript; anything else is an uploaded recording. */
  source?: string | null;
  status?: string | null;
  language?: string | null;
  duration_s?: number | null;
  /** Which analysers have a stored result for it: `{factcheck, score, semantic, crm}`. */
  ran?: Record<string, unknown> | null;
  /** Who ran it. Null on rows created before the name was recorded. */
  created_by?: string | null;
  created_at: string;
}

/** A row of `GET /summaries`. */
export interface HistorySummary {
  id: string;
  call_count?: number | null;
  short_summary?: string | null;
  language?: string | null;
  created_by?: string | null;
  created_at: string;
}

/** A list as a mount holds it. THREE values, and never fewer:

      - `undefined`: not read yet. Draw nothing: there is nothing true to say.
      - `null`: the request FAILED. Say so.
      - an array: what the server sent; `[]` means the caller genuinely has none.

    Collapsing `null` into `[]` tells someone their history is empty when the server is merely
    down. That was a shipped QA bug once already, and MIGRATION.md lists the distinction under
    the decisions the port must preserve. `undefined` is the same rule one step earlier: a
    list that starts life as `[]` says "none yet" while its first request is still in flight. */
export type Rows<R> = R[] | null | undefined;

/** A response body as rows. A body that is not a list (an error object, an expired-token
    payload that arrived with a 200) is a FAILED read, not an empty history, and must never
    reach `.map`. */
export function asRows<R>(body: unknown): R[] | null {
  return Array.isArray(body) ? (body as R[]) : null;
}

export type ListState = 'reading' | 'failed' | 'none' | 'rows';

export function listState(rows: Rows<unknown>): ListState {
  if (rows === undefined) return 'reading';
  if (rows === null) return 'failed';
  return rows.length ? 'rows' : 'none';
}

/** The analysers that have run on a recording, as the keys of the workbench's own names for
    them and in the workbench's order. A chip per analyser that ran, never a bare true/false
    column; an empty list is drawn as a dash. */
export function ranKeys(ran: unknown): string[] {
  const r = (ran && typeof ran === 'object') ? ran as Record<string, unknown> : {};
  const keys = ['factcheck', 'score', 'semantic'].filter(k => r[k]).map(k => `wb.tab.${k}`);
  if (r.crm) keys.push('crm.tab');
  return keys;
}

/** The pill a status is drawn in: finished, failed, or still on its way (everything else,
    which includes a bulk file that is `waiting`). */
export function statusPill(status: string | null | undefined): 'ready' | 'error' | 'processing' {
  if (status === 'done' || status === 'ready') return 'ready';
  return status === 'error' ? 'error' : 'processing';
}

/** The Source cell: what was analysed, the audio or a text. */
export function sourceKey(source: string | null | undefined): 'tn.src.text' | 'tn.src.audio' {
  return source === 'text' ? 'tn.src.text' : 'tn.src.audio';
}

/** What to call a recording: its file name, or for a pasted transcript (which has none) the
    key of the workbench's words for one. Null when there is neither: an uploaded recording
    whose name was not kept is not a pasted transcript, and is drawn as a dash. */
export function recordingName(row: Pick<HistoryRecording, 'filename' | 'source'>): { text: string } | { key: string } | null {
  if (row.filename) return { text: row.filename };
  return row.source === 'text' ? { key: 'wb.src.text' } : null;
}

/** How much of a summary a row shows. */
export const EXCERPT_CHARS = 160;

/** The start of a summary's short text, or '' when it has none. */
export function excerpt(text: string | null | undefined, max = EXCERPT_CHARS): string {
  return (text || '').slice(0, max);
}

/** How many calls a summary covers. Never NaN in a cell. */
export function callCount(value: unknown): number {
  return Number(value) || 0;
}
