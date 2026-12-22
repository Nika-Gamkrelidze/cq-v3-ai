'use client';
import { Fragment, useEffect, useState } from 'react';
import type { JSX } from 'react';
import { apiGet, downloadAuthed } from '@/lib/session';
import { loadOverview } from './Filters';
import { LoadError, NUM } from './listKit';
import { duration, fmt, usageQuery, usd, when } from './logic';
import { MoneySum, Stat, groupLabel } from './parts';
import { featureLabel } from './CallsTable';
import type { FeatureGroupRow, FeatureReport, Overview, RunsReport, TabProps } from './types';

/* Cost by feature: the screen the prices are made from.

   One row per analyser, biggest cost first, each with its share of the bill, what one call
   costs, what one recording costs (the middle recording and the dearest 1 in 20) and what a
   minute of audio costs. Open a row for the features inside it. Below: the same money by where
   the work came from, and the bulk runs (workspace, API, the report's nightly intake and
   rescore) each costed on its own; picking a run narrows every screen of this page to it.

   Every figure is the STORED cost, at the price in force when the call ran. A call with no
   price is not free: the banner says how many there are and which models, and the totals are a
   floor until those prices are entered by hand in Prices & markup. */

const pct = (v: number | null | undefined): string => (v === null || v === undefined ? '—' : `${v.toFixed(v >= 10 ? 0 : 1)}%`);

export default function FeaturesTab({ filters, onFilter, onPrices, t }: TabProps): JSX.Element {
  const [report, setReport] = useState<FeatureReport | null>(null);
  const [runs, setRuns] = useState<RunsReport | null>(null);
  const [overview, setOverview] = useState<Overview | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [attempt, setAttempt] = useState(0);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [exporting, setExporting] = useState<'' | 'features' | 'calls'>('');
  const [exportError, setExportError] = useState<unknown>(null);
  const query = usageQuery(filters);

  useEffect(() => {
    const ac = new AbortController();
    setReport(null); setRuns(null); setOverview(null); setError(null);
    const opts = { scope: 'admin' as const, signal: ac.signal };
    apiGet<FeatureReport>(`/admin/usage/features${query}`, opts).then(setReport, e => {
      if (!ac.signal.aborted) setError(e ?? new Error(''));
    });
    apiGet<RunsReport>(`/admin/usage/runs${query}`, opts).then(setRuns, () => {
      if (!ac.signal.aborted) setRuns({ rows: [], truncated: false, sort: 'recent' });
    });
    loadOverview(query, ac.signal).then(setOverview, () => { /* the other cards still tell the story */ });
    return () => ac.abort();
  }, [query, attempt]);

  const toggle = (g: string) => setOpen(prev => {
    const next = new Set(prev);
    if (next.has(g)) next.delete(g); else next.add(g);
    return next;
  });

  const download = async (what: 'features' | 'calls') => {
    setExporting(what); setExportError(null);
    try {
      await downloadAuthed(`/admin/usage/${what}.csv${query}`,
        what === 'features' ? 'ai-cost-by-feature.csv' : 'ai-usage-calls.csv', { scope: 'admin' });
    } catch (e) { setExportError(e ?? new Error('')); } finally { setExporting(''); }
  };

  if (error !== null) {
    return <div className="card"><LoadError error={error} onRetry={() => setAttempt(n => n + 1)} t={t} /></div>;
  }
  if (!report) return <div className="card"><div className="empty"><span className="spinner" /></div></div>;

  const tot = report.totals;
  const top = report.groups[0]?.cost_usd || 0;
  const originRows = (overview?.by_origin ?? []).filter(r => r.calls > 0);

  return (
    <>
      <div className="card">
        <div className="inline" style={{ justifyContent: 'space-between', flexWrap: 'wrap', gap: 10 }}>
          <div style={{ minWidth: 0 }}>
            <h3 style={{ margin: 0 }}>{t('usage.feat.title')}</h3>
            <p className="hint" style={{ margin: '4px 0 0' }}>{t('usage.feat.lead')}</p>
          </div>
          <div className="actions" style={{ margin: 0 }}>
            <button type="button" className="ghost" disabled={exporting !== ''} onClick={() => download('features')}>
              {t('usage.feat.export')}
            </button>
            <button type="button" className="ghost" disabled={exporting !== ''} onClick={() => download('calls')}>
              {t('usage.feat.exportcalls')}
            </button>
          </div>
        </div>
        {exportError !== null ? <div style={{ marginTop: 8 }}><LoadError error={exportError} onRetry={() => setExportError(null)} t={t} /></div> : null}

        {tot.unpriced_calls ? (
          <p className="msg warn" style={{ marginTop: 12 }}>
            {t('usage.feat.floor', {
              n: fmt(tot.unpriced_calls), total: fmt(tot.calls),
              models: report.unpriced_models.slice(0, 5).map(m => `${m.provider} / ${m.model}`).join(', ') || '—',
            })}{' '}
            {onPrices ? <button type="button" className="ghost" onClick={onPrices}>{t('um.unpriced.fix')}</button> : null}
          </p>
        ) : null}

        {tot.calls ? (
          <div className="stat-row" style={{ marginTop: 12 }}>
            <Stat label={t('usage.feat.kpi.cost')} value={usd(tot.cost_usd)} />
            <Stat label={t('usage.feat.kpi.billed')} value={usd(tot.billed_usd)} />
            <Stat label={t('usage.feat.kpi.margin')} value={usd(tot.margin_usd)} />
            <Stat label={t('usage.feat.kpi.audio')} value={`${fmt(Math.round(tot.audio_minutes))}`}
              hint={t('usage.feat.kpi.audio.hint', { n: fmt(tot.recordings_transcribed) })} />
            <Stat label={t('usage.feat.kpi.permin')} value={usd(tot.cost_per_audio_minute)}
              hint={t('usage.feat.kpi.permin.hint')} />
            <Stat label={t('usage.feat.kpi.perrec')} value={usd(report.per_recording.median)}
              hint={t('usage.feat.kpi.perrec.hint', {
                n: fmt(report.per_recording.recordings), avg: usd(report.per_recording.avg), p95: usd(report.per_recording.p95),
              })} />
          </div>
        ) : null}
      </div>

      {!tot.calls ? (
        <div className="card"><div className="empty">{t('usage.none.filtered')}</div></div>
      ) : (
        <div className="card">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th scope="col">{t('usage.feat.th.feature')}</th>
                  <th scope="col" style={NUM}>{t('usage.th.calls')}</th>
                  <th scope="col" style={NUM}>{t('um.th.cost')}</th>
                  <th scope="col" style={NUM}>{t('usage.feat.th.share')}</th>
                  <th scope="col" style={NUM}>{t('usage.feat.th.percall')}</th>
                  <th scope="col" style={NUM}>{t('usage.feat.th.perrec')}</th>
                  <th scope="col" style={NUM}>{t('usage.feat.th.p95')}</th>
                  <th scope="col" style={NUM}>{t('usage.feat.th.permin')}</th>
                </tr>
              </thead>
              <tbody>
                {report.groups.map(g => (
                  <GroupRows key={g.group} g={g} top={top} isOpen={open.has(g.group)}
                    onToggle={() => toggle(g.group)} onGroup={() => onFilter({ group: g.group })} t={t} />
                ))}
              </tbody>
            </table>
          </div>
          <p className="hint" style={{ margin: '10px 0 0' }}>{t('usage.feat.note')}</p>
        </div>
      )}

      {originRows.length ? (
        <div className="card">
          <h3 style={{ margin: '0 0 8px' }}>{t('usage.feat.byorigin')}</h3>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th scope="col">{t('usage.th.origin')}</th>
                  <th scope="col" style={NUM}>{t('usage.th.calls')}</th>
                  <th scope="col" style={NUM}>{t('um.th.cost')}</th>
                  <th scope="col" style={NUM}>{t('usage.feat.th.share')}</th>
                </tr>
              </thead>
              <tbody>
                {originRows.map(r => (
                  <tr key={r.origin}>
                    <td>
                      <button type="button" className="linklike" style={{ all: 'unset', cursor: 'pointer', textDecoration: 'underline' }}
                        title={t('usage.feat.filterorigin')} onClick={() => onFilter({ origin: r.origin })}>
                        {t(`usage.origin.${r.origin}`)}
                      </button>
                    </td>
                    <td style={NUM}>{fmt(r.calls)}</td>
                    <td style={NUM}><MoneySum m={r} field="cost_usd" t={t} /></td>
                    <td style={NUM}>{pct(overview && overview.total.cost_usd ? (r.cost_usd / overview.total.cost_usd) * 100 : null)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      <div className="card">
        <h3 style={{ margin: '0 0 4px' }}>{t('usage.feat.runs.title')}</h3>
        <p className="hint" style={{ margin: '0 0 8px' }}>{t('usage.feat.runs.lead')}</p>
        {runs === null ? (
          <div className="empty"><span className="spinner" /></div>
        ) : runs.rows.length === 0 ? (
          <div className="empty">{t('usage.feat.runs.none')}</div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th scope="col">{t('usage.feat.runs.th.run')}</th>
                  <th scope="col">{t('usage.th.origin')}</th>
                  <th scope="col" style={NUM}>{t('usage.feat.runs.th.files')}</th>
                  <th scope="col" style={NUM}>{t('usage.th.calls')}</th>
                  <th scope="col" style={NUM}>{t('um.th.cost')}</th>
                  <th scope="col" style={NUM}>{t('usage.feat.runs.th.perfile')}</th>
                  <th scope="col" style={NUM}>{t('usage.feat.th.permin')}</th>
                </tr>
              </thead>
              <tbody>
                {runs.rows.map(r => (
                  <tr key={r.run_id} aria-selected={filters.run_id === r.run_id || undefined}>
                    <td style={{ minWidth: 0 }}>
                      <button type="button" style={{ all: 'unset', cursor: 'pointer', textDecoration: 'underline' }}
                        title={t('usage.feat.runs.open')}
                        onClick={() => onFilter({ run_id: filters.run_id === r.run_id ? '' : r.run_id, client_id: r.client_id })}>
                        {r.intake_day || r.backfill_day || r.name || r.run_id.slice(0, 8)}
                      </button>
                      <div className="hint">{r.tenant_name || '—'} · {when(r.last_call)}</div>
                    </td>
                    <td>{t(`usage.origin.${r.origin}`)}</td>
                    <td style={NUM}>{fmt(r.files)}</td>
                    <td style={NUM}>{fmt(r.calls)}</td>
                    <td style={NUM}><MoneySum m={r} field="cost_usd" t={t} /></td>
                    <td style={NUM}>{usd(r.cost_per_recording)}</td>
                    <td style={NUM} title={duration(r.audio_seconds)}>{usd(r.cost_per_audio_minute)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {runs?.truncated ? <p className="hint">{t('usage.feat.runs.more')}</p> : null}
      </div>
    </>
  );
}

/** One analyser row with its share bar, and (open) a row per feature inside it. */
function GroupRows({ g, top, isOpen, onToggle, onGroup, t }: {
  g: FeatureGroupRow; top: number; isOpen: boolean; onToggle: () => void; onGroup: () => void;
  t: TabProps['t'];
}): JSX.Element {
  const width = top > 0 ? Math.max(2, (g.cost_usd / top) * 100) : 0;
  const per = g.cost_per_recording;
  return (
    <Fragment>
      <tr>
        <td style={{ minWidth: 180 }}>
          <div className="inline" style={{ gap: 8 }}>
            <button type="button" className="ghost" aria-expanded={isOpen}
              aria-label={t(isOpen ? 'usage.feat.collapse' : 'usage.feat.expand', { name: groupLabel(t, g.group) })}
              onClick={onToggle} style={{ padding: '0 8px' }}>
              {isOpen ? '−' : '+'}
            </button>
            <span style={{ minWidth: 0 }}>
              <b>{g.rank}. {groupLabel(t, g.group)}</b>
              <span style={{ display: 'block', height: 6, marginTop: 4, borderRadius: 3, background: 'var(--line, rgba(128,128,128,.25))' }}
                aria-hidden="true">
                <span style={{ display: 'block', height: '100%', width: `${width}%`, borderRadius: 3, background: 'var(--beam)' }} />
              </span>
            </span>
          </div>
        </td>
        <td style={NUM}>{fmt(g.calls)}</td>
        <td style={NUM}><MoneySum m={g} field="cost_usd" t={t} strong /></td>
        <td style={NUM}>{pct(g.share_pct)}</td>
        <td style={NUM}>{usd(g.avg_cost_per_call)}</td>
        <td style={NUM} title={g.calls_per_recording ? t('usage.feat.callsper', { n: g.calls_per_recording.toFixed(1) }) : undefined}>
          {usd(per?.median)}
        </td>
        <td style={NUM}>{usd(per?.p95)}</td>
        <td style={NUM}>{usd(g.cost_per_audio_minute)}</td>
      </tr>
      {isOpen ? g.features.map(f => (
        <tr key={f.feature} className="sub">
          <td style={{ paddingLeft: 44 }}>
            <button type="button" style={{ all: 'unset', cursor: 'pointer', textDecoration: 'underline' }}
              title={t('usage.feat.filtergroup')} onClick={onGroup}>
              {featureLabel(t, f.feature)}
            </button>
          </td>
          <td style={NUM}>{fmt(f.calls)}</td>
          <td style={NUM}><MoneySum m={{ ...f, calls: f.calls }} field="cost_usd" t={t} /></td>
          <td style={NUM}>{pct(f.share_pct)}</td>
          <td style={NUM}>{usd(f.avg_cost_per_call)}</td>
          <td style={NUM} />
          <td style={NUM} />
          <td style={NUM}>{usd(f.cost_per_audio_minute)}</td>
        </tr>
      )) : null}
    </Fragment>
  );
}
