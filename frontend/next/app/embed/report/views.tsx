'use client';
/* The report's views: overview tiles and trend, a grouped table (operators, queues, any field),
   the calls list and one call. They only draw what routers/reports.py answers; every number is
   computed on the server. */

import { Fragment, useEffect, useState } from 'react';
import {
  absolute, get, type CallDetail, type CallRow, type Calls, type CrmForm, type GroupRow, type Groups,
  type Params, type Summary,
} from './api';
import { when } from '@/lib/reportTime';
import { scoreNotRun, scoreWhy } from '@/lib/scoreWhy';
import s from './report.module.css';

export type T = (key: string, vars?: Record<string, string | number>) => string;

const TONES = ['polite', 'neutral', 'curt', 'impolite', 'rude', 'aggressive'];
const BAD_TONES = ['impolite', 'rude', 'aggressive'];

export const fmt = (v: number | null | undefined, digits = 1) =>
  (v === null || v === undefined ? '—' : Number(v).toFixed(digits).replace(/\.0+$/, ''));

export function duration(sec: number | null | undefined): string {
  if (sec === null || sec === undefined) return '—';
  const n = Math.round(sec);
  return `${Math.floor(n / 60)}:${String(n % 60).padStart(2, '0')}`;
}

/** Every time in the report, in Tbilisi time (lib/reportTime.ts; manage.tsx imports it from here). */
export { when };

/* A fact-check verdict in the reader's language; the workbench's words for the same four. */
const VERDICT_KEY: Record<string, string> = {
  SUPPORTED: 'fc.supported', PARTIALLY_SUPPORTED: 'wb.fc.partial',
  CONTRADICTED: 'fc.contradicted', NOT_IN_KB: 'fc.notinkb',
};
const verdictText = (v: string, t: T) => (VERDICT_KEY[v] ? t(VERDICT_KEY[v]) : v);

function scoreClass(score: number | null | undefined, weak: number): string {
  if (score === null || score === undefined) return `${s.score} ${s.muted}`;
  return `${s.score} ${score < weak ? s.bad : score >= weak + 15 ? s.good : ''}`;
}

export function delta(now: number | null | undefined, before: number | null | undefined) {
  if (now === null || now === undefined || before === null || before === undefined) return null;
  return Math.round((now - before) * 10) / 10;
}

function Delta({ value }: { value: number | null }) {
  if (value === null) return <span className={s.muted}>—</span>;
  const cls = value > 0 ? s.up : value < 0 ? s.down : s.muted;
  return <span className={cls}>{value > 0 ? '+' : ''}{fmt(value)}</span>;
}

// ---- CSV -----------------------------------------------------------------------------------------
export function downloadCsv(name: string, header: string[], rows: (string | number | null)[][]) {
  const cell = (v: string | number | null) => {
    const text = v === null || v === undefined ? '' : String(v);
    return /[",\n;]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  };
  const body = [header, ...rows].map(r => r.map(cell).join(',')).join('\r\n');
  // BOM: Excel opens UTF-8 (Georgian names) correctly only with it.
  const blob = new Blob(['﻿' + body], { type: 'text/csv;charset=utf-8' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  document.body.appendChild(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 0);
}

// ---- overview ------------------------------------------------------------------------------------
function Tile({ label, value, note, title }: { label: string; value: React.ReactNode; note?: React.ReactNode; title?: string }) {
  return (
    <div className={s.tile} title={title}>
      <div className={s.tileLabel}>{label}</div>
      <div className={s.tileValue}>{value}</div>
      {note ? <div className={s.tileNote}>{note}</div> : null}
    </div>
  );
}

function ToneBars({ title, counts, t }: { title: string; counts: Record<string, number>; t: T }) {
  const total = Object.values(counts).reduce((a, b) => a + b, 0);
  return (
    <div className="card">
      <h3 style={{ marginTop: 0 }}>{title}</h3>
      {total ? (
        <div className={s.bars}>
          {TONES.filter(k => counts[k]).map(k => (
            <div className={s.barRow} key={k}>
              <span>{t('rep.tone.' + k)}</span>
              <div className={s.barTrack}>
                <div className={`${s.barFill} ${BAD_TONES.includes(k) ? s.bad : k === 'polite' ? s.ok : ''}`}
                     style={{ width: `${(100 * counts[k]) / total}%` }} />
              </div>
              <span className={s.num}>{counts[k]}</span>
            </div>
          ))}
        </div>
      ) : <div className={s.muted}>—</div>}
    </div>
  );
}

export function TrendChart({ rows, t }: { rows: GroupRow[]; t: T }) {
  if (!rows.length) return null;
  const W = 800, H = 200, P = 28;
  const maxN = Math.max(1, ...rows.map(r => r.analysed));
  const step = (W - 2 * P) / rows.length;
  const bw = Math.max(2, Math.min(28, step * 0.6));
  const x = (i: number) => P + step * i + step / 2;
  const yN = (n: number) => H - P - ((H - 2 * P) * n) / maxN;
  const yS = (v: number) => H - P - ((H - 2 * P) * v) / 100;
  const pts = rows.map((r, i) => (r.avg_score === null ? null : `${x(i)},${yS(r.avg_score)}`))
    .filter(Boolean).join(' ');
  return (
    <div className="card">
      <h3 style={{ marginTop: 0 }}>{t('rep.trend')}</h3>
      <svg className={s.chart} viewBox={`0 0 ${W} ${H}`} role="img" aria-label={t('rep.trend')}>
        <line x1={P} x2={W - P} y1={H - P} y2={H - P} stroke="var(--hairline)" />
        {[50, 100].map(v => (
          <g key={v}>
            <line x1={P} x2={W - P} y1={yS(v)} y2={yS(v)} stroke="var(--hairline)" strokeDasharray="3 4" />
            <text x={W - P + 4} y={yS(v) + 4} fontSize="10" fill="var(--muted)">{v}</text>
          </g>
        ))}
        {rows.map((r, i) => (
          <rect key={r.key || i} x={x(i) - bw / 2} y={yN(r.analysed)} width={bw}
                height={H - P - yN(r.analysed)} fill="color-mix(in oklab, var(--beam) 55%, transparent)" rx="2">
            <title>{`${r.key}: ${r.analysed} · ${fmt(r.avg_score)}`}</title>
          </rect>
        ))}
        {pts ? <polyline points={pts} fill="none" stroke="var(--ok)" strokeWidth="2" /> : null}
        {rows.map((r, i) => (r.avg_score === null ? null
          : <circle key={`p${i}`} cx={x(i)} cy={yS(r.avg_score)} r="3" fill="var(--ok)" />))}
        {rows.length <= 31 ? rows.map((r, i) => (i % Math.ceil(rows.length / 10) === 0 ? (
          <text key={`l${i}`} x={x(i)} y={H - 8} fontSize="10" textAnchor="middle" fill="var(--muted)">
            {(r.key || '').slice(5)}
          </text>
        ) : null)) : null}
      </svg>
      <div className={s.legend}>
        <span><i className={s.swatch} style={{ background: 'color-mix(in oklab, var(--beam) 55%, transparent)' }} />{t('rep.trend.calls')}</span>
        <span><i className={s.swatch} style={{ background: 'var(--ok)' }} />{t('rep.trend.score')}</span>
      </div>
    </div>
  );
}

export function Overview({ params, t, weak, reload }: { params: Params; t: T; weak: number; reload: number }) {
  const [sum, setSum] = useState<Summary | null>(null);
  const [days, setDays] = useState<GroupRow[]>([]);
  const [err, setErr] = useState('');
  useEffect(() => {
    let live = true;
    setErr('');
    Promise.all([get<Summary>('/reports/summary', params),
                 get<Groups>('/reports/groups', { ...params, by: 'day' })])
      .then(([a, b]) => { if (live) { setSum(a); setDays(b.rows); } })
      .catch(() => { if (live) setErr(t('rep.err.load')); });
    return () => { live = false; };
  }, [params, t, reload]);
  if (err) return <div className="msg err">{err}</div>;
  if (!sum) return <div className={s.center}>{t('rep.loading')}</div>;
  const share = sum.calls ? Math.round((100 * sum.calls_analysed) / sum.calls) : null;
  const d = delta(sum.avg_score, sum.previous.avg_score);
  return (
    <>
      <div className={s.tiles}>
        <Tile label={t('rep.k.calls')} value={sum.calls} title={t('rep.k.calls.hint')} />
        <Tile label={t('rep.k.analysed')} value={sum.analysed}
              note={share !== null ? t('rep.k.share', { pct: share }) : undefined} />
        <Tile label={t('rep.k.avg')} value={<span className={scoreClass(sum.avg_score, weak)}>{fmt(sum.avg_score)}</span>}
              note={d === null ? t('rep.k.noprev') : <span>{t('rep.k.prev', { delta: (d > 0 ? '+' : '') + fmt(d) })}</span>} />
        <Tile label={t('rep.k.weak')} value={sum.weak} note={t('rep.k.weak.hint', { n: fmt(weak, 0) })} />
        <Tile label={t('rep.k.rude')} value={sum.rude} />
        <Tile label={t('rep.k.politeness')} value={fmt(sum.politeness)} />
        {sum.fact_checked ? <Tile label={t('rep.k.accuracy')} value={fmt(sum.accuracy)} /> : null}
        <Tile label={t('rep.k.duration')} value={duration(sum.avg_duration_s)} />
      </div>
      {sum.analysed ? (
        <>
          <TrendChart rows={days} t={t} />
          <div className={s.split}>
            <ToneBars title={t('rep.tone.agent')} counts={sum.agent_tone} t={t} />
            <ToneBars title={t('rep.tone.customer')} counts={sum.customer_tone} t={t} />
          </div>
        </>
      ) : <div className="card"><div className={s.center}>{t('rep.empty')}</div></div>}
    </>
  );
}

// ---- grouped table -------------------------------------------------------------------------------
export function GroupTable({ by, params, t, weak, title, onPick, csvName, reload }: {
  by: string; params: Params; t: T; weak: number; title: string; csvName: string; reload: number;
  onPick?: (row: GroupRow) => void;
}) {
  const [g, setG] = useState<Groups | null>(null);
  const [err, setErr] = useState('');
  useEffect(() => {
    let live = true;
    setErr('');
    setG(null);
    get<Groups>('/reports/groups', { ...params, by })
      .then(r => { if (live) setG(r); })
      .catch(() => { if (live) setErr(t('rep.err.load')); });
    return () => { live = false; };
  }, [by, params, t, reload]);
  if (err) return <div className="msg err">{err}</div>;
  if (!g) return <div className={s.center}>{t('rep.loading')}</div>;
  const dims = g.dimensions.slice(0, 8);
  const label = (r: GroupRow) => r.label || r.key || t('rep.f.none');
  const csv = () => downloadCsv(csvName,
    [title, t('rep.col.calls'), t('rep.col.analysed'), t('rep.col.avg'), t('rep.col.change'),
     t('rep.col.weak'), t('rep.col.rude'), t('rep.col.politeness'), ...dims.map(d => d.name)],
    g.rows.map(r => [label(r), r.calls, r.analysed, r.avg_score, delta(r.avg_score, r.prev_avg_score),
                     r.weak, r.rude, r.politeness, ...dims.map(d => r.dimensions[d.key] ?? null)]));
  return (
    <div className="card">
      <div className={s.toolbar}>
        <h3 style={{ margin: 0 }}>{title}</h3>
        <button type="button" className="ghost" disabled={!g.rows.length} onClick={csv}>{t('rep.csv')}</button>
      </div>
      {g.rows.length ? (
        <div className={s.tableWrap}>
          <table className={s.table}>
            <thead>
              <tr>
                <th>{title}</th>
                <th className={s.num}>{t('rep.col.calls')}</th>
                <th className={s.num}>{t('rep.col.analysed')}</th>
                <th className={s.num}>{t('rep.col.avg')}</th>
                <th className={s.num}>{t('rep.col.change')}</th>
                <th className={s.num}>{t('rep.col.weak')}</th>
                <th className={s.num}>{t('rep.col.rude')}</th>
                <th className={s.num}>{t('rep.col.politeness')}</th>
                {dims.map(d => <th key={d.key} className={s.num} title={d.name}>{d.name}</th>)}
              </tr>
            </thead>
            <tbody>
              {g.rows.map((r, i) => (
                <tr key={`${r.key}-${i}`} className={onPick && r.analysed ? s.click : undefined}
                    onClick={onPick && r.analysed ? () => onPick(r) : undefined}>
                  <td>{label(r)}</td>
                  <td className={s.num}>{r.calls || '—'}</td>
                  <td className={s.num}>{r.analysed}</td>
                  <td className={s.num}><span className={scoreClass(r.avg_score, weak)}>{fmt(r.avg_score)}</span></td>
                  <td className={s.num}><Delta value={delta(r.avg_score, r.prev_avg_score)} /></td>
                  <td className={s.num}>{r.weak}</td>
                  <td className={s.num}>{r.rude}</td>
                  <td className={s.num}>{fmt(r.politeness)}</td>
                  {dims.map(d => (
                    <td key={d.key} className={s.num}>
                      <span className={scoreClass(r.dimensions[d.key] ?? null, weak)}>{fmt(r.dimensions[d.key])}</span>
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <div className={s.center}>{t('rep.empty')}</div>}
    </div>
  );
}

// ---- calls ---------------------------------------------------------------------------------------
const SORTS = ['new', 'old', 'score_asc', 'score_desc'];

export function CallsList({ params, t, weak, onOpen, reload }: {
  params: Params; t: T; weak: number; onOpen: (row: CallRow) => void; reload: number;
}) {
  const [sort, setSort] = useState('new');
  // analysed = the calls CQ analysed; all = every call the tenant's system sent, with its state.
  const [scope, setScope] = useState<'analysed' | 'all'>('analysed');
  const [page, setPage] = useState(1);
  const [data, setData] = useState<Calls | null>(null);
  const [err, setErr] = useState('');
  useEffect(() => { setPage(1); }, [params, sort, scope]);
  useEffect(() => {
    let live = true;
    setErr('');
    get<Calls>('/reports/calls', { ...params, sort, page, scope })
      .then(r => { if (live) setData(r); })
      .catch(() => { if (live) setErr(t('rep.err.load')); });
    return () => { live = false; };
  }, [params, sort, page, scope, t, reload]);
  if (err) return <div className="msg err">{err}</div>;
  if (!data) return <div className={s.center}>{t('rep.loading')}</div>;
  const pages = Math.max(1, Math.ceil(data.total / data.page_size));
  const dir = (d: string | null) => (d === 'in' ? t('rep.dir.in') : d === 'out' ? t('rep.dir.out') : '—');
  const all = scope === 'all';
  const csv = () => downloadCsv('calls.csv',
    [t('rep.col.date'), t('rep.d.ref'), t('rep.col.operator'), t('rep.col.queue'), t('rep.col.direction'),
     t('rep.col.duration'), t('rep.col.score'), t('rep.col.tone'), t('rep.col.customer'),
     ...(all ? [t('rep.col.status')] : [])],
    data.rows.map(r => [when(r.at), r.external_ref, r.operator_name, r.queue_name, dir(r.direction),
                        duration(r.duration_s), r.score, r.agent_tone, r.customer_tone,
                        ...(all ? [t('rep.status.' + r.status)] : [])]));
  return (
    <div className="card">
      <div className={s.toolbar}>
        <h3 style={{ margin: 0 }}>{t('rep.calls.total', { n: data.total })}</h3>
        <div className="inline" style={{ gap: 8, flexWrap: 'wrap' }}>
          <select aria-label={t('rep.scope')} value={scope} style={{ width: 'auto' }}
                  onChange={e => setScope(e.target.value === 'all' ? 'all' : 'analysed')}>
            <option value="analysed">{t('rep.scope.analysed')}</option>
            <option value="all">{t('rep.scope.all')}</option>
          </select>
          <label className={s.muted} htmlFor="rep_sort" style={{ margin: 0 }}>{t('rep.sort')}</label>
          <select id="rep_sort" value={sort} onChange={e => setSort(e.target.value)} style={{ width: 'auto' }}>
            {SORTS.map(o => <option key={o} value={o}>{t('rep.sort.' + o)}</option>)}
          </select>
          <button type="button" className="ghost" disabled={!data.rows.length} onClick={csv}>{t('rep.csv')}</button>
        </div>
      </div>
      {data.rows.length ? (
        <div className={s.tableWrap}>
          <table className={s.table}>
            <thead>
              <tr>
                <th>{t('rep.col.date')}</th><th>{t('rep.col.operator')}</th><th>{t('rep.col.queue')}</th>
                <th>{t('rep.col.direction')}</th><th className={s.num}>{t('rep.col.duration')}</th>
                <th className={s.num}>{t('rep.col.score')}</th><th>{t('rep.col.tone')}</th>
                <th>{t('rep.col.customer')}</th>
                {all ? <th>{t('rep.col.status')}</th> : null}
              </tr>
            </thead>
            <tbody>
              {data.rows.map(r => (
                <tr key={r.id || `ref-${r.external_ref}`} className={r.id ? s.click : undefined}
                    onClick={r.id ? () => onOpen(r) : undefined}>
                  <td style={{ whiteSpace: 'nowrap' }}>{when(r.at)}</td>
                  <td>{r.operator_name || '—'}</td>
                  <td>{r.queue_name || '—'}</td>
                  <td>{dir(r.direction)}</td>
                  <td className={s.num}>{duration(r.duration_s)}</td>
                  <td className={s.num}><span className={scoreClass(r.score, weak)}>{fmt(r.score)}</span></td>
                  <td>{r.agent_tone ? t('rep.tone.' + r.agent_tone) : '—'}</td>
                  <td>{r.customer_tone ? t('rep.tone.' + r.customer_tone) : '—'}</td>
                  {all ? <td className={r.status === 'failed' ? s.warn : r.status === 'analysed' ? undefined : s.muted}>
                    {t('rep.status.' + r.status)}</td> : null}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <div className={s.center}>{t('rep.empty')}</div>}
      {pages > 1 ? (
        <div className={s.pager}>
          <button type="button" className="ghost" disabled={page <= 1} onClick={() => setPage(p => p - 1)}>{t('rep.calls.prev')}</button>
          <span>{t('rep.calls.page', { p: page, n: pages })}</span>
          <button type="button" className="ghost" disabled={page >= pages} onClick={() => setPage(p => p + 1)}>{t('rep.calls.next')}</button>
        </div>
      ) : null}
    </div>
  );
}

// ---- one call ------------------------------------------------------------------------------------
function show(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

/** One filled CRM form: every field of the form that applies to the call, filled or not. */
function CrmCard({ form, t }: { form: CrmForm; t: T }) {
  const text = (v: string | boolean) => (typeof v === 'boolean' ? t(v ? 'crm.yes' : 'crm.no') : v);
  return (
    <div className="card">
      <div className={s.dimTop}>
        <h3 style={{ marginTop: 0 }}>{t('crm.tab')}{form.form ? `: ${form.form}` : ''}</h3>
        <span className={`pill ${form.status === 'approved' ? 'done' : 'pending'}`}>{t('crm.res.status.' + form.status)}</span>
      </div>
      <dl className={`${s.kv} ${s.crm}`}>
        {form.fields.map(f => (
          <Fragment key={f.key}>
            <dt>{f.label}</dt>
            <dd>
              {f.value !== null ? text(f.value)
                : <span className={f.missing ? s.warn : s.muted}>{t(f.external ? 'crm.res.external' : 'crm.res.notsaid')}</span>}
              {f.edited ? <span className={s.muted}> ({t('crm.res.edited')})</span> : null}
              {f.quote ? <div className={s.quote}><q>{f.quote}</q></div> : null}
            </dd>
          </Fragment>
        ))}
      </dl>
    </div>
  );
}

export function CallView({ id, t, weak, onBack }: { id: string; t: T; weak: number; onBack: () => void }) {
  const [c, setC] = useState<CallDetail | null>(null);
  const [err, setErr] = useState('');
  useEffect(() => {
    let live = true;
    get<CallDetail>(`/reports/calls/${encodeURIComponent(id)}`)
      .then(r => { if (live) setC(r); })
      .catch(() => { if (live) setErr(t('rep.err.load')); });
    return () => { live = false; };
  }, [id, t]);
  const who = (role: string | undefined) => t('rep.speaker.' + (role === 'agent' || role === 'customer' ? role : 'unknown'));
  const roles: Record<string, string> = {};
  (c?.tone?.speakers || []).forEach(sp => { roles[sp.speaker] = sp.role; });
  return (
    <>
      <div className={s.detailHead}>
        <button type="button" className="ghost" onClick={onBack}>← {t('rep.d.back')}</button>
        {c ? <span className={scoreClass(c.score, weak)} style={{ fontSize: 22 }}>{fmt(c.score)}</span> : null}
        {c?.weak ? <span className="pill bad">{t('rep.d.weak')}</span> : null}
      </div>
      {err ? <div className="msg err">{err}</div> : null}
      {!c && !err ? <div className={s.center}>{t('rep.loading')}</div> : null}
      {c ? (
        <>
          <div className={s.split}>
            <div className="card">
              <h3 style={{ marginTop: 0 }}>{t('rep.d.meta')}</h3>
              <dl className={s.kv}>
                <dt>{t('rep.col.date')}</dt><dd>{when(c.at)}</dd>
                <dt>{t('rep.d.ref')}</dt><dd>{show(c.meta.external_ref)}</dd>
                <dt>{t('rep.col.operator')}</dt><dd>{show(c.meta.operator_name || c.meta.operator_id)}</dd>
                <dt>{t('rep.col.queue')}</dt><dd>{show(c.meta.queue_name || c.meta.queue)}</dd>
                <dt>{t('rep.col.direction')}</dt>
                <dd>{c.meta.direction === 'in' ? t('rep.dir.in') : c.meta.direction === 'out' ? t('rep.dir.out') : '—'}</dd>
                <dt>{t('rep.col.duration')}</dt><dd>{duration(c.duration_s)}</dd>
                {Object.entries(c.meta.fields || {}).map(([k, v]) => (
                  <Fragment key={k}><dt>{k}</dt><dd>{show(v)}</dd></Fragment>
                ))}
              </dl>
              {c.audio_url ? (
                <audio className={s.audio} controls preload="none" src={absolute(c.audio_url)} />
              ) : <div className="hint">{t('rep.d.audio_gone')}</div>}
            </div>
            <div className="card">
              <h3 style={{ marginTop: 0 }}>{t('rep.d.scorecard')}</h3>
              {(c.scorecard?.dimensions || []).map(d => (
                <div className={s.dim} key={d.key}>
                  <div className={s.dimTop}>
                    <span>{d.name} <span className={s.muted}>· {t('rep.d.weight', { n: fmt(d.weight, 0) })}</span></span>
                    <span className={scoreClass(d.score, weak)}>{d.score === null ? t('rep.d.notscored') : fmt(d.score)}</span>
                  </div>
                  {scoreWhy(d, t) ? <div className={s.dimWhy}>{scoreWhy(d, t)}</div> : null}
                  {scoreNotRun(d) ? <div className={`${s.dimWhy} ${s.muted}`}>{t('rep.d.notrun')}</div> : null}
                </div>
              ))}
              {!c.scorecard?.dimensions?.length ? <div className={s.muted}>—</div> : null}
            </div>
          </div>
          {c.failed_checks?.length ? (
            <div className={`card ${s.failed}`}>
              {c.failed_checks.map(f => (
                <div key={f.check}>
                  {t('rep.d.check_failed', { check: t('rep.check.' + f.check) })}{f.error ? ` ${f.error}` : ''}
                </div>
              ))}
            </div>
          ) : null}
          {c.summary ? (
            <div className="card">
              <h3 style={{ marginTop: 0 }}>{t('rep.check.summary')}</h3>
              {c.summary.text ? <p className={s.dimWhy}>{c.summary.text}</p> : null}
              {([['res.keypoints', c.summary.key_points], ['res.actions', c.summary.action_items]] as const)
                .map(([key, items]) => (items.length ? (
                  <div key={key} className={s.dimWhy}>
                    <b>{t(key)}</b>
                    <ul className={s.points}>{items.map((x, i) => <li key={i}>{x}</li>)}</ul>
                  </div>
                ) : null))}
            </div>
          ) : null}
          {(c.crm || []).map((form, i) => <CrmCard key={i} form={form} t={t} />)}
          {c.tone?.speakers?.length ? (
            <div className="card">
              <h3 style={{ marginTop: 0 }}>{t('rep.d.tone')}</h3>
              {c.tone.summary ? <p className={s.dimWhy}>{c.tone.summary}</p> : null}
              {c.tone.speakers.map(sp => (
                <div className={s.dim} key={sp.speaker}>
                  <div className={s.dimTop}>
                    <span>{who(sp.role)}</span>
                    <span>{sp.overall ? t('rep.tone.' + sp.overall) : '—'} · {fmt(sp.politeness, 0)}</span>
                  </div>
                  {sp.flags?.length ? <div className={s.dimWhy}>{t('rep.d.flags')}: {sp.flags.join(', ')}</div> : null}
                  {sp.rationale ? <div className={s.dimWhy}>{sp.rationale}</div> : null}
                </div>
              ))}
            </div>
          ) : null}
          {c.factcheck && c.factcheck.accuracy_score !== null ? (
            <div className="card">
              <h3 style={{ marginTop: 0 }}>{t('rep.d.fact')} · {t('rep.d.fact.accuracy', { n: fmt(c.factcheck.accuracy_score) })}</h3>
              {c.factcheck.claims.map((cl, i) => (
                <div className={s.dim} key={i}>
                  <div className={s.dimTop}><span>{cl.claim}</span><span className={s.muted}>{verdictText(cl.verdict, t)}</span></div>
                  {cl.rationale ? <div className={s.dimWhy}>{cl.rationale}</div> : null}
                </div>
              ))}
            </div>
          ) : null}
          <div className="card">
            <h3 style={{ marginTop: 0 }}>{t('rep.d.transcript')}</h3>
            {c.segments.length ? c.segments.map((seg, i) => (
              <div className={s.seg} key={i}>
                <span className={s.segWho}>{who(roles[seg.speaker])}{seg.start !== null ? ` · ${duration(seg.start)}` : ''}</span>
                <span>{seg.text}</span>
              </div>
            )) : <div style={{ whiteSpace: 'pre-wrap' }}>{c.transcript || '—'}</div>}
          </div>
        </>
      ) : null}
    </>
  );
}
