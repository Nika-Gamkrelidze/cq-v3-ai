'use client';
/* EMBEDDED CALL REPORT — /embed/report (docs/REPORTS.md).
   =========================================================
   Shown inside a tenant's own application (first: IRAO) in an iframe. The tenant's SERVER asks CQ
   for a one-time link (`POST /v1/reports/links`, workspace API key); the link's ticket rides in the
   URL fragment, so no server or log ever sees it. This page:

     1. takes the ticket from the fragment and removes it from the address at once;
     2. exchanges it for a read-only session (`POST /reports/session`), telling CQ which site it
        is embedded in — CQ refuses a site other than the one the tenant named;
     3. keeps the session in memory only and renews it while open;
     4. tells the parent page its height (`cq-report:height`) so the frame can fit its content.

   No CQ login, no CQ header, no CQ language switch: language and theme come from the link.
   Since 2026-12-08 the widget also holds every analysis setting (Runs, Settings, Rubric tabs —
   manage.tsx); the tenant's application keeps only how many calls a day it sends. A link with
   `can_edit` may change them; everyone else sees them read-only. CQ's console opens the same page
   top-level (no parent) for the superadmin. */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { translate, type Lang } from '@/lib/i18n';
import { get, post, ReportApiError, setToken, type FilterOptions, type Params, type Session } from './api';
import s from './report.module.css';
import { RubricView, RunsView, SettingsView } from './manage';
import { CallsList, CallView, GroupTable, Overview, type T } from './views';

type Tab = 'overview' | 'operators' | 'queues' | 'fields' | 'calls' | 'runs' | 'settings' | 'rubric';
const TABS: Tab[] = ['overview', 'operators', 'queues', 'fields', 'calls', 'runs', 'settings', 'rubric'];
// Tabs that do not read the report filters: the filter bar is hidden on them.
const OWN: Tab[] = ['runs', 'settings', 'rubric'];
const RENEW_MS = 40 * 60 * 1000;

function iso(d: Date): string {
  // Tbilisi calendar day, whatever the viewer's own clock says.
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Tbilisi' }).format(d);
}

function daysAgo(n: number): string {
  return iso(new Date(Date.now() - n * 86400_000));
}

/** Where this page is embedded: the parent's origin, when the browser tells. */
function parentOrigin(): string | null {
  if (typeof window === 'undefined' || window.parent === window) return null;
  const anc = (window.location as Location & { ancestorOrigins?: DOMStringList }).ancestorOrigins;
  if (anc && anc.length) return anc[0];
  try { return document.referrer ? new URL(document.referrer).origin : null; } catch { return null; }
}

export default function EmbeddedReport() {
  const [lang, setLang] = useState<Lang>('ka');
  const t: T = useCallback((k: string, v?: Record<string, string | number>) => translate(lang, k, v), [lang]);
  const [state, setState] = useState<'start' | 'ready' | 'error'>('start');
  const [error, setError] = useState('');
  const [weak, setWeak] = useState(70);
  const [opts, setOpts] = useState<FilterOptions>({ operators: [], queues: [], fields: [] });
  const [tab, setTab] = useState<Tab>('overview');
  const [callId, setCallId] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [edit, setEdit] = useState(false);
  const parent = useRef<string | null>(null);

  // Filters.
  const [from, setFrom] = useState(daysAgo(29));
  const [to, setTo] = useState(daysAgo(0));
  const [operator, setOperator] = useState('');
  const [queue, setQueue] = useState('');
  const [direction, setDirection] = useState('');
  const [field, setField] = useState('');
  const [value, setValue] = useState('');
  const [weakOnly, setWeakOnly] = useState(false);
  const [groupField, setGroupField] = useState('');

  // 1-3: the ticket → a session, renewed while the page is open.
  useEffect(() => {
    parent.current = parentOrigin();
    const ticket = new URLSearchParams(window.location.hash.slice(1)).get('t');
    if (window.location.hash) {
      history.replaceState(null, '', window.location.pathname + window.location.search);
    }
    const fail = (code: string) => {
      setError(['link_expired', 'link_used', 'wrong_parent', 'workspace_inactive'].includes(code)
        ? `rep.err.${code}` : code === 'nolink' ? 'rep.err.nolink' : 'rep.err.load');
      setState('error');
    };
    if (!ticket) { fail('nolink'); return; }
    let timer: ReturnType<typeof setInterval> | undefined;
    post<Session>('/reports/session', { ticket, parent: parent.current })
      .then(sess => {
        setToken(sess.token);
        setEdit(!!sess.options.can_edit);
        setLang(sess.options.lang || 'ka');
        setWeak(Number(sess.options.weak_below) || 70);
        document.documentElement.setAttribute('data-theme', sess.options.theme || 'light');
        document.documentElement.setAttribute('lang', sess.options.lang || 'ka');
        setState('ready');
        timer = setInterval(() => {
          post<Session>('/reports/session/refresh')
            .then(next => setToken(next.token))
            .catch(() => fail('session'));
        }, RENEW_MS);
        return get<FilterOptions>('/reports/options').then(setOpts).catch(() => undefined);
      })
      .catch(e => fail(e instanceof ReportApiError ? e.code : ''));
    return () => { if (timer) clearInterval(timer); };
  }, []);

  // 4: the parent page fits the frame to the report.
  useEffect(() => {
    if (typeof window === 'undefined' || window.parent === window) return;
    const send = () => window.parent.postMessage(
      { type: 'cq-report:height', height: document.documentElement.scrollHeight },
      parent.current || '*');
    const ro = new ResizeObserver(send);
    ro.observe(document.body);
    send();
    return () => ro.disconnect();
  }, [state]);

  const params: Params = useMemo(() => ({
    from, to, operator: operator === '-' ? '' : operator || undefined,
    queue: queue === '-' ? '' : queue || undefined, direction: direction || undefined,
    field: field || undefined, value: field ? value : undefined, weak: weakOnly,
  }), [from, to, operator, queue, direction, field, value, weakOnly]);

  const fieldValues = opts.fields.find(f => f.key === field)?.values || [];
  const pickRange = (n: number) => { setFrom(daysAgo(n - 1)); setTo(daysAgo(0)); };
  const reset = () => {
    pickRange(30); setOperator(''); setQueue(''); setDirection(''); setField(''); setValue('');
    setWeakOnly(false);
  };
  const openCalls = (patch: () => void) => { patch(); setCallId(null); setTab('calls'); };

  if (state === 'start') return <div className={s.center}>{t('rep.loading')}</div>;
  if (state === 'error') {
    return (
      <div className={s.page}>
        <div className="card"><div className={s.center}>{t(error)}</div></div>
      </div>
    );
  }

  return (
    <div className={s.page}>
      <div className={s.head}>
        <h1>{t('rep.title')}</h1>
        <div className="inline" style={{ gap: 6 }}>
          {[7, 30, 90].map(n => (
            <button type="button" key={n} className="ghost" onClick={() => pickRange(n)}>{t('rep.f.days', { n })}</button>
          ))}
        </div>
      </div>

      {!OWN.includes(tab) ? <div className={s.filters}>
        <div className={s.fsmall}>
          <label htmlFor="rf_from">{t('rep.f.from')}</label>
          <input id="rf_from" type="date" value={from} max={to} onChange={e => setFrom(e.target.value)} />
        </div>
        <div className={s.fsmall}>
          <label htmlFor="rf_to">{t('rep.f.to')}</label>
          <input id="rf_to" type="date" value={to} min={from} onChange={e => setTo(e.target.value)} />
        </div>
        <div className={s.fbox}>
          <label htmlFor="rf_op">{t('rep.f.operator')}</label>
          <select id="rf_op" value={operator} onChange={e => setOperator(e.target.value)}>
            <option value="">{t('rep.f.all')}</option>
            {opts.operators.map(o => <option key={o.id} value={o.id}>{o.name}</option>)}
            <option value="-">{t('rep.f.none')}</option>
          </select>
        </div>
        <div className={s.fbox}>
          <label htmlFor="rf_q">{t('rep.f.queue')}</label>
          <select id="rf_q" value={queue} onChange={e => setQueue(e.target.value)}>
            <option value="">{t('rep.f.all')}</option>
            {opts.queues.map(o => <option key={o.id} value={o.id}>{o.name}</option>)}
            <option value="-">{t('rep.f.none')}</option>
          </select>
        </div>
        <div className={s.fsmall}>
          <label htmlFor="rf_dir">{t('rep.f.direction')}</label>
          <select id="rf_dir" value={direction} onChange={e => setDirection(e.target.value)}>
            <option value="">{t('rep.f.all')}</option>
            <option value="in">{t('rep.dir.in')}</option>
            <option value="out">{t('rep.dir.out')}</option>
          </select>
        </div>
        {opts.fields.length ? (
          <>
            <div className={s.fbox}>
              <label htmlFor="rf_field">{t('rep.f.field')}</label>
              <select id="rf_field" value={field} onChange={e => { setField(e.target.value); setValue(''); }}>
                <option value="">—</option>
                {opts.fields.map(f => <option key={f.key} value={f.key}>{f.key}</option>)}
              </select>
            </div>
            {field ? (
              <div className={s.fbox}>
                <label htmlFor="rf_val">{t('rep.f.value')}</label>
                <select id="rf_val" value={value} onChange={e => setValue(e.target.value)}>
                  <option value="">{t('rep.f.none')}</option>
                  {fieldValues.map(v => <option key={v.value} value={v.value}>{v.value}</option>)}
                </select>
              </div>
            ) : null}
          </>
        ) : null}
        <label className={s.check}>
          <input type="checkbox" checked={weakOnly} onChange={e => setWeakOnly(e.target.checked)} />
          {t('rep.f.weak')}
        </label>
        <button type="button" className="ghost" onClick={reset}>{t('rep.f.reset')}</button>
        <button type="button" className="ghost" onClick={() => setReload(n => n + 1)} aria-label={t('rep.retry')}>↻</button>
      </div> : null}

      <div className="tabs">
        {TABS.map(k => (
          <button type="button" key={k} className={`tab${tab === k ? ' active' : ''}`}
                  onClick={() => { setTab(k); setCallId(null); }}>
            {t('rep.tab.' + k)}
          </button>
        ))}
      </div>

      {tab === 'overview' ? <Overview params={params} t={t} weak={weak} reload={reload} /> : null}
      {tab === 'operators' ? (
        <GroupTable by="operator" params={params} t={t} weak={weak} title={t('rep.col.operator')}
                    csvName="operators.csv" reload={reload}
                    onPick={r => openCalls(() => setOperator(r.key === null ? '-' : r.key))} />
      ) : null}
      {tab === 'queues' ? (
        <GroupTable by="queue" params={params} t={t} weak={weak} title={t('rep.col.queue')}
                    csvName="queues.csv" reload={reload}
                    onPick={r => openCalls(() => setQueue(r.key === null ? '-' : r.key))} />
      ) : null}
      {tab === 'fields' ? (
        opts.fields.length ? (
          <>
            <div className={s.filters}>
              <div className={s.fbox}>
                <label htmlFor="rf_group">{t('rep.fields.pick')}</label>
                <select id="rf_group" value={groupField || opts.fields[0].key}
                        onChange={e => setGroupField(e.target.value)}>
                  {opts.fields.map(f => <option key={f.key} value={f.key}>{f.key}</option>)}
                </select>
              </div>
            </div>
            <GroupTable by={`field:${groupField || opts.fields[0].key}`} params={params} t={t} weak={weak}
                        title={groupField || opts.fields[0].key} csvName="fields.csv" reload={reload}
                        onPick={r => openCalls(() => { setField(groupField || opts.fields[0].key); setValue(r.key || ''); })} />
          </>
        ) : <div className="card"><div className={s.center}>{t('rep.fields.none')}</div></div>
      ) : null}
      {tab === 'calls' ? (
        callId ? <CallView id={callId} t={t} weak={weak} onBack={() => setCallId(null)} />
          : <CallsList params={params} t={t} weak={weak} reload={reload}
                       onOpen={r => { if (r.id) { setCallId(r.id); window.scrollTo(0, 0); } }} />
      ) : null}
      {tab === 'runs' ? <RunsView t={t} reload={reload} edit={edit} /> : null}
      {tab === 'settings' ? <SettingsView t={t} /> : null}
      {tab === 'rubric' ? <RubricView t={t} /> : null}
    </div>
  );
}
