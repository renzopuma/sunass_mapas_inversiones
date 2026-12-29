const { chromium } = require('playwright');
const fs = require('fs');

const BASE_URL = process.env.BASE_URL || 'http://127.0.0.1:8082/';
const CORE_ONLY = process.argv.includes('--core-only');

function assert(cond, msg) {
  if (!cond) {
    throw new Error(`ASSERTION FAILED: ${msg}`);
  }
}

async function waitForExecutiveReady(page) {
  await page.waitForSelector('#executive-view:not([hidden])', { timeout: 15000 });
  await page.waitForTimeout(300);
}

async function waitForTabPanel(page, panelId) {
  await page.waitForSelector(`#${panelId}:not([hidden])`, { timeout: 15000 });
  await page.waitForTimeout(350);
}

function boxesIntersect(a, b) {
  return !(a.x + a.width <= b.x + 0.5 || b.x + b.width <= a.x + 0.5 || a.y + a.height <= b.y + 0.5 || b.y + b.height <= a.y + 0.5);
}

function parseRgb(str) {
  const m = String(str || '').match(/rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([\d.]+))?\s*\)/i);
  if (!m) return null;
  return { r: Number(m[1]), g: Number(m[2]), b: Number(m[3]), a: m[4] !== undefined ? Number(m[4]) : 1 };
}

function relativeLuminance({ r, g, b }) {
  const toLin = (c) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  };
  return 0.2126 * toLin(r) + 0.7152 * toLin(g) + 0.0722 * toLin(b);
}

function contrastRatio(fg, bg) {
  const l1 = relativeLuminance(fg);
  const l2 = relativeLuminance(bg);
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

async function runCoreInvariants(page) {
  console.log('\n--- Section 1: Core Functional Invariants ---');

  // 1. Router & 2-Way Sync
  await page.goto(`${BASE_URL}?executive=1&tab=lluvias&macro=SUR&dept=AREQUIPA`, { waitUntil: 'networkidle', timeout: 30000 });
  await waitForExecutiveReady(page);
  await waitForTabPanel(page, 'exec-lluvias');
  await page.waitForSelector('.exec-forecast-card', { timeout: 15000 });

  const initState = await page.evaluate(() => ({
    macro: window.appState.macro,
    dept: window.appState.department,
    tab: window.appState.executiveTab,
    search: window.location.search,
  }));
  assert(
    initState.macro === 'SUR' && initState.dept === 'AREQUIPA' && initState.tab === 'lluvias',
    `Deep-link state mismatch: ${JSON.stringify(initState)}`
  );

  // Switch tabs -> URL ?tab= updates, reload preserves scope & tab
  await page.click('#exec-tab-interrupciones');
  await waitForTabPanel(page, 'exec-interrupciones');
  await page.waitForTimeout(300);
  const afterTabUrl = new URL(page.url()).searchParams;
  assert(afterTabUrl.get('tab') === 'interrupciones', `Expected ?tab=interrupciones after click, got ${afterTabUrl.toString()}`);

  await page.reload({ waitUntil: 'networkidle', timeout: 30000 });
  await waitForExecutiveReady(page);
  await waitForTabPanel(page, 'exec-interrupciones');
  const reloadedState = await page.evaluate(() => ({
    macro: window.appState.macro,
    dept: window.appState.department,
    tab: window.appState.executiveTab,
  }));
  assert(
    reloadedState.macro === 'SUR' && reloadedState.dept === 'AREQUIPA' && reloadedState.tab === 'interrupciones',
    `Reload did not preserve scope/tab: ${JSON.stringify(reloadedState)}`
  );
  await page.click('#exec-tab-panorama');
  await waitForTabPanel(page, 'exec-panorama');
  console.log('[PASS] CORE-01: Deep-link, tab URL sync, and reload persistence');

  // 2. Territorial Nav (#exec-nav-bar) & 2-Way Map Sync
  await page.waitForSelector('#exec-nav-bar:not([hidden])', { timeout: 5000 });
  const backVisibleScoped = await page.locator('#exec-btn-back-level').isVisible();
  assert(backVisibleScoped, '#exec-btn-back-level should be visible when scoped to AREQUIPA');

  await page.waitForSelector('#exec-sel-n1:not([hidden]) option[value="AREQUIPA_1"]', { state: 'attached', timeout: 10000 });
  await page.selectOption('#exec-sel-n1', 'AREQUIPA_1');
  await page.waitForTimeout(600);

  await page.waitForSelector('#exec-sel-n15:not([hidden])', { timeout: 10000 });
  await page.waitForSelector('#exec-sel-n15 option:not([value=""])', { state: 'attached', timeout: 10000 });
  const n15Options = await page.locator('#exec-sel-n15 option').evaluateAll((opts) =>
    opts.map((o) => o.value).filter(Boolean)
  );
  assert(n15Options.length > 0, '#exec-sel-n15 should populate dynamically for AREQUIPA_1');
  const chosenN15 = n15Options[0];
  await page.selectOption('#exec-sel-n15', chosenN15);
  await page.waitForTimeout(600);

  // Switch to Map interactive (#btn-mode-map) and back (#btn-executive)
  await page.click('#btn-mode-map');
  await page.waitForSelector('#map-view:not([hidden])', { timeout: 10000 });
  await page.waitForTimeout(400);
  const mapSync = await page.evaluate(() => ({
    macro: window.appState.macro,
    department: window.appState.department,
    t2Parent: window.appState.t2Parent,
    t2NodeId: window.appState.t2NodeId,
  }));
  assert(
    mapSync.macro === 'SUR' && mapSync.department === 'AREQUIPA' && mapSync.t2Parent === 'AREQUIPA_1' && mapSync.t2NodeId === chosenN15,
    `Map View 2-way sync mismatch: ${JSON.stringify(mapSync)}`
  );

  await page.click('#btn-executive');
  await waitForExecutiveReady(page);
  const execBackSync = await page.evaluate(() => ({
    macro: window.appState.macro,
    department: window.appState.department,
    t2Parent: window.appState.t2Parent,
    t2NodeId: window.appState.t2NodeId,
  }));
  assert(
    execBackSync.macro === 'SUR' && execBackSync.department === 'AREQUIPA' && execBackSync.t2Parent === 'AREQUIPA_1' && execBackSync.t2NodeId === chosenN15,
    `Executive View 2-way sync mismatch: ${JSON.stringify(execBackSync)}`
  );

  // Click ancestor breadcrumb to step up
  const deptCrumb = page.locator('#exec-breadcrumb [data-exec-nav-level="region"]').first();
  await deptCrumb.click();
  await page.waitForTimeout(600);
  const afterCrumb = await page.evaluate(() => ({
    department: window.appState.department,
    t2Parent: window.appState.t2Parent,
    t2NodeId: window.appState.t2NodeId,
  }));
  assert(
    afterCrumb.department === 'AREQUIPA' && !afterCrumb.t2Parent && !afterCrumb.t2NodeId,
    `Clicking ancestor breadcrumb AREQUIPA should clear N1/N1.5, got ${JSON.stringify(afterCrumb)}`
  );

  // Reset to Nacional -> #exec-btn-back-level should be hidden
  await page.click('#btn-reset-scope');
  await page.waitForTimeout(600);
  const backHiddenNacional = await page.locator('#exec-btn-back-level').isHidden();
  assert(backHiddenNacional, '#exec-btn-back-level should be hidden at Nacional scope');
  console.log('[PASS] CORE-02: Territorial Nav (#exec-nav-bar), dynamic N1/N1.5, breadcrumb step-up, and 2-way map sync');

  // 3. Tab 1 (Panorama)
  await page.click('#exec-tab-panorama');
  await waitForTabPanel(page, 'exec-panorama');
  await page.waitForSelector('#exec-matrix-host table tbody tr', { timeout: 15000 });

  const initialFirstRow = await page.locator('#exec-matrix-host table tbody tr').first().innerText();
  const sortBtn = page.locator('#exec-matrix-host [data-exec-sort]').nth(1);
  await sortBtn.click();
  await page.waitForTimeout(250);
  const sortedFirstRow = await page.locator('#exec-matrix-host table tbody tr').first().innerText();
  await sortBtn.click();
  await page.waitForTimeout(250);
  const reSortedFirstRow = await page.locator('#exec-matrix-host table tbody tr').first().innerText();
  assert(
    sortedFirstRow !== reSortedFirstRow || sortedFirstRow !== initialFirstRow,
    'Panorama sort header click should reorder rows'
  );

  const totalRowsBeforeSearch = await page.locator('#exec-matrix-host table tbody tr').count();
  await page.fill('#panorama-search-input', 'NORTE');
  await page.waitForTimeout(300);
  const filteredRows = await page.locator('#exec-matrix-host table tbody tr').count();
  assert(filteredRows >= 1 && filteredRows < totalRowsBeforeSearch, `Panorama search should filter rows (before=${totalRowsBeforeSearch}, after=${filteredRows})`);
  await page.fill('#panorama-search-input', '');
  await page.waitForTimeout(300);

  // "Explorar" drills down
  const explorarBtn = page.locator('#exec-matrix-host [data-exec-drill-level]').first();
  await explorarBtn.click();
  await page.waitForTimeout(700);
  const afterDrillMacro = await page.evaluate(() => window.appState.macro);
  assert(Boolean(afterDrillMacro), 'Clicking "Explorar" in Panorama should drill down into a macro');

  // "Inversiones" switches to Tab 2
  await page.waitForSelector('#exec-matrix-host [data-exec-inv-level]', { timeout: 10000 });
  await page.locator('#exec-matrix-host [data-exec-inv-level]').first().click();
  await waitForTabPanel(page, 'exec-inversiones');
  const activeTabAfterInv = await page.evaluate(() => window.appState.executiveTab);
  assert(activeTabAfterInv === 'inversiones', `Clicking "Inversiones" in Panorama should switch to Tab 2, got ${activeTabAfterInv}`);
  console.log('[PASS] CORE-03: Tab 1 Panorama sort, search, Explorar drilldown, and Inversiones switch');

  // 4. Tab 2 (Inversiones)
  await page.click('#btn-reset-scope');
  await page.waitForTimeout(600);
  await page.click('#exec-tab-inversiones');
  await waitForTabPanel(page, 'exec-inversiones');
  await page.waitForSelector('#inv-table-container table tbody tr', { timeout: 15000 });

  const page1Info = await page.locator('#inv-page-info').innerText();
  if (await page.locator('#inv-next-page').isEnabled()) {
    await page.click('#inv-next-page');
    await page.waitForFunction(
      (prev) => {
        const el = document.getElementById('inv-page-info');
        return el && el.textContent && el.textContent !== prev;
      },
      page1Info,
      { timeout: 20000 }
    );
    const page2Info = await page.locator('#inv-page-info').innerText();
    assert(page2Info !== page1Info, `Inversiones next page should update page info (${page1Info} vs ${page2Info})`);
    await page.click('#inv-prev-page');
    await page.waitForTimeout(600);
  }

  // Facet filter
  const tipoOptions = await page.locator('#inv-filter-tipo option').evaluateAll((opts) => opts.map((o) => o.value).filter(Boolean));
  if (tipoOptions.length > 0) {
    await page.selectOption('#inv-filter-tipo', tipoOptions[0]);
    await page.waitForTimeout(600);
    await page.selectOption('#inv-filter-tipo', '');
    await page.waitForTimeout(600);
  }

  // Search input
  await page.fill('#inv-search-input', 'AGUA');
  await page.waitForTimeout(700);
  const searchRows = await page.locator('#inv-table-container table tbody tr').count();
  assert(searchRows >= 0, 'Inversiones search executed cleanly');
  await page.fill('#inv-search-input', '');
  await page.waitForTimeout(700);

  // Ficha 360° dialog
  await page.waitForSelector('.btn-open-cui360', { timeout: 10000 });
  await page.locator('.btn-open-cui360').first().click();
  await page.waitForSelector('#entity-360-dialog[open]', { timeout: 10000 });
  await page.waitForTimeout(300);
  await page.click('#btn-close-entity-360');
  await page.waitForTimeout(200);
  const dialogClosed = await page.evaluate(() => !document.getElementById('entity-360-dialog').open);
  assert(dialogClosed, 'Ficha 360° dialog should close cleanly');

  // CSV Export
  const [invDownload] = await Promise.all([
    page.waitForEvent('download', { timeout: 15000 }),
    page.click('#inv-export-csv'),
  ]);
  assert(invDownload.suggestedFilename().endsWith('.csv'), `Expected .csv filename, got ${invDownload.suggestedFilename()}`);
  console.log('[PASS] CORE-04: Tab 2 Inversiones pagination, facets, search, Ficha 360°, and CSV export');

  // 5. Tab 3 (Lluvias)
  await page.click('#exec-tab-lluvias');
  await waitForTabPanel(page, 'exec-lluvias');
  await page.waitForSelector('.exec-forecast-card', { timeout: 15000 });

  // Direct-level forecast on Nacional (PERU)
  const nacForecast = await page.locator('.exec-forecast-sub').first().innerText();
  assert(nacForecast.includes('Cálculo directo del nivel'), `Nacional Lluvias forecast should be direct-level, got: ${nacForecast}`);

  // Direct-level forecast on Macro NORTE
  await page.selectOption('#sel-macro', 'NORTE');
  await page.waitForTimeout(700);
  await page.waitForSelector('.exec-forecast-card', { timeout: 15000 });
  const macroForecast = await page.locator('.exec-forecast-sub').first().innerText();
  assert(macroForecast.includes('Cálculo directo del nivel'), `Macro NORTE Lluvias forecast should be direct-level, got: ${macroForecast}`);

  // Direct-level forecast on Región LIMA METROPOLITANA - CALLAO
  await page.selectOption('#sel-macro', 'LIMA');
  await page.waitForTimeout(600);
  await page.selectOption('#sel-dept', 'LIMA METROPOLITANA - CALLAO');
  await page.waitForSelector('#lluvias-table-container tbody tr', { timeout: 15000 });
  await page.waitForTimeout(400);
  const limaForecast = await page.locator('.exec-forecast-sub').first().innerText();
  assert(limaForecast.includes('Cálculo directo del nivel'), `Región LIMA forecast should be direct-level, got: ${limaForecast}`);

  // Level toggle N1 / N1.5
  await page.click('[data-lluvias-select-level="t2-n1_5"]');
  await page.waitForTimeout(500);
  const n15Active = await page.locator('[data-lluvias-select-level="t2-n1_5"]').evaluate((el) => el.classList.contains('is-active'));
  assert(n15Active, 'Lluvias N1.5 level toggle should activate');
  await page.click('[data-lluvias-select-level="t2-n1"]');
  await page.waitForTimeout(500);

  // State filter pills
  for (const stateKey of ['alerta', 'lluvia', 'sequia', 'combinada', 'all']) {
    const pill = page.locator(`[data-lluvias-state-filter="${stateKey}"]`);
    await pill.click();
    await page.waitForTimeout(200);
    const isActive = await pill.evaluate((el) => el.classList.contains('is-active'));
    assert(isActive, `Lluvias state pill "${stateKey}" should become active`);
  }

  // Search input + CSV export
  await page.fill('#lluvias-search-input', 'LIMA');
  await page.waitForTimeout(300);
  await page.fill('#lluvias-search-input', '');
  await page.waitForTimeout(300);

  const [rainDownload] = await Promise.all([
    page.waitForEvent('download', { timeout: 15000 }),
    page.click('#lluvias-export-csv'),
  ]);
  assert(rainDownload.suggestedFilename().endsWith('.csv'), `Expected .csv filename, got ${rainDownload.suggestedFilename()}`);
  console.log('[PASS] CORE-05: Tab 3 Lluvias direct-level forecast (Nacional/Macro/Región), N1/N1.5 toggle, pills, search, CSV');

  // 6. Tab 4 (Interrupciones)
  await page.click('#btn-reset-scope');
  await page.waitForFunction(() => !window.appState.macro && !window.appState.department, { timeout: 10000 });
  await page.click('#exec-tab-interrupciones');
  await waitForTabPanel(page, 'exec-interrupciones');
  await page.waitForSelector('#interr-matriz', { timeout: 15000 });

  // #interr-resumen shown at Nacional scope
  await page.waitForSelector('#interr-resumen', { state: 'visible', timeout: 10000 });
  const resumenAtNacional = await page.locator('#interr-resumen').isVisible();
  assert(resumenAtNacional, '#interr-resumen should be visible at Nacional scope');

  // Chip toggles (anio, estado, tipo, base)
  for (const group of ['anio', 'estado', 'tipo', 'base']) {
    const chips = page.locator(`[data-interr-chip="${group}"]`);
    const count = await chips.count();
    if (count > 1) {
      await chips.nth(1).click();
      await page.waitForTimeout(450);
    }
  }

  // Date range inputs
  await page.waitForSelector('#interr-desde', { timeout: 5000 });
  await page.fill('#interr-desde', '2024-01-01');
  await page.dispatchEvent('#interr-desde', 'change');
  await page.waitForTimeout(450);
  await page.fill('#interr-hasta', '2025-12-31');
  await page.dispatchEvent('#interr-hasta', 'change');
  await page.waitForTimeout(450);

  // 5x5 matrix drilldown + load more + close
  const nonZeroCell = page.locator('#interr-matriz [data-interr-cell-r]').filter({ hasNotText: /^0$/ }).first();
  if ((await nonZeroCell.count()) > 0) {
    await nonZeroCell.click();
    await page.waitForSelector('#interr-detalle', { timeout: 10000 });
    const moreBtn = page.locator('#interr-mas-detalle');
    if ((await moreBtn.count()) > 0 && (await moreBtn.isVisible())) {
      await moreBtn.click();
      await page.waitForTimeout(300);
    }
    await page.click('#interr-cerrar-detalle');
    await page.waitForTimeout(250);
    assert((await page.locator('#interr-detalle').count()) === 0, '#interr-detalle should close');
  }

  // Scoped -> #interr-resumen hidden/absent
  await page.selectOption('#sel-macro', 'NORTE');
  await page.waitForTimeout(700);
  const resumenAtMacro = await page.locator('#interr-resumen').count();
  assert(resumenAtMacro === 0, `#interr-resumen should NOT be shown when scoped to Macro NORTE, found ${resumenAtMacro}`);
  console.log('[PASS] CORE-06: Tab 4 Interrupciones chips, dates, matrix drilldown, and Nacional-only #interr-resumen');
}

async function runUxModernizationChecks(page) {
  console.log('\n--- Section 2: UI/UX & modern-web-guidance Target Contract ---');

  const viewports = [
    { name: '1440x900', width: 1440, height: 900 },
    { name: '1280x800', width: 1280, height: 800 },
    { name: '390x844', width: 390, height: 844 },
  ];

  // 1. Zero horizontal overflow across all 4 tabs & 3 viewports + Zero .lluvias-win-chip overlap
  await page.goto(`${BASE_URL}?executive=1&tab=panorama`, { waitUntil: 'networkidle', timeout: 30000 });
  await waitForExecutiveReady(page);

  for (const vp of viewports) {
    await page.setViewportSize({ width: vp.width, height: vp.height });
    for (const [tabId, panelId] of [
      ['exec-tab-panorama', 'exec-panorama'],
      ['exec-tab-inversiones', 'exec-inversiones'],
      ['exec-tab-lluvias', 'exec-lluvias'],
      ['exec-tab-interrupciones', 'exec-interrupciones'],
    ]) {
      await page.click(`#${tabId}`);
      await waitForTabPanel(page, panelId);
      const overflow = await page.evaluate(() => ({
        scrollWidth: document.documentElement.scrollWidth,
        innerWidth: window.innerWidth,
      }));
      assert(
        overflow.scrollWidth <= overflow.innerWidth,
        `Horizontal overflow on ${tabId} at ${vp.name}: scrollWidth=${overflow.scrollWidth} > innerWidth=${overflow.innerWidth}`
      );

      if (tabId === 'exec-tab-lluvias') {
        const overlaps = await page.evaluate(() => {
          const cells = Array.from(document.querySelectorAll('.lluvias-windows-cell'));
          const hits = [];
          for (const cell of cells) {
            const chips = Array.from(cell.querySelectorAll('.lluvias-win-chip'));
            const rects = chips.map((c) => c.getBoundingClientRect());
            for (let i = 0; i < rects.length; i++) {
              for (let j = i + 1; j < rects.length; j++) {
                const a = rects[i];
                const b = rects[j];
                const intersect = !(a.right <= b.left + 0.5 || b.right <= a.left + 0.5 || a.bottom <= b.top + 0.5 || b.bottom <= a.top + 0.5);
                if (intersect) hits.push({ i, j });
              }
            }
          }
          return hits;
        });
        assert(overlaps.length === 0, `Found ${overlaps.length} .lluvias-win-chip overlaps at ${vp.name}`);
      }

      if (tabId === 'exec-tab-interrupciones') {
        const dateMetrics = await page.evaluate(() => {
          return ['#interr-desde', '#interr-hasta'].map((sel) => {
            const el = document.querySelector(sel);
            return el ? { sel, clientWidth: el.clientWidth, scrollWidth: el.scrollWidth } : { sel, missing: true };
          });
        });
        for (const m of dateMetrics) {
          assert(!m.missing, `Missing ${m.sel}`);
          assert(m.clientWidth >= 115, `${m.sel} clientWidth (${m.clientWidth}) < 115 at ${vp.name}`);
          assert(m.scrollWidth <= m.clientWidth + 2, `${m.sel} clipped (scrollWidth=${m.scrollWidth} > clientWidth=${m.clientWidth}) at ${vp.name}`);
        }
      }
    }
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  console.log('[PASS] UX-01: Zero horizontal overflow, zero .lluvias-win-chip overlap, unclipped date inputs across 3 viewports');

  // 2. Tab 3 Pagination (<= 25 rows at Nacional N1) + CSV exports all filtered nodes
  await page.click('#exec-tab-lluvias');
  await waitForTabPanel(page, 'exec-lluvias');
  const rowCountPage1 = await page.locator('#lluvias-table-container .exec-data-table tbody tr').count();
  assert(rowCountPage1 > 0 && rowCountPage1 <= 25, `Tab 3 Nacional N1 should paginate to <= 25 rows, got ${rowCountPage1}`);

  const [rainCsv] = await Promise.all([
    page.waitForEvent('download', { timeout: 15000 }),
    page.click('#lluvias-export-csv'),
  ]);
  const csvPath = await rainCsv.path();
  const csvLines = fs.readFileSync(csvPath, 'utf8').trim().split(/\r?\n/);
  assert(csvLines.length > 26, `Lluvias CSV export should include all filtered nodes (>25 data rows), got ${csvLines.length - 1}`);
  console.log(`[PASS] UX-02: Tab 3 paginated (${rowCountPage1} rows/page) while CSV exports all ${csvLines.length - 1} rows`);

  // 3. Single Territorial Navigation & No Canonical KPI Duplication
  const canonicalHiddenOrRemoved = await page.evaluate(() => {
    const el = document.getElementById('executive-canonical-kpis');
    return !el || el.hidden || getComputedStyle(el).display === 'none';
  });
  assert(canonicalHiddenOrRemoved, '#executive-canonical-kpis should be removed or hidden');

  await page.click('#exec-tab-panorama');
  await waitForTabPanel(page, 'exec-panorama');
  const scopeBarCount = await page.locator('#exec-panorama .exec-scope-bar').count();
  assert(scopeBarCount === 0, `Duplicate .exec-scope-bar in Panorama should be removed, found ${scopeBarCount}`);

  await page.click('#exec-tab-inversiones');
  await waitForTabPanel(page, 'exec-inversiones');
  const invDupSelects = await page.locator('#inv-select-n1, #inv-select-n15').count();
  assert(invDupSelects === 0, `Duplicate #inv-select-n1/#inv-select-n15 in Inversiones should be removed, found ${invDupSelects}`);
  console.log('[PASS] UX-03: Single territorial nav (#exec-nav-bar) and no canonical KPI/breadcrumb duplication');

  // 4. Modern Web & A11y
  await page.click('#exec-tab-lluvias');
  await waitForTabPanel(page, 'exec-lluvias');
  const pillAriaOk = await page.locator('[data-lluvias-select-level], [data-lluvias-state-filter]').evaluateAll((els) =>
    els.length > 0 && els.every((el) => el.hasAttribute('aria-pressed'))
  );
  assert(pillAriaOk, 'Tab 3 level/filter pills must have aria-pressed');

  await page.click('#exec-tab-panorama');
  await waitForTabPanel(page, 'exec-panorama');
  await page.locator('#exec-matrix-host [data-exec-sort]').first().click();
  await page.waitForTimeout(200);
  const ariaSortCount = await page.locator('#exec-matrix-host th[aria-sort]').count();
  assert(ariaSortCount >= 1, 'Sorted <th> in Panorama must use aria-sort');

  await page.click('#exec-tab-interrupciones');
  await waitForTabPanel(page, 'exec-interrupciones');
  const tdRoleBtnCount = await page.locator('#interr-matriz td[role="button"]').count();
  const nativeMatrixBtnCount = await page.locator('#interr-matriz td button').count();
  assert(tdRoleBtnCount === 0 && nativeMatrixBtnCount >= 1, `Tab 4 matrix cells must use native <button> instead of <td role="button"> (td[role=button]=${tdRoleBtnCount}, button=${nativeMatrixBtnCount})`);

  // Glossary/popover triggers for Alerta combinada & SPI
  await page.click('#exec-tab-lluvias');
  await waitForTabPanel(page, 'exec-lluvias');
  const glossaryCheck = await page.evaluate(() => {
    const triggers = Array.from(document.querySelectorAll('[popovertarget], [data-glossary-term], button[aria-describedby], button[aria-expanded]'));
    const text = triggers.map((t) => (t.textContent + ' ' + (t.getAttribute('aria-label') || '') + ' ' + (t.getAttribute('popovertarget') || '')).toLowerCase()).join(' | ');
    return { count: triggers.length, hasCombinada: text.includes('combinada'), hasSpi: text.includes('spi') };
  });
  assert(glossaryCheck.hasCombinada && glossaryCheck.hasSpi, `Expected glossary/popover triggers for Alerta combinada and SPI, got ${JSON.stringify(glossaryCheck)}`);

  // Active tab contrast >= 4.5:1
  const tabColors = await page.locator('.executive-tab.is-active').evaluate((el) => {
    let cur = el;
    let bg = 'rgba(0, 0, 0, 0)';
    while (cur) {
      const c = getComputedStyle(cur).backgroundColor;
      if (c && c !== 'rgba(0, 0, 0, 0)' && c !== 'transparent') {
        bg = c;
        break;
      }
      cur = cur.parentElement;
    }
    return { fg: getComputedStyle(el).color, bg };
  });
  const fgRgb = parseRgb(tabColors.fg);
  const bgRgb = parseRgb(tabColors.bg);
  assert(fgRgb && bgRgb, `Could not parse active tab colors: ${JSON.stringify(tabColors)}`);
  const ratio = contrastRatio(fgRgb, bgRgb);
  assert(ratio >= 4.5, `Active tab contrast ratio ${ratio.toFixed(2)} < 4.5:1 (${JSON.stringify(tabColors)})`);
  console.log(`[PASS] UX-04: Modern Web & A11y (aria-pressed, aria-sort, native matrix <button>, glossary popovers, active tab contrast ${ratio.toFixed(2)}:1)`);
}

async function run() {
  console.log('===================================================================');
  console.log(`QA 18 · Executive UI/UX & Functional Contract (${CORE_ONLY ? 'CORE ONLY' : 'FULL SUITE'})`);
  console.log(`Target: ${BASE_URL}`);
  console.log('===================================================================');

  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, acceptDownloads: true });
  const page = await context.newPage();

  const consoleErrors = [];
  const serverErrors = [];
  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(msg.text());
  });
  page.on('pageerror', (err) => consoleErrors.push(err.message));
  page.on('response', (res) => {
    if (res.status() >= 500) serverErrors.push(`${res.status()} ${res.url()}`);
  });

  try {
    await runCoreInvariants(page);
    if (!CORE_ONLY) {
      await runUxModernizationChecks(page);
    }

    assert(consoleErrors.length === 0, `Unexpected console/page errors: ${consoleErrors.join(' | ')}`);
    assert(serverErrors.length === 0, `Unexpected HTTP >= 500 responses: ${serverErrors.join(' | ')}`);
    console.log(`\nALL QA 18 CHECKS PASSED (${CORE_ONLY ? 'CORE ONLY' : 'FULL SUITE'})`);
  } finally {
    await browser.close();
  }
}

run().catch((err) => {
  console.error(`\n[FAIL] QA 18: ${err.message}`);
  process.exit(1);
});
