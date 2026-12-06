import { useState } from 'react';
import { categoryNames, createFeed, dayTitle, describeEvent, type Bundle, type Category, type Entry } from './activity';
import { time, type Lab } from './Workspace';
import { Icon } from './visuals';
import './activity.css';

function RoutineGroup({ group }: { group: Bundle }) {
  const entries = group.entries;
  const sessions = group.type === 'session';
  const logins = entries.filter(item => item.event.kind === 'login').length;
  const logouts = entries.length - logins;
  const counts = [logins ? logins + ' giriş' : '', logouts ? logouts + ' çıkış' : ''].filter(Boolean).join(' · ');
  const actors = [...new Set(entries.map(item => item.actor))];
  const newest = entries[0].event.timestamp;
  const oldest = entries[entries.length - 1].event.timestamp;
  return <li className="feed-row" data-tone={group.type}>
    <span className="feed-glyph"><Icon name={sessions ? 'user' : 'devices'} size={19}/></span>
    <div className="feed-body"><div className="feed-title"><strong>{sessions ? 'Oturum hareketleri' : 'Bilgisayar bağlantıları'}</strong>
      <span className="feed-result">{sessions ? counts : entries.length + ' bağlantı'}</span></div>
      <p className="feed-context">{actors.slice(0, 3).join(' · ')}{actors.length > 3 && ' · +' + (actors.length - 3)}</p>
      <details className="feed-detail"><summary><span className="when-closed">{entries.length} kaydı göster</span><span className="when-open">Kayıtları gizle</span></summary>
        <ol className="feed-sessions">{entries.map(({ event, action, actor }) =>
          <li key={event.id}><time dateTime={event.timestamp}>{time(event.timestamp)}</time><span>{action.title}</span><span>{actor}</span></li>)}</ol>
      </details></div>
    <span className="feed-time">{time(oldest) !== time(newest) && <><time dateTime={oldest}>{time(oldest)}</time> – </>}<time dateTime={newest}>{time(newest)}</time></span>
  </li>;
}
function EventRow({ entry }: { entry: Entry }) {
  const { event, action, actor, board } = entry;
  const file = event.kind === 'firmware_queued';
  const accountChange = event.kind === 'account_created' || event.kind === 'account_disabled';
  const diagnostic = action.category === 'other' || ['firmware_failed', 'firmware_succeeded', 'firmware_running', 'firmware_unknown', 'firmware_manual_recovery'].includes(event.kind)
    || (event.kind === 'command' && event.message !== 'Serial write completed') || (event.kind === 'reset' && event.message !== 'Reset applied')
    || (event.kind === 'agent_disconnected' && Boolean(action.result));
  const pairingRevoked = event.kind === 'agent_pairing_revoked' || event.kind === 'agent_pairing_emergency_revoked';
  const cardConnection = action.category === 'connection' && event.device_id !== null;
  const computer = (action.category === 'connection' && !pairingRevoked) || event.kind === 'firmware_succeeded' || event.kind === 'firmware_failed';
  return <li className="feed-row" data-tone={action.tone ?? action.category}>
    <span className="feed-glyph"><Icon name={action.icon} size={19}/></span>
    <div className="feed-body"><div className="feed-title"><strong>{action.title}</strong>{action.result && <span className="feed-result">{action.result}</span>}</div>
      <p className="feed-context">
        {board && <span><Icon name="agents" size={13}/><span className="sr-only">Kart </span>{board}</span>}
        {actor && <span><Icon name={computer ? 'devices' : 'user'} size={13}/><span className="sr-only">{computer ? 'Bilgisayar ' : 'İşlemi yapan '}</span>{actor}</span>}
        {cardConnection && event.message && <span><span className="sr-only">Seri port </span><code>{event.message}</code></span>}
        {file && <code className="feed-file">{event.message}</code>}{accountChange && <span>Hesap · {event.message}</span>}
        {pairingRevoked && <span><Icon name="devices" size={13}/><span className="sr-only">Bilgisayar </span>{event.message}</span>}
        {event.kind === 'card_access_updated' && <span>{event.message}</span>}
      </p>
      {diagnostic && event.message && <details className="feed-detail"><summary>Teknik ayrıntı</summary><code>{event.message}</code></details>}
    </div>
    <time className="feed-time" dateTime={event.timestamp} title={new Date(event.timestamp).toLocaleString('tr-TR')}>{time(event.timestamp)}</time>
  </li>;
}
export default function ActivityPage({ lab }: { lab: Pick<Lab, 'devices' | 'agents' | 'events'> }) {
  const [category, setCategory] = useState<Category>('all');
  const [search, setSearch] = useState('');
  const [cardId, setCardId] = useState('');
  const boards = new Map(lab.devices.map(device => [device.id, device.name]));
  const computers = new Map(lab.agents.map(agent => [agent.id, agent.name]));
  const selectedCard = category === 'connection' && boards.has(cardId) ? cardId : '';
  const events = selectedCard ? lab.events.filter(event => event.device_id === selectedCard) : lab.events;
  const days = createFeed(events, boards, computers, category, search);
  const filtered = Boolean(search.trim()) || category !== 'all';
  const categories: Category[] = ['all', 'command', 'control', 'firmware', 'session', 'connection'];
  if (category === 'other' || lab.events.some(event => describeEvent(event).category === 'other')) categories.push('other');
  return <section className="event-feed" aria-label="Son işlemler">
    <div className="feed-tools"><div className="feed-tools-head"><h2>İşlem türü</h2><label className="board-search">
      <Icon name="search" size={17}/><input type="search" aria-label="İşlem ara" placeholder="Kart, kişi, işlem…" value={search} onChange={e => setSearch(e.target.value)}/></label></div>
      <div className="feed-filters" role="group" aria-label="İşlem türü">{categories.map(key => <button type="button" key={key}
        aria-pressed={key === category} onClick={() => setCategory(key)}>{categoryNames[key]}</button>)}</div>
      {category === 'connection' && lab.devices.length > 0 && <label className="feed-card-filter">
        <span>Kart</span>
        <select value={selectedCard} onChange={event => setCardId(event.target.value)}>
          <option value="">Tüm bağlantılar</option>
          {lab.devices.map(device => <option key={device.id} value={device.id}>
            {[device.name, computers.get(device.agent_id), device.port].filter(Boolean).join(' · ')}
          </option>)}
        </select>
      </label>}
    </div>
    <div className="feed-records">{days.length ? days.map(day => <section className="feed-day" key={day.date.toDateString()}>
      <h3>{dayTitle(day.date)}<span>{day.groups.reduce((sum, group) => sum + group.entries.length, 0)} kayıt</span></h3>
      <ul className="feed-list">{day.groups.map(group => group.entries.length > 1
        ? <RoutineGroup key={group.entries[group.entries.length - 1].event.id} group={group}/>
        : <EventRow key={group.entries[0].event.id} entry={group.entries[0]}/>)}</ul>
    </section>) : <div className="console-empty"><Icon name={filtered ? 'search' : 'activity'}/><h3>{filtered ? 'Eşleşen işlem yok' : 'Henüz işlem yok'}</h3>
      <p>{search.trim() ? 'Başka bir kart adı, kişi veya işlem ara.' : selectedCard ? 'Bu kart için yakın tarihli bir bağlantı kaydı bulunmuyor.' : filtered ? 'Son kayıtlarda bu türde bir işlem bulunmuyor.' : 'Kart ve oturum işlemleri burada görünecek.'}</p>
      {filtered && <button type="button" className="button secondary" onClick={() => { setSearch(''); setCategory('all'); setCardId('') }}>Filtreleri temizle</button>}</div>}</div>
  </section>;
}
