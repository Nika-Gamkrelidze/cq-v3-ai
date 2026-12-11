'use client';
/* History — four lists, one per thing this account can produce.
   ============================================================
   Recordings and Summaries are the lists a workspace's History draws too, so the lists
   themselves are `components/history/Lists.tsx`. This file is the account's half: reading at
   scope `'user'`, acting on a 401, what opening a row does here, and the two lists only an
   account has (speech clips, converter batches).

   Every list reads through `listJson` below, and the reason a list holds THREE values rather
   than an array is written up in `components/history/logic.ts::Rows`, in
   `lib/session.ts::apiGetOrNull` and in MIGRATION.md's list of decisions the port must
   preserve: `null` means "the request failed", `[]` means "the account genuinely has none".
   Collapsing them tells someone their history is empty when the server is merely down. A
   list that has not been read yet is `undefined` and draws nothing, for the same reason. */

import { useCallback, useEffect, useRef, useState } from 'react';
import { AudioPlayer, type PlayerHandle } from '@/components/AudioPlayer';
import { ListBody, RecordingsList, SummariesList } from '@/components/history/Lists';
import { asRows, type HistoryRecording, type HistorySummary, type Rows } from '@/components/history/logic';
import { toast } from '@/components/ui/Toast';
import { bytes as human, dateTime } from '@/lib/format';
import { ApiError, apiBlob, apiGet, apiMessage, downloadAuthed } from '@/lib/session';
import { useI18n } from '@/lib/useI18n';
import { expiryLabel } from '@/lib/expiry';
import type { ConversionRow, TtsRow } from './types';

export interface HistoryPanelProps {
  /** The tab is on screen. Lists are (re)read when it becomes so, exactly as `showTab` does. */
  active: boolean;
  /** Bumped by a finished conversion, so a batch that lands while History is already open
      shows up without a manual refresh. */
  conversionEpoch: number;
  onUnauthorized: () => void;
  onOpen: (kind: 'rec' | 'sum', id: string) => void;
}

export function HistoryPanel({ active, conversionEpoch, onUnauthorized, onOpen }: HistoryPanelProps) {
  const { t } = useI18n();

  const [recs, setRecs] = useState<Rows<HistoryRecording>>(undefined);
  const [sums, setSums] = useState<Rows<HistorySummary>>(undefined);
  const [clips, setClips] = useState<Rows<TtsRow>>(undefined);
  const [convs, setConvs] = useState<Rows<ConversionRow>>(undefined);

  const player = useRef<PlayerHandle>(null);
  const playingPath = useRef('');
  const [loadingClip, setLoadingClip] = useState('');

  /* Read a JSON list defensively: an error body or an expired-token payload must never reach
     `.map` / `.length`. `apiGetOrNull` would swallow the 401 this page has to act on, so the
     three-value contract is rebuilt here around `apiGet`. */
  const listJson = useCallback(async <T,>(path: string): Promise<T[] | null> => {
    try {
      return asRows<T>(await apiGet<unknown>(path, { scope: 'user' }));
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onUnauthorized();
      return null;
    }
  }, [onUnauthorized]);

  const loadConversions = useCallback(async () => {
    setConvs(await listJson<ConversionRow>('/convert/history?limit=25'));
  }, [listJson]);

  const load = useCallback(() => {
    void (async () => setRecs(await listJson<HistoryRecording>('/recordings?limit=25')))();
    void (async () => setSums(await listJson<HistorySummary>('/summaries?limit=25')))();
    void (async () => setClips(await listJson<TtsRow>('/tts/history?limit=25')))();
    void loadConversions();
  }, [listJson, loadConversions]);

  useEffect(() => { if (active) load(); }, [active, load]);
  // A batch that finished while this tab was already open.
  useEffect(() => { if (active && conversionEpoch) void loadConversions(); }, [conversionEpoch, active, loadConversions]);

  /* The clip route is scope-checked, so the <audio> cannot fetch it by URL — the bytes come
     down with the session header once and play from an object URL. One player for the tab,
     re-pointed; a second one would leave a second play bar on the page. */
  async function playClip(path: string) {
    if (playingPath.current === path) { player.current?.toggle(); return; }
    setLoadingClip(path);
    try {
      const blob = await apiBlob(path, { scope: 'user' });
      playingPath.current = path;
      player.current?.load(URL.createObjectURL(blob), 'speech.mp3');
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onUnauthorized();
      // Not yours, never existed and already purged are ONE answer from the server (404), so
      // the only honest thing to say is that the clip is no longer there.
      else toast(e instanceof ApiError && e.status === 404 ? t('ac.hist.gone') : apiMessage(e, t), 'err');
    } finally {
      setLoadingClip('');
    }
  }

  return (
    <>
      {/* The two lists a workspace has too. No "By" column: this history has one author. And
          its own empty line, because an account may have analysis switched off, so "upload a
          call in Analyse" would point at a tab it does not have. */}
      <RecordingsList
        t={t}
        heading={t('ac.hist.recordings')}
        rows={recs}
        emptyText={t('ac.hist.none.rec')}
        onOpen={id => onOpen('rec', id)}
        onRefresh={load}
      />
      <SummariesList t={t} heading={t('ac.hist.summaries')} rows={sums} onOpen={id => onOpen('sum', id)} />

      {/* The account's own two lists. Their headings sit as the shared cards' do, so the four
          cards of this tab read as one set. */}
      <div className="card">
        <h3 style={{ margin: '0 0 12px' }}>{t('ac.hist.tts')}</h3>
        <div>
          <ListBody t={t} rows={clips} emptyText={t('ac.hist.none.tts')}>
            {list => (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>{t('f.text')}</th>
                      <th className="hide-md">{t('th.lang')}</th>
                      <th>{t('th.when')}</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {list.map(r => (
                      <tr key={r.id}>
                        <td>{r.text || '—'}</td>
                        <td className="hide-md">{r.language_code || '—'}</td>
                        <td className="hint">{dateTime(r.created_at)}</td>
                        <td>
                          {r.has_audio && r.audio_url ? (
                            <button
                              type="button" className="act"
                              title={t('ac.hist.play')} aria-label={t('ac.hist.play')}
                              disabled={loadingClip === r.audio_url}
                              onClick={() => void playClip(r.audio_url as string)}
                            >
                              ▶
                            </button>
                          ) : (
                            <span className="hint">{t('ac.hist.gone')}</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </ListBody>
        </div>
        <AudioPlayer ref={player} />
      </div>

      <div className="card">
        <h3 style={{ margin: '0 0 12px' }}>{t('ac.hist.conversions')}</h3>
        <div>
          <ListBody t={t} rows={convs} emptyText={t('ac.hist.none.conv')}>
            {list => (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>{t('cv.format')}</th>
                      <th>{t('ac.th.files')}</th>
                      <th className="hide-md">{t('th.size')}</th>
                      <th>{t('th.when')}</th>
                      <th>{t('ac.th.expires')}</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {list.map(r => (
                      <tr key={r.token}>
                        <td>{r.format || '—'}</td>
                        <td>{Number(r.file_count) || 0}</td>
                        <td className="hide-md">{human(r.total_bytes)}</td>
                        <td className="hint">{dateTime(r.created_at)}</td>
                        <td className="hint">{expiryLabel(r.expires_at, t) || '—'}</td>
                        <td>
                          {r.download_path ? (
                            <button
                              type="button" className="act"
                              title={t('cv.download')} aria-label={t('cv.download')}
                              onClick={() => {
                                void downloadAuthed(r.download_path as string, 'converted.zip', { scope: 'user' })
                                  .catch((e: unknown) => {
                                    if (e instanceof ApiError && e.status === 401) { onUnauthorized(); return; }
                                    toast(apiMessage(e, t), 'err');
                                  });
                              }}
                            >
                              {/* Same glyph as the player's download control, and an inline SVG
                                  for the same reason: U+2B73 is missing from the Georgian and
                                  Russian font stacks and rendered as a tofu box. */}
                              <svg
                                className="cq-i" viewBox="0 0 16 16" width="15" height="15" aria-hidden="true"
                                focusable="false" fill="none" stroke="currentColor" strokeWidth="1.5"
                                strokeLinecap="round" strokeLinejoin="round"
                              >
                                <path d="M8 2.5v7.5m0 0L5.2 7.2M8 10l2.8-2.8" />
                                <path d="M2.8 12.2v.8a1.2 1.2 0 0 0 1.2 1.2h8a1.2 1.2 0 0 0 1.2-1.2v-.8" />
                              </svg>
                            </button>
                          ) : (
                            <span className="hint">{t('ac.hist.expired')}</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </ListBody>
        </div>
      </div>
    </>
  );
}
