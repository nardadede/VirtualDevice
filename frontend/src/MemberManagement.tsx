import { useEffect, useId, useState, type FormEvent } from 'react';
import { CopyValue } from './AgentInstallation';
import { ApiError } from './api';
import type { User } from './model';
import { Icon } from './visuals';
import type { Lab } from './Workspace';
import './memberManagement.css';

type Role = User['role'];
type MemberDraft = { name: string; email: string; role: Role };
type Member = MemberDraft & { id: string; invitation_pending: boolean; disabled: boolean };
type Invitation = { memberId: string; url: string };
type Props = { request: Lab['request'] };

const emptyDraft: MemberDraft = { name: '', email: '', role: 'viewer' };
const roleLabels = { viewer: 'İzleyici', operator: 'Operatör' };

function RoleOptions() {
  return <>
    <option value="viewer">{roleLabels.viewer}</option>
    <option value="operator">{roleLabels.operator}</option>
  </>;
}

function memberError(cause: unknown, fallback: string) {
  if (cause instanceof ApiError) {
    if (cause.status === 403) return 'Bu işlem için yönetici yetkisi gerekir.';
    if (cause.status === 404) return 'Üye bulunamadı. Listeyi yenile ve tekrar dene.';
    if (cause.status === 429) return 'Çok fazla istek gönderildi. Biraz bekleyip tekrar dene.';
  }
  return fallback;
}

function MemberRow({ member, invitation, busy, onRole, onReissue }: {
  member: Member;
  invitation?: string;
  busy: boolean;
  onRole: (role: Role) => Promise<boolean>;
  onReissue: () => void;
}) {
  const [draftRole, setDraftRole] = useState<Role>();
  const role = draftRole ?? member.role;
  const status = member.disabled ? 'Devre dışı' : member.invitation_pending ? 'Davet bekliyor' : 'Aktif';

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!busy && role !== member.role && await onRole(role)) setDraftRole(undefined);
  }

  return <li className="member-row">
    <div className="member-identity">
      <strong>{member.name}</strong>
      <span>{member.email}</span>
    </div>
    <p className={member.disabled || member.invitation_pending ? 'member-status' : 'member-status active'}>{status}</p>
    {member.disabled ? <p className="member-status">{roleLabels[member.role]}</p> :
      <form className="member-actions" onSubmit={event => void submit(event)}>
        <select aria-label={`${member.email} rolü`} value={role} onChange={event => setDraftRole(event.target.value as Role)} disabled={busy}>
          <RoleOptions/>
        </select>
        <button type="submit" className="button secondary" disabled={busy || role === member.role}>Rolü kaydet</button>
        {member.invitation_pending && <button type="button" className="text-button" onClick={onReissue} disabled={busy}>Yeni davet oluştur</button>}
      </form>}
    {invitation && member.invitation_pending && !member.disabled && <div className="member-invitation">
      <p>Bağlantıyı üyeyle paylaş. Üye bağlantıyı açınca kendi parolasını belirler.</p>
      <CopyValue key={invitation} label="Davet bağlantısı" value={invitation} buttonLabel="Davet bağlantısını kopyala"/>
    </div>}
  </li>;
}

function Members({ request }: Props) {
  const roleHelpId = useId();
  const [members, setMembers] = useState<Member[]>([]);
  const [draft, setDraft] = useState(emptyDraft);
  const [loading, setLoading] = useState(true);
  const [attempt, setAttempt] = useState(0);
  const [listError, setListError] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [invitation, setInvitation] = useState<Invitation>();

  useEffect(() => {
    const pending = new AbortController();
    void request<{ members: Member[] }>('/members', { signal: pending.signal }).then(result => {
      if (!pending.signal.aborted) setMembers(result.members);
    }).catch(cause => {
      if (!pending.signal.aborted) setListError(memberError(cause, 'Üyeler yüklenemedi.'));
    }).finally(() => {
      if (!pending.signal.aborted) setLoading(false);
    });
    return () => pending.abort();
  }, [request, attempt]);

  function reload() {
    setLoading(true);
    setListError('');
    setAttempt(current => current + 1);
  }

  async function run(action: () => Promise<void>, fallback: string) {
    if (busy || loading) return false;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await action();
      return true;
    } catch (cause) {
      setError(memberError(cause, fallback));
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function add(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const name = draft.name.trim();
    if (!name) {
      setError('Üyenin adını ve soyadını gir.');
      return;
    }
    await run(async () => {
      const result = await request<{ member: Member; invitation_url: string }>('/members', {
        method: 'POST', body: JSON.stringify({ name, email: draft.email.trim(), role: draft.role }),
      });
      setMembers(current => [result.member, ...current]);
      setInvitation({ memberId: result.member.id, url: result.invitation_url });
      setDraft(emptyDraft);
      setNotice('Üye eklendi. Davet bağlantısı hazır.');
    }, 'Üye eklenemedi. E-posta adresini kontrol edip tekrar dene.');
  }

  function changeRole(member: Member, role: Role) {
    return run(async () => {
      const result = await request<{ member: Member }>(`/members/${encodeURIComponent(member.id)}/role`, {
        method: 'PATCH', body: JSON.stringify({ role }),
      });
      setMembers(current => current.map(row => row.id === member.id ? result.member : row));
      setNotice('Üyenin rolü güncellendi.');
    }, 'Üyenin rolü güncellenemedi.');
  }

  function reissue(member: Member) {
    return run(async () => {
      const result = await request<{ invitation_url: string }>(`/members/${encodeURIComponent(member.id)}/invitation`, {
        method: 'POST',
      });
      setInvitation({ memberId: member.id, url: result.invitation_url });
      setNotice('Yeni davet bağlantısı hazır.');
    }, 'Yeni davet bağlantısı oluşturulamadı.');
  }

  return <div className="members-settings">
    <form className="member-add" onSubmit={event => void add(event)}>
      <fieldset disabled={busy || loading}>
        <legend>Yeni üye</legend>
        <label>Ad soyad<input autoComplete="off" maxLength={128} required value={draft.name}
          onChange={event => setDraft({ ...draft, name: event.target.value })}/></label>
        <label>E-posta<input type="email" autoComplete="off" maxLength={254} required value={draft.email}
          onChange={event => setDraft({ ...draft, email: event.target.value })}/></label>
        <label>Rol<select value={draft.role} aria-describedby={roleHelpId}
          onChange={event => setDraft({ ...draft, role: event.target.value as Role })}>
          <RoleOptions/>
        </select></label>
        <p className="member-status" id={roleHelpId}>{draft.role === 'operator'
          ? 'Operatör yetki verilen kartları izler ve kontrol eder.' : 'İzleyici yetki verilen kartların çıktısını takip eder.'}</p>
        <button type="submit" className="button primary">Üye ekle</button>
      </fieldset>
    </form>
    <div className="member-list-header">
      <h3>Üye listesi</h3>
      <button type="button" className="text-button" onClick={reload} disabled={busy || loading}>Listeyi yenile</button>
    </div>
    {notice && <p className="member-notice" role="status">{notice}</p>}
    {error && <p className="member-error" role="alert">{error}</p>}
    {listError && <p className="member-error" role="alert">{listError}</p>}
    {loading ? <p role="status" className="member-status">Üyeler yükleniyor…</p> :
      !listError && members.length === 0 && <p className="member-status">Henüz ekip üyesi yok.</p>}
    {members.length > 0 && <ul className="member-list">{members.map(member =>
      <MemberRow key={member.id} member={member} busy={busy || loading}
        invitation={invitation?.memberId === member.id ? invitation.url : undefined}
        onRole={role => changeRole(member, role)} onReissue={() => void reissue(member)}/>)}</ul>}
  </div>;
}

export default function MemberManagement({ request }: Props) {
  const [open, setOpen] = useState(false);
  const contentId = useId();
  return <section className="member-management guide-panel" aria-label="Üye yönetimi">
    <button type="button" className="button secondary" aria-expanded={open} aria-controls={contentId} onClick={() => setOpen(value => !value)}>
      <Icon name="user" size={16}/>Ekip üyeleri
    </button>
    <div id={contentId} hidden={!open}>{open && <Members request={request}/>}</div>
  </section>;
}
