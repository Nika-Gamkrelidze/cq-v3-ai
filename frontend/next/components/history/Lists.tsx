'use client';
/* The history lists two pages share: Recordings and Summaries.
   =============================================================
   A workspace's History tab (`app/workspace/HistoryTab.tsx`) and a registered account's
   (`app/account/HistoryPanel.tsx`) list the same two things from the same two routes. Each of
   those files is now a mount: it does the reading (its own scope, its own way of noticing a
   401 or a workspace the operator has left) and hands the rows here. What a row looks like,
   what an empty list and a failed read say, and what opening a row means are decided once,
   in this file and in `logic.ts`.

   What a mount still chooses, because it really differs:
     - the HEADING. Each page's own key, because the sidebar's search finds a list by it
       (`lib/navFeatures.ts`);
     - `showWho`. Every user of a workspace sees the same History, so who ran a row is what
       makes it attributable; an account's history has one author and no such column;
     - the empty Recordings line, which on the workspace points at its Analyse tab (an
       account may have analysis switched off).

   The account's two other lists (speech clips, converter batches) stay in its own file. They
   use `ListBody` from here, so all four tell "not read yet", "failed" and "none" apart the
   same way. */

import type { KeyboardEvent, ReactNode } from 'react';
import { dateTime, durationOrEmpty, EMPTY } from '@/lib/format';
import {
  callCount, excerpt, listState, ranKeys, recordingName, sourceKey, statusPill,
  type HistoryRecording, type HistorySummary, type Rows,
} from './logic';
import s from './history.module.css';

type T = (key: string, vars?: Record<string, string | number>) => string;

/** The three things a list can be before it is a table. See `Rows` for why there are three. */
export function ListBody<R>({ t, rows, emptyText, children }: {
  t: T;
  rows: Rows<R>;
  emptyText: string;
  children: (rows: R[]) => ReactNode;
}) {
  const state = listState(rows);
  if (state === 'reading') return null;
  if (state === 'failed') return <div className="msg err">{t('err.unavailable')}</div>;
  if (state === 'none') return <div className="empty">{emptyText}</div>;
  return <>{children(rows as R[])}</>;
}

/* A row is not a dead end: the whole row opens it in Analyse, by click, Enter or Space. It is
   a button to assistive technology and keeps its cells as its name (no `aria-label`, which
   would replace "which recording" with the same four words on every row); the title says
   what opening does. */
function opens(t: T, go: () => void) {
  return {
    className: s.open,
    tabIndex: 0,
    role: 'button',
    title: t('tn.hist.open'),
    onClick: go,
    onKeyDown: (e: KeyboardEvent) => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); }
    },
  };
}

/* Who ran it. A row created before the name was recorded says so rather than showing a bare
   dash. */
function Who({ t, name }: { t: T; name?: string | null }) {
  return name ? <span className="chip">{name}</span> : <span className="hint">{t('tn.who.unknown')}</span>;
}

export function RecordingsList({ t, heading, rows, emptyText, showWho = false, onOpen, onRefresh }: {
  t: T;
  heading: string;
  rows: Rows<HistoryRecording>;
  emptyText: string;
  showWho?: boolean;
  /** Re-open the recording in the page's Analyse screen. */
  onOpen: (id: string) => void;
  /** Read every list of the page again; the button sits on this card because it is the first. */
  onRefresh: () => void;
}) {
  return (
    <div className="card">
      <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center' }}>
        <h3 style={{ margin: 0 }}>{heading}</h3>
        <button type="button" className="ghost" onClick={onRefresh}>{t('btn.refresh')}</button>
      </div>
      <div style={{ marginTop: 12 }}>
        <ListBody t={t} rows={rows} emptyText={emptyText}>
          {list => (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>{t('th.file')}</th>
                    <th className={s.tight}>{t('tn.th.source')}</th>
                    <th>{t('th.status')}</th>
                    <th className={s.tight}>{t('th.lang')}</th>
                    <th className={`${s.tight} hide-md`}>{t('tn.th.length')}</th>
                    <th className="hide-md">{t('tn.th.ran')}</th>
                    {showWho ? <th className={s.tight}>{t('tn.th.who')}</th> : null}
                    <th>{t('th.when')}</th>
                  </tr>
                </thead>
                <tbody>
                  {list.map(x => {
                    const name = recordingName(x);
                    const ran = ranKeys(x.ran);
                    return (
                      <tr key={x.id} {...opens(t, () => onOpen(x.id))}>
                        <td>{name === null ? EMPTY : 'key' in name ? t(name.key) : name.text}</td>
                        <td className={s.tight}><span className="chip">{t(sourceKey(x.source))}</span></td>
                        <td><span className={`pill ${statusPill(x.status)}`}>{x.status}</span></td>
                        <td className={s.tight}>{x.language || EMPTY}</td>
                        <td className={`${s.tight} hide-md`}>{durationOrEmpty(x.duration_s)}</td>
                        <td className="hide-md">
                          {ran.length
                            ? ran.map(k => <span className="chip" key={k}>{t(k)}</span>)
                            : <span className="hint">{EMPTY}</span>}
                        </td>
                        {showWho ? <td className={s.tight}><Who t={t} name={x.created_by} /></td> : null}
                        <td className="hint">{dateTime(x.created_at)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </ListBody>
      </div>
    </div>
  );
}

export function SummariesList({ t, heading, rows, showWho = false, onOpen }: {
  t: T;
  heading: string;
  rows: Rows<HistorySummary>;
  showWho?: boolean;
  /** Re-open the summary, with its calls, in the page's Analyse screen. */
  onOpen: (id: string) => void;
}) {
  return (
    <div className="card">
      <h3 style={{ margin: '0 0 12px' }}>{heading}</h3>
      <ListBody t={t} rows={rows} emptyText={t('tn.hist.sum.none')}>
        {list => (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th className={s.tight}>{t('tn.th.calls')}</th>
                  <th>{t('tn.th.summary')}</th>
                  <th className={s.tight}>{t('th.lang')}</th>
                  {showWho ? <th className={s.tight}>{t('tn.th.who')}</th> : null}
                  <th>{t('th.when')}</th>
                </tr>
              </thead>
              <tbody>
                {list.map(x => (
                  <tr key={x.id} {...opens(t, () => onOpen(x.id))}>
                    <td className={s.tight}>{callCount(x.call_count)}</td>
                    <td>{excerpt(x.short_summary) || EMPTY}</td>
                    <td className={s.tight}>{x.language || EMPTY}</td>
                    {showWho ? <td className={s.tight}><Who t={t} name={x.created_by} /></td> : null}
                    <td className="hint">{dateTime(x.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </ListBody>
    </div>
  );
}
