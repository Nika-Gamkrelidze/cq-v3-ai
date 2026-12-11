/* The audio converter's list of files: the rules, with no React and no DOM.
   =======================================================================
   Used by `./ConvertPanel.tsx`, the one converter the public page and the account page both
   mount. Pure, so the parts that are easy to get wrong without anything on screen saying so
   are tested (`lib/__tests__/sharedPanels.test.mts`, `home.test.mts`): what a batch may hold,
   which row a server frame belongs to, what an unfinished run leaves behind, and which
   sentence a failed run gets. */

export interface Format { id: string; label?: string; description?: string }

/** The limits that ride along with the format catalogue, deliberately: a UI that validates
    against its own hardcoded numbers drifts, and then rejects a batch the server would have
    accepted. An absent number is "not told", never zero. */
export interface Caps {
  max_files?: number;
  max_file_bytes?: number;
  max_batch_bytes?: number;
  /** How long an ANONYMOUS batch is kept. Not an account's: see `ConvertPanel`. */
  download_ttl_seconds?: number;
}

export type RowState = 'queued' | 'converting' | 'done' | 'failed';

export interface Row {
  file: File;
  state: RowState;
  error: string | null;
  output: string | null;
  bytes: number | null;
}

/** One per-file frame from the server, and one entry of the terminal summary's `files[]`. */
export interface FileFrame {
  index?: number;
  ok?: boolean;
  error?: string;
  output?: string;
  bytes?: number | null;
  total?: number;
}

export interface DoneFrame {
  files?: FileFrame[];
  total?: number;
  converted?: number;
  failed?: number;
  token?: string | null;
  download_path?: string | null;
  /** When this batch's ZIP is deleted. Sent for a batch an account owns. */
  expires_at?: string | null;
  quota_refusal?: string | null;
}

export interface Verdict { total: number; ok: number; fail: number }

/* ---------------- the catalogue ---------------- */

/** `GET /convert/formats`, as the panel uses it, or NULL when the body says there is no
    converter here: `available: false` (no ffmpeg), no list, or a list with nothing usable in
    it. The format the form opens on is the server's default when it is one of the formats. */
export function catalogOf(body: unknown): { formats: Format[]; caps: Caps; start: string } | null {
  if (!body || typeof body !== 'object') return null;
  const d = body as { formats?: unknown; default?: unknown; limits?: Caps; available?: unknown };
  if (d.available === false || !Array.isArray(d.formats)) return null;
  const formats = (d.formats as Format[]).filter(f => f && f.id);
  if (!formats.length) return null;
  return {
    formats,
    caps: d.limits && typeof d.limits === 'object' ? d.limits : {},
    start: formats.some(f => f.id === d.default) ? (d.default as string) : formats[0].id,
  };
}

/* ---------------- the queue ---------------- */

const fresh = (file: File): Row => ({ file, state: 'queued', error: null, output: null, bytes: null });

/** Every row queued again, with nothing left of a previous run. Any change to the list
    invalidates the ZIP built from the previous one, so the rows go back with it. */
export const requeue = (rows: readonly Row[]): Row[] => rows.map(r => fresh(r.file));

export type Refusal =
  | { why: 'toobig'; name: string; max: number }
  | { why: 'toomany'; max: number }
  | { why: 'batchtoobig'; max: number };

/** Add picked or dropped files to the list. Returns the new list (every row queued again)
    and the LAST refusal, if a file was left out, for the one line under the form.

    A dropped FOLDER arrives as a zero-byte entry with no type, and so does an empty file.
    Neither has any audio in it; leaving both out here beats an upload that dies halfway with a
    browser-specific read error. A file already in the list (same name, size and date) is not
    added twice. */
export function addFiles(
  rows: readonly Row[], picked: readonly File[], caps: Caps,
): { rows: Row[]; refused: Refusal | null } {
  const maxFiles = Number(caps.max_files) || 0;
  const maxOne = Number(caps.max_file_bytes) || 0;
  const next = rows.map(r => r.file);
  let refused: Refusal | null = null;
  for (const f of picked) {
    if (!f) continue;
    if (!f.size && !f.type) continue;
    if (next.some(x => x.name === f.name && x.size === f.size && x.lastModified === f.lastModified)) continue;
    if (maxOne && f.size > maxOne) { refused = { why: 'toobig', name: f.name, max: maxOne }; continue; }
    if (maxFiles && next.length >= maxFiles) { refused = { why: 'toomany', max: maxFiles }; continue; }
    next.push(f);
  }
  return { rows: next.map(fresh), refused };
}

/** Is the whole list more than one batch may be? Checked on the page as well as on the
    server: a person should learn that 200 MB is too much before spending ten minutes
    uploading it, not after. */
export function batchRefusal(rows: readonly Row[], caps: Caps): Refusal | null {
  if (caps.max_files && rows.length > caps.max_files) return { why: 'toomany', max: caps.max_files };
  const size = rows.reduce((a, r) => a + (r.file.size || 0), 0);
  if (caps.max_batch_bytes && size > caps.max_batch_bytes) return { why: 'batchtoobig', max: caps.max_batch_bytes };
  return null;
}

/* ---------------- the run ---------------- */

/** The server is given the files in order and reports one frame per finished file, so the next
    still-queued row is the one being worked on. Nothing stronger is claimed: a row only reads
    Done or Failed once its own frame has arrived. */
export function markNext(rows: Row[]): Row[] {
  const i = rows.findIndex(r => r.state === 'queued');
  if (i < 0) return rows;
  const out = rows.slice();
  out[i] = { ...out[i], state: 'converting' };
  return out;
}

/** Write one file's result onto its row. A frame whose index names no row changes nothing.
    `fallback` is the sentence for a failed file the server gave no reason for. */
export function applyFrame(rows: Row[], d: FileFrame, fallback: string): Row[] {
  const i = Number(d.index);
  if (!Number.isInteger(i) || i < 0 || i >= rows.length) return rows;
  const out = rows.slice();
  out[i] = {
    ...out[i],
    state: d.ok ? 'done' : 'failed',
    error: d.ok ? null : (d.error || fallback),
    output: d.output || null,
    bytes: d.bytes == null ? null : d.bytes,
  };
  return out;
}

/** A row the server never reported on was never converted. Queued, not done: with the run
    over, "converting" is a state nothing would ever move it out of. */
export const unwind = (rows: Row[]): Row[] =>
  rows.map(r => (r.state === 'converting' ? { ...r, state: 'queued' as const } : r));

/** How the batch went, from the terminal frame. `queued` is how many files were sent, for a
    server that does not say. */
export function verdictOf(d: DoneFrame, queued: number): Verdict {
  const total = Number(d.total) || queued;
  const ok = Number(d.converted) || 0;
  const fail = d.failed != null ? Number(d.failed) : Math.max(0, total - ok);
  return { total, ok, fail };
}

/** Where the ZIP is, or null when there is none to offer (nothing converted). Only a path
    under `/convert/` is believed: it is joined to the API base and opened. */
export function downloadPath(d: DoneFrame): string | null {
  const path = d.download_path;
  return d.token && typeof path === 'string' && path.indexOf('/convert/') === 0 ? path : null;
}

/** Which sentence a failed run gets, from the kind of failure `lib/xhrStream.ts` reports
    (`StreamError.code`).

      * `network`: nothing answered. The sentence the import helper already has for it.
      * `truncated`: the stream died mid-run. "Conversion failed", not "service unavailable".
      * `server`: the run started and gave up. The server's own reason when it sent one.
      * anything else (a refusal with a status: too large, out of quota): whatever
        `apiMessage` makes of it, which prefers the server's words too.

    The account page's copy used to test `status === 0` for "nothing answered"; a truncated
    stream and a server error frame also carry status 0, so both were reported as a lost
    connection and the server's reason was dropped. */
export type FailureView =
  | { kind: 'key'; key: string }
  | { kind: 'text'; text: string }
  | { kind: 'other' };

export function streamFailure(code: string | null | undefined, detail: string | null | undefined): FailureView {
  if (code === 'network') return { kind: 'key', key: 'sc.import.netfail' };
  if (code === 'truncated') return { kind: 'key', key: 'cv.fail' };
  if (code === 'server') return detail ? { kind: 'text', text: detail } : { kind: 'key', key: 'cv.fail' };
  return { kind: 'other' };
}

/* ---------------- who the batch belongs to ---------------- */

export type ConvertVariant = 'public' | 'account';

/** Does this page's batch (and the download of its ZIP) carry the account's credential?

    Public page: NO, even for a signed-in account. Its allowance line and its "kept for N
    hours" line quote the anonymous numbers, so the batch has to be an anonymous one.
    Account page: yes. The batch is kept for the account's retention window and listed in its
    History, and the download route is scope-checked.

    One answer for both requests on purpose: ownership is keyed on the principal, so a batch
    made signed and fetched unsigned (or the other way round) is a 404. */
export const signsBatch = (variant: ConvertVariant): boolean => variant === 'account';

/* ---------------- the visitor's allowance ---------------- */

/** As much of `GET /limits` as the converter reads. The public page's full snapshot type
    (`app/home/quota.ts::LimitsSnapshot`) fits it. */
export interface ConversionSnapshot {
  anonymous?: boolean;
  max_conversions_per_day?: number;
  remaining?: { conversions?: number | null };
}

/** The converter's own line, which counts FILES per day rather than batches. Otherwise a
    visitor learns that detail from a refusal halfway through thirty files.
    `null` when the server names no cap, or the caller is not anonymous: an absent number is
    neither zero nor infinity. */
export function conversionAllowance(d: ConversionSnapshot | null | undefined): { max: number; left: number } | null {
  const max = d && d.anonymous ? Number(d.max_conversions_per_day) : 0;
  if (!max || max <= 0) return null;
  const left = d?.remaining?.conversions ?? max;
  return { max, left };
}
