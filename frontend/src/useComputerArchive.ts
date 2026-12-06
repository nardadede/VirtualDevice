import { useEffect, useState } from 'react';

function readComputerArchive(key: string | undefined): Set<string> {
  if (!key) return new Set();
  try {
    const ids: unknown = JSON.parse(localStorage.getItem(key) ?? '[]');
    if (Array.isArray(ids)) return new Set(ids.filter((id): id is string => typeof id === 'string'));
  } catch {
    // Storage may be disabled or contain settings from an older browser session.
  }
  return new Set();
}

export function useComputerArchive(accountId?: string) {
  const archiveKey = accountId && `virtualdevice:computer-archive:${accountId}`;
  const [archivedIds, setArchivedIds] = useState(() => readComputerArchive(archiveKey));
  const [archiveError, setArchiveError] = useState('');

  useEffect(() => {
    if (!archiveKey) return;
    const sync = (event: StorageEvent) => {
      if (event.key === archiveKey || event.key === null) setArchivedIds(readComputerArchive(archiveKey));
    };
    window.addEventListener('storage', sync);
    return () => window.removeEventListener('storage', sync);
  }, [archiveKey]);

  function updateArchive(id: string, archive: boolean) {
    if (!archiveKey) return;
    const next = readComputerArchive(archiveKey);
    if (archive) next.add(id);
    else next.delete(id);
    try {
      localStorage.setItem(archiveKey, JSON.stringify([...next]));
      setArchivedIds(next);
      setArchiveError('');
    } catch {
      setArchiveError('Arşiv tercihi bu tarayıcıya kaydedilemedi.');
    }
  }

  return { archivedIds, archiveError, updateArchive };
}
