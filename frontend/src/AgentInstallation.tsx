import { useEffect, useId, useState } from 'react';
import { ApiError, isLoopbackHost, workspacePrefix } from './api';
import { Icon } from './visuals';
import type { Lab } from './Workspace';

type Installation = { installer_available: boolean; pairing_enabled: boolean };
type Pairing = { code: string; expires_at: string };
type PairingControls = ReturnType<typeof useAgentPairingCode>;
type Props = { operator: boolean; request: Lab['request']; tunnelUrl?: string; pairingControls?: PairingControls };

export function CopyValue({ label, value, buttonLabel }: { label: string; value: string; buttonLabel: string }) {
  const [feedback, setFeedback] = useState('');
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setFeedback(label + ' kopyalandı.');
    } catch {
      setFeedback('Metni seçerek kopyalayabilirsin.');
    }
  };
  return <div className="agent-install-value">
    <code aria-label={label}>{value}</code>
    <button type="button" className="text-button" onClick={() => void copy()}>{buttonLabel}</button>
    <span role="status">{feedback}</span>
  </div>;
}

function pairingError(error: unknown) {
  if (error instanceof ApiError && error.status === 429) {
    return 'Kısa sürede çok fazla kod istendi. Biraz bekleyip tekrar dene.';
  }
  if (error instanceof ApiError && error.status === 403) {
    return 'Bu hesap veya site adresiyle kod oluşturulamıyor.';
  }
  return 'Bağlantı kodu oluşturulamadı. Tekrar dene.';
}

export function useAgentPairingCode(request: Lab['request']) {
  const [pairing, setPairing] = useState<Pairing>();
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  useEffect(() => {
    if (!pairing) return;
    const timer = window.setTimeout(() => {
      setPairing(undefined);
      setNotice('Bağlantı kodunun süresi doldu. Yeni bir kod oluşturabilirsin.');
    }, Date.parse(pairing.expires_at) - Date.now());
    return () => window.clearTimeout(timer);
  }, [pairing]);

  const createCode = async () => {
    setCreating(true);
    setError('');
    setNotice('');
    try {
      const result = await request<Pairing>('/agent-pairings', { method: 'POST', body: '{}' });
      if (typeof result.code !== 'string' || !result.code || !Number.isFinite(Date.parse(result.expires_at))) {
        throw new Error('Invalid pairing response');
      }
      setPairing(result);
    } catch (err) {
      setError(pairingError(err));
    } finally {
      setCreating(false);
    }
  };

  return { pairing, creating, error, notice, createCode };
}

export function AgentPairingCode({ controls }: { controls: PairingControls }) {
  const { pairing, creating, error, notice, createCode } = controls;
  return <>
    <button type="button" className="button secondary" disabled={creating} onClick={() => void createCode()}>
      {creating ? 'Kod oluşturuluyor…' : pairing ? 'Yeni bağlantı kodu oluştur' : 'Bağlantı kodu oluştur'}
    </button>
    {pairing && <>
      <CopyValue key={pairing.code} label="Bağlantı kodu" value={pairing.code} buttonLabel="Bağlantı kodunu kopyala"/>
      <p>Bu kod <time dateTime={pairing.expires_at}>{new Date(pairing.expires_at).toLocaleTimeString('tr-TR')}</time> saatine kadar bir kez kullanılabilir.</p>
    </>}
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
  </>;
}

function InstallationPairingCode({ request }: { request: Lab['request'] }) {
  const pairingControls = useAgentPairingCode(request);
  return <AgentPairingCode controls={pairingControls}/>;
}

function InstallationSteps({ operator, request, tunnelUrl, pairingControls }: Props) {
  const [installation, setInstallation] = useState<Installation>();
  const [loadFailed, setLoadFailed] = useState(false);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const pending = new AbortController();
    void request<Installation>('/agent-installation', { signal: pending.signal }).then(result => {
      if (!pending.signal.aborted) setInstallation(result);
    }).catch(() => {
      if (!pending.signal.aborted) setLoadFailed(true);
    });
    return () => pending.abort();
  }, [request, revision]);

  if (loadFailed) {
    return <div className="agent-install-steps">
      <p role="alert">Kurulum durumu alınamadı.</p>
      <button type="button" className="button secondary" onClick={() => {
        setLoadFailed(false);
        setRevision(value => value + 1);
      }}>Yeniden dene</button>
    </div>;
  }
  if (!installation) return <p className="agent-install-steps" role="status">Kurulum durumu kontrol ediliyor…</p>;

  const localPanel = isLoopbackHost(window.location.hostname);
  const panelAddress = <CopyValue label="Site adresi" value={window.location.origin + workspacePrefix()} buttonLabel="Site adresini kopyala"/>;
  return <ol className="guide-steps agent-install-steps">
    <li>
      <strong>Agent’ı kur</strong>
      {installation.installer_available
        ? <><p>Kurulum dosyasını kartın takılacağı Windows bilgisayarında aç.</p>
          <a className="button secondary" href={`${workspacePrefix()}/api/agent-installer`} download><Icon name="download" size={16}/>Windows için Agent’ı indir</a></>
        : <p>{installation.pairing_enabled ? 'Windows kurulum dosyası henüz sunucuda yok.' : 'Agent’ı indirmek için paneli HTTPS üzerinden veya sunucunun kendi bilgisayarında aç.'}</p>}
    </li>
    <li>
      <strong>Bilgisayarı eşleştir</strong>
      <p>Agent’a bağlantı adresini ve tek kullanımlık bağlantı kodunu gir.</p>
      {tunnelUrl ? <>
        <p>Kart başka bilgisayardaysa Agent’ın “Panel adresi” alanına bu geçici adresi yapıştır.</p>
        <CopyValue key={tunnelUrl} label="Geçici Agent adresi" value={tunnelUrl} buttonLabel="Geçici Agent adresini kopyala"/>
        <details><summary>Panelin kendi adresini göster</summary>{panelAddress}</details>
      </> : <>
        {localPanel && <p>Bu adres yalnızca panelin çalıştığı bilgisayarda kullanılabilir. Kart başka bir bilgisayardaysa erişilebilir HTTPS adresini veya açık bir Agent tünelinin adresini kullan.</p>}
        {panelAddress}
      </>}
      {!installation.pairing_enabled ? <p>Bu site adresinde bilgisayar eşleştirme kullanılamıyor.</p>
        : operator ? pairingControls ? <AgentPairingCode controls={pairingControls}/>
          : <InstallationPairingCode request={request}/>
        : <p>Bağlantı kodunu bir operatör oluşturabilir.</p>}
    </li>
    <li><strong>Kartı tak</strong><p>Kartı USB ile bağla. Bilgisayarlar sayfasında kartın adına tıklayarak terminalini açabilirsin.</p></li>
  </ol>;
}

export default function AgentInstallation(props: Props) {
  const [open, setOpen] = useState(false);
  const contentId = useId();
  return <section className="agent-install guide-panel" aria-label="Agent kurulumu">
    <button type="button" className="button secondary" aria-expanded={open} aria-controls={contentId} onClick={() => setOpen(value => !value)}>
      <Icon name="link" size={16}/>Bilgisayar bağla
    </button>
    <div id={contentId} hidden={!open}>{open && <InstallationSteps {...props}/>}</div>
  </section>;
}
