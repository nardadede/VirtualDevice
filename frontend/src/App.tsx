import { useCallback, useEffect, useRef, useState } from 'react';
import { api, ApiError } from './api';
import type { User } from './model';
import Login from './Login';
import Workspace from './Workspace';
import Inventory, { OfflineCardSummary } from './Inventory';
import { Agents, Help } from './LabPages';
import AgentInstallation, { AgentHandoff, agentHandoffCode } from './AgentInstallation';
import CardAccess from './CardAccess';
import CompanyDirectory from './CompanyDirectory';
import MemberManagement from './MemberManagement';
import ManagedAgentConnection from './ConnectionSettings';
import ActivityPage from './ActivityPage';
import ConnectionWizard from './ConnectionWizard';
import PlatformAdmin from './PlatformAdmin';
import { useLab } from './useLab';
import { Icon, Logo } from './visuals';

const pages = [
  { id: 'lab', title: 'Kartlar', icon: 'agents' },
  { id: 'agents', title: 'Bilgisayarlar', icon: 'devices' },
  { id: 'activity', title: 'İşlem geçmişi', icon: 'activity' },
  { id: 'admin', title: 'Yönetim', icon: 'lock' },
  { id: 'help', title: 'Yardım', icon: 'help' },
] as const;
type Page = typeof pages[number]['id'] | 'wizard';

function Console({ user, demoMode, workspaceName, handoff, onDismissHandoff, onUnauthorized, onLogout }: {
  user: User; demoMode: boolean; workspaceName?: string | null; handoff: string;
  onDismissHandoff: () => void; onUnauthorized: () => void; onLogout: () => Promise<void>;
}) {
  const [boardFilter, setBoardFilter] = useState('connected');
  const lab = useLab(user, onUnauthorized, boardFilter === 'connected');
  const canManageAccess = user.can_manage_access === true;
  const [page, setPage] = useState<Page>('lab');
  const [showConnectionGuide, setShowConnectionGuide] = useState(false);
  const [logoutBusy, setLogoutBusy] = useState(false);
  const [refreshBusy, setRefreshBusy] = useState(false);
  const [accountRevision, setAccountRevision] = useState(0);
  const heading = useRef<HTMLHeadingElement>(null);
  const previousPage = useRef<Page>(page);
  useEffect(() => {
    if (page !== previousPage.current && !(page === 'help' && showConnectionGuide)) heading.current?.focus();
    previousPage.current = page;
  }, [page, showConnectionGuide]);
  const selected = lab.listedDevices.find(device => device.id === lab.selectedId);
  const title = page === 'wizard' ? 'Kart bağlantı sihirbazı' : pages.find(item => item.id === page)!.title;
  const subtitle = page === 'lab' && !lab.loading ? `${lab.listedDevices.filter(device => device.online).length} çevrimiçi · ${lab.listedDevices.length} kart`
    : page === 'agents' && !lab.loading ? `${lab.agents.filter(agent => agent.online).length} bilgisayar bağlı`
    : page === 'wizard' ? 'Kartın takılı olduğu bilgisayarı seç ve bağlantıyı kontrol et.' : '';
  const connectionLabel = { live: 'Canlı bağlantı', connecting: 'Bağlanıyor', reconnecting: 'Yeniden bağlanıyor', offline: 'Bağlantı kesildi' }[lab.connection];
  const role = canManageAccess ? 'Yönetici' : user.role === 'operator' ? 'Operatör' : 'İzleyici';
  const demoUser = user.email === 'operator@demo.local' || user.email === 'viewer@demo.local';
  const openGuide = () => { setShowConnectionGuide(true); setPage('help') };
  const openWizard = () => setPage('wizard');
  const openDevice = (id: string) => {
    setBoardFilter(boardFilter === 'connected' && lab.listedDevices.some(device => device.id === id) ? 'connected' : 'all');
    lab.setSelectedId(id);
    setPage('lab');
  };
  const refresh = async () => {
    setRefreshBusy(true);
    lab.setError('');
    try { await lab.refresh() } catch (err) { lab.setError(err instanceof Error ? err.message : 'Kart listesi yenilenemedi.') } finally { setRefreshBusy(false) }
  };
  return <div className="console-shell">
    <a className="skip-link" href="#main-content">İçeriğe geç</a>
    <header className="console-header"><div className="console-header-inner">
      <a className="console-brand" href="#main-content" aria-label="VirtualDevice ana sayfa" onClick={event => { event.preventDefault(); setPage('lab') }}><Logo/><span>VirtualDevice</span></a>
      <nav className="console-nav" aria-label="Ana menü">{pages.filter(item => item.id !== 'admin' || canManageAccess).map(item =>
        <button type="button" key={item.id} aria-current={page === item.id ? 'page' : undefined} onClick={() => { setShowConnectionGuide(false); setPage(item.id) }}>
          <Icon name={item.icon} size={17}/><span>{item.title}</span></button>)}</nav>
      <div className="console-account">
        <span className={'console-connection ' + (lab.connection === 'live' ? 'connected' : '')} role="status"><span/>{connectionLabel}</span>
        <span className="console-user" title={user.name}>{demoUser ? role : <>{user.name}
          <small className="console-workspace" title={workspaceName ?? undefined}>{role}{workspaceName && ` · ${workspaceName}`}</small></>}</span>
        <button type="button" className="console-signout" aria-label="Çıkış yap" title="Çıkış yap" disabled={logoutBusy} onClick={() => {
          setLogoutBusy(true);
          void onLogout().catch(err => lab.setError(err instanceof Error ? err.message : 'Oturum kapatılamadı.')).finally(() => setLogoutBusy(false));
        }}><Icon name="logout" size={18}/></button>
      </div>
    </div></header>
    <main id="main-content" className="console-main" tabIndex={-1}>
      <div className="console-heading"><div><h1 ref={heading} tabIndex={-1}>{title}</h1>{subtitle && <p>{subtitle}</p>}</div>
        {(page === 'lab' || page === 'agents') && <div className="console-heading-actions">
          {page === 'lab' && <button type="button" className="console-utility refresh" aria-label="Kartları yenile" title="Kartları yenile" disabled={refreshBusy} onClick={() => void refresh()}><Icon name="reset" size={17}/><span>Yenile</span></button>}
          {page === 'agents' && <a className="console-utility tools-jump" href="#computer-tools-title">Bilgisayar bağlantısı</a>}
          <button type="button" className="console-utility setup-utility" aria-label="Kart bağlantı sihirbazı" onClick={openWizard}>
            <Icon name="link" size={16}/><span className="setup-label">Kart bağlantı sihirbazı</span><span className="setup-label-short">Bağlantı sihirbazı</span>
          </button>
        </div>}
      </div>
      {lab.error && <div className="error-box global-error" role="alert"><Icon name="info" size={18}/><span>{lab.error}</span><button className="icon-button" aria-label="Uyarıyı kapat" onClick={() => lab.setError('')}><Icon name="close" size={16}/></button></div>}
      {handoff && !demoMode && <AgentHandoff code={handoff} onDismiss={onDismissHandoff}/>}
      {page === 'lab' ? <div className="console-grid"><Inventory lab={lab} filter={boardFilter} setFilter={setBoardFilter}/>
        {selected ? selected.status === 'offline' && !selected.online
          ? <div key={selected.id} className="offline-workspace">
            <OfflineCardSummary device={selected} onShowAll={boardFilter === 'connected' && lab.eligibleDevices.length > lab.listedDevices.length
              ? () => setBoardFilter('offline') : undefined}/>
            <details className="work-disclosure"><summary>Kart kayıtları ve ayrıntıları</summary>
              <Workspace device={selected} user={user} lab={lab}/>
            </details>
          </div>
          : <Workspace key={selected.id} device={selected} user={user} lab={lab}/> :
          !lab.loading && lab.eligibleDevices.length > 0 ? <section className="console-empty"><Icon name="devices" size={32}/><h2>Bağlı bilgisayarda kart yok</h2>
            <button className="button secondary" onClick={() => setBoardFilter('offline')}>Çevrimdışı kartları göster</button></section> :
          !lab.loading && lab.devices.length > 0 ? <section className="console-empty"><Icon name="agents" size={32}/><h2>Listelenecek kart yok</h2>
            <p>Bu kartlar arşivlenen veya eşleştirmesi kaldırılan bilgisayarlara ait.</p>
            <button className="button secondary" onClick={() => setPage('agents')}>Bilgisayarları aç</button></section> :
          <section className="console-empty"><Icon name="agents" size={32}/><h2>{lab.loading ? 'Kartlar yükleniyor…' : lab.restricted ? 'Erişebildiğin kart yok' : 'İlk kartını bağla'}</h2>
            {!lab.loading && (lab.restricted ? <p>Bu hesaba kart erişimi verildiğinde kartı burada görebilirsin.</p> : <><p>Bir bilgisayarda bağlantı aracını çalıştırınca o bilgisayarın kartları burada görünür.</p><button className="button primary" onClick={openWizard}>İlk kartı bağla<Icon name="arrow" size={16}/></button></>)}</section>}
      </div> : page === 'agents' ? <div className="computers-layout">
        <div className="computer-directory"><Agents lab={lab} canManageAccess={canManageAccess} archive={lab.archive} onOpenDevice={openDevice}/></div>
        <aside className="computer-tools" aria-labelledby="computer-tools-title">
          <h2 id="computer-tools-title" tabIndex={-1}>Bilgisayar bağlantısı</h2>
          {canManageAccess ? <ManagedAgentConnection operator={user.role === 'operator'} request={lab.request}/>
            : <AgentInstallation operator={user.role === 'operator'} request={lab.request}/>}
        </aside>
      </div> : page === 'activity' ? <ActivityPage lab={lab}/> : null}
      {page === 'admin' && canManageAccess && <div className="admin-layout">
        {!demoMode && <MemberManagement request={lab.request} onAccountsChanged={() => setAccountRevision(value => value + 1)}/>}
        <CardAccess lab={lab} accountRevision={accountRevision}/>
      </div>}
      {(page === 'wizard' || (page === 'help' && showConnectionGuide)) && <div hidden={page !== 'wizard'}>
        <ConnectionWizard lab={{ ...lab, devices: lab.eligibleDevices, agents: lab.agents.filter(agent => agent.online || !lab.archive.archivedIds.has(agent.id)) }} user={user} onOpenDevice={openDevice} onOpenGuide={openGuide}/>
      </div>}
      {page === 'help' && <Help showConnection={showConnectionGuide} onOpenWizard={openWizard}/>}
    </main>
  </div>;
}

type SiteMeta = {
  demo_mode: boolean;
  workspace_name?: string | null;
  workspace_setup_available?: boolean;
  company_directory?: boolean;
  platform_admin_enabled?: boolean;
};

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [meta, setMeta] = useState<SiteMeta>({ demo_mode: false });
  const [invitation, setInvitation] = useState(() => /^#uye-daveti=([A-Za-z0-9_-]{43})$/.exec(window.location.hash)?.[1] ?? '');
  const [handoff, setHandoff] = useState(() => agentHandoffCode(window.location.hash));
  const [notice, setNotice] = useState('');
  useEffect(() => {
    const readHandoff = () => setHandoff(agentHandoffCode(window.location.hash));
    window.addEventListener('hashchange', readHandoff);
    return () => window.removeEventListener('hashchange', readHandoff);
  }, []);
  useEffect(() => {
    let alive = true;
    void Promise.allSettled([api<{ user: User }>('/auth/me'), api<SiteMeta>('/meta')]).then(results => {
      if (!alive) return;
      if (results[0].status === 'fulfilled') setUser(results[0].value.user);
      else if (!(results[0].reason instanceof ApiError && results[0].reason.status === 401)) setNotice('Sunucuya ulaşılamadı. Bağlantını kontrol edip tekrar giriş yap.');
      if (results[1].status === 'fulfilled') setMeta(results[1].value);
      setLoading(false);
    });
    return () => { alive = false };
  }, []);
  const unauthorized = useCallback(() => { setUser(null); setNotice('Oturumun sona erdi. Kartlara bağlanmak için tekrar giriş yap.') }, []);
  const logout = useCallback(async () => { await api('/auth/logout', { method: 'POST' }); setUser(null); setNotice('Oturumun kapatıldı ve kontrolündeki kartlar serbest bırakıldı.') }, []);
  function clearInvitation() {
    if (invitation) window.history.replaceState(null, '', window.location.pathname + window.location.search);
    setInvitation('');
  }
  function dismissHandoff() {
    if (agentHandoffCode(window.location.hash)) window.history.replaceState(null, '', window.location.pathname + window.location.search);
    setHandoff('');
  }
  if (loading) return <main className="app-loading"><Logo/><p role="status">Çalışma alanı açılıyor…</p></main>;
  if (meta.company_directory) {
    if (meta.platform_admin_enabled && /^\/site-admin\/?$/.test(window.location.pathname)) return <PlatformAdmin/>;
    const companyInvitation = meta.platform_admin_enabled
      ? /^#sirket-daveti=([A-Za-z0-9_-]{43})$/.exec(window.location.hash)?.[1] : undefined;
    return <CompanyDirectory invitation={companyInvitation} signupDisabled={meta.platform_admin_enabled}/>;
  }
  return user && !invitation
    ? <Console key={user.id} user={user} demoMode={meta.demo_mode} workspaceName={meta.workspace_name}
        handoff={handoff} onDismissHandoff={dismissHandoff} onUnauthorized={unauthorized} onLogout={logout}/>
    : <Login demoMode={meta.demo_mode} workspaceName={meta.workspace_name} setupAvailable={meta.workspace_setup_available}
        invitationToken={invitation} onCancelInvitation={clearInvitation} notice={notice} onLogin={next => {
          clearInvitation();
          setMeta(previous => ({ ...previous, workspace_setup_available: false }));
          setNotice('');
          setUser(next);
        }}/>;
}
