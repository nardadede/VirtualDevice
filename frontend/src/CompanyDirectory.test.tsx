// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { api, ApiError } from './api';
import CompanyDirectory from './CompanyDirectory';

vi.mock('./api', { spy: true });

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  vi.resetAllMocks();
  vi.unstubAllEnvs();
});

it('offers company-code entry without signup when public signup is disabled', () => {
  vi.stubEnv('VITE_COMPANY_SIGNUP', 'false');
  render(<CompanyDirectory navigate={vi.fn()}/>);
  expect(screen.getByLabelText('Şirket kodu')).toBeDefined();
  expect(screen.queryByRole('button', { name: 'Şirket oluştur' })).toBeNull();
});

it('opens the existing workspace through its normalized company code', async () => {
  vi.mocked(api).mockResolvedValue({ slug: 'yerel', name: 'Mevcut çalışma alanı', workspace_url: '/s/yerel/' });
  const navigate = vi.fn();
  render(<CompanyDirectory navigate={navigate}/>);
  expect(screen.queryByRole('link', { name: 'Mevcut çalışma alanı' })).toBeNull();
  fireEvent.change(screen.getByLabelText('Şirket kodu'), { target: { value: '  Yerel  ' } });
  fireEvent.click(screen.getByRole('button', { name: 'Çalışma alanını aç' }));
  await waitFor(() => expect(navigate).toHaveBeenCalledWith('/s/yerel/'));
  expect(api).toHaveBeenCalledWith('/companies/yerel');
});

it('creates a company with one administrator and opens its sign-in page', async () => {
  vi.mocked(api).mockResolvedValue({ slug: 'kart-laboratuvari', workspace_url: '/s/kart-laboratuvari/' });
  const navigate = vi.fn();
  render(<CompanyDirectory navigate={navigate}/>);

  fireEvent.click(screen.getByRole('button', { name: 'Şirket oluştur' }));
  fireEvent.change(screen.getByLabelText('Şirket adı'), { target: { value: 'Kart Laboratuvarı' } });
  fireEvent.change(screen.getByLabelText('Şirket kodu'), { target: { value: 'kart-laboratuvari' } });
  fireEvent.change(screen.getByLabelText('Ad soyad'), { target: { value: 'Ada Yılmaz' } });
  fireEvent.change(screen.getByLabelText('E-posta'), { target: { value: 'ada@example.test' } });
  fireEvent.change(screen.getByLabelText('Parola'), { target: { value: 'demo-password' } });
  fireEvent.click(screen.getByRole('button', { name: 'Şirketi oluştur' }));

  expect(api).toHaveBeenCalledWith('/companies', {
    method: 'POST',
    body: JSON.stringify({ workspace_name: 'Kart Laboratuvarı', workspace_code: 'kart-laboratuvari', name: 'Ada Yılmaz', email: 'ada@example.test', password: 'demo-password' }),
  });
  await waitFor(() => expect(navigate).toHaveBeenCalledWith('/s/kart-laboratuvari/'));
});

it('accepts a company invitation and shows the code before going to sign-in', async () => {
  const token = 'a'.repeat(43);
  vi.mocked(api).mockResolvedValueOnce({ email: 'ada@example.test' })
    .mockResolvedValueOnce({ slug: 'davetiye-test', workspace_url: '/s/davetiye-test/' });
  render(<CompanyDirectory invitation={token}/>);

  const invitedEmail = await screen.findByLabelText<HTMLInputElement>('E-posta');
  expect(invitedEmail.value).toBe('ada@example.test');
  expect(invitedEmail.readOnly).toBe(true);
  fireEvent.change(screen.getByLabelText('Şirket adı'), { target: { value: 'Davetli Ekip' } });
  fireEvent.change(screen.getByLabelText('Şirket kodu'), { target: { value: 'DAVETIYE-test' } });
  fireEvent.change(screen.getByLabelText('Ad soyad'), { target: { value: 'Ada' } });
  fireEvent.change(screen.getByLabelText('Parola'), { target: { value: 'owner-test-password' } });
  fireEvent.click(screen.getByRole('button', { name: 'Şirketi oluştur' }));

  expect(api).toHaveBeenCalledWith('/platform/invitations/accept', expect.objectContaining({
    method: 'POST', body: JSON.stringify({ workspace_name: 'Davetli Ekip', workspace_code: 'davetiye-test',
      name: 'Ada', email: 'ada@example.test', password: 'owner-test-password', token }),
  }));
  await screen.findByRole('heading', { name: 'Şirketin hazır' });
  expect(sessionStorage.getItem('virtualdevice:login-email:/s/davetiye-test')).toBe('ada@example.test');
  expect(screen.getByLabelText('Şirket kodu').textContent).toBe('davetiye-test');
  expect(screen.getByRole('link', { name: 'Giriş ekranına geç' }).getAttribute('href')).toBe('/s/davetiye-test/');
});

it('shows an error for an invalid invitation before offering the company form', async () => {
  vi.mocked(api).mockRejectedValue(new ApiError('Davet geçersiz', 400));
  render(<CompanyDirectory invitation={'a'.repeat(43)}/>);
  expect((await screen.findByRole('alert')).textContent).toContain('Site yöneticisinden yeni davet iste');
  expect(screen.queryByRole('button', { name: 'Şirketi oluştur' })).toBeNull();
});

it('rejects an invalid company code before navigating', () => {
  const navigate = vi.fn();
  render(<CompanyDirectory navigate={navigate}/>);
  fireEvent.change(screen.getByLabelText('Şirket kodu'), { target: { value: '../other-company' } });
  fireEvent.click(screen.getByRole('button', { name: 'Çalışma alanını aç' }));
  expect(screen.getByRole('alert').textContent).toContain('Geçerli bir şirket kodu');
  expect(api).not.toHaveBeenCalled();
  expect(navigate).not.toHaveBeenCalled();
});

it('shows an inline error for a missing company and allows the code to be corrected', async () => {
  vi.mocked(api).mockRejectedValueOnce(new ApiError('Workspace not found', 404))
    .mockResolvedValueOnce({ slug: 'lab-kart', name: 'Lab Kart', workspace_url: '/s/lab-kart/' });
  const navigate = vi.fn();
  render(<CompanyDirectory navigate={navigate}/>);
  const code = screen.getByLabelText('Şirket kodu');

  fireEvent.change(code, { target: { value: 'yanlis-kod' } });
  fireEvent.click(screen.getByRole('button', { name: 'Çalışma alanını aç' }));
  expect((await screen.findByRole('alert')).textContent).toContain('çalışma alanı bulunamadı');
  expect(navigate).not.toHaveBeenCalled();

  fireEvent.change(code, { target: { value: 'lab-kart' } });
  fireEvent.click(screen.getByRole('button', { name: 'Çalışma alanını aç' }));
  await waitFor(() => expect(navigate).toHaveBeenCalledWith('/s/lab-kart/'));
  expect(screen.queryByRole('alert')).toBeNull();
});
