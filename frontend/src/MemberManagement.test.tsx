// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import MemberManagement from './MemberManagement';

const member = {
  id: 'member/a', name: 'Ekip Üyesi', email: 'ekip@example.test', role: 'viewer',
  invitation_pending: true, disabled: false,
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it('creates a member with the selected role and lets the administrator copy the invitation', async () => {
  const invitation = 'https://lab.example.test/#invite=first';
  const request = vi.fn().mockResolvedValueOnce({ members: [] })
    .mockResolvedValueOnce({ member: { ...member, role: 'operator' }, invitation_url: invitation });
  const writeText = vi.fn().mockResolvedValue(undefined);
  const onAccountsChanged = vi.fn();
  vi.stubGlobal('navigator', { clipboard: { writeText } });
  render(<MemberManagement request={request} onAccountsChanged={onAccountsChanged}/>);

  await screen.findByText('Henüz ekip üyesi yok.');
  fireEvent.change(screen.getByLabelText('Ad soyad'), { target: { value: ' Ekip Üyesi ' } });
  fireEvent.change(screen.getByLabelText('E-posta'), { target: { value: member.email } });
  fireEvent.change(screen.getByLabelText('Rol'), { target: { value: 'operator' } });
  fireEvent.click(screen.getByRole('button', { name: 'Üye ekle' }));

  expect(request).toHaveBeenLastCalledWith('/members', {
    method: 'POST', body: JSON.stringify({ name: member.name, email: member.email, role: 'operator' }),
  });
  expect(await screen.findByText(invitation)).toBeDefined();
  expect(onAccountsChanged).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByRole('button', { name: 'Davet bağlantısını kopyala' }));
  expect(writeText).toHaveBeenCalledWith(invitation);
  expect(await screen.findByText('Davet bağlantısı kopyalandı.')).toBeDefined();
  expect(screen.getByText('Davet bekliyor')).toBeDefined();
});

it('changes a selected role and reissues a pending invitation', async () => {
  const invitation = 'https://lab.example.test/#invite=renewed';
  const request = vi.fn().mockResolvedValueOnce({ members: [member] })
    .mockResolvedValueOnce({ member: { ...member, role: 'operator' } })
    .mockResolvedValueOnce({ invitation_url: invitation });
  render(<MemberManagement request={request}/>);
  const row = within(await screen.findByRole('listitem'));
  const role = row.getByRole<HTMLSelectElement>('combobox', { name: `${member.email} rolü` });
  const save = row.getByRole<HTMLButtonElement>('button', { name: 'Rolü kaydet' });

  expect(save.disabled).toBe(true);
  fireEvent.change(role, { target: { value: 'operator' } });
  fireEvent.click(save);
  expect(request).toHaveBeenLastCalledWith('/members/member%2Fa/role', {
    method: 'PATCH', body: JSON.stringify({ role: 'operator' }),
  });
  expect(await screen.findByText('Üyenin rolü güncellendi.')).toBeDefined();
  expect(role.value).toBe('operator');
  expect(save.disabled).toBe(true);

  fireEvent.click(row.getByRole('button', { name: 'Yeni davet oluştur' }));
  expect(request).toHaveBeenLastCalledWith('/members/member%2Fa/invitation', { method: 'POST' });
  expect(await screen.findByText(invitation)).toBeDefined();
});

it('shows statuses without offering an invitation for active or disabled members', async () => {
  const request = vi.fn().mockResolvedValue({ members: [
    { ...member, invitation_pending: false },
    { ...member, id: 'disabled', email: 'kapali@example.test', disabled: true },
  ] });
  render(<MemberManagement request={request}/>);

  expect(await screen.findByText('Aktif')).toBeDefined();
  expect(screen.getByText('Devre dışı')).toBeDefined();
  expect(screen.queryByRole('button', { name: 'Yeni davet oluştur' })).toBeNull();
  expect(screen.queryByRole('combobox', { name: 'kapali@example.test rolü' })).toBeNull();
});
