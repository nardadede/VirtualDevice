const paths: Record<string, string> = {
  devices: 'M4 3h16v13H4zM8 21h8M12 16v5M8 7h8M8 11h5',
  agents: 'M8 8h8v8H8zM5 3v3M12 3v3M19 3v3M5 18v3M12 18v3M19 18v3M3 5h3M3 12h3M3 19h3M18 5h3M18 12h3M18 19h3',
  activity: 'M3 12h4l3-8 4 16 3-8h4',
  help: 'M9 9a3 3 0 1 1 5 2c-1 .6-2 1-2 3M12 17h.01M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0',
  search: 'm21 21-5-5M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0',
  arrow: 'M5 12h14m-6-6 6 6-6 6',
  chevron: 'm9 5 7 7-7 7',
  terminal: 'm4 6 6 6-6 6M12 18h8',
  chart: 'M4 3v17h17M7 13l4-5 4 3 5-6',
  notebook: 'M7 3h13v18H7a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2ZM9 3v18m3-13h5m-5 4h5',
  upload: 'M12 16V3m-5 5 5-5 5 5M4 16v5h16v-5',
  download: 'M12 3v13m-5-5 5 5 5-5M4 17v4h16v-4',
  pause: 'M8 5v14M16 5v14',
  play: 'm8 5 11 7-11 7Z',
  clear: 'M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14M10 11v6M14 11v6',
  reset: 'M3 10a9 9 0 1 1 2 9M3 3v7h7',
  lock: 'M6 11h12v10H6zM8 11V7a4 4 0 0 1 8 0v4',
  unlock: 'M6 11h12v10H6zM8 11V7a4 4 0 0 1 8 0',
  logout: 'M9 4H4v16h5M10 12h11m-4-4 4 4-4 4',
  login: 'M15 4h5v16h-5M3 12h11m-4-4 4 4-4 4',
  user: 'M8 7a4 4 0 1 0 8 0 4 4 0 0 0-8 0M4 21v-2a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v2',
  warning: 'm12 3 10 18H2L12 3ZM12 9v5M12 17h.01',
  check: 'm5 12 4 4L19 6',
  close: 'm6 6 12 12M6 18 18 6',
  info: 'M12 11v6M12 7h.01M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0',
  link: 'm9 15 6-6M7 17l-2 2a4 4 0 0 1-6-6l5-5a4 4 0 0 1 6 0M17 7l2-2a4 4 0 0 1 6 6l-5 5a4 4 0 0 1-6 0',
  clock: 'M12 6v6l4 2M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0',
};
export function Icon({ name, size = 20 }: { name: string; size?: number }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[name] ?? paths.devices} /></svg>;
}
export function Logo() {
  return <span className="logo" aria-hidden="true"><svg viewBox="0 0 32 32" fill="none"><path d="M5 8h5l6 17 6-17h5L18 29h-4L5 8Z" fill="currentColor"/><path d="m14 3 2 6 2-6" stroke="currentColor" strokeWidth="2" strokeLinecap="round"/></svg></span>;
}
