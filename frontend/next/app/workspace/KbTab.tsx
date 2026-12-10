'use client';
/* KB — the workspace's own knowledge-base console.
   ===============================================
   Everything the operator's console could do, scoped by the server to one workspace: there is
   no tenant id in any of these URLs, so there is nothing for a browser to tamper with.

   Every section stays mounted and is hidden with `.hidden`, as the legacy `kbsec` divs were —
   which is what keeps a half-typed import form alive while somebody checks the documents list.
   Each one loads when it becomes the visible section (and again when the workspace changes
   under it). `import` and `retrieval` are input-only: there is nothing to fetch until the user
   acts.

   WHICH SECTION IS SHOWING is the page's state, not this component's (`sec` / `onSec`): the
   sections are rows of the sidebar under "Knowledge Base" (`components/Shell.tsx`), where the
   strip of nine buttons that used to sit here made a third row of navigation. `KB_SECTIONS` is
   still the list of what exists; `lib/nav.ts` repeats it and `lib/__tests__/nav.test.mts`
   reads this file and fails when the two disagree, so keep each entry on one line. */

import { useCallback, useEffect, useState } from 'react';
import { useWs } from './ctx';
import { Activity } from './kb/Activity';
import { Chunks, type ChunkRequest } from './kb/Chunks';
import { Documents } from './kb/Documents';
import { Duplicates } from './kb/Duplicates';
import { Import } from './kb/Import';
import { Maint } from './kb/Maint';
import { Overview } from './kb/Overview';
import { Retrieval } from './kb/Retrieval';
import { Unanswered } from './kb/Unanswered';
import { AskAccess } from './kb/AskAccess';
import { AskSummary } from './kb/AskSummary';

export type KbSection = 'documents' | 'import' | 'chunks' | 'retrieval' | 'ask' | 'maint';
type Section = KbSection;

/* Six screens, where there were nine (2026-12-10). The three that went were not places a
   person goes to do something, they were views of a neighbour:
     * Overview was eight counts of the Documents table. It now sits over that table.
     * Duplicates and Activity are housekeeping, like the export and the full re-embed, and
       are cards of Maintenance.
   Chunks is still a screen, with no row in the sidebar: it is one document's pieces, and it
   is opened from that document's row or from a search hit (`openChunksFor`).
   The old addresses still open the right screen (`MOVED` in lib/nav.ts). */
export const KB_SECTIONS: { key: Section; label: string }[] = [
  { key: 'documents', label: 'kba.tab.documents' },
  { key: 'import', label: 'kba.tab.import' },
  { key: 'chunks', label: 'kba.chunks' },
  { key: 'retrieval', label: 'pg.tab.retrieval' },
  // Ask the KB: the access key (superadmin acting as the workspace) and Unanswered questions
  // (owner + superadmin). Hidden from members, who can use neither.
  { key: 'ask', label: 'kb.ask.section' },
  { key: 'maint', label: 'tkb.tab.maint' },
];

export const isKbSection = (v: string): v is KbSection => KB_SECTIONS.some(x => x.key === v);

export function KbTab({ on, gen, sec, onSec: setSec }: {
  on: boolean; gen: number; sec: KbSection; onSec: (next: KbSection) => void;
}) {
  const ws = useWs();
  const { t } = ws;
  /** The document the Chunks section should open on when it is reached from a row or a hit. */
  const [chunkReq, setChunkReq] = useState<ChunkRequest>({ id: '', seq: 0 });
  /** Bumped by an import, so the documents list reloads without re-fetching everything else. */
  const [docGen, setDocGen] = useState(0);
  /** An Unanswered question sent to Import → Paste text (`seq` re-fires the same text). */
  const [prefill, setPrefill] = useState<{ text: string; seq: number }>({ text: '', seq: 0 });
  const addToKb = useCallback((question: string) => {
    setPrefill(prev => ({ text: question, seq: prev.seq + 1 }));
    setSec('import');
  }, [setSec]);
  /* A member has no Ask the KB section (and no row for it in the sidebar). A bookmark or a
     change of role must not leave them looking at an empty one. */
  useEffect(() => {
    if (sec === 'ask' && !ws.canConfigure) setSec('documents');
  }, [sec, ws.canConfigure, setSec]);

  const openChunksFor = useCallback((docId: string) => {
    setChunkReq(prev => ({ id: docId, seq: prev.seq + 1 }));
    setSec('chunks');
  }, [setSec]);

  if (!ws.ready) return <div className="empty">{t('con.tenant.pick')}</div>;

  const shown = (k: Section) => on && sec === k;

  return (
    <>
      <div className={sec === 'documents' ? undefined : 'hidden'}>
        <Overview on={shown('documents')} gen={gen} />
        <Documents on={shown('documents')} gen={gen} reload={docGen} onChunks={openChunksFor} />
      </div>
      <div className={sec === 'import' ? undefined : 'hidden'}>
        <Import onImported={() => setDocGen(v => v + 1)} prefill={prefill} />
      </div>
      <div className={sec === 'chunks' ? undefined : 'hidden'}>
        <Chunks on={shown('chunks')} gen={gen} req={chunkReq} />
      </div>
      <div className={sec === 'retrieval' ? undefined : 'hidden'}>
        <Retrieval onChunks={openChunksFor} />
      </div>
      <div className={sec === 'ask' ? undefined : 'hidden'}>
        {ws.operator ? <AskAccess on={shown('ask')} gen={gen} /> : null}
        {ws.canConfigure ? <AskSummary on={shown('ask')} gen={gen} /> : null}
        {ws.canConfigure ? <Unanswered on={shown('ask')} gen={gen} onAdd={addToKb} /> : null}
      </div>
      <div className={sec === 'maint' ? undefined : 'hidden'}>
        <Maint on={shown('maint')} gen={gen} />
        <Duplicates on={shown('maint')} gen={gen} />
        <Activity on={shown('maint')} gen={gen} />
      </div>
    </>
  );
}
