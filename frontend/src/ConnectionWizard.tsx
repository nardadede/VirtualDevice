import { useEffect, useState, type ReactNode } from 'react';
import { devicePath, isLoopbackHost, workspacePrefix } from './api';
import { CommandExample } from './LabPages';
import { effectiveDeviceRole, ownsControl, type Device, type SerialState, type User } from './model';
import type { Lab } from './Workspace';
import { Icon } from './visuals';
import './connectionWizard.css';

type WizardLab = Pick<Lab, 'agents' | 'devices' | 'epochs' | 'jobs' | 'selectedId' | 'loading' | 'connection' | 'request' | 'acquire' | 'release'>
  & { restricted?: boolean };
type Props = { lab: WizardLab; user: User; onOpenDevice: (id: string) => void; onOpenGuide: () => void };
type Reading = { label: string; tone: 'good' | 'wait' | 'neutral' | 'issue' };
type Probe = { status: 'responded' | 'no_reply' | 'inconclusive'; message: string };

const serialReadings: Record<Exclude<SerialState, 'ready' | 'bootloader'>, { reading: Reading; description: string }> = {
  not_present: {
    reading: { label: 'Kart algılanmıyor', tone: 'issue' },
    description: 'Agent bu kartı son taramada bulamadı. USB kablosunu kartın takılı olduğu bilgisayara yeniden tak. Gerekirse veri aktarabilen bir kablo veya farklı bir USB girişi dene.',
  },
  opening: {
    reading: { label: 'Seri port açılıyor', tone: 'wait' },
    description: 'Agent kartı algıladı ve seri portu açmayı deniyor. Durum birkaç saniye içinde güncellenir.',
  },
  access_denied: {
    reading: { label: 'Seri porta erişim engellendi', tone: 'issue' },
    description: 'Kart algılandı, ancak işletim sistemi seri porta erişimi reddetti. Arduino IDE Seri Monitörü gibi açık uygulamaları kapat. Sorun sürerse Agent’ın çalıştığı hesabın seri port iznini kontrol et.',
  },
  port_busy: {
    reading: { label: 'Seri port başka bir işlemde', tone: 'issue' },
    description: 'Kart algılandı, ancak seri port kullanımda. Arduino IDE Seri Monitörü, seri terminal veya kartı kullanan ikinci Agent’ı kapat.',
  },
  serial_error: {
    reading: { label: 'Seri bağlantı hatası', tone: 'issue' },
    description: 'Agent portu kullanırken bir hata aldı. Kartı çıkarıp yeniden tak. Hata sürerse kartın takılı olduğu bilgisayarda seri portu ve sürücüyü yerel tanılama ile kontrol et.',
  },
  programming: {
    reading: { label: 'Yazılım işlemi sürüyor', tone: 'wait' },
    description: 'Agent yazılımı yüklerken seri portu kullanabilir. İlerlemeyi kartın Yazılım bölümünden izle.',
  },
  recovery_required: {
    reading: { label: 'Kart kurtarma bekliyor', tone: 'issue' },
    description: 'Önceki yazılım işleminin sonucu doğrulanamadı. Kartın Yazılım bölümünden işlem durumunu ve varsa kurtarma adımını incele.',
  },
};

function Step({ title, reading, children }: { title: string; reading: Reading; children: ReactNode }) {
  return <li className="wizard-step"><div className="wizard-step-title"><h3>{title}</h3>
    <span className={'wizard-reading ' + reading.tone}><span aria-hidden="true"/>{reading.label}</span></div>
    {children}</li>;
}

function LocalDiagnosis() {
  const [environment, setEnvironment] = useState('windows');
  const { hostname, origin } = window.location;
  const loopback = isLoopbackHost(hostname);
  // The shell command uses the browser origin and a validated workspace path.
  const usableOrigin = /^https?:\/\/(?:[a-z0-9.-]+|\[[a-f0-9:]+\])(?::\d+)?$/i.test(origin);
  const python = environment === 'windows' ? String.raw`.\.venv\Scripts\python.exe` : 'python';
  const command = python + ' -m virtualdevice.agent.diagnose' + (usableOrigin && !loopback ? ' --server "' + origin + workspacePrefix() + '"' : '');
  return <div className="wizard-diagnosis">
    <p>Kartın takılı olduğu Windows bilgisayarında VirtualDevice Agent’ı aç ve <strong>USB aygıtlarını göster</strong> düğmesine bas. Kartı çıkarıp taktıktan sonra “Taramayı yenile” ile portun görünüp görünmediğini kontrol et. Bu tarama eşleştirmeden önce de çalışır.</p>
    <details><summary>Komut satırından kontrol et</summary>
    <p>Projenin kurulu olduğu klasörü aç. {environment === 'windows' ? 'Komutu PowerShell’de çalıştır.' : 'Projenin Python ortamını etkinleştir ve komutu çalıştır.'}</p>
    <label>Komut ortamı<select value={environment} onChange={event => setEnvironment(event.target.value)}>
      <option value="windows">Windows PowerShell</option><option value="activated">Etkin Python ortamı</option>
    </select></label>
    <CommandExample key={command} value={command}/>
    {loopback && <p>Bu ekran yerel sunucuda açık. Başka bir bilgisayardan sunucuyu da sınamak için komuta <code>--server</code> ve o bilgisayardan erişilebilen sunucu adresini ekle.</p>}
    </details></div>;
}

function ResponseStep({ lab, user, device, ready, controlled, canAcquire, blocker }: {
  lab: WizardLab; user: User; device?: Device; ready: boolean; controlled: boolean; canAcquire: boolean; blocker: string;
}) {
  const [pending, setPending] = useState<'control' | 'probe' | 'release' | null>(null);
  const [result, setResult] = useState<Probe | null>(null);
  const [error, setError] = useState('');
  const run = async (action: 'control' | 'probe' | 'release') => {
    if (pending || !device) return;
    setPending(action);
    setError('');
    setResult(null);
    try {
      if (action === 'control') await lab.acquire(device.id);
      if (action === 'release') await lab.release(device.id);
      if (action === 'probe') {
        if (!ready || !ownsControl(user, device, lab.epochs[device.id], Date.now())) throw new Error('Kontrol süresi doldu. Kartın kontrolünü yeniden al.');
        const reply = await lab.request<Probe>(devicePath(device.id) + '/connection-test', {
          method: 'POST', body: JSON.stringify({ epoch: lab.epochs[device.id] }),
        });
        setResult(reply);
      }
    } catch (e) { setError(e instanceof Error ? e.message : 'İşlem tamamlanamadı. Bağlantıyı kontrol et.') }
    finally { setPending(null) }
  };
  let reading: Reading = { label: 'Test edilmedi', tone: 'neutral' };
  if (pending === 'probe') reading = { label: 'Pong bekleniyor', tone: 'wait' };
  if (result?.status === 'responded') reading = { label: 'Pong alındı', tone: 'good' };
  if (result?.status === 'no_reply') reading = { label: 'Pong bekleme süresi doldu', tone: 'wait' };
  if (result?.status === 'inconclusive') reading = { label: 'Sonuç belirsiz', tone: 'wait' };
  return <Step title="Kartın yanıtı" reading={reading}>
    {(!ready || (!controlled && !canAcquire)) ? <p>{blocker}</p> : <>
      <p>{device?.simulated ? 'Seçili sanal karta' : 'Karttaki yazılım bu komutu destekliyorsa'} bir kez <code>ping</code> gönder ve seri porttan <code>pong</code> yanıtını bekle.</p>
      {!controlled && <p>Test komutunu göndermek için önce kartın kontrolünü al.</p>}
      <div className="wizard-actions">
        {controlled ? <><button className="button primary" disabled={!!pending} onClick={() => void run('probe')}><Icon name="play" size={15}/>Ping gönder</button>
          <button className="button secondary" disabled={!!pending} onClick={() => void run('release')}>Kontrolü bırak</button></>
          : <button className="button primary" disabled={!!pending} onClick={() => void run('control')}><Icon name="lock" size={15}/>Kontrolü al</button>}
      </div></>}
    <div role="status" aria-live="polite" className="wizard-result">{pending === 'probe' && 'Komut gönderiliyor, yeni kart yanıtı bekleniyor.'}
      {result && <p>{result.message}</p>}</div>
    {error && <p className="wizard-error" role="alert">{error}</p>}
  </Step>;
}

function WizardContent({ lab, user, onOpenDevice, onOpenGuide }: Props) {
  const [selection, setSelection] = useState(() => {
    const initial = lab.devices.find(d => d.id === lab.selectedId) ?? lab.devices.find(d => d.online) ?? lab.devices[0];
    return { hostId: initial?.agent_id ?? lab.agents[0]?.id ?? '', deviceId: initial?.id ?? '' };
  });
  const [now, setNow] = useState(Date.now);
  useEffect(() => { const id = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(id) }, []);
  const agent = lab.agents.find(a => a.id === selection.hostId);
  const hostId = lab.restricted && !agent ? '' : selection.hostId;
  const devices = lab.devices.filter(d => d.agent_id === hostId);
  const device = devices.find(d => d.id === selection.deviceId);
  const hostNames = new Map<string, number>();
  for (const host of lab.agents) hostNames.set(host.name, (hostNames.get(host.name) ?? 0) + 1);
  const deviceId = lab.restricted && !device ? '' : selection.deviceId;
  const live = lab.connection === 'live';
  const hostOnline = live && !!agent?.online && !agent.revoked;
  const portOnline = hostOnline && !!device?.online;
  const bootloader = device?.port.startsWith('dfu://') ? 'DFU' : device?.port.startsWith('caterina://') ? 'Caterina' : null;
  let serialState = device?.serial_state;
  if (device?.status === 'recovering' || (device && lab.jobs[device.id]?.some(job => job.status === 'unknown'))) {
    serialState = 'recovery_required';
  } else if (device?.status === 'flashing' || (device && lab.jobs[device.id]?.some(job => ['queued', 'running'].includes(job.status)))) {
    serialState = 'programming';
  }
  const serialDiagnosis = serialState && serialState !== 'ready' && serialState !== 'bootloader' ? serialReadings[serialState] : null;
  const ready = !!device && portOnline && !bootloader && (!serialState || serialState === 'ready') && device.status !== 'offline';
  const operator = !!device && effectiveDeviceRole(user, device) === 'operator';
  const epoch = device && lab.epochs[device.id];
  const controlled = !!device && ready && operator && ownsControl(user, device, epoch, now);
  const canAcquire = ready && operator
    && (!device.controller || device.controller.user_id === user.id || Date.parse(device.controller.expires_at) <= now);
  const leaseOwner = device?.controller && Date.parse(device.controller.expires_at) > now ? device.controller.user_id : null;
  // Renewals change the write epoch. The observation still belongs to the same operator and serial stream.
  const probeKey = JSON.stringify([hostId, deviceId, lab.connection, agent?.online, device?.stream_id, device?.port,
    device?.online, device?.status, leaseOwner, ready]);

  let usb: Reading = { label: 'Yerel kontrol gerekli', tone: 'wait' };
  let usbText = 'USB kablosunu kartın kullanılacağı bilgisayara tak. Seri portu ve varsa tanınan kart modelini o bilgisayarda görebilirsin.';
  if (agent?.revoked) {
    usb = { label: 'Yeni eşleştirme gerekli', tone: 'wait' };
    usbText = 'Bilgisayar yeniden eşleştirilince güncel kart durumu gösterilir.';
  } else if (hostId && !hostOnline) {
    usb = { label: 'Agent bağlantısı bekleniyor', tone: 'wait' };
    usbText = device ? 'Son bildirilen port ' + device.port + '. Agent bağlandığında güncel kart durumu gösterilir.'
      : 'Agent bu sunucuya bağlandığında kartın seri port durumu gösterilir.';
  } else if (serialDiagnosis) {
    usb = serialDiagnosis.reading;
    usbText = serialDiagnosis.description;
  } else if (device?.simulated) {
    usb = { label: 'Sanal kart', tone: 'neutral' };
    usbText = 'Bu kartı simülatör sağlıyor. Fiziksel USB bağlantısını sınamak için kartın takılı olduğu bilgisayarı seç.';
  } else if (bootloader || serialState === 'bootloader') {
    const reportedMode = bootloader ? ' (' + bootloader + ')' : '';
    const current = serialState === 'bootloader' || portOnline;
    usb = { label: current ? 'Yükleme modu' : 'Son bildirim yükleme modu', tone: 'wait' };
    usbText = 'Agent ' + (current ? 'kartın yükleyicisini' : 'en son kartın yükleyicisini') + reportedMode
      + ' bildirdi. Seri yanıt testi için kartın normal uygulama moduna dönmesi gerekiyor.';
  } else if (portOnline && device) {
    usb = { label: 'Port bildirildi', tone: 'good' };
    usbText = 'Agent ' + device.port + ' üzerinde ' + device.name + ' kartının seri portunu açtı.';
  } else if (device) {
    usb = { label: 'Port çevrimdışı', tone: 'issue' };
    usbText = 'Son bildirilen port ' + device.port + '. Bu Agent ayrıntılı seri durum bildirmiyor. Kartın takılı olduğu bilgisayarda yerel tanılamayı çalıştır.';
  } else if (hostOnline && deviceId) {
    usb = { label: 'Kart algılanmıyor', tone: 'issue' };
    usbText = 'Seçtiğin kart şu anda bu bilgisayarın listesinde görünmüyor. Kartı yeniden bağla ve seri portun listelenmesini bekle.';
  } else if (hostOnline && devices.some(d => d.online || (d.serial_state && d.serial_state !== 'not_present'))) {
    usb = { label: 'Kart seçimi gerekli', tone: 'wait' };
    usbText = 'Bu bilgisayardaki kartlardan birini seçerek seri port durumunu görebilirsin.';
  } else if (hostOnline) {
    usb = { label: 'Seri cihaz algılanmadı', tone: 'issue' };
    usbText = 'Bu bilgisayar için görülebilen güncel bir seri cihaz yok. Kartı bir veri kablosuyla bağla, sonra işletim sisteminde bir seri port göründüğünü kontrol et.';
  }
  const hostReading: Reading = agent?.revoked ? { label: 'Eşleştirme kaldırıldı', tone: 'issue' }
    : !live ? { label: 'Güncelleme bekleniyor', tone: 'wait' }
    : hostOnline ? { label: 'Agent bağlı', tone: 'good' }
    : agent ? { label: 'Agent çevrimdışı', tone: 'issue' } : { label: 'Bağlantı bekleniyor', tone: 'wait' };
  const hostText = agent?.revoked ? 'Bilgisayarlar sayfasından yeni bir bağlantı kodu oluştur. Kartın takılı olduğu bilgisayarda VirtualDevice Agent’ı aç ve Yeni eşleştirme seçeneğiyle bu kodu gir.'
    : !live ? 'Tarayıcı ile sunucu arasında canlı bağlantı kurulunca Agent durumu güncellenir.'
    : hostOnline ? agent.name + ' bilgisayarındaki Agent bu sunucuya kimliğini doğrulayarak bağlandı.'
    : 'Kartın takılı olduğu bilgisayarda VirtualDevice Agent’ı aç. Bağlantı durumu ve sunucu adresini Agent penceresinden kontrol et.';
  let blocker = 'Test için bağlantısı açık bir bilgisayar ve seri kart seç.';
  if (hostOnline && (serialState === 'programming' || serialState === 'recovery_required')) blocker = 'Yazılım yükleme veya kurtarma işlemi bitince test kullanılabilir.';
  else if (hostOnline && (bootloader || serialState === 'bootloader')) blocker = 'Normal uygulama modunda seri port açıldığında testi çalıştırabilirsin.';
  else if (hostOnline && device && !ready) blocker = 'Kartın seri portu açıldığında yanıt testi kullanılabilir.';
  else if (ready && !operator) blocker = 'Bu kartın bağlantı durumunu görebilirsin. Komut testini bir operatör başlatabilir.';
  else if (ready && device?.controller && !canAcquire) blocker = device.controller.name + ' kartı kontrol ediyor. Kontrol bırakıldığında testi başlatabilirsin.';

  return <div className="connection-wizard">
    <section className="wizard-target" aria-label="Bağlantı hedefi"><h2>Hangi kartı bağlıyorsun?</h2>
      <label>Bağlantı bilgisayarı<select value={hostId} onChange={event => {
        const id = event.target.value;
        const cards = lab.devices.filter(d => d.agent_id === id);
        setSelection({ hostId: id, deviceId: (cards.find(d => d.online) ?? cards[0])?.id ?? '' });
      }}>
        <option value="">Bilgisayarım listede yok</option>
        {hostId && !agent && <option value={hostId}>{hostId} · Kayıt bekleniyor</option>}
        {lab.agents.map(a => <option key={a.id} value={a.id}>{a.name}{a.simulated ? ' · Simülatör' : ''}
          {hostNames.get(a.name)! > 1 && ` · ${a.revoked ? 'Eşleştirme kaldırıldı' : a.online ? 'Çevrimiçi' : 'Çevrimdışı'} · ${a.id}`}</option>)}
      </select></label>
      {hostId && <label>Test edilecek kart<select value={deviceId} onChange={event => setSelection({ hostId, deviceId: event.target.value })}>
        <option value="">Kartım listede yok</option>
        {deviceId && !device && <option value={deviceId}>{deviceId} · Kayıt bekleniyor</option>}
        {devices.map(d => <option key={d.id} value={d.id}>{d.name} · {d.port}</option>)}
      </select></label>}
      {device && <button type="button" className="button secondary" onClick={() => onOpenDevice(device.id)}>Kartı aç<Icon name="arrow" size={15}/></button>}
      <button type="button" className="wizard-guide" onClick={onOpenGuide}><Icon name="help" size={16}/>Kurulum rehberini aç</button>
    </section>
    <section className="wizard-checks" aria-label="Bağlantı kontrolleri"><h2>Bağlantı kontrolleri</h2>
      <ol>
        <Step title="Agent ve sunucu" reading={hostReading}><p>{hostText}</p></Step>
        <Step title="Kart ve seri port" reading={usb}><p role="status">{usbText}</p>
          {!device?.simulated && (!hostId ? <LocalDiagnosis/> : <details><summary>Bilgisayardaki USB aygıtlarını kontrol et</summary><LocalDiagnosis/></details>)}
        </Step>
        <ResponseStep key={probeKey} lab={lab} user={user} device={device} ready={ready} controlled={controlled} canAcquire={!!canAcquire} blocker={blocker}/>
      </ol>
    </section>
  </div>;
}

export default function ConnectionWizard(props: Props) {
  if (props.lab.loading && !props.lab.agents.length && !props.lab.devices.length) return <p role="status">Bağlantı bilgileri alınıyor…</p>;
  return <WizardContent {...props}/>;
}
