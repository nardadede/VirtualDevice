import { useEffect, useId, useState, type FormEvent } from 'react';
import type { User } from './model';
import type { Lab } from './Workspace';
import { Icon } from './visuals';
import './access.css';

type Grant = { device_id: string; role: User['role'] };
type Policy = { restricted: boolean; grants: Grant[] };
type Account = Pick<User, 'id' | 'name' | 'email' | 'role'> & Policy;
type AccessLab = Pick<Lab, 'agents' | 'devices' | 'request'>;

function PolicyFields({ account, lab, busy, setBusy, onSaved }: {
  account: Account;
  lab: AccessLab;
  busy: boolean;
  setBusy: (busy: boolean) => void;
  onSaved: (account: Account) => void;
}) {
  const scopeGroup = useId();
  const [draft, setDraft] = useState<Policy>(account);
  const [confirmEmpty, setConfirmEmpty] = useState(false);
  const [error, setError] = useState('');
  const selected = new Map(draft.grants.map(grant => [grant.device_id, grant.role]));
  const computerNames = new Map(lab.agents.map(agent => [agent.id, agent.name]));
  const cards = lab.devices.map(card => ({ id: card.id, name: card.name,
    detail: `${computerNames.get(card.agent_id) ?? card.agent_id} · ${card.board} · ${card.port} · ${card.online ? 'Çevrimiçi' : 'Çevrimdışı'}` }));
  const knownIds = new Set(cards.map(card => card.id));
  for (const { device_id } of draft.grants) {
    if (!knownIds.has(device_id)) cards.push({ id: device_id, name: device_id, detail: 'Kart bilgisi henüz alınamadı' });
  }
  const changed = draft.restricted !== account.restricted || (draft.restricted && (
    selected.size !== account.grants.length || account.grants.some(grant => selected.get(grant.device_id) !== grant.role)
  ));

  function update(next: Policy) {
    setDraft(next);
    setConfirmEmpty(false);
    setError('');
  }

  async function save() {
    setBusy(true);
    setError('');
    try {
      const { user } = await lab.request<{ user: Account }>(`/card-access/${encodeURIComponent(account.id)}`, {
        method: 'PUT', body: JSON.stringify({ restricted: draft.restricted, grants: draft.restricted ? draft.grants : [] }),
      });
      update(user);
      onSaved(user);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Kart erişimi kaydedilemedi.');
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!changed || busy) return;
    if (draft.restricted && selected.size === 0) setConfirmEmpty(true);
    else void save();
  }

  return <form className="access-policy" onSubmit={submit}>
    <fieldset className="access-scope" disabled={busy}>
      <legend>Kart kapsamı</legend>
      <label><input type="radio" name={scopeGroup} checked={!draft.restricted} onChange={() => update({ ...draft, restricted: false })}/>Tüm kartlar</label>
      <label><input type="radio" name={scopeGroup} checked={draft.restricted} onChange={() => update({ ...draft, restricted: true })}/>Yalnızca seçilen kartlar</label>
      <p className="access-help">{draft.restricted
        ? 'Her kart için bir yetki seç. Yeni kartlar, yetki verilince bu hesaba görünür.'
        : `Bu hesap yeni kartlar dahil tüm kartlara ${account.role === 'operator' ? 'operatör' : 'izleyici'} olarak erişebilir.`}</p>
    </fieldset>
    {draft.restricted && <>
      {cards.length > 0 ? <ul className="access-card-list">{cards.map(card => <li key={card.id}>
        <label><span><strong>{card.name}</strong><small>{card.detail}</small></span>
          <select aria-label={`${card.name} · ${card.detail} erişimi`} value={selected.get(card.id) ?? ''} disabled={busy} onChange={event => {
            const role = event.target.value as Grant['role'] | '';
            const grants = draft.grants.filter(grant => grant.device_id !== card.id);
            if (role) grants.push({ device_id: card.id, role });
            update({ ...draft, grants });
          }}>
            <option value="">Erişim yok</option><option value="viewer">İzleme</option>
            {account.role === 'operator' && <option value="operator">İzleme ve kontrol</option>}
          </select>
        </label>
      </li>)}</ul> : <p className="access-help">Henüz kayıtlı kart yok.</p>}
      <p className="access-help">{selected.size} kart için erişim · {cards.length - selected.size} kart bu hesaba kapalı</p>
    </>}
    {error && <p className="access-error" role="alert">{error}</p>}
    <div className="access-actions">
      <button type="submit" className="button primary" disabled={busy || !changed || confirmEmpty}>{busy ? 'Kaydediliyor…' : 'Yetkileri kaydet'}</button>
      {changed && <button type="button" className="button secondary" disabled={busy} onClick={() => update(account)}>Değişiklikleri sıfırla</button>}
    </div>
    {confirmEmpty && <div className="access-confirm" role="group" aria-label="Kart erişimini kaldırmayı onayla">
      <p>{account.name} hiçbir kartı göremeyecek. Daha sonra belirli kartlara yeniden yetki verebilirsin.</p>
      <div className="access-actions"><button type="button" className="button danger" disabled={busy} onClick={() => void save()}>Tüm kart erişimini kaldır</button>
        <button type="button" className="button secondary" disabled={busy} onClick={() => setConfirmEmpty(false)}>Vazgeç</button></div>
    </div>}
  </form>;
}

function AccessSettings({ lab }: { lab: AccessLab }) {
  const [accounts, setAccounts] = useState<Account[] | null>(null);
  const [selectedId, setSelectedId] = useState('');
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const { request } = lab;
  useEffect(() => {
    const pending = new AbortController();
    void request<{ users: Account[] }>('/card-access', { signal: pending.signal }).then(({ users }) => {
      if (!pending.signal.aborted) setAccounts(users);
    }).catch(cause => {
      if (!pending.signal.aborted) setError(cause instanceof Error ? cause.message : 'Kullanıcı hesapları alınamadı.');
    });
    return () => pending.abort();
  }, [request, attempt]);

  if (error) return <div className="access-policy"><p className="access-error" role="alert">{error}</p>
    <button type="button" className="button secondary" onClick={() => { setError(''); setAttempt(value => value + 1) }}>Tekrar dene</button></div>;
  if (!accounts) return <p className="access-policy" role="status">Kullanıcı hesapları yükleniyor…</p>;
  if (accounts.length === 0) return <p className="access-policy">Düzenlenebilecek hesap yok. Bir izleyici veya operatör hesabı sunucuda oluşturulduğunda burada görünür.</p>;
  const account = accounts.find(item => item.id === selectedId);
  return <div className="access-settings">
    <label className="access-account">Hesap<select value={selectedId} disabled={busy} onChange={event => { setSelectedId(event.target.value); setNotice('') }}>
      <option value="">Hesap seç</option>
      {accounts.map(item => <option key={item.id} value={item.id}>{item.name} · {item.email} · {item.role === 'operator' ? 'Operatör' : 'İzleyici'}</option>)}
    </select></label>
    {account && <PolicyFields key={account.id} account={account} lab={lab} busy={busy} setBusy={setBusy} onSaved={updated => {
      setAccounts(previous => previous?.map(item => item.id === updated.id ? updated : item) ?? null);
      setNotice('Kart erişimi güncellendi.');
    }}/>}
    {notice && <p className="access-notice" role="status">{notice}</p>}
  </div>;
}

export default function CardAccess({ lab }: { lab: AccessLab }) {
  const [open, setOpen] = useState(false);
  const contentId = useId();
  return <section className="card-access guide-panel" aria-label="Kart erişimi yönetimi">
    <button type="button" className="button secondary" aria-expanded={open} aria-controls={contentId} onClick={() => setOpen(value => !value)}>
      <Icon name="lock" size={16}/>Kart erişimi
    </button>
    <div id={contentId} hidden={!open}>{open && <AccessSettings lab={lab}/>}</div>
  </section>;
}
