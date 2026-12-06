export class ApiError extends Error {
  status: number;
  detail?: string;
  constructor(message: string, status: number, detail?: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

const controlErrors = new Map<string, string>([
  ['Device not found', 'Kart bulunamadı.'],
  ['Account not found', 'Hesap bulunamadı.'],
  ['Access administrator role required', 'Bu işlem için erişim yönetimi yetkisi gerekiyor.'],
  ['Access manager required', 'Bu işlem için erişim yönetimi yetkisi gerekiyor.'],
  ['Pairing not found', 'Bu bilgisayarın eşleştirmesi bulunamadı.'],
  ['pairing_has_unfinished_firmware', 'Bu bilgisayarda süren bir yazılım işlemi veya bekleyen bir kurtarma var. İşlem bitince tekrar deneyin. Güvenlik riski varsa Acil iptal işlemini kullanın.'],
  ['Another login session controls this device', 'Kartın kontrolü başka bir oturumda.'],
  ['This session does not control the device', 'Bu oturumda kartın kontrolü sizde değil.'],
  ['Operator role required', 'Bu işlem için operatör hesabıyla giriş yapın.'],
  ['Control lease is expired or belongs to another session/epoch', 'Kartın kontrol süresi dolmuş veya kontrol başka bir oturuma geçmiş. Komut göndermek için kontrolü yeniden alın.'],
  ['Session or connection changed during control acquisition', 'Kartın kontrolü alınırken oturum veya bağlantı değişti. Yeniden kontrolü alın.'],
  ['Firmware operation locks this device', 'Yazılım işlemi tamamlanana kadar kart kilitli.'],
  ['Firmware operation awaits completion or recovery', 'Kontrolü alabilmek için yazılım işleminin tamamlanması veya kartın kurtarılması gerekiyor.'],
  ['Cannot release during firmware programming', 'Yazılım yüklenirken kartın kontrolü bırakılamaz.'],
  ['Hardware reset requires a configured board profile', 'Kartı sıfırlayabilmek için bir kart profili tanımlanmalı.'],
  ['Agent offline', 'Kartı sunucuya bağlayan yazılım (Agent) çevrimdışı.'],
  ['Agent or device offline', 'Kart veya kartı sunucuya bağlayan yazılım (Agent) çevrimdışı.'],
  ['Agent changed during operation; outcome uncertain', 'İşlem sırasında kartın bağlantı yazılımı (Agent) değişti. Sonucu doğrulamak için kartın durumunu kontrol edin.'],
  ['Agent acknowledgement timed out; outcome uncertain. Do not retry automatically.', 'Kartın bağlantı yazılımı (Agent) zamanında yanıt vermedi. İşlemi tekrarlamadan önce kartın durumunu kontrol edin.'],
]);

export type ApiInit = RequestInit & { allowNoContent?: boolean };

export function workspacePrefix() {
  return typeof window === 'undefined' ? '' : /^\/s\/[a-z0-9][a-z0-9-]{0,62}(?=\/|$)/.exec(window.location.pathname)?.[0] ?? '';
}

export async function api<T>(path: string, init?: ApiInit): Promise<T> {
  const { allowNoContent, ...request } = init ?? {};
  const response = await fetch(`${workspacePrefix()}/api${path}`, {
    credentials: 'same-origin', ...request,
    headers: { ...(request.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }), ...request.headers },
  }).catch((error: unknown) => {
    if (error instanceof TypeError) throw new TypeError('Sunucudan yanıt alınamadı. Ağ bağlantınızı kontrol edin.', { cause: error });
    throw error;
  });
  if (allowNoContent && response.status === 204) return undefined as T;
  const data: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data && typeof data === 'object' && 'detail' in data ? (data as { detail: unknown }).detail : null;
    if (typeof detail === 'string') throw new ApiError(controlErrors.get(detail) ?? detail, response.status, detail);
    throw new ApiError(`İstek tamamlanamadı (HTTP ${response.status}).`, response.status);
  }
  if (data === null || typeof data !== 'object') throw new ApiError('Sunucunun yanıtı okunamadı. İşlemi tekrarlamadan önce kartın durumunu kontrol edin.', response.status);
  return data as T;
}
export const devicePath = (id: string) => `/devices/${encodeURIComponent(id)}`;
export function isLoopbackHost(hostname: string) {
  return hostname === 'localhost' || hostname.endsWith('.localhost') || hostname === '[::1]' || /^127(?:\.\d{1,3}){3}$/.test(hostname);
}
