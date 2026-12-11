'use client';
import { useId, useRef, useState } from 'react';
import { resetStep, type ResetAnswer } from './logic';

/* "Reset to default", and the password in front of it.
   ====================================================
   Reset throws away a rubric someone may have spent a day tuning, so the server asks the
   caller to enter their OWN password again. That means a password field in a brand modal
   (never a native prompt: MIGRATION.md, and a native prompt leaking into KB bulk retag was a
   shipped QA bug), and the request is sent FROM the dialog, so a wrong password is answered
   where the field is and can be retyped, not as a line on the page behind a dialog that has
   already closed.

   One dialog for the workspace and the account. The account's own was a second, simpler one
   that closed before it sent anything. */

type T = (key: string, vars?: Record<string, string | number>) => string;

export function ResetDialog({ t, close, send }: {
  /* Handed in, not read from `useI18n()` here: that hook starts in English and switches a
     frame later, which in a dialog that has just opened is a visible flash of English. */
  t: T;
  /** Closes with the answer on success, with nothing on every way of saying no. */
  close: (value?: unknown) => void;
  send: (password: string) => Promise<ResetAnswer>;
}) {
  const [pw, setPw] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const field = useRef<HTMLInputElement>(null);
  const id = useId();

  const go = async () => {
    setErr('');
    if (!pw) { setErr(t('tn.sc.reset.needpw')); field.current?.focus(); return; }
    setBusy(true);
    let answer: ResetAnswer;
    try {
      answer = await send(pw);
    } catch {
      // A mount's transport reports a failure as an answer. This is for the one that forgot.
      answer = { state: 'failed', status: 0, message: t('toast.error') };
    }
    const step = resetStep(answer);
    if (step === 'done') { close(answer); return; }
    if (step === 'leave') { close(); return; }
    setBusy(false);
    // 403 is the wrong password: said in this language, not in the server's English.
    setErr(step === 'wrong' ? t('tn.sc.reset.bad') : (answer.state === 'failed' && answer.message) || t('toast.error'));
    field.current?.select();
  };

  return (
    /* A form, so Enter in the field sends it and a second Enter while the request is in
       flight does not: the browser will not submit through a disabled button. */
    <form onSubmit={e => { e.preventDefault(); void go(); }}>
      <h3>{t('tn.sc.reset.heading')}</h3>
      <p className="hint">{t('tn.sc.reset.warn')}</p>
      <label htmlFor={id}>{t('tn.sc.reset.pw')}</label>
      <input
        type="password" id={id} ref={field} autoComplete="current-password" data-autofocus
        value={pw} onChange={e => setPw(e.target.value)}
      />
      <div className="actions">
        <button type="button" className="ghost" onClick={() => close()}>{t('btn.cancel')}</button>
        <button type="submit" className="danger" disabled={busy}>
          {busy ? <span className="spinner" /> : t('tn.sc.reset')}
        </button>
      </div>
      <div className="msg err" aria-live="polite">{err}</div>
    </form>
  );
}
