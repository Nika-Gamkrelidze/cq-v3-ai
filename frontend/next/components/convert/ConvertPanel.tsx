'use client';
import { useCallback, useEffect, useRef, useState } from 'react';
import { Select } from '@/components/ui/Select';
import { Tip } from '@/components/ui/Tip';
import { toast } from '@/components/ui/Toast';
import { expiryLabel } from '@/lib/expiry';
import { bytes as human } from '@/lib/format';
import { ApiError, apiBase, apiGet, apiMessage, downloadAuthed, scopedHeaders } from '@/lib/session';
import { StreamError, xhrStream } from '@/lib/xhrStream';
import { useI18n } from '@/lib/useI18n';
import { Dropzone } from './Dropzone';
import {
  addFiles, applyFrame, batchRefusal, catalogOf, conversionAllowance, downloadPath, markNext,
  requeue, signsBatch, streamFailure, unwind, verdictOf,
  type Caps, type ConversionSnapshot, type DoneFrame, type FileFrame, type Format,
  type Refusal, type Row, type RowState, type Verdict,
} from './queue';

/* Audio converter: bulk transcode to the Asterisk formats, server-side. ONE panel, mounted by
   the public page (`/`) and by the account page (`/account`).
   ==========================================================================================
   It was two copies. What the two pages still do differently is listed here and nowhere else:
   the page says which it is with `variant`, and every difference below is read off that prop
   in the first lines of the component (who signs the batch is `./queue.ts::signsBatch`).

                                 variant="public"                variant="account"
     the format catalogue        no credential                   no credential
     the batch (`POST /convert`) NO credential, even signed in   the account's Bearer
     the ZIP                     a plain link                    fetched with the Bearer
     how long it is kept         the catalogue's two hours       the batch's own `expires_at`
     a server with no converter  the page takes its tab away     said in the panel
     a 401                       cannot happen (no credential)   `onUnauthorized`
     the visitor's allowance     files left today, under the     none: an account's is on
                                 button                          its Profile
     a finished batch            the banner is read again        the meters are read again,
                                                                 and History has a new row

   THE PUBLIC BATCH STAYS A GUEST REQUEST even for a signed-in account, and that is deliberate.
   The public page is open to signed-out visitors on purpose: the converter is useful on its
   own and is the cheapest thing this server runs (one ffmpeg process, no model call). Its
   allowance line and its "kept for N hours" line quote the ANONYMOUS numbers, so the batch has
   to be an anonymous one for them to be true. The ACCOUNT page signs the batch instead: it is
   kept for the account's retention window, it is listed in the account's History, and the
   download route is scope-checked, so the ZIP is fetched with the session header. Its
   remaining life is read from the batch's OWN `expires_at`, never from the catalogue's TTL
   constant, which is the anonymous two hours and would be a lie on an account whose batches
   live for days. Ownership is keyed on the principal, so the batch and its download are
   always made as the SAME principal: both unsigned, or both signed.

   ONE REQUEST PER BATCH, over XMLHttpRequest with `?stream=1`, because the request has two
   long phases and the person watching has to see both. Only `xhr.upload.onprogress` knows how
   many bytes have really left the browser; only the SSE frames that follow know how many files
   the server has really finished. `fetch()` reports neither and `EventSource` is GET-only so
   it cannot carry the upload. That machinery lives in `@/lib/xhrStream`, including the one
   subtle part, which is that whether the response is a STREAM or a plain JSON refusal is
   decided ONCE, off `Content-Type`, at `readyState === 2`.

   The batch comes back as one ZIP: forty files otherwise means forty save dialogs, and the
   archive is the only place a per-file name survives intact. A bare .alaw or .sln handed to a
   browser gets renamed or reinterpreted on its way to disk.

   The rules of the list itself (what may be added, which row a frame belongs to, what an
   unfinished run leaves behind) are `./queue.ts`: pure and tested. */

const ST_LABEL: Record<RowState, [key: string, pill: string]> = {
  queued: ['cv.st.queued', 'pending'],
  converting: ['cv.st.converting', 'processing'],
  done: ['cv.st.done', 'done'],
  failed: ['cv.st.failed', 'error'],
};

interface Shared {
  /** A batch spends conversion units: whatever the page shows of the allowance is read again
      when one ends, however it ended. */
  onSpent: () => void;
}

export type ConvertPanelProps =
  | (Shared & {
      /** The public page: see the table at the top of this file. */
      variant: 'public';
      /** The latest `GET /limits`, for the per-file allowance line under the button. */
      limits: ConversionSnapshot | null;
      /** The server has no converter: the tab and the panel go away entirely. */
      onUnavailable: () => void;
    })
  | (Shared & {
      /** The account page: see the table at the top of this file. */
      variant: 'account';
      /** The page's one funnel for an expired session. */
      onUnauthorized: () => void;
      /** A finished batch is a new History row. */
      onConverted: () => void;
    });

export function ConvertPanel(props: ConvertPanelProps) {
  const { t } = useI18n();

  /* ---- everything the two pages do differently, in one place ---- */
  const account = props.variant === 'account';
  /** The batch and its ZIP: both signed (the account's) or both unsigned (a guest's). */
  const signed = signsBatch(props.variant);
  const onUnavailable = props.variant === 'public' ? props.onUnavailable : undefined;
  const onUnauthorized = props.variant === 'account' ? props.onUnauthorized : undefined;
  const onConverted = props.variant === 'account' ? props.onConverted : undefined;
  const allowance = props.variant === 'public' ? conversionAllowance(props.limits) : null;
  const { onSpent } = props;

  const [formats, setFormats] = useState<Format[]>([]);
  const [format, setFormat] = useState('');
  const [caps, setCaps] = useState<Caps>({});
  const [rows, setRows] = useState<Row[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [dl, setDl] = useState<{ path: string; expires: string | null } | null>(null);
  const [verdict, setVerdict] = useState<Verdict | null>(null);
  const [prog, setProg] = useState<{ label: string; pct: number | null } | null>(null);

  const abortRef = useRef<(() => void) | null>(null);
  const loaded = useRef(false);

  /* ---- the catalogue ----
     Public on both pages, and the LIMITS ride along with it deliberately (`queue.ts::Caps`). */
  useEffect(() => {
    if (loaded.current) return;
    loaded.current = true;
    /* A definite "not here": a server that predates the converter, one with no ffmpeg, or a
       200 whose body is not the catalogue. On the public page that takes the tab away, because
       a tab that only ever apologises teaches a visitor that the site is broken. The account
       page's tab is a feature switch the operator owns (`/limits`), so there the panel stays
       and says so. */
    const notHere = () => { if (onUnavailable) onUnavailable(); else setErr(t('cv.unavailable')); };
    void (async () => {
      let body: unknown;
      try {
        body = await apiGet<unknown>('/convert/formats', { scope: 'public' });
      } catch (e) {
        if (e instanceof ApiError && (e.status === 404 || e.i18nKey === 'err.badresp')) notHere();
        // A transient 5xx leaves the panel up with the error showing: the whole API is
        // probably down and a reload is the fix.
        else setErr(t('err.unavailable'));
        return;
      }
      const cat = catalogOf(body);
      if (!cat) { notHere(); return; }
      setFormats(cat.formats);
      setCaps(cat.caps);
      setFormat(cat.start);
    })();
  }, [t, onUnavailable]);

  /* The catalogue says WHICH formats exist; the wording is ours, because "alaw" means nothing
     to the person choosing it. A format id we have no key for falls back to the server's own
     English, so a codec added server-side shows up rather than disappearing. */
  const label = (f: Format) => { const k = `cv.f.${f.id}`; const tr = t(k); return tr === k ? (f.label || f.id) : tr; };
  const describe = (f: Format) => { const k = `cv.f.${f.id}.d`; const tr = t(k); return tr === k ? (f.description || '') : tr; };
  const selected = formats.find(f => f.id === format) || null;

  /* ---- the queue ---- */

  const refusalText = (r: Refusal): string => (
    r.why === 'toobig' ? t('cv.toobig', { name: r.name, max: human(r.max) })
      : r.why === 'toomany' ? t('cv.toomany', { max: r.max })
        : t('cv.batchtoobig', { max: human(r.max) }));

  /** Any change to the list invalidates the ZIP built from the previous one, so the download
      goes away with it rather than quietly handing over the last batch's archive. */
  const clearResult = useCallback(() => {
    setDl(null);
    setVerdict(null);
    setRows(requeue);
  }, []);

  /* Computed from `rows` directly rather than inside a `setRows` updater: the refusal message
     is a second output of the same pass, and a React updater has to be pure. Under
     `reactStrictMode` it is called twice, which would fire the "too many files" line for a
     batch that was accepted. This runs from an event handler, where the closed-over `rows` is
     current. */
  const add = (picked: File[]) => {
    if (busy) return;                          // indices are in flight: do not move them
    const next = addFiles(rows, picked, caps);
    setRows(next.rows);
    setDl(null);
    setVerdict(null);
    setErr(next.refused ? refusalText(next.refused) : '');
  };

  /* ---- the run ---- */

  const summary = (v: Verdict): string =>
    v.ok === 0 ? t('cv.done.none')
      : v.fail === 0 ? t('cv.done.all', { n: v.ok })
        : t('cv.done.some', { ok: v.ok, total: v.total, fail: v.fail });

  const finish = (d: DoneFrame, note: string) => {
    const files = Array.isArray(d.files) ? d.files : [];
    setRows(prev => {
      let next = prev;
      for (const f of files) next = applyFrame(next, f, t('cv.fail'));
      return unwind(next);
    });

    const path = downloadPath(d);
    if (path) setDl({ path, expires: d.expires_at || null });

    const v = verdictOf(d, rows.length);
    setVerdict(v);
    /* A quota refusal is the server saying the daily allowance ran out part-way through. The
       files before it really did convert, so it is a note beside a real result, not a reason
       to throw the batch away. */
    const why = note || d.quota_refusal || '';
    if (why) setErr(why);
    if (v.ok > 0) toast(summary(v), v.fail ? 'info' : 'ok');
    onSpent();
    onConverted?.();
  };

  const run = async () => {
    setErr('');
    // The ref as well as the state: it is set in the same tick the request starts, so a
    // second click that lands before React has committed `busy` still finds it.
    if (busy || abortRef.current) return;
    if (!rows.length) { setErr(t('cv.nofiles')); return; }
    const refused = batchRefusal(rows, caps);
    if (refused) { setErr(refusalText(refused)); return; }

    clearResult();

    const fd = new FormData();
    for (const r of rows) fd.append('files', r.file, r.file.name);
    fd.append('format', format || '');

    setBusy(true);
    setProg({ label: t('cv.stage.upload'), pct: 0 });

    // How many files the server says are in the batch, and how many it has finished. Plain
    // variables, not state: the frames arrive several times a second and only the label reads
    // them.
    const seen = { total: rows.length, fin: 0 };

    const stream = xhrStream<DoneFrame>({
      url: `${apiBase()}/convert?stream=1`,
      body: fd,
      // Signed on the account page, and no credential at all on the public one, on purpose:
      // see the header of this file.
      headers: signed ? scopedHeaders('user') : {},
      terminal: ['done'],
      onUploadProgress: pct => setProg({ label: t('cv.stage.upload'), pct }),
      onUploadEnd: () => setProg({ label: t('cv.stage.queued'), pct: null }),
      onEvent: (name, data) => {
        const d = data as FileFrame;
        seen.total = Number(d.total) || seen.total;
        if (name === 'stage') {
          setRows(markNext);
          setProg({ label: t('cv.stage.converting', { done: 0, total: seen.total }), pct: 0 });
        } else if (name === 'progress') {
          seen.fin += 1;
          setRows(prev => markNext(applyFrame(prev, d, t('cv.fail'))));
          setProg({
            label: t('cv.stage.converting', { done: seen.fin, total: seen.total }),
            pct: seen.total ? (seen.fin / seen.total) * 100 : null,
          });
        }
      },
    });
    abortRef.current = stream.abort;

    try {
      const { data, note } = await stream.result;
      finish(data, note);
    } catch (e) {
      if (e instanceof DOMException && e.name === 'AbortError') {
        /* Whatever finished before the abort keeps its verdict; the one in flight goes back to
           queued, because we no longer have any idea what happened to it. A cancel is a quiet
           line, never a toast: the person asked for it. */
        setRows(unwind);
        setErr(t('cv.cancelled'));
        onSpent();
      } else if (onUnauthorized && e instanceof ApiError && e.status === 401) {
        // The session ended: the page's gate says so, once. Nothing was spent.
        onUnauthorized();
      } else {
        const view = e instanceof StreamError ? streamFailure(e.code, e.detail) : { kind: 'other' as const };
        const msg = view.kind === 'key' ? t(view.key) : view.kind === 'text' ? view.text : apiMessage(e, t);
        setErr(msg);
        toast(msg, 'err');
        onSpent();
      }
    } finally {
      abortRef.current = null;
      setBusy(false);
      /* One exit path for every ending: the bar goes away and the buttons come back.
         Unmounting it also means the next batch never opens with an animation of the last
         one draining away. */
      setProg(null);
    }
  };

  /* Leaving the page: drop the request so the server sees the disconnect instead of finishing a
     ZIP nobody can claim any more. The cleanup also covers a client-side navigation away. */
  useEffect(() => {
    const bail = () => abortRef.current?.();
    window.addEventListener('pagehide', bail);
    return () => { window.removeEventListener('pagehide', bail); bail(); };
  }, []);

  const saveZip = (path: string) => {
    void downloadAuthed(path, 'converted.zip', { scope: 'user' }).catch((e: unknown) => {
      if (onUnauthorized && e instanceof ApiError && e.status === 401) { onUnauthorized(); return; }
      toast(apiMessage(e, t), 'err');
    });
  };

  /* How long the ZIP is kept. An account's batch says so itself; a guest's is the catalogue's
     constant, in whole hours and never "0 more hours". */
  const kept = !dl ? ''
    : signed ? (() => { const when = expiryLabel(dl.expires, t); return when ? t('ac.cv.expires', { when }) : ''; })()
      : t('cv.ttl', { n: Math.max(1, Math.round((Number(caps.download_ttl_seconds) || 0) / 3600)) });

  const pct = prog && prog.pct !== null ? Math.max(0, Math.min(100, Math.round(prog.pct))) : null;

  return (
    <div className="card">
      <h3>{t('cv.heading')}</h3>

      <label htmlFor="cvFiles">{t('cv.files')}</label>
      <Dropzone id="cvFiles" title={t('cv.drop.title')} sub={t('cv.drop.sub')} multiple onPick={add} />

      <div className="row" style={{ marginTop: 14 }}>
        <div>
          {/* The ⓘ carries the selected codec's description. It stays hidden while there is no
              format to describe, so it never appears as a dead circle while /convert/formats is
              still in flight. */}
          <label htmlFor="cvFormat">
            <span>{t('cv.format')}</span>
            <Tip text={selected ? describe(selected) : ''} />
          </label>
          <Select
            id="cvFormat"
            value={format}
            onChange={setFormat}
            options={formats.map(f => ({ value: f.id, label: label(f) }))}
            ariaLabel={t('cv.format')}
          />
        </div>
      </div>

      {rows.length ? (
        <div className="table-wrap" style={{ marginTop: 14 }}>
          <table>
            <thead>
              <tr><th>{t('th.file')}</th><th>{t('th.size')}</th><th>{t('th.status')}</th><th /></tr>
            </thead>
            <tbody>
              {rows.map((r, i) => {
                const [key, pill] = ST_LABEL[r.state];
                return (
                  <tr key={`${r.file.name}:${r.file.size}:${r.file.lastModified}:${i}`}>
                    <td className="cv-file">
                      {r.file.name}
                      {/* One row must be able to say WHY it failed while thirty-nine others say
                          Done. That is the whole point of listing them instead of one verdict. */}
                      {r.error ? <div className="cv-why">{r.error}</div> : null}
                      {!r.error && r.state === 'done' && r.output
                        ? <div className="cv-out">→ {r.output}{r.bytes == null ? '' : ` · ${human(r.bytes)}`}</div>
                        : null}
                    </td>
                    <td className="cv-size">{human(r.file.size)}</td>
                    <td><span className={`pill ${pill}`}>{t(key)}</span></td>
                    <td className="inline">
                      {busy ? null : (
                        <button
                          className="act danger" type="button"
                          title={t('btn.remove')} aria-label={t('btn.remove')}
                          onClick={() => { setRows(prev => prev.filter((_, j) => j !== i)); clearResult(); }}
                        >
                          ✕
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : null}

      {/* Both phases of this bar have a real denominator: bytes that have left the browser, then
          files the server says it has finished. Where neither exists (uploaded, server not
          started yet) it goes indeterminate rather than inventing a number. */}
      {prog ? (
        <div className="imp-prog">
          <div className="imp-prog-head">
            <span id="cvProgLabel" aria-live="polite">{prog.label}</span>
            <span className="imp-prog-pct" aria-hidden="true">{pct === null ? '' : `${pct}%`}</span>
          </div>
          <div
            className={pct === null ? 'sc-bar indet' : 'sc-bar'}
            role="progressbar" aria-labelledby="cvProgLabel"
            aria-valuemin={0} aria-valuemax={100}
            aria-valuenow={pct === null ? undefined : pct}
          >
            <span style={pct === null ? undefined : { width: `${pct}%` }} />
          </div>
        </div>
      ) : null}

      <div className="actions">
        <button
          className="primary" type="button"
          disabled={busy || !rows.length || !formats.length}
          onClick={() => void run()}
        >
          {t('cv.run')}
        </button>
        {busy ? (
          <button className="ghost" type="button" onClick={() => abortRef.current?.()}>{t('btn.cancel')}</button>
        ) : null}
        {/* A guest's ZIP is a plain link: the route knows the batch by who asked, and a guest
            asks with no header either way. An account's is fetched with its header, because a
            plain link would arrive as a stranger and get a 404. */}
        {!busy && dl ? (
          signed
            ? <button className="ghost" type="button" onClick={() => saveZip(dl.path)}>{t('cv.download')}</button>
            : <a className="btn-ghost" href={apiBase() + dl.path} download="">{t('cv.download')}</a>
        ) : null}
        {!busy && rows.length ? (
          <button
            className="ghost" type="button"
            onClick={() => { setRows([]); setDl(null); setVerdict(null); setErr(''); }}
          >
            {t('cv.clear')}
          </button>
        ) : null}
      </div>

      {/* The verdict is a sentence assembled from the dictionary, so what is REMEMBERED is the
          counts rather than the finished sentence. Otherwise switching language after a batch
          leaves the one line that says how it went stranded in the old one. `err` below
          deliberately is not re-derived: it carries the server's own words, which we cannot
          translate after the fact and must not silently drop either. */}
      <div className={`msg${verdict ? (verdict.ok === 0 ? ' err' : verdict.fail === 0 ? ' ok' : '') : ''}`} aria-live="polite">
        {verdict ? summary(verdict) : ''}
      </div>
      <div className="err">{err}</div>
      <div className="hint">{kept}</div>
      {/* The guest allowance, stated next to the button that spends it, and counted per FILE
          rather than per batch. Otherwise a visitor learns that detail from a refusal halfway
          through thirty files. Nothing is claimed when the server sends no cap: an absent
          number is neither zero nor infinity, it is unknown. The account page has no such
          line at all (its allowance is on its Profile). */}
      {account ? null : (
        <div className="hint">
          {allowance ? (
            <>
              {t('cv.anon', { max: allowance.max, left: allowance.left })}{' '}
              <a href="/tenant.html">{t('nav.signin')}</a> {t('cv.anon.more')}
            </>
          ) : null}
        </div>
      )}
    </div>
  );
}
