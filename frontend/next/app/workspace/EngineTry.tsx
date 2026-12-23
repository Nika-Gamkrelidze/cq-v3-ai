'use client';
/* TEST CHAT — try the workspace's other answer engine (Briano) as a customer would (operator only).
   ===============================================================================================
   Each message goes to `POST /admin/chat/{tid}/engine/try`: CQ's "talk to a person" check, the
   SAVED engine (switched on or not) and CQ's reply checks and AI notice — the exact reply a
   customer would read, plus CQ's verdict (answered, or handed to a person and why). Nothing
   reaches a customer and nothing is stored: the engine's conversation (thread) lives here, in
   this component, and "New conversation" forgets it. */

import { useEffect, useRef, useState } from 'react';
import { apiMessage, apiSend } from '@/lib/session';
import { useWs } from './ctx';
import s from './EngineTry.module.css';

const ADMIN = { scope: 'admin' } as const;
const KINDS = ['money', 'percentage', 'discount', 'refund', 'guarantee', 'deadline', 'assurance'];
const ESC = ['keyword', 'complaint', 'legal_threat', 'distress'];

interface TryResult {
  reply: string;
  original: string | null;
  answered: boolean;
  handoff: { recommended: boolean; reason: string | null };
  error: { code: string | null; message: string } | null;
  thread_id: string | null;
  engine_ms: number | null;
  latency_ms: number;
  via: string | null;
  tool_calls: number;
  tool_names?: string[];
  rich?: { version: number; blocks: Block[] } | null;
  dropped?: string[];
  actions_seen?: string[];
  live?: { autopilot: boolean; engine_enabled: boolean; killed: boolean };
}
/** One checked block of `reply.rich` (docs/INTERACTIVE_MESSAGES.md), as much as the preview shows. */
interface Block {
  type: string;
  prompt?: string; title?: string;
  options?: { label: string }[];
  items?: { title: string; price?: string }[];
  links?: { label: string }[];
  fields?: { label: string }[];
}
type Line = { id: number; who: 'me'; text: string } | { id: number; who: 'bot'; r: TryResult };

/** A hand-over reason in words: `commitment:money`, `escalation:keyword`, `engine_timeout`, … */
export function reasonText(reason: string, t: (k: string, v?: Record<string, string | number>) => string): string {
  const [head, kind = ''] = reason.split(':');
  if (head === 'commitment') {
    return t('eng.try.why.commitment', { kind: KINDS.includes(kind) ? t('eng.kind.' + kind) : kind });
  }
  if (head === 'escalation') {
    return t('eng.try.why.escalation', { kind: ESC.includes(kind) ? t('eng.esc.' + kind) : kind });
  }
  if (head === 'engine_handoff') {
    return t(['phrase', 'tool', 'action', 'skip'].includes(kind) ? 'eng.try.why.' + kind
      : 'eng.try.why.phrase');
  }
  if (head === 'engine_timeout') return t('eng.try.why.timeout');
  if (head === 'engine_empty') return t('eng.try.why.empty');
  if (head.startsWith('engine_')) return t('eng.try.why.engine', { code: head.slice(7) });
  return reason;
}

/** What CQ would send beside the text, one line per block. */
export function richLines(blocks: Block[], t: (k: string, v?: Record<string, string | number>) => string): string[] {
  const join = (xs: (string | undefined)[]) => xs.filter(Boolean).join(' · ');
  return blocks.map(b => {
    if (b.type === 'choices') return t('eng.try.rich.choices', { items: join((b.options || []).map(o => o.label)) });
    if (b.type === 'cards') return t('eng.try.rich.cards', { items: join((b.items || []).map(o => (o.price ? `${o.title} (${o.price})` : o.title))) });
    if (b.type === 'links') return t('eng.try.rich.links', { items: join((b.links || []).map(o => o.label)) });
    if (b.type === 'form') {
      return t('eng.try.rich.form', { title: b.title || '', n: (b.fields || []).length });
    }
    return b.type;
  });
}

export function EngineTry({ timeoutS }: { timeoutS: number }) {
  const ws = useWs();
  const { t, tid } = ws;
  const [lines, setLines] = useState<Line[]>([]);
  const [thread, setThread] = useState<string | null>(null);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [open, setOpen] = useState<Record<number, boolean>>({});
  const seq = useRef(0);
  const logRef = useRef<HTMLDivElement>(null);
  const tidRef = useRef(tid);
  tidRef.current = tid;

  // Another workspace: its engine, its conversation. Never carry a thread across.
  useEffect(() => { setLines([]); setThread(null); setErr(''); setOpen({}); }, [tid]);
  useEffect(() => {
    const el = logRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [lines, busy]);

  const reset = () => { setLines([]); setThread(null); setErr(''); setOpen({}); };

  const send = async () => {
    const text = input.trim();
    if (!text || busy || !tid) return;
    const at = tid;
    const repliedBefore = lines.some(l => l.who === 'bot');
    setErr('');
    setInput('');
    setLines(ls => [...ls, { id: ++seq.current, who: 'me', text }]);
    setBusy(true);
    try {
      const r = await apiSend<TryResult>('POST', `/admin/chat/${encodeURIComponent(at)}/engine/try`,
        { text, thread_id: thread, replied_before: repliedBefore }, ADMIN);
      if (tidRef.current !== at) return;
      setThread(r.thread_id || null);
      setLines(ls => [...ls, { id: ++seq.current, who: 'bot', r }]);
    } catch (e) {
      ws.funnel(e);
      if (tidRef.current === at) setErr(apiMessage(e, t));
    } finally {
      setBusy(false);
    }
  };

  const secs = (ms: number | null | undefined) => (ms == null ? '' : (ms / 1000).toFixed(1));
  const live = [...lines].reverse().find((l): l is Extract<Line, { who: 'bot' }> => l.who === 'bot')?.r.live;
  const offNotes = live ? [
    live.killed ? t('eng.try.off.killed') : '',
    !live.engine_enabled ? t('eng.try.off.engine') : '',
    !live.autopilot ? t('eng.try.off.autopilot') : '',
  ].filter(Boolean) : [];

  return (
    <div className={s.wrap}>
      <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center' }}>
        <h4 style={{ margin: 0 }}>{t('eng.try.heading')}</h4>
        <button type="button" className="ghost" disabled={busy || !lines.length} onClick={reset}>
          {t('eng.try.new')}
        </button>
      </div>
      <div className="hint">{t('eng.try.hint')}</div>
      {offNotes.length ? <div className="hint">{t('eng.try.off', { why: offNotes.join(', ') })}</div> : null}

      <div className={s.log} ref={logRef} aria-live="polite">
        {!lines.length && !busy ? <div className={s.empty}>{t('eng.try.empty')}</div> : null}
        {lines.map(l => {
          if (l.who === 'me') return <div key={l.id} className={s.me}>{l.text}</div>;
          const r = l.r;
          const failed = !!r.error;
          const handed = r.handoff?.recommended;
          const changed = !!r.original && r.original.trim() !== r.reply.trim();
          return (
            <div key={l.id} className={`${s.bot}${failed ? ' ' + s.failed : handed ? ' ' + s.handoff : ''}`}>
              <div className={s.text}>{r.reply}</div>
              <div className={s.foot}>
                {failed ? <span className={`${s.tag} ${s.err}`}>{t('eng.try.failed')}</span>
                  : handed ? <span className={`${s.tag} ${s.warn}`}>{t('eng.try.handoff')}</span>
                    : <span className={s.tag}>{t('eng.try.answered')}</span>}
                {r.engine_ms != null ? <span>{t('eng.try.time', { s: secs(r.engine_ms) })}</span>
                  : <span>{t('eng.try.noengine')}</span>}
                {r.tool_names?.length ? (
                  <span>{t('eng.try.tools', { names: r.tool_names.join(', ') })}</span>
                ) : null}
                {changed ? (
                  <button type="button" className={s.linkish}
                          onClick={() => setOpen(o => ({ ...o, [l.id]: !o[l.id] }))}>
                    {open[l.id] ? t('eng.try.original.hide') : t('eng.try.original.show')}
                  </button>
                ) : null}
              </div>
              {handed && r.handoff.reason ? (
                <div className={s.foot}>{reasonText(r.handoff.reason, t)}</div>
              ) : null}
              {failed && r.error?.message ? <div className={s.foot}>{r.error.message}</div> : null}
              {r.rich?.blocks?.length ? (
                <div className={s.rich}>
                  <div className={s.richHead}>{t('eng.try.rich')}</div>
                  {richLines(r.rich.blocks, t).map((line, i) => <div key={i}>{line}</div>)}
                </div>
              ) : null}
              {r.actions_seen?.length ? (
                <div className={s.foot}>{t('eng.try.sent', { types: r.actions_seen.join(', ') })}</div>
              ) : null}
              {r.dropped?.length ? (
                <div className={s.foot}>{t('eng.try.dropped', { why: r.dropped.join('; ') })}</div>
              ) : null}
              {changed && open[l.id] ? <div className={s.original}>{r.original}</div> : null}
            </div>
          );
        })}
        {busy ? (
          <div className={s.waiting}><span className="spinner" />{t('eng.try.waiting', { s: timeoutS })}</div>
        ) : null}
      </div>

      <div className={s.input}>
        <textarea
          aria-label={t('eng.try.ph')} placeholder={t('eng.try.ph')} value={input} disabled={busy}
          onChange={e => setInput(e.target.value)}
          onKeyDown={e => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send(); }
          }}
        />
        <button type="button" className="primary" disabled={busy || !input.trim()} onClick={() => void send()}>
          {busy ? <span className="spinner" /> : t('eng.try.send')}
        </button>
      </div>
      {err ? <div className="msg err">{err}</div> : null}
    </div>
  );
}
