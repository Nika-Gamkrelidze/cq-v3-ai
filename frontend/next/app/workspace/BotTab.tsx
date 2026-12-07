'use client';
/* BOT — the workspace's own autopilot configuration.
   =================================================
   Reads/writes `chat_configs` through `/chat/config`, the tenant-scoped mirror of the
   superadmin route, exactly as `/scoring/config` mirrors its admin twin. GET answers the merged
   config plus `is_default` (this workspace has never saved its own bot) and `killed` (the
   operator's kill switch). A 404/405 is NAMED as the server's absence rather than thrown: a
   tenant seeing a dead tab must be told it is the server, not their browser.

   Answer policy, business scope, opening hours and off-topic handling are drawn by
   `components/bot/ScopeCards.tsx` and parsed/serialised by `app/console/logic.ts` — the same
   code the console's Default bot tab uses, so the two forms cannot drift apart. */

import { useCallback, useEffect, useState } from 'react';
import {
  AnswerPolicyField, BusinessScopeField, OffTopicCard, OpeningHoursCard, scopeErrorText,
} from '@/components/bot/ScopeCards';
import { Select } from '@/components/ui/Select';
import { Tip } from '@/components/ui/Tip';
import { toast } from '@/components/ui/Toast';
import { ApiError, apiGet } from '@/lib/session';
import { builtinCopyOf, checkScope, mergeScope, scopeFormFrom, type ScopeForm } from '../console/logic';
import { failMessage, SCOPE, useWs } from './ctx';
import { EngineCard, type EngineState } from './EngineCard';

const LANGS = ['en', 'ka', 'ru'] as const;
type Lang = typeof LANGS[number];
const DISCLOSURE_MODES = ['first', 'always', 'off'] as const;

interface Limits {
  tenant_per_minute?: number; enduser_per_hour?: number;
  answer_tenant_per_minute?: number; answer_enduser_per_hour?: number;
}
interface Settings {
  limits?: Limits;
  escalation_keywords?: string[] | string;
  max_reply_chars?: number;
  /** Legacy: read only as the fallback for `answer_policy`, and dropped on save. */
  allow_general_knowledge?: boolean;
  handoff_summary?: boolean;
  disclosure_mode?: string;
  disclosure?: Record<string, string>;
  chat_model?: string;
  [k: string]: unknown;
}
interface BotConfig {
  autopilot_enabled?: boolean;
  persona?: string | null;
  greeting?: Record<string, string>;
  refusal_copy?: Record<string, string>;
  languages?: string[];
  canned?: unknown[];
  min_score?: number; min_hits?: number; top_k?: number; suggestion_count?: number;
  settings?: Settings;
  /** The engine's own wording per language, shown as placeholders in the copy boxes. */
  builtin_copy?: unknown;
  /** What this workspace's bot runs on when it has no model of its own. */
  chat_model_inherited?: string;
  version?: number | null;
  is_default?: boolean;
  killed?: boolean;
  /** Which engine writes the public replies (GET only): CQ's own settings fold away for Briano. */
  answer_engine?: EngineState;
}

type Trio = Record<Lang, string>;
const blankTrio = (): Trio => ({ en: '', ka: '', ru: '' });

export function BotTab({ on, gen }: { on: boolean; gen: number }) {
  const ws = useWs();
  const { t } = ws;
  const readonly = !ws.canConfigure;

  const [cfg, setCfg] = useState<BotConfig | null>(null);
  const [loadErr, setLoadErr] = useState('');

  const [autopilot, setAutopilot] = useState(false);
  const [persona, setPersona] = useState('');
  const [langs, setLangs] = useState<string[]>([...LANGS]);
  const [greet, setGreet] = useState<Trio>(blankTrio);
  const [refusal, setRefusal] = useState<Trio>(blankTrio);
  const [disc, setDisc] = useState<Trio>(blankTrio);
  const [discMode, setDiscMode] = useState<string>('first');
  const [escalation, setEscalation] = useState('');
  const [minScore, setMinScore] = useState('');
  const [minHits, setMinHits] = useState('');
  const [topK, setTopK] = useState('');
  const [sugg, setSugg] = useState('');
  const [maxChars, setMaxChars] = useState('');
  const [capTenant, setCapTenant] = useState('');
  const [capEnduser, setCapEnduser] = useState('');
  const [capAnsTenant, setCapAnsTenant] = useState('');
  const [capAnsEnduser, setCapAnsEnduser] = useState('');
  // Policy, business scope, hours and off-topic: one sub-form, shared with the console.
  const [botScope, setBotScope] = useState<ScopeForm>(() => scopeFormFrom(null));
  const [handoff, setHandoff] = useState(true);
  const [chatModel, setChatModel] = useState('');

  const [engineState, setEngineState] = useState<EngineState | null>(null);
  // Briano chosen in the Answer engine card: CQ's own answer settings fold away (they still
  // exist and come back as they were when CQ answers again). `engineLive` = Briano answers now.
  const brianoChosen = engineState?.engine === 'briano';
  const engineLive = brianoChosen && !!engineState?.enabled;
  // Only Briano hands chats to a person: CQ's "talk to a person" words are not used then.
  const engineDecides = brianoChosen && engineState?.handoff_mode === 'engine';
  const [needPublic, setNeedPublic] = useState(false);
  const [msg, setMsg] = useState<{ text: string; kind: '' | 'ok' | 'err' }>({ text: '', kind: '' });
  const [saving, setSaving] = useState(false);

  const fill = useCallback((c: BotConfig) => {
    setCfg(c);
    if (c.answer_engine && typeof c.answer_engine === 'object') setEngineState(c.answer_engine);
    const s = (c.settings && typeof c.settings === 'object') ? c.settings : {};
    const g = (c.greeting && typeof c.greeting === 'object') ? c.greeting : {};
    const rf = (c.refusal_copy && typeof c.refusal_copy === 'object') ? c.refusal_copy : {};
    const limits = (s.limits && typeof s.limits === 'object') ? s.limits : {};
    setAutopilot(!!c.autopilot_enabled);
    setPersona(c.persona || '');
    setLangs(Array.isArray(c.languages) && c.languages.length ? c.languages : [...LANGS]);
    setGreet({ en: g.en || '', ka: g.ka || '', ru: g.ru || '' });
    setRefusal({ en: rf.en || '', ka: rf.ka || '', ru: rf.ru || '' });
    const kw = s.escalation_keywords;
    setEscalation(Array.isArray(kw) ? kw.join(', ') : (typeof kw === 'string' ? kw : ''));
    setMinScore(String(c.min_score ?? 0.35));
    setMinHits(String(c.min_hits ?? 1));
    setTopK(String(c.top_k ?? 8));
    setSugg(String(c.suggestion_count ?? 2));
    setMaxChars(String(s.max_reply_chars ?? 1200));
    setCapTenant(limits.tenant_per_minute == null ? '' : String(limits.tenant_per_minute));
    setCapEnduser(limits.enduser_per_hour == null ? '' : String(limits.enduser_per_hour));
    setCapAnsTenant(limits.answer_tenant_per_minute == null ? '' : String(limits.answer_tenant_per_minute));
    setCapAnsEnduser(limits.answer_enduser_per_hour == null ? '' : String(limits.answer_enduser_per_hour));
    // Never defaults to the wider policy: `answer_policy` when it is a known word, else the
    // legacy `allow_general_knowledge === true`, else `kb_only`.
    setBotScope(scopeFormFrom(s));
    setHandoff(s.handoff_summary !== false);
    // The read is merged, so the inherited model shows up here too: only a different value is
    // this workspace's own, and only that one belongs in the box.
    setChatModel(s.chat_model && s.chat_model !== c.chat_model_inherited ? s.chat_model : '');
    // An unknown mode falls back to the engine's own default rather than a blank trigger.
    setDiscMode(DISCLOSURE_MODES.includes(s.disclosure_mode as typeof DISCLOSURE_MODES[number])
      ? (s.disclosure_mode as string) : 'first');
    const d = (s.disclosure && typeof s.disclosure === 'object') ? s.disclosure : {};
    setDisc({
      en: typeof d.en === 'string' ? d.en : '',
      ka: typeof d.ka === 'string' ? d.ka : '',
      ru: typeof d.ru === 'string' ? d.ru : '',
    });
    setNeedPublic(false);
  }, []);

  const load = useCallback(async () => {
    setLoadErr('');
    try {
      const d = await apiGet<BotConfig>('/chat/config', { scope: SCOPE });
      if (!d || typeof d !== 'object') { setLoadErr(t('bot.loadfail')); return; }
      fill(d);
    } catch (e) {
      ws.funnel(e);
      const status = e instanceof ApiError ? e.status : 0;
      setCfg(null);
      setLoadErr(status === 404 || status === 405 ? t('bot.unavailable') : t('bot.loadfail'));
    }
  }, [t, fill, ws]);

  useEffect(() => { if (on && ws.ready) void load(); }, [on, gen, ws.ready, load]);

  const save = async () => {
    setMsg({ text: '', kind: '' });
    setNeedPublic(false);
    if (!langs.length) { setMsg({ text: t('bot.languages.pickone'), kind: 'err' }); return; }
    // Off-topic thresholds and opening hours the server would refuse with a 400 are named here,
    // before the round trip, with the day or field that is wrong.
    const scopeErr = checkScope(botScope);
    if (scopeErr) { setMsg({ text: scopeErrorText(scopeErr, t), kind: 'err' }); return; }
    const greeting: Record<string, string> = {};
    const refusalOut: Record<string, string> = {};
    LANGS.forEach(l => {
      const g = greet[l].trim();
      const r = refusal[l].trim();
      if (g) greeting[l] = g;
      if (r) refusalOut[l] = r;
    });
    // A public bot with no refusal copy in a language it answers in would improvise the most
    // frequently-read sentence in the product. Block it here rather than discover it live.
    if (autopilot && !engineLive) {
      const missing = langs.find(l => !refusalOut[l]);
      if (missing) {
        setMsg({ text: t('bot.refusal.missing', { lang: t('bot.lang.' + missing) }), kind: 'err' });
        return;
      }
    }
    const num = (v: string, dflt: number) => { const n = parseFloat(v); return Number.isFinite(n) ? n : dflt; };
    const optInt = (v: string) => { const n = parseInt(v, 10); return Number.isFinite(n) ? n : undefined; };
    const prev = (cfg && typeof cfg.settings === 'object' && cfg.settings) ? cfg.settings : {};
    const limits: Limits = {};
    if (optInt(capTenant) !== undefined) limits.tenant_per_minute = optInt(capTenant);
    if (optInt(capEnduser) !== undefined) limits.enduser_per_hour = optInt(capEnduser);
    if (optInt(capAnsTenant) !== undefined) limits.answer_tenant_per_minute = optInt(capAnsTenant);
    if (optInt(capAnsEnduser) !== undefined) limits.answer_enduser_per_hour = optInt(capAnsEnduser);
    // Only non-empty strings are sent: to the engine a key that is present but "" means
    // "suppress the disclosure in this language", which is not what clearing a box means here —
    // that asks for the built-in wording back, so the key must be absent.
    const disclosure: Record<string, string> = {};
    LANGS.forEach(l => { const v = disc[l].trim(); if (v) disclosure[l] = v; });

    const body = {
      persona: persona.trim() || null,
      greeting, refusal_copy: refusalOut, languages: langs,
      canned: Array.isArray(cfg?.canned) ? cfg!.canned : [],
      autopilot_enabled: autopilot,
      // `mergeScope` writes answer policy, scope, hours and off-topic, and DROPS the legacy
      // `allow_general_knowledge` that the `...prev` spread would otherwise carry forward.
      settings: mergeScope({
        ...prev,                                   // unknown knobs survive a save
        min_score: num(minScore, 0.35), min_hits: num(minHits, 1),
        top_k: num(topK, 8), suggestion_count: num(sugg, 2),
        max_reply_chars: num(maxChars, 1200),
        escalation_keywords: escalation.split(',').map(x => x.trim()).filter(Boolean),
        handoff_summary: handoff,
        disclosure_mode: DISCLOSURE_MODES.includes(discMode as typeof DISCLOSURE_MODES[number]) ? discMode : 'first',
        disclosure, limits,
        // Empty means "inherit": the key is left out so a later global change still reaches
        // this workspace. The server keeps the operator's value on a customer's save.
        chat_model: chatModel.trim() || undefined,
      }, botScope),
    };

    setSaving(true);
    const r = await ws.send<BotConfig>('PUT', '/chat/config', body);
    setSaving(false);
    // 409 == "no published documents". Explain the reason and point at the fix; a toggle that
    // only fails is the difference between a broken product and one that teaches.
    if (r.status === 409) { setAutopilot(false); setNeedPublic(true); return; }
    if (!r.ok) {
      const text = failMessage(r, t);
      setMsg({ text, kind: 'err' });
      toast(text, 'err');
      return;
    }
    fill(r.data && typeof r.data === 'object' ? r.data : (body as BotConfig));
    setMsg({ text: t('bot.saved'), kind: 'ok' });
    toast(t('bot.saved'), 'ok');
  };

  if (!ws.ready) return <div className="empty">{t('con.tenant.pick')}</div>;

  const killed = !!cfg?.killed;                    // set by the superadmin kill switch
  const statePill = killed ? 'error' : autopilot ? 'ready' : 'notinkb';
  const stateText = killed ? t('bot.state.killed') : autopilot ? t('bot.state.live') : t('bot.state.off');
  const builtin = builtinCopyOf(cfg);

  const trio = (
    label: string,
    value: Trio,
    set: (v: Trio) => void,
    placeholders?: Record<string, string>,
  ) => (
    <div className="row stack-md">
      {LANGS.map(l => (
        <div key={l}>
          <label htmlFor={`${label}_${l}`}>{t('bot.lang.' + l)}</label>
          <textarea
            id={`${label}_${l}`} value={value[l]} disabled={readonly}
            placeholder={placeholders?.[l] || undefined}
            onChange={e => set({ ...value, [l]: e.target.value })}
          />
        </div>
      ))}
    </div>
  );

  const numField = (id: string, label: string, value: string, set: (v: string) => void, extra: Record<string, unknown> = {}) => (
    <div>
      <label htmlFor={id}>{t(label)}</label>
      <input id={id} type="number" value={value} disabled={readonly}
             onChange={e => set(e.target.value)} {...extra} />
    </div>
  );

  // The tab's blocks, composed below in two layouts: CQ answers (everything, as always), or
  // Briano is chosen (what CQ still applies to Briano's replies, then CQ's own settings folded).
  // Who writes the public replies: CQ, or another engine (Briano). Operator only — it holds a
  // third party's token and the routes are superadmin-only.
  const engineCard = ws.operator ? <EngineCard onEngine={setEngineState} /> : null;

  // Autopilot: the one switch that points a model at the public internet.
  const autopilotCard = (
    <div className="card">
      <label className="inline" style={{ gap: 8 }}>
        <input
          type="checkbox" style={{ width: 'auto' }} checked={autopilot} disabled={readonly}
          onChange={e => { setNeedPublic(false); setAutopilot(e.target.checked); }}
        />
        <span>{t('bot.autopilot')}</span><Tip text={t('bot.autopilot.hint')} />
      </label>
      {killed ? <div className="msg err">{t('bot.killed.note')}</div> : null}
      {needPublic ? (
        <div className="msg err">
          <b>{t('bot.needpublic.title')}</b>
          <div style={{ marginTop: 6 }}>{t('bot.needpublic.body')}</div>
          <div className="actions">
            <button type="button" className="ghost" onClick={() => ws.showTab('kb')}>
              {t('bot.needpublic.link')}
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );

  const personaField = (
    <>
      <label htmlFor="b_persona">{t('bot.persona')}</label>
      <textarea
        id="b_persona" placeholder={t('bot.persona.ph')} style={{ minHeight: 90 }}
        value={persona} disabled={readonly} onChange={e => setPersona(e.target.value)}
      />
    </>
  );

  const languagesField = (
    <>
      <h4>{t('bot.languages')}</h4>
      <div className="inline" style={{ gap: 18 }}>
        {LANGS.map(l => (
          <label className="inline" style={{ gap: 6 }} key={l}>
            <input
              type="checkbox" style={{ width: 'auto' }} disabled={readonly}
              checked={langs.includes(l)}
              onChange={e => setLangs(prev => (e.target.checked
                ? [...prev.filter(x => x !== l), l]
                : prev.filter(x => x !== l)))}
            />
            <span>{t('bot.lang.' + l)}</span>
          </label>
        ))}
      </div>
    </>
  );

  const escalationField = (
    <>
      <h3><span>{t('bot.escalation')}</span><Tip text={t('bot.escalation.hint')} /></h3>
      <input
        id="b_escalation" placeholder={t('bot.escalation.ph')} value={escalation}
        disabled={readonly} onChange={e => setEscalation(e.target.value)}
      />
    </>
  );

  const maxCharsField = numField('b_maxchars', 'bot.maxchars', maxChars, setMaxChars, { min: 1 });

  const retrievalFields = (withMax: boolean) => (
    <>
      <h4>{t('bot.retrieval')}</h4>
      <div className="row">
        {numField('b_minscore', 'bot.minscore', minScore, setMinScore, { step: 0.01, min: 0, max: 1 })}
        {numField('b_minhits', 'bot.minhits', minHits, setMinHits, { min: 0 })}
        {numField('b_topk', 'bot.topk', topK, setTopK, { min: 1 })}
        {numField('b_sugg', 'bot.suggestions', sugg, setSugg, { min: 1 })}
        {withMax ? maxCharsField : null}
      </div>
    </>
  );

  const capsFields = (
    <>
      <h4>{t('bot.caps')}</h4>
      <div className="row">
        {numField('b_cap_tenant', 'bot.cap.tenant', capTenant, setCapTenant, { min: 0 })}
        {numField('b_cap_enduser', 'bot.cap.enduser', capEnduser, setCapEnduser, { min: 0 })}
        {numField('b_cap_answer_tenant', 'bot.cap.answer_tenant', capAnsTenant, setCapAnsTenant, { min: 0 })}
        {numField('b_cap_answer_enduser', 'bot.cap.answer_enduser', capAnsEnduser, setCapAnsEnduser, { min: 0 })}
      </div>
      <div className="hint">{t('bot.cap.hint')}</div>
    </>
  );

  const policyFields = (
    <>
      <AnswerPolicyField form={botScope} update={setBotScope} t={t} readonly={readonly} idPrefix="b" />
      <BusinessScopeField form={botScope} update={setBotScope} t={t} readonly={readonly} idPrefix="b" />
    </>
  );

  // The bot's model is billed to our key, so only the operator sees and sets it.
  const chatModelField = ws.operator ? (
    <>
      <label htmlFor="b_chat_model" style={{ marginTop: 14 }}>
        <span>{t('bot.chatmodel')}</span> <Tip text={t('bot.chatmodel.tenant.hint')} />
      </label>
      <input
        id="b_chat_model" value={chatModel} spellCheck={false} autoComplete="off"
        placeholder={cfg?.chat_model_inherited || ''}
        onChange={e => setChatModel(e.target.value)}
      />
    </>
  ) : null;

  const handoffField = (
    <label className="inline" style={{ gap: 8, marginTop: 14 }}>
      <input
        type="checkbox" style={{ width: 'auto' }} checked={handoff} disabled={readonly}
        onChange={e => setHandoff(e.target.checked)}
      />
      <span>{t('bot.handoff')}</span><Tip text={t('bot.handoff.hint')} />
    </label>
  );

  // The disclosure line is appended by code after generation, so it is the one piece of bot copy
  // a customer cannot talk the model out of. Empty text means the built-in wording; "off" is for
  // channels whose own interface already says "bot".
  const disclosureCard = (
    <div className="card">
      <h3><span>{t('bot.disclosure')}</span><Tip text={t('bot.disclosure.hint')} /></h3>
      <label htmlFor="b_disclosure_mode">{t('bot.disclosure.mode')}</label>
      <Select
        id="b_disclosure_mode" value={discMode} onChange={setDiscMode} disabled={readonly}
        ariaLabel={t('bot.disclosure.mode')}
        options={DISCLOSURE_MODES.map(m => ({ value: m, label: t('bot.disclosure.' + m) }))}
      />
      <div style={{ marginTop: 14 }}>{trio('b_disc', disc, setDisc, builtin.disclosure)}</div>
      <div className="hint">{t('bot.disclosure.text')}</div>
    </div>
  );

  const saveCard = (
    <div className="card">
      {/* Members see what the bot is doing without a Save button that would only 403 — the
          server's `may_configure_workspace` is the policy, this stops the UI promising more. */}
      {readonly ? null : (
        <div className="actions">
          <button type="button" className="primary" disabled={saving} onClick={() => void save()}>
            {saving ? <span className="spinner" /> : t('bot.save')}
          </button>
        </div>
      )}
      <div className={`msg${msg.kind ? ' ' + msg.kind : ''}`} aria-live="polite">{msg.text}</div>
      <div className="hint">{cfg?.version ? `${t('bot.version')} ${cfg.version}` : ''}</div>
    </div>
  );

  return (
    <>
      <div className="card">
        <div className="row" style={{ justifyContent: 'space-between', alignItems: 'flex-start' }}>
          <div style={{ flex: 1 }}><h3 style={{ margin: 0 }}>{t('bot.heading')}</h3></div>
          <div className="inline" style={{ flex: 0, gap: 8 }}>
            <span className={`pill ${statePill}`}>{cfg ? stateText : '—'}</span>
            <button type="button" className="ghost" onClick={() => void load()}>{t('btn.refresh')}</button>
          </div>
        </div>
        {loadErr ? <div className="msg err">{loadErr}</div> : null}
        {/* Shown while `/chat/config` answers with is_default: the values on screen are the
            shared default, not this workspace's bot, and saving is what forks it. */}
        {cfg?.is_default === true ? <div className="msg">{t('bot.isdefault')}</div> : null}
      </div>

      {cfg ? (brianoChosen ? (
        <>
          {engineCard}
          <div className="card">
            <div className="hint" style={{ marginTop: 0 }}>
              {t(!engineLive ? 'bot.engine.note.off'
                : engineDecides ? 'bot.engine.note.decides' : 'bot.engine.note')}
            </div>
          </div>
          {autopilotCard}
          <div className="card">
            <h3><span>{t('bot.greeting')}</span><Tip text={t('bot.greeting.engine.hint')} /></h3>
            {trio('b_greet', greet, setGreet)}
            {languagesField}
          </div>
          <div className="card">
            <h3>{t('bot.engine.applies')}</h3>
            {engineDecides ? null : escalationField}
            <div className="row">
              {maxCharsField}
            </div>
            {capsFields}
            {chatModelField}
            {handoffField}
          </div>
          {disclosureCard}
          {/* CQ's own answer settings: not read for customer replies while Briano answers, kept
              (and saved unchanged) for the day the workspace goes back to CQ. */}
          <details className="card">
            <summary style={{ cursor: 'pointer', fontWeight: 700 }}>{t('bot.engine.cqonly')}</summary>
            <div className="hint">{t('bot.engine.cqonly.hint')}</div>
            <div style={{ marginTop: 12 }}>{personaField}</div>
            {engineDecides ? <div style={{ marginTop: 14 }}>{escalationField}</div> : null}
            <h3 style={{ marginTop: 18 }}><span>{t('bot.refusal')}</span><Tip text={t('bot.refusal.hint')} /></h3>
            {trio('b_ref', refusal, setRefusal, builtin.refusal)}
            {retrievalFields(false)}
            <div style={{ marginTop: 14 }}>{policyFields}</div>
            <OpeningHoursCard form={botScope} update={setBotScope} t={t} readonly={readonly} idPrefix="b" />
            <OffTopicCard
              form={botScope} update={setBotScope} t={t} readonly={readonly} idPrefix="b" builtin={builtin}
            />
          </details>
          {saveCard}
        </>
      ) : (
        <>
          {engineCard}
          {autopilotCard}

          <div className="card">
            {personaField}
            {languagesField}
          </div>

          {/* Greeting + refusal side by side in all three languages: this is the copy a real
              customer reads, and a missing translation is invisible unless it is shown here. */}
          <div className="card">
            <h3>{t('bot.greeting')}</h3>
            {trio('b_greet', greet, setGreet)}
          </div>
          <div className="card">
            <h3><span>{t('bot.refusal')}</span><Tip text={t('bot.refusal.hint')} /></h3>
            {trio('b_ref', refusal, setRefusal, builtin.refusal)}
          </div>

          <div className="card">
            {escalationField}
            {retrievalFields(true)}
            {capsFields}
          </div>

          {/* How far beyond the shared documents the bot may go, and the description it uses to
              tell a related question from an unrelated one. Documents-only by default. */}
          <div className="card">
            {policyFields}
            {chatModelField}
            {handoffField}
          </div>

          <OpeningHoursCard form={botScope} update={setBotScope} t={t} readonly={readonly} idPrefix="b" />
          <OffTopicCard
            form={botScope} update={setBotScope} t={t} readonly={readonly} idPrefix="b" builtin={builtin}
          />

          {disclosureCard}
          {saveCard}
        </>
      )) : null}
    </>
  );
}
