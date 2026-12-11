'use client';
/* HISTORY — everything this workspace has run.
   ===========================================
   `/recordings` supersedes the old `/jobs` listing for a tenant: both read the same
   `audio_jobs` rows under the same scope, and the newer one also says which analysers have run,
   whether the audio is still stored and whether the source was a file or a pasted transcript.
   So the legacy list is MIGRATED, not kept beside it — rows the old /analyze pipeline created
   appear here too, and open in the workbench with whatever results they carry (no stored audio,
   so those play as text).

   A row is not a dead end: clicking it re-opens the recording in the Analyse tab.

   The two lists themselves are `components/history/Lists.tsx`, which the account's History
   draws too. This file is the workspace's half: reading through the workspace context (so an
   operator's requests carry the workspace, and an answer for a workspace they have left is
   dropped), and what opening a row does here. */

import { useCallback, useEffect, useState } from 'react';
import { RecordingsList, SummariesList } from '@/components/history/Lists';
import { asRows, type HistoryRecording, type HistorySummary, type Rows } from '@/components/history/logic';
import { STALE, useWs } from './ctx';

export function HistoryTab({ on, gen }: { on: boolean; gen: number }) {
  const ws = useWs();
  const { t } = ws;
  const [recs, setRecs] = useState<Rows<HistoryRecording>>(undefined);
  const [sums, setSums] = useState<Rows<HistorySummary>>(undefined);

  const load = useCallback(async () => {
    const [r, sm] = await Promise.all([
      ws.json<unknown>('/recordings?limit=50'),
      ws.json<unknown>('/summaries?limit=50'),
    ]);
    /* `ws.json` answers three ways. STALE (the operator has moved to another workspace)
       changes nothing: what is on screen belongs to the read that is replacing it. `null`
       (the request failed) and a body that is not a list both become `null` here, which the
       lists draw as "could not load", never as an empty history. */
    if (r !== STALE) setRecs(asRows<HistoryRecording>(r));
    if (sm !== STALE) setSums(asRows<HistorySummary>(sm));
  }, [ws]);

  useEffect(() => { if (on && ws.ready) void load(); }, [on, gen, ws.ready, load]);

  /* Without a workspace there is no scope header, and the recordings route answers an unscoped
     superadmin with EVERY tenant's calls — a listing from all customers under one workspace's
     name. Nothing loads until a workspace is chosen. */
  if (!ws.ready) return <div className="empty">{t('con.tenant.pick')}</div>;

  return (
    <>
      <RecordingsList
        t={t}
        heading={t('tn.hist.rec')}
        rows={recs}
        emptyText={t('tn.hist.rec.none')}
        showWho
        onOpen={ws.openRecording}
        onRefresh={() => void load()}
      />
      <SummariesList t={t} heading={t('tn.hist.sum')} rows={sums} showWho onOpen={ws.openSummary} />
    </>
  );
}
