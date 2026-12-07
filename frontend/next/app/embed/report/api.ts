/* The embedded report's own API client (docs/REPORTS.md). It never uses CQ's login: the page is
   opened inside a tenant's application with a one-time link, exchanges the link's ticket for a
   read-only session, and sends that session as `X-Report-Token` — held in memory only, so it dies
   with the page. */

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
  return read<T>(await fetch(`${apiBase()}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...(token ? { 'X-Report-Token': token } : {}) },
    body: body === undefined ? undefined : JSON.stringify(body),
  }));
}

/** An API-relative URL (the audio link) made absolute for an element's `src`. */
export function absolute(path: string): string {
  return `${apiBase()}${path}`;
}

// ---- the shapes the routes answer ---------------------------------------------------------------
export interface Options { lang: 'ka' | 'en' | 'ru'; theme: 'light' | 'dark'; weak_below: number }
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

export interface CallRow {
  id: string; at: string; external_ref: string | null; operator_id: string | null;
  operator_name: string | null; queue: string | null; queue_name: string | null;
  direction: string | null; duration_s: number | null; score: number | null; weak: boolean;
  accuracy: number | null; agent_tone: string | null; customer_tone: string | null;
  politeness: number | null; has_audio: boolean;
}
export interface Calls { page: number; page_size: number; total: number; rows: CallRow[] }

export interface Dimension {
  key: string; name: string; score: number | null; weight: number | null;
  rationale?: string | null; evidence?: unknown; source?: string | null;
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
  transcript: string;
  segments: { speaker: string; start: number | null; end: number | null; text: string }[];
  audio_url: string | null;
}

export interface FilterOptions {
  operators: { id: string; name: string; n: number }[];
  queues: { id: string; name: string; n: number }[];
  fields: { key: string; values: { value: string; n: number }[] }[];
}
