const { chromium } = require('playwright');

const BASE_URL = process.env.BASE_URL || 'http://127.0.0.1:8082/';

function assert(cond, msg) {
  if (!cond) {
    throw new Error(`ASSERTION FAILED: ${msg}`);
  }
}

async function waitForExecutiveReady(page) {
  await page.waitForSelector('#executive-view:not([hidden])', { timeout: 15000 });
  await page.waitForTimeout(300);
}

function isRawSyntheticCodeOnly(text, rawId) {
  const clean = String(text || '').trim();
  if (!clean) return true;
  if (rawId && clean === String(rawId).trim()) return true;
  if (/^(?:Zona|Subzona)?\s*[A-ZÁÉÍÓÚÑ_]+_\d+(?:\.\d+)+$/i.test(clean)) return true;
  if (/^N2_[A-Z0-9_.-]+$/i.test(clean)) return true;
  return false;
}

async function run() {
  console.log('===================================================================');
  console.log('QA 21 · Lluvias Normal + N2 Drilldown Exclusivo en Vista Ejecutiva');
  console.log(`Target: ${BASE_URL}`);
  console.log('===================================================================');

  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();

  const consoleErrors = [];
  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(msg.text());
  });
  page.on('pageerror', (err) => consoleErrors.push(err.message));

  try {
    // 1. Panel de Lluvias Normal + Crítico
    await page.goto(`${BASE_URL}?executive=1&tab=lluvias&macro=SUR&dept=AREQUIPA`, {
      waitUntil: 'networkidle',
      timeout: 30000,
    });
    await waitForExecutiveReady(page);
    await page.waitForSelector('.exec-data-table tbody tr', { timeout: 15000 });
    await page.waitForSelector('.exec-rain-mix-card .exec-stacked-wrap', { timeout: 15000 });

    // Check total monitored count from "Todas (N)" pill
    const allFilterBtn = page.locator('[data-lluvias-state-filter="all"]');
    assert((await allFilterBtn.count()) === 1, 'Expected "Todas" state filter pill in Lluvias tab');
    const allFilterText = await allFilterBtn.innerText();
    const allMatch = allFilterText.match(/\((\d[\d,\s.]*)\)/);
    assert(allMatch, `Could not parse monitored count from "Todas" pill: "${allFilterText}"`);
    const totalMonitored = Number(allMatch[1].replace(/[^\d]/g, ''));
    assert(totalMonitored > 0, `Expected positive totalMonitored count, got ${totalMonitored}`);

    // Check stacked severity bar includes Normal / Sin alerta and sums to 100% of monitored nodes
    const legendItems = await page.locator('.exec-rain-mix-card .exec-stacked-legend-item').evaluateAll((els) =>
      els.map((el) => {
        const text = el.innerText.trim();
        const strongText = el.querySelector('strong')?.innerText || '';
        const count = Number(strongText.replace(/[^\d]/g, '')) || 0;
        return { text, count };
      })
    );
    assert(legendItems.length > 0, 'Expected stacked severity bar legend items');
    const hasNormalSegment = legendItems.some((item) => /normal|sin alerta/i.test(item.text));
    assert(
      hasNormalSegment,
      `Stacked severity bar must include a "Normal" / "Sin alerta" segment. Found: ${JSON.stringify(legendItems)}`
    );
    const legendSum = legendItems.reduce((acc, item) => acc + item.count, 0);
    assert(
      legendSum === totalMonitored,
      `Stacked severity bar total (${legendSum}) must equal 100% of monitored nodes (${totalMonitored})`
    );
    console.log(`[PASS] QA-21-01: Stacked severity bar includes Normal/Sin alerta and sums to ${legendSum}/${totalMonitored} (100%)`);

    // Check "Normal" filter pill exists and filters rows to normal only
    const normalFilterBtn = page.locator('[data-lluvias-state-filter="normal"]');
    assert(
      (await normalFilterBtn.count()) === 1,
      'Expected a "Normal" filter pill/button ([data-lluvias-state-filter="normal"]) in Lluvias tab'
    );
    await normalFilterBtn.click();
    await page.waitForTimeout(300);

    const normalBtnActive = await normalFilterBtn.evaluate((el) => el.classList.contains('is-active'));
    assert(normalBtnActive, 'Clicking "Normal" filter pill should mark it active');

    const filteredRows = await page.locator('.exec-data-table tbody tr').evaluateAll((rows) =>
      rows.map((r) => ({
        isAlert: r.classList.contains('exec-rain-row-alert'),
        isNormal: r.classList.contains('exec-rain-row-normal'),
        text: r.innerText.trim(),
      }))
    );
    assert(filteredRows.length > 0, 'Clicking "Normal" filter pill should display normal rows');
    assert(
      filteredRows.every((r) => r.isNormal && !r.isAlert),
      `All rows under "Normal" filter must be normal rows without alerts, got: ${JSON.stringify(filteredRows)}`
    );
    console.log(`[PASS] QA-21-02: "Normal" filter pill active and showing ${filteredRows.length} normal rows`);

    // 2. Drilldown N2 exclusivo en Vista Ejecutiva + Nombres Representativos N2
    // Switch to Panorama tab
    const panoramaTabBtn = page.locator('[data-exec-tab="panorama"], .exec-tab-btn:has-text("Panorama")').first();
    await panoramaTabBtn.click();
    await page.waitForTimeout(400);

    // Select N1 = AREQUIPA_1
    await page.waitForSelector('#exec-nav-bar:not([hidden])', { timeout: 5000 });
    await page.waitForSelector('#exec-sel-n1 option[value="AREQUIPA_1"]', { state: 'attached', timeout: 10000 });
    await page.selectOption('#exec-sel-n1', 'AREQUIPA_1');
    await page.waitForTimeout(500);

    // Select first N1.5
    await page.waitForSelector('#exec-sel-n15 option:not([value=""])', { state: 'attached', timeout: 10000 });
    const n15Options = await page.locator('#exec-sel-n15 option').evaluateAll((opts) =>
      opts.map((o) => ({ value: o.value, label: o.textContent.trim() })).filter((o) => o.value)
    );
    assert(n15Options.length > 0, 'Expected N1.5 options for AREQUIPA_1');
    const chosenN15 = n15Options[0].value;
    await page.selectOption('#exec-sel-n15', chosenN15);
    await page.waitForTimeout(600);

    // Verify #exec-sel-n2 is visible and populated with representative names
    const selN2 = page.locator('#exec-sel-n2');
    assert((await selN2.count()) === 1, 'Expected #exec-sel-n2 selector in Executive View');
    await page.waitForSelector('#exec-sel-n2:not([hidden])', { timeout: 10000 });
    await page.waitForSelector('#exec-sel-n2 option:not([value=""])', { state: 'attached', timeout: 10000 });

    const n2Options = await page.locator('#exec-sel-n2 option').evaluateAll((opts) =>
      opts.map((o) => ({ value: o.value, label: o.textContent.trim() })).filter((o) => o.value)
    );
    assert(n2Options.length > 0, `Expected N2 options in #exec-sel-n2 for ${chosenN15}`);
    const n2WithoutRepName = n2Options.filter((o) => isRawSyntheticCodeOnly(o.label, o.value));
    assert(
      n2WithoutRepName.length === 0,
      `N2 options in #exec-sel-n2 must display representative names, not only raw codes. Offending: ${JSON.stringify(n2WithoutRepName.slice(0, 5))}`
    );
    console.log(`[PASS] QA-21-03: #exec-sel-n2 populated with ${n2Options.length} N2 zones with representative names (e.g. "${n2Options[0].label}")`);

    // Check Panorama N2 table rows & pagination/filtering when N1.5 has many N2 children
    const panoramaRows = await page.locator('.exec-data-table tbody tr').evaluateAll((rows) =>
      rows.map((r) => r.innerText.trim())
    );
    assert(panoramaRows.length > 0, 'Panorama at N1.5 should render N2 child rows');

    // If there are pagination controls or search filter in Panorama, exercise them
    const searchInput = page.locator('#exec-panel input[type="search"], #exec-panel input[placeholder*="Buscar"]').first();
    if ((await searchInput.count()) > 0) {
      const sampleName = n2Options[0].label.split(/\s+/)[0];
      await searchInput.fill(sampleName);
      await page.waitForTimeout(250);
      const filteredPanoramaCount = await page.locator('.exec-data-table tbody tr').count();
      assert(filteredPanoramaCount > 0, `Panorama search filter for "${sampleName}" should match at least 1 N2 row`);
      await searchInput.fill('');
      await page.waitForTimeout(250);
    }

    const nextPageBtn = page.locator('#exec-panel button:has-text("Siguiente"), #exec-panel [data-page-next]').first();
    if ((await nextPageBtn.count()) > 0 && (await nextPageBtn.isEnabled())) {
      await nextPageBtn.click();
      await page.waitForTimeout(250);
      const page2Rows = await page.locator('.exec-data-table tbody tr').count();
      assert(page2Rows > 0, 'Panorama pagination next page should render N2 rows');
    }

    // Select an N2 zone via #exec-sel-n2 and verify #exec-breadcrumb shows representative name
    const chosenN2 = n2Options[0];
    await page.selectOption('#exec-sel-n2', chosenN2.value);
    await page.waitForTimeout(600);

    const breadcrumbN2 = await page.locator('#exec-breadcrumb').innerText();
    assert(
      !isRawSyntheticCodeOnly(breadcrumbN2.split('›').pop(), chosenN2.value),
      `#exec-breadcrumb at N2 must display representative name, got: "${breadcrumbN2}"`
    );
    console.log(`[PASS] QA-21-04: #exec-breadcrumb at N2 displays representative name: "${breadcrumbN2.replace(/\s+/g, ' ').trim()}"`);

    // Check Lluvias tab at N2 / N1.5 also shows representative names
    const lluviasTabBtn = page.locator('[data-exec-tab="lluvias"], .exec-tab-btn:has-text("Lluvias")').first();
    await lluviasTabBtn.click();
    await page.waitForTimeout(500);
    await page.waitForSelector('.exec-data-table tbody tr', { timeout: 15000 });
    const lluviasFirstCell = await page.locator('.exec-data-table tbody tr').first().locator('td').first().innerText();
    assert(
      !isRawSyntheticCodeOnly(lluviasFirstCell, chosenN2.value),
      `Lluvias table N2 row should display representative name, got: "${lluviasFirstCell}"`
    );
    console.log(`[PASS] QA-21-05: Lluvias N2 row displays representative name: "${lluviasFirstCell.trim()}"`);

    // 3. Return to Main Map view and assert NO N2 level button/selector exists
    await page.click('#btn-mode-map');
    await page.waitForSelector('#map-view:not([hidden])', { timeout: 10000 });
    await page.waitForTimeout(400);

    const mapN2Controls = await page.locator('#map-view .map-layer-pills [data-view], #map-view [data-view]').evaluateAll((els) =>
      els
        .map((el) => ({ view: el.getAttribute('data-view') || '', text: el.innerText.trim() }))
        .filter((item) => /n2/i.test(item.view) || /\bN2\b/i.test(item.text))
    );
    assert(
      mapN2Controls.length === 0,
      `Main Map view must NOT expose any N2 level button/selector, found: ${JSON.stringify(mapN2Controls)}`
    );
    console.log('[PASS] QA-21-06: Main Map view has NO N2 level button/selector (Executive-only verified)');

    assert(consoleErrors.length === 0, `Unexpected console/page errors: ${consoleErrors.join(' | ')}`);
    console.log('\nALL QA 21 CHECKS PASSED: 6');
  } finally {
    await browser.close();
  }
}

run().catch((err) => {
  console.error('\nQA 21 FAILED:', err);
  process.exit(1);
});
