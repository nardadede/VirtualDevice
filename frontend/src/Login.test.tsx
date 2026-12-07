// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { api } from './api';
import Login from './Login';

vi.mock('./api', { spy: true });

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  sessionStorage.clear();
  window.history.replaceState(null, '', '/');
});

it('prefills the company owner email only on its own workspace login', async () => {
  window.sessionStorage.setItem('virtualdevice:login-email:/s/robotik', 'owner@example.test');
  window.history.replaceState(null, '', '/s/other/');
  const other = render(<Login demoMode={false} notice="" onLogin={vi.fn()}/>);
  expect(screen.getByLabelText<HTMLInputElement>('E-posta').value).toBe('');
  other.unmount();

  window.history.replaceState(null, '', '/s/robotik/');
  vi.mocked(api).mockResolvedValue({ user: { id: 'owner', email: 'owner@example.test' } });
  render(<Login demoMode={false} notice="" onLogin={vi.fn()}/>);
  expect(screen.getByLabelText<HTMLInputElement>('E-posta').value).toBe('owner@example.test');
  fireEvent.change(screen.getByLabelText('Parola'), { target: { value: 'team-password' } });
  fireEvent.click(screen.getByRole('button', { name: 'Giriş yap' }));
  expect(api).toHaveBeenCalledWith('/auth/login', {
    method: 'POST', body: JSON.stringify({ email: 'owner@example.test', password: 'team-password' }),
  });
  await waitFor(() => expect(sessionStorage.getItem('virtualdevice:login-email:/s/robotik')).toBeNull());
});

it('only offers local setup when the server allows it', async () => {
  const user = { id: 'owner-id', email: 'ekip@example.test', name: 'Yönetici', role: 'operator', can_manage_access: true };
  vi.mocked(api).mockResolvedValue({ user });
  const onLogin = vi.fn();
  render(<Login demoMode={false} notice="" onLogin={onLogin} setupAvailable/>);

  fireEvent.click(screen.getByRole('button', { name: 'Yönetici hesabı oluştur' }));
  fireEvent.change(screen.getByLabelText('Şirket veya ekip adı'), { target: { value: 'Kart Laboratuvarı' } });
  fireEvent.change(screen.getByLabelText('Ad soyad'), { target: { value: user.name } });
  fireEvent.change(screen.getByLabelText('E-posta'), { target: { value: user.email } });
  fireEvent.change(screen.getByLabelText('Parola'), { target: { value: 'team-password' } });
  fireEvent.click(screen.getByRole('button', { name: 'Çalışma alanını oluştur' }));

  expect(api).toHaveBeenCalledWith('/auth/register', {
    method: 'POST', body: JSON.stringify({ workspace_name: 'Kart Laboratuvarı', name: user.name,
      email: user.email, password: 'team-password' }),
  });
  await waitFor(() => expect(onLogin).toHaveBeenCalledWith(user));
});

it('keeps the existing demo sign-in options without offering registration', () => {
  render(<Login demoMode notice="" onLogin={vi.fn()}/>);
  expect(screen.getByRole('button', { name: 'Demoyu aç' })).toBeDefined();
  expect(screen.queryByRole('button', { name: 'Yönetici hesabı oluştur' })).toBeNull();
});

it('asks an invited member only for a password', async () => {
  const onLogin = vi.fn();
  const token = 'A'.repeat(43);
  const user = { id: 'viewer-id', email: 'viewer@example.test', name: 'İzleyici', role: 'viewer' };
  vi.mocked(api).mockResolvedValue({ user });
  render(<Login demoMode={false} notice="" onLogin={onLogin} invitationToken={token} workspaceName="Kart Laboratuvarı"/>);
  expect(screen.getByRole('heading', { name: 'Davetini tamamla' })).toBeDefined();
  expect(screen.queryByLabelText('E-posta')).toBeNull();
  fireEvent.change(screen.getByLabelText('Parola'), { target: { value: 'member-password' } });
  fireEvent.click(screen.getByRole('button', { name: 'Parolayı kaydet ve giriş yap' }));
  expect(api).toHaveBeenCalledWith('/auth/activate', { method: 'POST', body: JSON.stringify({ token, password: 'member-password' }) });
  await waitFor(() => expect(onLogin).toHaveBeenCalledWith(user));
});
