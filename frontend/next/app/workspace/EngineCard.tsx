'use client';
/* ANSWER ENGINE — who writes this workspace's public bot replies (operator only).
   ===============================================================================
   CQ's own knowledge base and model (the default), or another engine — today Briano, an
   insurer's customer-service agent with its own knowledge base. CQ still runs the off switches,
   "talk to a person", the AI disclosure, the hand-over summary and the link / length /
   commitment checks around it (backend `services/chat_engine.py`).

   Superadmin-only at every layer: the routes are `/admin/chat/{tid}/engine*`, called at scope
   'admin' (an `/admin/*` route refuses the act-as header), and the card is mounted only in
   operator mode. The token is write-only: the server answers `token_set` and its last four
   characters, never the token, so the box is always empty and "leave empty" keeps it. */

import { useCallback, useEffect, useRef, useState } from 'react';
import { confirmDialog } from '@/components/ui/Modal';
import { Select } from '@/components/ui/Select';
import { Tip } from '@/components/ui/Tip';
import { toast } from '@/components/ui/Toast';
import { apiGet, apiMessage, apiSend } from '@/lib/session';
import { useWs } from './ctx';
import { EngineTry } from './EngineTry';

const ADMIN = { scope: 'admin' } as const;
const POLICIES = ['handoff', 'withhold', 'allow'] as const;
const HANDOFF_MODES = ['cq', 'engine'] as const;
const LANGS = ['en', 'ka', 'ru'] as const;

interface EngineSettings {
  timeout_s?: number;
  default_locale?: string;
  locale_map?: Record<string, string>;
  commitment_policy?: string;
  handoff_mode?: string;
  allowed_url_hosts?: string[];
  allow_all_links?: boolean;
  handoff_phrases?: string[];
  handoff_tools?: string[];
  metadata_map?: Record<string, string>;
  [k: string]: unknown;
}
interface Engine {
  engine: string;
  enabled: boolean;
  base_url: string | null;
  ws_base_url: string | null;
  provider: string | null;
  token_set: boolean;
  token_hint: string | null;
  settings: EngineSettings;
  updated_at: string | null;
}
interface TestResult {
  ok: boolean; step?: 'rest' | 'websocket'; code?: string; detail?: string; latency_ms?: number;
}

const list = (v: unknown): string[] => (Array.isArray(v) ? v.filter(x => typeof x === 'string') : []);

/** Which engine is saved and whether it answers — the BOT tab folds CQ's own settings by it. */
export interface EngineState { engine: string; enabled: boolean; handoff_mode?: string }

export function EngineCard({ onEngine }: { onEngine?: (s: EngineState) => void } = {}) {
  const ws = useWs();
  const { t, tid } = ws;
  const tidRef = useRef(tid);
  tidRef.current = tid;

  const [cfg, setCfg] = useState<Engine | null>(null);
  // The workspace `cfg` belongs to. The form is shown only while it is the one on screen, so a
  // Save in the moment after a workspace switch cannot write A's settings onto B.
  const [cfgTid, setCfgTid] = useState('');
  const [loadErr, setLoadErr] = useState('');
  const [engine, setEngine] = useState('cq');
  const [enabled, setEnabled] = useState(false);
  const [baseUrl, setBaseUrl] = useState('');
  const [wsUrl, setWsUrl] = useState('');
  const [provider, setProvider] = useState('');
  const [token, setToken] = useState('');
  const [timeout, setTimeoutS] = useState('');
  const [locale, setLocale] = useState('');
  const [localeMap, setLocaleMap] = useState<Record<string, string>>({ en: '', ka: '', ru: '' });
  const [policy, setPolicy] = useState<string>('handoff');
  const [handoffMode, setHandoffMode] = useState<string>('cq');
  const [hosts, setHosts] = useState('');
  const [allLinks, setAllLinks] = useState(false);
  const [phrases, setPhrases] = useState('');
  const [tools, setTools] = useState('');
  const [metaMap, setMetaMap] = useState('token=token');
  const [busy, setBusy] = useState<'' | 'save' | 'test' | 'remove'>('');
  const [msg, setMsg] = useState<{ text: string; kind: '' | 'ok' | 'err' }>({ text: '', kind: '' });

  const fill = useCallback((e: Engine, at: string) => {
    setCfg(e);
    setCfgTid(at);
    const s = e.settings || {};
    setEngine(e.engine || 'cq');
    setEnabled(!!e.enabled);
    setBaseUrl(e.base_url || '');
    setWsUrl(e.ws_base_url || '');
    setProvider(e.provider || '');
    setToken('');
    setTimeoutS(s.timeout_s == null ? '' : String(s.timeout_s));
    setLocale(s.default_locale || '');
    const m = (s.locale_map && typeof s.locale_map === 'object') ? s.locale_map : {};
    setLocaleMap({ en: m.en || '', ka: m.ka || '', ru: m.ru || '' });
    setPolicy(POLICIES.includes(s.commitment_policy as typeof POLICIES[number])
      ? (s.commitment_policy as string) : 'handoff');
    setHandoffMode(s.handoff_mode === 'engine' ? 'engine' : 'cq');
    setHosts(list(s.allowed_url_hosts).join(', '));
    setAllLinks(s.allow_all_links === true);
    setPhrases(list(s.handoff_phrases).join('\n'));
    setTools(list(s.handoff_tools).join(', '));
    const mm = (s.metadata_map && typeof s.metadata_map === 'object') ? s.metadata_map : {};
    setMetaMap(Object.entries(mm).map(([k, v]) => `${k}=${v}`).join('\n'));
    onEngine?.({ engine: e.engine || 'cq', enabled: !!e.enabled && (e.engine || 'cq') !== 'cq',
                handoff_mode: s.handoff_mode === 'engine' ? 'engine' : 'cq' });
  }, [onEngine]);

  const load = useCallback(async () => {
    if (!tid) return;
    const at = tid;
    setLoadErr('');
    try {
      const e = await apiGet<Engine>(`/admin/chat/${encodeURIComponent(at)}/engine`, ADMIN);
      if (tidRef.current !== at) return;          // the operator has moved to another workspace
      fill(e, at);
    } catch (e) {
      if (tidRef.current !== at) return;
      ws.funnel(e);
      setCfg(null);
      setLoadErr(apiMessage(e, t));
    }
  }, [tid, fill, t, ws]);

  useEffect(() => { setMsg({ text: '', kind: '' }); void load(); }, [load]);

  const say = (text: string, kind: 'ok' | 'err') => { setMsg({ text, kind }); toast(text, kind); };

  const body = () => {
    const split = (v: string, sep: RegExp) => v.split(sep).map(x => x.trim()).filter(Boolean);
    const n = parseFloat(timeout);
    const map: Record<string, string> = {};
    LANGS.forEach(l => { const v = localeMap[l].trim(); if (v) map[l] = v; });
    return {
      engine, enabled: engine !== 'cq' && enabled,
      base_url: baseUrl.trim() || null, ws_base_url: wsUrl.trim() || null,
      provider: provider.trim() || null,
      // null keeps the stored token; the box is never pre-filled.
      token: token.trim() ? token.trim() : null,
      settings: {
        // An emptied box is sent as null: back to the default (the server keeps keys not sent).
        timeout_s: Number.isFinite(n) ? n : null,
        default_locale: locale.trim() || null,
        locale_map: map,
        commitment_policy: policy,
        handoff_mode: handoffMode,
        allowed_url_hosts: split(hosts, /[,\s]+/),
        allow_all_links: allLinks,
        handoff_phrases: split(phrases, /\n+/),
        handoff_tools: split(tools, /[,\s]+/),
        metadata_map: Object.fromEntries(split(metaMap, /\n+/).map(l => {
          const i = l.indexOf('=');
          return i < 0 ? [l, l] : [l.slice(0, i).trim(), l.slice(i + 1).trim()];
        })),
      },
    };
  };

  const save = async () => {
    const at = tid;
    setBusy('save'); setMsg({ text: '', kind: '' });
    try {
      const e = await apiSend<Engine>('PUT', `/admin/chat/${encodeURIComponent(at)}/engine`, body(), ADMIN);
      if (tidRef.current !== at) return;
      fill(e, at);
      say(t('eng.saved'), 'ok');
    } catch (e) {
      ws.funnel(e);
      if (tidRef.current === at) say(apiMessage(e, t), 'err');
    } finally {
      setBusy('');
    }
  };

  const test = async () => {
    const at = tid;
    setBusy('test'); setMsg({ text: '', kind: '' });
    try {
      const r = await apiSend<TestResult>('POST', `/admin/chat/${encodeURIComponent(at)}/engine/test`, undefined, ADMIN);
      if (tidRef.current !== at) return;
      if (r.ok) say(t('eng.test.ok', { ms: r.latency_ms ?? 0 }), 'ok');
      else say(t(r.step === 'websocket' ? 'eng.test.fail_ws' : 'eng.test.fail',
                 { detail: r.detail || r.code || '' }), 'err');
    } catch (e) {
      ws.funnel(e);
      if (tidRef.current === at) say(apiMessage(e, t), 'err');
    } finally {
      setBusy('');
    }
  };

  const remove = async () => {
    if (!(await confirmDialog(t('eng.remove.confirm'), { ok: t('eng.remove') }))) return;
    const at = tid;
    setBusy('remove'); setMsg({ text: '', kind: '' });
    try {
      const e = await apiSend<Engine>('DELETE', `/admin/chat/${encodeURIComponent(at)}/engine`, undefined, ADMIN);
      if (tidRef.current !== at) return;
      fill(e, at);
      say(t('eng.removed'), 'ok');
    } catch (e) {
      ws.funnel(e);
      if (tidRef.current === at) say(apiMessage(e, t), 'err');
    } finally {
      setBusy('');
    }
  };

  const briano = engine === 'briano';
  const view = cfg && cfgTid === tid ? cfg : null;
  const live = !!view && view.engine !== 'cq' && view.enabled;
  const pill = live ? 'ready' : 'notinkb';
  const stateText = live ? t('eng.state.live', { engine: 'Briano' })
    : view && view.engine !== 'cq' ? t('eng.state.configured') : t('eng.state.cq');
  const field = (id: string, label: string, value: string, set: (v: string) => void,
                 extra: Record<string, unknown> = {}) => (
    <div key={id}>
      <label htmlFor={id}>{t(label)}</label>
      <input id={id} value={value} spellCheck={false} autoComplete="off"
             onChange={e => set(e.target.value)} {...extra} />
    </div>
  );

  return (
    <div className="card">
      <div className="row" style={{ justifyContent: 'space-between', alignItems: 'flex-start' }}>
        <div style={{ flex: 1 }}>
          <h3 style={{ margin: 0 }}><span>{t('eng.heading')}</span> <Tip text={t('eng.hint')} /></h3>
        </div>
        <span className={`pill ${pill}`} style={{ flex: '0 0 auto', whiteSpace: 'nowrap' }}>
          {view ? stateText : '—'}
        </span>
      </div>
      {loadErr ? <div className="msg err">{loadErr}</div> : null}
      {view ? (
        <>
          <label htmlFor="e_engine" style={{ marginTop: 12 }}>{t('eng.engine')}</label>
          <Select
            id="e_engine" value={engine} onChange={setEngine} ariaLabel={t('eng.engine')}
            options={[{ value: 'cq', label: t('eng.engine.cq') },
                      { value: 'briano', label: t('eng.engine.briano') }]}
          />
          {briano ? (
            <>
              <div className="row" style={{ marginTop: 12 }}>
                {field('e_base', 'eng.base_url', baseUrl, setBaseUrl, { placeholder: 'https://' })}
                {field('e_ws', 'eng.ws_url', wsUrl, setWsUrl, { placeholder: 'wss://' })}
                {field('e_provider', 'eng.provider', provider, setProvider, { placeholder: 'briano' })}
              </div>
              <label htmlFor="e_token">{t('eng.token')}</label>
              <input
                id="e_token" type="password" value={token} autoComplete="new-password" spellCheck={false}
                placeholder={view.token_set
                  ? t('eng.token.saved', { hint: view.token_hint ? `…${view.token_hint}` : '' })
                  : t('eng.token.ph')}
                onChange={e => setToken(e.target.value)}
              />
              <div className="row" style={{ marginTop: 12 }}>
                {field('e_timeout', 'eng.timeout', timeout, setTimeoutS,
                       { type: 'number', min: 5, max: 40, placeholder: '35' })}
                {field('e_locale', 'eng.locale', locale, setLocale, { placeholder: 'en' })}
              </div>
              <div className="row">
                {LANGS.map(l => field(`e_loc_${l}`, `eng.locale.${l}`, localeMap[l],
                  v => setLocaleMap(m => ({ ...m, [l]: v })), { placeholder: locale || 'en' }))}
              </div>
              <label htmlFor="e_handoff" style={{ marginTop: 12 }}>
                <span>{t('eng.handoff')}</span> <Tip text={t('eng.handoff.hint')} />
              </label>
              <Select
                id="e_handoff" value={handoffMode} onChange={setHandoffMode} ariaLabel={t('eng.handoff')}
                options={HANDOFF_MODES.map(m => ({ value: m, label: t('eng.handoff.' + m) }))}
              />
              {handoffMode === 'engine' ? (
                <div className="hint">{t('eng.handoff.engine.note')}</div>
              ) : (
                <>
                  <label htmlFor="e_policy" style={{ marginTop: 12 }}>
                    <span>{t('eng.policy')}</span> <Tip text={t('eng.policy.hint')} />
                  </label>
                  <Select
                    id="e_policy" value={policy} onChange={setPolicy} ariaLabel={t('eng.policy')}
                    options={POLICIES.map(p => ({ value: p, label: t('eng.policy.' + p) }))}
                  />
                </>
              )}
              <label className="inline" style={{ gap: 8, marginTop: 12 }}>
                <input type="checkbox" style={{ width: 'auto' }} checked={allLinks}
                       onChange={e => setAllLinks(e.target.checked)} />
                <span>{t('eng.links_all')}</span><Tip text={t('eng.links_all.hint')} />
              </label>
              {allLinks ? null : (
                <>
                  <label htmlFor="e_hosts" style={{ marginTop: 12 }}>
                    <span>{t('eng.hosts')}</span> <Tip text={t('eng.hosts.hint')} />
                  </label>
                  <input id="e_hosts" value={hosts} spellCheck={false} placeholder="insurer.ge"
                         onChange={e => setHosts(e.target.value)} />
                </>
              )}
              <label htmlFor="e_phrases" style={{ marginTop: 12 }}>
                <span>{t('eng.phrases')}</span> <Tip text={t('eng.phrases.hint')} />
              </label>
              <textarea id="e_phrases" value={phrases} onChange={e => setPhrases(e.target.value)} />
              <label htmlFor="e_tools" style={{ marginTop: 12 }}>{t('eng.tools')}</label>
              <input id="e_tools" value={tools} spellCheck={false} onChange={e => setTools(e.target.value)} />
              <label htmlFor="e_meta" style={{ marginTop: 12 }}>
                <span>{t('eng.meta')}</span> <Tip text={t('eng.meta.hint')} />
              </label>
              <textarea id="e_meta" value={metaMap} spellCheck={false} placeholder="token=token"
                        onChange={e => setMetaMap(e.target.value)} />
              <label className="inline" style={{ gap: 8, marginTop: 14 }}>
                <input type="checkbox" style={{ width: 'auto' }} checked={enabled}
                       onChange={e => setEnabled(e.target.checked)} />
                <span>{t('eng.enabled')}</span><Tip text={t('eng.enabled.hint')} />
              </label>
            </>
          ) : (
            <div className="hint" style={{ marginTop: 8 }}>{t('eng.cq.note')}</div>
          )}
          <div className="actions">
            <button type="button" className="primary" disabled={!!busy} onClick={() => void save()}>
              {busy === 'save' ? <span className="spinner" /> : t('eng.save')}
            </button>
            {briano && view.engine === 'briano' ? (
              <button type="button" className="ghost" disabled={!!busy} onClick={() => void test()}>
                {busy === 'test' ? <span className="spinner" /> : t('eng.test')}
              </button>
            ) : null}
            {view.engine !== 'cq' || view.token_set ? (
              <button type="button" className="ghost" disabled={!!busy} onClick={() => void remove()}>
                {busy === 'remove' ? <span className="spinner" /> : t('eng.remove')}
              </button>
            ) : null}
          </div>
          <div className={`msg${msg.kind ? ' ' + msg.kind : ''}`} aria-live="polite">{msg.text}</div>
          {briano ? <div className="hint">{t('eng.savefirst')}</div> : null}
          {/* The test chat uses the SAVED settings, so it appears once Briano is saved. */}
          {view.engine === 'briano' ? (
            <EngineTry timeoutS={Number(view.settings?.timeout_s) || 35} />
          ) : null}
        </>
      ) : null}
    </div>
  );
}
