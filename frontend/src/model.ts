export interface User { id: string; email: string; name: string; role: 'operator' | 'viewer'; can_manage_access?: boolean }
export interface Controller { user_id: string; name: string; epoch: number; expires_at: string }
export type SerialState = 'ready' | 'opening' | 'not_present' | 'access_denied' | 'port_busy' | 'serial_error'
  | 'bootloader' | 'programming' | 'recovery_required';
export interface Device {
  id: string; agent_id: string; name: string; port: string; board: string; online: boolean;
  status: 'available' | 'in_use' | 'flashing' | 'offline' | 'recovering'; simulated: boolean;
  baudrate: number; flash_supported: boolean; flash_offset: number | null; controller: Controller | null;
  stream_id: string | null; last_seq: number; latest_telemetry: Record<string, number>; last_seen: string | null;
  access?: User['role'];
  serial_state?: SerialState | null;
}
export interface SerialRecord {
  device_id: string; stream_id: string; seq: number; timestamp: string;
  direction: 'rx' | 'tx' | 'system'; text: string; telemetry?: Record<string, number>;
}
export interface FirmwareJob {
  id: string; device_id: string; filename: string; size: number; sha256: string;
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'unknown'; progress: number;
  message: string; created_at: string; updated_at: string; simulated: boolean;
  phase?: 'preparing' | 'backing_up' | 'writing' | 'verifying' | 'rolling_back' | 'completed' | 'recovery_required';
  integrity?: 'pending' | 'verified' | 'failed';
  rollback_status?: 'none' | 'ready' | 'running' | 'succeeded' | 'failed' | 'unavailable';
  backup_sha256?: string | null;
}
export interface Activity { id: string; timestamp: string; kind: string; device_id: string | null; actor: string; message: string }
function compareTimestamps(left: string, right: string): number {
  const milliseconds = Date.parse(left) - Date.parse(right);
  if (milliseconds !== 0) return milliseconds;
  // Python ISO timestamps preserve microseconds that Date.parse truncates.
  const remainder = (value: string) => Number((/\.(\d+)/.exec(value)?.[1] ?? '').padEnd(6, '0').slice(3, 6));
  return remainder(left) - remainder(right);
}
export function mergeJobs(current: FirmwareJob[], incoming: FirmwareJob[]): FirmwareJob[] {
  const jobs = new Map(current.map(job => [job.id, job]));
  for (const job of incoming) {
    const previous = jobs.get(job.id);
    const order = previous ? compareTimestamps(job.updated_at, previous.updated_at) : 1;
    const terminal = (status: FirmwareJob['status']) => status === 'succeeded' || status === 'failed';
    if (!previous || order > 0 || (order === 0 && (!terminal(previous.status) || terminal(job.status)))) {
      const merged = { ...previous, ...job };
      if (previous?.backup_sha256 && !job.backup_sha256) merged.backup_sha256 = previous.backup_sha256;
      jobs.set(job.id, merged);
    }
  }
  return [...jobs.values()].sort((a, b) => compareTimestamps(b.created_at, a.created_at)).slice(0, 100);
}
export interface Agent { id: string; name: string; online: boolean; last_seen: string | null; device_count: number; registered_device_count?: number; simulated: boolean; paired?: boolean; revoked?: boolean }
export interface StreamState {
  streamId: string | null; lastSeq: number; records: SerialRecord[];
  telemetry: { timestamp: string; seq: number; values: Record<string, number> }[];
  gap: boolean; resets: number; recoveredRecords: number; gapCount: number;
}
export const emptyStream = (): StreamState => ({ streamId: null, lastSeq: 0, records: [], telemetry: [], gap: false, resets: 0, recoveredRecords: 0, gapCount: 0 });
export function appendRecords(state: StreamState, records: SerialRecord[], gap = false, announcedStream?: string): StreamState {
  const streamId = announcedStream ?? records.at(-1)?.stream_id ?? state.streamId;
  const reset = state.streamId !== null && streamId !== state.streamId;
  const base = reset ? emptyStream() : state;
  const next = records.filter(r => r.stream_id === streamId && Number.isSafeInteger(r.seq) && r.seq > base.lastSeq)
    .sort((a, b) => a.seq - b.seq);
  const unique = next.filter((r, i) => i === 0 || r.seq !== next[i - 1].seq);
  let cursor = base.lastSeq;
  let missing = gap || reset || state.gap;
  let gapCount = base.gapCount;
  for (const record of unique) {
    if (record.seq > cursor + 1) { missing = true; gapCount++ }
    cursor = record.seq;
  }
  const telemetry = unique.flatMap(r => {
    const values = Object.fromEntries(Object.entries(r.telemetry ?? {}).filter(([, value]) => typeof value === 'number' && Number.isFinite(value)));
    return Object.keys(values).length ? [{ timestamp: r.timestamp, seq: r.seq, values }] : [];
  });
  return { streamId, lastSeq: cursor, records: [...base.records, ...unique].slice(-1000),
    telemetry: [...base.telemetry, ...telemetry].slice(-600), gap: missing, resets: state.resets + (reset ? 1 : 0), gapCount,
    recoveredRecords: base.recoveredRecords + (announcedStream !== undefined && base.lastSeq > 0 && !reset ? unique.length : 0) };
}
export function effectiveDeviceRole(user: Pick<User, 'role'>, device: Device): User['role'] {
  return user.role === 'viewer' || device.access === 'viewer' ? 'viewer' : 'operator';
}
export function ownsControl(user: User, device: Device, epoch: number | undefined, now: number): boolean {
  return effectiveDeviceRole(user, device) === 'operator' && device.online && device.status === 'in_use' && epoch !== undefined
    && device.controller?.user_id === user.id && device.controller.epoch === epoch
    && Date.parse(device.controller.expires_at) > now;
}
export function canResolveFirmware(user: Pick<User, 'role'>, device: Device, agents: Agent[], status: FirmwareJob['status'], connection: string): boolean {
  return effectiveDeviceRole(user, device) === 'operator' && status === 'unknown' && connection === 'live'
    && agents.some(agent => agent.id === device.agent_id && agent.online);
}
export function latestSeenDevice(devices: Device[]): Device | undefined {
  return devices.reduce<Device | undefined>((latest, device) =>
    !latest || (device.last_seen ?? '') > (latest.last_seen ?? '') ? device : latest, undefined);
}

export function filterDevices(devices: Device[], search: string, filter: string, extraLabel?: (device: Device) => string): Device[] {
  const normalize = (text: string) => text.toLocaleLowerCase('tr').normalize('NFD').replace(/\p{M}/gu, '').replaceAll('ı', 'i');
  const query = normalize(search.trim());
  return devices.filter(d => normalize(`${d.name} ${d.board} ${d.port} ${d.agent_id} ${extraLabel?.(d) ?? ''}`).includes(query)
    && (filter === 'all' || (filter === 'online' && d.online) || (filter === 'available' && d.status === 'available') || (filter === 'offline' && !d.online)));
}
export function validCommand(text: string): boolean {
  return text.trim().length > 0 && new TextEncoder().encode(text).length <= 4096;
}
export function updateDeviceFromSerial(device: Device, record: SerialRecord): Device {
  if (device.id !== record.device_id || (device.stream_id === record.stream_id && record.seq <= device.last_seq)) return device;
  const values = Object.fromEntries(Object.entries(record.telemetry ?? {}).filter(([, value]) => Number.isFinite(value)));
  return { ...device, stream_id: record.stream_id, last_seq: record.seq, last_seen: record.timestamp,
    latest_telemetry: { ...(device.stream_id === record.stream_id ? device.latest_telemetry : {}), ...values } };
}
export function mergeDeviceSnapshot(previous: Device | undefined, incoming: Device): Device {
  if (!previous || previous.stream_id !== incoming.stream_id || previous.last_seq <= incoming.last_seq) return incoming;
  return { ...incoming, last_seq: previous.last_seq, last_seen: previous.last_seen, latest_telemetry: previous.latest_telemetry };
}
