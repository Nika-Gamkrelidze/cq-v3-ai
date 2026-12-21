'use client';
/* The widget's own tabs (docs/REPORTS.md §5): what arrived each night (Runs), the analysis
   settings (Settings) and the scoring rubric with "score a period again" (Rubric).

   Decided 2026-12-08: every analysis setting lives HERE, not in the tenant's application — the
   tenant's system only picks how many calls a day it sends. Changing anything needs a link the
   tenant's server issued with `can_edit`; everyone else sees the same screens read-only. Every
   change is logged with the person's name the link carried. */

import { Fragment, useEffect, useState } from 'react';
import {
  get, ReportApiError, send, type Change, type Rescore, type RetryPlan, type RetryResult,
  type Rubric, type RubricDim, type RunDay, type Runs, type Settings,
} from './api';
import s from './report.module.css';
import { when, type T } from './views';

function errorText(e: unknown, t: T): string {
  return e instanceof ReportApiError && e.message ? e.message : t('rep.err.load');
}

// ---- Runs ------------------------------------------------------------------------------------------
/** Calls CQ could not analyse, with the reason, and (for an editing link) a way to run them again
    from the stored recordings: nothing is sent from the tenant's system (docs/REPORTS.md §1.5). */
function Problems({ day, t, edit, onChange }: { day: RunDay; t: T; edit: boolean; onChange: () => void }) {
  const [plan, setPlan] = useState<RetryPlan | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);
  const what = (c: string | null) => (c ? t('rep.check.' + c) : t('rep.retry.call'));
  const run = async (body: { days: string[] } | { refs: string[] }) => {
    setBusy(true);
    setNote(null);
    try {
      const r = await send<RetryResult>('POST', '/reports/retry', body);
      const parts = [r.calls ? t('rep.retry.started', { n: r.calls, units: r.units }) : t('rep.retry.nostart')];
      if (r.stopped) parts.push(t('rep.retry.stopped', { n: r.calls, why: r.stopped }));
      if (r.remaining) parts.push(t('rep.retry.more', { m: r.remaining }));
      setNote({ kind: r.stopped ? 'err' : 'ok', text: parts.join(' ') });
      setPlan(null);
      onChange();
    } catch (e) {
      setNote({ kind: 'err', text: errorText(e, t) });
    } finally {
      setBusy(false);
    }
  };
  const ask = async () => {
    setBusy(true);
    setNote(null);
    try {
      setPlan(await get<RetryPlan>('/reports/retry', { days: day.day }));
    } catch (e) {
      setNote({ kind: 'err', text: errorText(e, t) });
    } finally {
      setBusy(false);
    }
  };
  const cannot = plan ? Object.entries(plan.cannot).map(([why, n]) => t('rep.retry.c.' + why, { n })).join('; ') : '';
  return (
    <div className={s.problems}>
      <strong>{t('rep.retry.why')}</strong>
      <ul className={s.reasons}>
        {day.reasons.map((r, i) => (
          <li key={i}><b>{r.calls}</b> <span className={s.muted}>{what(r.check)}:</span> {r.error || '—'}</li>
        ))}
      </ul>
      {edit && !plan ? (
        <button type="button" className="ghost" disabled={busy} onClick={() => void ask()}>{t('rep.retry.start')}</button>
      ) : null}
      {plan ? (
        <div className="msg">
          <div>
            {plan.retryable
              ? t('rep.retry.confirm', { n: Math.min(plan.retryable, plan.cap), day: day.day, units: plan.units })
              : t('rep.retry.none')}
          </div>
          {plan.retryable > plan.cap ? <div>{t('rep.retry.cap', { n: plan.cap })}</div> : null}
          {cannot ? <div className={s.muted}>{t('rep.retry.cannot', { list: cannot })}</div> : null}
          <div className="inline" style={{ gap: 8, marginTop: 8 }}>
            {plan.retryable ? (
              <button type="button" className="primary" disabled={busy} onClick={() => void run({ days: [day.day] })}>
                {t('rep.retry.yes')}
              </button>
            ) : null}
            <button type="button" className="ghost" disabled={busy} onClick={() => setPlan(null)}>{t('rep.res.cancel')}</button>
          </div>
        </div>
      ) : null}
      {note ? <div className={`msg ${note.kind}`}>{note.text}</div> : null}
      <ul className={s.errList}>
        {day.errors.map((e, i) => (
          <li key={i} className={s.errRow}>
            <span>
              <span className={s.muted}>{e.operator || '—'} · {e.external_ref || '—'}: </span>
              {e.error ? e.error.replace(/\s+req_\w+/g, '') : Object.keys(e.checks).map(c => t('rep.check.' + c)).join(', ')}
            </span>
            {edit && e.external_ref ? (
              <button type="button" className="ghost" disabled={busy}
                      onClick={() => void run({ refs: [e.external_ref as string] })}>{t('rep.retry.one')}</button>
            ) : null}
          </li>
        ))}
      </ul>
      {day.error_calls > day.errors.length ? (
        <div className={s.muted} style={{ fontSize: 12 }}>
          {t('rep.retry.shown', { n: day.errors.length, total: day.error_calls })}
        </div>
      ) : null}
    </div>
  );
}

export function RunsView({ t, reload, edit }: { t: T; reload: number; edit: boolean }) {
  const [data, setData] = useState<Runs | null>(null);
  const [err, setErr] = useState('');
  const [open, setOpen] = useState<string | null>(null);
  const [again, setAgain] = useState(0);
  useEffect(() => {
    let live = true;
    setErr('');
    get<Runs>('/reports/runs', { days: 31 })
      .then(r => { if (live) setData(r); })
      .catch(e => { if (live) setErr(errorText(e, t)); });
    return () => { live = false; };
  }, [t, reload, again]);
  if (err) return <div className="msg err">{err}</div>;
  if (!data) return <div className={s.center}>{t('rep.loading')}</div>;
  const cols: [keyof Runs['days'][number], string][] = [
    ['calls', 'rep.runs.calls'], ['picked', 'rep.runs.picked'], ['received', 'rep.runs.received'],
    ['analysed', 'rep.runs.analysed'], ['in_progress', 'rep.runs.in_progress'],
    ['failed', 'rep.runs.failed'], ['over_limit', 'rep.runs.over_limit'], ['missing', 'rep.runs.missing'],
  ];
  return (
    <div className="card">
      <h3 style={{ marginTop: 0 }}>{t('rep.runs.title')}</h3>
      <p className="hint">{t('rep.runs.hint')}</p>
      {data.days.length ? (
        <div className={s.tableWrap}>
          <table className={s.table}>
            <thead>
              <tr>
                <th>{t('rep.runs.day')}</th>
                {cols.map(([k, label]) => <th key={k} className={s.num}>{t(label)}</th>)}
              </tr>
            </thead>
            <tbody>
              {data.days.map(d => {
                const problems = d.errors.length > 0;
                return (
                  <Fragment key={d.day}>
                    <tr className={problems ? s.click : undefined}
                        onClick={problems ? () => setOpen(open === d.day ? null : d.day) : undefined}>
                      <td style={{ whiteSpace: 'nowrap' }}>
                        <div>{d.day}</div>
                        <div className={d.declared ? s.muted : s.warn} style={{ fontSize: 11.5 }}>
                          {d.declared
                            ? t('rep.runs.declared', { calls: d.declared.calls, picked: d.declared.picked,
                                                       at: when(d.declared.received_at) })
                            : t('rep.runs.notsent')}
                        </div>
                        {problems ? (
                          <div style={{ fontSize: 11.5, marginTop: 2 }}>
                            <span className={s.warn}>{open === d.day ? t('rep.retry.hide') : t('rep.retry.open', { n: d.error_calls })}</span>
                          </div>
                        ) : null}
                      </td>
                      {cols.map(([k]) => {
                        const v = Number(d[k] || 0);
                        const bad = v > 0 && (k === 'failed' || k === 'missing' || k === 'over_limit');
                        return <td key={k} className={`${s.num} ${bad ? s.warn : ''}`}>{v || '—'}</td>;
                      })}
                    </tr>
                    {open === d.day ? (
                      <tr>
                        <td colSpan={cols.length + 1}>
                          <Problems day={d} t={t} edit={edit} onChange={() => setAgain(n => n + 1)} />
                        </td>
                      </tr>
                    ) : null}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : <div className={s.center}>{t('rep.runs.empty')}</div>}
    </div>
  );
}

// ---- the change log --------------------------------------------------------------------------------
function changeText(c: Change, t: T): string {
  const d = c.detail || {};
  if (c.what === 'rubric') return t('rep.log.rubric', { v: String(d.version ?? '') });
  if (c.what === 'retry') {
    return t('rep.log.retry', { n: Number(d.calls ?? 0), units: Number(d.units ?? 0) });
  }
  if (c.what === 'rescore') {
    return t('rep.log.rescore', { from: String(d.from ?? ''), to: String(d.to ?? ''), n: Number(d.calls ?? 0) });
  }
  const parts = Object.entries(d).map(([k, v]) => {
    const pair = Array.isArray(v) ? v : [null, v];
    const show = (x: unknown) => (Array.isArray(x) ? x.map(i => t('rep.check.' + i)).join(', ')
      : k === 'mode' ? t('rep.mode.' + String(x) + '.short') : String(x ?? '—'));
    return `${t('rep.set.' + k)}: ${show(pair[0])} → ${show(pair[1])}`;
  });
  return `${t('rep.log.settings')} · ${parts.join('; ')}`;
}

function ChangeLog({ changes, t }: { changes: Change[]; t: T }) {
  if (!changes.length) return null;
  return (
    <div className="card">
      <h3 style={{ marginTop: 0 }}>{t('rep.set.log')}</h3>
      <ul className={s.log}>
        {changes.map((c, i) => (
          <li key={i}><span className={s.muted}>{when(c.at)} · {c.actor || '—'}</span><br />{changeText(c, t)}</li>
        ))}
      </ul>
    </div>
  );
}

// ---- Settings --------------------------------------------------------------------------------------
export function SettingsView({ t }: { t: T }) {
  const [cfg, setCfg] = useState<Settings | null>(null);
  const [checks, setChecks] = useState<string[]>([]);
  const [mode, setMode] = useState('economy');
  const [dailyMax, setDailyMax] = useState('');
  const [audioDays, setAudioDays] = useState('');
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  const adopt = (c: Settings) => {
    setCfg(c); setChecks(c.checks); setMode(c.mode);
    setDailyMax(String(c.daily_max)); setAudioDays(String(c.audio_days));
  };
  useEffect(() => {
    let live = true;
    get<Settings>('/reports/settings')
      .then(c => { if (live) adopt(c); })
      .catch(e => { if (live) setNote({ kind: 'err', text: errorText(e, t) }); });
    return () => { live = false; };
  }, [t]);

  if (!cfg) return note ? <div className="msg err">{note.text}</div> : <div className={s.center}>{t('rep.loading')}</div>;
  const edit = cfg.can_edit;
  const toggle = (c: string) => setChecks(xs => (xs.includes(c) ? xs.filter(x => x !== c) : [...xs, c]));
  const save = async () => {
    setNote(null);
    setBusy(true);
    try {
      const next = await send<Settings>('PUT', '/reports/settings', {
        checks, mode, daily_max: Number(dailyMax), audio_days: Number(audioDays),
      });
      adopt(next);
      setNote({ kind: 'ok', text: t('rep.set.saved') });
    } catch (e) {
      setNote({ kind: 'err', text: errorText(e, t) });
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <div className="card">
        <h3 style={{ marginTop: 0 }}>{t('rep.set.title')}</h3>
        <p className="hint">{t('rep.set.hint')}</p>
        {!edit ? <div className="msg">{t('rep.set.viewonly')}</div> : null}
        <div className={s.form}>
          <div>
            <span className={s.muted} style={{ fontSize: 12 }}>{t('rep.set.checks')}</span>
            <div className={s.checkList}>
              {cfg.limits.checks.map(c => (
                <label key={c}>
                  <input type="checkbox" disabled={!edit} checked={checks.includes(c)} onChange={() => toggle(c)} />
                  {t('rep.check.' + c)}
                </label>
              ))}
            </div>
          </div>
          <div>
            <label className={s.lbl} htmlFor="rs_mode">{t('rep.set.mode')}</label>
            <select id="rs_mode" value={mode} disabled={!edit} onChange={e => setMode(e.target.value)}>
              {cfg.limits.modes.map(m => <option key={m} value={m}>{t('rep.mode.' + m)}</option>)}
            </select>
          </div>
          <div>
            <label className={s.lbl} htmlFor="rs_max">{t('rep.set.daily_max')}</label>
            <input id="rs_max" type="number" min={0} max={cfg.limits.max_daily} value={dailyMax} disabled={!edit}
                   style={{ width: 140 }} onChange={e => setDailyMax(e.target.value)} />
            <div className="hint">{t('rep.set.daily_max.hint')}</div>
          </div>
          <div>
            <label className={s.lbl} htmlFor="rs_days">{t('rep.set.audio_days')}</label>
            <input id="rs_days" type="number" min={cfg.limits.min_audio_days} max={cfg.limits.max_audio_days}
                   value={audioDays} disabled={!edit} style={{ width: 140 }}
                   onChange={e => setAudioDays(e.target.value)} />
            <div className="hint">{t('rep.set.audio_days.hint', { min: cfg.limits.min_audio_days, max: cfg.limits.max_audio_days })}</div>
          </div>
          {edit ? (
            <div className="inline" style={{ gap: 10 }}>
              <button type="button" className="primary" disabled={busy || !checks.length} onClick={() => void save()}>
                {t('rep.set.save')}
              </button>
              {cfg.updated_at ? <span className={s.muted}>{t('rep.set.changed', { at: when(cfg.updated_at), who: cfg.updated_by || '—' })}</span> : null}
            </div>
          ) : null}
          {note ? <div className={`msg ${note.kind}`}>{note.text}</div> : null}
        </div>
      </div>
      <ChangeLog changes={cfg.changes} t={t} />
    </>
  );
}

// ---- Rubric + re-score ----------------------------------------------------------------------------
const tbilisiDay = (d: Date) => new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Tbilisi' }).format(d);

export function RubricView({ t }: { t: T }) {
  const [rub, setRub] = useState<Rubric | null>(null);
  const [dims, setDims] = useState<RubricDim[]>([]);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  useEffect(() => {
    let live = true;
    get<Rubric>('/reports/rubric')
      .then(r => { if (live) { setRub(r); setDims(r.dimensions); } })
      .catch(e => { if (live) setNote({ kind: 'err', text: errorText(e, t) }); });
    return () => { live = false; };
  }, [t]);

  if (!rub) return note ? <div className="msg err">{note.text}</div> : <div className={s.center}>{t('rep.loading')}</div>;
  const edit = rub.can_edit;
  const total = Math.round(dims.reduce((a, d) => a + (Number(d.weight) || 0), 0) * 100) / 100;
  const set = (i: number, patch: Partial<RubricDim>) => setDims(xs => xs.map((d, j) => (j === i ? { ...d, ...patch } : d)));
  const save = async () => {
    setNote(null);
    setBusy(true);
    try {
      const next = await send<Rubric>('PUT', '/reports/rubric', {
        dimensions: dims.map(d => ({ ...d, weight: Number(d.weight) || 0 })), rubric: rub.rubric || '',
      });
      setRub(next); setDims(next.dimensions);
      setNote({ kind: 'ok', text: t('rep.rub.saved', { v: next.version }) });
    } catch (e) {
      setNote({ kind: 'err', text: errorText(e, t) });
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <div className="card">
        <div className={s.toolbar}>
          <h3 style={{ margin: 0 }}>{t('rep.rub.title')}</h3>
          <span className={s.muted}>{rub.is_default ? t('rep.rub.default') : t('rep.rub.version', { v: rub.version })}</span>
        </div>
        <p className="hint">{t('rep.rub.hint')}</p>
        {!edit ? <div className="msg">{t('rep.set.viewonly')}</div> : null}
        {dims.map((d, i) => {
          const measured = !!d.source;
          return (
            <div className={s.dimRow} key={d.key || `new-${i}`}>
              <div>
                <input aria-label={t('rep.rub.name')} value={d.name} disabled={!edit || measured}
                       onChange={e => set(i, { name: e.target.value })} />
                {measured ? <div className="hint">{t('rep.rub.measured')}</div> : (
                  <textarea aria-label={t('rep.rub.guidance')} placeholder={t('rep.rub.guidance')}
                            value={d.guidance || d.description || ''} disabled={!edit}
                            onChange={e => set(i, { guidance: e.target.value })} />
                )}
              </div>
              <div>
                <input type="number" min={0} max={100} step="any" aria-label={t('rep.rub.weight')}
                       value={String(d.weight ?? 0)} disabled={!edit}
                       onChange={e => set(i, { weight: Number(e.target.value) })} />
                <div className="hint">{t('rep.rub.weight')}</div>
              </div>
              {edit && !measured ? (
                <button type="button" className="ghost" onClick={() => setDims(xs => xs.filter((_, j) => j !== i))}>
                  {t('rep.rub.remove')}
                </button>
              ) : <span />}
            </div>
          );
        })}
        <div className="inline" style={{ gap: 12, marginTop: 12, flexWrap: 'wrap' }}>
          <span className={`${s.total} ${Math.abs(total - 100) > 0.5 ? s.warn : ''}`}>{t('rep.rub.total', { n: total })}</span>
          {edit ? (
            <>
              <button type="button" className="ghost"
                      onClick={() => setDims(xs => [...xs, { name: '', guidance: '', weight: 0 }])}>
                {t('rep.rub.add')}
              </button>
              <button type="button" className="primary" onClick={() => void save()}
                      disabled={busy || Math.abs(total - 100) > 0.5 || dims.some(d => !d.name.trim())}>
                {t('rep.set.save')}
              </button>
            </>
          ) : null}
        </div>
        {Math.abs(total - 100) > 0.5 ? <div className="hint">{t('rep.rub.total.bad')}</div> : null}
        {note ? <div className={`msg ${note.kind}`}>{note.text}</div> : null}
      </div>
      <RescoreCard t={t} edit={edit} />
    </>
  );
}

function RescoreCard({ t, edit }: { t: T; edit: boolean }) {
  const [from, setFrom] = useState(tbilisiDay(new Date(Date.now() - 29 * 86400_000)));
  const [to, setTo] = useState(tbilisiDay(new Date()));
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [runs, setRuns] = useState<Rescore[]>([]);
  const [note, setNote] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let live = true;
    get<{ runs: Rescore[] }>('/reports/rescore')
      .then(r => { if (live) setRuns(r.runs); })
      .catch(() => undefined);
    return () => { live = false; };
  }, [tick]);

  const start = async () => {
    setBusy(true);
    setNote(null);
    try {
      const r = await send<{ calls: number; checks_added?: number }>('POST', '/reports/rescore', { from, to });
      const m = r.checks_added || 0;
      setNote({ kind: 'ok', text: m ? t('rep.res.started_fill', { n: r.calls, m }) : t('rep.res.started', { n: r.calls }) });
      setTick(n => n + 1);
    } catch (e) {
      setNote({ kind: 'err', text: errorText(e, t) });
    } finally {
      setBusy(false);
      setAsking(false);
    }
  };
  return (
    <div className="card">
      <h3 style={{ marginTop: 0 }}>{t('rep.res.title')}</h3>
      <p className="hint">{t('rep.res.hint')}</p>
      {edit ? (
        <div className="inline" style={{ gap: 10, flexWrap: 'wrap', alignItems: 'flex-end' }}>
          <div>
            <label className={s.lbl} htmlFor="rr_from">{t('rep.f.from')}</label>
            <input id="rr_from" type="date" value={from} max={to} onChange={e => setFrom(e.target.value)} />
          </div>
          <div>
            <label className={s.lbl} htmlFor="rr_to">{t('rep.f.to')}</label>
            <input id="rr_to" type="date" value={to} min={from} onChange={e => setTo(e.target.value)} />
          </div>
          {!asking ? (
            <button type="button" className="ghost" disabled={busy || !from || !to} onClick={() => setAsking(true)}>
              {t('rep.res.start')}
            </button>
          ) : null}
        </div>
      ) : null}
      {asking ? (
        <div className="msg" style={{ marginTop: 10 }}>
          <div>{t('rep.res.confirm', { from, to })}</div>
          <div className="inline" style={{ gap: 8, marginTop: 8 }}>
            <button type="button" className="primary" disabled={busy} onClick={() => void start()}>{t('rep.res.yes')}</button>
            <button type="button" className="ghost" disabled={busy} onClick={() => setAsking(false)}>{t('rep.res.cancel')}</button>
          </div>
        </div>
      ) : null}
      {note ? <div className={`msg ${note.kind}`}>{note.text}</div> : null}
      {runs.length ? (
        <>
          <h4>{t('rep.res.runs')}</h4>
          <ul className={s.log}>
            {runs.map(r => (
              <li key={r.id}>
                <span className={s.muted}>{r.created_at ? when(r.created_at) : ''} · {r.created_by || '—'} · {t('rep.res.st.' + r.status)}</span><br />
                {t('rep.res.row', { name: r.name || '', done: r.done, calls: r.calls })}
                {r.failed ? <span className={s.warn}> · {t('rep.runs.failed')}: {r.failed}</span> : null}
              </li>
            ))}
          </ul>
        </>
      ) : null}
    </div>
  );
}
