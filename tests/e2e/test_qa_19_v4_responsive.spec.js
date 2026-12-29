/**
 * Suite QA 19 · v4 Responsive Layout (390x844, 768x1024, 1440x900),
 * Touch Targets (>=44px), Bottom-Sheet Map/Dialog, Content-Visibility & AbortController.
 *
 * Ejecución:
 *   node tests/e2e/test_qa_19_v4_responsive.spec.js
 */
'use strict';

const { chromium } = require('playwright');

const BASE_URL = process.env.BASE_URL || 'http://127.0.0.1:8082/';

function assert(cond, msg) {
  if (!cond) {
    throw new Error(`ASSERTION FAILED: ${msg}`);
  }
}

async function assertNoHorizontalOverflow(page, label) {
  const m = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
  }));
  assert(
    m.scrollWidth <= m.innerWidth + 1,
    `[${label}] Horizontal overflow: scrollWidth=${m.scrollWidth} > innerWidth=${m.innerWidth}`
  );
}

async function run() {
  console.log('===================================================================');
  console.log('QA 19 · v4 Responsive UI/UX, Touch Targets & AbortController');
  console.log(`Target: ${BASE_URL}`);
  console.log('===================================================================');

  const browser = await chromium.launch({
    headless: true,
    args: ['--no-sandbox', '--disable-setuid-sandbox'],
  });

  const consoleErrors = [];
  const viewports = [
    { name: 'mobile-390x844', width: 390, height: 844, hasTouch: true },
    { name: 'tablet-768x1024', width: 768, height: 1024, hasTouch: true },
    { name: 'desktop-1440x900', width: 1440, height: 900, hasTouch: false },
  ];

  try {
    // 1. Cross-viewport layout, overflow, map bottom-sheet, KPI grids & dialog
    for (const vp of viewports) {
      const context = await browser.newContext({
        viewport: { width: vp.width, height: vp.height },
        hasTouch: vp.hasTouch,
        isMobile: vp.width <= 480,
      });
      const page = await context.newPage();
      page.on('console', (msg) => {
        if (msg.type() === 'error') consoleErrors.push(`[${vp.name}] console.error: ${msg.text()}`);
      });
      page.on('pageerror', (err) => consoleErrors.push(`[${vp.name}] pageerror: ${err.message}`));

      // 1a. Map View check
      await page.goto(BASE_URL, { waitUntil: 'networkidle', timeout: 30000 });
      await page.waitForSelector('#map', { timeout: 15000 });
      await page.waitForTimeout(300);
      await assertNoHorizontalOverflow(page, `${vp.name} map-view`);

      if (vp.width <= 768) {
        const mapMetrics = await page.evaluate(() => {
          const mapEl = document.getElementById('map');
          const panelEl = document.getElementById('detail-panel');
          const mapRect = mapEl ? mapEl.getBoundingClientRect() : null;
          const panelRect = panelEl ? panelEl.getBoundingClientRect() : null;
          return {
            mapHeight: mapRect ? mapRect.height : 0,
            panelHeight: panelRect ? panelRect.height : 0,
            viewportHeight: window.innerHeight,
          };
        });
        assert(
          mapMetrics.mapHeight >= mapMetrics.viewportHeight * 0.55,
          `[${vp.name}] Leaflet map too small (${mapMetrics.mapHeight}px vs ${mapMetrics.viewportHeight}px)`
        );
        assert(
          mapMetrics.panelHeight <= 85,
          `[${vp.name}] Collapsed #detail-panel peek bar too tall (${mapMetrics.panelHeight}px)`
        );

        // Touch target >= 44px check for visible mobile controls
        const smallTargets = await page.evaluate(() => {
          const selectors = ['#btn-open-drawer', '.map-layer-pill', '.mode-switch-btn'];
          const bad = [];
          selectors.forEach((sel) => {
            document.querySelectorAll(sel).forEach((el) => {
              const r = el.getBoundingClientRect();
              if (r.width === 0 && r.height === 0) return;
              if (r.height < 43.5) {
                bad.push({ sel, text: (el.textContent || '').trim(), h: Math.round(r.height), w: Math.round(r.width) });
              }
            });
          });
          return bad;
        });
        assert(smallTargets.length === 0, `[${vp.name}] Touch targets < 44px: ${JSON.stringify(smallTargets)}`);

        // Open & close mobile filter drawer
        await page.click('#btn-open-drawer');
        await page.waitForSelector('#filter-drawer.is-open:not([hidden])', { timeout: 5000 });
        await page.click('#btn-close-drawer');
        await page.waitForSelector('#filter-drawer[hidden]', { state: 'attached', timeout: 5000 });
      }

      // 1b. Executive View across all 4 tabs
      await page.goto(`${BASE_URL}?executive=1&tab=panorama&macro=SUR&dept=AREQUIPA`, {
        waitUntil: 'networkidle',
        timeout: 30000,
      });
      await page.waitForSelector('#executive-view:not([hidden])', { timeout: 15000 });
      await page.waitForSelector('#exec-panorama:not([hidden])', { timeout: 15000 });
      await page.waitForTimeout(400);

      for (const tabId of ['panorama', 'inversiones', 'lluvias', 'interrupciones']) {
        await page.click(`#exec-tab-${tabId}`);
        await page.waitForSelector(`#exec-${tabId}:not([hidden])`, { timeout: 15000 });
        await page.waitForTimeout(450);
        await assertNoHorizontalOverflow(page, `${vp.name} exec-${tabId}`);
      }

      // Check content-visibility: auto on heavy executive cards/panels
      const cvCheck = await page.evaluate(() => {
        const el = document.querySelector('.exec-bento-card, .interr-panel, .exec-table-wrap');
        if (!el) return null;
        return window.getComputedStyle(el).contentVisibility;
      });
      assert(cvCheck === 'auto', `[${vp.name}] Expected content-visibility: auto on heavy panels, got ${cvCheck}`);

      // Check KPI grid columns adaptation
      await page.click('#exec-tab-panorama');
      await page.waitForSelector('#exec-panorama:not([hidden]) .kpi-grid', { timeout: 10000 });
      const kpiCols = await page.evaluate(() => {
        const grid = document.querySelector('#exec-panorama .kpi-grid');
        if (!grid) return 0;
        const tpl = window.getComputedStyle(grid).gridTemplateColumns.trim();
        return tpl ? tpl.split(/\s+/).length : 0;
      });
      if (vp.width <= 560) {
        assert(kpiCols === 1, `[${vp.name}] Expected 1 KPI col on mobile, got ${kpiCols}`);
      } else if (vp.width <= 1024) {
        assert(kpiCols === 2, `[${vp.name}] Expected 2 KPI cols on tablet, got ${kpiCols}`);
      } else {
        assert(kpiCols >= 3, `[${vp.name}] Expected >=3 KPI cols on desktop, got ${kpiCols}`);
      }

      // Check <dialog id="entity-360-dialog"> responsive geometry
      await page.click('#exec-tab-inversiones');
      await page.waitForSelector('#exec-inversiones .exec-table-wrap table tbody tr', { timeout: 15000 });
      const cuiBtn = page.locator('#exec-inversiones [data-cui], #exec-inversiones .cui-link, #exec-inversiones [data-open-cui]').first();
      if ((await cuiBtn.count()) > 0) {
        await cuiBtn.click();
        await page.waitForSelector('#entity-360-dialog[open]', { timeout: 10000 });
        await page.waitForTimeout(350);
        const dlgRect = await page.evaluate(() => {
          const d = document.getElementById('entity-360-dialog');
          const r = d.getBoundingClientRect();
          return { width: r.width, bottom: r.bottom, vw: window.innerWidth, vh: window.innerHeight };
        });
        assert(dlgRect.width <= dlgRect.vw + 1, `[${vp.name}] Dialog overflows viewport width`);
        if (vp.width <= 640) {
          assert(dlgRect.width >= dlgRect.vw - 2, `[${vp.name}] Mobile dialog should span full width as bottom-sheet: ${JSON.stringify(dlgRect)}`);
        }
        await page.click('#btn-close-entity-360');
      }

      await context.close();
      console.log(`[PASS] ${vp.name}: zero overflow, adaptive KPI/map/dialog geometry, touch targets OK`);
    }

    // 2. Rapid-switch AbortController resilience & zero console errors
    const rapidCtx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const rapidPage = await rapidCtx.newPage();
    rapidPage.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(`[rapid] console.error: ${msg.text()}`);
    });
    rapidPage.on('pageerror', (err) => consoleErrors.push(`[rapid] pageerror: ${err.message}`));

    await rapidPage.goto(`${BASE_URL}?executive=1&tab=panorama&macro=NORTE`, {
      waitUntil: 'networkidle',
      timeout: 30000,
    });
    await rapidPage.waitForSelector('#executive-view:not([hidden])', { timeout: 15000 });

    // Rapidly fire macro & tab switches without awaiting each response
    await rapidPage.selectOption('#sel-macro', 'CENTRO');
    await rapidPage.click('#exec-tab-lluvias');
    await rapidPage.selectOption('#sel-macro', 'ORIENTE');
    await rapidPage.click('#exec-tab-inversiones');
    await rapidPage.selectOption('#sel-macro', 'SUR');
    await rapidPage.selectOption('#sel-dept', 'AREQUIPA');
    await rapidPage.click('#exec-tab-interrupciones');

    await rapidPage.waitForSelector('#exec-interrupciones:not([hidden])', { timeout: 15000 });
    await rapidPage.waitForTimeout(800);

    const finalState = await rapidPage.evaluate(() => ({
      macro: window.appState.macro,
      dept: window.appState.department,
      tab: window.appState.executiveTab,
      hasErrorUi: Boolean(document.querySelector('#exec-interrupciones .exec-error-state')),
    }));
    assert(
      finalState.macro === 'SUR' && finalState.dept === 'AREQUIPA' && finalState.tab === 'interrupciones',
      `Rapid switch final state mismatch: ${JSON.stringify(finalState)}`
    );
    assert(!finalState.hasErrorUi, 'Rapid switch left an error state UI');

    await rapidCtx.close();
    assert(consoleErrors.length === 0, `Console/page errors detected: ${JSON.stringify(consoleErrors)}`);
    console.log('[PASS] Rapid-switch AbortController & zero console/page errors verified');
  } finally {
    await browser.close();
  }
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
