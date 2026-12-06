import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from './api';

afterEach(() => vi.unstubAllGlobals());
describe('authenticated API boundary', () => {
  it('accepts an empty successful pairing revocation response', async () => {
    vi.stubGlobal('fetch', async () => new Response(null, { status: 204 }));
    await expect(api('/agents/bench/pairing', { method: 'DELETE', allowNoContent: true })).resolves.toBeUndefined();
    await expect(api('/devices')).rejects.toMatchObject({ status: 204 });
  });
  it('preserves a session-expired response for the application to invalidate auth', async () => {
    vi.stubGlobal('fetch', async () => new Response(JSON.stringify({ detail: 'Session expired' }), { status: 401 }));
    await expect(api('/auth/me')).rejects.toMatchObject({ status: 401, message: 'Session expired' });
  });
  it('explains a control conflict in Turkish and preserves the original server detail', async () => {
    const detail = 'Another login session controls this device';
    vi.stubGlobal('fetch', async () => new Response(JSON.stringify({ detail }), { status: 409 }));
    await expect(api('/devices/test/control', { method: 'POST' })).rejects.toMatchObject({
      name: 'ApiError', status: 409, message: 'Kartın kontrolü başka bir oturumda.', detail,
    });
  });
  it('explains a network failure in Turkish while preserving the transport error', async () => {
    const cause = new TypeError('Failed to fetch');
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(cause));
    await expect(api('/devices')).rejects.toMatchObject({ message: 'Sunucudan yanıt alınamadı. Ağ bağlantınızı kontrol edin.', cause });
  });
  it('does not turn malformed server failures into successful command receipts or retry', async () => {
    let requests = 0;
    vi.stubGlobal('fetch', async () => { requests++; return new Response('<html>Disconnected</html>', { status: 503 }) });
    await expect(api('/devices/agent:one/commands', { method: 'POST', body: JSON.stringify({ epoch: 1, text: 'ping', line_ending: 'lf' }) })).rejects.toMatchObject({
      name: 'ApiError', status: 503, message: 'İstek tamamlanamadı (HTTP 503).',
    });
    expect(requests).toBe(1);
  });
  it('lets the browser construct multipart boundaries instead of sending a JSON content type', async () => {
    let contentType: unknown;
    vi.stubGlobal('fetch', async (_url: string, options: RequestInit) => { contentType = new Headers(options.headers).get('Content-Type'); return new Response(JSON.stringify({ id: 'job1', status: 'queued' })) });
    const form = new FormData(); form.append('epoch', '42');
    expect(await api('/devices/d/firmware', { method: 'POST', body: form })).toEqual({ id: 'job1', status: 'queued' });
    expect(contentType).toBeNull();
  });
  it('rejects malformed successful responses rather than crashing consumers with null data', async () => {
    vi.stubGlobal('fetch', async () => new Response('<html>Proxy error</html>', { status: 200 }));
    await expect(api('/devices')).rejects.toMatchObject({ name: 'ApiError', status: 200, message: expect.stringContaining('Sunucunun yanıtı okunamadı.') });
  });
});
