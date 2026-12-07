import { useRef, useState } from 'react';
import { filterDevices, type Device } from './model';
import { Icon } from './visuals';
import { statusLabel, type Lab } from './Workspace';

function boardLabel(device: Device, computer: string) {
  if (device.simulated && device.name === computer + ' ' + device.board) {
    return device.board === 'Generic Serial' ? 'Seri monitör' : device.board;
  }
  return device.name;
}

export function OfflineCardSummary({ device, onShowAll }: { device: Device; onShowAll?: () => void }) {
  const seen = device.last_seen && Number.isFinite(Date.parse(device.last_seen)) ? new Date(device.last_seen) : null;
  return <section className="workspace-card offline-card-summary" aria-label="Son görülen kart">
    <div className="board-heading-line"><h2>{device.name}</h2><span className="status-badge status-offline"><span className="dot"/>Çevrimdışı</span></div>
    <p>{device.board} · Son görülen port <code>{device.port}</code></p>
    {seen && <p>Son görülme <time dateTime={seen.toISOString()}>{seen.toLocaleString('tr-TR')}</time></p>}
    <p>Canlı veri ve kontrol, Agent yeniden bağlandığında açılır.</p>
    {onShowAll && <button type="button" className="button secondary" onClick={onShowAll}>Tüm çevrimdışı kartları göster</button>}
  </section>;
}

export default function Inventory({ lab, filter, setFilter }: { lab: Lab; filter: string; setFilter: (filter: string) => void }) {
  const [search, setSearch] = useState('');
  const [expanded, setExpanded] = useState(false);
  const toggle = useRef<HTMLButtonElement>(null);
  const computers = new Map(lab.agents.map(agent => [agent.id, agent.name]));
  const devices = filterDevices(lab.listedDevices, search, filter === 'connected' ? 'all' : filter, device => {
    const computer = computers.get(device.agent_id) ?? device.agent_id;
    return computer + ' ' + boardLabel(device, computer);
  });
  const loading = lab.loading && lab.devices.length === 0;
  const count = loading ? '' : `${devices.length} kart`;
  const filtered = Boolean(search.trim()) || filter !== 'connected';
  const groups = new Map<string, Device[]>();
  for (const device of devices) {
    const group = groups.get(device.agent_id) ?? [];
    group.push(device);
    groups.set(device.agent_id, group);
  }
  const closePicker = () => {
    setExpanded(false);
    if (toggle.current?.getClientRects().length) toggle.current.focus();
  };

  return <aside className="board-inventory" aria-label="Kart listesi" onKeyDown={event => {
    if (event.key !== 'Escape' || !expanded || !toggle.current?.getClientRects().length) return;
    event.preventDefault();
    closePicker();
  }}>
    <button className="board-picker" ref={toggle} type="button" aria-expanded={expanded} aria-controls="board-choices"
      aria-label={expanded ? 'Kart listesini kapat' : 'Kart değiştir'} aria-describedby={count ? 'board-picker-count' : undefined}
      onClick={() => setExpanded(value => !value)}>
      <span className="board-picker-leading"><Icon name="agents" size={19}/>Kart listesi
        {count && <span className="board-list-count" id="board-picker-count">{count}</span>}
      </span>
      <span className="board-picker-action">{expanded ? 'Kapat' : 'Kart değiştir'}<Icon name="chevron" size={14}/></span>
    </button>
    <div className="board-choices" id="board-choices" data-expanded={expanded}>
      <div className="board-list-title"><h2>Kart listesi</h2><span className="board-list-count" role="status">{count}</span></div>
      <div className="board-filters">
        <label className="board-search"><Icon name="search" size={17}/><input type="search" aria-label="Kart ara"
          placeholder="Kart ara" value={search} onChange={event => setSearch(event.target.value)}/></label>
        <select aria-label="Kart durumuna göre filtrele" value={filter} onChange={event => setFilter(event.target.value)}>
          <option value="connected">Bağlı bilgisayarlar</option><option value="all">Tüm durumlar</option><option value="online">Çevrimiçi</option>
          <option value="available">Kullanıma hazır</option><option value="offline">Çevrimdışı</option>
        </select>
      </div>
      {loading ? <p className="list-placeholder" role="status">Kartlar yükleniyor…</p> :
        groups.size ? [...groups].map(([id, cards]) => {
          const computer = computers.get(id) ?? id;
          return <section key={id} className="board-group">
            <h3><Icon name="devices" size={15}/>{computer}</h3>
            {cards.map(card => <button type="button" className="device-card board-choice" key={card.id}
              aria-label={[boardLabel(card, computer), card.name, card.simulated ? 'Sanal kart' : 'Fiziksel kart', statusLabel(card.status)].filter((part, index, all) => all.indexOf(part) === index).join(' · ')}
              aria-pressed={card.id === lab.selectedId} onClick={() => {
                lab.setSelectedId(card.id);
                if (expanded) closePicker();
              }}>
              <span className="board-icon"><Icon name={card.board === 'Generic Serial' ? 'terminal' : 'agents'} size={19}/></span>
              <span className="board-choice-text"><strong>{boardLabel(card, computer)}</strong>
                <span className="board-choice-meta">
                  <span>{card.simulated ? 'Sanal' : 'Fiziksel'}</span>
                  <span className={'status-badge status-' + card.status}><span className="dot"/>{statusLabel(card.status)}</span>
                </span>
              </span>
              {card.id === lab.selectedId && <Icon name="chevron" size={15}/>}
            </button>)}
          </section>;
        }) : <div className="list-placeholder"><strong>{lab.eligibleDevices.length ? 'Kart bulunamadı' : 'Listelenecek kart yok'}</strong>
          {filtered && <button type="button" className="text-button" onClick={() => { setSearch(''); setFilter('connected') }}>Filtreleri temizle</button>}
        </div>}
    </div>
  </aside>;
}
