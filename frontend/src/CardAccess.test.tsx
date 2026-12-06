// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import CardAccess from './CardAccess';
import type { Device } from './model';

const card: Device = {
  id: 'bench:minima', agent_id: 'bench', name: 'Ölçüm kartı', port: 'COM3', board: 'Arduino Uno R4 Minima',
  online: false, status: 'offline', simulated: false, baudrate: 115200,
  flash_supported: true, flash_offset: 16384, controller: null,
  stream_id: null, last_seq: 0, latest_telemetry: {}, last_seen: null,
};
const account = { id: 'lab/user', name: 'Laboratuvar', email: 'lab@example.test', role: 'operator', restricted: false, grants: [] };

afterEach(cleanup);

describe('card access management', () => {
  it('saves a per-card role for the selected account and reflects the saved policy', async () => {
    const grant = { device_id: card.id, role: 'operator' };
    const request = vi.fn().mockResolvedValueOnce({ users: [account] })
      .mockResolvedValueOnce({ user: { ...account, restricted: true, grants: [grant] } });
    render(<CardAccess lab={{ request, devices: [card], agents: [] }}/>);

    fireEvent.click(screen.getByRole('button', { name: 'Kart erişimi' }));
    fireEvent.change(await screen.findByRole('combobox', { name: 'Hesap' }), { target: { value: account.id } });
    fireEvent.click(screen.getByRole('radio', { name: 'Yalnızca seçilen kartlar' }));
    expect(screen.getByText('Çevrimdışı', { exact: false })).toBeDefined();
    fireEvent.change(screen.getByRole('combobox', { name: /Ölçüm kartı/ }), { target: { value: 'operator' } });
    fireEvent.click(screen.getByRole('button', { name: 'Yetkileri kaydet' }));

    expect(request).toHaveBeenLastCalledWith('/card-access/lab%2Fuser', {
      method: 'PUT', body: JSON.stringify({ restricted: true, grants: [grant] }),
    });
    expect(await screen.findByText('Kart erişimi güncellendi.')).toBeDefined();
    expect((screen.getByRole('button', { name: 'Yetkileri kaydet' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('limits a viewer to read access and requires a separate confirmation before removing every card', async () => {
    const viewer = { ...account, role: 'viewer' };
    const request = vi.fn().mockResolvedValueOnce({ users: [viewer] })
      .mockResolvedValueOnce({ user: { ...viewer, restricted: true } });
    render(<CardAccess lab={{ request, devices: [card], agents: [] }}/>);

    fireEvent.click(screen.getByRole('button', { name: 'Kart erişimi' }));
    fireEvent.change(await screen.findByRole('combobox', { name: 'Hesap' }), { target: { value: account.id } });
    fireEvent.click(screen.getByRole('radio', { name: 'Yalnızca seçilen kartlar' }));
    expect(screen.queryByRole('option', { name: 'İzleme ve kontrol' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Yetkileri kaydet' }));

    expect(request).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: 'Tüm kart erişimini kaldır' }));
    expect(request).toHaveBeenLastCalledWith('/card-access/lab%2Fuser', {
      method: 'PUT', body: JSON.stringify({ restricted: true, grants: [] }),
    });
    expect(await screen.findByText('Kart erişimi güncellendi.')).toBeDefined();
  });
});
