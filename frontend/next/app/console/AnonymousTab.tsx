'use client';
import { useEffect, useState } from 'react';
import { toast } from '@/components/ui/Toast';
import { count } from '@/lib/format';
import { useI18n } from '@/lib/useI18n';
import { SessionExpired, adminGet, adminSend, errText } from './api';
import type { AnonLimits, SpeechRate } from './api';
import { clipCharsLimit, moneyInput, wholeInput } from './logic';
import { CheckRow, Msg, type Note } from './parts';
import VisitorsPanel from './VisitorsPanel';

/* One tab, four cards: what a visitor with no login may do and may cost, who the visitors
   were and the rule for one address (`VisitorsPanel`), and the public site's sentiment config.

   THE LIMITS COME IN TWO KINDS. The count limits bound how many things a visitor may START in
   a day; the spend limits bound what those things COST, per address and for every visitor
   together, in tokens and in dollars at the price list's cost. 0 means no limit on both, and
   a spend limit stops the request AFTER the one that crossed it: a call's cost is only known
   when the provider answers.

   RETENTION USED TO LIVE HERE as a fourth number. It governs every stored recording now, not
   just an anonymous visitor's, so it moved to its own tab rather than staying under a heading
   that understates what it deletes. The line pointing at that tab stays: an operator who knew
   where the field was needs to be told where it went, not left to conclude it was dropped. */

interface SentimentCfg { enabled?: boolean; guidance?: string }

export default function AnonymousTab({ active = true }: { active?: boolean }) {
  const { t } = useI18n();

  const [enabled, setEnabled] = useState(false);
  const [analyses, setAnalyses] = useState('');
  const [mb, setMb] = useState('');
  // The longest recording one upload may be, in minutes. 0 = no limit.
  const [audioMinutes, setAudioMinutes] = useState('');
  const [tts, setTts] = useState('');
  const [conv, setConv] = useState('');
  const [tokens, setTokens] = useState('');
  const [usdVisitor, setUsdVisitor] = useState('');
  const [usdTotal, setUsdTotal] = useState('');
  // Speech generation: characters and seconds per clip, characters and minutes per day.
  const [ttsChars, setTtsChars] = useState('');
  const [ttsSeconds, setTtsSeconds] = useState('');
  const [ttsCharsDay, setTtsCharsDay] = useState('');
  const [ttsMinutesDay, setTtsMinutesDay] = useState('');
  // How many characters a second of speech is on this server: what the seconds limit is
  // turned into. Null until it arrives (or on a backend without the route): no number shown.
  const [rate, setRate] = useState<SpeechRate | null>(null);
  // The tier as the server last gave it: the visitors panel shows these numbers as the
  // placeholders of a rule ("leave it empty and the address gets THIS"), and reloads its
  // summary when a save changes the caps (`epoch`).
  const [tier, setTier] = useState<AnonLimits>({});
  const [epoch, setEpoch] = useState(0);
  // Save stays off until the stored limits have arrived. 0 means NO LIMIT in this form, so a
  // save from boxes that never loaded would lift every limit at once (the converter's 60 a
  // day included) while looking like an ordinary save.
  const [loaded, setLoaded] = useState(false);
  const [featAnalyze, setFeatAnalyze] = useState(false);
  const [featTts, setFeatTts] = useState(false);
  const [note, setNote] = useState<Note | null>(null);

  const [snEnabled, setSnEnabled] = useState(false);
  const [snGuidance, setSnGuidance] = useState('');
  const [snNote, setSnNote] = useState<Note | null>(null);

  const applyLimits = (d: AnonLimits) => {
    setLoaded(true);
    setTier(d || {});
    setEnabled(!!d.enabled);
    setAnalyses(String(d.max_analyses_per_day ?? 0));
    setMb(String(d.max_audio_mb ?? 0));
    setAudioMinutes(String(d.max_audio_minutes ?? 0));
    setTts(String(d.max_tts_per_day ?? 0));
    setConv(String(d.max_conversions_per_day ?? 0));
    setTokens(String(d.max_tokens_per_day ?? 0));
    setUsdVisitor(String(d.max_usd_per_day ?? 0));
    setUsdTotal(String(d.max_usd_total_per_day ?? 0));
    setTtsChars(String(d.max_tts_chars ?? 0));
    setTtsSeconds(String(d.max_tts_seconds ?? 0));
    setTtsCharsDay(String(d.max_tts_chars_per_day ?? 0));
    setTtsMinutesDay(String(d.max_tts_minutes_per_day ?? 0));
    setFeatAnalyze(!!d.features?.analyze);
    setFeatTts(!!d.features?.tts);
  };

  useEffect(() => {
    let live = true;
    adminGet<AnonLimits>('/admin/anonymous-limits').then(d => {
      if (live) applyLimits(d);
    }).catch(() => {});
    adminGet<SpeechRate>('/admin/anonymous/speech-rate').then(d => {
      if (live && d && Number(d.chars_per_second) > 0) setRate(d);
    }).catch(() => {});
    adminGet<SentimentCfg>('/admin/public-sentiment-config').then(d => {
      if (!live) return;
      setSnEnabled(!!d.enabled);
      setSnGuidance(d.guidance || '');
    }).catch(() => {});
    return () => { live = false; };
  }, []);

  const saveAnon = async () => {
    setNote(null);
    try {
      const d = await adminSend<AnonLimits>('PUT', '/admin/anonymous-limits', {
        enabled,
        max_analyses_per_day: parseInt(analyses, 10) || 0,
        max_audio_mb: parseInt(mb, 10) || 0,
        max_audio_minutes: wholeInput(audioMinutes),
        max_tts_per_day: parseInt(tts, 10) || 0,
        // `wholeInput` on the whole numbers: the server refuses a negative cap with a 422
        // whose field list is not a sentence, and a minus typed into a "limit" box means none.
        max_conversions_per_day: wholeInput(conv),
        max_tokens_per_day: wholeInput(tokens),
        max_usd_per_day: moneyInput(usdVisitor),
        max_usd_total_per_day: moneyInput(usdTotal),
        max_tts_chars: wholeInput(ttsChars),
        max_tts_seconds: wholeInput(ttsSeconds),
        max_tts_chars_per_day: wholeInput(ttsCharsDay),
        max_tts_minutes_per_day: wholeInput(ttsMinutesDay),
        // `kb: false` is sent explicitly rather than omitted: an anonymous visitor has no
        // workspace, so there is no knowledge base for them to reach, and saying so keeps the
        // stored blob honest about a feature that can never be turned on here.
        features: { analyze: featAnalyze, tts: featTts, kb: false },
      });
      // The server's copy back into the form: a box that held "abc" or "-5" now shows the 0
      // that was actually stored, not what was typed.
      if (d && typeof d === 'object') applyLimits(d);
      setEpoch(n => n + 1);
      setNote({ kind: 'ok', text: t('toast.saved') });
      toast(t('toast.saved'), 'ok');
    } catch (e) {
      if (e instanceof SessionExpired) return;
      setNote({ kind: 'err', text: errText(e, t) });
    }
  };

  const saveSentiment = async () => {
    setSnNote(null);
    try {
      await adminSend('PUT', '/admin/public-sentiment-config', {
        enabled: snEnabled,
        guidance: snGuidance,
      });
      setSnNote({ kind: 'ok', text: t('toast.saved') });
      toast(t('toast.saved'), 'ok');
    } catch (e) {
      if (e instanceof SessionExpired) return;
      setSnNote({ kind: 'err', text: t('toast.error') });
    }
  };

  // What the two per-clip boxes come to right now, in characters: the number a visitor's
  // text is compared with (the tighter of the two limits).
  const clipNow = rate
    ? clipCharsLimit(wholeInput(ttsChars), wholeInput(ttsSeconds), rate.chars_per_second)
    : 0;

  return (
    <>
      <div className="card">
        <h3>{t('adm.anonheading')}</h3>
        <CheckRow checked={enabled} onChange={setEnabled}>
          <span>{t('adm.allowanon')}</span>
        </CheckRow>
        <div className="row" style={{ marginTop: 12 }}>
          <div>
            <label htmlFor="a_analyses">{t('adm.maxanalyses')}</label>
            <input id="a_analyses" type="number" value={analyses} onChange={e => setAnalyses(e.target.value)} />
          </div>
          <div>
            <label htmlFor="a_mb">{t('adm.maxmb')}</label>
            <input id="a_mb" type="number" value={mb} onChange={e => setMb(e.target.value)} />
          </div>
          <div>
            <label htmlFor="a_audiominutes">{t('adm.maxaudiominutes')}</label>
            <input id="a_audiominutes" type="number" min={0} value={audioMinutes} onChange={e => setAudioMinutes(e.target.value)} />
          </div>
          <div>
            <label htmlFor="a_tts">{t('adm.maxtts')}</label>
            <input id="a_tts" type="number" value={tts} onChange={e => setTts(e.target.value)} />
          </div>
          <div>
            <label htmlFor="a_conv">{t('pb.reg.maxconv')}</label>
            <input id="a_conv" type="number" min={0} value={conv} onChange={e => setConv(e.target.value)} />
          </div>
        </div>
        <p className="hint">{t('adm.count.hint')}</p>
        <p className="hint">{t('adm.audiolength.hint')}</p>

        <h4>{t('adm.speech.heading')}</h4>
        <div className="row">
          <div>
            <label htmlFor="a_ttschars">{t('adm.maxttschars')}</label>
            <input id="a_ttschars" type="number" min={0} value={ttsChars} onChange={e => setTtsChars(e.target.value)} />
          </div>
          <div>
            <label htmlFor="a_ttsseconds">{t('adm.maxttsseconds')}</label>
            <input id="a_ttsseconds" type="number" min={0} value={ttsSeconds} onChange={e => setTtsSeconds(e.target.value)} />
          </div>
          <div>
            <label htmlFor="a_ttscharsday">{t('adm.maxttscharsday')}</label>
            <input id="a_ttscharsday" type="number" min={0} value={ttsCharsDay} onChange={e => setTtsCharsDay(e.target.value)} />
          </div>
          <div>
            <label htmlFor="a_ttsminutesday">{t('adm.maxttsminutesday')}</label>
            <input id="a_ttsminutesday" type="number" min={0} value={ttsMinutesDay} onChange={e => setTtsMinutesDay(e.target.value)} />
          </div>
        </div>
        <p className="hint">{t('adm.speech.hint')}</p>
        {rate ? (
          <p className="hint">
            {t(rate.measured ? 'adm.speech.rate.measured' : 'adm.speech.rate.default', {
              rate: rate.chars_per_second.toFixed(1), clips: count(rate.clips), needs: rate.needs_clips,
            })}
            {clipNow > 0 ? ` ${t('adm.speech.clipnow', { chars: count(clipNow) })}` : ''}
          </p>
        ) : null}

        <h4>{t('adm.spend.heading')}</h4>
        <div className="row">
          <div>
            <label htmlFor="a_tokens">{t('adm.maxtokens')}</label>
            <input id="a_tokens" type="number" min={0} value={tokens} onChange={e => setTokens(e.target.value)} />
          </div>
          <div>
            <label htmlFor="a_usd">{t('adm.maxusd')}</label>
            <input id="a_usd" type="number" min={0} step="0.01" value={usdVisitor} onChange={e => setUsdVisitor(e.target.value)} />
          </div>
          <div>
            <label htmlFor="a_usdtotal">{t('adm.maxusdtotal')}</label>
            <input id="a_usdtotal" type="number" min={0} step="0.01" value={usdTotal} onChange={e => setUsdTotal(e.target.value)} />
          </div>
        </div>
        <p className="hint">{t('adm.spend.hint')}</p>
        <p className="hint">{t('adm.spend.prices')}</p>
        <p className="hint">{t('pb.storage.moved')}</p>
        <h4>{t('adm.features')}</h4>
        <div className="inline" style={{ gap: 18 }}>
          <CheckRow checked={featAnalyze} onChange={setFeatAnalyze} style={{ gap: 6 }}>
            <span>{t('feat.analyze')}</span>
          </CheckRow>
          <CheckRow checked={featTts} onChange={setFeatTts} style={{ gap: 6 }}>
            <span>{t('feat.tts')}</span>
          </CheckRow>
        </div>
        <div className="actions">
          <button className="primary" type="button" onClick={saveAnon} disabled={!loaded}>{t('btn.savelimits')}</button>
        </div>
        <Msg note={note} />
      </div>

      <VisitorsPanel active={active} tier={tier} epoch={epoch} />

      {/* The PUBLIC site's standalone Sentiment tab only. A tenant's own sentiment config is
          edited by that tenant (or by an operator acting as them) in the workspace portal. */}
      <div className="card">
        <h3>{t('adm.sentiment.heading')}</h3>
        <CheckRow checked={snEnabled} onChange={setSnEnabled}>
          <span>{t('sn.enabled')}</span>
        </CheckRow>
        <label htmlFor="sn_guidance">{t('sn.guidance')}</label>
        <textarea
          id="sn_guidance"
          value={snGuidance}
          placeholder={t('sn.guidance.ph')}
          style={{ minHeight: 80 }}
          onChange={e => setSnGuidance(e.target.value)}
        />
        <div className="actions">
          <button className="primary" type="button" onClick={saveSentiment}>{t('sn.save')}</button>
        </div>
        <Msg note={snNote} />
      </div>
    </>
  );
}
