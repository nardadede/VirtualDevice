// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import AgentInstallation, { AgentHandoff, agentHandoffCode } from './AgentInstallation';

const code = '2gbys3sa4-4VU3pIsx0HoQ';
const sharedPanel = 'https://lab.example.test/s/virtualdevice';

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function openInstallation(operator: boolean, request = vi.fn(), panelUrl?: string) {
  render(<AgentInstallation operator={operator} request={request} panelUrl={panelUrl}/>);
  fireEvent.click(screen.getByRole('button', { name: 'Bilgisayar bağla' }));
  return request;
}

it('copies a workspace handoff instead of a code to type into Agent', async () => {
  const request = vi.fn().mockResolvedValueOnce({ installer_available: true, pairing_enabled: true })
    .mockResolvedValueOnce({ code, expires_at: new Date(Date.now() + 60_000).toISOString() });
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal('navigator', { clipboard: { writeText } });
  openInstallation(true, request, sharedPanel);

  expect((await screen.findByRole('link', { name: 'Windows için Agent’ı indir' })).getAttribute('href')).toBe('/api/agent-installer');
  fireEvent.click(screen.getByRole('button', { name: 'Başka bilgisayar için bağlantı oluştur' }));
  expect(await screen.findByText(sharedPanel + '/#agent-bagla=' + code)).toBeDefined();
  expect(request).toHaveBeenLastCalledWith('/agent-pairings', { method: 'POST', body: '{}' });
  fireEvent.click(screen.getByRole('button', { name: 'Bağlantıyı kopyala' }));
  expect(await screen.findByText('Eşleştirme bağlantısı kopyalandı.')).toBeDefined();
  expect(writeText).toHaveBeenCalledWith(sharedPanel + '/#agent-bagla=' + code);
});

it('offers viewers direct pairing while keeping the unavailable download and sharing actions hidden', async () => {
  const request = openInstallation(false, vi.fn().mockResolvedValue({ installer_available: false, pairing_enabled: true }), sharedPanel);
  await screen.findByText('Windows kurulum dosyası henüz sunucuda yok.');
  expect(screen.queryByRole('link', { name: 'Windows için Agent’ı indir' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Bu bilgisayarı bağla' })).toBeDefined();
  expect(screen.queryByRole('button', { name: 'Başka bilgisayar için bağlantı oluştur' })).toBeNull();
  expect(request).toHaveBeenCalledTimes(1);
});

it('explains disabled pairing without offering code generation', async () => {
  openInstallation(true, vi.fn().mockResolvedValue({ installer_available: true, pairing_enabled: false }));
  await screen.findByText('Bu site adresinde bilgisayar eşleştirme kullanılamıyor.');
  expect(screen.queryByRole('button', { name: 'Bu bilgisayarı bağla' })).toBeNull();
});

it('shows the panel address and issues a manual code without opening Agent', async () => {
  const request = vi.fn().mockResolvedValueOnce({ installer_available: true, pairing_enabled: true })
    .mockResolvedValueOnce({ code, expires_at: new Date(Date.now() + 60_000).toISOString() });
  openInstallation(false, request);
  expect((await screen.findByLabelText('Panel adresi')).textContent).toBe(window.location.origin);
  fireEvent.click(screen.getByRole('button', { name: 'Elle bağlantı kodu oluştur' }));
  expect((await screen.findByLabelText('Bağlantı kodu')).textContent).toBe(code);
  expect(screen.queryByRole('link', { name: 'Agent’ı yeniden aç' })).toBeNull();
  expect(request).toHaveBeenLastCalledWith('/agent-pairings', { method: 'POST', body: '{}' });
});

it('clears expired codes and allows another code to be generated', async () => {
  const request = vi.fn().mockResolvedValueOnce({ installer_available: true, pairing_enabled: true })
    .mockImplementationOnce(async () => ({ code, expires_at: new Date(Date.now() + 2000).toISOString() }));
  openInstallation(true, request, sharedPanel);
  await screen.findByRole('link', { name: 'Windows için Agent’ı indir' });
  vi.useFakeTimers();
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Başka bilgisayar için bağlantı oluştur' })) });
  expect(screen.getByRole('button', { name: 'Bağlantıyı kopyala' })).toBeDefined();
  act(() => vi.advanceTimersByTime(2000));
  expect(screen.queryByRole('button', { name: 'Bağlantıyı kopyala' })).toBeNull();
  expect(screen.getByText(/Eşleştirme bağlantısının süresi doldu/)).toBeDefined();
  expect(screen.getByRole('button', { name: 'Başka bilgisayar için bağlantı oluştur' })).toBeDefined();
});

it('opens the Windows Agent for the current signed-in workspace from a handoff link', () => {
  const path = window.location.pathname;
  window.history.replaceState(null, '', '/s/virtualdevice/');
  try {
    render(<AgentHandoff code={code} onDismiss={vi.fn()}/>);
    const href = screen.getByRole('link', { name: 'Agent’ı aç ve bağla' }).getAttribute('href')!;
    const handoff = new URL(href);
    expect(handoff.protocol).toBe('virtualdevice-agent:');
    expect(handoff.hostname).toBe('pair');
    expect(handoff.searchParams.get('site')).toBe(window.location.origin + '/s/virtualdevice');
    expect(handoff.searchParams.get('code')).toBe(code);
    expect(agentHandoffCode('#agent-bagla=' + code)).toBe(code);
    expect(agentHandoffCode('#agent-bagla=' + code + '&site=https://other.example.test')).toBe('');
  } finally {
    window.history.replaceState(null, '', path);
  }
});

it('can retry after the installation status check fails', async () => {
  const request = vi.fn().mockRejectedValueOnce(new Error('Connection failed'))
    .mockResolvedValueOnce({ installer_available: true, pairing_enabled: true });
  openInstallation(true, request);
  await screen.findByRole('alert');
  fireEvent.click(screen.getByRole('button', { name: 'Yeniden dene' }));
  expect(await screen.findByRole('link', { name: 'Windows için Agent’ı indir' })).toBeDefined();
});
