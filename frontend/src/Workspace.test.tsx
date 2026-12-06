// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import Workspace, { type Lab } from './Workspace';
import { emptyStream, type Device, type FirmwareJob, type User } from './model';

const user: User = { id: 'operator', name: 'Operator', email: 'operator@example.test', role: 'operator' };
const device: Device = { id: 'agent:board', agent_id: 'agent', name: 'Board', port: 'COM3', board: 'ESP32', online: true, status: 'available', simulated: true, baudrate: 115200, flash_supported: true, flash_offset: 65536, controller: null, stream_id: 'stream', last_seq: 0, latest_telemetry: {}, last_seen: null };
const job: FirmwareJob = { id: 'flash-1', device_id: device.id, filename: 'demo.bin', size: 20, sha256: 'a'.repeat(64), status: 'unknown', progress: 20, message: 'Unknown outcome', created_at: '2026-10-11T00:00:00Z', updated_at: '2026-10-11T00:00:01Z', simulated: true };
function lab(overrides: Partial<Lab> = {}): Lab {
  return { eligibleDevices: [device], listedDevices: [device],
    archive: { archivedIds: new Set<string>(), archiveError: '', updateArchive: vi.fn() },
    devices: [device], agents: [{ id: 'agent', name: 'Agent', online: true, last_seen: null, device_count: 1, simulated: true }], events: [], jobs: {}, streams: {}, epochs: {}, selectedId: device.id, setSelectedId: vi.fn(), connection: 'live', error: '', setError: vi.fn(), loading: false, restricted: false, request: vi.fn(), refresh: vi.fn(), acquire: vi.fn(), release: vi.fn(), clearTerminal: vi.fn(), upsertJob: vi.fn(), ...overrides };
}
afterEach(cleanup);

describe('card measurements', () => {
  it('labels sensor units and device states while keeping every reported metric selectable', () => {
    const values = { temperature_c: 23.5, humidity_pct: 55, accel_z_g: 0.98, uptime_ms: 125000,
      led: 1, led5: 0, ...Object.fromEntries(Array.from({ length: 8 }, (_, i) => [`extra_${i}`, i])) };
    const board = { ...device, board: 'Arduino Micro', simulated: false, latest_telemetry: values };
    const stream = { ...emptyStream(), telemetry: [{ timestamp: new Date().toISOString(), seq: 1, values }] };
    render(<Workspace device={board} user={user} lab={lab({ streams: { [board.id]: stream } })}/>);
    fireEvent.click(screen.getByRole('tab', { name: 'Ölçümler' }));
    const panel = within(screen.getByRole('tabpanel', { name: 'Ölçümler' }));
    expect(panel.getByRole('button', { name: /^Sıcaklık 23,5 °C$/ }).getAttribute('aria-pressed')).toBe('true');
    expect(panel.getByRole('button', { name: /^Nem 55 %$/ })).toBeDefined();
    expect(panel.getByRole('button', { name: /^Çalışma süresi 2 dk 5 sn$/ })).toBeDefined();
    expect(panel.getByRole('button', { name: /^D13 LED Açık$/ })).toBeDefined();
    expect(panel.getByRole('button', { name: /^D5 LED Kapalı$/ })).toBeDefined();
    expect(panel.getByRole('button', { name: /^Extra 7 7$/ })).toBeDefined();
    const acceleration = panel.getByRole('button', { name: /^İvme Z 0,98 g$/ });
    fireEvent.click(acceleration);
    expect(acceleration.getAttribute('aria-pressed')).toBe('true');
    expect(panel.getByRole('img', { name: /^İvme Z grafiği.*0,98 g/ })).toBeDefined();
  });

  it('guides an online board without measurements and leaves unavailable metrics absent', () => {
    render(<Workspace device={{ ...device, simulated: false }} user={user} lab={lab()}/>);
    fireEvent.click(screen.getByRole('tab', { name: 'Ölçümler' }));
    const panel = within(screen.getByRole('tabpanel', { name: 'Ölçümler' }));
    expect(panel.getByText('Ölçüm bekleniyor')).toBeDefined();
    expect(panel.getByText(/Kart yazılımı seri porttan sayısal JSON gönderdiğinde/)).toBeDefined();
    expect(panel.queryByRole('button', { name: /Sıcaklık/ })).toBeNull();
  });
});

describe('workspace connection and recovery presentation', () => {
  it('keeps granted read access available while blocking the operator controls on this card', async () => {
    const board = { ...device, access: 'viewer' as const, status: 'in_use' as const, controller: { user_id: user.id, name: user.name, epoch: 3, expires_at: new Date(Date.now() + 30000).toISOString() } };
    const request = vi.fn().mockResolvedValue({ experiments: [] });
    render(<Workspace device={board} user={user} lab={lab({ epochs: { [board.id]: 3 }, request })}/>);
    expect(screen.getByText('İzleyici erişimi')).toBeDefined();
    expect(screen.queryByRole('button', { name: /Kontrolü (al|bırak)/ })).toBeNull();
    expect((screen.getByRole('textbox', { name: 'Komut' }) as HTMLInputElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('tab', { name: 'Deney' }));
    expect(await screen.findByText(/Bu kart için henüz deney kaydı yok/)).toBeDefined();
    expect(screen.queryByRole('button', { name: 'Deneyi başlat' })).toBeNull();
  });
  it('opens the selected board’s experiments from the keyboard without acquiring hardware control', async () => {
    const request = vi.fn().mockResolvedValue({ experiments: [] });
    const current = lab({ request });
    render(<Workspace device={device} user={user} lab={current}/>);
    const terminal = screen.getByRole('tab', { name: 'Terminal' });
    fireEvent.keyDown(terminal, { key: 'End' });
    const experiments = screen.getByRole('tabpanel', { name: 'Deney' });
    expect(await within(experiments).findByRole('button', { name: 'Deneyi başlat' })).toBeDefined();
    expect(current.acquire).not.toHaveBeenCalled();
  });
  it.each(['connecting', 'reconnecting', 'offline'] as const)('explains unavailable control while the browser is %s', connection => {
    render(<Workspace device={device} user={user} lab={lab({ connection })}/>);
    expect(screen.getByText('Sunucu bağlantısı bekleniyor', { exact: true })).toBeDefined();
    expect(screen.queryByText('Kartı izliyorsunuz')).toBeNull();
    expect((screen.getByRole('button', { name: 'Kontrolü al' }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole('textbox', { name: 'Komut' }) as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByRole('button', { name: 'Komutu gönder' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByText('Kart ayrıntıları'));
    expect((screen.getByRole('button', { name: 'Kartı yeniden başlat' }) as HTMLButtonElement).disabled).toBe(true);
  });
  it('explains unavailable control for an offline device on a live browser connection', () => {
    render(<Workspace device={{ ...device, online: false, status: 'offline' }} user={user} lab={lab()}/>);
    expect(screen.getByText('Kart bağlı değil', { exact: true })).toBeDefined();
    expect(screen.queryByText('Kartı izliyorsunuz')).toBeNull();
    expect((screen.getByRole('button', { name: 'Kontrolü al' }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole('textbox', { name: 'Komut' }) as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByRole('button', { name: 'Komutu gönder' }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByText('Kart ayrıntıları'));
    expect((screen.getByRole('button', { name: 'Kartı yeniden başlat' }) as HTMLButtonElement).disabled).toBe(true);
  });
  it.each([
    ['recovery job', 'available', { ...job }, 'Kurtarma gerekiyor'],
    ['queued programming job', 'available', { ...job, status: 'queued' }, 'Yazılım yükleniyor'],
    ['restoration job', 'available', { ...job, status: 'running', phase: 'rolling_back' }, 'Yedek geri yükleniyor'],
    ['recovering device', 'recovering', null, 'Kurtarma gerekiyor'],
    ['flashing device', 'flashing', null, 'Yazılım yükleniyor'],
  ] as const)('prioritizes the %s over unavailable connection and device messages', (_label, status, activeJob, title) => {
    render(<Workspace device={{ ...device, online: false, status }} user={user} lab={lab({ connection: 'reconnecting', jobs: activeJob ? { [device.id]: [activeJob] } : {} })}/>);
    expect(screen.getByText(title, { exact: true })).toBeDefined();
    expect(screen.queryByText('Sunucu bağlantısı bekleniyor', { exact: true })).toBeNull();
    expect(screen.queryByText('Kart bağlı değil', { exact: true })).toBeNull();
    expect((screen.getByRole('button', { name: 'Kontrolü al' }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole('textbox', { name: 'Komut' }) as HTMLInputElement).disabled).toBe(true);
    fireEvent.click(screen.getByText('Kart ayrıntıları'));
    expect((screen.getByRole('button', { name: 'Kartı yeniden başlat' }) as HTMLButtonElement).disabled).toBe(true);
  });
  it('never labels cached device output live while the browser is reconnecting', () => {
    render(<Workspace device={device} user={user} lab={lab({ connection: 'reconnecting' })}/>);
    expect(screen.queryByText('Canlı')).toBeNull();
    expect(screen.getByText('Yeniden bağlanıyor')).toBeDefined();
    expect((screen.getByRole('button', { name: 'Komutu gönder' }) as HTMLButtonElement).disabled).toBe(true);
  });
  it('requires a new hardware-idle attestation for a different unknown firmware job', () => {
    const current = lab({ jobs: { [device.id]: [job] } });
    const view = render(<Workspace device={device} user={user} lab={current}/>);
    fireEvent.click(screen.getByRole('tab', { name: 'Yazılım' }));
    fireEvent.click(screen.getByRole('checkbox'));
    expect((screen.getByRole('button', { name: 'Kurtarma kilidini kaldır' }) as HTMLButtonElement).disabled).toBe(false);
    view.rerender(<Workspace device={device} user={user} lab={{ ...current, jobs: { [device.id]: [{ ...job, id: 'flash-2' }] } }}/>);
    expect((screen.getByRole('button', { name: 'Kurtarma kilidini kaldır' }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(false);
  });
  it('shows measured recovery counts with distinct stream and console-lifetime semantics', () => {
    render(<Workspace device={device} user={user} lab={lab({ streams: { [device.id]: { ...emptyStream(), recoveredRecords: 8, gapCount: 2, resets: 1 } } })}/>);
    fireEvent.click(screen.getByText('Terminal ayarları'));
    expect(screen.getByText(/8 kayıt geri alındı/)).toBeDefined();
    expect(screen.getByText(/2 sıra boşluğu/)).toBeDefined();
    expect(screen.getByText(/1 akış sıfırlaması/)).toBeDefined();
  });
});

describe('serial command submission', () => {
  const controlled: Device = { ...device, status: 'in_use', controller: { user_id: user.id, name: user.name, epoch: 7, expires_at: new Date(Date.now() + 60000).toISOString() } };
  it.each(['none', 'lf', 'crlf'])('sends the selected %s ending and preserves the exact serial text', async ending => {
    const request = vi.fn().mockResolvedValue({ ok: true, message: 'Written', command_id: 'command-1' });
    render(<Workspace device={controlled} user={user} lab={lab({ request, epochs: { [device.id]: 7 } })}/>);
    fireEvent.change(screen.getByRole('textbox', { name: 'Komut' }), { target: { value: '  ping  ' } });
    fireEvent.click(screen.getByText('Terminal ayarları'));
    fireEvent.change(screen.getByRole('combobox', { name: 'Satır sonu' }), { target: { value: ending } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Komutu gönder' })) });
    expect(JSON.parse(request.mock.calls[0][1].body)).toEqual({ epoch: 7, text: '  ping  ', line_ending: ending });
    expect(screen.getByText('Kart bağlantısından onay geldi. Written')).toBeDefined();
    expect((screen.getByRole('textbox', { name: 'Komut' }) as HTMLInputElement).value).toBe('');
  });
  it('preserves uncertain command text for a deliberate decision without automatically resubmitting', async () => {
    const request = vi.fn().mockRejectedValue(new Error('Acknowledgement timed out; outcome uncertain'));
    const current = lab({ request, epochs: { [device.id]: 7 } });
    render(<Workspace device={controlled} user={user} lab={current}/>);
    fireEvent.change(screen.getByRole('textbox', { name: 'Komut' }), { target: { value: 'led on' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Komutu gönder' })) });
    expect(request).toHaveBeenCalledTimes(1);
    expect((screen.getByRole('textbox', { name: 'Komut' }) as HTMLInputElement).value).toBe('led on');
    expect(current.setError).toHaveBeenCalledWith('Acknowledgement timed out; outcome uncertain');
    expect(screen.queryByText(/Kart bağlantısından onay geldi/)).toBeNull();
  });
});

describe('firmware integrity and restoration', () => {
  const recoveryDevice: Device = { ...device, online: false, status: 'recovering' };
  const backedUp = { ...job, phase: 'recovery_required' as const, integrity: 'failed' as const, rollback_status: 'ready' as const, backup_sha256: 'b'.repeat(64) };
  function openFirmware(current: Lab, selected = recoveryDevice, currentUser = user) {
    const view = render(<Workspace device={selected} user={currentUser} lab={current}/>);
    fireEvent.click(screen.getByRole('tab', { name: 'Yazılım' }));
    return view;
  }
  it('selects application-only Intel HEX for an Uno and checks its upload size separately from decoded flash size', () => {
    const selected: Device = { ...device, simulated: false, board: 'Arduino Uno R3', flash_offset: 0,
      status: 'in_use', controller: { user_id: user.id, name: user.name, epoch: 7, expires_at: new Date(Date.now() + 60000).toISOString() } };
    openFirmware(lab({ epochs: { [selected.id]: 7 } }), selected);
    const field = screen.getByLabelText('Yazılım dosyası') as HTMLInputElement;
    const upload = screen.getByRole('button', { name: 'Karta yükle' }) as HTMLButtonElement;
    expect(field.accept).toBe('.hex');
    fireEvent.click(screen.getByText('Dosya ve doğrulama ayrıntıları'));
    expect(screen.getByText(/32\.256 bayt/)).toBeDefined();
    for (const file of [
      new File(['x'], 'app.bin'), new File(['x'], 'app.ino.with_bootloader.hex'),
      new File(['x'], 'APP.WITH-BOOTLOADER.HEX'), new File([''], 'empty.hex'),
      new File([new Uint8Array(128 * 1024 + 1)], 'large.hex'),
    ]) {
      fireEvent.change(field, { target: { files: [file] } });
      expect(screen.getByRole('alert')).toBeDefined();
      expect(upload.disabled).toBe(true);
    }
    fireEvent.change(field, { target: { files: [new File([new Uint8Array(90_000)], 'sample.ino.hex')] } });
    expect(screen.queryByRole('alert')).toBeNull();
    expect(upload.disabled).toBe(false);
  });
  it('accepts only Minima application binaries that fit the sketch area', () => {
    const selected: Device = { ...device, simulated: false, board: 'Arduino Uno R4 Minima', flash_offset: 0x4000,
      status: 'in_use', controller: { user_id: user.id, name: user.name, epoch: 7, expires_at: new Date(Date.now() + 60000).toISOString() } };
    openFirmware(lab({ epochs: { [selected.id]: 7 } }), selected);
    const field = screen.getByLabelText('Yazılım dosyası');
    const upload = screen.getByRole('button', { name: 'Karta yükle' }) as HTMLButtonElement;
    for (const [name, size] of [['r3.ino.hex', 100], ['wrong.bin', 100], ['large.uno-r4-minima.bin', 245761],
      ['tiny.uno-r4-minima.bin', 8]] as const) {
      fireEvent.change(field, { target: { files: [new File([new Uint8Array(size)], name)] } });
      expect(upload.disabled).toBe(true);
    }
    fireEvent.change(field, { target: { files: [new File([new Uint8Array(245760)], 'demo.uno-r4-minima.bin')] } });
    expect(upload.disabled).toBe(false);
  });
  it('accepts just the labelled Micro sketch and excludes it when an Uno R3 is selected', () => {
    const board: Device = { ...device, simulated: false, board: 'Arduino Micro', flash_offset: 0, status: 'in_use',
      controller: { user_id: user.id, name: user.name, epoch: 7, expires_at: new Date(Date.now() + 60000).toISOString() } };
    const current = lab({ epochs: { [board.id]: 7 } });
    const view = openFirmware(current, board);
    const pick = (name: string) => fireEvent.change(screen.getByLabelText('Yazılım dosyası'), { target: { files: [new File([':00000001FF'], name)] } });
    const upload = () => screen.getByRole('button', { name: 'Karta yükle' }) as HTMLButtonElement;
    pick('blink.ino.hex');
    expect(upload().disabled).toBe(true);
    pick('blink.with_bootloader.micro.ino.hex');
    expect(upload().disabled).toBe(true);
    pick('blink.micro.ino.hex');
    expect(upload().disabled).toBe(false);
    view.rerender(<Workspace device={{ ...board, board: 'Arduino Uno R3' }} user={user} lab={current}/>);
    pick('blink.micro.ino.hex');
    expect(upload().disabled).toBe(true);
  });
  it('checks the declared STM32 target and flash capacity before allowing an upload', () => {
    const selected: Device = {
      ...device, board: 'STM32 NUCLEO-F446RE', simulated: false, flash_offset: 0x08000000,
      status: 'in_use', controller: { user_id: user.id, name: user.name, epoch: 7, expires_at: new Date(Date.now() + 60000).toISOString() },
    };
    openFirmware(lab({ epochs: { [device.id]: 7 } }), selected);
    const field = screen.getByLabelText('Yazılım dosyası');
    const upload = screen.getByRole('button', { name: 'Karta yükle' }) as HTMLButtonElement;
    expect(screen.getByText(/512 KiB/)).toBeDefined();
    expect(screen.queryByText(/ESP32 profile/)).toBeNull();
    for (const file of [
      new File([new Uint8Array(100)], 'app.bin'),
      new File([new Uint8Array(63)], 'app.nucleo-f446re.bin'),
      new File([new Uint8Array(512 * 1024 + 1)], 'app.nucleo-f446re.bin'),
    ]) {
      fireEvent.change(field, { target: { files: [file] } });
      expect(screen.getByRole('alert')).toBeDefined();
      expect(upload.disabled).toBe(true);
    }
    fireEvent.change(field, { target: { files: [new File([new Uint8Array(100)], 'app.nucleo-f446re.bin')] } });
    expect(screen.queryByRole('alert')).toBeNull();
    expect(upload.disabled).toBe(false);
  });
  it('discards a selected image if the Agent changes the programming profile on the same port', () => {
    const selected: Device = {
      ...device, simulated: false, status: 'in_use',
      controller: { user_id: user.id, name: user.name, epoch: 7, expires_at: new Date(Date.now() + 60000).toISOString() },
    };
    const current = lab({ epochs: { [device.id]: 7 } });
    const view = openFirmware(current, selected);
    fireEvent.change(screen.getByLabelText('Yazılım dosyası'), { target: { files: [new File(['ESP32 image'], 'app.bin')] } });
    expect((screen.getByRole('button', { name: 'Karta yükle' }) as HTMLButtonElement).disabled).toBe(false);
    view.rerender(<Workspace device={{ ...selected, board: 'STM32 NUCLEO-F446RE', flash_offset: 0x08000000 }} user={user} lab={current}/>);
    expect((screen.getByRole('button', { name: 'Karta yükle' }) as HTMLButtonElement).disabled).toBe(true);
  });
  it('shows five recent firmware jobs and lets users expand and collapse older evidence without losing history', () => {
    const completedJobs: FirmwareJob[] = Array.from({ length: 7 }, (_, index) => ({
      ...job,
      id: `completed-${7 - index}`,
      filename: `firmware-${7 - index}.bin`,
      status: 'succeeded',
      phase: 'completed',
      integrity: 'verified',
      rollback_status: 'none',
      progress: 100,
      message: `Programming completed for build ${7 - index}`,
      created_at: `2026-10-11T00:00:0${7 - index}Z`,
      updated_at: `2026-10-11T00:01:0${7 - index}Z`,
      sha256: String(7 - index).repeat(64),
      backup_sha256: String(index + 1).repeat(64),
    }));
    const originalIds = completedJobs.map(item => item.id);
    openFirmware(lab({ jobs: { [device.id]: completedJobs } }), device);

    const expectRecentEvidence = () => {
      expect(screen.getByText('7 işlem', { exact: true })).toBeDefined();
      completedJobs.slice(0, 5).forEach(item => {
        expect(screen.getByText(item.filename, { exact: true })).toBeDefined();
      });
      expect(screen.getByText(`Yedek SHA-256 ${completedJobs[0].backup_sha256}`)).toBeDefined();
      expect(screen.getByTitle(completedJobs[0].sha256)).toBeDefined();
    };
    expectRecentEvidence();
    completedJobs.slice(5).forEach(item => {
      expect(screen.queryByText(item.filename, { exact: true })).toBeNull();
      expect(screen.queryByText(`Yedek SHA-256 ${item.backup_sha256}`)).toBeNull();
    });
    expect(screen.queryByRole('button', { name: 'Daha az göster' })).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Önceki işlemler' }));
    expectRecentEvidence();
    completedJobs.slice(5).forEach(item => {
      expect(screen.getByText(item.filename, { exact: true })).toBeDefined();
      expect(screen.getByText(`Yedek SHA-256 ${item.backup_sha256}`)).toBeDefined();
    });
    expect(screen.queryByRole('button', { name: 'Önceki işlemler' })).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Daha az göster' }));
    expectRecentEvidence();
    completedJobs.slice(5).forEach(item => {
      expect(screen.queryByText(item.filename, { exact: true })).toBeNull();
      expect(screen.queryByText(`Yedek SHA-256 ${item.backup_sha256}`)).toBeNull();
    });
    expect(screen.getByRole('button', { name: 'Önceki işlemler' })).toBeDefined();
    expect(completedJobs.map(item => item.id)).toEqual(originalIds);
  });
  it('shows stage, byte verification, backup digest and rollback outcome without claiming boot health', () => {
    const completed = { ...backedUp, status: 'failed' as const, phase: 'completed' as const, rollback_status: 'succeeded' as const };
    openFirmware(lab({ jobs: { [device.id]: [completed] } }));
    fireEvent.click(screen.getByText('İşlem ayrıntıları'));
    fireEvent.click(screen.getByText('Dosya ve doğrulama ayrıntıları'));
    expect(screen.getByText('Aşama · Tamamlandı')).toBeDefined();
    expect(screen.getByText('Simülatör bayt doğrulaması · Başarısız')).toBeDefined();
    expect(screen.getByText('Önceki yazılım geri yüklendi. İstenen güncelleme başarısız oldu.')).toBeDefined();
    expect(screen.getByText(`Yedek SHA-256 ${'b'.repeat(64)}`)).toBeDefined();
    expect(screen.getByText(/Yazılımın açılış testi ayrıca yapılmalıdır/)).toBeDefined();
    expect(screen.queryByRole('button', { name: 'Yedeği geri yükle' })).toBeNull();
  });
  it('keeps legacy successful jobs readable without inventing read-back verification', () => {
    openFirmware(lab({ jobs: { [device.id]: [{ ...job, status: 'succeeded' }] } }));
    expect(screen.getByText('Bellek bayt doğrulaması · Bildirilmedi')).toBeDefined();
    expect(screen.queryByText(/doğrulaması · Doğrulandı/)).toBeNull();
  });
  it('requires an attestation before posting the exact active recovery job and never calls ordinary resolve', async () => {
    const receipt = { ...backedUp, status: 'running' as const, phase: 'rolling_back' as const, rollback_status: 'running' as const };
    const request = vi.fn().mockResolvedValue(receipt);
    const current = lab({ request, jobs: { [device.id]: [backedUp] } });
    openFirmware(current);
    const button = screen.getByRole('button', { name: 'Yedeği geri yükle' }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(screen.queryByRole('button', { name: 'Kurtarma kilidini kaldır' })).toBeNull();
    fireEvent.click(screen.getByRole('checkbox'));
    await act(async () => { fireEvent.click(button) });
    expect(request).toHaveBeenCalledTimes(1);
    expect(request).toHaveBeenCalledWith('/devices/agent%3Aboard/firmware/flash-1/rollback', { method: 'POST', body: JSON.stringify({ confirm_hardware_idle: true }) });
    expect(current.upsertJob).toHaveBeenCalledWith(receipt);
    expect(screen.queryByText('Önceki yazılım geri yüklendi. İstenen güncelleme başarısız oldu.')).toBeNull();
    expect(screen.queryByText(/Kurtarma isteği onaylandı/)).toBeNull();
    expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(false);
  });
  it('asks for the physical Minima reset before restoring an interrupted DFU update', async () => {
    const request = vi.fn().mockResolvedValue(backedUp);
    openFirmware(lab({ request, jobs: { [device.id]: [backedUp] } }),
      { ...recoveryDevice, board: 'Arduino Uno R4 Minima', simulated: false });
    const button = screen.getByRole('button', { name: 'Yedeği geri yükle' }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    fireEvent.click(screen.getByRole('checkbox', { name: /RESET düğmesine iki kez bastım/i }));
    await act(async () => { fireEvent.click(button) });
    expect(request).toHaveBeenCalledWith('/devices/agent%3Aboard/firmware/flash-1/rollback', {
      method: 'POST', body: JSON.stringify({ confirm_hardware_idle: true, confirm_minima_reset: true }),
    });
  });
  it('requires the operator to confirm the original Micro is still in the same USB socket for recovery', async () => {
    const request = vi.fn().mockResolvedValue(backedUp);
    openFirmware(lab({ request, jobs: { [device.id]: [backedUp] } }), { ...recoveryDevice, board: 'Arduino Micro', simulated: false });
    const restore = screen.getByRole('button', { name: 'Yedeği geri yükle' }) as HTMLButtonElement;
    expect(restore.disabled).toBe(true);
    fireEvent.click(screen.getByRole('checkbox', { name: /aynı Micro kartının aynı USB yuvasında/i }));
    await act(async () => { fireEvent.click(restore) });
    expect(request).toHaveBeenCalledWith('/devices/agent%3Aboard/firmware/flash-1/rollback', { method: 'POST', body: JSON.stringify({ confirm_hardware_idle: true, confirm_micro_same_board: true }) });
  });
  it.each([
    ['viewer', { role: 'viewer' as const }, {}, recoveryDevice],
    ['disconnected browser', {}, { connection: 'reconnecting' as const }, recoveryDevice],
    ['offline Agent', {}, { agents: [] }, recoveryDevice],
    ['unlocked device', {}, {}, device],
  ])('does not offer restoration for a %s', (_label, userOverrides, labOverrides, selected) => {
    openFirmware(lab({ jobs: { [device.id]: [backedUp] }, ...labOverrides }), selected, { ...user, ...userOverrides });
    expect(screen.queryByRole('button', { name: 'Yedeği geri yükle' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Kurtarma kilidini kaldır' })).toBeNull();
  });
  it('requires a fresh attestation when the same job returns from a failed restore', () => {
    const current = lab({ jobs: { [device.id]: [backedUp] } });
    const view = openFirmware(current);
    fireEvent.click(screen.getByRole('checkbox'));
    const retry = { ...backedUp, rollback_status: 'failed' as const, updated_at: '2026-10-11T00:00:02Z' };
    view.rerender(<Workspace device={recoveryDevice} user={user} lab={{ ...current, jobs: { [device.id]: [retry] } }}/>);
    expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(false);
    expect((screen.getByRole('button', { name: 'Yedeği geri yükle' }) as HTMLButtonElement).disabled).toBe(true);
  });
  it('displays restoration in progress and disables firmware writes until an authoritative result', () => {
    const running = { ...backedUp, status: 'running' as const, phase: 'rolling_back' as const, rollback_status: 'running' as const };
    openFirmware(lab({ jobs: { [device.id]: [running] }, epochs: { [device.id]: 7 } }), { ...recoveryDevice, online: true, status: 'flashing' });
    expect(within(screen.getByRole('status')).getByText('Önceki yazılım geri yükleniyor')).toBeDefined();
    expect((screen.getByRole('button', { name: 'Karta yükle' }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByRole('button', { name: 'Yedeği geri yükle' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Kurtarma kilidini kaldır' })).toBeNull();
  });
  it('keeps restoration unavailable and never offers lock clearing while backup metadata is incomplete', () => {
    openFirmware(lab({ jobs: { [device.id]: [{ ...backedUp, rollback_status: 'running' }] } }));
    expect(screen.queryByRole('button', { name: 'Yedeği geri yükle' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Kurtarma kilidini kaldır' })).toBeNull();
  });
  it('locks commands, reset and lease release as soon as a restoration job arrives before its device broadcast', () => {
    const staleDevice: Device = { ...device, status: 'in_use', controller: { user_id: user.id, name: user.name, epoch: 7, expires_at: new Date(Date.now() + 60000).toISOString() } };
    const running = { ...backedUp, status: 'running' as const, phase: 'rolling_back' as const, rollback_status: 'running' as const };
    render(<Workspace device={staleDevice} user={user} lab={lab({ jobs: { [device.id]: [running] }, epochs: { [device.id]: 7 } })}/>);
    expect((screen.getByRole('textbox', { name: 'Komut' }) as HTMLInputElement).disabled).toBe(true);
    fireEvent.click(screen.getByText('Kart ayrıntıları'));
    expect((screen.getByRole('button', { name: 'Kartı yeniden başlat' }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole('button', { name: 'Kontrolü bırak' }) as HTMLButtonElement).disabled).toBe(true);
  });
  it('clears the attestation after a rejected request and never automatically repeats restoration', async () => {
    const request = vi.fn().mockRejectedValue(new Error('Agent receipt uncertain; recovery lock retained'));
    const current = lab({ request, jobs: { [device.id]: [backedUp] } });
    openFirmware(current);
    fireEvent.click(screen.getByRole('checkbox'));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Yedeği geri yükle' })) });
    expect(request).toHaveBeenCalledTimes(1);
    expect(current.upsertJob).not.toHaveBeenCalled();
    expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(false);
    expect((screen.getByRole('button', { name: 'Yedeği geri yükle' }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByText(/Önceki yazılım geri yüklendi/)).toBeNull();
  });
  it('explains quarantine recovery instead of asking to reconnect an already connected Agent', () => {
    openFirmware(lab({ jobs: { [device.id]: [backedUp] } }));
    expect(screen.getByText('Kontrolü alabilmek için Yazılım sekmesinde kurtarma işlemini tamamla.')).toBeDefined();
    expect(screen.queryByText('Kartı kontrol etmek için bağlantı yazılımını (Agent) yeniden bağla.')).toBeNull();
  });
  it.each(['unknown', 'failed'] as const)('keeps the upload receipt factual and neutral after a %s outcome', async status => {
    const selected: Device = { ...device, status: 'in_use', controller: { user_id: user.id, name: user.name, epoch: 7, expires_at: new Date(Date.now() + 60000).toISOString() } };
    const current = lab({ epochs: { [device.id]: 7 }, request: vi.fn().mockResolvedValue({ ...job, status: 'queued' }) });
    const view = openFirmware(current, selected);
    fireEvent.change(screen.getByLabelText('Yazılım dosyası'), { target: { files: [new File(['VD-SIM\n{}'], 'demo.bin')] } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Karta yükle' })) });
    view.rerender(<Workspace device={recoveryDevice} user={user} lab={{ ...current, jobs: { [device.id]: [{ ...backedUp, status }] } }}/>);
    const receipt = screen.getByText('Dosya kabul edildi. Yükleme sonucu aşağıda görünecek.');
    expect(receipt.closest('.notice')).not.toBeNull();
    expect(receipt.closest('.action-message')).toBeNull();
    expect(screen.queryByText('Dosya yüklendi. Programlama sonucu bekleniyor.')).toBeNull();
  });
});

describe('guided terminal', () => {
  const held: Device = { ...device, status: 'in_use', controller: { user_id: user.id, name: user.name, epoch: 7, expires_at: new Date(Date.now() + 60000).toISOString() } };
  it('keeps the reading position while output arrives and shows a disconnect even when the display is paused', () => {
    const rows = (n: number) => Array.from({ length: n }, (_, i) => ({ device_id: device.id, stream_id: 'a', seq: i + 1,
      timestamp: '2026-11-01T10:00:00Z', direction: 'rx' as const, text: 'line ' + (i + 1) }));
    const panel = (n: number, connection: Lab['connection'] = 'live') => <Workspace device={device} user={user}
      lab={lab({ connection, streams: { [device.id]: { ...emptyStream(), lastSeq: n, records: rows(n) } } })}/>;
    const view = render(panel(15));
    const log = screen.getByRole('log');
    Object.defineProperties(log, { scrollHeight: { value: 480 }, clientHeight: { value: 100 } });
    log.scrollTop = 60;
    fireEvent.scroll(log);
    view.rerender(panel(16));
    expect(log.scrollTop).toBe(60);
    fireEvent.click(screen.getByRole('button', { name: 'Son satıra git' }));
    expect(log.scrollTop).toBe(480);
    expect(document.activeElement).toBe(log);
    fireEvent.click(screen.getByRole('button', { name: 'Kayıtları duraklat' }));
    expect(screen.getByText('Duraklatıldı', { exact: true })).toBeDefined();
    view.rerender(panel(17, 'reconnecting'));
    expect(screen.getByText('Yeniden bağlanıyor', { exact: true })).toBeDefined();
    expect(within(log).queryByText('line 17')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Kayıtları sürdür' }));
    expect(within(log).getByText('line 17')).toBeDefined();
  });
  it('finds earlier commands and responses amid measurements without discarding records', () => {
    const base = { device_id: device.id, stream_id: 'a', timestamp: '2026-11-01T10:00:00Z' };
    const records = [
      { ...base, seq: 1, direction: 'tx' as const, text: 'ping' },
      { ...base, seq: 2, direction: 'rx' as const, text: 'pong' },
      { ...base, seq: 3, direction: 'system' as const, text: 'USB ready' },
      ...Array.from({ length: 301 }, (_, i) => ({ ...base, seq: i + 4, direction: 'rx' as const, text: '{"led5":1}', telemetry: { led5: 1 } })),
    ];
    const board = { ...device, simulated: false };
    const current = lab({ streams: { [board.id]: { ...emptyStream(), records, lastSeq: 304 } } });
    render(<Workspace device={board} user={user} lab={current}/>);
    const log = within(screen.getByRole('log'));
    expect(log.queryByText('pong')).toBeNull();
    const search = screen.getByRole('searchbox', { name: 'Çıktıda ara' });
    fireEvent.change(search, { target: { value: 'PONG' } });
    expect(log.getByText('Kart')).toBeDefined();
    expect(log.getByText('pong')).toBeDefined();
    fireEvent.change(search, { target: { value: '' } });
    fireEvent.click(screen.getByLabelText('Ölçüm satırlarını gizle'));
    expect(log.getByText('Komut')).toBeDefined();
    expect(log.getByText('Sistem')).toBeDefined();
    expect(log.queryByText('{"led5":1}')).toBeNull();
    fireEvent.change(search, { target: { value: 'missing' } });
    expect(log.getByText('Eşleşen satır yok.')).toBeDefined();
    expect(current.clearTerminal).not.toHaveBeenCalled();
    fireEvent.change(search, { target: { value: '' } });
    fireEvent.click(screen.getByLabelText('Ölçüm satırlarını gizle'));
    expect(log.getAllByText('{"led5":1}')).toHaveLength(300);
  });
  it('fills a simulator example without submitting it and never offers these commands on real hardware', () => {
    const current = lab({ epochs: { [device.id]: 7 } });
    const view = render(<Workspace device={held} user={user} lab={current}/>);
    const input = screen.getByRole('textbox', { name: 'Komut' }) as HTMLInputElement;
    fireEvent.click(screen.getByRole('button', { name: 'ping komutunu yaz' }));
    expect(input.value).toBe('ping');
    expect(document.activeElement).toBe(input);
    expect(current.request).not.toHaveBeenCalled();
    view.rerender(<Workspace device={{ ...held, simulated: false, board: 'Arduino Uno R4 Minima' }} user={user} lab={current}/>);
    expect(screen.queryByRole('button', { name: 'ping komutunu yaz' })).toBeNull();
  });
  it('lets a viewer inspect the original simulator sample under terminal settings', () => {
    const raw = '{"temperature":23.12,"humidity":48.9}';
    const stream = { ...emptyStream(), records: [{ device_id: device.id, stream_id: 'a', seq: 1, timestamp: '2026-11-01T10:00:00Z', direction: 'rx' as const, text: raw, telemetry: { temperature: 23.12, humidity: 48.9 } }] };
    render(<Workspace device={device} user={{ ...user, role: 'viewer' }} lab={lab({ streams: { [device.id]: stream } })}/>);
    const log = screen.getByRole('log');
    expect(log.textContent).toContain('Sıcaklık 23,12');
    expect(log.textContent).not.toContain(raw);
    const settings = screen.getByText('Terminal ayarları');
    expect(settings.closest('details')?.open).toBe(false);
    fireEvent.click(settings);
    fireEvent.click(screen.getByRole('checkbox', { name: 'Ham veriyi göster' }));
    expect(log.textContent).toContain(raw);
    expect(screen.getByText('İzleyici erişimi')).toBeDefined();
    expect((screen.getByRole('button', { name: 'Komutu gönder' }) as HTMLButtonElement).disabled).toBe(true);
  });
});
