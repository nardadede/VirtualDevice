// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import ActivityPage from './ActivityPage';
import type { Activity, Agent, Device } from './model';

const first: Device = {
  id: 'bench:uno', agent_id: 'bench', name: 'Ölçüm kartı', port: 'COM8', board: 'Uno R4 Minima',
  online: true, status: 'available', simulated: false, baudrate: 115200,
  flash_supported: false, flash_offset: null, controller: null,
  stream_id: 'stream', last_seq: 0, latest_telemetry: {}, last_seen: null,
};
const second = { ...first, id: 'other:uno', agent_id: 'other', port: 'COM10' };
const agents: Agent[] = [
  { id: 'bench', name: 'Atölye bilgisayarı', online: true, last_seen: null, simulated: false, device_count: 1 },
  { id: 'other', name: 'Diğer bilgisayar', online: true, last_seen: null, simulated: false, device_count: 1 },
];
const events: Activity[] = [
  { id: '3', timestamp: '2026-11-26T12:05:00Z', kind: 'card_serial_ready', device_id: first.id, actor: agents[0].name, message: 'COM7' },
  { id: '2', timestamp: '2026-11-26T12:04:00Z', kind: 'card_serial_port_busy', device_id: second.id, actor: agents[1].name, message: 'COM10' },
  { id: '1', timestamp: '2026-11-26T12:03:00Z', kind: 'agent_connected', device_id: null, actor: agents[0].name, message: 'Agent connected' },
];

afterEach(cleanup);

describe('kart bağlantı geçmişi', () => {
  it('shows the recorded port and filters connection events for the exact card', () => {
    render(<ActivityPage lab={{ devices: [first, second], agents, events }}/>);
    fireEvent.click(screen.getByRole('button', { name: 'Bağlantılar' }));

    const open = screen.getByText('Seri port açıldı').closest('li')!;
    expect(within(open).getByText('Ölçüm kartı')).toBeDefined();
    expect(within(open).getByText('Atölye bilgisayarı')).toBeDefined();
    expect(within(open).getByText('COM7')).toBeDefined();
    expect(open.querySelector('time')?.dateTime).toBe(events[0].timestamp);

    const filter = screen.getByRole('combobox', { name: 'Kart' }) as HTMLSelectElement;
    expect(within(filter).getByRole('option', { name: 'Ölçüm kartı · Atölye bilgisayarı · COM8' })).toBeDefined();
    fireEvent.change(filter, { target: { value: first.id } });
    expect(screen.getAllByRole('listitem')).toHaveLength(1);
    expect(screen.queryByText('Seri port meşgul')).toBeNull();
    expect(screen.queryByText('Bilgisayar bağlandı')).toBeNull();

    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'com7' } });
    expect(screen.getByText('Seri port açıldı')).toBeDefined();
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'com10' } });
    expect(screen.getByText('Eşleşen işlem yok')).toBeDefined();
    fireEvent.click(screen.getByRole('button', { name: 'Filtreleri temizle' }));
    expect(screen.getAllByRole('listitem')).toHaveLength(3);
  });

  it('falls back to visible cards when a selected card is removed', () => {
    const { rerender } = render(<ActivityPage lab={{ devices: [first, second], agents, events }}/>);
    fireEvent.click(screen.getByRole('button', { name: 'Bağlantılar' }));
    fireEvent.change(screen.getByRole('combobox', { name: 'Kart' }), { target: { value: first.id } });
    rerender(<ActivityPage lab={{ devices: [second], agents: [agents[1]], events: [events[1]] }}/>);

    expect((screen.getByRole('combobox', { name: 'Kart' }) as HTMLSelectElement).value).toBe('');
    expect(screen.queryByRole('option', { name: /Atölye bilgisayarı/ })).toBeNull();
    expect(screen.queryByText('Seri port açıldı')).toBeNull();
    expect(screen.getByText('Seri port meşgul')).toBeDefined();
  });

  it.each([
    ['Heartbeat timeout (no Agent messages for 30 seconds)', 'Heartbeat zaman aşımı'],
    ['WebSocket closed (code 1006)', 'WebSocket kapandı'],
    ['WebSocket service restart (code 1012)', 'WebSocket yeniden başlatıldı'],
    ['Agent pairing revoked', 'Eşleştirme iptal edildi'],
    ['Server shutdown', 'Sunucu kapatıldı'],
    ['Invalid Agent protocol frame', 'Protokol hatası'],
    ['Retained card quota exceeded', 'Kart kayıt sınırı aşıldı'],
    ['Agent WebSocket operation timed out', 'WebSocket işlemi zaman aşımına uğradı'],
  ])('shows the reason and technical details of a computer disconnect for %s', (message, label) => {
    const event = { ...events[2], kind: 'agent_disconnected', message };
    render(<ActivityPage lab={{ devices: [first, second], agents, events: [event] }}/>);
    fireEvent.click(screen.getByRole('button', { name: 'Bağlantılar' }));

    const row = screen.getByText('Bilgisayarın bağlantısı kesildi').closest('li')!;
    expect(within(row).getByText(label)).toBeDefined();
    fireEvent.click(within(row).getByText('Teknik ayrıntı'));
    expect(within(row).getByText(message)).toBeDefined();
  });
});
