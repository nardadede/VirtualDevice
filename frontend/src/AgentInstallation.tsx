import { useEffect, useId, useState } from 'react';
import { ApiError, isLoopbackHost, workspacePrefix } from './api';
import { Icon } from './visuals';
import type { Lab } from './Workspace';

type Installation = { installer_available: boolean; pairing_enabled: boolean };
type Pairing = { code: string; expires_at: string };
type PairingTarget = 'local' | 'manual' | 'share';
type PairingControls = ReturnType<typeof useAgentPairing>;
type Props = { operator: boolean; request: Lab['request']; panelUrl?: string };

const pairingCodePattern = /^[A-Za-z0-9_-]{22}$/;
const currentPanel = () => window.location.origin + workspacePrefix();
const installerPath = () => `${workspacePrefix()}/api/agent-installer`;

export function agentHandoffCode(hash: string) {
  return /^#agent-bagla=([A-Za-z0-9_-]{22})$/.exec(hash)?.[1] ?? '';
}

function agentHref(site: string, code: string) {
  return `virtualdevice-agent://pair?${new URLSearchParams({ site, code })}`;
}

function shareHref(panel: string, code: string) {
  const url = new URL(panel);
  url.pathname = url.pathname.replace(/\/?$/, '/');
  url.hash = `agent-bagla=${code}`;
  return url.href;
}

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
    return 'Kısa sürede çok fazla eşleştirme istendi. Biraz bekleyip tekrar dene.';
  }
  if (error instanceof ApiError && error.status === 403) {
    return 'Bu hesap veya site adresiyle eşleştirme başlatılamıyor.';
  }
  return 'Eşleştirme bağlantısı oluşturulamadı. Tekrar dene.';
}

function useAgentPairing(request: Lab['request']) {
  const [pairing, setPairing] = useState<Pairing & { target: PairingTarget }>();
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  useEffect(() => {
    if (!pairing) return;
    const timer = window.setTimeout(() => {
      setPairing(undefined);
      setNotice('Eşleştirme bağlantısının süresi doldu. Yeni bir bağlantı oluşturabilirsin.');
    }, Date.parse(pairing.expires_at) - Date.now());
    return () => window.clearTimeout(timer);
  }, [pairing]);

  const createPairing = async (target: PairingTarget) => {
    setCreating(true);
    setError('');
    setNotice('');
    try {
      const result = await request<Pairing>('/agent-pairings', { method: 'POST', body: '{}' });
      if (typeof result.code !== 'string' || !pairingCodePattern.test(result.code) || !Number.isFinite(Date.parse(result.expires_at))) {
        throw new Error('Invalid pairing response');
      }
      setPairing({ ...result, target });
      return result;
    } catch (err) {
      setError(pairingError(err));
    } finally {
      setCreating(false);
    }
  };

  return { pairing, creating, error, notice, createPairing };
}

function AgentPairingActions({ controls, panelUrl, canShare }: {
  controls: PairingControls; panelUrl?: string; canShare: boolean;
}) {
  const { pairing, creating, error, notice, createPairing } = controls;
  const remotePanel = panelUrl ?? (window.location.protocol === 'https:' && !isLoopbackHost(window.location.hostname) ? currentPanel() : undefined);
  const connect = async () => {
    const result = await createPairing('local');
    if (result) window.location.assign(agentHref(currentPanel(), result.code));
  };
  return <>
    <button type="button" className="button primary" disabled={creating} onClick={() => void connect()}>
      Bu bilgisayarı bağla
    </button>
    <button type="button" className="button secondary" disabled={creating} onClick={() => void createPairing('manual')}>
      Elle bağlantı kodu oluştur
    </button>
    {canShare && remotePanel && <button type="button" className="button secondary" disabled={creating} onClick={() => void createPairing('share')}>
      Başka bilgisayar için bağlantı oluştur
    </button>}
    {creating && <p role="status">Eşleştirme hazırlanıyor…</p>}
    <CopyValue label="Panel adresi" value={currentPanel()} buttonLabel="Panel adresini kopyala"/>
    {pairing && pairing.target !== 'share' && <>
      <CopyValue key={pairing.code} label="Bağlantı kodu" value={pairing.code} buttonLabel="Bağlantı kodunu kopyala"/>
      <p>Elle bağlanmak için Agent’ta <strong>Elle eşleştir</strong>’i açıp panel adresini ve kodu yapıştır.</p>
    </>}
    {pairing?.target === 'local' && <p>Agent açılmadıysa <a href={agentHref(currentPanel(), pairing.code)}>Agent’ı yeniden aç</a>.</p>}
    {remotePanel && pairing?.target === 'share' && <>
      <CopyValue key={pairing.code} label="Eşleştirme bağlantısı" value={shareHref(remotePanel, pairing.code)} buttonLabel="Bağlantıyı kopyala"/>
      <p>Bağlantıyı kartın başındaki kişiye gönder. Kendi hesabıyla giriş yapıp Agent’ı açabilir.</p>
    </>}
    {pairing && <>
      <p>Tek kullanımlık eşleştirmenin son saati <time dateTime={pairing.expires_at}>{new Date(pairing.expires_at).toLocaleTimeString('tr-TR')}</time>.</p>
    </>}
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
  </>;
}

function InstallationPairing({ request, panelUrl, operator }: Props) {
  const controls = useAgentPairing(request);
  return <AgentPairingActions controls={controls} panelUrl={panelUrl} canShare={operator}/>;
}

function AgentDownloadLink() {
  return <a className="button secondary" href={installerPath()} download><Icon name="download" size={16}/>Windows için Agent’ı indir</a>;
}

export function AgentHandoff({ code, onDismiss }: { code: string; onDismiss: () => void }) {
  return <section className="agent-handoff guide-panel" aria-label="Bilgisayar eşleştirme bağlantısı">
    <h2>Bu bilgisayarı ekibe bağla</h2>
    <p>Agent kuruluysa aç ve hangi çalışma alanına bağlanacağını onayla.</p>
    <div className="access-actions">
      <a className="button primary" href={agentHref(currentPanel(), code)}>Agent’ı aç ve bağla</a>
      <AgentDownloadLink/>
      <button type="button" className="text-button" onClick={onDismiss}>Kapat</button>
    </div>
  </section>;
}

function InstallationSteps({ operator, request, panelUrl }: Props) {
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

  return <ol className="guide-steps agent-install-steps">
    <li>
      <strong>Agent’ı kur</strong>
      {installation.installer_available
        ? <><p>Kurulum dosyasını kartın takılacağı Windows bilgisayarında aç.</p>
          <AgentDownloadLink/></>
        : <p>{installation.pairing_enabled ? 'Windows kurulum dosyası henüz sunucuda yok.' : 'Agent’ı indirmek için paneli HTTPS üzerinden veya sunucunun kendi bilgisayarında aç.'}</p>}
    </li>
    <li>
      <strong>Bilgisayarı eşleştir</strong>
      {!installation.pairing_enabled ? <p>Bu site adresinde bilgisayar eşleştirme kullanılamıyor.</p>
        : <>
          <p>Bu bilgisayarda Agent’ı aç ve bağlantıyı onayla.</p>
          <InstallationPairing request={request} panelUrl={panelUrl} operator={operator}/>
        </>}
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
