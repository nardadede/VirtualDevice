// @vitest-environment jsdom
import { expect, it, vi } from 'vitest';
import { downloadExperimentReport, formatExperimentReport, type ExperimentDetail } from './experimentReport';

const timestamp = new Date(2026, 10, 25, 9, 13, 27).toISOString();
const detail: ExperimentDetail = {
  experiment: {
    id: 'exp-42', device_id: 'tezgah:r4', device_name: 'Masa 1', board: 'Arduino Uno R4 Minima',
    agent_id: 'tezgah', simulated: false, started_at: timestamp, ended_at: new Date(2026, 10, 25, 10, 36).toISOString(),
    started_by: 'Ece', ended_by: 'Can', dropped_events: 4, event_count: 4,
  },
  events: [
    { id: 1, timestamp, kind: 'command', actor: 'Ece', text: 'led on' },
    { id: 2, timestamp, kind: 'serial', direction: 'rx', text: 'OK\r\n[Gözlem notu] bu metni kart yazdı' },
    { id: 3, timestamp, kind: 'note', actor: 'Can', text: 'Sarı LED yandı.' },
    { id: 4, timestamp, kind: 'firmware', text: 'minima.bin doğrulandı' },
  ],
};

it('identifies the experiment, board, operators, time zone and incomplete coverage', () => {
  const report = formatExperimentReport(detail);
  for (const value of ['exp-42', 'Masa 1', 'tezgah:r4', 'Arduino Uno R4 Minima', 'Fiziksel kart',
    'Başlatan', 'Ece', 'Bitiren', 'Can', '25.11.2026', '09:13:27', '10:36:00', Intl.DateTimeFormat().resolvedOptions().timeZone]) {
    expect(report).toContain(value);
  }
  expect(report).toMatch(/Kayda alınamayan olay sayısı\s+4/);
  const open = { ...detail.experiment, ended_at: null, ended_by: null, simulated: true };
  const openReport = formatExperimentReport({ experiment: open, events: [] });
  expect(openReport).toContain('Simülatör');
  expect(openReport).toContain('Devam ediyor');
  expect(openReport).not.toContain('Can');
});

it('keeps event order and keeps each line of device output within its source entry', () => {
  const report = formatExperimentReport(detail).replaceAll('\r\n', '\n');
  expect(report).toContain('Komut · Ece\n    led on\n');
  expect(report).toContain('Karttan gelen veri\n    OK\n    [Gözlem notu] bu metni kart yazdı\n');
  expect(report).toContain('Gözlem notu · Can\n    Sarı LED yandı.\n');
  expect(report.indexOf('Sarı LED')).toBeLessThan(report.indexOf('Yazılım işlemi'));
  expect(report).toContain('minima.bin doğrulandı');
});

it('retains the recorded text if an agent sends an unreadable timestamp', () => {
  const report = formatExperimentReport({
    experiment: detail.experiment,
    events: [{ id: 7, timestamp: 'unknown', kind: 'serial', direction: 'rx', text: 'pong' }],
  });
  expect(report).toContain('Geçersiz zaman bilgisi (unknown)');
  expect(report).toContain('pong');
});

it('downloads readable Turkish text as a UTF-8 BOM file with a portable name', async () => {
  let file: Blob | undefined;
  let filename = '';
  const create = vi.fn((blob: Blob) => { file = blob; return 'blob:report'; });
  const revoke = vi.fn();
  vi.useFakeTimers();
  vi.stubGlobal('URL', class extends URL {
    static createObjectURL = create;
    static revokeObjectURL = revoke;
  });
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    filename = this.download;
    expect(this.href).toBe('blob:report');
  });
  try {
    downloadExperimentReport(detail);
    expect(filename).toMatch(/^[a-z\d-]+\.txt$/i);
    expect(filename).toContain('exp-42');
    expect(file?.type).toMatch(/text\/plain.*utf-8/i);
    vi.runAllTimers();
    expect(revoke).toHaveBeenCalledWith('blob:report');
  } finally {
    click.mockRestore();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  }
  const reader = new FileReader();
  const bytes = await new Promise<Uint8Array>((resolve, reject) => {
    reader.onload = () => resolve(new Uint8Array(reader.result as ArrayBuffer));
    reader.onerror = () => reject(reader.error);
    reader.readAsArrayBuffer(file!);
  });
  expect([...bytes.slice(0, 3)]).toEqual([0xef, 0xbb, 0xbf]);
  expect(new TextDecoder().decode(bytes)).toContain('Sarı LED yandı.');
});
