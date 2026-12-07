import { useEffect, useRef, useState, type FormEvent } from 'react';
import { api, ApiError } from './api';
import { CopyValue } from './AgentInstallation';
import { rememberLoginEmail } from './loginEmail';
import { Icon, Logo } from './visuals';
import './login.css';
import './companyDirectory.css';

type CompanyDirectoryProps = {
  navigate?: (url: string) => void;
  invitation?: string;
  signupDisabled?: boolean;
};
type WorkspaceLocation = { slug: string; workspace_url: string };

function workspacePath(code: string) {
  return typeof code === 'string' && code.length <= 63 && /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(code)
    ? `/s/${code}/`
    : null;
}

function registrationError(error: unknown) {
  if (error instanceof ApiError) {
    if (error.status === 409) return error.message;
    if (error.status === 422) return 'Şirket ve yönetici bilgilerini kontrol et. Parola en az 8 karakter olmalı.';
    if (error.status === 429) return 'Çok fazla kayıt denemesi yapıldı. Bir dakika sonra tekrar dene.';
    if (error.status === 403) return 'Şirket oluşturmak için sitenin HTTPS adresini aç.';
  }
  return 'Şirket oluşturulamadı. Sunucu bağlantısını kontrol edip tekrar dene.';
}

export default function CompanyDirectory({ navigate = url => window.location.assign(url), invitation, signupDisabled }: CompanyDirectoryProps) {
  const [creating, setCreating] = useState(Boolean(invitation));
  const [created, setCreated] = useState<WorkspaceLocation>();
  const [invitedEmail, setInvitedEmail] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const companyName = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (creating && (!invitation || invitedEmail)) companyName.current?.focus();
  }, [creating, invitation, invitedEmail]);

  useEffect(() => {
    if (!invitation) return;
    const abort = new AbortController();
    void api<{ email: string }>('/platform/invitations/details', {
      method: 'POST', body: JSON.stringify({ token: invitation }), signal: abort.signal,
    }).then(({ email }) => {
      if (!abort.signal.aborted) setInvitedEmail(email);
    }).catch(cause => {
      if (abort.signal.aborted) return;
      setError(cause instanceof ApiError && [400, 422].includes(cause.status)
        ? 'Davet geçersiz, kullanılmış veya süresi dolmuş. Site yöneticisinden yeni davet iste.'
        : 'Davet doğrulanamadı. Sayfayı yenileyip tekrar dene.');
    });
    return () => abort.abort();
  }, [invitation]);

  async function openWorkspace(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const fields = new FormData(event.currentTarget);
    const code = String(fields.get('code')).trim().toLowerCase();
    const path = workspacePath(code);
    if (!path) {
      setError('Geçerli bir şirket kodu gir. Kod harf, rakam ve kısa çizgiden oluşur.');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const { slug, workspace_url } = await api<WorkspaceLocation>(`/companies/${code}`);
      if (slug !== code || workspace_url !== path) throw new Error('Invalid workspace address');
      navigate(path);
    } catch (cause) {
      setError(cause instanceof ApiError && cause.status === 404
        ? 'Bu şirket koduyla bir çalışma alanı bulunamadı. Kodu kontrol edip tekrar dene.'
        : 'Çalışma alanı doğrulanamadı. Sunucu bağlantısını kontrol edip tekrar dene.');
    } finally {
      setBusy(false);
    }
  }

  async function createCompany(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || (invitation && !invitedEmail)) return;
    const fields = new FormData(event.currentTarget);
    const code = String(fields.get('workspace_code')).trim().toLowerCase();
    const email = (invitedEmail ?? String(fields.get('email')).trim()).toLowerCase();
    if (!workspacePath(code)) {
      setError('Geçerli bir şirket kodu gir. Kod a-z, rakam ve kısa çizgiden oluşur.');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const path = invitation ? '/platform/invitations/accept' : '/companies';
      const { slug, workspace_url } = await api<WorkspaceLocation>(path, {
        method: 'POST',
        body: JSON.stringify({
          workspace_name: String(fields.get('workspace_name')).trim(),
          workspace_code: code,
          name: String(fields.get('full_name')).trim(),
          email,
          password: String(fields.get('password')),
          ...(invitation ? { token: invitation } : {}),
        }),
      });
      const destination = workspacePath(slug);
      if (!destination || destination !== workspace_url) throw new Error('Invalid workspace address');
      rememberLoginEmail(destination, email);
      if (invitation) {
        window.history.replaceState(null, '', window.location.pathname + window.location.search);
        setCreated({ slug, workspace_url: destination });
      } else {
        navigate(destination);
      }
    } catch (cause) {
      setError(invitation && cause instanceof ApiError && cause.status === 400
        ? 'Davet geçersiz, kullanılmış veya süresi dolmuş. Site yöneticisinden yeni davet iste.'
        : registrationError(cause));
    } finally {
      setBusy(false);
    }
  }

  function changeMode(next: boolean) {
    setCreating(next);
    setError('');
  }

  return <div className="entry-page company-entry">
    <header className="entry-header">
      <div className="entry-header-inner"><span className="entry-brand"><Logo/>VirtualDevice</span></div>
    </header>
    <main className="entry-main">
      <div className="entry-intro">
        <h1>Şirket çalışma alanları</h1>
        <p>Ekibinle USB kartlarını tek bir panelde izle, kontrol et ve yönet.</p>
        <img className="entry-photo" src="/lab-bench.webp" width="1080" height="720" alt=""/>
      </div>
      <div className="entry-options">
        {error && <p className="entry-message entry-error" role="alert"><Icon name="info" size={18}/>{error}</p>}
        {created ? <section className="entry-account" aria-labelledby="company-ready-title">
          <h2 id="company-ready-title">Şirketin hazır</h2>
          <p className="company-entry-help">Bu kodla şirketinin giriş ekranını açabilirsin.</p>
          <CopyValue label="Şirket kodu" value={created.slug} buttonLabel="Şirket kodunu kopyala"/>
          <a className="entry-action entry-primary" href={created.workspace_url}>Giriş ekranına geç<Icon name="arrow" size={17}/></a>
        </section> : creating ? <section className="entry-account" aria-labelledby="company-create-title">
          <h2 id="company-create-title">Şirket oluştur</h2>
          {(!invitation || invitedEmail) && <p className="company-entry-help">{invitation
            ? 'Davet e-postanla şirket yöneticisi olarak giriş yapacaksın.'
            : 'İlk hesap şirket yöneticisi olur. Ekip üyelerini panelden davet edebilirsin.'}</p>}
          {invitation && !invitedEmail ? !error && <p role="status">Davet doğrulanıyor…</p> : <form className="entry-fields" onSubmit={createCompany}>
            <label>Şirket adı<input ref={companyName} name="workspace_name" autoComplete="organization" maxLength={128} required disabled={busy}/></label>
            <div className="company-entry-field">
              <label>Şirket kodu<input name="workspace_code" autoCapitalize="none" spellCheck={false} maxLength={63} placeholder="robotik-ekibi" required disabled={busy} aria-describedby="new-company-code-hint"/></label>
              <span className="company-entry-hint" id="new-company-code-hint">Ekibin girişte bu kodu kullanır. a-z, rakam ve kısa çizgi kullanabilirsin.</span>
            </div>
            <label>Ad soyad<input name="full_name" autoComplete="name" maxLength={128} required disabled={busy}/></label>
            {invitation ? <label>E-posta<input type="email" name="email" autoComplete="username" value={invitedEmail} readOnly/></label>
              : <label>E-posta<input type="email" name="email" autoComplete="username" autoCapitalize="none" spellCheck={false} maxLength={254} required disabled={busy}/></label>}
            <div className="company-entry-field">
              <label>Parola<input type="password" name="password" autoComplete="new-password" minLength={8} maxLength={1024} required disabled={busy} aria-describedby="company-password-hint"/></label>
              <span className="company-entry-hint" id="company-password-hint">En az 8 karakter</span>
            </div>
            <button className="entry-action entry-primary" type="submit" disabled={busy}>
              {busy ? 'Şirket oluşturuluyor…' : 'Şirketi oluştur'}<Icon name="arrow" size={17}/>
            </button>
          </form>}
          {invitation ? <a className="entry-action entry-viewer company-entry-back" href="/">Çalışma alanı girişine dön</a>
            : <button className="entry-action entry-viewer company-entry-back" type="button" onClick={() => changeMode(false)} disabled={busy}>Çalışma alanı girişine dön</button>}
        </section> : <>
          <section className="entry-account" aria-labelledby="company-find-title">
            <h2 id="company-find-title">Şirketine giriş yap</h2>
            <form className="entry-fields" onSubmit={openWorkspace}>
              <div className="company-entry-field">
                <label>Şirket kodu<input name="code" autoCapitalize="none" spellCheck={false} maxLength={63} required disabled={busy} aria-describedby="company-code-hint"/></label>
                <span className="company-entry-hint" id="company-code-hint">Şirket yöneticisinin paylaştığı kodu gir.</span>
              </div>
              <button className="entry-action entry-primary" type="submit" disabled={busy}>
                {busy ? 'Çalışma alanı aranıyor…' : 'Çalışma alanını aç'}<Icon name="arrow" size={17}/>
              </button>
            </form>
          </section>
          {!signupDisabled && import.meta.env.VITE_COMPANY_SIGNUP !== 'false' && <section className="entry-demo" aria-labelledby="company-new-title">
            <h2 id="company-new-title">Yeni bir ekip mi kuruyorsun?</h2>
            <button className="entry-action entry-secondary company-entry-create" type="button" onClick={() => changeMode(true)} disabled={busy}>Şirket oluştur<Icon name="arrow" size={16}/></button>
          </section>}
        </>}
      </div>
    </main>
  </div>;
}
