/* The embedded report's own API client (docs/REPORTS.md). It never uses CQ's login: the page is
   opened inside a tenant's application with a one-time link, exchanges the link's ticket for a
   read-only session, and sends that session as `X-Report-Token` — held in memory only, so it dies
   with the page. */

import { type ScoreWhy } from '@/lib/scoreWhy';
import { apiBase } from '@/lib/session';

let token = '';

export function setToken(next: string): void {
  token = next;
}

export class ReportApiError extends Error {
  status: number;
  code: string;
  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function read<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let body: { code?: string; detail?: string } = {};
    try { body = await res.json(); } catch { /* not JSON */ }
    throw new ReportApiError(res.status, body.code || '', body.detail || res.statusText);
  }
  return res.json() as Promise<T>;
}

export type Params = Record<string, string | number | boolean | null | undefined>;

export function query(params?: Params): string {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params || {})) {
    if (v === undefined || v === null || v === '' || v === false) continue;
    qs.set(k, v === true ? '1' : String(v));
  }
  const s = qs.toString();
  return s ? `?${s}` : '';
}

export async function get<T>(path: string, params?: Params): Promise<T> {
  return read<T>(await fetch(`${apiBase()}${path}${query(params)}`, {
    headers: { 'X-Report-Token': token },
  }));
}

export async function post<T>(path: string, body?: unknown): Promise<T> {
  return send<T>('POST', path, body);
}

/** A change the link allows (`can_edit`): the widget's settings, rubric, a re-score. */
export async function send<T>(method: 'POST' | 'PUT', path: string, body?: unknown): Promise<T> {
  return read<T>(await fetch(`${apiBase()}${path}`, {
    method,
    headers: { 'Content-Type': 'application/json', ...(token ? { 'X-Report-Token': token } : {}) },
    body: body === undefined ? undefined : JSON.stringify(body),
  }));
}

/** An API-relative URL (the audio link) made absolute for an element's `src`. */
export function absolute(path: string): string {
  return `${apiBase()}${path}`;
}

// ---- the shapes the routes answer ---------------------------------------------------------------
export interface Options {
  lang: 'ka' | 'en' | 'ru'; theme: 'light' | 'dark'; weak_below: number;
  user?: string | null; can_edit?: boolean;
}
export interface Session { token: string; expires_in: number; options: Options; workspace?: string }

export interface Summary {
  calls: number; calls_analysed: number; analysed: number; scored: number;
  avg_score: number | null; weak: number; rude: number; politeness: number | null;
  accuracy: number | null; fact_checked: number; avg_duration_s: number | null;
  previous: { analysed: number; avg_score: number | null; weak: number; calls: number };
  agent_tone: Record<string, number>; customer_tone: Record<string, number>;
  weak_below: number;
}

export interface GroupRow {
  key: string | null; label: string | null; calls: number; analysed: number; scored: number;
  avg_score: number | null; weak: number; rude: number; politeness: number | null;
  accuracy: number | null; avg_duration_s: number | null; prev_avg_score: number | null;
  dimensions: Record<string, number | null>;
}
export interface Groups { by: string; rows: GroupRow[]; dimensions: { key: string; name: string }[] }

/** analysed · in_progress · failed · over_limit · waiting_audio · not_picked */
export type CallStatus = 'analysed' | 'in_progress' | 'failed' | 'over_limit' | 'waiting_audio' | 'not_picked';

export interface CallRow {
  id: string | null; status: CallStatus; at: string; external_ref: string | null; operator_id: string | null;
  operator_name: string | null; queue: string | null; queue_name: string | null;
  direction: string | null; duration_s: number | null; score: number | null; weak: boolean;
  accuracy: number | null; agent_tone: string | null; customer_tone: string | null;
  politeness: number | null; has_audio: boolean;
}
export interface Calls { page: number; page_size: number; total: number; scope?: string; rows: CallRow[] }

export interface Dimension {
  key: string; name: string; score: number | null; weight: number | null;
  rationale?: string | null; evidence?: unknown; source?: string | null;
  why?: ScoreWhy | null;
}
/** A CRM form the AI filled for the call: the reviewer's value where there is one. A yes/no value
    is a boolean, worded here; null = nothing was said (or the tenant's CRM fills it itself). */
export interface CrmForm {
  form: string | null; status: 'draft' | 'approved'; filled_at: string; reviewed_at: string | null;
  fields: { key: string; label: string; value: string | boolean | null; external: boolean;
            missing: boolean; edited: boolean; quote: string | null }[];
}
export interface CallDetail {
  id: string; at: string; language: string | null; duration_s: number | null;
  meta: {
    external_ref: string | null; operator_id: string | null; operator_name: string | null;
    queue: string | null; queue_name: string | null; direction: string | null;
    fields: Record<string, unknown>;
  };
  score: number | null; weak: boolean;
  scorecard: { weighted_total: number | null; dimensions: Dimension[] } | null;
  tone: { summary: string | null; speakers: { speaker: string; role: string; overall: string | null;
          politeness: number | null; flags: string[]; rationale: string | null }[] } | null;
  factcheck: { accuracy_score: number | null; counts: Record<string, number>;
               claims: { claim: string; verdict: string; rationale: string }[] } | null;
  summary?: { text: string; key_points: string[]; action_items: string[] } | null;
  crm?: CrmForm[];
  failed_checks?: { check: string; error: string }[];
  transcript: string;
  segments: { speaker: string; start: number | null; end: number | null; text: string }[];
  audio_url: string | null;
}

export interface FilterOptions {
  operators: { id: string; name: string; n: number }[];
  queues: { id: string; name: string; n: number }[];
  fields: { key: string; values: { value: string; n: number }[] }[];
}

// ---- the widget's own tabs ----------------------------------------------------------------------
export interface Change { at: string; actor: string | null; what: string; detail: Record<string, unknown> }
export interface Settings {
  checks: string[]; mode: string; daily_max: number; audio_days: number; is_default: boolean;
  updated_at: string | null; updated_by: string | null; can_edit: boolean; changes: Change[];
  limits: { checks: string[]; modes: string[]; max_daily: number; min_audio_days: number; max_audio_days: number };
}

export interface RubricDim {
  key?: string | null; name: string; description?: string | null; guidance?: string | null;
  weight: number; source?: string | null;
}
export interface Rubric {
  version: number; dimensions: RubricDim[]; rubric?: string; is_default?: boolean;
  updated_at?: string | null; updated_by?: string | null; can_edit: boolean;
}

export interface RunError { external_ref: string | null; operator: string | null; error: string | null; checks: Record<string, string | null> }
/** Why calls failed: `check` null = the call itself (the transcription), else the check that failed. */
export interface RunReason { check: string | null; error: string; calls: number }
export interface RunDay {
  day: string; calls: number; picked: number; received: number; over_limit: number;
  analysed: number; failed: number; in_progress: number; check_errors: number; missing: number;
  declared: { calls: number; picked: number; received_at: string } | null;
  errors: RunError[]; error_calls: number; reasons: RunReason[];
}
/** What running a day's failed calls again would do (GET /reports/retry), before anyone confirms. */
export interface RetryPlan {
  calls: number; retryable: number; transcribe: number; units: number; cap: number;
  runs: Record<string, number>; cannot: Record<string, number>; reasons: RunReason[];
}
export interface RetryResult {
  calls: number; units: number; retryable: number; remaining: number; skipped: number;
  cannot: Record<string, number>; stopped: string | null;
}
export interface Runs { days: RunDay[]; since: string }

export interface Rescore {
  id: string; name: string | null; status: string; mode: string; created_by: string | null;
  created_at: string | null; finished_at: string | null; calls: number; done: number; failed: number;
}
