'use client';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AudioPlayer, type PlayerHandle } from '@/components/AudioPlayer';
import { Select } from '@/components/ui/Select';
import { Tip } from '@/components/ui/Tip';
import { toast } from '@/components/ui/Toast';
import { count } from '@/lib/format';
import { apiBase, apiGetOrNull, scopedHeaders } from '@/lib/session';
import { useI18n } from '@/lib/useI18n';
import { AdvancedVoice } from './AdvancedVoice';
import {
  ADV_DEFAULTS, advBody, advCaps, advEffectiveModel, advLoad, advSave, isV3,
  type AdvState, type TtsModel,
} from './advanced';
import { languageRows, modelRows, startLanguage, voiceRows, type Language, type Voice } from './catalog';
import {
  charCount, speechAllowance, speechOver, speechRefusalKey, ttsRefusal, type SpeechSnapshot,
} from './limits';
import { GENERATE_SCOPE, previewScope } from './variant';

/* Text to speech: ONE form, mounted by the public page (`/`) and by the account page
   (`/account`).
   ==================================================================================
   It was two copies. What the two pages still do differently is listed here and nowhere else:
   the page says which it is with `variant`, and every difference below is read off that prop
   in the first lines of the component (the credential rule itself is `./variant.ts`).

                                 variant="public"                variant="account"
     the three catalogue GETs    no credential                   no credential
     Generate (`POST /tts`)      the account's Bearer, if any    the account's Bearer
     a synthesised preview       NO credential                   the account's Bearer
     a 401                       shown as any other refusal      `onUnauthorized` (the page's
                                                                 one funnel back to its gate)
     the language it opens on    Georgian, when signed out       the first one listed
     loads                       once the session is read        at once
     the visitor's limits        character count under the box   none: an account has none

   THE CREDENTIAL IS THE SECURITY PROPERTY (docs/MIGRATION.md, "Deliberate decisions", first
   bullet). The three GETs (`/languages`, `/voices`, `/tts/models`) take no principal at all;
   `scope: 'public'` is that, spelled out. `POST /tts` is different:

     * GENERATING a clip runs at `scope: 'user'` on both pages: the registered-account Bearer
       and nothing else. A registered account has its own daily allowance and its own history,
       so its token rides on the request that spends them, and on the account page that is what
       files the clip under the account so it comes back in History. An admin or tenant session
       in the same tab must NOT ride along: their surfaces are the console and the portal, and
       the public page has always run their requests as a guest. `authHeaders()` would send
       `X-Admin-Token` here and promote an operator to superadmin scope on the public surface.
     * PREVIEWING a voice that ships no free sample is a six-character synthesis ("Hello.").
       On the PUBLIC page it is deliberately unsigned even for a signed-in account: charging it
       to the account would file a row of "Hello." clips in their history for every voice they
       auditioned. On the ACCOUNT page it carries the account's Bearer, as that page's every
       request does, and spends one of the account's units. Each page keeps its own answer.

   The advanced panel is `./AdvancedVoice.tsx`; its arithmetic is `./advanced.ts` (pure,
   tested). Nothing in it is sent until "Customise" is ticked. */

/** A refusal the server explained with a machine code and numbers (a speech limit): the
    caller says it in the visitor's language. `message` is still the server's own sentence. */
class Refused extends Error {
  constructor(message: string, readonly code: string, readonly numbers: Record<string, number>) {
    super(message);
  }
}

interface Wording {
  /** When the server refused and sent no sentence of its own. */
  fallback: string;
  /** When nothing answered at all. */
  offline: string;
  /** When the session was the problem (only said where `onUnauthorized` is given). */
  expired: string;
}

/** `POST /tts` answers with AUDIO, not JSON, so it cannot go through `apiSend`, and `apiBlob`
    is a GET. One hand-rolled request, with the named scope's headers on it.

    The refusal path is JSON, and the server's own `detail` is preferred over our wording: it
    is specific, already about this request, and was written to be shown. */
async function synthesize(
  body: unknown, scope: 'user' | 'public', say: Wording, onUnauthorized?: () => void,
): Promise<Blob> {
  let r: Response;
  try {
    r = await fetch(`${apiBase()}/tts`, {
      method: 'POST',
      headers: scopedHeaders(scope, undefined, { 'Content-Type': 'application/json' }),
      body: JSON.stringify(body),
    });
  } catch {
    // The browser's own "Failed to fetch" is English and says nothing. Same outcome, said in
    // the visitor's language.
    throw new Error(say.offline);
  }
  if (r.status === 401 && onUnauthorized) { onUnauthorized(); throw new Error(say.expired); }
  if (!r.ok) {
    const d = ttsRefusal(await r.json().catch(() => null));
    if (d.code) throw new Refused(d.detail || say.fallback, d.code, d.numbers);
    throw new Error(d.detail || say.fallback);
  }
  return r.blob();
}

/** `sessionStorage`: the language a person picked survives a reload of the tab, on either
    page. */
const LANG_KEY = 'cq_tts_lang';

interface Shared {
  /** A clip was generated, or a preview had to be synthesised: either spends a unit of the
      caller's allowance, so whatever the page shows of it (the public banner, the account's
      meters and tabs) is read again. Called when the request ends, however it ended. */
  onSpent: () => void;
}

export type TtsPanelProps =
  | (Shared & {
      /** The public page: see the table at the top of this file. */
      variant: 'public';
      /** The session has been read. Nothing loads before it, because the Georgian default
          depends on it and a dropdown that re-picks itself a tick after paint is worse than
          one that arrives a tick late. */
      ready: boolean;
      /** A token of ANY kind is in this tab. Only decides the language the form opens on. */
      signedIn: boolean;
      /** `GET /limits`. Only its `speech` part is read here: what an anonymous visitor may
          turn into speech, shown as a character count under the text box. */
      limits: SpeechSnapshot | null;
    })
  | (Shared & {
      /** The account page: see the table at the top of this file. */
      variant: 'account';
      /** The page's one funnel for an expired session. */
      onUnauthorized: () => void;
      /** `GET /limits` of the signed-in account: its `speech.clip_chars` is the most characters
          one request may have. */
      limits?: SpeechSnapshot | null;
    });

export function TtsPanel(props: TtsPanelProps) {
  const { t } = useI18n();

  /* ---- everything the two pages do differently, in one place ---- */
  const ready = props.variant === 'public' ? props.ready : true;
  /* Georgian first on the PUBLIC page, and only signed out: a workspace user arrives with
     their own habits, and so does an account on its own page. */
  const georgianFirst = props.variant === 'public' && !props.signedIn;
  const previewAs = previewScope(props.variant);
  const onUnauthorized = props.variant === 'account' ? props.onUnauthorized : undefined;
  // What an anonymous visitor may turn into speech, when the operator set a limit.
  const allowance = speechAllowance(props.limits);
  const { onSpent } = props;

  const [langs, setLangs] = useState<Language[]>([]);
  const [langCode, setLangCode] = useState('');
  const [voices, setVoices] = useState<Voice[]>([]);
  const [voiceId, setVoiceId] = useState('');
  const [text, setText] = useState('');
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [models, setModels] = useState<TtsModel[]>([]);
  const [modelsFailed, setModelsFailed] = useState(false);
  const [adv, setAdv] = useState<AdvState>(ADV_DEFAULTS);

  const playerRef = useRef<PlayerHandle>(null);
  /* The URL the single player is currently pointed at. Re-pressing ▶ on the SAME clip toggles
     it rather than reloading: reloading would restart a preview the visitor was listening to.
     One player, re-pointed: a second one leaves a second play bar on the page, which is a bug
     this app has already fixed once (docs/MIGRATION.md, "Deliberate decisions"). */
  const curSrc = useRef<string | null>(null);
  const loaded = useRef(false);

  // The remembered panel lives in localStorage, which does not exist while the page is being
  // prerendered at build time, so it is read after mount, never during render.
  useEffect(() => { setAdv(advLoad()); }, []);
  const changeAdv = useCallback((next: AdvState) => { setAdv(next); advSave(next); }, []);

  /* ---- the three catalogues ----
     Fetched WITHOUT a credential on both pages: they describe what the server offers, not
     what this caller may have.

     Guarded by a ref rather than by an abort-on-cleanup, and the difference matters under
     `reactStrictMode`: dev mounts, tears down and re-mounts every effect, so a version that
     cancelled its in-flight work on cleanup AND refused to start again would load nothing at
     all in development. These three GETs are idempotent reads of a public catalog: running
     them exactly once and applying whatever lands is the whole requirement.

     A failed list is `null` from `apiGetOrNull` and reads as "none": the form still works, the
     selector is just empty, and the default voice is still reachable (it is the empty option). */
  useEffect(() => {
    if (!ready || loaded.current) return;
    loaded.current = true;

    void (async () => {
      const rows = languageRows(await apiGetOrNull<unknown>('/languages', { scope: 'public' }));
      setLangs(rows);
      let want = '';
      try { want = sessionStorage.getItem(LANG_KEY) || ''; } catch { /* private mode */ }
      setLangCode(startLanguage(rows, want, georgianFirst));
    })();

    void (async () => {
      setVoices(voiceRows(await apiGetOrNull<unknown>('/voices', { scope: 'public' })));
    })();

    void (async () => {
      const rows = modelRows(await apiGetOrNull<unknown>('/tts/models', { scope: 'public' }));
      // Auto alone, said once as a hint rather than a toast: the form still works, the
      // visitor just cannot pick a model this session.
      if (!rows) setModelsFailed(true);
      const list = rows || [];
      setModels(list);
      /* A remembered model that is no longer on offer, or a list that failed to load, falls
         back to Auto rather than to a value the dropdown cannot show. */
      setAdv(prev => {
        if (!prev.model || list.some(m => m.model_id === prev.model)) return prev;
        const next = { ...prev, model: '' };
        advSave(next);
        return next;
      });
    })();
  }, [ready, georgianFirst]);

  const pickLang = (code: string) => {
    setLangCode(code);
    try { sessionStorage.setItem(LANG_KEY, code); } catch { /* private mode */ }
  };

  /* ---- what the selected language and model imply ---- */

  const langModel = useMemo(() => {
    const map: Record<string, string> = {};
    for (const l of langs) map[l.code] = l.model || '';
    return map;
  }, [langs]);

  const effectiveModel = advEffectiveModel(adv.model, langCode, langModel);
  const caps = advCaps(effectiveModel, models);

  /* The API is the source of truth for WHICH languages exist; the wording is ours. Its `name`
     and `note` are English-only, so they are the FALLBACK, not the display text. Otherwise the
     Georgian dropdown and its pronunciation note stay in English on a Georgian page. Resolved
     on every render rather than cached at load, so both follow a language switch. */
  const langOptions = langs.map(l => {
    const key = `lang.${l.code}`;
    const tr = t(key);
    return { value: l.code, label: tr === key ? (l.name || l.code) : tr };
  });

  /* The voice note hangs off the Voice LABEL rather than standing under the row, because it is
     a warning about the voice: on Georgian, moving off the default voice is what produces
     English-accented fake Georgian, and that is the worst output this app can hand a visitor.
     An empty string hides the ⓘ entirely rather than leaving a circle that opens nothing. */
  const noteKey = `lang.note.${langCode}`;
  const noteTr = t(noteKey);
  const voiceNote = noteTr !== noteKey
    ? noteTr
    : (langs.find(l => l.code === langCode)?.note || '');

  const voiceOptions = [
    { value: '', label: t('f.defaultvoice') },
    ...voices.map(v => ({
      value: v.voice_id,
      label: (v.name || v.voice_id || '')
        + (v.category ? ` (${v.category})` : '')
        + (v.is_default ? ` — ${t('f.voice.isdefault')}` : ''),
    })),
  ];

  /* ---- playback ---- */

  const playInto = (url: string, name: string) => {
    if (curSrc.current === url) { playerRef.current?.toggle(); return; }
    curSrc.current = url;
    // The player decides ownership from the URL: a blob: clip is ours to revoke when it is
    // replaced, a voice's own sample on the provider's CDN is not.
    playerRef.current?.load(url, name);
  };

  const say: Wording = { fallback: t('toast.error'), offline: t('err.unavailable'), expired: t('session.expired') };

  const preview = async () => {
    setErr('');
    if (!voiceId) { setErr(t('tts.pickvoice')); return; }
    // The catalogue's own sample costs nothing: no synthesis, no request to us, no unit.
    const free = voices.find(v => v.voice_id === voiceId)?.preview_url;
    if (free) { playInto(free, 'preview.mp3'); return; }
    setPreviewBusy(true);
    try {
      const blob = await synthesize(
        { text: 'Hello.', voice_id: voiceId, language_code: langCode || undefined, ...advBody(adv, caps) },
        previewAs, { ...say, fallback: t('tts.previewfail') }, onUnauthorized,
      );
      playInto(URL.createObjectURL(blob), 'preview.mp3');
    } catch (e) {
      setErr(e instanceof Error ? e.message : t('tts.previewfail'));
    } finally {
      setPreviewBusy(false);
      onSpent();
    }
  };

  // The count is of the text as it will be sent (trimmed), in the characters the server counts.
  const chars = charCount(text.trim());
  const over = speechOver(allowance, chars);
  const overText = (which: 'clip' | 'day'): string => (which === 'clip'
    ? t(allowance?.account ? 'tts.err.tts_account_text_too_long' : 'tts.err.tts_text_too_long',
        { limit: count(allowance?.clip), chars: count(chars) })
    : t('tts.over.day', { left: count(allowance?.dayLeft), chars: count(chars) }));

  const synth = async () => {
    const body = text.trim();
    setErr('');
    if (!body) { setErr(t('tts.needtext')); return; }
    // Said here rather than by a refused request: the numbers are already on the page.
    if (over) { setErr(overText(over)); return; }
    setBusy(true);
    try {
      const blob = await synthesize(
        {
          text: body,
          voice_id: voiceId || undefined,
          language_code: langCode || undefined,
          ...advBody(adv, caps),
        },
        GENERATE_SCOPE, say, onUnauthorized,
      );
      playInto(URL.createObjectURL(blob), 'speech.mp3');
    } catch (e) {
      // A speech limit is said in the visitor's language, with the numbers the server sent.
      const key = e instanceof Refused ? speechRefusalKey(e.code) : null;
      const msg = key && e instanceof Refused
        ? t(key, Object.fromEntries(Object.entries(e.numbers).map(([k, v]) => [k, count(Number(v))])))
        : e instanceof Error ? e.message : t('toast.error');
      setErr(msg);
      toast(msg, 'err');
    } finally {
      setBusy(false);
      onSpent();
    }
  };

  return (
    <div className="card">
      <h3>{t('tts.heading')}</h3>
      <div className="row">
        <div>
          <label htmlFor="langSelect">{t('f.language')}</label>
          <Select id="langSelect" value={langCode} onChange={pickLang} options={langOptions} ariaLabel={t('f.language')} />
        </div>
        <div>
          <label htmlFor="voiceSelect">
            <span>{t('f.voice')}</span>
            <Tip text={voiceNote} />
          </label>
          <div className="inline">
            <div style={{ flex: 1 }}>
              <Select id="voiceSelect" value={voiceId} onChange={setVoiceId} options={voiceOptions} ariaLabel={t('f.voice')} />
            </div>
            <button
              className="ghost" type="button" title={t('tts.previewtitle')} aria-label={t('tts.previewtitle')}
              disabled={previewBusy} onClick={() => void preview()}
            >
              {previewBusy ? '…' : '▶'}
            </button>
          </div>
        </div>
      </div>

      <div style={{ marginTop: 14 }}>
        <label htmlFor="ttsText">{t('f.text')}</label>
        <textarea id="ttsText" value={text} placeholder={t('tts.text_ph')} onChange={e => setText(e.target.value)} />
        {allowance ? (
          <div className="hint" aria-live="polite" style={over ? { color: 'var(--coral)' } : undefined}>
            {allowance.clip !== null
              ? t('tts.count.limit', { n: count(chars), max: count(allowance.clip) })
              : t('tts.count', { n: count(chars) })}
            {allowance.dayLeft !== null ? ` · ${t('tts.count.left', { left: count(allowance.dayLeft) })}` : ''}
          </div>
        ) : null}
        {/* The bracket-tag tip belongs to the MODEL, not to the Customise toggle: v3 reads
            [whispers] out of the text whether or not the sliders are in play. */}
        {isV3(effectiveModel) ? <div className="hint">{t('tts.v3tip')}</div> : null}
      </div>

      <AdvancedVoice adv={adv} onChange={changeAdv} models={models} modelsFailed={modelsFailed} caps={caps} />

      <div className="actions">
        <button className="primary" type="button" disabled={busy} onClick={() => void synth()}>
          {busy ? <><span className="spinner" />{t('btn.synth')}…</> : t('btn.synth')}
        </button>
      </div>
      <div className="err" aria-live="polite">{err}</div>
      {/* ONE player for the whole panel, re-pointed by ref. */}
      <AudioPlayer ref={playerRef} />
    </div>
  );
}
