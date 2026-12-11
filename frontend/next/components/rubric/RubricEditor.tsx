'use client';
/* THE rubric editor: the dimensions, their weights and the overall guidance.
   ==========================================================================
   One editor, three mounts. A workspace's Rubric tab (`app/workspace/RubricTab.tsx`), a
   registered account's personal rubric (`app/account/RubricPanel.tsx`) and the console's
   default rubric (`app/console/DefaultRubricTab.tsx`) were three copies of this form until
   2026-12-11, and a rule applied to one copy did not reach the others. Each mount is now a
   thin adapter that supplies what really differs:

     - the TRANSPORT: how to load, save and (if its caller may) reset. The editor sends no
       request itself and knows no path, scope or credential;
     - the PERMISSIONS: `readOnly`, and whether a `reset` was handed over at all;
     - its OWN words and cards: the heading, what goes beside it (a version, the console's
       source pill), the notice under it, extra buttons (the workspace's AI import).

   Everything else is the same thing and lives here once: the rows, the measured rows
   (`Measured.tsx`), the weight total and its flag, normalise, the save guard, save, reset.

   The arithmetic comes from `lib/rubricMath.ts`, not from here: it mirrors
   `backend/app/services/scoring.py` down to Python's round-half-to-even, so the total shown
   next to the flag is the total the server will compute. `Math.round(0.15*10)/10` is 0.2
   where Python's `round(0.15,1)` is 0.1, and one tenth of a point is enough to show 79.9
   beside a server-computed 80.0, on either side of a band boundary. */

import {
  useCallback, useEffect, useId, useRef, useState,
  type Dispatch, type ReactNode, type SetStateAction,
} from 'react';
import { showModal } from '@/components/ui/Modal';
import { toast } from '@/components/ui/Toast';
import { useAutogrow } from '@/lib/autogrow';
import { normalizeWeights, validateRubric, weightTotal, weightsBalanced } from '@/lib/rubricMath';
import {
  blankDim, canEdit, canReset, draftDims, draftOf, payloadOf, problemKey, rescaled, weighted,
  type DraftDim, type ResetAnswer, type RubricAnswer, type RubricPayload,
} from './logic';
import { isMeasured, MeasuredBadge, MeasuredNote } from './Measured';
import { ResetDialog } from './ResetDialog';

type T = (key: string, vars?: Record<string, string | number>) => string;

/** The line under the editor: a problem, a success, or a quiet note (an import in progress). */
export interface RubricMessage { text: string; kind: '' | 'ok' | 'err' }

const QUIET: RubricMessage = { text: '', kind: '' };

/** What a mount hands the editor. The three functions are the only way the editor reaches a
    server, so the method, path, scope and body of every request stay in the mount's file. */
export interface RubricMount {
  load: () => Promise<RubricAnswer>;
  save: (payload: RubricPayload) => Promise<RubricAnswer>;
  /** `POST /scoring/reset`, which asks for the caller's OWN password. Leave it out where the
      caller has none: an operator acting on a workspace has no `user_id` for the server to
      check a password against, and the default rubric has nothing to be reset to. With no
      function here the editor cannot send that request, whatever else goes wrong. */
  reset?: (password: string) => Promise<ResetAnswer>;
  /** What to say after a save. `sc.saved` unless the mount saves something with its own name
      (the console: "Default rubric saved"). */
  savedText?: string;
}

/** The editor's state and its actions, as `useRubric` returns them. */
export interface Rubric {
  dims: DraftDim[];
  /** The overall guidance under the dimensions. */
  text: string;
  version: number | null;
  /** The shared default is on screen, not a rubric of the caller's own. */
  isDefault: boolean;
  /** A load has completed for what is on screen. False while it has not, or after one failed. */
  loaded: boolean;
  message: RubricMessage;
  saving: boolean;
  /** The mount handed over a `reset`. */
  resettable: boolean;
  setDims: Dispatch<SetStateAction<DraftDim[]>>;
  setText: (value: string) => void;
  /** Read the rubric through the mount. True when an answer was put on screen. */
  reload: () => Promise<boolean>;
  save: () => Promise<void>;
  /** Ask for the password and reset. */
  reset: () => Promise<void>;
  /** Put a draft in the form WITHOUT saving it (the AI import). Version and source stay. */
  takeDraft: (draft: { dimensions?: unknown; rubric?: string }) => void;
  /** Write the line under the editor (the import's progress and result). */
  say: (message: RubricMessage) => void;
}

/** The editor's state. A hook, not state inside `<RubricEditor>`, because each mount needs
    some of it for a card of its own: the workspace shows the score colours only once a rubric
    has loaded, the console's pill must not claim a source before one has.

    WHEN to read is the mount's business and it calls `reload()` itself. The three differ on
    purpose: a workspace reads on every visit to the tab and whenever the operator changes
    workspace; an account reads once, so a trip to History does not throw away edits left in
    the form; the console reads once on mount. `reload` never changes identity, so it can sit
    in an effect's dependencies without the effect running again for it. A language switch
    therefore never reads again by itself, which would throw away dimensions somebody typed
    and has not saved. */
export function useRubric(t: T, mount: RubricMount): Rubric {
  const [dims, setDims] = useState<DraftDim[]>([]);
  const [text, setText] = useState('');
  const [version, setVersion] = useState<number | null>(null);
  const [isDefault, setIsDefault] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [message, setMessage] = useState<RubricMessage>(QUIET);
  const [saving, setSaving] = useState(false);

  /* The mount's functions and `t` are new closures on every render. The actions below read
     the latest ones through this ref, so they can be stable without acting on a workspace or
     a language the page has since left. Declared before any effect of the mount, so its
     effects (which run after this one) already see the current values. */
  const live = useRef({ t, mount });
  useEffect(() => { live.current = { t, mount }; });

  const apply = useCallback((config: unknown) => {
    const d = draftOf(config);
    setDims(d.dims);
    setText(d.rubric);
    setVersion(d.version);
    setIsDefault(d.isDefault);
    setLoaded(true);
  }, []);

  /* A rubric that failed to load must not be left on screen, and neither may the one that was
     there before it: Save sends whatever the form holds. The form is emptied and `loaded`
     goes false, which takes Add, Normalise, Save and Reset away until a load completes. */
  const close = useCallback((why: string) => {
    setDims([]);
    setText('');
    setVersion(null);
    setIsDefault(false);
    setLoaded(false);
    setMessage(why ? { text: why, kind: 'err' } : QUIET);
  }, []);

  const reload = useCallback(async (): Promise<boolean> => {
    setMessage(QUIET);
    const answer = await live.current.mount.load();
    if (answer.state === 'dropped') return false;        // not this screen's answer any more
    if (answer.state === 'failed') { close(answer.message); return false; }
    apply(answer.config);
    return true;
  }, [apply, close]);

  const save = useCallback(async () => {
    const say = live.current.t;
    setMessage(QUIET);
    const check = validateRubric(weighted(dims));
    if (!check.ok) {
      setMessage({ kind: 'err', text: say(problemKey(check.problem), { total: check.total }) });
      return;
    }
    setSaving(true);
    try {
      const answer = await live.current.mount.save(payloadOf(dims, text));
      if (answer.state === 'dropped') return;
      if (answer.state === 'failed') { setMessage({ text: answer.message, kind: 'err' }); return; }
      /* The answer is the rubric as stored: keys the server gave the new rows, names it put
         back on the measured ones, and its new version. For a workspace or an account that
         also ends "you are looking at the default": saving is what forks the shared default
         into a rubric of the caller's own, and the stored copy says so itself. */
      apply(answer.config);
      const saved = live.current.mount.savedText || live.current.t('sc.saved');
      setMessage({ text: saved, kind: 'ok' });
      toast(saved, 'ok');
    } finally {
      setSaving(false);
    }
  }, [dims, text, apply]);

  const reset = useCallback(async () => {
    const send = live.current.mount.reset;
    if (!send) return;
    const done = await showModal(
      shut => <ResetDialog t={live.current.t} close={shut} send={send} />,
      { maxWidth: '520px' },
    );
    // Cancel, Escape, the backdrop and an expired session all end here with nothing.
    if (!done || typeof done !== 'object') return;
    const config = (done as { config?: unknown }).config;
    const said = live.current.t('tn.sc.reset.done');
    toast(said, 'ok');
    /* A mount whose reset route answered with the new rubric has it put on screen as it is.
       One that did not (the workspace) has the rubric read again through its own `load`,
       which is the call that knows whether the operator is still on that workspace. */
    if (config !== undefined) apply(config);
    else if (!(await reload())) return;
    setMessage({ text: said, kind: 'ok' });
  }, [apply, reload]);

  const takeDraft = useCallback((draft: { dimensions?: unknown; rubric?: string }) => {
    setDims(draftDims(draft.dimensions));
    // A file with no overall guidance keeps what was typed here.
    if (draft.rubric) setText(draft.rubric);
  }, []);

  return {
    dims, text, version, isDefault, loaded, message, saving,
    resettable: !!mount.reset,
    setDims, setText, reload, save, reset, takeDraft, say: setMessage,
  };
}

export interface RubricEditorProps {
  t: T;
  /** What `useRubric` returned. */
  rubric: Rubric;
  /** The card's heading, in the mount's own words. */
  heading: string;
  /** Beside the heading: which version this is, or the console's source pill. */
  status?: ReactNode;
  /** Under the heading: what the mount has to say about the rubric on screen. */
  notice?: ReactNode;
  /** The caller may look and not change (a workspace member). */
  readOnly?: boolean;
  /** The mount's own buttons after Add and Normalise. Mounted only while the rows may be
      edited, so a button that starts work (the AI import) is not there to press before. */
  tools?: ReactNode;
  /** Under that row of buttons (the import's progress bar, next to the button that starts it). */
  toolsNote?: ReactNode;
}

export function RubricEditor({
  t, rubric, heading, status, notice, readOnly = false, tools, toolsNote,
}: RubricEditorProps) {
  const { dims, setDims, loaded, isDefault, resettable, message, saving } = rubric;
  const guidanceId = useId();

  const editable = canEdit(loaded, readOnly);
  const numbers = weighted(dims);
  const total = weightTotal(numbers);
  const balanced = weightsBalanced(numbers);
  const flag = balanced ? 'var(--ok)' : 'var(--coral)';

  const patch = (i: number, part: Partial<DraftDim>) =>
    setDims(prev => prev.map((d, j) => (j === i ? { ...d, ...part } : d)));

  return (
    <div className="card">
      <div
        className="inline"
        style={{ justifyContent: 'space-between', alignItems: 'baseline', gap: 10, flexWrap: 'wrap', rowGap: 6, marginBottom: 14 }}
      >
        <h3 style={{ margin: 0 }}>{heading}</h3>
        {status}
      </div>
      {notice}

      <div>
        {dims.length ? dims.map((d, i) => {
          /* A measured dimension: only its WEIGHT is the editor's. No delete button (the store
             would put the row back at weight 0), a read-only name (the store would restore
             it), and where its number comes from in place of the description and guidance
             boxes. Those two exist to steer a model, and no model reads this row; leaving them
             editable would invite someone to write scoring instructions that nothing obeys. */
          const measured = isMeasured(d.source) ? d.source : null;
          return (
            /* Keyed by position, not by the dimension's own key: a new row has none yet, and a
               rubric that somehow stored one key twice would otherwise have React drop a row.
               Every box is controlled and the guidance box re-measures on every render, so a
               row that moves up takes its text and its height with it. */
            <div className={`sc-edit${measured ? ' sc-measured' : ''}`} key={i}>
              <div className="inline" style={{ justifyContent: 'space-between', marginBottom: 8 }}>
                <span className="sc-edit-num">{i + 1}</span>
                {measured ? <MeasuredBadge source={measured} t={t} /> : null}
                {editable && !measured ? (
                  <button
                    type="button" className="act danger" title={t('sc.remove')} aria-label={t('sc.remove')}
                    onClick={() => setDims(prev => prev.filter((_, j) => j !== i))}
                  >🗑</button>
                ) : null}
              </div>
              <div className="row">
                <div style={{ flex: 2 }}>
                  <label>{t('sc.dname')}</label>
                  <input
                    value={d.name} placeholder={t('sc.dname.ph')} disabled={readOnly || !!measured}
                    onChange={e => patch(i, { name: e.target.value })}
                  />
                </div>
                <div className="w-num">
                  <label>{t('sc.dweight')}</label>
                  <input
                    type="number" min={0} step={1} value={d.weight} disabled={readOnly}
                    onChange={e => patch(i, { weight: e.target.value })}
                  />
                </div>
              </div>
              {measured ? <MeasuredNote source={measured} t={t} /> : (
                <>
                  <label>{t('sc.ddesc')}</label>
                  <input
                    value={d.description} disabled={readOnly}
                    onChange={e => patch(i, { description: e.target.value })}
                  />
                  <label>{t('sc.dguide')}</label>
                  <Guidance
                    value={d.guidance} disabled={readOnly} placeholder={t('sc.dguide.ph')}
                    onChange={v => patch(i, { guidance: v })}
                  />
                </>
              )}
            </div>
          );
        }) : <div className="empty">{t('sc.nodims')}</div>}
      </div>

      <div className="actions" style={{ justifyContent: 'space-between', alignItems: 'center' }}>
        <div className="inline" style={{ gap: 8 }}>
          {editable ? (
            <>
              <button type="button" className="ghost" onClick={() => setDims(prev => [...prev, blankDim()])}>
                {t('sc.adddim')}
              </button>
              {/* Rescale the weights proportionally so they total exactly 100% (the drift goes
                  on the last one). */}
              <button type="button" className="ghost" onClick={() => setDims(prev => rescaled(prev, normalizeWeights))}>
                {t('sc.normalize')}
              </button>
              {tools}
            </>
          ) : null}
        </div>
        <span className="hint">
          <span>{t('sc.sum')}</span>: <b style={{ color: flag }}>{total}</b>%{' '}
          <span style={{ color: flag }}>{balanced ? '✓' : '✗'}</span>
        </span>
      </div>
      {toolsNote}

      <hr className="sep" />
      <label htmlFor={guidanceId}>{t('sc.rubric')}</label>
      <textarea
        id={guidanceId} style={{ minHeight: 80 }} placeholder={t('sc.rubric.ph')}
        value={rubric.text} disabled={readOnly} onChange={e => rubric.setText(e.target.value)}
      />
      {/* Reset on the left, Save on the right, and Save stays on the right when there is no
          Reset: the empty span holds its place. */}
      <div className="actions" style={{ justifyContent: 'space-between', alignItems: 'center' }}>
        {canReset({ loaded, readOnly, resettable, isDefault })
          ? <button type="button" className="ghost" onClick={() => void rubric.reset()}>{t('tn.sc.reset')}</button>
          : <span />}
        {editable ? (
          <button type="button" className="primary" disabled={saving} onClick={() => void rubric.save()}>
            {saving ? <span className="spinner" /> : t('sc.save')}
          </button>
        ) : null}
      </div>
      <div className={`msg${message.kind ? ` ${message.kind}` : ''}`} aria-live="polite">{message.text}</div>
    </div>
  );
}

/* A guidance box grows with what is in it. It is the text the MODEL reads when scoring, so it
   is the field people most need to see the whole of, and the AI import fills it with a
   section's complete criteria: a fixed 54px box showed two lines of a real call-centre
   standard. Its own component so each one can hold the ref `useAutogrow` needs. */
function Guidance({ value, disabled, placeholder, onChange }: {
  value: string; disabled: boolean; placeholder: string; onChange: (v: string) => void;
}) {
  const ref = useRef<HTMLTextAreaElement>(null);
  useAutogrow(ref);
  return (
    <textarea
      ref={ref} style={{ minHeight: 54 }} placeholder={placeholder}
      value={value} disabled={disabled} onChange={e => onChange(e.target.value)}
    />
  );
}
