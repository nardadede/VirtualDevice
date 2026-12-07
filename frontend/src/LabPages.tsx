import { useEffect, useRef, useState } from 'react';
import { Icon } from './visuals';
import type { Lab } from './Workspace';
import { latestSeenDevice, type Agent, type Device } from './model';
import type { useComputerArchive } from './useComputerArchive';
import './access.css';

const agentExample = 'python -m virtualdevice.agent --server ws://127.0.0.1:8000 --id workstation-01 --name "Atölye" --token-env VD_AGENT_TOKEN --state-dir .local/workstation-01';
export function CommandExample({ value }: { value: string }) {
  const [feedback, setFeedback] = useState('');
  const copy = async () => {
    try { await navigator.clipboard.writeText(value); setFeedback('Kopyalandı') }
    catch { setFeedback('Komutu seçerek kopyalayabilirsin.') }
  };
  return <div className="guide-example"><pre><code>{value}</code></pre><div>
    <button type="button" className="text-button" onClick={() => void copy()}>Komutu kopyala</button>
    <span role="status">{feedback}</span></div></div>;
}

export function Help({ showConnection, onOpenWizard }: { showConnection: boolean; onOpenWizard: () => void }) {
  const connectionHeading = useRef<HTMLElement>(null);
  useEffect(() => {
    if (showConnection) connectionHeading.current?.focus();
  }, [showConnection]);
  return <div className="guide-layout">
    <section className="guide-panel"><div className="guide-title"><Icon name="terminal"/><h2>İlk komutunu gönder</h2></div>
      <ol className="guide-steps">
        <li><strong>Kartı seç</strong><p>Kartlar sayfasında kullanacağın kartın adına tıkla. Telefonda listeyi “Kart değiştir” ile açabilirsin.</p></li>
        <li><strong>Kontrolü al</strong><p>Operatör hesabıyla kartı kontrol edebilirsin. Aynı anda bir kişi komut gönderebilir. İzleyiciler gelen verileri takip edebilir.</p></li>
        <li><strong>Yanıtı terminalde gör</strong><p>Sanal kartta <code>ping</code> yazıp gönder. Kart <code>pong</code> yanıtını verir. Fiziksel kartta, yüklü yazılımın tanıdığı bir komutu kullan.</p></li>
      </ol>
    </section>
    <section className="guide-panel guide-questions"><div className="guide-title"><Icon name="help"/><h2>Sık sorulanlar</h2></div>
      <details><summary>Sanal kart nedir?</summary><p>Fiziksel kart bağlamadan deneyebileceğin bir karttır. Seri çıktıyı, ölçümleri ve yazılım yükleme sonucunu simülatör üretir. Kart listesinde “Sanal” etiketiyle görünür.</p></details>
      <details><summary>Deney raporunu nasıl alırım?</summary><p>Kartın Deney sekmesinde “Deneyi başlat”a bas. Terminalden komutlarını gönder. Kartın yanındaki arkadaşın aynı deneye kendi hesabından gözlem notu ekleyebilir. “Deneyi bitir”e bastığında komutları, karttan gelen mesajları, yükleme sonuçlarını ve notları “Raporu indir” ile tek dosyada alabilirsin.</p></details>
      <details open={showConnection}><summary ref={connectionHeading}>Fiziksel kartımı nasıl bağlarım?</summary>
        <p><strong>Windows’ta</strong> Bilgisayarlar sayfasından Agent’ı kartın takılı olduğu bilgisayara indirip kur. Panelde “Bu bilgisayarı bağla”ya bas veya operatörün gönderdiği eşleştirme bağlantısını aç. Agent’ta bağlantıyı onayla ve kartı USB veri kablosuyla tak.</p>
        <button type="button" className="button secondary" onClick={onOpenWizard}>Sihirbazı aç<Icon name="arrow" size={15}/></button>
        <details className="guide-cli"><summary>Agent’ı komut satırından kuruyorum</summary>
        <h3>Arduino kartlarını otomatik tanı</h3><p>Agent’ı aşağıdaki seçenekle başlatınca USB kimliği tanınan Arduino Micro, Uno R3 ve Uno R4 Minima kartları takıldıkça listede görünür. Micro’nun önceki yükleme kaydına aynı USB yuvasından ulaşabilirsin.</p>
        <CommandExample value={agentExample + ' --auto-boards'}/>
        <p>Bağlantıyı incelemek için kartın takılı olduğu bilgisayarda <code>python -m virtualdevice.agent.diagnose</code> komutunu çalıştır. ESP32 ve NUCLEO-F446RE yüklemesi için kart modelini ve USB seri numarasını Agent’a bir kez tanıt.</p>
        <p>Bu örnekte sunucu aynı bilgisayarda çalışıyor. Kart arkadaşının evindeyse <code>ws://127.0.0.1:8000</code> yerine arkadaşının bilgisayarından erişilebilen sunucunun <code>wss://</code> adresini yaz. Bilgisayar kimliği ile <code>VD_AGENT_TOKEN</code> ortam değişkenindeki anahtar, sunucuda tanımlanan değerlerle eşleşmeli.</p>
        </details>
      </details>
      <details><summary>Hangi yazılım dosyasını seçmeliyim?</summary><p>Seçili kart için kabul edilen dosya Yazılım sekmesinde belirtilir. Dosyayı o kart modeli için derle.</p><dl className="guide-formats">
        <dt>Uno R4 Minima</dt><dd><code>*.uno-r4-minima.bin</code></dd><dt>Uno R3</dt><dd><code>*.ino.hex</code> uygulama dosyası</dd>
        <dt>Arduino Micro</dt><dd>Micro için derlenmiş <code>*.micro.ino.hex</code> uygulama dosyası</dd>
        <dt>STM32 NUCLEO-F446RE</dt><dd><code>*.nucleo-f446re.bin</code>, başlangıç adresi <code>0x08000000</code></dd>
        <dt>Klasik ESP32</dt><dd>Yüklü bölüm tablosuna uygun uygulama <code>.bin</code> dosyası</dd>
        <dt>Sanal ESP32</dt><dd>Projenin <code>examples/firmware</code> klasöründeki VD-SIM demo dosyası</dd></dl>
      </details>
      <details><summary>Eski yazılıma nasıl dönülür?</summary><p>Geri yüklemeyi destekleyen kartlarda yüklemeden önce bilgisayara yedek alınır. Yazma veya doğrulama başarısız olursa bağlantı aracı önceki yazılımı geri yüklemeyi dener.</p>
        <p>İş yarıda kalırsa aynı kartı aynı bilgisayara bağla. Yazılım sekmesinde yedek varsa kurtarma adımları görünür. Uno R4 Minima için programlayıcı durduktan sonra RESET düğmesine iki kez bas ve kartın yeniden görünmesini bekle.</p>
        <p>Arduino Micro için özgün kartı kayıtlı USB yuvasına tak. Aynı kartın takılı olduğunu kartın yanındaki kişi doğruladıktan sonra kurtarma ekranındaki adımları izle.</p>
        <p>Başarılı bir güncellemeden sonra isteyerek eski sürüme dönmek için, eski sürümün elindeki dosyasını normal yükleme adımlarıyla yükle.</p></details>
      <details><summary>Bağlantı kesilirse ne olur?</summary><p>Konsol yeniden bağlanmayı dener ve bilgisayarda saklanan seri kayıtları getirir. Eksik kayıtlar terminalde belirtilir. Komut göndermeye devam etmek için kontrolü tekrar al.</p></details>
      <details><summary>Kendi sanal kartlarımı nasıl başlatırım?</summary><p>Sunucuda tanımlı bilgisayar kimliğini ve anahtarını kullan. Projenin Python ortamında bağlantı aracını simülasyon seçeneğiyle başlat.</p><CommandExample value={agentExample + ' --simulate'}/></details>
    </section>
  </div>;
}

const signalTime = new Intl.DateTimeFormat('tr-TR', { dateStyle: 'short', timeStyle: 'medium' });

function ComputerCard({ agent, cards, onRevoke, onDelete, archived, onArchive, onOpenDevice }: {
  agent: Agent;
  cards: Device[];
  onRevoke?: (id: string, emergency: boolean) => Promise<void>;
  onDelete?: (id: string) => Promise<void>;
  archived: boolean;
  onArchive?: (id: string, archive: boolean) => void;
  onOpenDevice?: (id: string) => void;
}) {
  const [confirmation, setConfirmation] = useState<'normal' | 'emergency' | 'delete' | null>(null);
  const [revokedHere, setRevokedHere] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const revoked = agent.revoked || revokedHere;
  const connected = agent.online && !revoked;
  const onlineCount = connected ? cards.filter(card => card.online).length : 0;
  const lastSeen = latestSeenDevice(cards);
  const displayedCards = connected ? cards : lastSeen ? [lastSeen] : [];
  const emergency = confirmation === 'emergency';
  const revoke = async () => {
    if (!onRevoke) return;
    setBusy(true);
    setError('');
    try {
      await onRevoke(agent.id, emergency);
      setRevokedHere(true);
      setConfirmation(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Bilgisayarın eşleştirmesi kaldırılamadı.');
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    if (!onDelete) return;
    setBusy(true);
    setError('');
    try { await onDelete(agent.id); setConfirmation(null); }
    catch (cause) { setError(cause instanceof Error ? cause.message : 'Bilgisayar silinemedi.'); }
    finally { setBusy(false); }
  };

  return <article className={'computer-card' + (connected ? '' : ' computer-offline')}>
    <div className="computer-top"><span className="computer-icon"><Icon name="devices" size={22}/></span>
      <div className="computer-name"><h2>{agent.name}</h2><p>{agent.simulated ? 'Sanal kart bağlantısı' : 'Fiziksel kart bağlantısı'}</p></div>
      <span className={'computer-status' + (revoked ? ' revoked' : connected ? ' online' : '')} role={revokedHere ? 'status' : undefined}>
        {revoked ? 'Eşleştirme kaldırıldı' : connected ? 'Çevrimiçi' : 'Çevrimdışı'}</span></div>
    <h3 className="computer-inventory-summary">{connected ? `${cards.length} kayıtlı kart · ${onlineCount} çevrimiçi`
      : cards.length ? 'Son görülen kart' : 'Kayıtlı kart yok'}</h3>
    {displayedCards.length > 0 && <ul className="computer-boards">{displayedCards.map(card => {
      const online = connected && card.online;
      return <li key={card.id}>
        <span className="computer-board-name">{onOpenDevice
          ? <button type="button" className="board-shortcut" onClick={() => onOpenDevice(card.id)}>{card.name}<Icon name="arrow" size={14}/></button>
          : card.name}
          {card.board !== 'Generic Serial' && !card.name.includes(card.board) && <small>{card.board}</small>}</span>
        <span className={'computer-status' + (online ? ' online' : '')}>{online ? 'Çevrimiçi' : 'Çevrimdışı'}</span>
      </li>;
    })}</ul>}
    <dl><div><dt>Son bağlantı sinyali</dt><dd>{agent.last_seen && Number.isFinite(Date.parse(agent.last_seen))
      ? <time dateTime={agent.last_seen}>{signalTime.format(new Date(agent.last_seen))}</time> : 'Henüz sinyal yok'}</dd></div>
      <div><dt>Bilgisayar kimliği</dt><dd>{agent.id}</dd></div></dl>
    {onRevoke && !revoked && <div className="computer-pairing">
      {agent.paired && confirmation !== 'delete' && (confirmation ? <div className="access-confirm" role="group" aria-label={`${agent.name} erişimini kaldırmayı onayla`}>
        <p>{emergency
          ? 'Agent’ın anahtarı hemen iptal edilir. Bilgisayarda başlamış yazılım yüklemesi kendi başına sürebilir. Kurtarma kayıtları saklanır.'
          : 'Bu bilgisayarın bağlantısı kesilecek. Yeniden bağlamak için panelden yeni bir eşleştirme başlatman gerekir. Kart ve işlem kayıtları saklanır.'}</p>
        <div className="access-actions"><button type="button" className="button danger" disabled={busy} onClick={() => void revoke()}>
          {busy ? 'Erişim kaldırılıyor…' : emergency ? 'Erişimi hemen iptal et' : 'Bilgisayarın erişimini kaldır'}</button>
        <button type="button" className="button secondary" disabled={busy} onClick={() => { setConfirmation(null); setError('') }}>Vazgeç</button></div>
        {error && <p className="access-error" role="alert">{error}</p>}
      </div> : <div className="access-actions">
        <button type="button" className="button secondary" onClick={() => setConfirmation('normal')}><Icon name="lock" size={15}/>Eşleştirmeyi kaldır</button>
        <button type="button" className="button secondary" onClick={() => setConfirmation('emergency')}><Icon name="warning" size={15}/>Acil iptal</button>
      </div>)}
      {!agent.paired && <p className="small muted">Bu bilgisayarın bağlantı anahtarı sunucudan yönetilir.</p>}
    </div>}
    {((onArchive && (archived || !agent.online)) || (onDelete && agent.paired && !agent.online)) && <div className="access-actions computer-archive-action">
      {onArchive && (archived || !agent.online) && <button type="button" className="button secondary" disabled={busy}
        onClick={() => onArchive(agent.id, !archived)}>{archived ? 'Arşivden çıkar' : 'Arşivle'}</button>}
      {onDelete && agent.paired && !agent.online && confirmation === null &&
        <button type="button" className="button secondary" onClick={() => setConfirmation('delete')}>Bilgisayarı sil</button>}
    </div>}
    {onDelete && !agent.online && confirmation === 'delete' && <div className="access-confirm" role="group" aria-label={`${agent.name} silme onayı`}>
      <p>Bilgisayar, eşleştirmesi ve kart listesi şirketten kaldırılacak. Deney ve işlem geçmişi saklanır.</p>
      <div className="access-actions">
        <button type="button" className="button danger" disabled={busy} onClick={() => void remove()}>Sil ve eşleştirmeyi kaldır</button>
        <button type="button" className="button secondary" disabled={busy} onClick={() => { setConfirmation(null); setError(''); }}>Vazgeç</button>
      </div>
      {error && <p className="access-error" role="alert">{error}</p>}
    </div>}
  </article>;
}

type AgentsLab = Pick<Lab, 'agents' | 'devices'> & Partial<Pick<Lab, 'request' | 'refresh' | 'restricted'>>;
export function Agents({ lab, canManageAccess = false, archive, onOpenDevice }: { lab: AgentsLab; canManageAccess?: boolean; archive: ReturnType<typeof useComputerArchive>; onOpenDevice?: (id: string) => void }) {
  const { archivedIds, archiveError, updateArchive } = archive;
  const { request, refresh } = lab;
  const revoke = canManageAccess && request && refresh ? async (id: string, emergency: boolean) => {
    const pairingPath = `/agents/${encodeURIComponent(id)}/pairing`;
    await request<void>(emergency ? pairingPath + '/emergency-revoke' : pairingPath,
      { method: emergency ? 'POST' : 'DELETE', allowNoContent: true });
    void refresh();
  } : undefined;
  const remove = canManageAccess && request && refresh ? async (id: string) => {
    await request<void>(`/agents/${encodeURIComponent(id)}`, { method: 'DELETE', allowNoContent: true });
    void refresh();
  } : undefined;
  const archived = lab.agents.filter(agent => !agent.online && archivedIds.has(agent.id));
  const visible = lab.agents.filter(agent => agent.online || !archivedIds.has(agent.id));
  const card = (agent: Agent) => <ComputerCard key={agent.id} agent={agent}
    cards={lab.devices.filter(device => device.agent_id === agent.id)} onRevoke={revoke} onDelete={remove}
    archived={archivedIds.has(agent.id)} onArchive={updateArchive} onOpenDevice={agent.revoked || (!agent.online && archivedIds.has(agent.id)) ? undefined : onOpenDevice}/>;

  return <>
    {archiveError && <p className="access-error" role="alert">{archiveError}</p>}
    <div className="computer-grid">{visible.length ? visible.map(card)
      : <section className="console-empty"><Icon name="devices" size={32}/>
        <h2>{archived.length ? 'Ana listede bilgisayar yok' : lab.restricted ? 'Erişebildiğin bilgisayar yok' : 'Bağlı bilgisayar yok'}</h2>
        <p>{archived.length ? 'Arşivlenen bilgisayarları aşağıdan açabilirsin.' : lab.restricted
          ? 'Erişim yetkisi verilen kartların bilgisayarları burada görünür.'
          : 'Bir bilgisayarda bağlantı aracını başlatınca kartları burada görünür.'}</p>
      </section>}
    </div>
    {archived.length > 0 && <details className="computer-archive guide-panel">
      <summary>Arşivlenen bilgisayarlar ({archived.length})</summary>
      <p className="access-help">Arşiv tercihi bu tarayıcıda saklanır. Yeniden bağlanan bilgisayar ana listede görünür.</p>
      <div className="computer-grid">{archived.map(card)}</div>
    </details>}
  </>;
}
