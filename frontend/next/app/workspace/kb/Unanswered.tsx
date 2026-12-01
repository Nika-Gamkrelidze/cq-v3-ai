'use client';
/* UNANSWERED QUESTIONS — what operators asked with Ask the KB and the knowledge base could not
   answer (backend/app/services/kb_ask.py `unanswered`).

   A question is listed when the knowledge base had nothing, two documents disagreed, the answer
   was cut off or failed, or an operator voted it 👎. Repeats are grouped, most asked first, and
   questions are stored masked for 30 days only. "Add to KB" opens Import → Paste text with the
   question filled in, so the missing answer is written where it will be found next time. */

import { useCallback, useEffect, useState } from 'react';
import { STALE, useWs } from '../ctx';

interface Item {
  question: string;
  asked: number;
  last_asked: string | null;
  not_found: number;
  conflicts: number;
  downvotes: number;
}

interface Body { days?: number; total?: number; answered?: number; downvoted?: number; items?: Item[] }

export function Unanswered({ on, gen, onAdd }: { on: boolean; gen: number; onAdd: (question: string) => void }) {
  const ws = useWs();
  const { t } = ws;
  const [state, setState] = useState<'idle' | 'loading' | 'failed'>('idle');
  const [d, setD] = useState<Body | null>(null);

  const load = useCallback(async () => {
    setState('loading');
    const body = await ws.json<Body>('/kb/ask/unanswered');
    if (body === STALE) return;
    if (!body || typeof body !== 'object') { setState('failed'); setD(null); return; }
    setState('idle');
    setD(body);
  }, [ws]);

  useEffect(() => { if (on && ws.ready) void load(); }, [on, gen, ws.ready, load]);

  const items = Array.isArray(d?.items) ? d!.items! : [];
  const why = (x: Item) => [
    x.not_found ? t('kb.ask.why.not_found', { n: x.not_found }) : '',
    x.conflicts ? t('kb.ask.why.conflict', { n: x.conflicts }) : '',
    x.downvotes ? t('kb.ask.why.down', { n: x.downvotes }) : '',
  ].filter(Boolean).join(' · ') || t('kb.ask.why.other');

  return (
    <div className="card">
      <div className="inline" style={{ justifyContent: 'space-between' }}>
        <h3 style={{ margin: 0 }}>{t('kb.ask.tab')}</h3>
        <button type="button" className="ghost" onClick={() => void load()}>{t('btn.refresh')}</button>
      </div>
      <div className="hint" style={{ marginTop: 6 }}>{t('kb.ask.lead', { days: d?.days ?? 30 })}</div>
      {d && state === 'idle' ? (
        <div className="hint" style={{ marginTop: 4 }}>
          {t('kb.ask.stats', { total: d.total ?? 0, answered: d.answered ?? 0, downvoted: d.downvoted ?? 0 })}
        </div>
      ) : null}
      <div style={{ marginTop: 14 }}>
        {state === 'loading' ? <div className="empty"><span className="spinner" /></div>
          : state === 'failed' ? <div className="msg err">{t('tkb.loadfail')}</div>
            : items.length ? (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>{t('kb.ask.col.question')}</th>
                      <th>{t('kb.ask.col.asked')}</th>
                      <th>{t('kb.ask.col.why')}</th>
                      <th>{t('kb.ask.col.last')}</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {items.map((x, i) => (
                      <tr key={i}>
                        <td style={{ whiteSpace: 'pre-wrap', maxWidth: 520 }}>{x.question}</td>
                        <td>{x.asked}</td>
                        <td>{why(x)}</td>
                        <td>{x.last_asked ? new Date(x.last_asked).toLocaleString() : ''}</td>
                        <td>
                          <button type="button" className="ghost" onClick={() => onAdd(x.question)}>
                            {t('kb.ask.add')}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : <div className="empty">{t('kb.ask.empty')}</div>}
      </div>
    </div>
  );
}
