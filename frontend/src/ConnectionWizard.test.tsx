// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import ConnectionWizard from './ConnectionWizard';
import type { Agent, Device, User } from './model';
import type { Lab } from './Workspace';

const user: User = { id: 'u1', name: 'Ece', email: 'ece@example.test', role: 'operator' };
const pc: Agent = { id: 'atolye', name: 'Atölye', online: true, simulated: false, last_seen: null, device_count: 1 };
const board: Device = { id: 'atolye:r4', agent_id: 'atolye', name: 'Minima', port: 'COM3', board: 'Arduino Uno R4 Minima', simulated: false, online: true, status: 'available', baudrate: 115200, flash_supported: true, flash_offset: 16384, controller: null, stream_id: 'a', last_seq: 0, latest_telemetry: {}, last_seen: null };
const held: Device = { ...board, status: 'in_use', controller: { user_id: user.id, name: user.name, epoch: 4, expires_at: '2090-01-01T00:00:00Z' } };
function laboratory(changes: Partial<Lab> & { restricted?: boolean } = {}) {
  return { agents: [pc], devices: [board], epochs: {}, jobs: {}, selectedId: board.id, connection: 'live' as const, loading: false, acquire: vi.fn(), release: vi.fn(), request: vi.fn(), ...changes };
}
function wizard(lab: ReturnType<typeof laboratory>, account = user) {
  return <ConnectionWizard lab={lab} user={account} onOpenDevice={vi.fn()} onOpenGuide={vi.fn()}/>;
}
afterEach(cleanup);

it('locates the reported port, requires deliberate control and sends only an explicitly requested probe', async () => {
  const lab = laboratory();
  const view = render(wizard(lab));
  expect(screen.getByText(/COM3 üzerinde/)).toBeDefined();
  expect(lab.acquire).not.toHaveBeenCalled();
  expect(lab.request).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Kontrolü al' }));
  expect(lab.acquire).toHaveBeenCalledWith(board.id);
  expect(lab.request).not.toHaveBeenCalled();
  const request = vi.fn().mockResolvedValue({ status: 'responded', message: 'Yeni pong yanıtı geldi.' });
  view.rerender(wizard({ ...lab, devices: [held], epochs: { [board.id]: 4 }, request }));
  fireEvent.click(screen.getByRole('button', { name: 'Ping gönder' }));
  await screen.findByText('Pong alındı');
  expect(request).toHaveBeenCalledWith('/devices/atolye%3Ar4/connection-test', { method: 'POST', body: '{"epoch":4}' });
  fireEvent.click(screen.getByRole('button', { name: 'Kontrolü bırak' }));
  expect(lab.release).toHaveBeenCalledWith(board.id);
});

it('distinguishes the simulated port and provides local USB diagnosis for a new computer', () => {
  const lab = laboratory({ agents: [{ ...pc, simulated: true }], devices: [{ ...board, simulated: true }] });
  render(wizard(lab, { ...user, role: 'viewer' }));
  expect(screen.getByText('Sanal kart')).toBeDefined();
  expect(screen.queryByRole('button', { name: 'Kontrolü al' })).toBeNull();
  fireEvent.change(screen.getByLabelText('Bağlantı bilgisayarı'), { target: { value: '' } });
  expect(screen.getByText(/-m virtualdevice.agent.diagnose/)).toBeDefined();
  expect(screen.queryByText('Sanal kart')).toBeNull();
  expect(lab.request).not.toHaveBeenCalled();
});

it('keeps the chosen board when it disappears and never treats a cached port as online', () => {
  const lab = laboratory();
  const view = render(wizard(lab));
  const other = { ...board, id: 'atolye:diger', name: 'Diğer', port: 'COM8' };
  view.rerender(wizard({ ...lab, devices: [other] }));
  expect((screen.getByLabelText('Test edilecek kart') as HTMLSelectElement).value).toBe(board.id);
  expect(screen.queryByRole('button', { name: 'Ping gönder' })).toBeNull();
  view.rerender(wizard({ ...lab, connection: 'reconnecting', devices: [held], epochs: { [board.id]: 4 } }));
  expect(screen.getByText(/canlı bağlantı kurulunca/i)).toBeDefined();
  expect(screen.queryByText('Port bildirildi')).toBeNull();
  expect(screen.queryByRole('button', { name: 'Ping gönder' })).toBeNull();
});

it('discards a late pong after the serial stream changes', async () => {
  let answer!: (value: unknown) => void;
  const request = vi.fn().mockImplementation(() => new Promise(resolve => { answer = resolve }));
  const lab = laboratory({ devices: [held], epochs: { [board.id]: 4 }, request });
  const view = render(wizard(lab));
  fireEvent.click(screen.getByRole('button', { name: 'Ping gönder' }));
  view.rerender(wizard({ ...lab, devices: [{ ...held, stream_id: 'new-stream' }] }));
  await act(async () => answer({ status: 'responded', message: 'old response' }));
  expect(screen.queryByText('Pong alındı')).toBeNull();
  expect(screen.queryByText('old response')).toBeNull();
  expect(request).toHaveBeenCalledTimes(1);
});

it('preserves the last response across a routine control renewal, but clears it on transfer', async () => {
  const request = vi.fn().mockResolvedValue({ status: 'responded', message: 'Pong geldi.' });
  const lab = laboratory({ devices: [held], epochs: { [board.id]: 4 }, request });
  const view = render(wizard(lab));
  fireEvent.click(screen.getByRole('button', { name: 'Ping gönder' }));
  await screen.findByText('Pong alındı');

  const renewed = { ...held, controller: { ...held.controller!, epoch: 5 } };
  view.rerender(wizard({ ...lab, devices: [renewed] }));
  expect(screen.getByText('Pong alındı')).toBeDefined();
  expect(screen.queryByRole('button', { name: 'Ping gönder' })).toBeNull();
  view.rerender(wizard({ ...lab, devices: [renewed], epochs: { [board.id]: 5 } }));
  expect(screen.getByText('Pong alındı')).toBeDefined();
  fireEvent.click(screen.getByRole('button', { name: 'Ping gönder' }));
  expect(request).toHaveBeenLastCalledWith('/devices/atolye%3Ar4/connection-test', { method: 'POST', body: '{"epoch":5}' });
  await screen.findByText('Pong alındı');
  const transferred = { ...held, controller: { ...held.controller!, user_id: 'second-user', name: 'Can', epoch: 6 } };
  view.rerender(wizard({ ...lab, devices: [transferred], epochs: {} }));
  expect(screen.queryByText('Pong alındı')).toBeNull();
});

it('separates no reply from a broken connection and leaves retries to the operator', async () => {
  const request = vi.fn().mockResolvedValue({ status: 'no_reply', message: 'Süre içinde pong gelmedi.' });
  const lab = laboratory({ devices: [held], epochs: { [board.id]: 4 }, request });
  render(wizard(lab));
  fireEvent.click(screen.getByRole('button', { name: 'Ping gönder' }));
  await screen.findByText('Pong bekleme süresi doldu');
  expect(screen.getByText('Port bildirildi')).toBeDefined();
  expect(request).toHaveBeenCalledTimes(1);
});

it.each([
  { reason: 'DFU', device: { ...held, port: 'dfu://0123456789ABCDEF' }, hint: /normal uygulama moduna/ },
  { reason: 'programming', device: { ...held, status: 'flashing' as const }, hint: /kurtarma işlemi bitince/ },
  { reason: 'another owner', device: { ...held, controller: { ...held.controller!, user_id: 'u2', name: 'Can' } }, hint: /Can kartı kontrol ediyor/ },
])('keeps the serial probe unavailable for $reason', ({ device, hint }) => {
  const lab = laboratory({ devices: [device], epochs: { [board.id]: 4 } });
  render(wizard(lab));
  expect(screen.getByText(hint)).toBeDefined();
  expect(screen.queryByRole('button', { name: 'Kontrolü al' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Ping gönder' })).toBeNull();
  expect(lab.request).not.toHaveBeenCalled();
});

it('identifies the last DFU report when the bootloader has no open serial port', () => {
  const lab = laboratory({ devices: [{ ...board, port: 'dfu://0123456789ABCDEF', status: 'offline', online: false }] });
  render(wizard(lab));
  expect(screen.getByText('Son bildirim yükleme modu')).toBeDefined();
  expect(screen.queryByRole('button', { name: 'Ping gönder' })).toBeNull();
});

it('distinguishes a disconnected Agent from a connected Agent that has found no serial device', () => {
  const lab = laboratory({ devices: [], agents: [{ ...pc, online: false }] });
  const view = render(wizard(lab));
  expect(screen.getByText('Agent çevrimdışı')).toBeDefined();
  expect(screen.queryByText('Seri cihaz algılanmadı')).toBeNull();
  view.rerender(wizard({ ...lab, agents: [pc] }));
  expect(screen.getByText('Agent bağlı')).toBeDefined();
  expect(screen.getByText('Seri cihaz algılanmadı')).toBeDefined();
});

it.each([
  ['not_present', 'Kart algılanmıyor'],
  ['opening', 'Seri port açılıyor'],
  ['access_denied', 'Seri porta erişim engellendi'],
  ['port_busy', 'Seri port başka bir işlemde'],
  ['serial_error', 'Seri bağlantı hatası'],
  ['bootloader', 'Yükleme modu'],
  ['programming', 'Yazılım işlemi sürüyor'],
  ['recovery_required', 'Kart kurtarma bekliyor'],
] as const)('shows the current serial status %s with the probe disabled', (serial_state, label) => {
  const lab = laboratory({ devices: [{ ...board, status: 'offline', online: false, serial_state }] });
  render(wizard(lab));
  expect(screen.getByText(label)).toBeDefined();
  expect(screen.queryByRole('button', { name: 'Kontrolü al' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Ping gönder' })).toBeNull();
});

it('does not present stale serial failures as current when the Agent is offline', () => {
  const lab = laboratory({ agents: [{ ...pc, online: false }],
    devices: [{ ...board, status: 'offline', online: false, serial_state: 'access_denied' }] });
  render(wizard(lab));
  expect(screen.getByText('Agent çevrimdışı')).toBeDefined();
  expect(screen.queryByText('Seri porta erişim engellendi')).toBeNull();
});

it('shows how to pair again after the computer registration was revoked', () => {
  render(wizard(laboratory({ agents: [{ ...pc, online: false, revoked: true }], devices: [held], epochs: { [board.id]: 4 } })));
  expect(screen.getByText('Eşleştirme kaldırıldı')).toBeDefined();
  expect(screen.getByText(/yeni bir eşleştirme başlat/)).toBeDefined();
  expect(screen.queryByText('Agent çevrimdışı')).toBeNull();
  expect(screen.queryByRole('button', { name: 'Ping gönder' })).toBeNull();
});

it('removes a hidden card from the target picker when its restricted grant is removed', () => {
  const lab = laboratory({ restricted: true, devices: [board] });
  const view = render(wizard(lab));
  expect((screen.getByLabelText('Test edilecek kart') as HTMLSelectElement).value).toBe(board.id);
  view.rerender(wizard({ ...lab, devices: [] }));
  expect((screen.getByLabelText('Test edilecek kart') as HTMLSelectElement).value).toBe('');
  expect(screen.queryByRole('option', { name: /atolye:r4/ })).toBeNull();
});

it('keeps the available diagnosis for a legacy Agent with no specific offline reason', () => {
  render(wizard(laboratory({ devices: [{ ...board, status: 'offline', online: false }] })));
  expect(screen.getByText('Port çevrimdışı')).toBeDefined();
  expect(screen.getByText(/ayrıntılı seri durum bildirmiyor/)).toBeDefined();
  expect(screen.queryByText('Kart algılanmıyor')).toBeNull();
});

it('shows diagnosis but hides control and probing for a read-only card grant', () => {
  render(wizard(laboratory({ devices: [{ ...held, access: 'viewer' }], epochs: { [board.id]: 4 } })));
  expect(screen.getByText('Port bildirildi')).toBeDefined();
  expect(screen.getByText(/Komut testini bir operatör başlatabilir/)).toBeDefined();
  expect(screen.queryByRole('button', { name: 'Kontrolü al' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Ping gönder' })).toBeNull();
});

it('recognizes the Micro bootloader port and waits for the normal application before probing', () => {
  const lab = laboratory({ devices: [{ ...board, board: 'Arduino Micro', port: 'caterina://COM8', status: 'offline', online: false }] });
  render(wizard(lab));
  expect(screen.getByText(/Caterina/)).toBeDefined();
  expect(screen.queryByRole('button', { name: 'Ping gönder' })).toBeNull();
});

it('copies a runnable Windows diagnosis command and offers activated Python for another system', async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
  try {
    render(wizard(laboratory({ devices: [], agents: [] })));
    expect(screen.getByText('USB aygıtlarını göster')).toBeDefined();
    fireEvent.click(screen.getByText('Komut satırından kontrol et'));
    fireEvent.click(screen.getByRole('button', { name: 'Komutu kopyala' }));
    expect(writeText).toHaveBeenCalledWith(String.raw`.\.venv\Scripts\python.exe -m virtualdevice.agent.diagnose`);
    await screen.findByText('Kopyalandı');
    fireEvent.change(screen.getByLabelText('Komut ortamı'), { target: { value: 'activated' } });
    fireEvent.click(screen.getByRole('button', { name: 'Komutu kopyala' }));
    expect(writeText).toHaveBeenLastCalledWith('python -m virtualdevice.agent.diagnose');
    await screen.findByText('Kopyalandı');
  } finally { Reflect.deleteProperty(navigator, 'clipboard') }
});
