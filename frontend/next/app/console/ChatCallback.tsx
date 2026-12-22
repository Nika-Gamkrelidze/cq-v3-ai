'use client';
import { useCallback, useEffect, useState } from 'react';
import { Tip } from '@/components/ui/Tip';
import { toast } from '@/components/ui/Toast';
import { useI18n } from '@/lib/useI18n';
import { SessionExpired, adminGet, adminSend, errText } from './api';
import { Msg, type Note } from './parts';

/* Where CQ calls the chat service when a bot hands a chat to a person OUTSIDE a customer message
   (`POST /v1/chat/events`, docs/BOT_INTEGRATION_GUIDE.md). One platform setting: the chat
   service's address and the same `cqi_` key it uses toward CQ. The key is never shown again. */

interface Callback { base_url: string; key_set: boolean; key_hint: string | null }

export default function ChatCallback() {
  const { t } = useI18n();
  const [cfg, setCfg] = useState<Callback | null>(null);
  const [url, setUrl] = useState('');
  const [key, setKey] = useState('');
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<Note | null>(null);

  const load = useCallback(async () => {
    try {
      const c = await adminGet<Callback>('/admin/chat/callback');
      setCfg(c);
      setUrl(c.base_url || '');
    } catch (e) {
      if (e instanceof SessionExpired) return;
      setNote({ text: errText(e, t), kind: 'err' });
    }
  }, [t]);

  useEffect(() => { void load(); }, [load]);

  const save = async () => {
    setBusy(true);
    setNote(null);
    try {
      const c = await adminSend<Callback>('PUT', '/admin/chat/callback',
        { base_url: url.trim(), key: key.trim() || undefined });
      setCfg(c);
      setKey('');
      toast(t('cb.saved'), 'ok');
    } catch (e) {
      if (e instanceof SessionExpired) return;
      setNote({ text: errText(e, t), kind: 'err' });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="card">
      <h3 style={{ margin: 0 }}>
        <span>{t('cb.heading')}</span> <Tip text={t('cb.hint')} />
      </h3>
      <label htmlFor="cb_url" style={{ marginTop: 12 }}>{t('cb.url')}</label>
      <input id="cb_url" value={url} spellCheck={false} placeholder="https://chat.example.com"
             onChange={e => setUrl(e.target.value)} />
      <label htmlFor="cb_key" style={{ marginTop: 12 }}>{t('cb.key')}</label>
      <input id="cb_key" type="password" autoComplete="off" value={key} spellCheck={false}
             placeholder={cfg?.key_set ? `••••${cfg.key_hint ?? ''}` : ''}
             onChange={e => setKey(e.target.value)} />
      <div className="row" style={{ marginTop: 14 }}>
        <button type="button" className="btn" disabled={busy} onClick={() => void save()}>
          {t('cb.save')}
        </button>
      </div>
      <Msg note={note} />
    </div>
  );
}
