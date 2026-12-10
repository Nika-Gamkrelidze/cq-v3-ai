'use client';
import { useCallback, useEffect, useState } from 'react';
import type { CSSProperties, JSX } from 'react';
import { confirmDialog, showModal } from '@/components/ui/Modal';
import { Select } from '@/components/ui/Select';
import { toast } from '@/components/ui/Toast';
import { count, dateTime } from '@/lib/format';
import { useI18n } from '@/lib/useI18n';
import { SessionExpired, adminGet, adminSend, errText } from './api';
import type { AnonLimits, IpRule, VisitorRow, VisitorsPayload } from './api';
import {
  DEFAULT_PERIOD, IP_RULE_KEYS, PERIODS, looksLikeIp, nextVisitorSort, pageSpan, parseIpRule,
  ruleFormOf, ruleStatus, unblockVerb, usd, visitorsQuery,
} from './logic';
import { CheckRow, Msg, type Note } from './parts';

/* Who used the public app without an account, what each address cost, and the operator's rule
   for an address.

   Two cards under the anonymous limits. THE VISITORS LIST answers "who is spending": one row
   per IP address over the chosen period, sorted and paged by the server, with today's spend
   beside it because today is what the caps compare. THE RULES LIST is every rule there is,
   including one for an address that has not been seen for months: a block must stay visible
   after the visitor it was made for stops showing up in the first list.

   IT LOADS ONLY WHILE ITS TAB IS OPEN (`active`), unlike the limits form above it, which loads
   with the console. The list is a report over the usage table, not a settings blob; the console
   has no reason to run it for an operator who came to add a tenant. Coming back to the tab
   loads it again, which is also what keeps "today" current.

   Addresses are personal data. The server erases them after `keep_days` (90) and the card
   says so, because an operator who cannot find last spring's visitor should learn why here. */

type Translate = (key: string, vars?: Record<string, string | number>) => string;
type Sort = { key: string; dir: 'asc' | 'desc' };
type RuleBodyIn = { blocked: boolean; limits: Record<string, number>; note: string | null };

const PAGE = 50;
const NUM: CSSProperties = { textAlign: 'right', fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' };

const rulePath = (ip: string) => `/admin/anonymous/ip-rules/${encodeURIComponent(ip)}`;

export default function VisitorsPanel({
  active, tier, epoch,
}: {
  active: boolean;
  /** The anonymous tier as last loaded or saved: the rule dialog shows its numbers as the
      placeholders, "leave it empty and the address gets THIS". */
  tier: AnonLimits;
  /** Bumped when the limits form saves, so the caps in the summary are the ones just set. */
  epoch: number;
}): JSX.Element {
  const { t } = useI18n();

  const [days, setDays] = useState<string>(DEFAULT_PERIOD);
  const [q, setQ] = useState('');
  const [needle, setNeedle] = useState('');
  const [sort, setSort] = useState<Sort>({ key: 'last_seen', dir: 'desc' });
  const [offset, setOffset] = useState(0);
  const [nonce, setNonce] = useState(0);

  const [data, setData] = useState<VisitorsPayload | null>(null);
  const [rules, setRules] = useState<IpRule[]>([]);
  const [loading, setLoading] = useState(false);
  const [note, setNote] = useState<Note | null>(null);

  // One request per pause in typing, and the search starts again from the first page.
  useEffect(() => {
    const id = setTimeout(() => { setNeedle(q.trim()); setOffset(0); }, 250);
    return () => clearTimeout(id);
  }, [q]);

  useEffect(() => {
    if (!active) return;
    const ctl = new AbortController();
    setLoading(true);
    const path = `/admin/anonymous/visitors${visitorsQuery({
      days, q: needle, sort: sort.key, dir: sort.dir, limit: PAGE, offset,
    })}`;
    adminGet<VisitorsPayload>(path, ctl.signal)
      .then(d => {
        if (ctl.signal.aborted) return;
        setData(d && Array.isArray(d.rows) ? d : null);
        setNote(null);
        setLoading(false);
      })
      .catch(e => {
        if (ctl.signal.aborted || e instanceof SessionExpired) return;
        setLoading(false);
        setNote({ kind: 'err', text: errText(e, t) });
      });
    return () => ctl.abort();
    // `t` is left out on purpose: a language switch must not run the report again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, days, needle, sort.key, sort.dir, offset, nonce, epoch]);

  useEffect(() => {
    if (!active) return;
    let live = true;
    adminGet<{ rules?: IpRule[] }>('/admin/anonymous/ip-rules')
      .then(d => { if (live) setRules(Array.isArray(d?.rules) ? d.rules : []); })
      .catch(() => {});
    return () => { live = false; };
  }, [active, nonce]);

  const reload = useCallback(() => setNonce(n => n + 1), []);

  /** PUT or DELETE one rule. null = done; a sentence = the server's reason for refusing;
      the empty string = the session expired and the page is already leaving, so say nothing. */
  const sendRule = useCallback(async (ip: string, body: RuleBodyIn | null): Promise<string | null> => {
    try {
      if (body) await adminSend('PUT', rulePath(ip), body);
      else await adminSend('DELETE', rulePath(ip));
      reload();
      return null;
    } catch (e) {
      if (e instanceof SessionExpired) return '';
      return errText(e, t);
    }
  }, [reload, t]);

  const report = (err: string | null, okKey: string) => {
    if (err === null) toast(t(okKey), 'ok');
    else if (err) toast(err, 'err');
  };

  const block = async (ip: string, rule: VisitorRow['rule']) => {
    if (!(await confirmDialog(t('vst.block.confirm', { ip }), { ok: t('vst.act.block') }))) return;
    report(await sendRule(ip, { blocked: true, limits: rule?.limits || {}, note: rule?.note || null }),
      'vst.blocked.done');
  };

  const unblock = async (ip: string, rule: NonNullable<VisitorRow['rule']>) => {
    const body = unblockVerb(rule) === 'put'
      ? { blocked: false, limits: rule.limits, note: rule.note }
      : null;
    report(await sendRule(ip, body), 'vst.unblocked.done');
  };

  const removeRule = async (ip: string) => {
    if (!(await confirmDialog(t('vst.rule.remove.confirm', { ip }), { ok: t('vst.act.remove') }))) return;
    report(await sendRule(ip, null), 'vst.rule.removed');
  };

  const editRule = (ip: string | null, rule: VisitorRow['rule']) => {
    void showModal(close => (
      <RuleBody ip={ip} rule={rule} tier={tier} t={t} save={sendRule} close={close} />
    ), { maxWidth: '620px' });
  };

  const onSort = (key: string) => { setSort(s => nextVisitorSort(s, key)); setOffset(0); };

  const periodOptions = PERIODS.map(p => ({ value: p, label: t(`vst.period.${p}`) }));
  const rows = data?.rows || [];
  const sum = data?.summary;
  const keep = data?.keep_days ?? 90;
  const span = pageSpan(data?.offset ?? 0, data?.limit ?? PAGE, data?.total ?? 0);
  const totalCap = Number(data?.caps?.max_usd_total_per_day) || 0;

  const th = (key: string, label: string, num = true) => (
    <th
      aria-sort={sort.key === key ? (sort.dir === 'asc' ? 'ascending' : 'descending') : 'none'}
      style={{ textAlign: num ? 'right' : 'left', whiteSpace: 'nowrap' }}
    >
      <button type="button" style={HEAD_BTN} onClick={() => onSort(key)}>
        {label}{sort.key === key ? (sort.dir === 'asc' ? ' ▲' : ' ▼') : ''}
      </button>
    </th>
  );

  return (
    <>
      <div className="card">
        <div
          className="inline"
          style={{ justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap', rowGap: 8 }}
        >
          <h3 style={{ margin: 0 }}>{t('vst.heading')}</h3>
          <div className="inline" style={{ gap: 8, flexWrap: 'wrap' }}>
            <Select
              value={days}
              onChange={v => { setDays(v); setOffset(0); }}
              options={periodOptions}
              ariaLabel={t('vst.period')}
              style={{ minWidth: 150 }}
            />
            <input
              value={q}
              onChange={e => setQ(e.target.value)}
              placeholder={t('vst.search')}
              aria-label={t('vst.search')}
              style={{ width: 200 }}
            />
            <button className="ghost" type="button" onClick={reload}>{t('btn.refresh')}</button>
          </div>
        </div>
        <p className="hint">{t('vst.desc', { days: keep })}</p>

        {sum ? (
          <p style={{ margin: '10px 0 4px', fontSize: 13.5 }}>
            {t('vst.summary', {
              visitors: count(sum.visitors), calls: count(sum.calls), tokens: count(sum.tokens),
              cost: usd(sum.cost_usd),
            })}
            {' '}
            <strong>
              {totalCap > 0
                ? t('vst.today.cap', { spent: usd(sum.today_usd), cap: usd(totalCap) })
                : t('vst.today', { spent: usd(sum.today_usd) })}
            </strong>
          </p>
        ) : null}
        {sum && sum.unpriced_calls > 0 ? (
          <p className="hint">{t('vst.unpriced', { n: count(sum.unpriced_calls) })}</p>
        ) : null}
        {data && data.no_address.calls > 0 ? (
          <p className="hint">
            {t('vst.noaddress', {
              n: count(data.no_address.calls), tokens: count(data.no_address.tokens),
              cost: usd(data.no_address.cost_usd),
            })}
          </p>
        ) : null}

        <div style={{ marginTop: 6 }}>
          {!data ? (
            loading ? <div className="empty" role="status"><span className="spinner" aria-hidden="true" /></div> : null
          ) : !rows.length ? (
            <div className="empty">{needle ? t('vst.nomatch') : t('vst.none')}</div>
          ) : (
            <div aria-busy={loading} style={{ opacity: loading ? 0.6 : 1, transition: 'opacity .15s' }}>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      {th('ip', t('vst.th.ip'), false)}
                      {th('first_seen', t('vst.th.first'), false)}
                      {th('last_seen', t('vst.th.last'), false)}
                      {th('calls', t('vst.th.calls'))}
                      {th('tokens', t('vst.th.tokens'))}
                      {th('cost_usd', t('vst.th.cost'))}
                      {th('today_usd', t('vst.th.today'))}
                      {th('analyses', t('vst.th.analyses'))}
                      {th('tts', t('vst.th.tts'))}
                      {th('conversions', t('vst.th.conv'))}
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map(r => (
                      <tr key={r.ip}>
                        <td style={{ whiteSpace: 'nowrap' }}>
                          <code>{r.ip}</code>{' '}
                          <StatusChip rule={r.rule} t={t} />
                        </td>
                        <td className="hint">{dateTime(r.first_seen)}</td>
                        <td className="hint">{dateTime(r.last_seen)}</td>
                        <td style={NUM}>{count(r.calls)}</td>
                        <td style={NUM}>{count(r.tokens)}</td>
                        <td style={NUM}>
                          {usd(r.cost_usd)}
                          {r.unpriced_calls > 0 ? (
                            <span className="hint" title={t('vst.unpriced.cell', { n: count(r.unpriced_calls) })}> *</span>
                          ) : null}
                        </td>
                        <td style={NUM} title={t('vst.today.tokens', { n: count(r.today_tokens) })}>
                          {usd(r.today_usd)}
                        </td>
                        <td style={NUM}>{count(r.analyses)}</td>
                        <td style={NUM}>{count(r.tts)}</td>
                        <td style={NUM}>{count(r.conversions)}</td>
                        <td className="inline">
                          {r.rule?.blocked ? (
                            <button className="ghost" type="button" style={ROW_BTN} onClick={() => unblock(r.ip, r.rule!)}>
                              {t('vst.act.unblock')}
                            </button>
                          ) : (
                            <button className="danger" type="button" style={ROW_BTN} onClick={() => block(r.ip, r.rule)}>
                              {t('vst.act.block')}
                            </button>
                          )}
                          <button className="ghost" type="button" style={ROW_BTN} onClick={() => editRule(r.ip, r.rule)}>
                            {t('vst.act.limits')}
                          </button>
                          {r.rule ? (
                            <button className="ghost" type="button" style={ROW_BTN} onClick={() => removeRule(r.ip)}>
                              {t('vst.act.remove')}
                            </button>
                          ) : null}
                          <a
                            className="btn-ghost"
                            style={{ ...ROW_BTN, textDecoration: 'none' }}
                            href={`/usage?tab=calls&ip=${encodeURIComponent(r.ip)}`}
                          >
                            {t('vst.act.calls')}
                          </a>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div
                className="inline"
                style={{ justifyContent: 'space-between', marginTop: 10, flexWrap: 'wrap', rowGap: 8 }}
              >
                <span className="hint">{t('vst.page', { from: span.from, to: span.to, total: count(data.total) })}</span>
                <div className="inline" style={{ gap: 8 }}>
                  <button
                    className="ghost"
                    type="button"
                    disabled={loading || data.offset <= 0}
                    onClick={() => setOffset(Math.max(0, data.offset - data.limit))}
                  >
                    {t('vst.prev')}
                  </button>
                  <button
                    className="ghost"
                    type="button"
                    disabled={loading || data.offset + data.limit >= data.total}
                    onClick={() => setOffset(data.offset + data.limit)}
                  >
                    {t('vst.next')}
                  </button>
                </div>
              </div>
            </div>
          )}
        </div>
        <Msg note={note} />
      </div>

      <div className="card">
        <div
          className="inline"
          style={{ justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap', rowGap: 8 }}
        >
          <h3 style={{ margin: 0 }}>{t('vst.rules.heading')}</h3>
          <button className="primary" type="button" onClick={() => editRule(null, null)}>
            {t('vst.rules.add')}
          </button>
        </div>
        <p className="hint">{t('vst.rules.desc')}</p>
        <div style={{ marginTop: 6 }}>
          {!rules.length ? (
            <div className="empty">{t('vst.rules.none')}</div>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>{t('vst.th.ip')}</th>
                    <th>{t('vst.th.status')}</th>
                    <th>{t('vst.th.limits')}</th>
                    <th>{t('vst.th.note')}</th>
                    <th>{t('vst.th.updated')}</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {rules.map(r => (
                    <tr key={r.ip}>
                      <td style={{ whiteSpace: 'nowrap' }}><code>{r.ip}</code></td>
                      <td><StatusChip rule={r} t={t} /></td>
                      <td className="hint">{limitsLine(r.limits, t)}</td>
                      <td className="hint">{r.note || ''}</td>
                      <td className="hint">{dateTime(r.updated_at)}</td>
                      <td className="inline">
                        <button className="ghost" type="button" style={ROW_BTN} onClick={() => editRule(r.ip, r)}>
                          {t('vst.act.edit')}
                        </button>
                        <button className="danger" type="button" style={ROW_BTN} onClick={() => removeRule(r.ip)}>
                          {t('vst.act.remove')}
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </>
  );
}

const HEAD_BTN: CSSProperties = {
  background: 'none', border: 0, padding: 0, font: 'inherit', color: 'inherit', cursor: 'pointer',
};

/** The row buttons, smaller than the app's pill: a visitor's row has ten numbers and up to four
    actions, and full-size pills would push the numbers off the screen. */
const ROW_BTN: CSSProperties = { padding: '6px 12px', fontSize: 12.5, whiteSpace: 'nowrap' };

function StatusChip({
  rule, t,
}: {
  rule: { blocked: boolean; limits: Record<string, number>; note?: string | null } | null;
  t: Translate;
}): JSX.Element | null {
  const status = ruleStatus(rule);
  if (!status) return null;
  return (
    <span className={`pill ${status === 'blocked' ? 'off' : 'pending'}`} title={rule?.note || undefined}>
      {t(status === 'blocked' ? 'vst.status.blocked' : 'vst.status.own')}
    </span>
  );
}

/** A rule's own limits as one line: "Max analyses / day: 10 · Max tokens / day: 50,000". */
function limitsLine(limits: Record<string, number>, t: Translate): string {
  return IP_RULE_KEYS
    .filter(([key]) => limits && limits[key] !== undefined && limits[key] !== null)
    .map(([key, label, kind]) => `${t(label)}: ${kind === 'money' ? usd(limits[key]) : count(limits[key])}`)
    .join(' · ');
}

/* ------------------------------------------------------------- the rule dialog */

/** One address's rule, whole: the PUT REPLACES it, so a box left empty is not "unchanged", it
    is "the normal limit", and the placeholder shows which number that is.

    Used for a new rule too (`ip` null): then the address is the first box. It is checked for
    shape here only to catch a typo before the request; the server's refusal, when it comes, is
    a sentence and is shown as it is. */
function RuleBody({
  ip, rule, tier, t, save, close,
}: {
  ip: string | null;
  rule: VisitorRow['rule'];
  tier: AnonLimits;
  t: Translate;
  save: (ip: string, body: RuleBodyIn | null) => Promise<string | null>;
  close: (v?: unknown) => void;
}): JSX.Element {
  const [addr, setAddr] = useState(ip || '');
  const [blocked, setBlocked] = useState(!!rule?.blocked);
  const [values, setValues] = useState<Record<string, string>>(() => ruleFormOf(rule?.limits));
  const [noteText, setNoteText] = useState(rule?.note || '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const submit = async () => {
    const target = (ip || addr).trim();
    if (!looksLikeIp(target)) { setError(t('vst.rule.badip')); return; }
    const parsed = parseIpRule(values);
    if (!parsed.ok) { setError(t('vst.rule.badnumber')); return; }
    if (!blocked && !Object.keys(parsed.limits).length) { setError(t('vst.rule.empty')); return; }
    setBusy(true);
    try {
      const err = await save(target, { blocked, limits: parsed.limits, note: noteText.trim() || null });
      if (err === null) { toast(t('vst.rule.saved'), 'ok'); close(true); }
      else if (err) setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <h3 style={{ marginTop: 0 }}>{t('vst.rule.title')}</h3>
      {ip ? (
        <p className="hint" style={{ marginTop: -6 }}><code>{ip}</code></p>
      ) : (
        <>
          <label htmlFor="ipr-ip">{t('vst.th.ip')}</label>
          <input
            id="ipr-ip"
            value={addr}
            onChange={e => setAddr(e.target.value)}
            placeholder="203.0.113.7"
            autoComplete="off"
            spellCheck={false}
          />
        </>
      )}
      <CheckRow checked={blocked} onChange={setBlocked} style={{ marginTop: 12 }}>
        <span>{t('vst.rule.blocked')}</span>
      </CheckRow>
      <p className="hint">{t('vst.rule.blocked.hint')}</p>

      <h4>{t('vst.rule.limits')}</h4>
      <div className="row">
        {IP_RULE_KEYS.map(([key, label, kind]) => (
          <div key={key}>
            <label htmlFor={`ipr-${key}`}>{t(label)}</label>
            <input
              id={`ipr-${key}`}
              type="number"
              min={0}
              step={kind === 'money' ? '0.01' : 1}
              value={values[key]}
              placeholder={String((tier as Record<string, unknown>)[key] ?? '')}
              onChange={e => setValues(v => ({ ...v, [key]: e.target.value }))}
            />
          </div>
        ))}
      </div>
      <p className="hint">{t('vst.rule.limits.hint')}</p>

      <label htmlFor="ipr-note">{t('vst.th.note')}</label>
      <input
        id="ipr-note"
        value={noteText}
        maxLength={300}
        onChange={e => setNoteText(e.target.value)}
        placeholder={t('vst.rule.note.ph')}
      />

      {error ? <div className="msg err">{error}</div> : null}
      <div className="actions">
        <button className="ghost" type="button" onClick={() => close(false)}>{t('btn.cancel')}</button>
        <button className="primary" type="button" onClick={submit} disabled={busy}>{t('btn.save')}</button>
      </div>
    </>
  );
}
