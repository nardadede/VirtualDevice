// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import ExperimentPanel from './ExperimentPanel';
import { ApiError } from './api';
import { downloadExperimentReport, type ExperimentEvent, type ExperimentSummary } from './experimentReport';
import type { Device, User } from './model';

vi.mock('./experimentReport', async importOriginal => ({
  ...await importOriginal<typeof import('./experimentReport')>(),
  downloadExperimentReport: vi.fn(),
}));

const device: Device = { id: 'pc:r4', agent_id: 'pc', name: 'Masa 1', board: 'Uno R4 Minima', port: 'COM3', simulated: false, online: true, status: 'available', baudrate: 115200, flash_supported: true, flash_offset: 16384, controller: null, stream_id: 'stream', last_seq: 0, latest_telemetry: {}, last_seen: null };
const user: User = { id: 'u1', name: 'Ece', email: 'ece@example.test', role: 'operator' };
const experiment: ExperimentSummary = { id: 'exp1', device_id: device.id, device_name: device.name, board: device.board, agent_id: device.agent_id, simulated: false, started_at: '2026-11-25T10:00:00Z', started_by: 'Ece', ended_at: null, ended_by: null, dropped_events: 0, event_count: 0 };
const base = '/devices/pc%3Ar4/experiments';

function recordingApi(initial?: ExperimentSummary) {
  let current = initial && { ...initial };
  const events: ExperimentEvent[] = [];
  return vi.fn(async (path: string, init?: RequestInit) => {
    if (path === base && init?.method === 'POST') {
      current = { ...experiment };
      return { experiment: current };
    }
    if (path === base) return { experiments: current ? [current] : [] };
    if (current && path === base + '/exp1/notes' && init?.method === 'POST') {
      const event: ExperimentEvent = { id: events.length + 1, timestamp: current.started_at, kind: 'note', text: JSON.parse(String(init.body)).text, actor: 'Ece' };
      events.push(event);
      current = { ...current, event_count: events.length };
      return { event };
    }
    if (current && path === base + '/exp1/finish' && init?.method === 'POST') {
      current = { ...current, ended_by: 'Ece', ended_at: '2026-11-25T10:01:00Z' };
      return { experiment: current };
    }
    if (current && (path === base + '/exp1?limit=30' || path === base + '/exp1')) return { experiment: current, events: [...events] };
    throw new Error('Unexpected request ' + path);
  });
}

type Request = Parameters<typeof ExperimentPanel>[0]['request'];
afterEach(() => { cleanup(); vi.clearAllMocks() });

it('starts a board recording, adds a team observation, finishes and downloads the frozen evidence', async () => {
  const request = recordingApi();
  render(<ExperimentPanel device={device} user={user} request={request as Request}/>);
  fireEvent.click(await screen.findByRole('button', { name: 'Deneyi başlat' }));
  const note = await screen.findByRole('textbox', { name: 'Gözlem notu' });
  fireEvent.change(note, { target: { value: 'Kartın LED’i yandı.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Notu ekle' }));
  await screen.findByText('Kartın LED’i yandı.');
  await screen.findByText('Gözlem notu kaydedildi.');
  expect(screen.queryByRole('button', { name: 'Raporu indir' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Deneyi bitir' }));
  const download = await screen.findByRole('button', { name: 'Raporu indir' });
  await waitFor(() => expect((download as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(download);
  await waitFor(() => expect(downloadExperimentReport).toHaveBeenCalledWith(expect.objectContaining({
    experiment: expect.objectContaining({ id: 'exp1', ended_by: 'Ece' }),
    events: [expect.objectContaining({ kind: 'note', text: 'Kartın LED’i yandı.' })],
  })));
  expect(screen.queryByRole('textbox', { name: 'Gözlem notu' })).toBeNull();
});

it('allows a viewer to add a physical observation to a teammate’s recording', async () => {
  const request = recordingApi(experiment);
  render(<ExperimentPanel device={device} user={{ ...user, role: 'viewer' }} request={request as Request}/>);
  fireEvent.change(await screen.findByRole('textbox', { name: 'Gözlem notu' }), { target: { value: 'LED söndü.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Notu ekle' }));
  await screen.findByText('LED söndü.');
  expect((await screen.findByRole('list', { name: 'Deney olayları' })).tabIndex).toBe(0);
  expect(screen.queryByRole('button', { name: 'Deneyi başlat' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Deneyi bitir' })).toBeNull();
});

it('preserves the draft on failure without silently retrying a note', async () => {
  const api = recordingApi(experiment);
  const request = vi.fn((path: string, init?: RequestInit) => path.endsWith('/notes') ? Promise.reject(new Error('Bağlantı kesildi.')) : api(path, init));
  render(<ExperimentPanel device={device} user={user} request={request as Request}/>);
  const input = await screen.findByRole('textbox', { name: 'Gözlem notu' }) as HTMLTextAreaElement;
  fireEvent.change(input, { target: { value: 'LED yandı.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Notu ekle' }));
  expect((await screen.findByRole('alert')).textContent).toContain('Bağlantı kesildi.');
  expect(input.value).toBe('LED yandı.');
  expect(request.mock.calls.filter(([path]) => path.endsWith('/notes'))).toHaveLength(1);
});

it('keeps a late detail response from replacing the selected historical report', async () => {
  let resolveFirst!: (value: unknown) => void;
  const deferred = new Promise(resolve => { resolveFirst = resolve });
  const previous = { ...experiment, id: 'older', ended_at: '2026-11-25T08:00:00Z' };
  const oldEvent: ExperimentEvent = { id: 1, timestamp: previous.ended_at, kind: 'note', text: 'Önceki deneyin notu' };
  const request = vi.fn(async (path: string) => {
    if (path === base) return { experiments: [experiment, previous] };
    if (path === base + '/exp1?limit=30') return deferred;
    return { experiment: previous, events: [oldEvent] };
  });
  render(<ExperimentPanel device={device} user={user} request={request as Request}/>);
  fireEvent.change(await screen.findByRole('combobox', { name: 'Deney seç' }), { target: { value: 'older' } });
  await screen.findByText(oldEvent.text);
  await act(async () => { resolveFirst({ experiment, events: [] }); await deferred });
  expect(screen.getByText(oldEvent.text)).toBeDefined();
  expect(screen.queryByRole('button', { name: 'Deneyi bitir' })).toBeNull();
});

it('shows the specific server reason when a note reaches the recording limit', async () => {
  const api = recordingApi(experiment);
  const message = 'Bu deney için 200 gözlem notu sınırına ulaşıldı.';
  const request = (path: string, init?: RequestInit) => path.endsWith('/notes') ? Promise.reject(new ApiError(message, 409, message)) : api(path, init);
  render(<ExperimentPanel device={device} user={user} request={request as Request}/>);
  fireEvent.change(await screen.findByRole('textbox', { name: 'Gözlem notu' }), { target: { value: 'Yeni gözlem' } });
  fireEvent.click(screen.getByRole('button', { name: 'Notu ekle' }));
  expect((await screen.findByRole('alert')).textContent).toContain(message);
});

it('keeps an unsent observation with its recording when a teammate starts another experiment', async () => {
  vi.useFakeTimers();
  try {
    const next = { ...experiment, id: 'exp2', started_by: 'Bora' };
    let records = [experiment];
    const request = vi.fn(async (path: string) => path === base ? { experiments: records } : { experiment: records[0], events: [] });
    await act(async () => { render(<ExperimentPanel device={device} user={user} request={request as Request}/>) });
    fireEvent.change(screen.getByRole('textbox', { name: 'Gözlem notu' }), { target: { value: 'Yalnızca önceki deneyde gözledim.' } });
    records = [next, { ...experiment, ended_at: '2026-11-25T10:02:00Z' }];
    await act(async () => { await vi.advanceTimersByTimeAsync(5000) });
    expect(screen.getByText(/Bora başlattı/)).toBeDefined();
    expect((screen.getByRole('textbox', { name: 'Gözlem notu' }) as HTMLTextAreaElement).value).toBe('');
    expect((screen.getByRole('button', { name: 'Notu ekle' }) as HTMLButtonElement).disabled).toBe(true);
  } finally { vi.useRealTimers() }
});
