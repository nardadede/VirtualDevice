import { useEffect, useId, useState, type FormEvent } from 'react';
import AgentInstallation from './AgentInstallation';
import { ApiError } from './api';
import { Icon } from './visuals';
import type { Lab } from './Workspace';
import './connectionSettings.css';

type Request = Lab['request'];
type Heartbeat = { interval_seconds: number; timeout_seconds: number };
type HeartbeatDraft = { interval: string; timeout: string };
const heartbeatPath = '/settings/heartbeat';

function apiMessage(error: unknown, fallback: string) {
  return error instanceof ApiError && error.detail ? error.message : fallback;
}

function integerBetween(value: number, min: number, max: number) {
  return Number.isInteger(value) && value >= min && value <= max;
}

function heartbeatDraft(heartbeat: Heartbeat): HeartbeatDraft {
  return { interval: String(heartbeat.interval_seconds), timeout: String(heartbeat.timeout_seconds) };
}

function HeartbeatSettings({ request }: { request: Request }) {
  const limitsId = useId();
  const [draft, setDraft] = useState<HeartbeatDraft>();
  const [attempt, setAttempt] = useState(0);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const pending = new AbortController();
    void request<Heartbeat>(heartbeatPath, { signal: pending.signal }).then(heartbeat => {
      if (!pending.signal.aborted) setDraft(heartbeatDraft(heartbeat));
    }).catch(cause => {
      if (!pending.signal.aborted) setError(apiMessage(cause, 'Heartbeat ayarları alınamadı.'));
    });
    return () => pending.abort();
  }, [request, attempt]);

  function update(next: HeartbeatDraft) {
    setDraft(next);
    setError('');
    setSaved(false);
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!draft || saving) return;
    const interval = Number(draft.interval);
    const timeout = Number(draft.timeout);
    if (!integerBetween(interval, 5, 30) || !integerBetween(timeout, 30, 180)) {
      setError('Aralık 5–30, zaman aşımı 30–180 saniye arasında birer tam sayı olmalı.');
      return;
    }
    if (timeout < interval * 3) {
      setError('Zaman aşımı heartbeat aralığının en az 3 katı olmalı.');
      return;
    }

    setSaving(true);
    setSaved(false);
    setError('');
    try {
      const heartbeat = await request<Heartbeat>(heartbeatPath, {
        method: 'PUT', body: JSON.stringify({ interval_seconds: interval, timeout_seconds: timeout }),
      });
      setDraft(heartbeatDraft(heartbeat));
      setSaved(true);
    } catch (cause) {
      setError(apiMessage(cause, 'Heartbeat ayarları kaydedilemedi. Tekrar dene.'));
    } finally {
      setSaving(false);
    }
  }

  return <section className="connection-settings-group" aria-label="Agent heartbeat">
    <h2>Agent heartbeat</h2>
    <p className="connection-settings-help">Agent’ın bağlantı sinyalini ne sıklıkla göndereceğini ve sinyal kesilince ne zaman çevrimdışı sayılacağını ayarla.</p>
    {draft ? <form noValidate onSubmit={event => void save(event)}>
      <div className="connection-settings-fields">
        <label>Heartbeat aralığı (saniye)<input type="number" min={5} max={30} step={1} required disabled={saving}
          aria-describedby={limitsId} value={draft.interval} onChange={event => update({ ...draft, interval: event.target.value })}/></label>
        <label>Zaman aşımı (saniye)<input type="number" min={30} max={180} step={1} required disabled={saving}
          aria-describedby={limitsId} value={draft.timeout} onChange={event => update({ ...draft, timeout: event.target.value })}/></label>
      </div>
      <p className="connection-settings-help" id={limitsId}>Aralık 5–30 sn, zaman aşımı 30–180 sn. Zaman aşımı aralığın en az 3 katı olmalı.</p>
      <button type="submit" className="button primary" disabled={saving}>{saving ? 'Kaydediliyor…' : 'Heartbeat ayarlarını kaydet'}</button>
      {saved && <p role="status" className="access-notice">Heartbeat ayarları kaydedildi.</p>}
    </form> : error ? <button type="button" className="button secondary" onClick={() => {
      setError('');
      setAttempt(value => value + 1);
    }}>Heartbeat ayarlarını yeniden yükle</button> : <p role="status">Heartbeat ayarları yükleniyor…</p>}
    {error && <p className="access-error" role="alert">{error}</p>}
  </section>;
}

export default function ManagedAgentConnection({ operator, request }: { operator: boolean; request: Request }) {
  const contentId = useId();
  const [open, setOpen] = useState(false);

  return <>
    <AgentInstallation operator={operator} request={request}/>
    <section className="connection-settings guide-panel" aria-label="Bağlantı ayarları">
      <button type="button" className="button secondary" aria-expanded={open} aria-controls={contentId} onClick={() => setOpen(value => !value)}>
        <Icon name="activity" size={16}/>Bağlantı ayarları
      </button>
      <div id={contentId} hidden={!open}>{open && <div className="connection-settings-body">
        <HeartbeatSettings request={request}/>
      </div>}</div>
    </section>
  </>;
}
