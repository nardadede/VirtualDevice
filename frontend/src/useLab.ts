import { useCallback, useEffect, useRef, useState } from 'react';
import { useComputerArchive } from './useComputerArchive';
import { api, ApiError, devicePath, workspacePrefix, type ApiInit } from './api';
import { appendRecords, effectiveDeviceRole, emptyStream, latestSeenDevice, mergeDeviceSnapshot, mergeJobs, updateDeviceFromSerial, type Activity, type Agent, type Device, type FirmwareJob, type SerialRecord, type StreamState, type User } from './model';

type Frame =
  | { type: 'snapshot'; devices: Device[]; restricted?: boolean; access_changed?: boolean }
  | { type: 'device'; device: Device }
  | { type: 'serial'; record: SerialRecord }
  | { type: 'replay'; device_id: string; records: SerialRecord[]; stream_id: string; gap: boolean }
  | { type: 'firmware'; job: FirmwareJob }
  | { type: 'activity'; event: Activity }
  | { type: 'pong'; timestamp: string };

export function useLab(user: User, onUnauthorized: () => void, connectedComputersOnly = false) {
  const [devices, setDevices] = useState<Device[]>([]);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [events, setEvents] = useState<Activity[]>([]);
  const [jobs, setJobs] = useState<Record<string, FirmwareJob[]>>({});
  const [streams, setStreams] = useState<Record<string, StreamState>>({});
  const [epochs, setEpochs] = useState<Record<string, number>>({});
  const archive = useComputerArchive(user.id);
  const [requestedId, setSelectedId] = useState<string | null>(null);
  const activeHosts = new Set(agents.filter(agent => agent.online && !agent.revoked).map(agent => agent.id));
  const revokedHosts = new Set(agents.filter(agent => agent.revoked).map(agent => agent.id));
  const eligibleDevices = devices.filter(device => !revokedHosts.has(device.agent_id) &&
    (!archive.archivedIds.has(device.agent_id) || activeHosts.has(device.agent_id)));
  const connectedDevices = eligibleDevices.filter(device =>
    activeHosts.has(device.agent_id) || device.online || device.status === 'recovering' || device.status === 'flashing');
  const lastSeen = latestSeenDevice(eligibleDevices);
  const listedDevices = !connectedComputersOnly ? eligibleDevices
    : connectedDevices.length ? connectedDevices : lastSeen ? [lastSeen] : [];
  const selectedId = (listedDevices.find(device => device.id === requestedId) ??
    listedDevices.find(device => device.online) ?? listedDevices[0])?.id ?? null;
  if (requestedId !== selectedId) setSelectedId(selectedId);
  const [connection, setConnection] = useState<'connecting' | 'live' | 'reconnecting' | 'offline'>('connecting');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [restricted, setRestricted] = useState(false);
  const socketRef = useRef<WebSocket | null>(null);
  const selectedRef = useRef<string | null>(null);
  const streamsRef = useRef<Record<string, StreamState>>({});
  const epochsRef = useRef<Record<string, number>>({});
  const devicesRef = useRef<Device[]>([]);
  const visibleIdsRef = useRef(new Set<string>());
  const restrictedRef = useRef(false);
  const leaseRevisions = useRef<Record<string, number>>({});
  const connectionGeneration = useRef(0);
  const active = useRef(false);
  const lifetime = useRef(0);
  const inventoryRevision = useRef(0);
  const agentRequestRevision = useRef(0);
  const deviceObservations = useRef<Record<string, Device>>({});
  devicesRef.current = devices;
  epochsRef.current = epochs;
  selectedRef.current = selectedId;
  const bumpGeneration = useCallback(() => { connectionGeneration.current++ }, []);
  const matchesObservedControl = useCallback((id: string, observed: Device | undefined, result: Device) => {
    const latest = deviceObservations.current[id];
    return latest === observed || Boolean(latest && latest.access === result.access && latest.online === result.online && latest.status === result.status
      && latest.stream_id === result.stream_id && latest.controller?.epoch === result.controller?.epoch);
  }, []);

  const request = useCallback(async <T,>(path: string, init?: ApiInit): Promise<T> => {
    const started = lifetime.current;
    try { return await api<T>(path, init) }
    catch (error) { if (active.current && started === lifetime.current && error instanceof ApiError && error.status === 401) onUnauthorized(); throw error }
  }, [onUnauthorized]);

  const upsertDevice = useCallback((device: Device) => {
    inventoryRevision.current++;
    visibleIdsRef.current.add(device.id);
    setDevices(previous => [...previous.filter(d => d.id !== device.id), mergeDeviceSnapshot(previous.find(d => d.id === device.id), device)].sort((a, b) => a.name.localeCompare(b.name)));
    setEpochs(previous => {
      if (previous[device.id] === undefined || (device.access !== 'viewer' && device.controller?.epoch === previous[device.id] && device.online)) return previous;
      const next = { ...previous }; delete next[device.id]; return next;
    });
  }, []);
  const hasVisibleDevice = useCallback((id: string) => visibleIdsRef.current.has(id), []);
  const upsertJob = useCallback((job: FirmwareJob) => {
    if (!restrictedRef.current || hasVisibleDevice(job.device_id)) {
      setJobs(previous => ({ ...previous, [job.device_id]: mergeJobs(previous[job.device_id] ?? [], [job]) }));
    }
  }, [hasVisibleDevice]);
  const loadJobs = useCallback(async (id: string) => {
    const generation = connectionGeneration.current;
    try {
      const result = await request<{ jobs: FirmwareJob[] }>(`${devicePath(id)}/firmware`);
      if (active.current && generation === connectionGeneration.current) setJobs(previous => ({ ...previous, [id]: mergeJobs(previous[id] ?? [], result.jobs) }));
    } catch (error) {
      if (active.current && generation === connectionGeneration.current) setError(error instanceof Error ? error.message : 'Kartın yazılım yükleme geçmişi alınamadı.');
    }
  }, [request]);
  const updateStream = useCallback((id: string, records: SerialRecord[], gap = false, streamId?: string) => {
    const next = { ...streamsRef.current, [id]: appendRecords(streamsRef.current[id] ?? emptyStream(), records, gap, streamId) };
    streamsRef.current = next; setStreams(next);
  }, []);
  const reconcileStream = useCallback((device: Device) => {
    const stream = streamsRef.current[device.id];
    if (stream && device.stream_id && stream.streamId !== device.stream_id) updateStream(device.id, [], false, device.stream_id);
  }, [updateStream]);

  const applyInventory = useCallback((devices: Device[], isRestricted?: boolean) => {
    const list = [...devices].sort((a, b) => a.name.localeCompare(b.name));
    const visible = new Map(list.map(device => [device.id, device]));
    visibleIdsRef.current = new Set(visible.keys());
    const visibleEntries = <T,>(state: Record<string, T>) => Object.fromEntries(Object.entries(state).filter(([id]) => visible.has(id)));
    if (isRestricted !== undefined) {
      restrictedRef.current = isRestricted;
      setRestricted(isRestricted);
    }
    streamsRef.current = visibleEntries(streamsRef.current);
    setStreams(streamsRef.current);
    setJobs(visibleEntries);
    epochsRef.current = Object.fromEntries(Object.entries(epochsRef.current).filter(([id]) => visible.has(id) && visible.get(id)?.access !== 'viewer'));
    setEpochs(epochsRef.current);
    devicesRef.current = list;
    setDevices(list);
  }, []);

  const refresh = useCallback(async () => {
    const generation = connectionGeneration.current;
    const revision = inventoryRevision.current;
    const agentRevision = ++agentRequestRevision.current;
    const results = await Promise.allSettled([
      request<{ devices: Device[]; restricted?: boolean }>('/devices'), request<{ agents: Agent[] }>('/agents'), request<{ events: Activity[] }>('/activity?limit=100'),
    ]);
    if (!active.current || generation !== connectionGeneration.current) return;
    if (results[0].status === 'fulfilled' && revision === inventoryRevision.current) {
      applyInventory(results[0].value.devices, results[0].value.restricted);
    }
    if (results[1].status === 'fulfilled' && agentRevision === agentRequestRevision.current) setAgents(results[1].value.agents);
    if (results[2].status === 'fulfilled') {
      const incoming = results[2].value.events;
      setEvents(previous => [...new Map([...incoming, ...previous].map(event => [event.id, event])).values()]
        .filter(event => !restrictedRef.current || event.device_id === null || hasVisibleDevice(event.device_id))
        .sort((a, b) => Date.parse(b.timestamp) - Date.parse(a.timestamp)).slice(0, 100));
    }
    const failed = results.find(r => r.status === 'rejected');
    if (failed?.status === 'rejected') setError(failed.reason instanceof Error ? failed.reason.message : 'Çalışma alanındaki bilgiler güncellenemedi.');
    setLoading(false);
  }, [request, applyInventory, hasVisibleDevice]);

  useEffect(() => {
    active.current = true;
    lifetime.current++;
    let alive = true;
    let retry: ReturnType<typeof setTimeout>;
    let attempts = 0;
    let lastReceived = Date.now();
    let socket: WebSocket | null = null;
    let openedBefore = false;
    void refresh();
    const refreshAgents = () => {
      const generation = connectionGeneration.current;
      const revision = ++agentRequestRevision.current;
      void request<{ agents: Agent[] }>('/agents').then(r => {
        if (alive && generation === connectionGeneration.current && revision === agentRequestRevision.current) setAgents(r.agents);
      }).catch(() => undefined);
    };
    const subscribe = () => {
      const id = selectedRef.current;
      if (id && socket?.readyState === WebSocket.OPEN) {
        const stream = streamsRef.current[id];
        socket.send(JSON.stringify({ type: 'subscribe', device_id: id, after: stream?.lastSeq ?? 0, stream_id: stream?.streamId ?? null }));
      }
    };
    function connect() {
      if (!alive) return;
      setConnection(attempts ? 'reconnecting' : 'connecting');
      socket = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}${workspacePrefix()}/ws/browser`);
      socketRef.current = socket;
      socket.onopen = () => {
        if (!alive) return;
        attempts = 0; lastReceived = Date.now(); setConnection('live'); subscribe();
        if (openedBefore) {
          void refresh();
          if (selectedRef.current) void loadJobs(selectedRef.current);
        }
        openedBefore = true;
      };
      socket.onmessage = event => {
        if (!alive) return;
        lastReceived = Date.now();
        try {
          const frame = JSON.parse(String(event.data)) as Frame;
          switch (frame.type) {
            case 'snapshot': {
              inventoryRevision.current++;
              const list = frame.devices;
              const visibleIds = new Set(list.map(device => device.id));
              const scopeChanged = frame.access_changed || (frame.restricted !== undefined && frame.restricted !== restrictedRef.current)
                || (frame.restricted && devicesRef.current.some(current => !visibleIds.has(current.id)));
              if (scopeChanged) {
                bumpGeneration();
                setEvents([]);
                setAgents([]);
              }
              deviceObservations.current = Object.fromEntries(list.map(device => [device.id, device]));
              list.forEach(reconcileStream);
              applyInventory(list, frame.restricted);
              setLoading(false);
              if (scopeChanged) {
                void refresh();
                const selected = selectedRef.current;
                if (selected && hasVisibleDevice(selected)) void loadJobs(selected);
              }
              break;
            }
            case 'device': deviceObservations.current[frame.device.id] = frame.device; reconcileStream(frame.device); upsertDevice(frame.device); break;
            case 'serial':
              if (restrictedRef.current && !hasVisibleDevice(frame.record.device_id)) break;
              inventoryRevision.current++; updateStream(frame.record.device_id, [frame.record]); setDevices(previous => previous.map(d => updateDeviceFromSerial(d, frame.record))); break;
            case 'replay':
              if (restrictedRef.current && !hasVisibleDevice(frame.device_id)) break;
              inventoryRevision.current++;
              updateStream(frame.device_id, frame.records, frame.gap, frame.stream_id);
              setDevices(previous => previous.map(device => frame.records.reduce(updateDeviceFromSerial, device)));
              break;
            case 'firmware': upsertJob(frame.job); break;
            case 'activity':
              if (restrictedRef.current && frame.event.device_id !== null && !hasVisibleDevice(frame.event.device_id)) break;
              setEvents(previous => [frame.event, ...previous.filter(e => e.id !== frame.event.id)].slice(0, 100));
              if (['agent_connected', 'agent_reconnected', 'agent_disconnected',
                'agent_pairing_revoked', 'agent_pairing_emergency_revoked'].includes(frame.event.kind)) refreshAgents();
              break;
          }
        } catch { setError('Canlı verinin bir bölümü okunamadı. Bağlantı yeniden kurulduğunda veri akışı güncellenecek.') }
      };
      socket.onerror = () => { if (alive) setConnection('offline') };
      socket.onclose = event => {
        if (!alive) return;
        bumpGeneration(); epochsRef.current = {}; setEpochs({});
        if (event.code === 4401 || event.code === 1008) { onUnauthorized(); return }
        setConnection('reconnecting');
        const delay = Math.min(1000 * 2 ** attempts++, 15000) + Math.random() * 500;
        retry = setTimeout(connect, delay);
      };
    }
    connect();
    const ping = setInterval(() => {
      if (socket?.readyState === WebSocket.OPEN) {
        if (Date.now() - lastReceived > 35000) socket.close();
        else socket.send(JSON.stringify({ type: 'ping' }));
      }
    }, 10000);
    const poll = setInterval(refreshAgents, 15000);
    return () => {
      alive = false; active.current = false; bumpGeneration(); clearTimeout(retry); clearInterval(ping); clearInterval(poll);
      socket?.close(); socketRef.current = null;
    };
  }, [user.id, refresh, request, onUnauthorized, updateStream, upsertDevice, upsertJob, bumpGeneration, loadJobs, reconcileStream, applyInventory, hasVisibleDevice]);

  useEffect(() => {
    const socket = socketRef.current;
    if (selectedId && socket?.readyState === WebSocket.OPEN) {
      const stream = streamsRef.current[selectedId];
      socket.send(JSON.stringify({ type: 'subscribe', device_id: selectedId, after: stream?.lastSeq ?? 0, stream_id: stream?.streamId ?? null }));
    }
    if (selectedId) void loadJobs(selectedId);
  }, [selectedId, loadJobs]);

  useEffect(() => {
    let renewing = false;
    const interval = setInterval(async () => {
      if (renewing || socketRef.current?.readyState !== WebSocket.OPEN) return;
      renewing = true;
      for (const [id, epoch] of Object.entries(epochsRef.current)) {
        const revision = leaseRevisions.current[id] ?? 0;
        const generation = connectionGeneration.current;
        const observed = deviceObservations.current[id];
        const device = devicesRef.current.find(d => d.id === id);
        if (!device || device.access === 'viewer' || !device.online || device.status === 'flashing' || device.status === 'recovering' || device.controller?.epoch !== epoch) continue;
        try {
          const result = await request<{ epoch: number; device: Device }>(`${devicePath(id)}/control`, { method: 'POST' });
          if (revision !== (leaseRevisions.current[id] ?? 0) || generation !== connectionGeneration.current || !matchesObservedControl(id, observed, result.device)) continue;
          upsertDevice(result.device); setEpochs(previous => ({ ...previous, [id]: result.epoch }));
        } catch (e) {
          if (revision !== (leaseRevisions.current[id] ?? 0) || generation !== connectionGeneration.current) continue;
          setEpochs(previous => { const next = { ...previous }; delete next[id]; return next });
          const detail = e instanceof Error ? e.message : 'Bağlantı kurulamadı.';
          setError(`Kartın kontrol süresi yenilenemedi. Komut göndermeden önce kontrolü yeniden alın. ${detail}`);
        }
      }
      renewing = false;
    }, 10000);
    return () => clearInterval(interval);
  }, [request, upsertDevice, matchesObservedControl]);

  const acquire = async (id: string) => {
    const device = devicesRef.current.find(candidate => candidate.id === id);
    if (!device || effectiveDeviceRole(user, device) !== 'operator') throw new Error('Bu kart için kontrol yetkisi gerekiyor.');
    const revision = (leaseRevisions.current[id] ?? 0) + 1;
    leaseRevisions.current[id] = revision;
    const generation = connectionGeneration.current;
    const observed = deviceObservations.current[id];
    const result = await request<{ epoch: number; device: Device }>(`${devicePath(id)}/control`, { method: 'POST' });
    if (revision !== leaseRevisions.current[id] || generation !== connectionGeneration.current || !matchesObservedControl(id, observed, result.device)) throw new Error('Kontrol alınırken kartın durumu veya bağlantısı değişti. Kart çevrimiçiyken yeniden deneyin.');
    upsertDevice(result.device); setEpochs(previous => ({ ...previous, [id]: result.epoch }));
  };
  const release = async (id: string) => {
    const generation = connectionGeneration.current;
    const observed = deviceObservations.current[id];
    leaseRevisions.current[id] = (leaseRevisions.current[id] ?? 0) + 1;
    const revision = leaseRevisions.current[id];
    const previousEpoch = epochsRef.current[id];
    const remaining = { ...epochsRef.current }; delete remaining[id]; epochsRef.current = remaining; setEpochs(remaining);
    try {
      const result = await request<{ device: Device }>(`${devicePath(id)}/control`, { method: 'DELETE' });
      if (revision !== leaseRevisions.current[id] || generation !== connectionGeneration.current || !matchesObservedControl(id, observed, result.device)) return;
      upsertDevice(result.device); setEpochs(previous => { const next = { ...previous }; delete next[id]; return next });
    } catch (e) {
      const latest = deviceObservations.current[id];
      if (leaseRevisions.current[id] === revision && generation === connectionGeneration.current && previousEpoch !== undefined
        && (latest === observed || (latest?.online && latest.controller?.epoch === previousEpoch))) setEpochs(previous => ({ ...previous, [id]: previousEpoch }));
      throw e;
    }
  };
  const clearTerminal = (id: string) => {
    const current = streamsRef.current[id];
    if (current) { const next = { ...streamsRef.current, [id]: { ...current, records: [], gap: false } }; streamsRef.current = next; setStreams(next) }
  };
  return { devices, eligibleDevices, listedDevices, archive, agents, events, jobs, streams, epochs, selectedId, setSelectedId, connection, error, setError, loading, restricted, request, refresh, acquire, release, clearTerminal, upsertJob };
}
