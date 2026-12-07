// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import App from './App';

const defaultHeartbeat = { interval_seconds: 10, timeout_seconds: 30 };
const settingsButton = () => screen.getByRole('button', { name: 'Bağlantı ayarları' });
const pairingCode = 'A123456789012345678901';

const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

async function openComputers(admin: boolean, settings: (path: string, init?: RequestInit) => Response) {
  vi.stubGlobal('WebSocket', class { close() {} });
  const fetch = vi.fn(async (path: string, init?: RequestInit) => {
    switch (path) {
      case '/api/auth/me': return json({ user: { id: 'account', email: 'account@example.test', name: 'Hesap', role: 'operator', can_manage_access: admin } });
      case '/api/meta': return json({ demo_mode: false });
      case '/api/devices': return json({ devices: [] });
      case '/api/agents': return json({ agents: [] });
      case '/api/activity?limit=100': return json({ events: [] });
      case '/api/agent-installation': return json({ installer_available: true, pairing_enabled: true });
      case '/api/agent-pairings': return json({ code: pairingCode, expires_at: new Date(Date.now() + 60_000).toISOString() }, 201);
      default: return settings(path, init);
    }
  });
  vi.stubGlobal('fetch', fetch);
  render(<App/>);
  fireEvent.click(await screen.findByRole('button', { name: 'Bilgisayarlar' }));
  return fetch;
}

it('keeps settings and settings requests out of the operator view without admin access', async () => {
  const fetch = await openComputers(false, () => json({}, 403));
  expect(screen.queryByRole('button', { name: 'Bağlantı ayarları' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Bilgisayar bağla' }));
  expect(await screen.findByRole('button', { name: 'Bu bilgisayarı bağla' })).toBeDefined();
  expect(fetch.mock.calls.some(([path]) => path.startsWith('/api/settings/'))).toBe(false);
});

it('loads, validates, and saves both heartbeat values together', async () => {
  const fetch = await openComputers(true, (_path, init) => json(init?.method === 'PUT' ? { interval_seconds: 20, timeout_seconds: 60 } : defaultHeartbeat));
  fireEvent.click(settingsButton());
  const interval = await screen.findByRole<HTMLInputElement>('spinbutton', { name: 'Heartbeat aralığı (saniye)' });
  const timeout = screen.getByRole<HTMLInputElement>('spinbutton', { name: 'Zaman aşımı (saniye)' });
  expect([interval.value, timeout.value]).toEqual(['10', '30']);
  fireEvent.change(interval, { target: { value: '20' } });
  fireEvent.click(screen.getByRole('button', { name: 'Heartbeat ayarlarını kaydet' }));
  expect(await screen.findByRole('alert')).toHaveProperty('textContent', 'Zaman aşımı heartbeat aralığının en az 3 katı olmalı.');
  expect(fetch.mock.calls.some(([, init]) => init?.method === 'PUT')).toBe(false);

  fireEvent.change(timeout, { target: { value: '60' } });
  fireEvent.click(screen.getByRole('button', { name: 'Heartbeat ayarlarını kaydet' }));
  expect(await screen.findByText('Heartbeat ayarları kaydedildi.')).toBeDefined();
  expect(fetch).toHaveBeenCalledWith('/api/settings/heartbeat', expect.objectContaining({ method: 'PUT', body: '{"interval_seconds":20,"timeout_seconds":60}' }));
});

it('keeps direct Agent setup available without displaying or requesting a tunnel', async () => {
  const fetch = await openComputers(true, () => json(defaultHeartbeat));
  fireEvent.click(settingsButton());
  await screen.findByRole('spinbutton', { name: 'Heartbeat aralığı (saniye)' });
  expect(screen.queryByRole('region', { name: 'Geçici Agent tüneli' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Bilgisayar bağla' }));
  expect(await screen.findByRole('button', { name: 'Bu bilgisayarı bağla' })).toBeDefined();
  expect(fetch.mock.calls.some(([path]) => path.endsWith('/settings/tunnel'))).toBe(false);
});
