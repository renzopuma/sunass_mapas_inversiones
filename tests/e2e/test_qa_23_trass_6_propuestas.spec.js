'use strict';

const assert = require('assert');
const { chromium } = require('playwright');

const BASE_URL = process.env.QA_BASE_URL || 'http://localhost:8082';

async function waitForTabReady(page, selector, timeoutMs = 20000) {
  await page.waitForSelector(selector, { timeout: timeoutMs });
}

async function run() {
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();

  const pageErrors = [];
  const consoleErrors = [];
  page.on('pageerror', (err) => pageErrors.push(err.message));
  page.on('console', (msg) => {
    if (msg.type() === 'error') {
      const txt = msg.text();
      // Ignore external font/tile network blocks if any
      if (/fonts\.googleapis|fonts\.gstatic|tile\.openstreetmap|cartocdn|maptiler/i.test(txt)) return;
      consoleErrors.push(txt);
    }
  });

  console.log('1. Opening app at', BASE_URL);
  await page.goto(BASE_URL, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await page.waitForSelector('#btn-mode-trass', { timeout: 15000 });
  const btnText = (await page.textContent('#btn-mode-trass')).trim();
  assert.ok(btnText.includes('Reclamos y GSF'), `Expected button text 'Reclamos y GSF', got '${btnText}'`);

  // Activate map overlay P1 + Micro-zonas N2 on Leaflet
  console.log('2. Testing Leaflet TRASS overlay (P1 Focos + Micro-zonas N2)...');
  await page.selectOption('#trass-map-layer', 'p1_focos');
  await page.waitForFunction(
    () => (document.getElementById('trass-map-status')?.textContent || '').includes('polígonos'),
    { timeout: 20000 }
  );
  await page.check('#chk-trass-microzonas');
  await page.waitForFunction(
    () => (document.getElementById('trass-map-status')?.textContent || '').includes('geocodificados'),
    { timeout: 20000 }
  );
  const mapStatus = await page.textContent('#trass-map-status');
  console.log('   Map overlay status:', mapStatus);

  // Switch to Mode 3: Reclamos y GSF
  console.log('3. Switching to Reclamos y GSF mode...');
  await page.click('#btn-mode-trass');
  await page.waitForSelector('#trass-view:not([hidden])', { timeout: 10000 });
  assert.ok(page.url().includes('mode=trass'), `URL should include mode=trass, got ${page.url()}`);

  // P1: Focos Críticos
  console.log('4. Checking Tab 1 (P1 Focos Críticos)...');
  await waitForTabReady(page, '#p1-exp-search');
  const p1Text = await page.textContent('#trass-panel-host');
  assert.ok(p1Text.includes('Radar de Alertas Tempranas'), 'P1 missing Radar de Alertas');
  assert.ok(await page.locator('#trass-panel-host svg').count() >= 2, 'P1 should render SVG charts');
  const p1Csv = await page.getAttribute('#trass-panel-host a[download]', 'href');
  assert.ok(p1Csv && p1Csv.includes('/api/v1/trass/focos/expedientes/export.csv'), `Invalid P1 CSV href: ${p1Csv}`);

  // P2: Reincidencia + Timeline modal
  console.log('5. Checking Tab 2 (P2 Reincidencia y Crónicos) + Timeline 360 modal...');
  await page.click('#trass-tab-btn-reincidencia');
  await waitForTabReady(page, '[data-p2-tl-eps]');
  assert.ok(page.url().includes('trassTab=reincidencia'), 'URL should reflect trassTab=reincidencia');
  await page.locator('[data-p2-tl-eps]').first().click();
  await page.waitForSelector('#entity-360-dialog[open] .trass-timeline-item', { timeout: 15000 });
  await page.click('#btn-close-entity-360');

  // P3: Scorecard EPS + Ficha/Motivos modal
  console.log('6. Checking Tab 3 (P3 Scorecard EPS) + Ficha 360 modal...');
  await page.click('#trass-tab-btn-scorecard');
  await waitForTabReady(page, '[data-p3-ficha-id]');
  await page.locator('[data-p3-ficha-id]').first().click();
  await page.waitForSelector('#entity-360-dialog[open]', { timeout: 15000 });
  await page.waitForFunction(
    () => (document.getElementById('entity-360-body')?.textContent || '').includes('Top motivos'),
    { timeout: 15000 }
  );
  await page.click('#btn-close-entity-360');

  // P4: Puente TRASS <-> GSF + Correlación modal
  console.log('7. Checking Tab 4 (P4 Puente TRASS ↔ GSF) + Correlación modal...');
  await page.click('#trass-tab-btn-puente');
  await waitForTabReady(page, '[data-p4-cor-id]');
  const p4Text = await page.textContent('#trass-panel-host');
  assert.ok(p4Text.includes('LIMA') && p4Text.includes('ICA'), 'P4 should display real modal departments (LIMA, ICA)');
  await page.locator('[data-p4-cor-id]').first().click();
  await page.waitForSelector('#entity-360-dialog[open] svg', { timeout: 15000 });
  await page.click('#btn-close-entity-360');

  // P5: Medidas Correctivas y GSF
  console.log('8. Checking Tab 5 (P5 Medidas Correctivas y GSF)...');
  await page.click('#trass-tab-btn-gsf');
  await waitForTabReady(page, '#p5-anio');
  const p5Text = await page.textContent('#trass-panel-host');
  assert.ok(p5Text.includes('Bandeja accionable de alertas MC'), 'P5 missing MC alert tray');
  const p5Csv = await page.getAttribute('#trass-panel-host a[download]', 'href');
  assert.ok(p5Csv && p5Csv.includes('/api/v1/trass/gsf/mc/alertas/export.csv'), `Invalid P5 CSV href: ${p5Csv}`);
  await page.click('[data-p5-sub="sup_pos"]');
  await waitForTabReady(page, '[data-p5-per]');

  // P6: Inversión MEF vs Conflictividad + Censo 2017 banner + Franja media label
  console.log('9. Checking Tab 6 (P6 Inversión MEF vs Conflictividad) + CPV 2017 banner...');
  await page.click('#trass-tab-btn-inversion');
  await waitForTabReady(page, '[data-testid="censo-2017-banner"]');
  const bannerTxt = await page.textContent('[data-testid="censo-2017-banner"]');
  assert.ok(bannerTxt.includes('2017'), `CPV 2017 banner missing year 2017: ${bannerTxt}`);
  const p6Text = await page.textContent('#trass-panel-host');
  assert.ok(
    p6Text.includes('Alta conflictividad · Inversión media'),
    'P6 should include highlight label "Alta conflictividad · Inversión media"'
  );
  const p6Csv = await page.getAttribute('#trass-panel-host a[download]', 'href');
  assert.ok(p6Csv && p6Csv.includes('/api/v1/trass/inversion-conflictividad/ranking/export.csv'), `Invalid P6 CSV href: ${p6Csv}`);

  // Return to map
  console.log('10. Returning to Mapa interactivo...');
  await page.click('#btn-trass-back-map');
  await page.waitForSelector('#map-view:not([hidden])', { timeout: 10000 });
  assert.ok(!page.url().includes('mode=trass'), 'URL should clear mode=trass when returning to map');

  await browser.close();

  if (pageErrors.length || consoleErrors.length) {
    console.error('Page errors:', pageErrors);
    console.error('Console errors:', consoleErrors);
    process.exit(1);
  }
  console.log('ALL TRASS FRONTEND E2E CHECKS PASSED!');
}

run().catch((err) => {
  console.error('E2E FAILED:', err);
  process.exit(1);
});
