// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useLab } from './useLab';
import type { Device, FirmwareJob, User } from './model';

const user: User = { id: 'operator', name: 'Operator', email: 'operator@example.test', role: 'operator' };
const device: Device = { id: 'agent:board', agent_id: 'agent', name: 'Board', port: 'COM3', board: 'ESP32', online: true, status: 'available', simulated: true, baudrate: 115200, flash_supported: true, flash_offset: 65536, controller: null, stream_id: 'stream', last_seq: 0, latest_telemetry: {}, last_seen: null };
const job: FirmwareJob = { id: 'flash-1', device_id: device.id, filename: 'demo.bin', size: 20, sha256: 'a'.repeat(64), status: 'running', progress: 20, message: 'Programming', created_at: '2026-10-11T00:00:00Z', updated_at: '2026-10-11T00:00:01Z', simulated: true };
const controlled = (epoch: number): Device => ({ ...device, status: 'in_use', controller: { user_id: user.id, name: user.name, epoch, expires_at: new Date(Date.now() + 30000).toISOString() } });
const response = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status });
function deferred<T>() { let resolve!: (value: T) => void; const promise = new Promise<T>(done => { resolve = done }); return { promise, resolve } }

class Socket {
  static OPEN = 1;
  static instances: Socket[] = [];
  readyState = 0;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: ((event: { code: number }) => void) | null = null;
  onerror: (() => void) | null = null;
  sent: unknown[] = [];
  constructor() { Socket.instances.push(this) }
  open() { this.readyState = 1; this.onopen?.() }
  message(frame: unknown) { this.onmessage?.({ data: JSON.stringify(frame) }) }
  send(value: string) { this.sent.push(JSON.parse(value)) }
  close(code = 1006) { this.readyState = 3; this.onclose?.({ code }) }
}

let route: (path: string, init?: RequestInit) => Promise<Response> | undefined;
beforeEach(() => {
  vi.useFakeTimers(); Socket.instances = []; route = () => undefined;
  vi.stubGlobal('WebSocket', Socket);
  vi.stubGlobal('fetch', (url: string, init?: RequestInit) => route(url, init) ?? Promise.resolve(response(url.endsWith('/devices') ? { devices: [device] } : url.endsWith('/agents') ? { agents: [] } : url.includes('/firmware') ? { jobs: [] } : { events: [] })));
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals() });
async function start() {
  const unauthorized = vi.fn();
  let renderCount = 0;
  const hook = renderHook(() => {
    renderCount += 1;
    return useLab(user, unauthorized);
  });
  await act(async () => {});
  act(() => { Socket.instances[0].open(); Socket.instances[0].message({ type: 'snapshot', devices: [device] }) });
  await act(async () => {});
  return { ...hook, unauthorized, socket: Socket.instances[0], get renderCount() { return renderCount } };
}

describe('live lab consistency', () => {
  it('opens an online card first and keeps an explicitly selected offline card on refresh', async () => {
    const offline = { ...device, id: 'agent:old', name: 'A', online: false, status: 'offline' };
    route = path => path.endsWith('/devices') ? Promise.resolve(response({ devices: [offline, device] })) : undefined;
    const unauthorized = vi.fn();
    const { result } = renderHook(() => useLab(user, unauthorized));
    await act(async () => {});
    expect(result.current.selectedId).toBe(device.id);
    act(() => result.current.setSelectedId(offline.id));
    await act(() => result.current.refresh());
    expect(result.current.selectedId).toBe(offline.id);
  });

  it('does not let a delayed initial HTTP inventory overwrite newer WebSocket telemetry', async () => {
    const inventory = deferred<Response>();
    route = path => path.endsWith('/devices') ? inventory.promise : undefined;
    const unauthorized = vi.fn();
    const hook = renderHook(() => useLab(user, unauthorized));
    act(() => {
      Socket.instances[0].open();
      Socket.instances[0].message({ type: 'snapshot', devices: [device] });
      Socket.instances[0].message({ type: 'serial', record: { device_id: device.id, stream_id: 'stream', seq: 1, timestamp: '2026-10-11T00:00:01Z', direction: 'rx', text: 'reading', telemetry: { temperature: 24 } } });
    });
    await act(async () => { inventory.resolve(response({ devices: [device] })) });
    expect(hook.result.current.devices[0].latest_telemetry).toEqual({ temperature: 24 });
  });

  it('selects a surviving device when a reconnect snapshot removes the previous selection', async () => {
    const { result, socket } = await start();
    act(() => socket.message({ type: 'snapshot', devices: [{ ...device, id: 'agent:new' }] }));
    expect(result.current.selectedId).toBe('agent:new');
  });

  it('discards removed card caches, invalidates downgraded control and refreshes the restricted inventory', async () => {
    const { result, socket } = await start();
    const other = { ...device, id: 'agent:other', agent_id: 'other' };
    const pc = { id: 'agent', name: 'Atölye', device_count: 1, online: true, last_seen: null, simulated: true };
    const hiddenPc = { ...pc, id: 'other' };
    let restricted = false;
    route = (path, init) => {
      if (init?.method === 'POST' && path.endsWith('/control')) return Promise.resolve(response({ epoch: 3, device: controlled(3) }));
      if (path.endsWith('/agents')) return Promise.resolve(response({ agents: restricted ? [pc] : [pc, hiddenPc] }));
      if (path.endsWith('/devices')) return Promise.resolve(response({ devices: restricted ? [{ ...controlled(3), access: 'viewer' }] : [device, other], restricted }));
      return undefined;
    };
    await act(() => result.current.refresh());
    await act(() => result.current.acquire(device.id));
    act(() => {
      socket.message({ type: 'serial', record: { device_id: other.id, stream_id: 'stream', seq: 1, timestamp: '2026-10-11T00:00:01Z', direction: 'rx', text: 'reading' } });
      socket.message({ type: 'firmware', job: { ...job, device_id: other.id } });
    });
    expect(result.current.epochs[device.id]).toBe(3);
    expect(result.current.streams[other.id]).toBeDefined();
    expect(result.current.jobs[other.id]).toBeDefined();

    restricted = true;
    await act(async () => socket.message({ type: 'snapshot', restricted, access_changed: true, devices: [{ ...controlled(3), access: 'viewer' }] }));
    expect(result.current.epochs).toEqual({});
    expect(result.current.streams[other.id]).toBeUndefined();
    expect(result.current.jobs[other.id]).toBeUndefined();
    expect(result.current.agents.map(agent => agent.id)).toEqual([pc.id]);
  });

  it('accepts a scoped card update and its serial frame in the same batch', async () => {
    const { result, socket } = await start();
    const next = { ...device, id: 'agent:new', access: 'viewer' };
    route = path => path.endsWith('/devices') ? Promise.resolve(response({ devices: [{ ...device, access: 'viewer' }], restricted: true })) : undefined;
    await act(async () => socket.message({ type: 'snapshot', devices: [{ ...device, access: 'viewer' }], restricted: true }));
    act(() => {
      socket.message({ type: 'device', device: next });
      socket.message({ type: 'serial', record: { device_id: next.id, stream_id: 'stream', seq: 1, timestamp: '2026-10-11T00:00:01Z', direction: 'rx', text: 'reading' } });
    });
    expect(result.current.streams[next.id].records[0].text).toBe('reading');
  });

  it('keeps a newer firmware result when delayed history or upload responses arrive', async () => {
    const history = deferred<Response>();
    route = path => path.includes('/firmware') ? history.promise : undefined;
    const { result, socket } = await start();
    const completed = { ...job, status: 'succeeded', progress: 100, updated_at: '2026-10-11T00:00:03Z' };
    act(() => socket.message({ type: 'firmware', job: completed }));
    await act(async () => { history.resolve(response({ jobs: [job] })) });
    act(() => result.current.upsertJob({ ...job, status: 'queued', updated_at: '2026-10-11T00:00:00Z' }));
    expect(result.current.jobs[device.id][0].status).toBe('succeeded');
  });

  it('refreshes missed firmware results and activity after reconnect without changing selection', async () => {
    let reconnected = false;
    route = path => path.includes('/firmware') ? Promise.resolve(response({ jobs: [{ ...job, status: reconnected ? 'succeeded' : 'running' }] })) : path.includes('/activity') ? Promise.resolve(response({ events: reconnected ? [{ id: 'missed', timestamp: '2026-10-11T00:00:01Z', kind: 'flash', device_id: device.id, actor: 'Agent', message: 'Completed during reconnect' }] : [] })) : undefined;
    const { result, socket } = await start();
    act(() => socket.close());
    reconnected = true;
    await act(async () => { await vi.advanceTimersByTimeAsync(1600); Socket.instances.at(-1)!.open() });
    expect(result.current.jobs[device.id][0].status).toBe('succeeded');
    expect(result.current.events[0]?.id).toBe('missed');
  });

  it.each(['agent_connected', 'agent_disconnected', 'agent_reconnected'])('refreshes computer status immediately on %s', async kind => {
    const { result, socket } = await start();
    const agent = { id: 'agent', name: 'Lab', online: kind !== 'agent_disconnected', last_seen: null, device_count: 0, simulated: true };
    route = path => path.endsWith('/agents') ? Promise.resolve(response({ agents: [agent] })) : undefined;
    await act(async () => {
      socket.message({ type: 'activity', event: { id: 'a', kind, timestamp: new Date().toISOString(), device_id: null, actor: 'Lab', message: kind } });
    });
    expect(result.current.agents).toEqual([agent]);
    expect(result.current.events[0]?.kind).toBe(kind);
  });
  it('does not restore stale Agent availability from a poll started before reconnect', async () => {
    const pending = deferred<Response>();
    const agent = { id: 'agent', name: 'Agent', online: true, last_seen: null, device_count: 1, simulated: true };
    const { result, socket } = await start();
    route = path => path.endsWith('/agents') ? pending.promise : undefined;
    await act(async () => { await vi.advanceTimersByTimeAsync(15000) });
    act(() => socket.close());
    route = path => path.endsWith('/agents') ? Promise.resolve(response({ agents: [{ ...agent, online: false }] })) : undefined;
    await act(async () => { await vi.advanceTimersByTimeAsync(1600); Socket.instances.at(-1)!.open() });
    expect(result.current.agents[0].online).toBe(false);
    await act(async () => { pending.resolve(response({ agents: [agent] })) });
    expect(result.current.agents[0].online).toBe(false);
  });

  it('keeps the latest Agent refresh when an earlier poll finishes later on the same connection', async () => {
    const pending = deferred<Response>();
    const agent = { id: 'agent', name: 'Agent', online: true, last_seen: null, device_count: 1, simulated: true };
    const { result } = await start();
    route = path => path.endsWith('/agents') ? pending.promise : undefined;
    await act(async () => { await vi.advanceTimersByTimeAsync(15000) });
    route = path => path.endsWith('/agents') ? Promise.resolve(response({ agents: [{ ...agent, online: false }] })) : undefined;
    await act(async () => { await result.current.refresh() });
    await act(async () => { pending.resolve(response({ agents: [agent] })) });
    expect(result.current.agents[0].online).toBe(false);
  });

  it('does not invalidate a replacement login when an unmounted session request returns 401', async () => {
    const pending = deferred<Response>();
    const { result, unauthorized, unmount } = await start();
    route = path => path.endsWith('/late') ? pending.promise : undefined;
    const request = result.current.request('/late').catch(() => undefined);
    unmount();
    await act(async () => { pending.resolve(response({ detail: 'Expired old session' }, 401)); await request });
    expect(unauthorized).not.toHaveBeenCalled();
  });

  it('updates latest telemetry from replay when no later live serial frame arrives', async () => {
    const { result, socket } = await start();
    act(() => socket.message({ type: 'replay', device_id: device.id, stream_id: 'stream', gap: false, oldest_seq: 1, latest_seq: 1, records: [{ device_id: device.id, stream_id: 'stream', seq: 1, timestamp: '2026-10-11T00:00:01Z', direction: 'rx', text: 'reading', telemetry: { temperature: 24 } }] }));
    expect(result.current.devices[0].latest_telemetry).toEqual({ temperature: 24 });
    expect(result.current.devices[0].last_seq).toBe(1);
  });

  it('clears previous-stream charts when a restarted device announces an empty stream', async () => {
    const { result, socket } = await start();
    act(() => socket.message({ type: 'serial', record: { device_id: device.id, stream_id: 'stream', seq: 1, timestamp: '2026-10-11T00:00:01Z', direction: 'rx', text: 'reading', telemetry: { temperature: 24 } } }));
    act(() => socket.message({ type: 'device', device: { ...device, stream_id: 'new-stream' } }));
    expect(result.current.streams[device.id].telemetry).toEqual([]);
    expect(result.current.streams[device.id].streamId).toBe('new-stream');
    expect(result.current.streams[device.id].resets).toBe(1);
  });
});

describe('control request fences', () => {
  it('does not restore a failed release lease after the browser connection is lost', async () => {
    const pending = deferred<Response>();
    route = (path, init) => path.endsWith('/control') ? init?.method === 'DELETE' ? pending.promise : Promise.resolve(response({ epoch: 1, device: controlled(1) })) : undefined;
    const { result, socket } = await start();
    await act(async () => { await result.current.acquire(device.id) });
    let release!: Promise<unknown>;
    act(() => { release = result.current.release(device.id).catch(() => undefined) });
    act(() => socket.close());
    await act(async () => { pending.resolve(response({ detail: 'Disconnected' }, 503)); await release });
    expect(result.current.epochs[device.id]).toBeUndefined();
  });

  it('does not clear a newly acquired lease when an older renewal fails', async () => {
    const pending = deferred<Response>(); let calls = 0;
    route = path => path.endsWith('/control') ? ++calls === 2 ? pending.promise : Promise.resolve(response({ epoch: calls, device: controlled(calls) })) : undefined;
    const { result } = await start();
    await act(async () => { await result.current.acquire(device.id) });
    await act(async () => { await vi.advanceTimersByTimeAsync(10000) });
    await act(async () => { await result.current.acquire(device.id) });
    await act(async () => { pending.resolve(response({ detail: 'Old renewal failed' }, 409)) });
    expect(result.current.epochs[device.id]).toBe(3);
    expect(result.current.error).toBe('');
  });

  it('keeps newer serial readings when a delayed control acknowledgement arrives', async () => {
    const pending = deferred<Response>();
    route = path => path.endsWith('/control') ? pending.promise : undefined;
    const { result, socket } = await start();
    let acquire!: Promise<void>;
    act(() => { acquire = result.current.acquire(device.id) });
    act(() => socket.message({ type: 'serial', record: { device_id: device.id, stream_id: 'stream', seq: 1, timestamp: '2026-10-11T00:00:01Z', direction: 'rx', text: 'reading', telemetry: { temperature: 24 } } }));
    await act(async () => { pending.resolve(response({ epoch: 1, device: controlled(1) })); await acquire });
    expect(result.current.devices[0].latest_telemetry).toEqual({ temperature: 24 });
    expect(result.current.epochs[device.id]).toBe(1);
  });

  it('does not revive control from a delayed acknowledgement after an Agent disconnect event', async () => {
    const pending = deferred<Response>();
    route = path => path.endsWith('/control') ? pending.promise : undefined;
    const { result, socket } = await start();
    let acquire!: Promise<void>;
    act(() => { acquire = result.current.acquire(device.id) });
    act(() => socket.message({ type: 'device', device: { ...device, online: false, status: 'offline' } }));
    await act(async () => {
      pending.resolve(response({ epoch: 1, device: controlled(1) }));
      await expect(acquire).rejects.toThrow('Kontrol alınırken kartın durumu veya bağlantısı değişti.');
    });
    expect(result.current.devices[0].online).toBe(false);
    expect(result.current.epochs[device.id]).toBeUndefined();
  });

  it('does not revive an expired lease from a delayed renewal acknowledgement', async () => {
    const pending = deferred<Response>(); let calls = 0;
    route = path => path.endsWith('/control') ? ++calls === 2 ? pending.promise : Promise.resolve(response({ epoch: 1, device: controlled(1) })) : undefined;
    const { result, socket } = await start();
    await act(async () => { await result.current.acquire(device.id) });
    await act(async () => { await vi.advanceTimersByTimeAsync(10000) });
    act(() => socket.message({ type: 'device', device }));
    await act(async () => { pending.resolve(response({ epoch: 1, device: controlled(1) })) });
    expect(result.current.devices[0].status).toBe('available');
    expect(result.current.epochs[device.id]).toBeUndefined();
  });
});

describe('browser heartbeat and session lifecycle', () => {
  it('pings every ten seconds and reconnects a silent socket without retaining control', async () => {
    route = path => path.endsWith('/control') ? Promise.resolve(response({ epoch: 1, device: controlled(1) })) : undefined;
    const { result, socket } = await start();
    await act(async () => { await result.current.acquire(device.id) });
    await act(async () => { await vi.advanceTimersByTimeAsync(30000) });
    expect(socket.sent.filter(frame => (frame as { type: string }).type === 'ping')).toHaveLength(3);
    expect(result.current.connection).toBe('live');
    await act(async () => { await vi.advanceTimersByTimeAsync(10000) });
    expect(socket.readyState).toBe(3);
    expect(result.current.connection).toBe('reconnecting');
    expect(result.current.epochs[device.id]).toBeUndefined();
  });

  it('keeps a responsive heartbeat connection live without rerendering on pong', async () => {
    const lab = await start();
    for (let i = 0; i < 6; i++) {
      await act(async () => { await vi.advanceTimersByTimeAsync(10000) });
      const beforePong = lab.renderCount;
      act(() => lab.socket.message({ type: 'pong', timestamp: new Date().toISOString() }));
      expect(lab.renderCount).toBe(beforePong);
    }
    expect(lab.socket.readyState).toBe(Socket.OPEN);
    expect(lab.result.current.connection).toBe('live');
  });

  it('resubscribes from the retained stream cursor after transport loss', async () => {
    const { socket } = await start();
    act(() => socket.message({ type: 'serial', record: { device_id: device.id, stream_id: 'stream', seq: 4, timestamp: '2026-10-19T12:00:00Z', direction: 'rx', text: 'retained' } }));
    act(() => socket.close());
    await act(async () => { await vi.advanceTimersByTimeAsync(1600); Socket.instances.at(-1)!.open() });
    expect(Socket.instances.at(-1)!.sent).toContainEqual({ type: 'subscribe', device_id: device.id, after: 4, stream_id: 'stream' });
  });

  it.each([4401, 1008])('ends an unauthorized session for close code %i without reconnecting', async code => {
    const { result, socket, unauthorized } = await start();
    act(() => socket.close(code));
    await act(async () => { await vi.advanceTimersByTimeAsync(16000) });
    expect(unauthorized).toHaveBeenCalledTimes(1);
    expect(Socket.instances).toHaveLength(1);
    expect(result.current.epochs).toEqual({});
  });
});
