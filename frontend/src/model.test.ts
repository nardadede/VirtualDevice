import { describe, expect, it } from 'vitest';
import { appendRecords, canResolveFirmware, emptyStream, filterDevices, ownsControl, updateDeviceFromSerial, validCommand, type Device, type SerialRecord, type User } from './model';

const user: User = { id: 'u1', email: 'a@example.test', name: 'Alex', role: 'operator' };
const device: Device = { id: 'agent:one', agent_id: 'agent', name: 'ESP32 Workbench', port: 'COM3', board: 'ESP32', online: true, status: 'in_use', simulated: true, baudrate: 115200, flash_supported: true, flash_offset: 65536, controller: { user_id: 'u1', name: 'Alex', epoch: 42, expires_at: '2026-10-11T00:01:00Z' }, stream_id: 's1', last_seq: 0, latest_telemetry: {}, last_seen: null };
const record = (seq: number, stream_id = 's1', telemetry?: Record<string, number>): SerialRecord => ({ device_id: device.id, stream_id, seq, timestamp: `2026-10-11T00:00:${String(seq % 60).padStart(2, '0')}Z`, direction: 'rx', text: `reading ${seq}`, telemetry });

describe('serial replay', () => {
  it('deduplicates replay and orders records without moving cursor backwards', () => {
    let state = appendRecords(emptyStream(), [record(2), record(1)]);
    state = appendRecords(state, [record(2), record(3)]);
    expect(state.records.map(r => r.seq)).toEqual([1, 2, 3]);
    expect(state.lastSeq).toBe(3);
  });
  it('discards old stream data and exposes a stream reset', () => {
    const state = appendRecords(appendRecords(emptyStream(), [record(9)]), [record(1, 's2')]);
    expect(state.records.map(r => r.seq)).toEqual([1]);
    expect(state.streamId).toBe('s2');
    expect(state.gap).toBe(true);
    expect(state.resets).toBe(1);
  });
  it('shows gaps in delivery rather than silently joining missing sequence numbers', () => {
    const state = appendRecords(appendRecords(emptyStream(), [record(1)]), [record(5)]);
    expect(state.gap).toBe(true);
  });
  it('keeps record and telemetry buffers bounded and ignores non-finite metrics', () => {
    const state = appendRecords(emptyStream(), Array.from({ length: 2500 }, (_, i) => record(i + 1, 's1', { temperature: i, bad: NaN })));
    expect(state.records.length).toBeLessThanOrEqual(1000);
    expect(state.telemetry.length).toBeLessThanOrEqual(600);
    expect(state.telemetry.at(-1)?.values).toEqual({ temperature: 2499 });
    expect(state.lastSeq).toBe(2500);
  });
  it('deduplicates telemetry as well as terminal records', () => {
    const first = record(1, 's1', { temperature: 24 });
    const state = appendRecords(appendRecords(emptyStream(), [first]), [first]);
    expect(state.telemetry).toHaveLength(1);
  });
  it('counts only new replay records after an established cursor, not initial history or duplicates', () => {
    let state = appendRecords(emptyStream(), [record(1), record(2)], false, 's1');
    expect(state.recoveredRecords).toBe(0);
    state = appendRecords(state, [record(2), record(3), record(4)], false, 's1');
    expect(state.recoveredRecords).toBe(2);
    state = appendRecords(state, [record(3), record(4)], false, 's1');
    expect(state.recoveredRecords).toBe(2);
    state = appendRecords(state, [record(5)]);
    expect(state.recoveredRecords).toBe(2);
    state = appendRecords(state, [record(1, 's2')], true, 's2');
    expect(state.recoveredRecords).toBe(0);
    expect(state.resets).toBe(1);
  });
  it('excludes the first history batch after an empty stream restart announcement', () => {
    let state = appendRecords(emptyStream(), [record(1)]);
    state = appendRecords(state, [], false, 's2');
    state = appendRecords(state, [record(1, 's2'), record(2, 's2')], false, 's2');
    expect(state.recoveredRecords).toBe(0);
    expect(state.resets).toBe(1);
  });
  it('counts sequence gap ranges without counting repeated replay or stream resets twice', () => {
    let state = appendRecords(emptyStream(), [record(1), record(5), record(8)], true, 's1');
    expect(state.gapCount).toBe(2);
    state = appendRecords(state, [record(5), record(8)], true, 's1');
    expect(state.gapCount).toBe(2);
    state = appendRecords(state, [record(1, 's2')], true, 's2');
    expect(state.gapCount).toBe(0);
    expect(state.resets).toBe(1);
  });
});

describe('session-specific control', () => {
  it('allows explicit recovery for quarantined hardware only through its connected Agent', () => {
    const quarantined = { ...device, online: false, status: 'recovering' as const };
    const agents = [{ id: device.agent_id, name: 'Lab', online: true, last_seen: null, device_count: 1, simulated: false }];
    expect(canResolveFirmware(user, quarantined, agents, 'unknown', 'live')).toBe(true);
    expect(canResolveFirmware({ ...user, role: 'viewer' }, quarantined, agents, 'unknown', 'live')).toBe(false);
    expect(canResolveFirmware(user, quarantined, [{ ...agents[0], online: false }], 'unknown', 'live')).toBe(false);
    expect(canResolveFirmware(user, quarantined, agents, 'running', 'live')).toBe(false);
    expect(canResolveFirmware(user, quarantined, agents, 'unknown', 'reconnecting')).toBe(false);
  });
  it('requires an epoch acknowledged in this session even for the same account', () => {
    expect(ownsControl(user, device, undefined, Date.parse('2026-10-11T00:00:00Z'))).toBe(false);
    expect(ownsControl(user, device, 41, Date.parse('2026-10-11T00:00:00Z'))).toBe(false);
    expect(ownsControl(user, device, 42, Date.parse('2026-10-11T00:00:00Z'))).toBe(true);
  });
  it('never allows viewer, expired, offline or flashing control', () => {
    const now = Date.parse('2026-10-11T00:00:00Z');
    expect(ownsControl({ ...user, role: 'viewer' }, device, 42, now)).toBe(false);
    expect(ownsControl(user, device, 42, Date.parse('2026-10-11T00:02:00Z'))).toBe(false);
    expect(ownsControl(user, { ...device, online: false }, 42, now)).toBe(false);
    expect(ownsControl(user, { ...device, status: 'flashing' }, 42, now)).toBe(false);
    expect(ownsControl({ ...user, id: 'u2' }, device, 42, now)).toBe(false);
  });
});

describe('inventory and serial input', () => {
  it('updates live inventory metrics from serial frames without needing a device broadcast', () => {
    const updated = updateDeviceFromSerial(device, record(1, 's1', { temperature: 24.5, humidity: 50 }));
    expect(updated.latest_telemetry).toEqual({ temperature: 24.5, humidity: 50 });
    expect(updated.last_seq).toBe(1);
    expect(updated.last_seen).toBe('2026-10-11T00:00:01Z');
  });
  it('does not replace live metrics with stale replay data', () => {
    const current = { ...device, last_seq: 8, latest_telemetry: { temperature: 25 } };
    expect(updateDeviceFromSerial(current, record(2, 's1', { temperature: 11 }))).toEqual(current);
  });
  it('handles restarted streams and rejects invalid telemetry values', () => {
    const current = { ...device, last_seq: 8, latest_telemetry: { old: 5 } };
    const updated = updateDeviceFromSerial(current, record(1, 's2', { temperature: 23, invalid: Infinity }));
    expect(updated.stream_id).toBe('s2');
    expect(updated.last_seq).toBe(1);
    expect(updated.latest_telemetry).toEqual({ temperature: 23 });
  });
  it('searches name, agent and port and applies online/available filters', () => {
    const offline = { ...device, id: 'agent:two', name: 'Serial monitor', port: 'COM7', online: false, status: 'offline' as const };
    expect(filterDevices([device, offline], 'com7', 'all').map(d => d.id)).toEqual(['agent:two']);
    expect(filterDevices([device, offline], 'AGENT', 'online').map(d => d.id)).toEqual(['agent:one']);
    expect(filterDevices([offline], 'SERI MONITOR', 'offline', () => 'Seri monitör')).toEqual([offline]);
    expect(filterDevices([device], '', 'available')).toEqual([]);
  });
  it('rejects empty and UTF-8 byte-overlimit commands', () => {
    expect(validCommand('  ')).toBe(false);
    expect(validCommand('ping')).toBe(true);
    expect(validCommand('é'.repeat(2048))).toBe(true);
    expect(validCommand('é'.repeat(2049))).toBe(false);
  });
});
