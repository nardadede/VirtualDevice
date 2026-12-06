import { useEffect, useRef, useState, type FormEvent } from 'react';
import { api, ApiError } from './api';
import { Icon, Logo } from './visuals';
import './login.css';
import './companyDirectory.css';

type CompanyDirectoryProps = {
  legacyAvailable: boolean;
  navigate?: (url: string) => void;
};
type WorkspaceLocation = { slug: string; workspace_url: string };

function workspacePath(code: string) {
  return typeof code === 'string' && code.length <= 63 && /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(code)
    ? `/s/${code}/`
    : null;
}

function registrationError(error: unknown) {
  if (error instanceof ApiError) {
    if (error.status === 409) return 'Bu şirket adıyla bir çalışma alanı var. Giriş yapmak için şirket kodunu kullan.';
    if (error.status === 422) return 'Şirket ve yönetici bilgilerini kontrol et. Parola en az 8 karakter olmalı.';
    if (error.status === 429) return 'Çok fazla kayıt denemesi yapıldı. Bir dakika sonra tekrar dene.';
    if (error.status === 403) return 'Şirket oluşturmak için sitenin HTTPS adresini aç.';
  }
  return 'Şirket oluşturulamadı. Sunucu bağlantısını kontrol edip tekrar dene.';
}

export default function CompanyDirectory({ legacyAvailable, navigate = url => window.location.assign(url) }: CompanyDirectoryProps) {
  const [creating, setCreating] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const companyName = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (creating) companyName.current?.focus();
  }, [creating]);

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
    if (busy) return;
    setBusy(true);
    setError('');
    const fields = new FormData(event.currentTarget);
    try {
      const { slug, workspace_url } = await api<WorkspaceLocation>('/companies', {
        method: 'POST',
        body: JSON.stringify({
          workspace_name: String(fields.get('workspace_name')).trim(),
          name: String(fields.get('name')).trim(),
          email: String(fields.get('email')).trim(),
          password: String(fields.get('password')),
        }),
      });
      const path = workspacePath(slug);
      if (!path || path !== workspace_url) throw new Error('Invalid workspace address');
      navigate(path);
    } catch (cause) {
      setError(registrationError(cause));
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
        {creating ? <section className="entry-account" aria-labelledby="company-create-title">
          <h2 id="company-create-title">Şirket oluştur</h2>
          <p className="company-entry-help">İlk hesap şirket yöneticisi olur. Ekip üyelerini panelden davet edebilirsin.</p>
          <form className="entry-fields" onSubmit={createCompany}>
            <label>Şirket adı<input ref={companyName} name="workspace_name" autoComplete="organization" maxLength={128} required disabled={busy}/></label>
            <label>Ad soyad<input name="name" autoComplete="name" maxLength={128} required disabled={busy}/></label>
            <label>E-posta<input type="email" name="email" autoComplete="username" autoCapitalize="none" spellCheck={false} maxLength={254} required disabled={busy}/></label>
            <div className="company-entry-field">
              <label>Parola<input type="password" name="password" autoComplete="new-password" minLength={8} maxLength={1024} required disabled={busy} aria-describedby="company-password-hint"/></label>
              <span className="company-entry-hint" id="company-password-hint">En az 8 karakter</span>
            </div>
            <button className="entry-action entry-primary" type="submit" disabled={busy}>
              {busy ? 'Şirket oluşturuluyor…' : 'Şirketi oluştur'}<Icon name="arrow" size={17}/>
            </button>
          </form>
          <button className="entry-action entry-viewer company-entry-back" type="button" onClick={() => changeMode(false)} disabled={busy}>Çalışma alanı girişine dön</button>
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
            {legacyAvailable && <a className="entry-action entry-viewer company-entry-back" href="/s/yerel/">Mevcut çalışma alanı</a>}
          </section>
          <section className="entry-demo" aria-labelledby="company-new-title">
            <h2 id="company-new-title">Yeni bir ekip mi kuruyorsun?</h2>
            <button className="entry-action entry-secondary company-entry-create" type="button" onClick={() => changeMode(true)} disabled={busy}>Şirket oluştur<Icon name="arrow" size={16}/></button>
          </section>
        </>}
      </div>
    </main>
  </div>;
}
