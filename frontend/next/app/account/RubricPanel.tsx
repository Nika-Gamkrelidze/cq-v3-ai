'use client';
/* The personal scoring rubric.
   ===========================
   The same editor as the workspace portal and the console (`components/rubric/
   RubricEditor.tsx`), against the account's own routes: every request here runs at scope
   `'user'`. The rubric starts as a COPY of the operator's default (`is_default` on the
   response) and stays that way until this account saves its own, which is why the editor
   hides "Reset to default" while it is still looking at the default: there is nothing to
   reset to yet.

   This file is what is the ACCOUNT's own: the three requests, the 401 that sends the page
   back to its sign-in screen, when to read, and the two lines that say "this is the default". */

import { useEffect, useRef } from 'react';
import { RubricEditor, useRubric } from '@/components/rubric/RubricEditor';
import { trimmedPayload } from '@/components/rubric/logic';
import { ApiError, apiGet, apiMessage, apiSend } from '@/lib/session';
import { useI18n } from '@/lib/useI18n';

export interface RubricPanelProps {
  active: boolean;
  onUnauthorized: () => void;
}

export function RubricPanel({ active, onUnauthorized }: RubricPanelProps) {
  const { t } = useI18n();

  /** A failed call as the editor's line: the server's own words when it sent any. A 401 is
      also acted on, so an expired session lands on the sign-in screen. */
  const failed = (e: unknown) => {
    if (e instanceof ApiError && e.status === 401) onUnauthorized();
    return { state: 'failed' as const, status: e instanceof ApiError ? e.status : 0, message: apiMessage(e, t) };
  };

  const rubric = useRubric(t, {
    load: async () => {
      try {
        return { state: 'ok', config: await apiGet<unknown>('/scoring/config', { scope: 'user' }) };
      } catch (e) { return failed(e); }
    },
    save: async payload => {
      try {
        // Trimmed, as this page has always sent it (`trimmedPayload` says why it still is).
        const config = await apiSend<unknown>('PUT', '/scoring/config', trimmedPayload(payload), { scope: 'user' });
        return { state: 'ok', config };
      } catch (e) { return failed(e); }
    },
    /* Reset throws away a rubric someone may have spent an afternoon on, so the server asks
       for this account's OWN password again. The route answers with the new rubric, which the
       editor puts on screen as it is: no second read. */
    reset: async password => {
      try {
        const config = await apiSend<unknown>('POST', '/scoring/reset', { password }, { scope: 'user' });
        return { state: 'ok', config };
      } catch (e) { return failed(e); }
    },
  });

  /* Read once, when the tab is first opened, as `showTab('rubric')` did. Re-reading on every
     visit would throw away edits someone left in the form when they went to look at History.
     A read that FAILED left nothing in the form to protect (the editor empties it and takes
     Save away), so the next visit to the tab tries again instead of leaving a dead card until
     the page is reloaded. */
  const { loaded, reload } = rubric;
  const reading = useRef(false);
  useEffect(() => {
    if (!active || loaded || reading.current) return;
    reading.current = true;
    void reload().finally(() => { reading.current = false; });
  }, [active, loaded, reload]);

  return (
    <RubricEditor
      t={t}
      rubric={rubric}
      heading={t('sc.heading')}
      status={(
        <span className="hint">
          {rubric.isDefault ? t('ac.rub.defaultver')
            : rubric.version ? `${t('sc.version')} ${rubric.version}` : t('sc.none')}
        </span>
      )}
      notice={rubric.isDefault ? (
        <p className="msg" style={{ color: 'var(--pending)', marginTop: 0 }}>{t('ac.rub.default')}</p>
      ) : null}
    />
  );
}
