'use client';
/* ASK THE KB — THE AI SUMMARY SWITCH. One switch per workspace (backend `kb_ask_settings`,
   `GET/PUT /kb/ask/settings`), changed by the workspace owner (or the API key / the superadmin
   acting as the workspace — `canConfigure`), read by every member.

   On (the default): Ask the KB returns a Reply written by AI (the text for the customer),
   Operator steps and the closest passages. Off: no AI is called at all; operators get only the
   passages found in the knowledge base, so nothing an AI wrote reaches a customer from this
   workspace. The switch saves as soon as it is flipped and goes back if the save fails. */

import { useCallback, useEffect, useState } from 'react';
import { toast } from '@/components/ui/Toast';
import { failMessage, STALE, useWs } from '../ctx';

interface Settings { summary_enabled?: boolean; updated_at?: string | null; updated_by?: string | null }

export function AskSummary({ on, gen }: { on: boolean; gen: number }) {
  const ws = useWs();
  const { t } = ws;
  const [state, setState] = useState<'idle' | 'loading' | 'failed'>('idle');
  const [enabled, setEnabled] = useState(true);
  const [by, setBy] = useState<{ at: string | null; who: string | null }>({ at: null, who: null });
  const [busy, setBusy] = useState(false);

  const fill = (s: Settings) => {
    setEnabled(s.summary_enabled !== false);
    setBy({ at: s.updated_at || null, who: s.updated_by || null });
  };

  const load = useCallback(async () => {
    setState('loading');
    const body = await ws.json<Settings>('/kb/ask/settings');
    if (body === STALE) return;
    if (!body || typeof body !== 'object') { setState('failed'); return; }
    setState('idle');
    fill(body);
  }, [ws]);

  useEffect(() => { if (on && ws.ready) void load(); }, [on, gen, ws.ready, load]);

  const flip = async (next: boolean) => {
    const before = enabled;
    setEnabled(next);
    setBusy(true);
    const r = await ws.send<Settings>('PUT', '/kb/ask/settings', { summary_enabled: next });
    setBusy(false);
    if (!r.ok) {
      setEnabled(before);
      toast(failMessage(r, t), 'err');
      return;
    }
    if (r.data && typeof r.data === 'object') fill(r.data);
    toast(t(next ? 'kb.ask.summary.on' : 'kb.ask.summary.off'), 'ok');
  };

  return (
    <div className="card">
      <h3 style={{ margin: 0 }}>{t('kb.ask.summary.heading')}</h3>
      <div className="hint" style={{ marginTop: 6 }}>{t('kb.ask.summary.lead')}</div>
      {state === 'failed' ? <div className="msg err">{t('tkb.loadfail')}</div> : null}
      <label className="inline" style={{ gap: 8, marginTop: 12 }}>
        <input
          type="checkbox" style={{ width: 'auto' }} checked={enabled}
          disabled={state === 'loading' || busy || state === 'failed'}
          onChange={e => void flip(e.target.checked)}
        />
        <span>{t('kb.ask.summary.label')}</span>
        {busy ? <span className="spinner" /> : null}
      </label>
      <div className="hint" style={{ marginTop: 8 }}>
        {t(enabled ? 'kb.ask.summary.state.on' : 'kb.ask.summary.state.off')}
      </div>
      {by.at ? (
        <div className="hint">
          {t('kb.ask.summary.changed', { when: new Date(by.at).toLocaleString(), who: by.who || '—' })}
        </div>
      ) : null}
    </div>
  );
}
