// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Agents as ComputerDirectory } from './LabPages';
import { useComputerArchive } from './useComputerArchive';
import type { ComponentProps } from 'react';
import type { Device } from './model';

function Agents({ accountId, ...props }: Omit<ComponentProps<typeof ComputerDirectory>, 'archive'> & { accountId?: string }) {
  const archive = useComputerArchive(accountId);
  return <ComputerDirectory {...props} archive={archive}/>;
}

const computer = { id: 'bench', name: 'Atölye', online: true, last_seen: null, device_count: 1, simulated: false };
const board: Device = {
  id: 'bench:minima', agent_id: computer.id, name: 'Ölçüm kartı', port: 'COM3',
  board: 'Arduino Uno R4 Minima', online: true, status: 'available', simulated: false,
  baudrate: 115200, flash_supported: true, flash_offset: 16384, controller: null,
  stream_id: null, last_seq: 0, latest_telemetry: {}, last_seen: null,
};

afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe('Bilgisayarlar kart envanteri', () => {
  it('retains the board name and updates online counts and labels on unplug/reconnect', () => {
    const lab = { agents: [computer], devices: [board] };
    const view = render(<Agents lab={lab}/>);
    expect(screen.getByText('1 kayıtlı kart · 1 çevrimiçi')).toBeDefined();
    const card = within(screen.getByRole('listitem'));
    expect(card.getByText(board.name)).toBeDefined();
    expect(card.getByText(board.board)).toBeDefined();
    expect(card.getByText('Çevrimiçi')).toBeDefined();

    view.rerender(<Agents lab={{ ...lab, devices: [{ ...board, online: false, status: 'offline' }] }}/>);
    expect(screen.getByText('1 kayıtlı kart · 0 çevrimiçi')).toBeDefined();
    expect(card.getByText(board.name)).toBeDefined();
    expect(card.getByText('Çevrimdışı')).toBeDefined();

    view.rerender(<Agents lab={lab}/>);
    expect(screen.getByText('1 kayıtlı kart · 1 çevrimiçi')).toBeDefined();
    expect(card.getByText('Çevrimiçi')).toBeDefined();
  });

  it('keeps each inventory with its own computer and treats offline computers as unreachable', () => {
    const agents = [{ ...computer, online: false }, { ...computer, id: 'empty', name: 'Boş tezgâh' }];
    render(<Agents lab={{ agents, devices: [board] }}/>);
    const [offline, empty] = screen.getAllByRole('article').map(element => within(element));
    expect(offline.getByText('Son görülen kart')).toBeDefined();
    expect(within(offline.getByRole('listitem')).getByText('Çevrimdışı')).toBeDefined();
    expect(empty.getByText('0 kayıtlı kart · 0 çevrimiçi')).toBeDefined();
    expect(empty.queryByRole('listitem')).toBeNull();
  });

  it('shows the latest offline card and asks a manager to confirm deletion', async () => {
    const request = vi.fn().mockResolvedValue(undefined);
    const refresh = vi.fn().mockResolvedValue(undefined);
    const old = { ...board, id: 'bench:old', name: 'Eski kart', last_seen: '2026-12-01T12:00:00Z' };
    const latest = { ...board, last_seen: '2026-12-02T12:00:00Z' };
    const lab = { agents: [{ ...computer, online: false, paired: true }], devices: [old, latest], request, refresh };
    const view = render(<Agents lab={lab}/>);
    expect(screen.getByText(latest.name)).toBeDefined();
    expect(screen.queryByText(old.name)).toBeNull();
    expect(screen.queryByRole('button', { name: 'Bilgisayarı sil' })).toBeNull();
    view.rerender(<Agents lab={lab} canManageAccess/>);
    fireEvent.click(screen.getByRole('button', { name: 'Bilgisayarı sil' }));
    expect(request).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Sil ve eşleştirmeyi kaldır' }));
    expect(request).toHaveBeenCalledWith('/agents/bench', { method: 'DELETE', allowNoContent: true });
    await screen.findByRole('button', { name: 'Bilgisayarı sil' });
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it('archives individual offline records by account and keeps a reconnected computer in the main list', () => {
    const current = { ...computer, name: 'Sunum PC' };
    const old = { ...current, id: 'old-pairing', online: false, paired: true, revoked: true };
    const previous = { ...current, id: 'previous-pairing', online: false, paired: true };
    const request = vi.fn();
    const lab = { agents: [old, previous, current], devices: [board], request };
    const row = (id: string) => screen.getByText(id, { exact: true }).closest('article')!;

    const view = render(<Agents lab={lab} accountId="presenter"/>);
    expect(within(row(current.id)).queryByRole('button', { name: 'Arşivle' })).toBeNull();
    fireEvent.click(within(row(old.id)).getByRole('button', { name: 'Arşivle' }));
    fireEvent.click(within(row(previous.id)).getByRole('button', { name: 'Arşivle' }));
    const archive = () => screen.getByText(/^Arşivlenen bilgisayarlar/).closest('details')!;
    expect(archive().open).toBe(false);
    expect(archive().contains(row(old.id))).toBe(true);
    expect(archive().contains(row(previous.id))).toBe(true);
    expect(archive().contains(row(current.id))).toBe(false);
    expect(request).not.toHaveBeenCalled();

    view.unmount();
    const reloaded = render(<Agents lab={lab} accountId="presenter"/>);
    expect(screen.getByText('Arşivlenen bilgisayarlar (2)')).toBeDefined();
    fireEvent.click(screen.getByText('Arşivlenen bilgisayarlar (2)'));
    fireEvent.click(within(row(old.id)).getByRole('button', { name: 'Arşivden çıkar' }));
    expect(archive().contains(row(old.id))).toBe(false);

    reloaded.rerender(<Agents lab={{ ...lab, agents: [old, { ...previous, online: true }, current] }} accountId="presenter"/>);
    expect(screen.queryByText(/^Arşivlenen bilgisayarlar/)).toBeNull();
    expect(within(row(previous.id)).getByText('Çevrimiçi')).toBeDefined();

    reloaded.unmount();
    render(<Agents lab={lab} accountId="observer"/>);
    expect(screen.queryByText(/^Arşivlenen bilgisayarlar/)).toBeNull();
  });

  it('revokes only a paired computer after confirmation and retains its existing card inventory', async () => {
    const request = vi.fn().mockResolvedValue(undefined);
    const refresh = vi.fn().mockResolvedValue(undefined);
    const lab = { agents: [{ ...computer, paired: true, revoked: false }], devices: [board], request, refresh };
    const view = render(<Agents lab={lab}/>);
    expect(screen.queryByRole('button', { name: 'Eşleştirmeyi kaldır' })).toBeNull();

    view.rerender(<Agents lab={lab} canManageAccess/>);
    fireEvent.click(screen.getByRole('button', { name: 'Eşleştirmeyi kaldır' }));
    expect(request).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Bilgisayarın erişimini kaldır' }));

    expect(request).toHaveBeenCalledWith('/agents/bench/pairing', { method: 'DELETE', allowNoContent: true });
    expect(await screen.findByText('Eşleştirme kaldırıldı', { exact: true })).toBeDefined();
    expect(screen.getByText(board.name)).toBeDefined();
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it('requires a separate confirmation for emergency revocation', async () => {
    const request = vi.fn().mockResolvedValue(undefined);
    const refresh = vi.fn().mockResolvedValue(undefined);
    const lab = { agents: [{ ...computer, paired: true }], devices: [{ ...board, status: 'recovering' as const }], request, refresh };
    const view = render(<Agents lab={lab}/>);
    expect(screen.queryByRole('button', { name: 'Acil iptal' })).toBeNull();

    view.rerender(<Agents lab={lab} canManageAccess/>);
    fireEvent.click(screen.getByRole('button', { name: 'Acil iptal' }));
    expect(request).not.toHaveBeenCalled();
    expect(screen.getByText(/Kurtarma kayıtları saklanır/)).toBeDefined();
    fireEvent.click(screen.getByRole('button', { name: 'Erişimi hemen iptal et' }));

    expect(request).toHaveBeenCalledWith('/agents/bench/pairing/emergency-revoke', { method: 'POST', allowNoContent: true });
    expect(await screen.findByText('Eşleştirme kaldırıldı', { exact: true })).toBeDefined();
    expect(screen.getByText(board.name)).toBeDefined();
  });
});
