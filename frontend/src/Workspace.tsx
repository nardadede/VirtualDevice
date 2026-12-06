import { useEffect, useLayoutEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from 'react';
import { devicePath } from './api';
import { canResolveFirmware, effectiveDeviceRole, emptyStream, ownsControl, validCommand, type Device, type FirmwareJob, type SerialRecord, type StreamState, type User } from './model';
import type { useLab } from './useLab';
import { Icon } from './visuals';
import ExperimentPanel from './ExperimentPanel';
import './workspace.css';

export type Lab = ReturnType<typeof useLab>;
const clockFormat = new Intl.DateTimeFormat('tr-TR', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
export const time = (timestamp: string | null) => {
  const millis = timestamp ? Date.parse(timestamp) : NaN;
  return Number.isFinite(millis) ? clockFormat.format(millis) : '—';
};
export const statusLabel = (status: string) => ({ available: 'Hazır', in_use: 'Kullanımda', flashing: 'Yükleme sürüyor', offline: 'Çevrimdışı', recovering: 'Kurtarma bekliyor' })[status] ?? status;
const knownMetrics = new Map<string, { label: string; unit?: string }>([
  ['temperature', { label: 'Sıcaklık', unit: '°C' }],
  ['temperature_c', { label: 'Sıcaklık', unit: '°C' }],
  ['humidity', { label: 'Nem', unit: '%' }],
  ['humidity_pct', { label: 'Nem', unit: '%' }],
  ['accel_x', { label: 'İvme X' }],
  ['accel_y', { label: 'İvme Y' }],
  ['accel_z', { label: 'İvme Z' }],
  ['accel_x_g', { label: 'İvme X', unit: 'g' }],
  ['accel_y_g', { label: 'İvme Y', unit: 'g' }],
  ['accel_z_g', { label: 'İvme Z', unit: 'g' }],
  ['distance_cm', { label: 'Mesafe', unit: 'cm' }],
  ['voltage_v', { label: 'Gerilim', unit: 'V' }],
  ['millivolts', { label: 'Gerilim', unit: 'mV' }],
  ['adc_raw', { label: 'ADC ham değeri' }],
  ['rpm', { label: 'Devir', unit: 'dev/dk' }],
  ['uptime_ms', { label: 'Çalışma süresi', unit: 'ms' }],
  ['uptime_s', { label: 'Çalışma süresi', unit: 'sn' }],
  ['led', { label: 'LED' }],
  ['led5', { label: 'D5 LED' }],
]);
export const metricLabel = (key: string, board?: string) => key === 'led' && board === 'Arduino Micro' ? 'D13 LED'
  : knownMetrics.get(key)?.label ?? key.replace(/_/g, ' ').replace(/^./, c => c.toUpperCase());
const numberFormat = new Intl.NumberFormat('tr-TR', { maximumFractionDigits: 2 });
const tickFormat = new Intl.NumberFormat('tr-TR', { notation: 'compact', maximumFractionDigits: 2 });
const metricValue = (value: number | undefined) => typeof value === 'number' && Number.isFinite(value) ? numberFormat.format(value) : '—';

function measurementValue(key: string, value: number) {
  if ((key === 'led' || key === 'led5') && (value === 0 || value === 1)) {
    return value === 1 ? 'Açık' : 'Kapalı';
  }
  const duration = key === 'uptime_ms' ? value / 1000 : value;
  if ((key === 'uptime_ms' || key === 'uptime_s') && duration >= 1) {
    const seconds = Math.floor(duration);
    const hours = Math.floor(seconds / 3600);
    const minutes = Math.floor(seconds / 60) % 60;
    return [hours ? `${numberFormat.format(hours)} sa` : '', minutes ? `${minutes} dk` : '', `${seconds % 60} sn`]
      .filter(Boolean).join(' ');
  }
  const unit = knownMetrics.get(key)?.unit;
  return unit ? `${metricValue(value)} ${unit}` : metricValue(value);
}

function Telemetry({ stream, device, connection }: { stream: StreamState; device: Device; connection: Lab['connection'] }) {
  const [range, setRange] = useState(60);
  const [metric, setMetric] = useState('');
  const [chartWidth, setChartWidth] = useState(720);
  const paneRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const pane = paneRef.current;
    if (!pane || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry.contentRect.width > 0) setChartWidth(Math.round(entry.contentRect.width));
    });
    observer.observe(pane);
    return () => observer.disconnect();
  }, []);
  const lastValues = new Map<string, number>();
  for (const { values } of stream.telemetry) {
    for (const [key, value] of Object.entries(values)) if (Number.isFinite(value)) lastValues.set(key, value);
  }
  for (const [key, value] of Object.entries(device.latest_telemetry)) {
    if (Number.isFinite(value)) lastValues.set(key, value);
  }
  const selected = lastValues.has(metric) ? metric : ['temperature_c', 'temperature'].find(key => lastValues.has(key))
    ?? lastValues.keys().next().value ?? '';
  const end = Date.now(), start = end - range * 1000;
  const points = stream.telemetry.map(p => ({ x: Date.parse(p.timestamp), y: p.values[selected] }))
    .filter(p => p.x >= start && p.x <= end && Number.isFinite(p.y));
  const divisor = selected === 'uptime_ms' ? 1000 : 1;
  const width = chartWidth, height = 240, pad = 44;
  const min = points.length ? Math.min(...points.map(p => p.y / divisor)) : 0;
  const max = points.length ? Math.max(...points.map(p => p.y / divisor)) : 1;
  const margin = Math.max((max - min) * .18, max === min ? Math.abs(max) * .01 : 0, .01);
  const low = min - margin, high = max + margin;
  const coords = points.map(p => `${pad + (p.x - start) / (end - start) * (width - pad - 12)},${height - pad - (p.y / divisor - low) / (high - low) * (height - pad - 12)}`);
  const latest = points.at(-1)?.y;
  const live = connection === 'live' && device.online;
  const label = metricLabel(selected, device.board);
  const unit = selected === 'uptime_ms' ? 'sn' : knownMetrics.get(selected)?.unit;
  return <div className="telemetry-pane" ref={paneRef}><div className="pane-header"><div><h3>{live ? 'Canlı ölçümler' : 'Ölçümler'}</h3><p>{device.simulated ? 'Simülatörün ürettiği değerler' : 'Karttan gelen sayısal değerler'} · {stream.telemetry.length} kayıt</p></div><label className="range-select"><span className="sr-only">Ölçüm aralığı</span><select value={range} onChange={e => setRange(Number(e.target.value))}><option value={60}>Son 1 dakika</option><option value={300}>Son 5 dakika</option><option value={600}>Son 10 dakika</option></select></label></div>
    {!live && lastValues.size > 0 && <p className="small muted">Bağlantı bekleniyor. Son alınan değerler gösteriliyor.</p>}
    {lastValues.size > 0 && <div className="metric-switcher">{Array.from(lastValues, ([key, value]) => {
      const name = metricLabel(key, device.board);
      const formatted = measurementValue(key, value);
      return <button type="button" key={key} className={key === selected ? 'metric-choice active' : 'metric-choice'} aria-label={`${name} ${formatted}`} aria-pressed={key === selected} onClick={() => setMetric(key)}>
        <span>{name}</span><strong>{formatted}</strong>
      </button>;
    })}</div>}
    {latest === undefined ? <div className="empty-chart"><Icon name="chart" size={34}/>
      <h4>{lastValues.size > 0 ? 'Bu aralıkta ölçüm yok' : live ? 'Ölçüm bekleniyor' : 'Kart bağlantısı bekleniyor'}</h4>
      {lastValues.size > 0 ? <p>Önceki ölçümler için daha geniş bir zaman aralığı seç.</p>
        : <p>Kart yazılımı seri porttan sayısal JSON gönderdiğinde değerler burada görünür. Örnek <code>{'{"temperature_c": 23.5}'}</code></p>}
    </div> : <div className="chart-wrap"><svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`${label} grafiği. ${points.length} ölçüm. Son değer ${measurementValue(selected, latest)}.`}>
      <defs><linearGradient id="chart-fill" x1="0" x2="0" y1="0" y2="1"><stop stopColor="#13796f" stopOpacity=".16"/><stop offset="1" stopColor="#13796f" stopOpacity="0"/></linearGradient></defs>
      {Array.from({ length: 4 }, (_, i) => { const y = 12 + i * (height - pad - 12) / 3; return <g key={i}><line x1={pad} x2={width - 12} y1={y} y2={y} stroke="#e0e5eb" strokeDasharray="3 5"/><text x={pad - 8} y={y + 4} textAnchor="end" fill="#606a77" fontSize="12">{tickFormat.format(high - i * (high - low) / 3)}</text></g> })}
      <path d={`M${coords[0]} L${coords.join(' L')} L${coords.at(-1)?.split(',')[0]},${height - pad} L${coords[0]?.split(',')[0]},${height - pad} Z`} fill="url(#chart-fill)"/>
      <polyline points={coords.join(' ')} fill="none" stroke="#13796f" strokeWidth="2.5" strokeLinejoin="round"/>
      {coords.at(-1) && <circle cx={coords.at(-1)!.split(',')[0]} cy={coords.at(-1)!.split(',')[1]} r="4" fill="#13796f" stroke="white" strokeWidth="2"/>}
      <text x={pad} y={height - 9} fill="#606a77" fontSize="12">{time(new Date(start).toISOString())}</text><text x={width - 12} y={height - 9} textAnchor="end" fill="#606a77" fontSize="12">Şimdi</text>
    </svg><div className="chart-caption"><span><span className="legend-dot"/>{label}{unit ? ` (${unit})` : ''}</span><span>{points.length} ölçüm · seçilen zaman aralığı</span></div></div>}
  </div>;
}

function terminalText(record: SerialRecord, formatSample: boolean) {
  const values = record.telemetry;
  if (formatSample && record.direction === 'rx' && values && Object.keys(values).length === 2
    && Number.isFinite(values.temperature) && Number.isFinite(values.humidity)) {
    return 'Sıcaklık ' + metricValue(values.temperature) + '  ·  Nem ' + metricValue(values.humidity);
  }
  return record.text;
}

const lineSources = { rx: 'Kart', tx: 'Komut', system: 'Sistem' };

function Terminal({ stream, device, connection, controlled, busy, onCommand, onClear }: { stream: StreamState; device: Device; connection: Lab['connection']; controlled: boolean; busy: boolean; onCommand: (text: string, ending: string) => Promise<void>; onClear: () => void }) {
  const [paused, setPaused] = useState<SerialRecord[] | null>(null);
  const [query, setQuery] = useState('');
  const [hideMeasurements, setHideMeasurements] = useState(false);
  const [following, setFollowing] = useState(true);
  const [showRaw, setShowRaw] = useState(false);
  const [command, setCommand] = useState('');
  const [ending, setEnding] = useState('lf');
  const terminalRef = useRef<HTMLDivElement>(null);
  const snapshot = paused ?? stream.records;
  const formatSample = device.simulated && !showRaw;
  const visible = useMemo(() => {
    const term = query.trim().toLowerCase();
    return snapshot.filter(record => {
      if (hideMeasurements && record.direction === 'rx' && record.telemetry && Object.keys(record.telemetry).length) return false;
      return !term || record.text.toLowerCase().includes(term) || (formatSample && terminalText(record, true).toLowerCase().includes(term));
    }).slice(-300);
  }, [snapshot, query, hideMeasurements, formatSample]);
  const live = connection === 'live' && device.online;
  const status = { connecting: 'Bağlanıyor', reconnecting: 'Yeniden bağlanıyor', offline: 'Bağlantı kesildi',
    live: !device.online ? 'Bağlantı yok' : paused ? 'Duraklatıldı' : 'Canlı' }[connection];
  useLayoutEffect(() => {
    const output = terminalRef.current;
    if (following && output) output.scrollTop = output.scrollHeight;
  }, [visible, following]);
  const download = () => {
    const body = [`# VirtualDevice serial export`, `# Device: ${device.name} (${device.id})`, `# Source: ${device.simulated ? 'SIMULATED' : 'REAL DEVICE'}`, `# Stream: ${stream.streamId ?? 'not started'}`, `# Gap detected: ${stream.gap}`, '', ...stream.records.map(r => `${r.timestamp} [${r.direction.toUpperCase()}] #${r.seq} ${r.text}`)].join('\n');
    const url = URL.createObjectURL(new Blob([body], { type: 'text/plain;charset=utf-8' }));
    const anchor = document.createElement('a'); anchor.href = url; anchor.download = `virtualdevice-${device.id.replace(/[^a-zA-Z0-9-]/g, '-')}-${Date.now()}.log`; anchor.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const send = async (event: FormEvent) => {
    event.preventDefault();
    if (!controlled || busy || !validCommand(command)) return;
    const submitted = command;
    try { await onCommand(submitted, ending); setCommand('') } catch { /* Workspace displays the server error; preserve text for a deliberate retry. */ }
  };
  const inputRef = useRef<HTMLInputElement>(null);
  return <div className="terminal-pane">
    <div className="terminal-toolbar">
      <div className="terminal-toolbar-meta">
        <div className="terminal-toolbar-title"><Icon name="terminal" size={17}/><h3>Seri terminal</h3></div>
        <span className={'terminal-live ' + (!live || paused ? 'paused' : '')}><span className="dot"/>{status}</span>
      </div>
      <button type="button" className="terminal-pause" onClick={() => {
        setPaused(paused ? null : stream.records);
        if (paused) setFollowing(true);
      }}><Icon name={paused ? 'play' : 'pause'} size={14}/>{paused ? 'Kayıtları sürdür' : 'Kayıtları duraklat'}</button>
    </div>
    <div className="terminal-filters">
      <label className="terminal-search"><Icon name="search" size={15}/>
        <input type="search" aria-label="Çıktıda ara" placeholder="Çıktıda ara" value={query}
          onChange={event => { setQuery(event.target.value); setFollowing(true) }}/></label>
      <label className="terminal-filter-measurements"><input type="checkbox" checked={hideMeasurements}
        onChange={event => { setHideMeasurements(event.target.checked); setFollowing(true) }}/>Ölçüm satırlarını gizle</label>
      <div className="terminal-follow-slot">
        {!following && !paused && <button className="terminal-jump" type="button" aria-label="Son satıra git" title="Son satıra git" onClick={() => {
          terminalRef.current?.focus({ preventScroll: true });
          setFollowing(true);
        }}><Icon name="arrow" size={14}/><span>Son satıra git</span></button>}
      </div>
    </div>
    {paused && <div className="terminal-frozen" role="status">Yeni kayıtlar, görüntüyü sürdürdüğünde görünür.</div>}
    {stream.gap && <div className="stream-gap" role="status"><Icon name="info" size={14}/>{stream.resets ? 'Kartın veri akışı yeniden başladı.' : 'Bazı seri kayıtlar alınamadı.'} Saklanan kayıtlar gösteriliyor.</div>}
    <div className="terminal-output" ref={terminalRef} data-wrap={!showRaw} onScroll={event => {
      const output = event.currentTarget;
      setFollowing(output.scrollHeight - output.scrollTop - output.clientHeight <= 3);
    }} tabIndex={0} aria-label="Seri çıktı kayıtları" role="log" aria-live="off">
      {visible.length === 0 ? <div className="terminal-empty"><span className="terminal-cursor">▍</span><span>{snapshot.length ? 'Eşleşen satır yok.' : paused ? 'Duraklatılan görüntüde kayıt yok.' : connection !== 'live' ? 'Bağlantının kurulması bekleniyor…' : device.online ? 'Karttan ilk mesaj bekleniyor…' : 'Kart çevrimdışı. Bağlantı bekleniyor…'}</span></div>
        : visible.map(record => <div className={'terminal-line ' + record.direction} key={record.stream_id + ':' + record.seq}>
          <time className="log-time" dateTime={record.timestamp}>{time(record.timestamp)}</time>
          <span className="log-direction">{lineSources[record.direction]}</span>
          <span className="log-text">{terminalText(record, formatSample)}</span>
        </div>)}
    </div>
    <form className="command-bar" onSubmit={event => void send(event)}>
      <span className="prompt" aria-hidden="true">›</span>
      <input ref={inputRef} aria-label="Komut" placeholder={controlled ? 'Komut yaz…' : 'Komut kilitli'} value={command} onChange={event => setCommand(event.target.value)} disabled={!controlled || busy} maxLength={4096}/>
      <button type="submit" className="send-button" disabled={!controlled || busy || !validCommand(command)} aria-label="Komutu gönder">{busy ? 'İşleniyor…' : <><span>Gönder</span><Icon name="arrow" size={15}/></>}</button>
    </form>
    {controlled && device.simulated && <div className="command-examples"><span>Örnek komutlar</span>{['help', 'ping', 'status'].map(example => <button type="button" disabled={busy} key={example} aria-label={example + ' komutunu yaz'} onClick={() => { setCommand(example); inputRef.current?.focus() }}><code>{example}</code></button>)}</div>}
    <details className="work-disclosure terminal-settings"><summary><Icon name="terminal" size={15}/>Terminal ayarları<Icon name="chevron" size={14}/></summary>
      <div className="terminal-options">
        <label>Satır sonu<select value={ending} onChange={event => setEnding(event.target.value)} disabled={!controlled || busy}><option value="lf">LF</option><option value="crlf">CRLF</option><option value="none">Yok</option></select></label>
        {device.simulated && <label className="raw-data-toggle"><input type="checkbox" checked={showRaw} onChange={event => setShowRaw(event.target.checked)}/>Ham veriyi göster</label>}
        <div className="terminal-tools">
          <button onClick={() => { onClear(); setPaused(null); setFollowing(true) }}><Icon name="clear" size={15}/>Ekranı temizle</button>
          <button onClick={download} disabled={stream.records.length === 0}><Icon name="download" size={15}/>Kayıtları indir</button>
        </div>
        <p>{stream.records.length} kayıt tutuluyor. Seçime uyan son 300 satıra kadar gösterilir. İndirilen dosya tutulan tüm kayıtları içerir.</p>
        <p>Son sıra numarası {stream.lastSeq}. Bu akışta {stream.recoveredRecords} kayıt geri alındı, {stream.gapCount} sıra boşluğu görüldü. Ekran açıldığından beri {stream.resets} akış sıfırlaması oldu.</p>
      </div>
    </details>
  </div>;
}

const phaseLabels: Record<NonNullable<FirmwareJob['phase']>, string> = {
  preparing: 'Hazırlanıyor', backing_up: 'Önceki yazılım yedekleniyor', writing: 'Yazılım yazılıyor',
  verifying: 'Yazılan baytlar doğrulanıyor', rolling_back: 'Önceki yazılım geri yükleniyor', completed: 'Tamamlandı', recovery_required: 'Kurtarma gerekiyor',
};
const jobLabels: Record<FirmwareJob['status'], string> = {
  queued: 'Sırada', running: 'Sürüyor', succeeded: 'Başarılı', failed: 'Başarısız', unknown: 'Sonuç belirsiz',
};
const rollbackLabels: Record<NonNullable<FirmwareJob['rollback_status']>, string> = {
  none: 'Geri yükleme istenmedi.', ready: 'Geri yükleme için yedek hazır.', running: 'Yedek geri yükleniyor.',
  succeeded: 'Önceki yazılım geri yüklendi. İstenen güncelleme başarısız oldu.', failed: 'Geri yükleme başarısız. Kurtarma gerekiyor.', unavailable: 'Geri yükleme kullanılamıyor.',
};
function FirmwareJobDetails({ job }: { job: FirmwareJob }) {
  const integrity = job.integrity === 'verified' ? 'Doğrulandı' : job.integrity === 'failed' ? 'Başarısız' : job.integrity === 'pending' ? 'Bekliyor' : 'Bildirilmedi';
  return <div className="firmware-evidence">
    <span>Aşama · {job.phase ? phaseLabels[job.phase] : 'Bildirilmedi'}</span>
    <span>{job.simulated && job.integrity ? 'Simülatör bayt doğrulaması' : 'Bellek bayt doğrulaması'} · {integrity}</span>
    <span>{job.rollback_status ? rollbackLabels[job.rollback_status] : 'Geri yükleme durumu bildirilmedi.'}</span>
    {job.backup_sha256 && <code className="backup-digest">Yedek SHA-256 {job.backup_sha256}</code>}
  </div>;
}

const binaryUpload = { suffix: '.bin', minBytes: 1, maxBytes: 4 * 1024 * 1024, sizeLabel: '4 MiB' };
const hardwareUploads = new Map([
  ['STM32 NUCLEO-F446RE', { suffix: '.nucleo-f446re.bin', minBytes: 64, maxBytes: 512 * 1024, sizeLabel: '512 KiB' }],
  ['Arduino Uno R3', { suffix: '.hex', minBytes: 1, maxBytes: 128 * 1024, sizeLabel: '128 KiB' }],
  ['Arduino Micro', { suffix: '.micro.ino.hex', minBytes: 1, maxBytes: 128 * 1024, sizeLabel: '128 KiB' }],
  ['Arduino Uno R4 Minima', { suffix: '.uno-r4-minima.bin', minBytes: 64, maxBytes: 240 * 1024, sizeLabel: '240 KiB' }],
]);

function Firmware({ device, lab, controlled, operator, busy, run }: { device: Device; lab: Lab; controlled: boolean; operator: boolean; busy: boolean; run: (action: () => Promise<void>, message?: string) => Promise<void> }) {
  const [file, setFile] = useState<File | null>(null);
  const [confirmedJobVersion, setConfirmedJobVersion] = useState<string | null>(null);
  const [fileError, setFileError] = useState('');
  const [uploadAccepted, setUploadAccepted] = useState(false);
  const [historyLimit, setHistoryLimit] = useState(5);
  const isNucleo = !device.simulated && device.board === 'STM32 NUCLEO-F446RE';
  const isUno = !device.simulated && device.board === 'Arduino Uno R3';
  const isMicro = !device.simulated && device.board === 'Arduino Micro';
  const isMinima = !device.simulated && device.board === 'Arduino Uno R4 Minima';
  const { suffix, minBytes, maxBytes, sizeLabel } = device.simulated ? binaryUpload : hardwareUploads.get(device.board) ?? binaryUpload;
  const jobs = lab.jobs[device.id] ?? [];
  const active = jobs.find(j => j.device_id === device.id && ['queued', 'running', 'unknown'].includes(j.status));
  const recoveryVersion = active ? JSON.stringify([device.id, device.board, active.id, active.updated_at, active.rollback_status, active.backup_sha256]) : null;
  const hasBackup = Boolean(active?.backup_sha256);
  const canRestore = Boolean(active && device.status === 'recovering' && /^[a-f0-9]{64}$/.test(active.backup_sha256 ?? '')
    && (active.rollback_status === 'ready' || active.rollback_status === 'failed'));
  const recoveryAllowed = active && canResolveFirmware({ role: operator ? 'operator' : 'viewer' }, device, lab.agents, active.status, lab.connection)
    && (canRestore || !hasBackup);
  const recover = async () => {
    if (!active || !recoveryAllowed || confirmedJobVersion !== recoveryVersion) return;
    setConfirmedJobVersion(null);
    const confirmation = { confirm_hardware_idle: true, ...(isMinima && canRestore && { confirm_minima_reset: true }),
      ...(isMicro && canRestore && { confirm_micro_same_board: true }) };
    const result = await lab.request<FirmwareJob>(`${devicePath(device.id)}/firmware/${encodeURIComponent(active.id)}/${canRestore ? 'rollback' : 'resolve'}`, { method: 'POST', body: JSON.stringify(confirmation) });
    lab.upsertJob(result);
    await lab.refresh();
  };
  const choose = (next: File | null) => {
    setFileError('');
    if (next && (isUno || isMicro) && /with[_-]bootloader/i.test(next.name)) {
      setFile(null);
      setFileError('Yalnızca uygulamayı içeren .hex dosyasını seç.');
      return;
    }
    if (next && isUno && next.name.toLowerCase().endsWith('.micro.ino.hex')) {
      setFile(null);
      setFileError('Bu dosya Arduino Micro için etiketlenmiş. Uno için derlenen uygulamayı seç.');
      return;
    }
    if (next && (!next.name.toLowerCase().endsWith(suffix) || next.size < minBytes || next.size > maxBytes)) {
      setFile(null);
      setFileError(`Uzantısı ${suffix}, boyutu ${minBytes} bayt ile ${sizeLabel} arasında olan bir dosya seç.`);
      return;
    }
    setFile(next);
  };
  const upload = async () => {
    if (!file || !controlled) return;
    setUploadAccepted(false);
    const form = new FormData(); form.append('file', file); form.append('epoch', String(lab.epochs[device.id]));
    const job = await lab.request<FirmwareJob>(`${devicePath(device.id)}/firmware`, { method: 'POST', body: form });
    lab.upsertJob(job); setFile(null); setUploadAccepted(true);
  };
  return <div className="firmware-pane">
    <div className="pane-header"><div><h3>Kart yazılımı</h3><p>{device.flash_supported ? 'Bu kart için derlenmiş uygulama dosyasını yükle.' : 'Bu bağlantı yalnızca seri iletişimi destekliyor.'}</p></div></div>
    {uploadAccepted && <div className="notice compact-notice upload-receipt" role="status"><Icon name="info" size={18}/><span>Dosya kabul edildi. Yükleme sonucu aşağıda görünecek.</span></div>}
    {device.flash_supported && <>
      <div className="work-file-guide">
        {device.simulated ? <p>Simülatörde <code>VD-SIM</code> biçiminde bir demo <code>.bin</code> dosyası kullan.</p>
          : isUno ? <p>Arduino Uno için derlenmiş uygulama dosyasını seç (ör. <code>sketch.ino.hex</code>).</p>
          : isMicro ? <p>Arduino IDE’de kart olarak <strong>Arduino Micro</strong> seçip derle. Dışa aktarılan uygulama dosyasının adını <code>.micro.ino.hex</code> ile bitir.</p>
          : isMinima ? <p>Arduino UNO R4 Minima için derlenen dosyanın adını <code>.uno-r4-minima.bin</code> ile bitecek şekilde değiştir.</p>
          : isNucleo ? <p>NUCLEO-F446RE için derlenmiş uygulama dosyasının adı <code>.nucleo-f446re.bin</code> ile bitmelidir.</p>
          : device.board === 'ESP32' ? <p>Karttaki bölüm tablosuna uygun uygulama <code>.bin</code> dosyasını seç. Birleştirilmiş imajlar başka bellek bölgeleri de içerir.</p>
          : <p>{device.board} için derlenmiş uygulama dosyasını seç.</p>}
        <details className="work-disclosure upload-details"><summary>Dosya ve doğrulama ayrıntıları<Icon name="chevron" size={14}/></summary>
          <div><p>Yükleme sınırı {sizeLabel}. Başlangıç adresi <code>{device.flash_offset != null ? '0x' + device.flash_offset.toString(16).toUpperCase().padStart(isNucleo ? 8 : 1, '0') : 'tanımlanmamış'}</code>.</p>
            {isUno && <p>Uygulama en çok 32.256 bayt olabilir. Belleğin son 512 baytı önyükleyiciye ayrılır.</p>}
            {isMicro && <p>Uygulama alanı 28.672 bayttır. Yükleme sırasında Micro’nun seri portu değişebilir. İşlem bitene kadar kartı aynı USB yuvasında bırak.</p>}
            {isNucleo && <p>Dahili belleği tek uygulamaya ayrılmış bir kart kullan. Dosyayı belirtilen başlangıç adresi için derle.</p>}
            {(device.simulated || isMinima || isUno || isMicro || isNucleo || device.board === 'ESP32') && <p>Yeni yazılım yazılmadan önce mevcut sürüm yedeklenir. Yazma veya doğrulama başarısız olursa bu yedekten geri yükleme denenir.</p>}
            <p>Yüklemeden sonra yazılan baytlar geri okunup karşılaştırılır. Yazılımın açılış testi ayrıca yapılmalıdır.</p>
          </div>
        </details>
      </div>
      <label className={'upload-zone ' + (!controlled || busy || active ? 'disabled' : '')} onDragOver={event => event.preventDefault()} onDrop={event => { event.preventDefault(); if (controlled && !busy && !active) choose(event.dataTransfer.files[0] ?? null) }}>
        <input type="file" accept={isUno || isMicro ? '.hex' : '.bin'} aria-label="Yazılım dosyası" disabled={!controlled || busy || Boolean(active)} onChange={event => choose(event.target.files?.[0] ?? null)}/>
        <span className="upload-icon"><Icon name="upload" size={22}/></span><strong>{file ? file.name : 'Yazılım dosyasını seç'}</strong>
        <span>{file ? (file.size / 1024).toFixed(1) + ' KiB · Yüklemeye hazır' : suffix + ' dosyasını buraya sürükleyebilirsin.'}</span>
      </label>
      {fileError && <p className="inline-error" role="alert">{fileError}</p>}
      <div className="upload-bottom"><span className="small muted"><Icon name={controlled ? 'check' : 'lock'} size={14}/>{controlled ? 'Dosya yüklenirken SHA-256 özeti denetlenir.' : operator ? active ? 'Önce devam eden işlem tamamlanmalı.' : 'Yükleme için kartın kontrolünü al.' : 'Yazılım yüklemek için kartta kontrol yetkisi gerekir.'}</span><button className="button primary" disabled={!file || !controlled || busy || Boolean(active)} onClick={() => void run(upload)}><Icon name="upload" size={16}/>{busy ? 'İşleniyor…' : 'Karta yükle'}</button></div>
    </>}
    {active && <div className={'job-progress ' + (active.status === 'unknown' ? 'uncertain' : '')} role="status">
      <div><strong>{active.phase ? phaseLabels[active.phase] : active.status === 'unknown' ? 'İşlemin sonucu belirsiz' : active.status === 'queued' ? 'Bağlantı yazılımı bekleniyor' : 'Yazılım yükleniyor'}</strong><span>%{Math.round(active.progress)}</span></div>
      <progress value={active.progress} max={100} aria-label="İşlem ilerlemesi"/>
      <p>Sunucuyla bağlantı kesilirse karttaki işlem sürer.</p>
      <details className="work-disclosure job-evidence"><summary>İşlem mesajı<Icon name="chevron" size={14}/></summary><p>{active.message}</p></details>
      {recoveryAllowed && <div className="recovery-form">
        <p>{canRestore ? 'Yedeği geri yüklemeden' : 'Kilidi kaldırmadan'} önce karta bağlı bilgisayarda tüm programlama işlemlerinin durduğunu ve kartın boşta olduğunu doğrula.</p>
        {isMinima && canRestore && <p>Kesilen USB aktarımını sıfırlamak için Minima üzerindeki RESET düğmesine art arda iki kez bas. Kartın yeniden bağlanmasını bekle.</p>}
        {isMicro && canRestore && <p>Yedeği aldığın Micro’yu aynı bilgisayarda aynı fiziksel USB yuvasına bağla. Normal seri port açılmıyorsa kartın yanındaki kişi RESET’e bassın ve Caterina yükleme portu görünürken geri yüklemeyi başlat.</p>}
        {canRestore && <p>Yedek, önceki yazılımın baytlarını içerir. Açılış testi ayrıca yapılmalıdır.</p>}
        <label className="checkbox-label"><input type="checkbox" disabled={busy} checked={confirmedJobVersion === recoveryVersion} onChange={e => setConfirmedJobVersion(e.target.checked ? recoveryVersion : null)}/>{isMinima && canRestore ? 'İşlemlerin durduğunu doğruladım ve bu Minima üzerindeki RESET düğmesine iki kez bastım.' : isMicro && canRestore ? 'İşlemlerin durduğunu ve aynı Micro kartının aynı USB yuvasında olduğunu doğruladım.' : 'Programlama işlemlerinin durduğunu ve kartın boşta olduğunu doğruladım.'}</label>
        <button className="button secondary" disabled={confirmedJobVersion !== recoveryVersion || busy} onClick={() => void run(recover)}>{canRestore ? 'Yedeği geri yükle' : 'Kurtarma kilidini kaldır'}</button>
      </div>}
    </div>}
    <div className="history-heading"><h4>Yükleme geçmişi</h4><span>{jobs.length} işlem</span></div>
    {jobs.length ? <div className="firmware-history">{jobs.slice(0, historyLimit).map(job => <div className="firmware-row" key={job.id}>
      <span className={'job-status-icon ' + job.status}><Icon name={job.status === 'succeeded' ? 'check' : job.status === 'failed' ? 'close' : 'clock'} size={17}/></span>
      <div className="firmware-row-main"><strong>{job.filename}</strong><span>{new Date(job.created_at).toLocaleString('tr-TR')} · {(job.size / 1024).toFixed(1)} KiB · {job.simulated ? 'Simülatör' : 'Fiziksel kart'}</span>
        <details className="work-disclosure job-evidence"><summary>İşlem ayrıntıları<Icon name="chevron" size={14}/></summary>
          <code title={job.sha256}>SHA-256 {job.sha256.slice(0, 16)}…</code><p>{job.message}</p><FirmwareJobDetails job={job}/>
        </details>
      </div><span className={'tag status-' + job.status}>{jobLabels[job.status]}</span>
    </div>)}</div> : <div className="history-empty">Bu karta henüz yazılım yüklenmedi.</div>}
    {jobs.length > 5 && <div className="history-pagination"><span>{jobs.length} işlemin {Math.min(historyLimit, jobs.length)} tanesi gösteriliyor</span><div>
      {historyLimit > 5 && <button className="text-button" onClick={() => setHistoryLimit(5)}>Daha az göster</button>}
      {historyLimit < jobs.length && <button className="button secondary" onClick={() => setHistoryLimit(current => current + 5)}>Önceki işlemler<Icon name="chevron" size={14}/></button>}
    </div></div>}
  </div>;
}

const tabLabels = { terminal: 'Terminal', telemetry: 'Ölçümler', firmware: 'Yazılım', experiment: 'Deney' } as const;
const tabIcons = { terminal: 'terminal', telemetry: 'chart', firmware: 'upload', experiment: 'notebook' } as const;
const tabs = ['terminal', 'telemetry', 'firmware', 'experiment'] as const;

export default function Workspace({ device, user, lab }: { device: Device; user: User; lab: Lab }) {
  const [tab, setTab] = useState<typeof tabs[number]>('terminal');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [now, setNow] = useState(Date.now());
  useEffect(() => { const tick = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(tick) }, []);
  const stream = lab.streams[device.id] ?? emptyStream();
  const role = effectiveDeviceRole(user, device);
  const operator = role === 'operator';
  const activeJob = (lab.jobs[device.id] ?? []).find(job => job.device_id === device.id && ['queued', 'running', 'unknown'].includes(job.status));
  const controlled = !activeJob && ownsControl(user, device, lab.epochs[device.id], now) && lab.connection === 'live';
  const ownLease = operator && lab.epochs[device.id] !== undefined && lab.epochs[device.id] === device.controller?.epoch;
  const seconds = device.controller ? Math.max(0, Math.ceil((Date.parse(device.controller.expires_at) - now) / 1000)) : 0;
  const canAcquire = !activeJob && operator && device.online && lab.connection === 'live' && !['flashing', 'recovering'].includes(device.status) && (!device.controller || device.controller.user_id === user.id || seconds === 0);
  const run = async (action: () => Promise<void>, success?: string) => {
    setBusy(true); setMessage(''); lab.setError('');
    try { await action(); if (success) setMessage(success) }
    catch (e) { lab.setError(e instanceof Error ? e.message : 'İşlem tamamlanamadı. Yeniden dene.'); throw e }
    finally { setBusy(false) }
  };
  // Event handlers own errors; API operations are never automatically retried.
  const perform = (action: () => Promise<void>, success?: string) => run(action, success).catch(() => undefined);
  const command = async (text: string, ending: string) => {
    await run(async () => {
      const result = await lab.request<{ ok: boolean; message: string; command_id: string }>(`${devicePath(device.id)}/commands`, { method: 'POST', body: JSON.stringify({ epoch: lab.epochs[device.id], text, line_ending: ending }) });
      if (!result.ok) throw new Error(result.message);
      setMessage(result.message === 'Serial write completed' ? 'Komut karta gönderildi.' : 'Kart bağlantısından onay geldi. ' + result.message);
    });
  };
  const navigateTabs = (event: KeyboardEvent<HTMLButtonElement>) => {
    const current = tabs.indexOf(tab);
    const index = event.key === 'ArrowRight' ? (current + 1) % tabs.length
      : event.key === 'ArrowLeft' ? (current + tabs.length - 1) % tabs.length
        : event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : null;
    if (index === null) return;
    event.preventDefault(); setTab(tabs[index]);
    document.getElementById(`tab-${tabs[index]}`)?.focus();
  };
  const access = () => {
    if (controlled) return ['Kontrol sizde', device.flash_supported ? 'Komut gönderebilir ve yazılım yükleyebilirsin.' : 'Karta komut gönderebilirsin.'];
    if (!operator) return ['İzleyici erişimi', 'Karttan gelen mesajları ve ölçümleri izleyebilirsin.'];
    if (activeJob?.phase === 'rolling_back') return ['Yedek geri yükleniyor', 'İşlemin sonucunu Yazılım sekmesinden izleyebilirsin.'];
    if (activeJob?.status === 'unknown' || device.status === 'recovering')
      return ['Kurtarma gerekiyor', 'Kontrolü alabilmek için Yazılım sekmesinde kurtarma işlemini tamamla.'];
    if (activeJob || device.status === 'flashing') return ['Yazılım yükleniyor', 'İşlemin sonucunu Yazılım sekmesinden izleyebilirsin.'];
    if (lab.connection !== 'live') return ['Sunucu bağlantısı bekleniyor', 'Bağlantı kurulduğunda kart kontrolü açılır.'];
    if (!device.online) return ['Kart bağlı değil', 'Kartı kontrol etmek için bağlantı yazılımını (Agent) yeniden bağla.'];
    if (device.controller && seconds > 0) return [device.controller.name + ' kontrol ediyor', 'Aynı anda bir kişi komut gönderebilir.'];
    return ['Kartı izliyorsunuz', 'Komut göndermek için kartın kontrolünü al.'];
  };
  const [title, hint] = access();
  return <section className="device-workspace workspace-card" aria-label="Seçili kart">
    <header className="board-heading">
      <span className="board-heading-icon"><Icon name={device.board === 'Generic Serial' ? 'terminal' : 'agents'} size={23}/></span>
      <div className="board-heading-main"><div className="board-heading-line"><h2>{device.name}</h2><span className={'status-badge status-' + device.status}><span className="dot"/>{statusLabel(device.status)}</span></div>
        <p>{device.simulated ? 'Simülatör' : 'Fiziksel kart'}<span aria-hidden="true"> · </span>{device.board}</p>
      </div>
      <div className="board-port"><span>Seri port</span><code>{device.port}</code></div>
    </header>
    <div className={'work-access ' + (controlled ? 'owned' : '')}>
      <Icon name={controlled ? 'unlock' : 'lock'} size={18}/>
      <div><strong>{title}</strong><p id="control-hint">{hint}</p></div>
      {operator && <button className={'button ' + (ownLease ? 'secondary' : 'primary')} aria-describedby="control-hint" disabled={busy || (ownLease ? Boolean(activeJob) || ['flashing', 'recovering'].includes(device.status) : !canAcquire)} onClick={() => void perform(() => ownLease ? lab.release(device.id) : lab.acquire(device.id), ownLease ? 'Kartın kontrolü bırakıldı.' : 'Kartın kontrolü alındı.')}>{ownLease ? 'Kontrolü bırak' : 'Kontrolü al'}<Icon name={ownLease ? 'unlock' : 'arrow'} size={15}/></button>}
    </div>
    <div className="workspace-tabs"><div role="tablist" aria-label="Kart araçları">{tabs.map(item => <button role="tab" aria-selected={tab === item} tabIndex={tab === item ? 0 : -1} onKeyDown={navigateTabs} id={'tab-' + item} aria-controls={'pane-' + item} key={item} className={tab === item ? 'active' : ''} onClick={() => setTab(item)}>
      <Icon name={tabIcons[item]} size={16}/>{tabLabels[item]}{item === 'firmware' && activeJob && <span className="dot"/>}
    </button>)}</div></div>
    {message && <div className="action-message" role="status"><Icon name="check" size={16}/>{message}<button aria-label="Mesajı kapat" onClick={() => setMessage('')}><Icon name="close" size={14}/></button></div>}
    <div role="tabpanel" tabIndex={0} id={'pane-' + tab} aria-labelledby={'tab-' + tab}>
      {tab === 'terminal' ? <Terminal stream={stream} device={device} connection={lab.connection} controlled={controlled} busy={busy} onCommand={command} onClear={() => lab.clearTerminal(device.id)}/>
        : tab === 'telemetry' ? <Telemetry stream={stream} device={device} connection={lab.connection}/>
        : tab === 'experiment' ? <ExperimentPanel key={device.id} device={device} user={{ ...user, role }} request={lab.request}/>
        : <Firmware key={JSON.stringify([device.board, device.simulated, device.flash_supported, device.flash_offset])} device={device} lab={lab} controlled={controlled} operator={operator} busy={busy} run={perform}/>}
    </div>
    <details className="work-disclosure board-details"><summary><Icon name="info" size={15}/>Kart ayrıntıları<Icon name="chevron" size={14}/></summary>
      <div className="board-details-body"><dl>
        <div><dt>Bağlantı noktası</dt><dd>{device.port}</dd></div><div><dt>Seri hız</dt><dd>{device.baudrate.toLocaleString('tr-TR')} baud</dd></div>
        <div><dt>Bağlantı yazılımı (Agent)</dt><dd>{device.agent_id}</dd></div>
        {device.controller && <div><dt>Kontrol süresi</dt><dd>{seconds} sn{controlled && ' · 10 saniyede bir yenilenir'}</dd></div>}
      </dl><button className="button secondary" disabled={!controlled || busy || !device.flash_supported} onClick={() => void perform(async () => {
        const result = await lab.request<{ ok: boolean; message: string }>(devicePath(device.id) + '/reset', { method: 'POST', body: JSON.stringify({ epoch: lab.epochs[device.id] }) });
        if (!result.ok) throw new Error(result.message);
        setMessage(result.message === 'Reset applied' ? 'Kart yeniden başlatıldı.' : 'Kart bağlantısından onay geldi. ' + result.message);
      })}><Icon name="reset" size={15}/>Kartı yeniden başlat</button></div>
    </details>
  </section>;
}
