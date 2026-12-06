// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import AgentInstallation from './AgentInstallation';

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function openInstallation(operator: boolean, request = vi.fn()) {
  render(<AgentInstallation operator={operator} request={request}/>);
  fireEvent.click(screen.getByRole('button', { name: 'Bilgisayar bağla' }));
  return request;
}

it('shows the installer and site address, and copies a one-time code for an operator', async () => {
  const code = '2gbys3sa4-4VU3pIsx0HoQ';
  const request = vi.fn().mockResolvedValueOnce({ installer_available: true, pairing_enabled: true })
    .mockResolvedValueOnce({ code, expires_at: new Date(Date.now() + 60_000).toISOString() });
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal('navigator', { clipboard: { writeText } });
  openInstallation(true, request);

  expect((await screen.findByRole('link', { name: 'Windows için Agent’ı indir' })).getAttribute('href')).toBe('/api/agent-installer');
  expect(screen.getByText(window.location.origin)).toBeDefined();
  fireEvent.click(screen.getByRole('button', { name: 'Bağlantı kodu oluştur' }));
  expect(await screen.findByText(code)).toBeDefined();
  expect(request).toHaveBeenLastCalledWith('/agent-pairings', { method: 'POST', body: '{}' });
  fireEvent.click(screen.getByRole('button', { name: 'Bağlantı kodunu kopyala' }));
  expect(await screen.findByText('Bağlantı kodu kopyalandı.')).toBeDefined();
  expect(writeText).toHaveBeenCalledWith(code);
});

it('keeps download inactive when missing and code generation unavailable to viewers', async () => {
  const request = openInstallation(false, vi.fn().mockResolvedValue({ installer_available: false, pairing_enabled: true }));
  await screen.findByText('Windows kurulum dosyası henüz sunucuda yok.');
  expect(screen.queryByRole('link', { name: 'Windows için Agent’ı indir' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Bağlantı kodu oluştur' })).toBeNull();
  expect(screen.getByText('Bağlantı kodunu bir operatör oluşturabilir.')).toBeDefined();
  expect(request).toHaveBeenCalledTimes(1);
});

it('explains disabled pairing without offering code generation', async () => {
  openInstallation(true, vi.fn().mockResolvedValue({ installer_available: true, pairing_enabled: false }));
  await screen.findByText('Bu site adresinde bilgisayar eşleştirme kullanılamıyor.');
  expect(screen.queryByRole('button', { name: 'Bağlantı kodu oluştur' })).toBeNull();
});

it('clears expired codes and allows another code to be generated', async () => {
  const request = vi.fn().mockResolvedValueOnce({ installer_available: true, pairing_enabled: true })
    .mockImplementationOnce(async () => ({ code: 'test-code', expires_at: new Date(Date.now() + 2000).toISOString() }));
  openInstallation(true, request);
  await screen.findByRole('link', { name: 'Windows için Agent’ı indir' });
  vi.useFakeTimers();
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Bağlantı kodu oluştur' })) });
  expect(screen.getByText('test-code')).toBeDefined();
  act(() => vi.advanceTimersByTime(2000));
  expect(screen.queryByText('test-code')).toBeNull();
  expect(screen.getByText(/Bağlantı kodunun süresi doldu/)).toBeDefined();
  expect(screen.getByRole('button', { name: 'Bağlantı kodu oluştur' })).toBeDefined();
});

it('can retry after the installation status check fails', async () => {
  const request = vi.fn().mockRejectedValueOnce(new Error('Connection failed'))
    .mockResolvedValueOnce({ installer_available: true, pairing_enabled: true });
  openInstallation(true, request);
  await screen.findByRole('alert');
  fireEvent.click(screen.getByRole('button', { name: 'Yeniden dene' }));
  expect(await screen.findByRole('link', { name: 'Windows için Agent’ı indir' })).toBeDefined();
});
