// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { api, ApiError } from './api';
import CompanyDirectory from './CompanyDirectory';

vi.mock('./api', { spy: true });

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it('opens a company space after confirming its normalized code and only shows a legacy link when available', async () => {
  vi.mocked(api).mockResolvedValue({ slug: 'lab-kart', name: 'Lab Kart', workspace_url: '/s/lab-kart/' });
  const navigate = vi.fn();
  const view = render(<CompanyDirectory legacyAvailable={false} navigate={navigate}/>);
  expect(screen.queryByRole('link', { name: 'Mevcut çalışma alanı' })).toBeNull();
  fireEvent.change(screen.getByLabelText('Şirket kodu'), { target: { value: '  Lab-Kart  ' } });
  fireEvent.click(screen.getByRole('button', { name: 'Çalışma alanını aç' }));
  await waitFor(() => expect(navigate).toHaveBeenCalledWith('/s/lab-kart/'));
  expect(api).toHaveBeenCalledWith('/companies/lab-kart');
  view.rerender(<CompanyDirectory legacyAvailable navigate={navigate}/>);
  expect(screen.getByRole('link', { name: 'Mevcut çalışma alanı' }).getAttribute('href')).toBe('/s/yerel/');
});

it('creates a company with one administrator and opens its sign-in page', async () => {
  vi.mocked(api).mockResolvedValue({ slug: 'kart-laboratuvari', workspace_url: '/s/kart-laboratuvari/' });
  const navigate = vi.fn();
  render(<CompanyDirectory legacyAvailable={false} navigate={navigate}/>);

  fireEvent.click(screen.getByRole('button', { name: 'Şirket oluştur' }));
  fireEvent.change(screen.getByLabelText('Şirket adı'), { target: { value: 'Kart Laboratuvarı' } });
  fireEvent.change(screen.getByLabelText('Ad soyad'), { target: { value: 'Ada Yılmaz' } });
  fireEvent.change(screen.getByLabelText('E-posta'), { target: { value: 'ada@example.test' } });
  fireEvent.change(screen.getByLabelText('Parola'), { target: { value: 'demo-password' } });
  fireEvent.click(screen.getByRole('button', { name: 'Şirketi oluştur' }));

  expect(api).toHaveBeenCalledWith('/companies', {
    method: 'POST',
    body: JSON.stringify({ workspace_name: 'Kart Laboratuvarı', name: 'Ada Yılmaz', email: 'ada@example.test', password: 'demo-password' }),
  });
  await waitFor(() => expect(navigate).toHaveBeenCalledWith('/s/kart-laboratuvari/'));
});

it('rejects an invalid company code before navigating', () => {
  const navigate = vi.fn();
  render(<CompanyDirectory legacyAvailable={false} navigate={navigate}/>);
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
  render(<CompanyDirectory legacyAvailable={false} navigate={navigate}/>);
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
