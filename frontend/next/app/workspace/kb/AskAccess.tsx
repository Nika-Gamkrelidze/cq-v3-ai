'use client';
/* ASK THE KB — ACCESS KEY. The key the workspace's contact-centre server sends to /v1/ask
   (backend/app/routers/kb_ask.py, docs/ASK_THE_KB.md).

   Superadmin only, acting as the workspace (decided 2026-12-01) — the same rule as the console's
   Chat connections, of which this key is one row. The key is shown ONCE, in the dialog after
   Generate / Regenerate; CQ keeps only its hash and this card lists keys by their public id.
   Regenerate keeps the old key working for one day so the contact-centre system can put the new
   one in its settings; "Stop the old key now" is for a key that has leaked. */

import { useCallback, useEffect, useRef, useState, type JSX } from 'react';
import { confirmDialog, showModal } from '@/components/ui/Modal';
import { toast } from '@/components/ui/Toast';
import { copyText } from '@/lib/clipboard';
import { useI18n } from '@/lib/useI18n';
import { failMessage, STALE, useWs } from '../ctx';

interface Key {
  key_id: string;
  created_at: string | null;
  expires_at: string | null;
  revoked_at: string | null;
  last_used_at: string | null;
  live: boolean;
}

interface Access {
  exists: boolean;
  integration_id?: string;
  keys: Key[];
  tenant_id: string;
  base_url: string;
}

interface Made {
  api_key: string;
  regenerated: boolean;
  overlap_days: number;
  tenant_id: string;
  base_url: string;
  warning?: string;
}

const when = (v: string | null) => (v ? new Date(v).toLocaleString() : '—');

export function AskAccess({ on, gen }: { on: boolean; gen: number }) {
  const ws = useWs();
  const { t } = ws;
  const [state, setState] = useState<'idle' | 'loading' | 'failed'>('idle');
  const [a, setA] = useState<Access | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setState('loading');
    const body = await ws.json<Access>('/kb/ask/access');
    if (body === STALE) return;
    if (!body || typeof body !== 'object') { setState('failed'); setA(null); return; }
    setState('idle');
    setA(body);
  }, [ws]);

  useEffect(() => { if (on && ws.ready) void load(); }, [on, gen, ws.ready, load]);

  const live = (a?.keys || []).filter(k => k.live);

  const generate = async () => {
    if (a?.exists && !(await confirmDialog(t('kb.access.regen.confirm'), { ok: t('kb.access.regen'), danger: false }))) return;
    setBusy(true);
    const r = await ws.send<Made>('POST', '/kb/ask/access');
    setBusy(false);
    if (!r.ok || !r.data?.api_key) { toast(failMessage(r, t), 'err'); return; }
    await showModal(close => <Reveal made={r.data!} close={close} />, { maxWidth: '640px' });
    void load();
  };

  const stopOld = async () => {
    if (!(await confirmDialog(t('kb.access.stop.confirm'), { ok: t('kb.access.stop') }))) return;
    const r = await ws.send<{ revoked: number }>('POST', '/kb/ask/access/stop-old');
    if (r.ok) toast(t('kb.access.stopped', { n: r.data?.revoked ?? 0 }), 'ok');
    else toast(failMessage(r, t), 'err');
    void load();
  };

  return (
    <div className="card">
      <div className="inline" style={{ justifyContent: 'space-between' }}>
        <h3 style={{ margin: 0 }}>{t('kb.access.title')}</h3>
        <button type="button" className="ghost" onClick={() => void load()}>{t('btn.refresh')}</button>
      </div>
      <div className="hint" style={{ marginTop: 6 }}>{t('kb.access.lead')}</div>
      <div style={{ marginTop: 14 }}>
        {state === 'loading' ? <div className="empty"><span className="spinner" /></div>
          : state === 'failed' ? <div className="msg err">{t('tkb.loadfail')}</div>
            : a ? (
              <>
                <div>{a.exists ? t('kb.access.on', { n: live.length }) : t('kb.access.off')}</div>
                {a.keys.length ? (
                  <div className="table-wrap" style={{ marginTop: 10 }}>
                    <table>
                      <thead>
                        <tr>
                          <th>{t('kb.access.col.key')}</th>
                          <th>{t('kb.access.col.created')}</th>
                          <th>{t('kb.access.col.used')}</th>
                          <th>{t('kb.access.col.state')}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {a.keys.map(k => (
                          <tr key={k.key_id}>
                            <td><code>cqi_{k.key_id}.••••</code></td>
                            <td>{when(k.created_at)}</td>
                            <td>{when(k.last_used_at)}</td>
                            <td>
                              {k.revoked_at ? t('kb.access.state.stopped')
                                : !k.live ? t('kb.access.state.expired')
                                  : k.expires_at ? t('kb.access.state.until', { at: when(k.expires_at) })
                                    : t('kb.access.state.live')}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : null}
                <div className="actions">
                  {live.length > 1 ? (
                    <button type="button" className="danger" onClick={() => void stopOld()}>{t('kb.access.stop')}</button>
                  ) : null}
                  <button type="button" className="primary" disabled={busy} onClick={() => void generate()}>
                    {busy ? <span className="spinner" /> : null}
                    {a.exists ? t('kb.access.regen') : t('kb.access.gen')}
                  </button>
                </div>
              </>
            ) : null}
      </div>
    </div>
  );
}

/* The key, once. The copy button awaits nothing before `copyText` (see lib/clipboard.ts: the
   synchronous fallback only works inside the click's own gesture). */
function Reveal({ made, close }: { made: Made; close: (v?: unknown) => void }): JSX.Element {
  const { t } = useI18n();
  const input = useRef<HTMLInputElement>(null);
  const mono = 'ui-monospace,SFMono-Regular,Menlo,monospace';
  const copy = (value: string) =>
    copyText(value).then(ok => toast(ok ? t('pb.copied') : t('cred.copyfail'), ok ? 'ok' : 'err'));
  const row = (label: string, value: string) => (
    <div style={{ marginTop: 8 }}>
      <div className="hint">{label}</div>
      <div className="inline" style={{ gap: 8 }}>
        <input readOnly value={value} style={{ fontFamily: mono, flex: 1 }} onFocus={e => e.currentTarget.select()} />
        <button type="button" className="ghost" style={{ flex: '0 0 auto' }} onClick={() => void copy(value)}>{t('pb.copy')}</button>
      </div>
    </div>
  );
  return (
    <>
      <h3 style={{ marginTop: 0 }}>{t('kb.access.reveal.title')}</h3>
      <div style={{ marginTop: 8 }}>
        <div className="hint">{t('kb.access.reveal.key')}</div>
        <div className="inline" style={{ gap: 8 }}>
          <input ref={input} readOnly value={made.api_key} style={{ fontFamily: mono, flex: 1 }} onFocus={e => e.currentTarget.select()} />
          <button
            type="button" className="ghost" style={{ flex: '0 0 auto' }}
            onClick={() => { input.current?.select(); void copy(made.api_key); }}
          >{t('pb.copy')}</button>
        </div>
      </div>
      <p className="msg err" style={{ marginTop: 10 }}>{t('kb.access.reveal.once')}</p>
      {made.regenerated ? <p className="hint">{t('kb.access.reveal.overlap')}</p> : null}
      {row(t('kb.access.reveal.base'), made.base_url)}
      {/* No workspace ID row: an Ask the KB key names its one workspace by itself, so the
          contact-centre server keeps two values, not three (2026-12-02). */}
      <p className="hint" style={{ marginTop: 12 }}>{t('kb.access.reveal.where')}</p>
      <div className="actions">
        <button type="button" className="primary" data-autofocus onClick={() => close(true)}>{t('kb.access.reveal.done')}</button>
      </div>
    </>
  );
}
