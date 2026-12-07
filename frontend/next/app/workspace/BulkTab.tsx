'use client';
/* BULK ANALYSIS — many calls, the same checks, optionally at the AI provider's batch price.
   ========================================================================================
   backend/app/routers/bulk.py, docs/BULK_ANALYSIS.md. A run is created with its mode and checks,
   then its files are uploaded ONE PER REQUEST (a 200-file multipart body would sit in the API's
   memory whole; one at a time also gives a real progress count), then it is started. cq-worker
   does the rest; this tab polls while a run is open or running.

   Every finished call is an ordinary recording, so "Open" hands it to the Analyse tab exactly as
   History does. Plan units are taken per file as it is added (one for the call, one per check),
   which is why the tab says so before the button rather than after. */

import { useCallback, useEffect, useState } from 'react';
import { confirmDialog } from '@/components/ui/Modal';
import { Tip } from '@/components/ui/Tip';
import { toast } from '@/components/ui/Toast';
import { apiMessage, apiUpload } from '@/lib/session';
import { usePoll } from '@/lib/usePoll';
import { failMessage, SCOPE, STALE, useWs, type T } from './ctx';

type Check = 'factcheck' | 'semantic' | 'summary' | 'crm' | 'score';
const CHECKS: Check[] = ['factcheck', 'semantic', 'summary', 'crm', 'score'];
const MAX_FILES = 200;
const MAX_BYTES = 100 * 1024 * 1024;
const POLL_MS = 10_000;

interface CheckState { status: string; error?: string | null }
interface Item {
  id: string; job_id: string | null; filename: string; size_bytes: number; status: string;
  checks: Record<string, CheckState>; error: string | null; external_ref: string | null;
}
interface Run {
  id: string; name: string | null; mode: 'economy' | 'now'; checks: string[]; status: string;
  created_by: string | null; created_at: string | null; files: number; done: number;
  failed: number; pending: number; cancelled: number;
  items?: Item[]; ai_requests?: { queued: number; in_batch: number; answered: number };
}

function checkLabel(t: T, c: string): string {
  if (c === 'factcheck') return t('wb.tab.factcheck');
  if (c === 'semantic') return t('bk.check.semantic');
  if (c === 'summary') return t('wb.tab.summarise');
  if (c === 'crm') return t('crm.tab');
  return t('wb.tab.score');
}

const mb = (bytes: number) => `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
const when = (v: string | null) => (v ? new Date(v).toLocaleString() : '—');

function statusPill(status: string): string {
  if (status === 'done') return 'ready';
  if (status === 'error') return 'error';
  if (status === 'cancelled') return '';
  return 'processing';
}

export function BulkTab({ on, gen }: { on: boolean; gen: number }) {
  const ws = useWs();
  const { t } = ws;
  const [runs, setRuns] = useState<Run[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [detail, setDetail] = useState<Run | null>(null);

  const [name, setName] = useState('');
  const [mode, setMode] = useState<'economy' | 'now'>('economy');
  const [checks, setChecks] = useState<Set<Check>>(() => new Set(CHECKS));
  const [files, setFiles] = useState<File[]>([]);
  const [notices, setNotices] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState('');
  const [result, setResult] = useState<{ text: string; kind: 'ok' | 'err' } | null>(null);
  // How long the audio of a bulk-analysed call is kept (0 = forever); results always stay.
  const [audioDays, setAudioDays] = useState('');
  const [savedDays, setSavedDays] = useState<number | null>(null);

  const loadDetail = useCallback(async (id: string) => {
    const d = await ws.json<Run>(`/bulk/${id}`);
    if (d === STALE) return;
    setDetail(d && typeof d === 'object' ? d : null);
  }, [ws]);

  const load = useCallback(async () => {
    const r = await ws.json<{ runs: Run[] }>('/bulk?limit=50');
    if (r === STALE) return;
    if (!r || !Array.isArray(r.runs)) { setFailed(true); return; }
    setFailed(false);
    setRuns(r.runs);
    if (open) void loadDetail(open);
  }, [ws, open, loadDetail]);

  useEffect(() => { if (on && ws.ready) void load(); }, [on, gen, ws.ready, load]);

  useEffect(() => {
    if (!on || !ws.ready) return;
    void (async () => {
      const r = await ws.json<{ audio_days: number }>('/bulk/settings');
      if (r === STALE || !r || typeof r !== 'object') return;
      setSavedDays(r.audio_days);
      setAudioDays(String(r.audio_days));
    })();
  }, [on, gen, ws.ready, ws]);

  const saveDays = async () => {
    const n = parseInt(audioDays, 10);
    const r = await ws.send<{ audio_days: number }>('PUT', '/bulk/settings',
      { audio_days: Number.isFinite(n) ? n : -1 });
    if (!r.ok) { toast(r.error, 'err'); return; }
    if (r.data) { setSavedDays(r.data.audio_days); setAudioDays(String(r.data.audio_days)); }
    toast(t('bk.audio.saved'), 'ok');
  };

  const active = (runs || []).some(r => r.status === 'open' || r.status === 'running');
  usePoll(() => { if (on && ws.ready && active) void load(); }, POLL_MS, [on, ws.ready, active, load]);

  if (!ws.ready) return <div className="empty">{t('con.tenant.pick')}</div>;

  const pick = (list: FileList | null) => {
    const out: File[] = [];
    const notes: string[] = [];
    for (const f of Array.from(list || [])) {
      if (f.size > MAX_BYTES) { notes.push(t('bk.files.toobig', { file: f.name })); continue; }
      out.push(f);
    }
    if (out.length > MAX_FILES) {
      out.length = MAX_FILES;
      notes.push(t('bk.files.toomany', { n: MAX_FILES }));
    }
    setFiles(out);
    setNotices(notes);
    setResult(null);
  };

  const toggle = (c: Check) => setChecks(prev => {
    const next = new Set(prev);
    if (next.has(c)) next.delete(c); else next.add(c);
    return next;
  });

  const start = async () => {
    if (!files.length) { setResult({ text: t('bk.nofiles'), kind: 'err' }); return; }
    if (!checks.size) { setResult({ text: t('bk.nochecks'), kind: 'err' }); return; }
    setBusy(true);
    setResult(null);
    const made = await ws.send<Run>('POST', '/bulk', {
      mode, checks: CHECKS.filter(c => checks.has(c)), name: name.trim() || null,
    });
    if (!made.ok || !made.data?.id) {
      setBusy(false);
      setResult({ text: failMessage(made, t), kind: 'err' });
      return;
    }
    const id = made.data.id;
    const notUploaded: string[] = [];
    let uploaded = 0;
    for (let i = 0; i < files.length; i++) {
      setProgress(t('bk.uploading', { done: i + 1, total: files.length }));
      const fd = new FormData();
      fd.append('file', files[i]);
      try {
        await apiUpload(`/bulk/${id}/files`, fd, { scope: SCOPE });
        uploaded++;
      } catch (e) {
        ws.funnel(e);
        notUploaded.push(`${files[i].name} — ${apiMessage(e, t)}`);
      }
    }
    setProgress('');
    if (!uploaded) {
      await ws.send('POST', `/bulk/${id}/cancel`);
      setBusy(false);
      setResult({ text: [t('bk.upload.none'), ...notUploaded].join('\n'), kind: 'err' });
      void load();
      return;
    }
    const started = await ws.send<Run>('POST', `/bulk/${id}/start`);
    setBusy(false);
    if (!started.ok) {
      setResult({ text: failMessage(started, t), kind: 'err' });
    } else {
      toast(t('bk.started', { n: uploaded }), 'ok');
      setFiles([]);
      setNotices([]);
      setName('');
      setResult(notUploaded.length
        ? { text: t('bk.upload.failed', { files: notUploaded.join('; ') }), kind: 'err' }
        : null);
      setOpen(id);
      void loadDetail(id);
    }
    void load();
  };

  const cancel = async (run: Run) => {
    if (!(await confirmDialog(t('bk.cancel.confirm'), { ok: t('bk.cancel'), danger: true }))) return;
    const r = await ws.send('POST', `/bulk/${run.id}/cancel`);
    if (!r.ok) toast(failMessage(r, t), 'err');
    void load();
  };

  const totalBytes = files.reduce((n, f) => n + f.size, 0);

  return (
    <>
      <div className="card">
        <h3 style={{ marginTop: 0 }}>{t('bk.heading')}</h3>
        <div className="hint">{t('bk.lead')}</div>
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>{t('bk.new')}</h3>

        <label className="hint" htmlFor="bk-name">{t('bk.name')}</label>
        <input id="bk-name" value={name} maxLength={200} placeholder={t('bk.name.ph')}
               onChange={e => setName(e.target.value)} disabled={busy} />

        <div style={{ marginTop: 14 }}>
          <div className="hint">{t('bk.mode')}</div>
          {(['economy', 'now'] as const).map(m => (
            <label key={m} className="inline" style={{ gap: 8, marginTop: 6 }}>
              <input type="radio" name="bk-mode" style={{ width: 'auto' }} checked={mode === m}
                     disabled={busy} onChange={() => setMode(m)} />
              <span>{t(`bk.mode.${m}`)}</span>
              <Tip text={t(`bk.mode.${m}.hint`)} />
            </label>
          ))}
        </div>

        <div style={{ marginTop: 14 }}>
          <div className="hint">{t('bk.checks')}</div>
          {CHECKS.map(c => (
            <label key={c} className="inline" style={{ gap: 8, marginTop: 6 }}>
              <input type="checkbox" style={{ width: 'auto' }} checked={checks.has(c)}
                     disabled={busy} onChange={() => toggle(c)} />
              <span>{checkLabel(t, c)}</span>
              {c === 'factcheck' ? <Tip text={t('bk.check.factcheck.nokb')} /> : null}
              {c === 'score' ? <Tip text={t('bk.check.score.after')} /> : null}
            </label>
          ))}
        </div>

        <div style={{ marginTop: 14 }}>
          <div className="hint">{t('bk.files')}</div>
          <input type="file" multiple accept="audio/*,video/*" disabled={busy}
                 aria-label={t('bk.files.pick')}
                 onChange={e => { pick(e.target.files); e.target.value = ''; }} />
          <div className="hint" style={{ marginTop: 6 }}>
            {files.length ? t('bk.files.count', { n: files.length, size: mb(totalBytes) })
              : t('bk.files.limit', { n: MAX_FILES })}
          </div>
          {notices.map(n => <div key={n} className="msg err" style={{ marginTop: 6 }}>{n}</div>)}
        </div>

        <div className="hint" style={{ marginTop: 14 }}>{t('bk.units')}</div>
        {result ? (
          <div className={`msg ${result.kind}`} style={{ marginTop: 10, whiteSpace: 'pre-line' }}>
            {result.text}
          </div>
        ) : null}
        <div className="actions">
          {progress ? <span className="hint">{progress}</span> : null}
          <button type="button" className="primary" disabled={busy} onClick={() => void start()}>
            {busy ? <span className="spinner" /> : null}
            {t('bk.start')}
          </button>
        </div>
      </div>

      <div className="card">
        <div className="inline" style={{ justifyContent: 'space-between' }}>
          <h3 style={{ margin: 0 }}>{t('bk.runs')}</h3>
          <button type="button" className="ghost" onClick={() => void load()}>{t('btn.refresh')}</button>
        </div>
        <div style={{ marginTop: 12 }}>
          {failed ? <div className="msg err">{t('tkb.loadfail')}</div>
            : runs === null ? <div className="empty"><span className="spinner" /></div>
              : !runs.length ? <div className="empty">{t('bk.runs.empty')}</div>
                : (
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th>{t('bk.col.run')}</th>
                          <th>{t('bk.col.mode')}</th>
                          <th>{t('bk.col.checks')}</th>
                          <th>{t('bk.col.progress')}</th>
                          <th>{t('bk.col.status')}</th>
                          <th />
                        </tr>
                      </thead>
                      <tbody>
                        {runs.map(run => (
                          <RunRows key={run.id} t={t} run={run} open={open === run.id}
                                   detail={open === run.id ? detail : null}
                                   onToggle={() => {
                                     const next = open === run.id ? null : run.id;
                                     setOpen(next);
                                     setDetail(null);
                                     if (next) void loadDetail(next);
                                   }}
                                   onCancel={() => void cancel(run)}
                                   onOpenRecording={id => ws.openRecording(id)} />
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
        </div>
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0 }}>{t('bk.audio.title')}</h3>
        <div className="hint" style={{ marginTop: 0 }}>{t('bk.audio.hint')}</div>
        <div className="inline" style={{ gap: 8, marginTop: 10, flexWrap: 'wrap' }}>
          <input type="number" min={0} max={3650} value={audioDays} style={{ width: 120 }}
                 disabled={!ws.canConfigure || savedDays === null} aria-label={t('bk.audio.title')}
                 onChange={e => setAudioDays(e.target.value)} />
          <span>{t('bk.audio.days')}</span>
          {ws.canConfigure ? (
            <button type="button" className="ghost" disabled={savedDays === null
              || String(savedDays) === audioDays} onClick={() => void saveDays()}>
              {t('btn.save')}
            </button>
          ) : null}
        </div>
      </div>
    </>
  );
}

function RunRows({ t, run, open, detail, onToggle, onCancel, onOpenRecording }: {
  t: T; run: Run; open: boolean; detail: Run | null;
  onToggle: () => void; onCancel: () => void; onOpenRecording: (id: string) => void;
}) {
  const live = run.status === 'open' || run.status === 'running';
  const waiting = detail?.ai_requests ? detail.ai_requests.queued + detail.ai_requests.in_batch : 0;
  return (
    <>
      <tr>
        <td>
          <div>{run.name || t('bk.unnamed')}</div>
          <div className="hint">{when(run.created_at)}{run.created_by ? ` · ${run.created_by}` : ''}</div>
        </td>
        <td><span className="chip">{t(`bk.mode.${run.mode}.short`)}</span></td>
        <td>{run.checks.map(c => <span className="chip" key={c}>{checkLabel(t, c)}</span>)}</td>
        <td>
          <div>{t('bk.progress', { done: run.done, files: run.files })}</div>
          {run.failed ? <div className="hint">{t('bk.progress.failed', { n: run.failed })}</div> : null}
        </td>
        <td><span className={`pill ${statusPill(run.status)}`}>{t(`bk.status.${run.status}`)}</span></td>
        <td style={{ whiteSpace: 'nowrap' }}>
          <button type="button" className="ghost" onClick={onToggle}>
            {open ? t('bk.hide') : t('bk.details')}
          </button>
          {live ? <button type="button" className="ghost" onClick={onCancel}>{t('bk.cancel')}</button> : null}
        </td>
      </tr>
      {open ? (
        <tr>
          <td colSpan={6}>
            {!detail ? <div className="empty"><span className="spinner" /></div> : (
              <>
                {run.mode === 'economy' && waiting > 0
                  ? <div className="hint" style={{ marginBottom: 8 }}>{t('bk.batch', { n: waiting })}</div>
                  : null}
                <table>
                  <thead>
                    <tr>
                      <th>{t('bk.col.file')}</th>
                      <th>{t('bk.col.status')}</th>
                      <th>{t('bk.col.checks')}</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {(detail.items || []).map(item => (
                      <tr key={item.id}>
                        <td>
                          <div>{item.filename}</div>
                          {item.error ? <div className="msg err">{item.error}</div> : null}
                        </td>
                        <td><span className={`pill ${statusPill(item.status)}`}>{t(`bk.item.${item.status}`)}</span></td>
                        <td>
                          {run.checks.map(c => {
                            const st = item.checks?.[c];
                            const label = st ? t(`bk.state.${st.status}`) : '—';
                            return (
                              <span className="chip" key={c} title={st?.error || undefined}>
                                {checkLabel(t, c)}: {label}
                              </span>
                            );
                          })}
                        </td>
                        <td>
                          {item.job_id && (item.status === 'done' || item.status === 'checking') ? (
                            <button type="button" className="ghost"
                                    onClick={() => onOpenRecording(item.job_id as string)}>
                              {t('bk.open')}
                            </button>
                          ) : null}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </>
            )}
          </td>
        </tr>
      ) : null}
    </>
  );
}
