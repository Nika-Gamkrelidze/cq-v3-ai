/* The rubric editor's decisions, with no React around them.
   ========================================================
   There is ONE rubric editor (`RubricEditor.tsx`) and three places mount it: a workspace's
   Rubric tab, a registered account's personal rubric and the console's default rubric. Until
   2026-12-11 those were three copies of the same form, and the copies had drifted: one held a
   weight as the text of its box and two as a number, one refused to offer Save over a rubric
   that never loaded and two offered it. What all three must agree on lives here, as plain
   functions `lib/__tests__/rubricEditor.test.mts` can call.

   The arithmetic is NOT here. The weight total, the balanced flag, normalise and the save
   guard are `lib/rubricMath.ts`, which mirrors the server's rounding; this file only turns the
   editor's rows into the numbers that file reads, and back.

   No runtime import, on purpose: the tests run this file through Node's own type stripping,
   which cannot resolve the `@/` alias. A type-only import is erased before Node sees it. */

import type { RubricProblem } from '@/lib/rubricMath';

/* ------------------------------------------------------------------ the rows */

/** A dimension as the EDITOR holds it. */
export interface DraftDim {
  key?: string;
  name: string;
  /** The raw text of the weight box, not a number: the box is a real text field while someone
      is typing into it, and parsing on every keystroke turns "1." into "1" (or, in a number
      input, into 0) and moves the caret. It is parsed where it is used, by `weightOf`. */
  weight: string;
  description: string;
  guidance: string;
  /** A MEASURED dimension. `factcheck` is scored from the knowledge-base fact-check and
      `sentiment` from the tone analyser's politeness for the agent, by code, never by the
      model reading the transcript. The editor owns the WEIGHT and nothing else: renaming one
      would leave a measured number under a label that no longer says where it came from, and
      the server replaces the name on save anyway. */
  source?: string;
}

/** What a rubric route answered, as the editor reads it. */
export interface RubricDraft {
  dims: DraftDim[];
  /** The overall guidance under the dimensions. */
  rubric: string;
  /** Null for a rubric that was never saved (the default is version 0). */
  version: number | null;
  /** These numbers belong to the shared default, not to whoever is looking at them. */
  isDefault: boolean;
}

/** A dimension as the three save routes take it (`routers/scoring.py::Dimension`). */
export interface PayloadDim {
  key?: string;
  name: string;
  weight: number;
  description: string;
  guidance: string;
  source?: string;
}

/** The body of `PUT /scoring/config` and `PUT /admin/default-rubric`. */
export interface RubricPayload {
  dimensions: PayloadDim[];
  rubric: string;
}

const isRecord = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null;
const text = (v: unknown): string => (typeof v === 'string' ? v : v === null || v === undefined ? '' : String(v));

/** The weight box's text as a number. An empty or half-typed box counts as 0. */
export const weightOf = (raw: string): number => parseFloat(raw) || 0;

/** The row "+ Add dimension" appends. No `key`: the server names a dimension on first save. */
export const blankDim = (): DraftDim => ({ name: '', weight: '0', description: '', guidance: '' });

/** Rows from whatever a route (or the AI import's draft) sent as `dimensions`.

    Defensive on every field. The list comes from a jsonb column and, for an import, from a
    model: a body that is not a list is no rows, and an entry that is not an object is skipped
    instead of crashing the form on `.name`. */
export function draftDims(raw: unknown): DraftDim[] {
  if (!Array.isArray(raw)) return [];
  return raw.filter(isRecord).map(x => {
    const n = Number(x.weight);
    return {
      key: typeof x.key === 'string' ? x.key : undefined,
      name: text(x.name),
      weight: String(Number.isFinite(n) ? n : 0),
      description: text(x.description),
      guidance: text(x.guidance),
      source: typeof x.source === 'string' && x.source ? x.source : undefined,
    };
  });
}

/** A rubric route's answer as the editor's state.

    `is_default` is the server's own word for "you have no rubric, this is the shared one";
    `version 0` says the same thing (the default is never stored under an owner, so it has no
    version of its own), and reading both keeps the editor right against a body that carries
    only one of them. */
export function draftOf(config: unknown): RubricDraft {
  const c = isRecord(config) ? config : {};
  return {
    dims: draftDims(c.dimensions),
    rubric: text(c.rubric),
    version: typeof c.version === 'number' && c.version > 0 ? c.version : null,
    isDefault: c.is_default === true || c.version === 0,
  };
}

/* ------------------------------------------------------------------ to the arithmetic */

/** The rows as `lib/rubricMath.ts` reads them: a name and a number. */
export function weighted(dims: readonly DraftDim[]): { name: string; weight: number }[] {
  return dims.map(d => ({ name: d.name, weight: weightOf(d.weight) }));
}

/** The rows after "Normalize to 100%". `normalize` is `rubricMath.normalizeWeights`, handed in
    so this file needs no runtime import; the rule itself stays in that one place. */
export function rescaled(
  dims: readonly DraftDim[],
  normalize: <D extends { weight: number }>(rows: readonly D[]) => D[],
): DraftDim[] {
  return normalize(dims.map(d => ({ ...d, weight: weightOf(d.weight) })))
    .map(d => ({ ...d, weight: String(d.weight) }));
}

/** Which sentence says why a rubric cannot be saved. `sc.mustbe100` takes `{total}`. */
export function problemKey(problem: RubricProblem | undefined): string {
  if (problem === 'no-dimensions') return 'sc.needone';
  if (problem === 'unnamed-dimension') return 'sc.needname';
  return 'sc.mustbe100';
}

/* ------------------------------------------------------------------ to the server */

/** What Save sends. Text goes as typed; `trimmedPayload` is for the one mount that trims.

    `source` is sent back so the marker round-trips: the server would recover it from the key,
    but a save should not depend on being rescued. An absent `key` or `source` is `undefined`
    and so is left out of the JSON, which is what a new row has always sent. */
export function payloadOf(dims: readonly DraftDim[], rubric: string): RubricPayload {
  return {
    dimensions: dims.map(d => ({
      key: d.key,
      name: d.name,
      weight: weightOf(d.weight),
      description: d.description,
      guidance: d.guidance,
      source: d.source,
    })),
    rubric,
  };
}

/** The same body with each dimension's name, description and guidance trimmed. The account's
    editor has always sent it that way and the other two never did; the server strips all
    three fields either way (`scoring.normalize_dimensions`), so the stored rubric is the same.
    Kept so that no mount's request body changed when the three editors became one. */
export function trimmedPayload(payload: RubricPayload): RubricPayload {
  return {
    ...payload,
    dimensions: payload.dimensions.map(d => ({
      ...d,
      name: d.name.trim(),
      description: d.description.trim(),
      guidance: d.guidance.trim(),
    })),
  };
}

/* ------------------------------------------------------------------ who may do what */

/** May the rows be added to, removed and saved?

    Never before a rubric has loaded. Save sends whatever is on screen, so an editor that
    offered it over a form that failed to load would let one press replace a real rubric with
    an empty one (or, in a workspace, with the rubric of the workspace the operator just left).
    The editor fails CLOSED: nothing to press until a load has completed. */
export function canEdit(loaded: boolean, readOnly: boolean): boolean {
  return loaded && !readOnly;
}

/** Is "Reset to default" offered?

    `resettable` is whether the mount gave the editor a way to send `POST /scoring/reset` at
    all. That route asks for the caller's OWN password, so a mount whose caller has none (an
    operator acting on a workspace, the console's default rubric) gives none. And there is
    nothing to reset to while the default is what is already on screen. */
export function canReset(s: { loaded: boolean; readOnly: boolean; resettable: boolean; isDefault: boolean }): boolean {
  return canEdit(s.loaded, s.readOnly) && s.resettable && !s.isDefault;
}

/* ------------------------------------------------------------------ what a mount answers */

/** The answer of a mount's `load` or `save`.

    `dropped` is an answer nobody should see: it belongs to a workspace the operator has since
    left, or the page is already on its way to the sign-in screen. The editor then changes
    nothing and says nothing, which is different from `failed` (say so, in `message`). */
export type RubricAnswer =
  | { state: 'ok'; config: unknown }
  | { state: 'failed'; message: string }
  | { state: 'dropped' };

/** The answer of a mount's `reset`. With no `config` the editor reads the rubric again. */
export type ResetAnswer =
  | { state: 'ok'; config?: unknown }
  | { state: 'failed'; message: string; status: number }
  | { state: 'dropped' };

/** What the reset dialog does with an answer.

    - `done`: close, the rubric was reset.
    - `wrong`: 403 is the password, not the session. Say so beside the field, in the reader's
      language, and keep the dialog open for another try.
    - `leave`: close without a word. A 401 means the page is already showing its sign-in
      screen, and a dialog left open over it would ask for a password nothing can check.
    - `failed`: show the mount's message and keep the dialog open. */
export function resetStep(a: ResetAnswer): 'done' | 'wrong' | 'leave' | 'failed' {
  if (a.state === 'ok') return 'done';
  if (a.state === 'dropped' || a.status === 401) return 'leave';
  return a.status === 403 ? 'wrong' : 'failed';
}
