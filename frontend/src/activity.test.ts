import { describe, expect, it } from 'vitest';
import { createFeed, dayTitle, describeEvent, type Category } from './activity';
import type { Activity } from './model';

function record(id: string, kind: string, message = '', actor = 'İpek', when = '2026-11-24T12:00:00Z'): Activity {
  return { id, kind, message, actor, timestamp: when, device_id: ['login', 'logout', 'agent_connected'].includes(kind) ? null : 'a:uno' };
}
const feed = (events: Activity[], category: Category = 'all', search = '') =>
  createFeed(events, new Map([['a:uno', 'Atölye Uno']]), new Map([['a', 'Atölye bilgisayarı']]), category, search);
describe('işlem geçmişi', () => {
  it.each(['Agent reported heartbeat acknowledgement timeout', 'WebSocket closed (code 4410)'])(
    'labels a missing heartbeat acknowledgement reported by the Agent (%s)', message => {
      expect(describeEvent(record('1', 'agent_disconnected', message)).result).toBe('Agent heartbeat yanıtını zamanında alamadı');
    });
  it('keeps every actor and time in routine groups and leaves board actions as individual events', () => {
    const events = [record('5','login'), record('4','logout', '', 'Deniz'), record('3','command'), record('2','command'), record('1','login')];
    expect(feed(events)[0].groups.map(group => group.entries.map(entry => entry.event.id))).toEqual([['5','4'],['3'],['2'],['1']]);
    expect(feed(events, 'session')[0].groups.map(group => group.entries.length)).toEqual([2,1]);
    expect(feed(events, 'all', 'ipek')[0].groups[0].entries.map(entry => entry.event.id)).toEqual(['5']);
  });
  it('shows reconnection separately from the interruption and the initial connection', () => {
    const events = [record('3', 'agent_reconnected'), record('2', 'agent_disconnected'), record('1', 'agent_connected')];
    expect(feed(events, 'connection')[0].groups.map(group => group.entries[0].action.title)).toEqual([
      'Bilgisayar yeniden bağlandı', 'Bilgisayarın bağlantısı kesildi', 'Bilgisayar bağlandı',
    ]);
  });
  it('labels card connection changes individually and finds the historical port', () => {
    const events = [
      record('8', 'card_serial_ready', 'COM8', 'Atölye bilgisayarı'),
      record('7', 'card_serial_port_busy', 'COM8'),
      record('6', 'card_serial_access_denied', 'COM8'),
      record('5', 'card_serial_error', 'COM8'),
      record('4', 'card_serial_bootloader', 'COM7'),
      record('3', 'card_serial_unavailable', 'COM7'),
      record('2', 'card_not_detected', 'COM7'),
      record('1', 'card_detected', 'COM7'),
    ];
    expect(feed(events, 'connection')[0].groups.map(group => group.entries.map(entry => entry.action.title))).toEqual([
      ['Seri port açıldı'], ['Seri port meşgul'], ['Seri porta erişim engellendi'], ['Seri port hatası'],
      ['Kart yükleme modunda'], ['Seri port çevrimdışı'], ['Kart algılanmadı'], ['Kart algılandı'],
    ]);
    expect(feed(events, 'connection', 'atolye com8 acildi')[0].groups[0].entries[0].event.id).toBe('8');
    expect(feed(events, 'other')).toEqual([]);
  });
  it('separates days and disconnections even with filtered intervening records', () => {
    const events = [record('5', 'agent_connected'), record('4','agent_connected'), record('3','agent_disconnected'), record('2','agent_connected'),
      record('1','agent_connected', '', 'A', '2026-11-23T12:00:00Z')];
    expect(feed(events, 'connection').map(day => day.groups.map(group => group.entries.length))).toEqual([[2,1,1],[1]]);
    expect(dayTitle(new Date(2026, 0, 31, 22), new Date(2026, 1, 1, 2))).toBe('Dün');
  });
  it('searches actual filenames, actors, board names and translated outcomes together', () => {
    expect(feed([record('1','firmware_queued','sketch.ino.hex')], 'firmware','atolye hex ipek')).toHaveLength(1);
    expect(feed([record('1','firmware_succeeded','', 'a')], 'firmware','yuklendi bilgisayari')[0].groups[0].entries[0].actor).toBe('Atölye bilgisayarı');
    expect(feed([record('1','firmware_succeeded')], 'command')).toHaveLength(0);
  });
  it('distinguishes a serial write, a partial write and a reset from an arbitrary old receipt', () => {
    expect(describeEvent(record('1','command','Serial write completed')).title).toBe('Komut karta gönderildi');
    expect(describeEvent(record('2','command','Partial serial write; execution uncertain, do not retry')).tone).toBe('warning');
    expect(describeEvent(record('3','command','Adapter timed out')).title).toBe('Komut gönderme kaydı');
    expect(describeEvent(record('3','command','Serial device is offline'))).toMatchObject({ title: 'Komut gönderilemedi', result: 'Kart çevrimdışı' });
    expect(describeEvent(record('4','reset','Reset applied')).title).toContain('sıfırlama sinyali');
    expect(describeEvent(record('5','new_kind')).category).toBe('other');
  });
  it('keeps a failed update separate from the disposition of its backup', () => {
    const message = 'Previous application bytes restored and SHA-256 verified; requested update failed; boot health unverified';
    expect(describeEvent(record('1','firmware_failed',message))).toMatchObject({ tone: 'failure', result: 'Yedek geri yüklendi' });
    expect(describeEvent(record('2','firmware_failed','Previous application bytes restored and SHA-256 verified? No.')).result).toBeUndefined();
    expect(describeEvent(record('3','firmware_rollback_requested')).result).toBeUndefined();
  });
});
