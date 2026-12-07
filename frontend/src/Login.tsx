import { useState, type FormEvent } from 'react';
import { api, ApiError, workspacePrefix } from './api';
import { clearLoginEmail, readLoginEmail } from './loginEmail';
import type { User } from './model';
import { Icon, Logo } from './visuals';
import './login.css';

type Entry = 'operator' | 'viewer' | 'account' | 'setup' | 'activate';

type Props = {
  demoMode: boolean;
  onLogin: (user: User) => void;
  notice: string;
  workspaceName?: string | null;
  setupAvailable?: boolean;
  invitationToken?: string;
  onCancelInvitation?: () => void;
};

function loginError(error: unknown, entry: Entry) {
  if (entry === 'setup' || entry === 'activate') {
    if (error instanceof ApiError) {
      if (error.status === 429) return 'Çok fazla deneme yapıldı. Bir dakika bekleyip yeniden dene.';
      if (error.status === 400 && entry === 'activate') return 'Davet artık geçerli değil. Yöneticinden yeni bir bağlantı iste.';
      if (error.status === 422) return 'Girdiğin bilgileri kontrol et. Parolan en az 8 karakter olmalı.';
      return error.message;
    }
    return 'Hesap oluşturulamadı. Sunucu bağlantısını kontrol edip yeniden dene.';
  }
  if (error instanceof ApiError) {
    if (error.status === 401) return 'E-posta veya parola hatalı. Bilgilerini kontrol edip yeniden dene.';
    if (error.status === 404 && entry !== 'account') return 'Bu sunucuda demo erişimi kapalı. Hesabınla giriş yapabilirsin.';
    if (error.status === 429) return 'Çok fazla giriş denemesi yapıldı. Biraz bekleyip yeniden dene.';
  }
  return 'Oturum açılamadı. Sunucu bağlantısını kontrol edip yeniden dene.';
}

export default function Login({ demoMode, onLogin, notice, workspaceName, setupAvailable = false,
  invitationToken = '', onCancelInvitation }: Props) {
  const [settingUp, setSettingUp] = useState(false);
  const [company, setCompany] = useState('');
  const [name, setName] = useState('');
  const [email, setEmail] = useState(() => readLoginEmail(workspacePrefix()));
  const [password, setPassword] = useState('');
  const [pending, setPending] = useState<Entry | null>(null);
  const [error, setError] = useState('');
  const entry = invitationToken ? 'activate' : settingUp ? 'setup' : 'account';
  const title = { activate: 'Davetini tamamla', setup: 'Yönetici hesabı oluştur', account: 'Hesabınla giriş yap' }[entry];
  const submitLabel = { activate: 'Parolayı kaydet ve giriş yap', setup: 'Çalışma alanını oluştur', account: 'Giriş yap' }[entry];

  const signIn = async (entry: Entry) => {
    if (pending) return;
    setPending(entry);
    setError('');
    try {
      const credentials = { email: email.trim(), password };
      const { path, body } = {
        account: { path: '/auth/login', body: credentials },
        setup: { path: '/auth/register', body: { workspace_name: company.trim(), name: name.trim(), ...credentials } },
        activate: { path: '/auth/activate', body: { token: invitationToken, password } },
        operator: { path: '/auth/demo', body: { role: 'operator' } },
        viewer: { path: '/auth/demo', body: { role: 'viewer' } },
      }[entry];
      const { user } = await api<{ user: User }>(path, { method: 'POST', body: JSON.stringify(body) });
      if (entry === 'account') clearLoginEmail(workspacePrefix());
      onLogin(user);
    } catch (err) {
      setError(loginError(err, entry));
    } finally {
      setPending(null);
    }
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    void signIn(entry);
  };

  function toggleMode() {
    if (invitationToken) onCancelInvitation?.();
    else setSettingUp(value => !value);
    setPassword('');
    setError('');
  }

  return <div className="entry-page">
    <header className="entry-header"><div className="entry-header-inner">{workspacePrefix()
      ? <a className="entry-brand" href="/" aria-label="VirtualDevice şirket seçimi"><Logo/>VirtualDevice</a>
      : <span className="entry-brand"><Logo/>VirtualDevice</span>}</div></header>
    <main className="entry-main">
      <div className="entry-intro">
        <h1>{workspaceName || 'Kart çalışma alanı'}</h1>
        <p>USB ile bağlı kartın seri çıktısını izle, uzaktan komut gönder ve yazılımını güncelle.</p>
        <img className="entry-photo" src="/lab-bench.webp" width="1080" height="720" alt=""/>
      </div>
      <div className="entry-options">
        {notice && <p className="entry-message" role="status"><Icon name="info" size={18}/>{notice}</p>}
        {error && <p className="entry-message entry-error" role="alert"><Icon name="info" size={18}/>{error}</p>}
        <section className="entry-account" aria-labelledby="entry-account-title">
          <h2 id="entry-account-title">{title}</h2>
          {entry === 'activate' && <p className="entry-account-note">Ekip hesabın için en az 8 karakterli bir parola belirle.</p>}
          <form className="entry-fields" onSubmit={submit}>
            {entry === 'setup' && <>
              <label>Şirket veya ekip adı<input name="workspace" autoComplete="organization" maxLength={128} value={company} onChange={e => setCompany(e.target.value)} required disabled={!!pending}/></label>
              <label>Ad soyad<input name="name" autoComplete="name" maxLength={128} value={name} onChange={e => setName(e.target.value)} required disabled={!!pending}/></label>
            </>}
            {entry !== 'activate' && <label>E-posta<input type="email" name="email" autoComplete="username" autoCapitalize="none" spellCheck={false} maxLength={254} value={email} onChange={e => setEmail(e.target.value)} required disabled={!!pending}/></label>}
            <label>Parola<input type="password" name="password" autoComplete={entry === 'account' ? 'current-password' : 'new-password'} minLength={entry === 'account' ? undefined : 8} maxLength={1024} value={password} onChange={e => setPassword(e.target.value)} required disabled={!!pending}/></label>
            <button className="entry-action entry-primary" type="submit" disabled={!!pending}>
              {pending === entry ? 'İşleniyor…' : submitLabel}<Icon name="arrow" size={17}/>
            </button>
          </form>
          {!demoMode && (setupAvailable || invitationToken) && <button className="entry-action entry-viewer" type="button" onClick={toggleMode} disabled={!!pending}>
            {entry === 'account' ? 'Yönetici hesabı oluştur' : 'Giriş ekranına dön'}
          </button>}
        </section>
        {demoMode && <section className="entry-demo" aria-labelledby="entry-demo-title">
          <h2 id="entry-demo-title">Demoyu dene</h2>
          <p>Sanal karta komut gönderebilir veya izleyici olarak seri çıktıyı takip edebilirsin.</p>
          <div className="entry-demo-actions">
            <button className="entry-action entry-secondary" type="button" disabled={!!pending} onClick={() => void signIn('operator')}>
              {pending === 'operator' ? 'Demo açılıyor…' : 'Demoyu aç'}<Icon name="arrow" size={16}/>
            </button>
            <button className="entry-action entry-viewer" type="button" disabled={!!pending} onClick={() => void signIn('viewer')}>
              {pending === 'viewer' ? 'Açılıyor…' : 'İzleyici olarak aç'}
            </button>
          </div>
        </section>}
      </div>
    </main>
  </div>;
}
