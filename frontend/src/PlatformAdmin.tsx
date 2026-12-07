import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { api, ApiError } from './api';
import { CopyValue } from './AgentInstallation';
import { Logo } from './visuals';
import './platformAdmin.css';

type Admin = { email: string };
type Company = { code: string; name: string; owner_email: string | null; workspace_url: string; can_delete: boolean };
type Invite = {
  id: string;
  email: string;
  expires_at: string;
  status: 'pending' | 'accepted' | 'expired' | 'revoked';
  company_name?: string;
  company_code?: string;
};
type NewInvite = { id: string; invitation_url: string };

const statusLabel = { pending: 'Bekliyor', accepted: 'Kullanıldı', expired: 'Süresi doldu', revoked: 'İptal edildi' };
const formatDate = (value: string) => new Date(value).toLocaleString('tr-TR', { dateStyle: 'medium', timeStyle: 'short' });

export default function PlatformAdmin() {
  const [admin, setAdmin] = useState<Admin | null>();
  const [invites, setInvites] = useState<Invite[]>();
  const [companies, setCompanies] = useState<Company[]>();
  const [latest, setLatest] = useState<NewInvite>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const reset = useCallback(() => {
    setAdmin(null);
    setInvites(undefined);
    setCompanies(undefined);
    setLatest(undefined);
  }, []);

  const reportError = useCallback((cause: unknown) => {
    if (cause instanceof ApiError && cause.status === 401) reset();
    setError(cause instanceof Error ? cause.message : 'İşlem tamamlanamadı.');
  }, [reset]);

  const loadInvites = useCallback(async (signal?: AbortSignal) => {
    try {
      const result = await api<{ invitations: Invite[] }>('/platform/invitations', { signal });
      if (!signal?.aborted) setInvites(result.invitations);
    } catch (cause) {
      if (!signal?.aborted) reportError(cause);
    }
  }, [reportError]);

  const loadCompanies = useCallback(async (signal?: AbortSignal) => {
    try {
      const result = await api<{ companies: Company[] }>('/platform/companies', { signal });
      if (!signal?.aborted) setCompanies(result.companies);
    } catch (cause) {
      if (!signal?.aborted) reportError(cause);
    }
  }, [reportError]);

  useEffect(() => {
    const abort = new AbortController();
    void api<Admin>('/platform/session', { signal: abort.signal }).then(value => {
      if (!abort.signal.aborted) setAdmin(value);
    }).catch(cause => {
      if (abort.signal.aborted) return;
      reset();
      if (!(cause instanceof ApiError && cause.status === 401)) reportError(cause);
    });
    return () => abort.abort();
  }, [reportError, reset]);

  useEffect(() => {
    if (!admin) return;
    const abort = new AbortController();
    void loadInvites(abort.signal);
    void loadCompanies(abort.signal);
    return () => abort.abort();
  }, [admin, loadInvites, loadCompanies]);

  async function action(work: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError('');
    try { await work() } catch (cause) { reportError(cause) } finally { setBusy(false) }
  }

  function login(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    void action(async () => {
      const account = await api<Admin>('/platform/login', { method: 'POST', body: JSON.stringify({
        email: String(fields.get('email')), password: String(fields.get('password')),
      }) });
      setAdmin(account);
    });
  }

  function issue(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const email = new FormData(form).get('email');
    void action(async () => {
      setLatest(undefined);
      const issued = await api<NewInvite>('/platform/invitations', { method: 'POST', body: JSON.stringify({ email }) });
      setLatest(issued);
      form.reset();
      await loadInvites();
    });
  }

  function revoke(id: string) {
    void action(async () => {
      await api(`/platform/invitations/${encodeURIComponent(id)}`, { method: 'DELETE', allowNoContent: true });
      setLatest(value => value?.id === id ? undefined : value);
      await loadInvites();
    });
  }

  function deleteInvite(invite: Invite) {
    const effect = invite.status === 'pending' ? ' Davet bağlantısı da geçersiz olacak.' : '';
    if (!window.confirm(`${invite.email} adresine ait davet kaydı silinsin mi?${effect}`)) return;
    void action(async () => {
      await api(`/platform/invitations/${encodeURIComponent(invite.id)}/record`, { method: 'DELETE', allowNoContent: true });
      setLatest(value => value?.id === invite.id ? undefined : value);
      await loadInvites();
    });
  }

  function deleteCompany(company: Company) {
    if (!window.confirm(`${company.name} (${company.code}) silinsin mi? Üyelerin ve Agent’ların erişimi kapanacak. Şirket verileri sunucuda saklanacak.`)) return;
    void action(async () => {
      await api(`/platform/companies/${encodeURIComponent(company.code)}`, { method: 'DELETE', allowNoContent: true });
      await loadCompanies();
    });
  }

  return <div className="entry-page platform-admin-page">
    <header className="entry-header"><div className="entry-header-inner">
      <a className="entry-brand" href="/"><Logo/>VirtualDevice</a>
      {admin && <button className="entry-action entry-secondary" type="button" disabled={busy} onClick={() => void action(async () => {
        await api('/platform/logout', { method: 'POST', allowNoContent: true });
        reset();
      })}>Çıkış yap</button>}
    </div></header>
    <main className="platform-admin-main">
      <h1>Site yönetimi</h1>
      {error && <p className="entry-message entry-error" role="alert">{error}</p>}
      {admin === undefined ? <p role="status">Oturum kontrol ediliyor…</p> : !admin ?
        <form className="entry-account entry-fields platform-admin-login" onSubmit={login}>
          <label>E-posta<input name="email" type="email" autoComplete="username" maxLength={254} required disabled={busy}/></label>
          <label>Parola<input name="password" type="password" autoComplete="current-password" maxLength={1024} required disabled={busy}/></label>
          <button type="submit" className="entry-action entry-primary" disabled={busy}>Giriş yap</button>
        </form> : <div className="platform-admin-grid">
          <section className="entry-account platform-companies" aria-labelledby="company-list-title">
            <div className="platform-invitation-heading">
              <h2 id="company-list-title">Kayıtlı şirketler</h2>
              <button type="button" className="text-button" disabled={busy} onClick={() => void action(() => loadCompanies())}>Şirketleri yenile</button>
            </div>
            {!companies ? !error && <p role="status">Şirketler yükleniyor…</p> : companies.length === 0 ? <p>Henüz kayıtlı şirket yok.</p> :
              <ul className="platform-company-list">{companies.map(company => <li key={company.code}>
                <a href={company.workspace_url}>{company.name}</a>
                <span><code>{company.code}</code></span>
                <span>{company.owner_email ?? 'Yönetici e-postası bulunamadı'}</span>
                {company.can_delete && <button type="button" className="text-button platform-delete" disabled={busy} onClick={() => deleteCompany(company)}>Şirketi sil</button>}
              </li>)}</ul>}
          </section>
          <section className="entry-account" aria-labelledby="create-invitation-title">
            <h2 id="create-invitation-title">Şirket kurma daveti</h2>
            <form className="entry-fields" onSubmit={issue}>
              <label>Alıcının e-postası<input name="email" type="email" maxLength={254} required disabled={busy}/></label>
              <button className="entry-action entry-primary" type="submit" disabled={busy}>Davet oluştur</button>
            </form>
            {latest && <div className="platform-invitation-link">
              <CopyValue key={latest.id} label="Şirket davet bağlantısı" value={latest.invitation_url} buttonLabel="Davet bağlantısını kopyala"/>
              <p>Bağlantıyı alıcıya gönder. Davet 24 saat geçerli ve tek kullanımlık.</p>
            </div>}
          </section>
          <section className="entry-account" aria-labelledby="invitation-list-title">
            <div className="platform-invitation-heading">
              <h2 id="invitation-list-title">Davetler</h2>
              <button type="button" className="text-button" disabled={busy} onClick={() => void action(() => loadInvites())}>Yenile</button>
            </div>
            {!invites ? !error && <p role="status">Davetler yükleniyor…</p> : invites.length === 0 ? <p>Henüz davet yok.</p> :
              <ul className="platform-invitation-list">{invites.map(invite => <li key={invite.id}>
                <strong>{invite.email}</strong>
                <span>{statusLabel[invite.status]}{invite.status === 'pending' && ` · ${formatDate(invite.expires_at)}`}</span>
                {invite.company_code && <span>{invite.company_name} · <code>{invite.company_code}</code></span>}
                <div className="platform-invite-actions">
                  {invite.status === 'pending' && <button type="button" className="text-button" disabled={busy} onClick={() => revoke(invite.id)}>Daveti iptal et</button>}
                  <button type="button" className="text-button platform-delete" disabled={busy} onClick={() => deleteInvite(invite)}>Daveti sil</button>
                </div>
              </li>)}</ul>}
          </section>
        </div>}
    </main>
  </div>;
}
