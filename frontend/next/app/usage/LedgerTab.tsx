'use client';
import type { JSX } from 'react';
import CallsTab from './CallsTab';
import ConversationsTab from './ConversationsTab';
import RecordingsTab from './RecordingsTab';
import { LEDGER_VIEWS, type LedgerView } from './logic';
import type { TabProps } from './types';

/* All calls: one list, and a switch for what a row is.
   ===================================================
   Until 2026-12-11 this was three screens, Recordings, Chat bot and All calls, and they were
   the same rows three times: every AI call, the calls of one recording added up, the calls of
   one chat conversation added up. An operator following a figure down from the overview had to
   know which of the three held it. Now there is one screen and the question is asked on it:
   show every call, or add them up by recording, or by chat conversation.

   Each drawing keeps its own columns, search and sort (a recording is searched by file name, a
   call by message or user), so only the one on show is mounted: the three read different
   routes, and a hidden one would refetch on every filter change for nobody.

   The switch is handed to the list as `lead` and drawn in its toolbar, beside the search box.
   A list hides its toolbar while one recording or one conversation is open in its place, so
   the switch cannot be pressed from under a drill-down. */

export default function LedgerTab({ view, onView, ...props }: TabProps & {
  view: LedgerView;
  onView: (view: LedgerView) => void;
}): JSX.Element {
  const { t } = props;
  const lead = (
    <div className="subtabs" role="group" aria-label={t('ul.view.label')} style={{ marginBottom: 0 }}>
      {LEDGER_VIEWS.map(v => (
        <button key={v} type="button" className={`subtab${view === v ? ' active' : ''}`}
          aria-pressed={view === v} onClick={() => onView(v)}>
          {t(`ul.view.${v}`)}
        </button>
      ))}
    </div>
  );
  if (view === 'recording') return <RecordingsTab {...props} lead={lead} />;
  if (view === 'conversation') return <ConversationsTab {...props} lead={lead} />;
  return <CallsTab {...props} lead={lead} />;
}
