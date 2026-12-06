import { useEffect, useState, type FormEvent } from 'react';
import { api, devicePath } from './api';
import { downloadExperimentReport, experimentEventLabel, type ExperimentDetail, type ExperimentSummary } from './experimentReport';
import type { Device, User } from './model';
import { Icon } from './visuals';
import './experiment.css';

const formatDate = new Intl.DateTimeFormat('tr-TR', { dateStyle: 'short', timeStyle: 'medium' });
const formatTime = new Intl.DateTimeFormat('tr-TR', { timeStyle: 'medium' });
const dateLabel = (value: string) => formatDate.format(new Date(value));
const previewLimit = 30;

function errorText(error: unknown) {
  return error instanceof Error ? error.message : 'Deney kaydına erişilemedi.';
}

type Props = { device: Device; user: User; request: typeof api };
export default function ExperimentPanel({ device, user, request }: Props) {
  const base = devicePath(device.id) + '/experiments';
  const [experiments, setExperiments] = useState<ExperimentSummary[] | null>(null);
  const [selectedId, setSelectedId] = useState('');
  const [detail, setDetail] = useState<ExperimentDetail | null>(null);
  const [draft, setDraft] = useState<{ experimentId: string; text: string } | null>(null);
  const [savedNoteId, setSavedNoteId] = useState('');
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [listError, setListError] = useState('');
  const [detailError, setDetailError] = useState('');
  const [actionError, setActionError] = useState('');
  const active = experiments?.find(item => !item.ended_at);
  const selected = experiments?.find(item => item.id === selectedId) ?? active ?? experiments?.[0];
  const selectedPath = selected && base + '/' + encodeURIComponent(selected.id);
  const noteText = draft && draft.experimentId === selected?.id ? draft.text : '';
  const visible = detail && detail.experiment.id === selected?.id ? detail : null;
  const error = actionError || listError || detailError;

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const result = await request<{ experiments: ExperimentSummary[] }>(base);
        if (!cancelled) { setExperiments(result.experiments); setListError('') }
      } catch (cause) {
        if (!cancelled) setListError(errorText(cause));
      } finally {
        if (!cancelled) timer = setTimeout(() => void refresh(), 5000);
      }
    }
    void refresh();
    return () => { cancelled = true; clearTimeout(timer) };
  }, [base, request, revision]);

  useEffect(() => {
    if (!selectedPath) return;
    let cancelled = false;
    let retry: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const result = await request<ExperimentDetail>(selectedPath + '?limit=' + previewLimit);
        if (!cancelled) { setDetail(result); setDetailError('') }
      } catch (cause) {
        if (!cancelled) { setDetailError(errorText(cause)); retry = setTimeout(() => void load(), 5000) }
      }
    }
    void load();
    return () => { cancelled = true; clearTimeout(retry) };
  }, [selectedPath, selected?.event_count, selected?.dropped_events, selected?.ended_at, request]);

  async function actOnRecording(action: () => Promise<void>) {
    setBusy(true);
    setActionError('');
    try { await action() } catch (cause) { setActionError(errorText(cause)) }
    finally { setBusy(false); setRevision(value => value + 1) }
  }

  function updateSummary(summary: ExperimentSummary) {
    setExperiments(previous => [summary, ...(previous ?? []).filter(item => item.id !== summary.id)]);
    setSelectedId(summary.id);
  }

  function start() {
    void actOnRecording(async () => {
      const result = await request<{ experiment: ExperimentSummary }>(base, { method: 'POST' });
      updateSummary(result.experiment);
      setDraft(null);
    });
  }

  function finish() {
    void actOnRecording(async () => {
      const result = await request<{ experiment: ExperimentSummary }>(selectedPath + '/finish', { method: 'POST' });
      updateSummary(result.experiment);
      setDraft(null);
    });
  }

  function addNote(event: FormEvent) {
    event.preventDefault();
    const text = noteText.trim();
    if (!selected || !text || busy) return;
    void actOnRecording(async () => {
      await request(selectedPath + '/notes', { method: 'POST', body: JSON.stringify({ text }) });
      setDraft(null);
      setSavedNoteId(selected.id);
    });
  }

  function download() {
    if (!selectedPath || !selected?.ended_at) return;
    void actOnRecording(async () => downloadExperimentReport(await request<ExperimentDetail>(selectedPath)));
  }

  return <section className="experiment-pane" aria-label="Deney kaydı">
    <header className="experiment-heading">
      <div><h3>Deney kaydı</h3><p>Deney boyunca bu kartın komutları, seri çıktısı ve yazılım işlemleri kaydedilir.</p></div>
      {experiments && !active && user.role === 'operator' && <button className="button primary" onClick={start} disabled={busy}><Icon name="play" size={15}/>Deneyi başlat</button>}
      {active && selected?.id !== active.id && <button className="button secondary" onClick={() => setSelectedId(active.id)} disabled={busy}>Süren deneye dön</button>}
    </header>
    {error && <p className="experiment-error" role="alert">{error}</p>}
    {!experiments && !listError && <p role="status">Deneyler yükleniyor…</p>}
    {experiments?.length === 0 && <p className="experiment-empty">Bu kart için henüz deney kaydı yok.{user.role === 'viewer' && ' Bir operatör deneyi başlattığında gözlem ekleyebilirsiniz.'}</p>}
    {experiments && experiments.length > 1 && <label className="experiment-select">Deney seç
      <select value={selected?.id} disabled={busy} onChange={event => { setSelectedId(event.target.value); setActionError(''); setDetailError('') }}>
        {experiments.map(item => <option key={item.id} value={item.id}>{dateLabel(item.started_at)} · {item.started_by}{item.ended_at ? '' : ' · Sürüyor'}</option>)}
      </select>
    </label>}
    {selected && <>
      <div className={'experiment-status ' + (selected.ended_at ? 'finished' : 'recording')}>
        <div><strong><Icon name={selected.ended_at ? 'check' : 'clock'} size={16}/>{selected.ended_at ? 'Deney tamamlandı' : 'Kayıt sürüyor'}</strong>
          <p>{selected.simulated ? 'Sanal kart' : 'Fiziksel kart'} · {selected.board}</p>
          <p>{selected.started_by} başlattı · <time dateTime={selected.started_at}>{dateLabel(selected.started_at)}</time></p>
          {selected.ended_at && <p>{selected.ended_by} bitirdi · <time dateTime={selected.ended_at}>{dateLabel(selected.ended_at)}</time></p>}
        </div>
        {selected.ended_at ? <button className="button secondary" onClick={download} disabled={busy}><Icon name="download" size={15}/>Raporu indir</button>
          : user.role === 'operator' && <button className="button secondary" onClick={finish} disabled={busy}>Deneyi bitir</button>}
      </div>
      {!selected.ended_at && <>
        <p className="experiment-tip">Terminal veya Yazılım sekmesine geçtiğinizde kayıt devam eder.</p>
        <form className="experiment-note" onSubmit={addNote}>
          <label htmlFor="experiment-observation">Gözlem notu</label>
          <textarea id="experiment-observation" rows={2} maxLength={2000} placeholder="Örn. Kart üzerindeki LED’in yandığını gördüm." value={noteText} onChange={event => { setDraft({ experimentId: selected.id, text: event.target.value }); setSavedNoteId('') }} disabled={busy}/>
          <div className="experiment-note-actions">
            {savedNoteId === selected.id && <span role="status">Gözlem notu kaydedildi.</span>}
            <button type="submit" className="button secondary" disabled={!noteText.trim() || busy}>Notu ekle</button>
          </div>
        </form>
      </>}
      <div className="experiment-log">
        <h4>Deney günlüğü</h4>
        {!!selected.dropped_events && <p className="experiment-warning">Kayıt sınırına ulaşıldı. {selected.dropped_events} olay rapora alınamadı.</p>}
        {!visible && !detailError && <p role="status">Günlük yükleniyor…</p>}
        {visible && <>
          {visible.experiment.event_count > visible.events.length && <p>Son {visible.events.length} olay gösteriliyor. Tamamlanan deneyin raporu saklanan tüm olayları içerir.</p>}
          {visible.events.length ? <ol reversed tabIndex={0} aria-label="Deney olayları">{visible.events.slice().reverse().map(event => <li key={event.id} className={'event-' + event.kind}>
            <div><span className="experiment-event-label">{experimentEventLabel(event)}</span>
              {event.actor && <span>{event.actor}</span>}
              <time dateTime={event.timestamp} title={dateLabel(event.timestamp)}>{formatTime.format(new Date(event.timestamp))}</time></div>
            <p>{event.text}</p>
          </li>)}</ol> : <p>{selected.ended_at ? 'Bu deneyde olay kaydedilmedi.' : 'İlk kayıt bekleniyor.'}</p>}
        </>}
      </div>
    </>}
  </section>;
}
