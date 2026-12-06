import { useEffect, useId, useRef, useState, type FormEvent } from 'react';
import AgentInstallation, { AgentPairingCode, CopyValue, useAgentPairingCode } from './AgentInstallation';
import { ApiError } from './api';
import { Icon } from './visuals';
import type { Lab } from './Workspace';
import './connectionSettings.css';

type Request = Lab['request'];
type Heartbeat = { interval_seconds: number; timeout_seconds: number };
type HeartbeatDraft = { interval: string; timeout: string };
type Tunnel = {
  available: boolean;
  state: 'stopped' | 'starting' | 'running' | 'error';
  url: string | null;
  panel_url?: string;
  expires_at: string | null;
  message: string | null;
};
type TunnelMethod = 'POST' | 'PATCH' | 'DELETE';

const heartbeatPath = '/settings/heartbeat';
const tunnelPath = '/settings/tunnel';
const tunnelStatus = {
  stopped: 'Tünel kapalı.',
  starting: 'Tünel başlatılıyor…',
  running: 'Tünel açık.',
  error: 'Tünel hata verdi.',
};
const tunnelActionStatus = { POST: tunnelStatus.starting, PATCH: 'Tünel süresi uzatılıyor…', DELETE: 'Tünel durduruluyor…' };
const tunnelActionErrors = { POST: 'Tünel başlatılamadı.', PATCH: 'Tünel süresi uzatılamadı.', DELETE: 'Tünel durdurulamadı.' };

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

function useTunnel(request: Request) {
  const [tunnel, setTunnel] = useState<Tunnel>();
  const [action, setAction] = useState<TunnelMethod>();
  const [actionError, setActionError] = useState('');
  const [statusError, setStatusError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const poll = useRef<AbortController | null>(null);
  const active = tunnel?.state === 'starting' || tunnel?.state === 'running';

  useEffect(() => {
    if (action) return;
    const pending = new AbortController();
    poll.current = pending;
    let timer: number;

    async function readStatus() {
      try {
        const result = await request<Tunnel>(tunnelPath, { signal: pending.signal });
        if (pending.signal.aborted) return;
        setTunnel(result);
        setStatusError('');
        if (result.state === 'starting') timer = window.setTimeout(() => void readStatus(), 1000);
        if (result.state === 'running') {
          const expires = Date.parse(result.expires_at ?? '') || Infinity;
          const delay = Math.max(250, Math.min(5000, expires - Date.now()));
          timer = window.setTimeout(() => {
            if (expires <= Date.now()) setTunnel(previous => previous && { ...previous, url: null });
            void readStatus();
          }, delay);
        }
      } catch (cause) {
        if (pending.signal.aborted) return;
        setStatusError(apiMessage(cause, 'Tünel durumu alınamadı. Durumu yeniden kontrol et.'));
        if (active) timer = window.setTimeout(() => void readStatus(), 5000);
      }
    }

    void readStatus();
    return () => { pending.abort(); window.clearTimeout(timer); };
  }, [request, action, active, attempt]);

  async function update(method: TunnelMethod, duration?: number, sharePanel = false) {
    if (action) return;
    poll.current?.abort();
    setAction(method);
    setActionError('');
    try {
      const body = method === 'POST' ? { duration_minutes: duration, share_panel: sharePanel }
        : { duration_minutes: duration };
      setTunnel(await request<Tunnel>(tunnelPath, {
        method, ...(method !== 'DELETE' ? { body: JSON.stringify(body) } : {}),
      }));
    } catch (cause) {
      setActionError(apiMessage(cause, tunnelActionErrors[method]));
    } finally {
      setAction(undefined);
      setAttempt(value => value + 1);
    }
  }

  function refresh() {
    setStatusError('');
    setAttempt(value => value + 1);
  }

  const expires = tunnel?.expires_at ? Date.parse(tunnel.expires_at) : 0;
  const address = tunnel?.state === 'running' && Date.now() < expires && action !== 'DELETE' ? tunnel.url : null;

  return { tunnel, active, address, action, actionError, statusError, update, refresh };
}

function TunnelSettings({ controls, pairingControls }: {
  controls: ReturnType<typeof useTunnel>;
  pairingControls?: ReturnType<typeof useAgentPairingCode>;
}) {
  const durationId = useId();
  const [durations, setDurations] = useState({ POST: '30', PATCH: '15' });
  const [sharePanel, setSharePanel] = useState(true);
  const [invalidDuration, setInvalidDuration] = useState<'POST' | 'PATCH'>();
  const { tunnel, active, address, action, actionError, statusError, update, refresh } = controls;
  const running = tunnel?.state === 'running';
  const durationMethod = running ? 'PATCH' : 'POST';
  const canSetDuration = running || !active;

  function saveDuration(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canSetDuration || action || statusError) return;
    const minutes = Number(durations[durationMethod]);
    if (!integerBetween(minutes, 5, 120)) {
      setInvalidDuration(durationMethod);
      return;
    }
    void update(durationMethod, minutes, sharePanel);
  }

  return <section className="connection-settings-group" aria-label="Geçici Agent tüneli">
    <h2>Geçici Agent tüneli</h2>
    <p className="connection-settings-help">Uzak bilgisayarı bağla ve ekip arkadaşlarınla paneli paylaş.</p>
    {tunnel?.available ? <>
      <p className="connection-tunnel-status" role="status">{action ? tunnelActionStatus[action] : tunnelStatus[tunnel.state]}</p>
      {tunnel.message && <p className={tunnel.state === 'error' ? 'access-error' : 'connection-settings-help'} role={tunnel.state === 'error' ? 'alert' : undefined}>{tunnel.message}</p>}
      {address && tunnel.expires_at && <>
        <CopyValue key={address} label="Agent adresi" value={address} buttonLabel="Agent adresini kopyala"/>
        {tunnel.panel_url && <>
          <CopyValue key={'panel-' + address} label="Panel adresi" value={tunnel.panel_url} buttonLabel="Panel adresini kopyala"/>
          <p className="connection-settings-help">Arkadaşların panel adresini tarayıcıda açıp kendi hesaplarıyla giriş yapabilir.</p>
        </>}
        <p className="connection-settings-help" role="status">Bitiş zamanı <time dateTime={tunnel.expires_at}>{new Date(tunnel.expires_at).toLocaleString('tr-TR', { dateStyle: 'short', timeStyle: 'short' })}</time></p>
        {pairingControls && <div className="connection-tunnel-pairing"><AgentPairingCode controls={pairingControls}/></div>}
      </>}
      <form noValidate onSubmit={saveDuration}>
        {canSetDuration && <>
          <div className="connection-settings-fields">
            <label>{running ? 'Eklenecek süre (dakika)' : 'Tünel süresi (dakika)'}<input type="number" min={5} max={120} step={1} required disabled={!!action}
              aria-describedby={durationId} value={durations[durationMethod]} onChange={event => {
                setDurations({ ...durations, [durationMethod]: event.target.value });
                setInvalidDuration(undefined);
              }}/></label>
          </div>
          <p className="connection-settings-help" id={durationId}>5–120 dakika. {running
            ? 'Toplam kalan süre en fazla 120 dakika olabilir.' : 'Tünel kapanınca bu adres üzerinden kurulan bağlantılar kesilir.'}</p>
          {!running && <label className="connection-panel-share">
            <input type="checkbox" checked={sharePanel} disabled={!!action}
              onChange={event => setSharePanel(event.target.checked)}/> Web panelini de paylaş
          </label>}
          {invalidDuration === durationMethod && <p className="access-error" role="alert">{running ? 'Eklenecek süre' : 'Tünel süresi'} 5–120 dakika arasında bir tam sayı olmalı.</p>}
        </>}
        <div className="access-actions">
          {canSetDuration && <button type="submit" className="button primary" disabled={!!action || !!statusError}>{running ? 'Süreyi uzat' : 'Tüneli başlat'}</button>}
          {active && <button type="button" className="button secondary" disabled={!!action} onClick={() => void update('DELETE')}>Tüneli durdur</button>}
        </div>
      </form>
    </> : tunnel ? <p className="connection-tunnel-status" role="status">{tunnel.message || 'Geçici Agent tüneli bu sunucuda kullanılamıyor.'}</p>
      : !statusError && <p role="status">Tünel durumu kontrol ediliyor…</p>}
    {statusError && <p className="access-error" role="alert">{statusError}</p>}
    {actionError && <p className="access-error" role="alert">{actionError}</p>}
    {(tunnel || statusError) && <button type="button" className="text-button connection-refresh" disabled={!!action} onClick={refresh}>Tünel durumunu yenile</button>}
  </section>;
}

export default function ManagedAgentConnection({ operator, request }: { operator: boolean; request: Request }) {
  const contentId = useId();
  const [open, setOpen] = useState(false);
  const tunnel = useTunnel(request);
  const pairingControls = useAgentPairingCode(request);

  return <>
    <AgentInstallation operator={operator} request={request} tunnelUrl={tunnel.address ?? undefined} pairingControls={pairingControls}/>
    <section className="connection-settings guide-panel" aria-label="Bağlantı ayarları">
      <button type="button" className="button secondary" aria-expanded={open} aria-controls={contentId} onClick={() => setOpen(value => !value)}>
        <Icon name="activity" size={16}/>Bağlantı ayarları
      </button>
      <div id={contentId} hidden={!open}>{open && <div className="connection-settings-body">
        <HeartbeatSettings request={request}/>
        <TunnelSettings controls={tunnel} pairingControls={operator ? pairingControls : undefined}/>
      </div>}</div>
    </section>
  </>;
}
