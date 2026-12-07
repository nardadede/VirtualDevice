import type { Activity } from './model';

export const categoryNames = {
  all: 'Tümü', command: 'Komutlar', control: 'Kart kontrolü', firmware: 'Yazılım',
  session: 'Oturumlar', connection: 'Bağlantılar', other: 'Diğer',
} as const;
export type Category = keyof typeof categoryNames;
type EventCategory = Exclude<Category, 'all'>;
type Tone = EventCategory | 'success' | 'warning' | 'failure';
type Action = { category: EventCategory; title: string; icon: string; tone?: Tone; result?: string };
const actions: Record<string, Action> = {
  login: { category: 'session', title: 'Oturum açıldı', icon: 'login' },
  logout: { category: 'session', title: 'Oturum kapatıldı', icon: 'logout' },
  account_created: { category: 'session', title: 'Hesap oluşturuldu', icon: 'user' },
  account_disabled: { category: 'session', title: 'Hesap devre dışı bırakıldı', icon: 'user' },
  agent_connected: { category: 'connection', title: 'Bilgisayar bağlandı', icon: 'devices' },
  agent_reconnected: { category: 'connection', title: 'Bilgisayar yeniden bağlandı', icon: 'devices' },
  agent_disconnected: { category: 'connection', title: 'Bilgisayarın bağlantısı kesildi', icon: 'devices', tone: 'warning' },
  agent_pairing_revoked: { category: 'connection', title: 'Bilgisayar eşleştirmesi kaldırıldı', icon: 'devices' },
  agent_deleted: { category: 'connection', title: 'Bilgisayar silindi', icon: 'devices' },
  agent_pairing_emergency_revoked: { category: 'connection', title: 'Bilgisayar erişimi acilen iptal edildi', icon: 'warning', tone: 'warning' },
  card_detected: { category: 'connection', title: 'Kart algılandı', icon: 'agents' },
  card_not_detected: { category: 'connection', title: 'Kart algılanmadı', icon: 'agents', tone: 'warning' },
  card_serial_ready: { category: 'connection', title: 'Seri port açıldı', icon: 'terminal', tone: 'success' },
  card_serial_port_busy: { category: 'connection', title: 'Seri port meşgul', icon: 'clock', tone: 'warning' },
  card_serial_access_denied: { category: 'connection', title: 'Seri porta erişim engellendi', icon: 'lock', tone: 'failure' },
  card_serial_error: { category: 'connection', title: 'Seri port hatası', icon: 'warning', tone: 'failure' },
  card_serial_bootloader: { category: 'connection', title: 'Kart yükleme modunda', icon: 'upload' },
  card_serial_unavailable: { category: 'connection', title: 'Seri port çevrimdışı', icon: 'terminal', tone: 'warning' },
  card_access_updated: { category: 'control', title: 'Kart erişimi güncellendi', icon: 'lock' },
  control_acquired: { category: 'control', title: 'Kart kontrolü alındı', icon: 'lock' },
  control_released: { category: 'control', title: 'Kart kontrolü bırakıldı', icon: 'unlock' },
  command: { category: 'command', title: 'Komut gönderme kaydı', icon: 'terminal' },
  reset: { category: 'command', title: 'Yeniden başlatma kaydı', icon: 'reset' },
  firmware_queued: { category: 'firmware', title: 'Yazılım yüklemesi sıraya alındı', icon: 'clock' },
  firmware_running: { category: 'firmware', title: 'Yazılım yükleniyor', icon: 'upload' },
  firmware_succeeded: { category: 'firmware', title: 'Yazılım yüklendi', icon: 'check', tone: 'success' },
  firmware_failed: { category: 'firmware', title: 'Yazılım yüklenemedi', icon: 'warning', tone: 'failure' },
  firmware_unknown: { category: 'firmware', title: 'Yükleme sonucu belirsiz', icon: 'warning', tone: 'warning' },
  firmware_rollback_requested: { category: 'firmware', title: 'Yedekten geri yükleme istendi', icon: 'reset', tone: 'warning' },
  firmware_manual_recovery: { category: 'firmware', title: 'Elle kurtarma kaydı', icon: 'unlock' },
};
const rejectionReasons = new Map([
  ['Serial device is offline', 'Kart çevrimdışı'],
  ['Control lease is stale or expired', 'Kart kontrolü sona erdi'],
  ['Command deadline has expired', 'İstek süresi doldu'],
  ['Firmware operation is active', 'Yazılım işlemi sürüyor'],
  ['Firmware outcome is unknown; explicit hardware-idle recovery is required', 'Kart kurtarma bekliyor'],
  ['Stale or disconnected Agent connection', 'Bilgisayar bağlantısı geçersiz'],
]);
const disconnectReasons = new Map([
  ['Agent pairing revoked', 'Eşleştirme iptal edildi'],
  ['Server shutdown', 'Sunucu kapatıldı'],
  ['Invalid Agent protocol frame', 'Protokol hatası'],
  ['Retained card quota exceeded', 'Kart kayıt sınırı aşıldı'],
  ['Agent WebSocket operation timed out', 'WebSocket işlemi zaman aşımına uğradı'],
  ['Agent reported heartbeat acknowledgement timeout', 'Agent heartbeat yanıtını zamanında alamadı'],
  ['WebSocket closed (code 4410)', 'Agent heartbeat yanıtını zamanında alamadı'],
  ['WebSocket service restart (code 1012)', 'WebSocket yeniden başlatıldı'],
  ['WebSocket closed', 'WebSocket kapandı'],
]);
export function describeEvent(event: Activity): Action {
  if (event.kind === 'agent_disconnected') {
    const result = disconnectReasons.get(event.message) ?? (
      event.message.startsWith('Heartbeat timeout (') ? 'Heartbeat zaman aşımı'
        : event.message.startsWith('WebSocket closed (code ') ? 'WebSocket kapandı' : undefined);
    return { ...actions.agent_disconnected, result };
  }
  if (event.kind === 'command' || event.kind === 'reset') {
    const reason = rejectionReasons.get(event.message);
    if (reason) return { ...actions[event.kind], title: event.kind === 'command' ? 'Komut gönderilemedi' : 'Sıfırlama isteği reddedildi', tone: 'failure', result: reason };
  }
  if (event.kind === 'command' && event.message === 'Serial write completed')
    return { ...actions.command, title: 'Komut karta gönderildi' };
  if (event.kind === 'command' && event.message === 'Partial serial write; execution uncertain, do not retry')
    return { ...actions.command, title: 'Komut kısmen gönderildi', tone: 'warning', result: 'Sonuç belirsiz' };
  if (event.kind === 'reset' && event.message === 'Reset applied')
    return { ...actions.reset, title: 'Karta sıfırlama sinyali gönderildi' };
  if (event.kind === 'firmware_failed' && (event.message === 'Previous application bytes restored and SHA-256 verified; requested update failed; boot health unverified'
    || (event.message.startsWith('Programming failed: ') && event.message.endsWith('; previous application bytes restored and SHA-256 verified; boot health unverified'))))
    return { ...actions.firmware_failed, result: 'Yedek geri yüklendi' };
  return Object.hasOwn(actions, event.kind) ? actions[event.kind] : { category: 'other', title: event.kind, icon: 'activity' };
}

// Only routine access/connection notices can fold. Never merge board commands or firmware outcomes.
function bundleType(event: Activity) {
  if (event.kind === 'login' || event.kind === 'logout') return 'session';
  if (event.kind === 'agent_connected') return 'connection';
  return null;
}
export type Entry = { event: Activity; action: Action; board: string; actor: string };
export type Bundle = { type: ReturnType<typeof bundleType>; entries: Entry[] };
export type FeedDay = { date: Date; groups: Bundle[] };
const dayKey = (date: Date) => date.toDateString();
const dayFormat = new Intl.DateTimeFormat('tr-TR', { day: 'numeric', month: 'long', year: 'numeric' });
export function dayTitle(date: Date, now = new Date()) {
  if (dayKey(date) === dayKey(now)) return 'Bugün';
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  return dayKey(date) === dayKey(yesterday) ? 'Dün' : dayFormat.format(date);
}
const normalize = (value: string) => value.toLocaleLowerCase('tr').normalize('NFD').replace(/\p{M}/gu, '').replaceAll('ı', 'i');
export function createFeed(events: Activity[], boards: Map<string, string>, computers: Map<string, string>, category: Category, search: string): FeedDay[] {
  const terms = normalize(search.trim()).split(/\s+/).filter(Boolean);
  const days: FeedDay[] = [];
  let previousType: ReturnType<typeof bundleType> = null;
  let lastDate = '';
  let currentGroup: Bundle | undefined;
  for (const event of events) {
    const date = new Date(event.timestamp);
    const dateKey = dayKey(date);
    const type = bundleType(event);
    if (type === null || type !== previousType || dateKey !== lastDate) currentGroup = undefined;
    previousType = type;
    lastDate = dateKey;
    const action = describeEvent(event);
    if (category !== 'all' && category !== action.category) continue;
    const board = event.device_id ? boards.get(event.device_id) ?? event.device_id : '';
    const reportedByComputer = event.kind === 'firmware_succeeded' || event.kind === 'firmware_failed';
    const actor = (reportedByComputer ? computers.get(event.actor) : undefined) ?? event.actor;
    if (terms.length) {
      const haystack = normalize([action.title, action.result, categoryNames[action.category], actor, event.actor, board, event.device_id, event.message, event.kind].join(' '));
      if (!terms.every(term => haystack.includes(term))) continue;
    }
    let day = days.at(-1);
    if (!day || dayKey(day.date) !== dateKey) { day = { date, groups: [] }; days.push(day) }
    if (!currentGroup) { currentGroup = { type, entries: [] }; day.groups.push(currentGroup) }
    currentGroup.entries.push({ event, action, board, actor });
  }
  return days;
}
