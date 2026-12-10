'use client';
import { useState, type ReactNode } from 'react';
import { Recorder } from '@/components/Recorder';
import { toast } from '@/components/ui/Toast';
import { ApiError, apiMessage, apiUpload } from '@/lib/session';
import { useI18n } from '@/lib/useI18n';
import { Dropzone } from './Dropzone';
import {
  clockLength, uploadClearlyOver, uploadMinutes, uploadRefusalKey, uploadRefusalVars,
  type LimitsSnapshot,
} from './quota';
import type { Sentiment } from '@/lib/aiShapes';

/* Upload or record one clip, POST it, render the answer.
   =====================================================
   The shape both signed-in tabs share — transcription and the sentiment read. The legacy page
   writes it out twice because it had no way to share it; the two panels differ only in their
   heading, their route and what they do with the response, so those are the props.

   `scope: 'user'` on the upload, and only there. See the note at the top of `TtsPanel` for why
   this page must never reach for the tab's admin or tenant token: `/transcribe` and
   `/sentiment` both spend an allowance and both file a row against whoever asked, and the
   public surface has always run an operator's request as a guest.

   The microphone drops its clip into the same `File` the dropzone produces, so there is one
   upload path rather than two — exactly what the legacy version achieved by writing the
   recording back into the file input.

   HOW LONG A RECORDING MAY BE. When the operator limits the length of a visitor's upload
   (`GET /limits` → `max_audio_minutes`), the box says so before a file is picked, and the
   server's refusal (`upload_too_long`, `upload_length_unknown`) is said in the visitor's
   language with its numbers. A file the browser itself reads as far too long is not sent at
   all; that is only a shortcut, and the server, which measures the audio, decides. */

/** `/transcribe` and `/sentiment` answer with the same envelope. */
export interface ClipResult {
  id?: string;
  language?: string | null;
  transcript?: string | null;
  sentiment?: Sentiment | null;
}

export interface AudioUploadPanelProps {
  /** DOM id prefix — the file input needs a stable one and the two panels coexist. */
  idPrefix: string;
  headingKey: string;
  /** The primary button, e.g. `btn.transcribe` or `sn.run`. */
  runKey: string;
  /** Toast on success. */
  doneKey: string;
  path: '/transcribe' | '/sentiment';
  children: (result: ClipResult) => ReactNode;
  /** A clip was processed: the allowance banner has to count down. */
  onSpent: () => void;
  /** `GET /limits`. Only the length of one upload is read here. */
  limits?: LimitsSnapshot | null;
}

/** How long the browser says this file plays, or null when it cannot tell: a format it does
    not play, or a recording with no length in its header (the microphone's own clips). */
function browserSeconds(file: File): Promise<number | null> {
  return new Promise(resolve => {
    const url = URL.createObjectURL(file);
    const el = new Audio();
    let done = false;
    const finish = (seconds: number | null) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      el.removeAttribute('src');
      URL.revokeObjectURL(url);
      resolve(seconds);
    };
    const timer = setTimeout(() => finish(null), 3000);
    el.preload = 'metadata';
    el.onloadedmetadata = () => finish(Number.isFinite(el.duration) && el.duration > 0 ? el.duration : null);
    el.onerror = () => finish(null);
    el.src = url;
  });
}

export function AudioUploadPanel({
  idPrefix, headingKey, runKey, doneKey, path, children, onSpent, limits,
}: AudioUploadPanelProps) {
  const { t } = useI18n();
  const maxMinutes = uploadMinutes(limits ?? null);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [result, setResult] = useState<ClipResult | null>(null);

  const run = async () => {
    setErr('');
    setResult(null);
    if (!file) { setErr(t('stt.nofile')); return; }
    setBusy(true);
    try {
      if (maxMinutes !== null) {
        const seconds = await browserSeconds(file);
        if (uploadClearlyOver(maxMinutes, seconds)) {
          const msg = t('stt.err.upload_too_long', { limit: maxMinutes, length: clockLength(seconds || 0) });
          setErr(msg);
          toast(msg, 'err');
          return;
        }
      }
      const fd = new FormData();
      fd.append('file', file);
      setResult(await apiUpload<ClipResult>(path, fd, { scope: 'user' }));
      toast(t(doneKey), 'ok');
    } catch (e) {
      // The length limit is said in the visitor's language, with the numbers the server sent.
      const refusal = e instanceof ApiError ? e.refusal : undefined;
      const key = refusal ? uploadRefusalKey(refusal.code) : null;
      const msg = refusal && key ? t(key, uploadRefusalVars(refusal.numbers)) : apiMessage(e, t);
      setErr(msg);
      toast(msg, 'err');
    } finally {
      setBusy(false);
      onSpent();
    }
  };

  return (
    <>
      <div className="card">
        <h3>{t(headingKey)}</h3>
        <label htmlFor={`${idPrefix}File`}>{t('f.audiofile')}</label>
        <Dropzone
          id={`${idPrefix}File`}
          title={t('drop.title')}
          sub={t('drop.sub_stt')}
          fileName={file?.name}
          onPick={files => { setFile(files[0] || null); }}
        />
        {maxMinutes !== null ? <div className="hint">{t('stt.maxminutes', { minutes: maxMinutes })}</div> : null}
        <div className="rec-row">
          <span className="hint">{t('rec.or')}</span>
          <Recorder onReady={setFile} disabled={busy} />
        </div>
        <div className="actions">
          <button className="primary" type="button" disabled={busy} onClick={() => void run()}>
            {busy ? <><span className="spinner" />{t(runKey)}…</> : t(runKey)}
          </button>
        </div>
        <div className="err">{err}</div>
      </div>
      {result ? children(result) : null}
    </>
  );
}
