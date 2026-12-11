'use client';
import { useEffect, useState } from 'react';
import { RubricEditor, useRubric } from '@/components/rubric/RubricEditor';
import type { RubricAnswer } from '@/components/rubric/logic';
import { dateTime } from '@/lib/format';
import { useI18n } from '@/lib/useI18n';
import { SessionExpired, adminGet, adminSend, errText } from './api';
import { RUBRIC_SOURCE, sourcePill } from './logic';

/* The default rubric — the tenant portal's dimension editor, one level up.

   This is what every owner WITHOUT a rubric of their own is scored against. The form is the
   shared `components/rubric/RubricEditor.tsx`; what this file adds is the console's own: the
   two `/admin/default-rubric` requests, and the source pill.

   Deliberately WITHOUT the AI import the portal has: this one is the fallback everybody
   inherits, and it is written once by hand rather than drafted from one customer's document.
   And without a reset: there is no default behind the default to go back to.

   THE SOURCE PILL IS THE IMPORTANT HALF. Until an operator saves here, what is on screen is
   only a proposal — the demo tenant's rubric, or the built-in starter — and `pb.src.demo` /
   `pb.src.builtin` say so. Without it an operator edits what looks like their default and never
   notices that nothing was ever stored. */

interface DefaultRubric {
  dimensions?: unknown;
  rubric?: string;
  source?: string;
  updated_at?: string | null;
  updated_by?: string | null;
}

export default function DefaultRubricTab() {
  const { t } = useI18n();
  const [meta, setMeta] = useState<{ source: string; updated_at: string | null; updated_by: string }>({
    source: '', updated_at: null, updated_by: '',
  });

  /* Both routes answer with the default as it now stands, and where it came from. The source
     and the "updated" line are this card's; the dimensions go on to the editor. */
  const took = (d: DefaultRubric): RubricAnswer => {
    setMeta({ source: d.source || '', updated_at: d.updated_at || null, updated_by: d.updated_by || '' });
    return { state: 'ok', config: d };
  };
  /* A 401 has already started the redirect to the sign-in page (`SessionExpired`): the editor
     must change nothing and say nothing, or its message would be the last thing the operator
     sees, blaming the wrong thing. Anything else is the server's own words first. */
  const failed = (e: unknown): RubricAnswer => (
    e instanceof SessionExpired ? { state: 'dropped' } : { state: 'failed', message: errText(e, t) }
  );

  const rubric = useRubric(t, {
    load: () => adminGet<DefaultRubric>('/admin/default-rubric').then(took, failed),
    save: payload => adminSend<DefaultRubric>('PUT', '/admin/default-rubric', payload).then(took, failed),
    savedText: t('pb.defrubric.saved'),
  });

  // Once, on mount. A language switch must NOT re-fetch: it would throw away dimensions
  // somebody has typed and not saved, which is exactly what the legacy `cq:lang` handler
  // went out of its way to avoid by reading the DOM back before re-rendering it. `reload`
  // never changes, so this effect cannot run a second time.
  const { reload } = rubric;
  useEffect(() => { void reload(); }, [reload]);

  const pill = sourcePill(RUBRIC_SOURCE, meta.source, 'builtin');
  // Nothing has loaded yet: the pill must not claim a source before it knows one.
  const ready = rubric.loaded;

  return (
    <RubricEditor
      t={t}
      rubric={rubric}
      heading={t('pb.defrubric.heading')}
      status={(
        <span className="inline" style={{ gap: 8 }}>
          <span className={`pill ${ready ? pill.cls : ''}`}>{ready ? t(pill.key) : '—'}</span>
          <span className="hint">
            {meta.updated_at
              ? t('pb.defrubric.updated', { when: dateTime(meta.updated_at), who: meta.updated_by || '—' })
              : ''}
          </span>
        </span>
      )}
      notice={<p className="hint">{t('pb.defrubric.desc')}</p>}
    />
  );
}
