'use client';
/* RUBRIC — the workspace's weighted scoring rubric, plus the score colour bands.
   ============================================================================
   Self-serve config: view-only for a member, editable by an owner — and by an operator acting
   on the workspace, who has the same authority over its settings as the account's own owner
   (the server's `may_configure_workspace`).

   The form itself is `components/rubric/RubricEditor.tsx`, the one editor the account and the
   console mount too. This file is what is the WORKSPACE's own: its three requests (through
   the workspace context, so an operator's carry `X-Act-As-Tenant`), who may edit and reset,
   when to read, the AI import and the colour bands. */

import { useEffect, useState } from 'react';
import { RubricEditor, useRubric } from '@/components/rubric/RubricEditor';
import { BandsCard } from './BandsCard';
import { failMessage, STALE, useWs } from './ctx';
import { ImportBar, RubricImport, type Stage } from './rubricImport';

export function RubricTab({ on, gen }: { on: boolean; gen: number }) {
  const ws = useWs();
  const { t } = ws;
  const [importStage, setImportStage] = useState<Stage | null>(null);

  const readonly = !ws.canConfigure;

  const rubric = useRubric(t, {
    /* Everything on this tab describes ONE workspace, and Save sends whatever is on screen to
       whichever workspace is selected at click time. So a rubric that failed to load — or that
       finished loading for a workspace the operator has since left — must not be left on
       screen: one Save would copy one customer's QA policy into another's account. The editor
       fails CLOSED on `failed` (the form is emptied and Save is hidden until a load completes)
       and ignores `dropped` altogether. */
    load: async () => {
      if (ws.operator && !ws.tid) return { state: 'failed', message: t('con.tenant.pick') };
      const cfg = await ws.json<unknown>('/scoring/config');
      if (cfg === STALE) return { state: 'dropped' };      // the operator moved on; that was A's
      if (cfg === null) return { state: 'failed', message: t('err.unavailable') };
      return { state: 'ok', config: cfg };
    },
    save: async payload => {
      const r = await ws.send<unknown>('PUT', '/scoring/config', payload);
      return r.ok ? { state: 'ok', config: r.data } : { state: 'failed', message: failMessage(r, t) };
    },
    /* Reset to the default rubric asks the caller to re-enter their OWN password, so there is
       no operator twin of `/scoring/reset` on purpose: it needs a `user_id`, which an operator
       does not have. An operator's editor is therefore handed no reset at all, and without one
       it has no button and no way to send the request.

       The answer carries no rubric although the route returns one: the editor then reads the
       rubric again through `load` above, as this tab always has after a reset. */
    reset: ws.operator ? undefined : async password => {
      const r = await ws.send('POST', '/scoring/reset', { password });
      return r.ok ? { state: 'ok' } : { state: 'failed', status: r.status, message: failMessage(r, t) };
    },
  });

  /* Read when the tab is shown, and again when the workspace under it changes. `ws.tid` is
     named beside `gen` because an operator's FIRST workspace is chosen after this tab has
     mounted and without a new generation: the read that found no workspace has to be followed
     by one that finds it. Nothing else is listed, so a language switch does not read again
     and throw away dimensions somebody typed and has not saved. */
  const { reload } = rubric;
  useEffect(() => { if (on) void reload(); }, [on, gen, ws.operator, ws.tid, reload]);

  if (!ws.ready) return <div className="empty">{t('con.tenant.pick')}</div>;

  return (
    <>
      <RubricEditor
        t={t}
        rubric={rubric}
        heading={t('sc.heading')}
        status={<span className="hint">{rubric.version ? `${t('sc.version')} ${rubric.version}` : t('sc.none')}</span>}
        notice={(
          <>
            {readonly ? <p className="hint" style={{ color: 'var(--pending)' }}>{t('sc.readonly')}</p> : null}
            {/* Shown while `/scoring/config` answers with is_default: the numbers on screen are
                the shared default, not this workspace's rubric, and saving is what forks it. */}
            {rubric.loaded && rubric.isDefault ? <div className="msg">{t('tn.sc.isdefault')}</div> : null}
          </>
        )}
        readOnly={readonly}
        tools={(
          <RubricImport
            t={t}
            onLoaded={rubric.takeDraft}
            onMessage={rubric.say}
            onStage={setImportStage}
            funnel={ws.funnel}
          />
        )}
        /* Import progress. The stage caption says WHICH work is running; the bar is only ever
           a real fraction (uploaded bytes, then output tokens the model has produced against
           what the document needs) and goes indeterminate where no denominator exists. It
           lives next to the button that starts it. */
        toolsNote={importStage ? <ImportBar t={t} stage={importStage} /> : null}
      />

      {/* Colour thresholds. A separate card with its OWN reset, deliberately: resetting the
          rubric throws away work someone tuned, resetting two colour boundaries does not, and
          one shared button would make the cheap action feel as risky as the costly one. */}
      {rubric.loaded && !readonly ? <BandsCard /> : null}
    </>
  );
}
