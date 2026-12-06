export interface ExperimentSummary {
  id: string;
  device_id: string;
  device_name: string;
  board: string;
  agent_id: string;
  simulated: boolean;
  started_at: string;
  ended_at: string | null;
  started_by: string;
  ended_by: string | null;
  dropped_events: number;
  event_count: number;
}

export interface ExperimentEvent {
  id: number;
  timestamp: string;
  kind: 'serial' | 'command' | 'firmware' | 'note' | 'gap' | 'reset';
  text: string;
  actor?: string | null;
  direction?: 'rx' | 'tx' | 'system' | null;
}

export interface ExperimentDetail {
  experiment: ExperimentSummary;
  events: ExperimentEvent[];
}

export function experimentEventLabel(event: ExperimentEvent): string {
  switch (event.kind) {
    case 'command': return 'Komut';
    case 'note': return 'Gözlem notu';
    case 'firmware': return 'Yazılım işlemi';
    case 'gap': return 'Kayıt kesintisi';
    case 'reset': return 'Yeni seri akış';
    case 'serial':
      if (event.direction === 'rx') return 'Karttan gelen veri';
      if (event.direction === 'tx') return 'Karta gönderilen veri';
      return 'Seri bağlantı kaydı';
  }
}

const dateFormat = new Intl.DateTimeFormat('tr-TR', {
  dateStyle: 'short', timeStyle: 'medium',
});

const lineBreak = /\r\n|[\r\n\u0085\u2028\u2029]/g;

export function formatExperimentReport({ experiment, events }: ExperimentDetail): string {
  const singleLine = (value: string) => value.replace(lineBreak, ' ');
  const date = (value: string) => {
    const millis = Date.parse(value);
    return Number.isFinite(millis) ? dateFormat.format(millis) : 'Geçersiz zaman bilgisi (' + singleLine(value) + ')';
  };
  const lines = [
    'VirtualDevice deney raporu', '',
    'Deney kimliği  ' + singleLine(experiment.id),
    'Kart           ' + singleLine(experiment.device_name),
    'Kart modeli    ' + singleLine(experiment.board),
    'Kart kimliği   ' + singleLine(experiment.device_id),
    'Bilgisayar     ' + singleLine(experiment.agent_id),
    'Ortam          ' + (experiment.simulated ? 'Simülatör' : 'Fiziksel kart'),
    'Saat dilimi    ' + dateFormat.resolvedOptions().timeZone,
    'Başlangıç      ' + date(experiment.started_at),
    'Başlatan       ' + singleLine(experiment.started_by),
    'Bitiş          ' + (experiment.ended_at ? date(experiment.ended_at) : 'Devam ediyor'),
  ];
  if (experiment.ended_by) lines.push('Bitiren        ' + singleLine(experiment.ended_by));
  lines.push('Kayıtlı olay sayısı         ' + experiment.event_count);
  if (experiment.dropped_events > 0) lines.push('Kayda alınamayan olay sayısı  ' + experiment.dropped_events);
  lines.push('', 'Sunucuya ulaşma sırasına göre deney kaydı',
    'Seri veride kartın bağlı olduğu bilgisayarın bildirdiği saat gösterilir.', '');
  if (!events.length) lines.push('Bu deneyde kayıtlı olay yok.');
  for (const event of events) {
    const author = event.actor ? ' · ' + singleLine(event.actor) : '';
    lines.push(date(event.timestamp) + '  ' + experimentEventLabel(event) + author);
    for (const row of event.text.split(lineBreak)) lines.push('    ' + row);
    lines.push('');
  }
  return lines.join('\r\n');
}

export function downloadExperimentReport(detail: ExperimentDetail): void {
  const { device_id, id } = detail.experiment;
  const safeName = (value: string) => value.replace(/[^A-Za-z0-9-]+/g, '-').slice(0, 80);
  const blob = new Blob(['\uFEFF', formatExperimentReport(detail)], { type: 'text/plain;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = 'virtualdevice-deney-' + safeName(device_id) + '-' + safeName(id) + '.txt';
  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}
