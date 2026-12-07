import { test, expect, type Page, type WebSocketRoute } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import path from 'node:path';
import { readFile } from 'node:fs/promises';

const failures: string[] = [];

const responsiveViewports = [
  { width: 1440, height: 1000 },
  { width: 1024, height: 900 },
  { width: 768, height: 1024 },
  { width: 390, height: 844 },
  { width: 320, height: 740 },
] as const;

async function inspectResponsiveSurface(page: Page, surface: string) {
  for (const viewport of responsiveViewports) {
    await test.step(`${surface} at ${viewport.width}px`, async () => {
      await page.setViewportSize(viewport);
      await page.evaluate(() => window.scrollTo(0, 0));
      const bounds = await page.evaluate(() => ({ document: document.documentElement.scrollWidth, viewport: innerWidth }));
      expect(bounds.document, `${surface} must fit a ${viewport.width}px viewport`).toBeLessThanOrEqual(bounds.viewport + 1);
      if (surface === 'telemetry') {
        await expect.poll(async () => {
          const labelHeights = await page.locator('.chart-wrap svg text').evaluateAll(labels => labels.map(label => label.getBoundingClientRect().height));
          return labelHeights.length ? Math.min(...labelHeights) : 0;
        }, { message: `Chart axis labels must remain readable at ${viewport.width}px` }).toBeGreaterThanOrEqual(10);
      }
      // Check semantics and contrast at the wide, phone and smallest layouts.
      // Intermediate widths still exercise reflow and produce visual evidence.
      if ([1440, 390, 320].includes(viewport.width)) {
        const scan = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
        expect(scan.violations.map(v => ({ id: v.id, impact: v.impact, nodes: v.nodes.map(n => n.target) }))).toEqual([]);
      }
      await page.screenshot({ path: `test-results/${surface}-${viewport.width}.png`, fullPage: true, animations: 'disabled' });
    });
  }
}

async function enter(page: Page, viewer = false) {
  page.on('pageerror', error => failures.push(error.message));
  await page.goto('/');
  await page.getByRole('button', { name: viewer ? 'İzleyici olarak aç' : 'Demoyu aç', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Kartlar', exact: true, level: 1 })).toBeVisible();
  const mobilePicker = page.getByRole('button', { name: 'Kart değiştir', exact: true });
  if (await mobilePicker.isVisible()) await mobilePicker.click();
  await expect(page.locator('.device-card')).toHaveCount(4);
  await expect(page.getByText('Canlı bağlantı', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: /Workstation A ESP32/ }).click();
}

async function uploadDemoFile(page: Page, filename: string) {
  await page.getByLabel('Yazılım dosyası').setInputFiles(path.resolve('../examples/firmware', filename));
  const accepted = page.waitForResponse(response =>
    response.request().method() === 'POST' && response.url().endsWith('/firmware'));
  await page.getByRole('button', { name: 'Karta yükle', exact: true }).click();
  expect((await accepted).ok()).toBe(true);
  await expect(page.getByText(/Dosya kabul edildi/)).toBeVisible();
  await expect(page.locator('.firmware-row').first()).toContainText(filename);
}

test.afterEach(async ({ page }) => {
  // Explicit logout releases even a lease belonging to a failed test.
  await page.request.post('/api/auth/logout').catch(() => undefined);
  expect(failures.splice(0)).toEqual([]);
});

test('card inventory distinguishes connected, archived and revoked pairings with the same name', async ({ page }) => {
  const ids = ['oldest', 'previous', 'current'];
  let reconnected = false;
  const computers = () => ids.map((id, index) => ({
    id, name: 'Sunum PC', simulated: false, paired: true, revoked: index === 0,
    online: index === 2 || (index === 1 && reconnected), device_count: 1, last_seen: null,
  }));
  const boards = () => computers().map(pc => ({
    id: pc.id + ':micro', agent_id: pc.id, name: 'Micro ' + pc.id, board: 'Arduino Micro', port: 'COM5',
    online: pc.online, status: pc.online ? 'available' : 'offline', simulated: false, baudrate: 115200,
    flash_supported: true, flash_offset: 0, controller: null, latest_telemetry: {}, last_seen: null, last_seq: 0, stream_id: null,
  }));
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    const data = path === '/api/auth/me' ? { user: { id: 'tester', name: 'Test', email: 'test@example.invalid', role: 'viewer' } }
      : path === '/api/devices' ? { devices: boards() } : path === '/api/agents' ? { agents: computers() }
      : path === '/api/activity' ? { events: [] } : path.endsWith('/firmware') ? { jobs: [] } : {};
    return route.fulfill({ json: data });
  });
  await page.routeWebSocket('**/ws/browser', () => {});
  await page.goto('/');
  const inventory = page.getByRole('complementary', { name: 'Kart listesi' });
  const groups = inventory.getByRole('heading', { name: 'Sunum PC' });
  const filter = inventory.getByLabel('Kart durumuna göre filtrele');
  const workspace = page.getByRole('region', { name: 'Seçili kart' });
  await expect(groups).toHaveCount(1);
  await expect(workspace.getByRole('heading', { name: 'Micro current' })).toBeVisible();
  await filter.selectOption('all');
  await expect(groups).toHaveCount(2);
  await inventory.getByRole('button', { name: /Micro previous/ }).click();
  await page.getByRole('button', { name: 'Bilgisayarlar', exact: true }).click();
  const previous = page.getByRole('article').filter({ has: page.getByText('previous', { exact: true }) });
  await previous.getByRole('button', { name: 'Arşivle' }).click();
  await page.getByRole('button', { name: 'Kartlar', exact: true }).click();
  await expect(groups).toHaveCount(1);
  await expect(workspace.getByRole('heading', { name: 'Micro current' })).toBeVisible();
  await page.reload();
  await filter.selectOption('all');
  await expect(groups).toHaveCount(1);
  await expect(inventory.getByText('Micro previous')).toHaveCount(0);
  await page.getByRole('button', { name: 'Kart bağlantı sihirbazı' }).click();
  const computersSelect = page.getByLabel('Bağlantı bilgisayarı');
  await expect(computersSelect.locator('option[value="previous"]')).toHaveCount(0);
  await expect(computersSelect.locator('option[value="current"]')).toContainText('Çevrimiçi');
  await page.getByRole('button', { name: 'Kartlar', exact: true }).click();
  reconnected = true;
  await page.getByRole('button', { name: 'Kartları yenile' }).click();
  await filter.selectOption('connected');
  await expect(groups).toHaveCount(2);
  await inventory.getByRole('button', { name: /Micro previous/ }).click();
  await expect(workspace.getByRole('heading', { name: 'Micro previous' })).toBeVisible();
});

test('operator uses real terminal, telemetry, firmware and inventory', async ({ page }) => {
  await enter(page);
  await expect(page.getByRole('log')).toContainText('Sıcaklık');
  await page.getByRole('searchbox', { name: 'Kart ara', exact: true }).fill('Workstation B');
  await expect(page.locator('.device-card')).toHaveCount(2);
  const inventory = page.getByRole('complementary', { name: 'Kart listesi' });
  await expect(inventory.getByRole('status')).toHaveText('2 kart');
  await expect(page.getByRole('heading', { name: 'Workstation A ESP32', exact: true })).toBeVisible();
  await page.getByRole('searchbox', { name: 'Kart ara', exact: true }).fill('no-such-board');
  await expect(page.getByText('Kart bulunamadı')).toBeVisible();
  await expect(inventory.getByRole('status')).toHaveText('0 kart');
  await page.getByRole('button', { name: 'Filtreleri temizle' }).click();
  await expect(page.locator('.device-card')).toHaveCount(4);
  await expect(inventory.getByRole('status')).toHaveText('4 kart');
  const statusFilter = page.getByLabel('Kart durumuna göre filtrele');
  await statusFilter.selectOption('offline');
  await expect(page.getByText('Kart bulunamadı')).toBeVisible();
  await page.getByRole('button', { name: 'Filtreleri temizle' }).click();
  await expect(statusFilter).toHaveValue('connected');
  await expect(page.locator('.device-card')).toHaveCount(4);
  await page.getByRole('button', { name: 'Kontrolü al', exact: true }).click();
  await expect(page.getByText('Kontrol sizde', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'ping komutunu yaz' }).click();
  const command = page.getByLabel('Komut', { exact: true });
  await expect(command).toHaveValue('ping');
  await expect(command).toBeFocused();
  await page.getByRole('button', { name: 'Komutu gönder', exact: true }).click();
  await expect(page.getByRole('log')).toContainText('pong');
  await expect(page.getByText('Komut karta gönderildi.', { exact: true })).toBeVisible();
  const log = page.getByRole('log');
  await page.getByLabel('Ölçüm satırlarını gizle').check();
  await expect(log).not.toContainText('Sıcaklık');
  await expect(log.locator('.terminal-line.tx').filter({ hasText: 'ping' }).last()).toContainText('Komut');
  const outputSearch = page.getByRole('searchbox', { name: 'Çıktıda ara' });
  await outputSearch.fill('PONG');
  await expect(log.getByText('pong', { exact: true }).last()).toBeVisible();
  await expect(log.getByText('ping', { exact: true })).toHaveCount(0);
  await outputSearch.fill('');
  await page.getByLabel('Ölçüm satırlarını gizle').uncheck();
  await page.getByText('Terminal ayarları', { exact: true }).click();
  const rawData = page.getByRole('checkbox', { name: 'Ham veriyi göster' });
  await rawData.check();
  await expect(page.getByRole('log')).toContainText('"temperature"');
  await rawData.uncheck();
  await expect(page.getByRole('log')).toContainText('Sıcaklık');
  await page.getByRole('button', { name: 'Kayıtları duraklat' }).click();
  const paused = await page.getByRole('log').innerText();
  const before = await page.request.get('/api/devices/lab-alpha:sim-esp32/logs');
  const seq = (await before.json()).latest_seq;
  await expect.poll(async () => (await (await page.request.get('/api/devices/lab-alpha:sim-esp32/logs')).json()).latest_seq).toBeGreaterThan(seq);
  expect(await page.getByRole('log').innerText()).toBe(paused);
  await page.getByRole('button', { name: 'Kayıtları sürdür' }).click();
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Kayıtları indir' }).click();
  expect((await download).suggestedFilename()).toMatch(/virtualdevice.*\.log$/);
  await page.getByRole('tab', { name: 'Ölçümler', exact: true }).click();
  await expect(page.locator('.chart-wrap svg')).toBeVisible();
  await page.getByLabel('Ölçüm aralığı').selectOption('300');
  await page.getByRole('button', { name: /^Nem/ }).click();
  await expect(page.locator('.chart-wrap svg')).toHaveAttribute('aria-label', /^Nem grafiği/);
  await page.getByRole('tab', { name: 'Yazılım', exact: true }).click();
  await uploadDemoFile(page, 'sensor-demo.bin');
  await expect(page.locator('.firmware-row').first()).toContainText('Başarılı');
  await expect(page.locator('.firmware-row').first()).toContainText('Simülatör');
  await page.getByRole('tab', { name: 'Terminal', exact: true }).click();
  await page.getByText('Kart ayrıntıları', { exact: true }).click();
  await page.getByRole('button', { name: 'Kartı yeniden başlat', exact: true }).click();
  await expect(page.getByRole('log')).toContainText('firmware 2.0.0');
  await page.screenshot({ path: 'test-results/operator-desktop.png', fullPage: true });
  await test.step('verify a fresh ping and return to the selected board', async () => {
    await page.getByRole('button', { name: 'Kart bağlantı sihirbazı', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'Kart bağlantı sihirbazı', level: 1 })).toBeVisible();
    const response = page.waitForResponse(r => r.url().endsWith('/connection-test') && r.request().method() === 'POST');
    await page.getByRole('button', { name: 'Ping gönder', exact: true }).click();
    const checked = await response;
    expect(checked.ok()).toBe(true);
    expect((await checked.json()).status).toBe('responded');
    await expect(page.getByText('Pong alındı', { exact: true })).toBeVisible();
    await inspectResponsiveSurface(page, 'connection-wizard');
    await page.getByRole('button', { name: 'Kartı aç', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'Workstation A ESP32', exact: true })).toBeVisible();
    await page.setViewportSize(responsiveViewports[0]);
  });
  await page.getByRole('button', { name: 'Kontrolü bırak', exact: true }).click();
  await page.getByRole('button', { name: 'Bilgisayarlar', exact: true }).click();
  await expect(page.getByRole('article')).toHaveCount(2);
  await page.getByRole('article').getByRole('button', { name: 'Workstation B ESP32', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Seçili kart' }).getByRole('heading', { name: 'Workstation B ESP32' })).toBeVisible();
  await page.getByRole('button', { name: 'İşlem geçmişi', exact: true }).click();
  const history = page.getByRole('region', { name: 'Son işlemler' });
  const search = history.getByLabel('İşlem ara');
  await history.getByRole('button', { name: 'Komutlar', exact: true }).click();
  await expect(history.getByRole('listitem').filter({ hasText: 'Komut karta gönderildi' }).first()).toContainText('Workstation A ESP32');
  await search.fill('Yazılım yüklendi');
  await expect(history.getByRole('heading', { name: 'Eşleşen işlem yok' })).toBeVisible();
  await history.getByRole('button', { name: 'Yazılım', exact: true }).click();
  await expect(history.getByRole('listitem').first()).toContainText('Yazılım yüklendi');
  await expect(search).toHaveValue('Yazılım yüklendi');
  await page.getByRole('button', { name: 'Yardım', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Yardım' })).toBeVisible();
  await page.getByRole('button', { name: 'Çıkış yap', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Kart çalışma alanı', exact: true })).toBeVisible();
});

test('operators retain board control while teammates record and download a shared experiment', async ({ page, browser }) => {
  await enter(page);
  await page.getByRole('button', { name: 'Kontrolü al', exact: true }).click();
  const otherContext = await browser.newContext();
  const other = await otherContext.newPage();
  const viewerContext = await browser.newContext();
  const viewer = await viewerContext.newPage();
  try {
    await enter(other);
    await other.getByRole('button', { name: 'Kontrolü al', exact: true }).click();
    await expect(other.getByRole('alert')).toContainText('Kartın kontrolü başka bir oturumda.');
    await expect(other.getByLabel('Komut', { exact: true })).toBeDisabled();
    await enter(viewer, true);
    await expect(viewer.getByText('İzleyici erişimi', { exact: true })).toBeVisible();
    await expect(viewer.getByRole('button', { name: 'Kontrolü al', exact: true })).toHaveCount(0);
    await expect(viewer.getByLabel('Komut', { exact: true })).toBeDisabled();
    await expect(viewer.getByRole('log')).toContainText('Sıcaklık');
    await test.step('guide a viewer on a computer whose Agent has not connected', async () => {
      await viewer.getByRole('button', { name: 'Bilgisayarlar', exact: true }).click();
      await viewer.getByRole('button', { name: 'Kart bağlantı sihirbazı', exact: true }).click();
      await viewer.getByLabel('Bağlantı bilgisayarı').selectOption({ label: 'Bilgisayarım listede yok' });
      await expect(viewer.getByText('USB aygıtlarını göster', { exact: true })).toBeVisible();
      await viewer.getByText('Komut satırından kontrol et', { exact: true }).click();
      await expect(viewer.locator('code').filter({ hasText: /-m virtualdevice\.agent\.diagnose/ }).first()).toBeVisible();
      await viewer.getByRole('button', { name: 'Kurulum rehberini aç', exact: true }).click();
      await expect(viewer.getByText('Windows’ta', { exact: true })).toBeVisible();
      await viewer.getByRole('button', { name: 'Sihirbazı aç', exact: true }).click();
      await expect(viewer.getByLabel('Bağlantı bilgisayarı').locator('option:checked')).toHaveText('Bilgisayarım listede yok');
      await viewer.getByRole('button', { name: 'Kartlar', exact: true }).click();
    });
    await test.step('record a command, a teammate observation and firmware, then download the frozen report',
      () => recordTeamExperiment(page, viewer));
  } finally {
    await other.request.post('/api/auth/logout');
    await viewer.request.post('/api/auth/logout');
    await otherContext.close();
    await viewerContext.close();
  }
});

async function recordTeamExperiment(page: Page, viewer: Page) {
  let finishUrl: string | undefined;
  try {
    await page.getByRole('tab', { name: 'Deney', exact: true }).click();
    const started = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/experiments'));
    await page.getByRole('button', { name: 'Deneyi başlat' }).click();
    const startResponse = await started;
    expect(startResponse.ok()).toBe(true);
    const { experiment } = await startResponse.json();
    finishUrl = startResponse.url() + '/' + experiment.id + '/finish';

    await page.getByRole('tab', { name: 'Terminal', exact: true }).click();
    await page.getByLabel('Komut', { exact: true }).fill('ping');
    await page.getByRole('button', { name: 'Komutu gönder' }).click();
    await expect(page.getByRole('log')).toContainText('pong');

    await viewer.getByRole('tab', { name: 'Deney', exact: true }).click();
    await expect(viewer.getByRole('button', { name: 'Deneyi bitir' })).toHaveCount(0);
    const observation = 'Seri ekranda pong yanıtını gördüm.';
    await viewer.getByRole('textbox', { name: 'Gözlem notu' }).fill(observation);
    await viewer.getByRole('button', { name: 'Notu ekle' }).click();
    await expect(viewer.getByText(observation, { exact: true })).toBeVisible();

    await page.getByRole('tab', { name: 'Yazılım', exact: true }).click();
    await uploadDemoFile(page, 'sensor-demo.bin');
    await expect(page.locator('.firmware-row').first()).toContainText('Başarılı');
    await page.getByRole('tab', { name: 'Deney', exact: true }).click();
    await expect(page.getByText(observation, { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Deneyi bitir' }).click();
    await expect(page.getByRole('button', { name: 'Raporu indir' })).toBeEnabled();
    finishUrl = undefined;
    await page.reload();
    await page.getByRole('tab', { name: 'Deney', exact: true }).click();
    const pendingDownload = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Raporu indir' }).click();
    const download = await pendingDownload;
    expect(download.suggestedFilename()).toMatch(/\.txt$/);
    const file = await download.path();
    expect(file).toBeTruthy();
    const report = await readFile(file!, 'utf8');
    for (const evidence of ['Workstation A ESP32', 'ping', 'pong', 'sensor-demo.bin', observation]) {
      expect(report).toContain(evidence);
    }
    await inspectResponsiveSurface(page, 'experiment-report');
  } finally {
    if (finishUrl) await page.request.post(finishUrl);
  }
}

test('renewal and browser reconnection preserve safety and recover output', async ({ page }) => {
  let liveSocket: WebSocketRoute | undefined;
  await page.routeWebSocket('**/ws/browser', socket => {
    liveSocket = socket;
    socket.connectToServer();
  });
  await enter(page);
  await page.getByRole('button', { name: 'Kontrolü al', exact: true }).click();
  const current = await (await page.request.get('/api/devices/lab-alpha:sim-esp32')).json();
  const latestAcquisition = async () => {
    const { events } = await (await page.request.get('/api/activity')).json();
    return events.find((event: { kind: string; device_id: string | null }) =>
      event.kind === 'control_acquired' && event.device_id === current.id)?.id;
  };
  const acquisition = await latestAcquisition();
  expect(acquisition).toBeTruthy();
  await expect.poll(async () => (await (await page.request.get('/api/devices/lab-alpha:sim-esp32')).json()).controller?.epoch,
    { timeout: 15000 }).toBeGreaterThan(current.controller.epoch);
  expect(await latestAcquisition()).toBe(acquisition);
  await expect(page.getByLabel('Komut', { exact: true })).toBeEnabled();
  await page.getByLabel('Komut', { exact: true }).fill('status');
  await page.getByRole('button', { name: 'Komutu gönder', exact: true }).click();
  await expect(page.getByRole('log')).toContainText('version');
  // Closing the actual WebSocket is deterministic. Browser offline emulation
  // affects HTTP but Chromium may keep an already-open WebSocket alive.
  expect(liveSocket).toBeDefined();
  await page.setViewportSize({ width: 320, height: 740 });
  await page.getByText('Terminal ayarları', { exact: true }).click();
  await liveSocket!.close({ code: 1012, reason: 'Acceptance test transport interruption' });
  await expect(page.getByRole('tabpanel', { name: 'Terminal' }).getByText('Yeniden bağlanıyor', { exact: true })).toBeVisible();
  await expect(page.getByLabel('Komut', { exact: true })).toBeDisabled();
  const toolbar = await page.getByRole('tabpanel', { name: 'Terminal' }).boundingBox();
  const download = await page.getByRole('button', { name: 'Kayıtları indir', exact: true }).boundingBox();
  expect(toolbar).not.toBeNull();
  expect(download).not.toBeNull();
  expect(download!.x + download!.width).toBeLessThanOrEqual(toolbar!.x + toolbar!.width);
  await expect(page.getByText('Canlı bağlantı', { exact: true })).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole('button', { name: 'Kontrolü al', exact: true })).toBeEnabled();
  await page.getByRole('button', { name: 'Kontrolü al', exact: true }).click();
  await expect(page.getByText('Kontrol sizde', { exact: true })).toBeVisible();
  await expect(page.getByRole('log')).toContainText('Sıcaklık');
});

test('desktop and phone layouts are accessible and do not overflow', async ({ page }) => {
  await enter(page, true);
  for (const [width, height, name] of [[1440, 1000, 'desktop'], [390, 844, 'mobile']] as const) {
    await page.setViewportSize({ width, height });
    await expect(page.getByRole('heading', { name: 'Kartlar', exact: true, level: 1 })).toBeVisible();
    const overflow = await page.evaluate(() => ({ document: document.documentElement.scrollWidth, viewport: innerWidth }));
    expect(overflow.document).toBeLessThanOrEqual(overflow.viewport + 1);
    const scan = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
    expect(scan.violations.map(v => ({ id: v.id, impact: v.impact, nodes: v.nodes.map(n => n.target) }))).toEqual([]);
    await page.screenshot({ path: `test-results/${name}.png`, fullPage: true });
  }
  await test.step('Phone users can switch boards and return to the selected terminal', async () => {
    await page.reload();
    const picker = page.getByRole('button', { name: 'Kart değiştir', exact: true });
    await expect(picker).toHaveAttribute('aria-expanded', 'false');
    await expect(page.getByRole('searchbox', { name: 'Kart ara', exact: true })).toBeHidden();
    await expect(page.getByRole('tab', { name: 'Terminal', selected: true })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Seri terminal' })).toBeInViewport();
    await picker.click();
    const search = page.getByRole('searchbox', { name: 'Kart ara', exact: true });
    await search.fill('Workstation B');
    await search.press('Escape');
    await expect(search).toBeHidden();
    await expect(picker).toBeFocused();
    await picker.click();
    await expect(search).toHaveValue('Workstation B');
    await expect(page.locator('.device-card')).toHaveCount(2);
    await page.getByRole('button', { name: /Workstation B ESP32/ }).click();
    await expect(picker).toHaveAttribute('aria-expanded', 'false');
    await expect(picker).toBeFocused();
    await expect(page.getByRole('searchbox', { name: 'Kart ara', exact: true })).toBeHidden();
    await expect(page.getByRole('heading', { name: 'Workstation B ESP32' })).toBeVisible();
    await expect(page.getByRole('log')).toContainText('Sıcaklık');
  });
});

test('failed firmware restoration remains locked and can be retried explicitly', async ({ page }) => {
  await enter(page);
  await page.getByRole('button', { name: 'Kontrolü al', exact: true }).click();
  await page.getByRole('tab', { name: 'Yazılım', exact: true }).click();
  await uploadDemoFile(page, 'sensor-demo.bin');
  await expect(page.locator('.firmware-row').first()).toContainText('Başarılı');
  await uploadDemoFile(page, 'rollback-demo.bin');
  await expect(page.locator('.firmware-row').first()).toContainText('Sonuç belirsiz');
  const restore = page.getByRole('button', { name: 'Yedeği geri yükle', exact: true });
  await expect(restore).toBeVisible();
  await expect(restore).toBeDisabled();
  await expect(page.getByLabel('Yazılım dosyası')).toBeDisabled();
  await page.screenshot({ path: 'test-results/firmware-recovery-desktop.png', fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1);
  expect(overflow).toBe(false);
  const accessibility = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
  expect(accessibility.violations.map(v => ({ id: v.id, nodes: v.nodes.map(n => n.target) }))).toEqual([]);
  await page.screenshot({ path: 'test-results/firmware-recovery-mobile.png', fullPage: true });
  await page.getByRole('checkbox', { name: /Programlama işlemlerinin durduğunu/ }).check();
  await expect(restore).toBeEnabled();
  await restore.click();
  const restored = page.locator('.firmware-row').first();
  await restored.getByText('İşlem ayrıntıları', { exact: true }).click();
  await expect(restored.getByText(/Önceki yazılım geri yüklendi/)).toBeVisible();
  await expect(page.locator('.firmware-row').first()).toContainText('Başarısız');
  await expect(page.getByRole('button', { name: 'Kontrolü al', exact: true })).toBeEnabled();
  await page.getByRole('button', { name: 'Kontrolü al', exact: true }).click();
  await page.getByRole('tab', { name: 'Terminal', exact: true }).click();
  await page.getByLabel('Komut', { exact: true }).fill('status');
  await page.getByRole('button', { name: 'Komutu gönder', exact: true }).click();
  await expect(page.getByRole('log')).toContainText('2.0.0');
});

test('login remains readable and accessible across desktop, tablet and phone widths', async ({ page }) => {
  page.on('pageerror', error => failures.push(error.message));
  await page.goto('/');
  await expect(page.locator('html')).toHaveAttribute('lang', 'tr');
  await expect(page.getByRole('heading', { name: 'Kart çalışma alanı', exact: true })).toBeVisible();
  await expect(page.getByLabel('E-posta', { exact: true })).toBeVisible();
  await expect(page.getByLabel('Parola', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Demoyu aç', exact: true })).toBeEnabled();
  await inspectResponsiveSurface(page, 'login');
});

test('Agents, Activity and setup remain accessible across desktop, tablet and phone widths', async ({ page }) => {
  // Keep repeat entries deterministic without opening additional demo sessions.
  const sample = (second: number, kind: string, actor: string, message: string, device: string | null = null) => ({
    id: 'qa-history-' + second, timestamp: new Date(Date.UTC(2024, 5, 10, 12, 0, second)).toISOString(),
    kind, actor, message, device_id: device,
  });
  await page.route(/\/api\/activity\?limit=100$/, route => route.fulfill({ json: { events: [
    sample(9, 'firmware_failed', 'lab-alpha', 'Flash verification failed', 'lab-alpha:sim-esp32'),
    sample(8, 'command', 'Demo Operator', 'Serial write completed', 'lab-alpha:sim-esp32'),
    sample(7, 'control_acquired', 'Demo Operator', 'Control acquired', 'lab-alpha:sim-esp32'),
    sample(6, 'logout', 'Ayşe', 'Signed out'),
    sample(5, 'login', 'Mert', 'Signed in'),
    sample(4, 'login', 'Ayşe', 'Signed in'),
    sample(3, 'agent_connected', 'Workstation A', 'Agent connected'),
  ] } }));
  await page.route('**/api/agent-installation', route => route.fulfill({
    json: { installer_available: true, pairing_enabled: true },
  }));
  await enter(page, true);
  await expect(page.getByRole('navigation', { name: 'Ana menü' }).getByRole('button', { name: 'Yönetim', exact: true })).toHaveCount(0);
  for (const section of [
    { navigation: 'Bilgisayarlar', heading: 'Bilgisayarlar', screenshot: 'agents' },
    { navigation: 'İşlem geçmişi', heading: 'İşlem geçmişi', screenshot: 'activity' },
    { navigation: 'Yardım', heading: 'Yardım', screenshot: 'setup' },
  ] as const) {
    await page.getByRole('button', { name: section.navigation, exact: true }).click();
    await expect(page.getByRole('heading', { name: section.heading, exact: true })).toBeVisible();
    await expect(page.getByRole('navigation', { name: 'Ana menü' }).getByRole('button', { name: section.navigation, exact: true })).toHaveAttribute('aria-current', 'page');
    if (section.navigation === 'Bilgisayarlar') {
      const workstations = page.getByRole('article');
      await expect(workstations).toHaveCount(2);
      const bench = workstations.filter({ has: page.getByRole('heading', { name: 'Workstation A', exact: true }) });
      await expect(bench).toContainText('2 kayıtlı kart · 2 çevrimiçi');
      await expect(bench.getByRole('listitem')).toHaveCount(2);
      await expect(bench.getByRole('list')).toContainText('Workstation A ESP32');
      await page.getByRole('button', { name: 'Bilgisayar bağla', exact: true }).click();
      await expect(page.getByRole('link', { name: 'Windows için Agent’ı indir' })).toBeVisible();
      await expect(page.getByRole('button', { name: 'Bu bilgisayarı bağla', exact: true })).toBeVisible();
      await expect(page.getByRole('button', { name: 'Elle bağlantı kodu oluştur' })).toBeVisible();
    }
    if (section.navigation === 'İşlem geçmişi') {
      const history = page.getByRole('region', { name: 'Son işlemler' });
      for (const name of ['Tümü', 'Komutlar', 'Kart kontrolü', 'Yazılım', 'Oturumlar', 'Bağlantılar']) {
        await expect(history.getByRole('button', { name, exact: true })).toBeVisible();
      }
      await history.getByRole('button', { name: 'Oturumlar', exact: true }).click();
      await expect(history.getByRole('button', { name: 'Oturumlar', exact: true })).toHaveAttribute('aria-pressed', 'true');
      const search = history.getByLabel('İşlem ara');
      await search.fill('no-matching-ui-acceptance-event');
      await expect(page.getByRole('heading', { name: 'Eşleşen işlem yok', exact: true })).toBeVisible();
      await history.getByRole('button', { name: 'Filtreleri temizle', exact: true }).click();
      await expect(search).toHaveValue('');
      await expect(history.getByRole('button', { name: 'Tümü', exact: true })).toHaveAttribute('aria-pressed', 'true');
      await expect(history.getByText('Oturum hareketleri', { exact: true })).toBeVisible();
      const sessionGroup = history.locator('details').filter({ has: page.locator('summary').filter({ hasText: '3 kaydı göster' }) });
      const summary = sessionGroup.locator('summary');
      const sessionRows = sessionGroup.getByRole('listitem');
      await expect(sessionRows).toHaveCount(0);
      await summary.focus();
      await page.keyboard.press('Enter');
      await expect(sessionRows).toHaveCount(3);
      await expect(sessionRows.nth(1)).toContainText('Mert');
    }
    if (section.navigation === 'Yardım') {
      await page.getByText('Bağlantı kesilirse ne olur?', { exact: true }).click();
      await expect(page.getByText(/Komut göndermeye devam etmek için kontrolü tekrar al/)).toBeVisible();
      await page.getByText('Fiziksel kartımı nasıl bağlarım?', { exact: true }).click();
      await page.getByText('Agent’ı komut satırından kuruyorum', { exact: true }).click();
      await expect(page.getByRole('heading', { name: 'Arduino kartlarını otomatik tanı' })).toBeVisible();
      await expect(page.getByRole('button', { name: 'Komutu kopyala', exact: true })).toBeVisible();
    }
    await inspectResponsiveSurface(page, section.screenshot);
  }
});

test('terminal, Telemetry and Firmware remain accessible across desktop, tablet and phone widths', async ({ page }) => {
  await enter(page, true);
  await expect(page.getByRole('log')).toContainText('Sıcaklık');
  await inspectResponsiveSurface(page, 'terminal');
  for (const tab of ['Ölçümler', 'Yazılım'] as const) {
    await page.getByRole('tab', { name: tab, exact: true }).click();
    await expect(page.getByRole('tabpanel', { name: tab, exact: true })).toBeVisible();
    if (tab === 'Ölçümler') await expect(page.locator('.chart-wrap svg')).toBeVisible();
    else {
      await expect(page.getByLabel('Yazılım dosyası')).toBeDisabled();
      await expect(page.getByRole('button', { name: 'Karta yükle', exact: true })).toBeDisabled();
      await page.getByText('Dosya ve doğrulama ayrıntıları', { exact: true }).click();
      await expect(page.getByText(/Yazılımın açılış testi ayrıca yapılmalıdır/)).toBeVisible();
    }
    await inspectResponsiveSurface(page, tab === 'Ölçümler' ? 'telemetry' : 'firmware');
  }
});

test('keyboard tabs and device switching keep the selected workspace and drafts isolated', async ({ page }) => {
  await enter(page);
  const terminal = page.getByRole('tab', { name: 'Terminal', exact: true });
  await terminal.focus();
  for (const [key, name] of [
    ['ArrowRight', 'Ölçümler'], ['ArrowRight', 'Yazılım'], ['End', 'Deney'], ['Home', 'Terminal'],
    ['ArrowLeft', 'Deney'], ['ArrowRight', 'Terminal'],
  ] as const) {
    await page.keyboard.press(key);
    await expect(page.getByRole('tab', { name, exact: true })).toBeFocused();
    await expect(page.getByRole('tab', { name, exact: true })).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByRole('tabpanel', { name, exact: true })).toBeVisible();
    await expect(page.getByRole('tab', { selected: true })).toHaveCount(1);
  }

  await page.getByRole('button', { name: 'Kontrolü al', exact: true }).click();
  await page.getByLabel('Komut', { exact: true }).fill('unsent draft for workstation A only');
  const robotics = page.getByRole('button', { name: /Workstation B ESP32/ });
  await robotics.click();
  await expect(robotics).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('.device-card[aria-pressed="true"]')).toHaveCount(1);
  await expect(page.getByRole('heading', { name: 'Workstation B ESP32', exact: true })).toBeVisible();
  await expect(terminal).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByLabel('Komut', { exact: true })).toHaveValue('');
  await expect(page.getByLabel('Komut', { exact: true })).toBeDisabled();
  await expect(page.getByRole('button', { name: 'Komutu gönder', exact: true })).toBeDisabled();

  await page.getByRole('button', { name: /Workstation A ESP32/ }).click();
  await expect(page.getByRole('heading', { name: 'Workstation A ESP32', exact: true })).toBeVisible();
  await expect(page.getByText('Kontrol sizde', { exact: true })).toBeVisible();
  await expect(page.getByLabel('Komut', { exact: true })).toHaveValue('');
  await page.getByRole('button', { name: 'Kontrolü bırak', exact: true }).click();
});
