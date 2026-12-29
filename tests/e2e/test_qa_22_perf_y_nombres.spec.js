/**
 * Suite QA 22 · Performance HTTP, Critical Rendering Path & Nombres Representativos (v4.1 T0.3)
 *
 * Contratos verificados:
 *  1. HTTP Caching & Headers:
 *     - GET / : Cache-Control sin `no-store`, con `ETag`, y `If-None-Match` -> `304`.
 *     - GET /static/js/olmoearth.js : Cache-Control incluye `public`, `max-age=31536000`, `immutable`.
 *     - GET /api/olmoearth/search-index/ : 200, < 500 KB, sin clave `geometry`, `nombre` no vacío (N1, N1.5 y N2 si aplica).
 *     - GET /api/olmoearth/layers/t2-n2/?n1_5=AREQUIPA_1.1 : 200, features con `properties.nombre` no vacío.
 *  2. Critical Rendering Path:
 *     - HTML / : `<script>` locales de aplicación tienen `defer`.
 *     - Carga inicial del Mapa Principal NO descarga `executive/tabs/*.js` (solo al abrir Vista Ejecutiva).
 *     - GET /api/olmoearth/nacional/PERU/kpis/?include_children=false : 200, < 1000ms (warm).
 *  3. Nombres representativos en UI:
 *     - `#exec-breadcrumb` muestra nombre representativo conservando código (ej. `AREQUIPA_1`) sin hardcode `Zona AREQUIPA_1`.
 *     - `#detail-panel` muestra nombre representativo legible (sin hardcode `Zona ...` / `Subzona ...`).
 *
 * Ejecución:
 *   BASE_URL=http://127.0.0.1:8082/ node tests/e2e/test_qa_22_perf_y_nombres.spec.js
 */
'use strict';

const { chromium } = require('playwright');

const BASE_URL = (process.env.BASE_URL || 'http://127.0.0.1:8082/').replace(/\/?$/, '/');

function assert(cond, msg) {
  if (!cond) {
    throw new Error(`ASSERTION FAILED: ${msg}`);
  }
}

function urlJoin(path) {
  return `${BASE_URL}${String(path || '').replace(/^\/+/, '')}`;
}

async function testHttpCachingAndIndex() {
  console.log('\n--- Section 1: HTTP Caching & Search Index ---');

  // 1.1 GET / -> no `no-store`, has ETag, If-None-Match -> 304
  const homeRes = await fetch(urlJoin('/'), { cache: 'no-store' });
  assert(homeRes.status === 200, `GET / expected 200, got ${homeRes.status}`);
  const homeCC = (homeRes.headers.get('cache-control') || '').toLowerCase();
  const homeEtag = homeRes.headers.get('etag');
  assert(!homeCC.includes('no-store'), `GET / Cache-Control must NOT contain 'no-store', got: "${homeCC}"`);
  assert(Boolean(homeEtag && homeEtag.trim()), `GET / must include ETag header, got: "${homeEtag}"`);

  const revalRes = await fetch(urlJoin('/'), {
    headers: { 'If-None-Match': homeEtag },
    cache: 'no-store',
  });
  assert(
    revalRes.status === 304,
    `GET / with If-None-Match=${homeEtag} expected 304, got ${revalRes.status}`
  );
  console.log(`[PASS] QA-22-01: GET / Cache-Control="${homeCC}", ETag=${homeEtag}, If-None-Match -> 304`);

  const staticRes = await fetch(urlJoin('/static/js/olmoearth.js'), { cache: 'no-store' });
  assert(staticRes.status === 200, `GET olmoearth.js expected 200, got ${staticRes.status}`);
  const staticCC = (staticRes.headers.get('cache-control') || '').toLowerCase();
  assert(
    staticCC.includes('public') && staticCC.includes('max-age=31536000') && staticCC.includes('immutable'),
    `GET olmoearth.js Cache-Control must include public, max-age=31536000, immutable; got: "${staticCC}"`
  );
  console.log(`[PASS] QA-22-02: Static JS Cache-Control="${staticCC}"`);

  // 1.3 GET /api/olmoearth/search-index/ -> 200, < 500 KB, no geometry, non-empty nombre
  const idxRes = await fetch(urlJoin('/api/olmoearth/search-index/'), { cache: 'no-store' });
  assert(idxRes.status === 200, `GET /api/olmoearth/search-index/ expected 200, got ${idxRes.status}`);
  const idxBuf = Buffer.from(await idxRes.arrayBuffer());
  const idxBytes = idxBuf.byteLength;
  assert(idxBytes > 0 && idxBytes < 500 * 1024, `search-index byte size ${idxBytes} must be < 512000 (500 KB)`);

  const idxJson = JSON.parse(idxBuf.toString('utf8'));
  const items = Array.isArray(idxJson)
    ? idxJson
    : (idxJson.items || idxJson.nodes || idxJson.results || []);
  assert(Array.isArray(items) && items.length > 0, 'search-index must return a non-empty array of nodes');

  const withGeometry = items.filter((it) => it && Object.prototype.hasOwnProperty.call(it, 'geometry'));
  assert(withGeometry.length === 0, `search-index items must NOT contain "geometry" key (found ${withGeometry.length})`);

  const missingNombre = items.filter((it) => !it || typeof it.nombre !== 'string' || !it.nombre.trim());
  assert(
    missingNombre.length === 0,
    `All search-index items must have non-empty "nombre" (missing in ${missingNombre.length}/${items.length}, sample: ${JSON.stringify(missingNombre[0])})`
  );
  console.log(`[PASS] QA-22-03: /api/olmoearth/search-index/ ${items.length} items, ${(idxBytes / 1024).toFixed(1)} KB, no geometry, all have nombre`);

  // 1.4 GET /api/olmoearth/layers/t2-n2/?n1_5=AREQUIPA_1.1 -> properties.nombre non-empty
  const n2Res = await fetch(urlJoin('/api/olmoearth/layers/t2-n2/?n1_5=AREQUIPA_1.1'), { cache: 'no-store' });
  assert(n2Res.status === 200, `GET t2-n2 expected 200, got ${n2Res.status}`);
  const n2Json = await n2Res.json();
  const n2Features = Array.isArray(n2Json.features) ? n2Json.features : [];
  assert(n2Features.length > 0, 't2-n2?n1_5=AREQUIPA_1.1 must return at least 1 feature');
  const n2MissingNombre = n2Features.filter(
    (f) => !f || !f.properties || typeof f.properties.nombre !== 'string' || !f.properties.nombre.trim()
  );
  assert(
    n2MissingNombre.length === 0,
    `All N2 features must have non-empty properties.nombre (missing in ${n2MissingNombre.length}/${n2Features.length})`
  );
  console.log(`[PASS] QA-22-04: t2-n2 features (${n2Features.length}) all have representative properties.nombre`);
}

async function testCriticalRenderingPathAndUi(browser) {
  console.log('\n--- Section 2: Critical Rendering Path & Warm KPI Latency ---');

  // 2.1 Warm KPI latency < 1000ms
  const kpiUrl = urlJoin('/api/olmoearth/nacional/PERU/kpis/?include_children=false');
  const warmPrime = await fetch(kpiUrl, { cache: 'no-store' });
  assert(warmPrime.status === 200, `Prime KPI request expected 200, got ${warmPrime.status}`);
  await warmPrime.arrayBuffer();

  const t0 = performance.now();
  const warmRes = await fetch(kpiUrl, { cache: 'no-store' });
  const elapsedMs = performance.now() - t0;
  assert(warmRes.status === 200, `Warm KPI request expected 200, got ${warmRes.status}`);
  await warmRes.json();
  assert(elapsedMs < 1000, `Warm nacional/PERU/kpis/?include_children=false took ${elapsedMs.toFixed(1)}ms (expected < 1000ms)`);
  console.log(`[PASS] QA-22-05: Warm PERU KPIs responded in ${elapsedMs.toFixed(1)}ms (< 1000ms)`);

  // 2.2 Inspect HTML <script> defer & lazy-load of executive/tabs/*.js
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();
  const consoleErrors = [];
  const requestedUrls = [];

  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(`console.error: ${msg.text()}`);
  });
  page.on('pageerror', (err) => consoleErrors.push(`pageerror: ${err.message}`));
  page.on('request', (req) => {
    requestedUrls.push(req.url());
  });

  await page.goto(BASE_URL, { waitUntil: 'networkidle', timeout: 30000 });
  await page.waitForSelector('#map', { timeout: 15000 });
  await page.waitForTimeout(300);

  const scriptAudit = await page.evaluate(() => {
    const scripts = Array.from(document.querySelectorAll('script[src]'));
    return scripts.map((s) => ({
      src: s.getAttribute('src') || '',
      defer: Boolean(s.defer || s.hasAttribute('defer')),
    }));
  });

  const localAppScripts = scriptAudit.filter((s) => s.src.includes('/static/js/'));
  assert(localAppScripts.length > 0, 'Expected local /static/js/ scripts in / HTML');
  const nonDeferred = localAppScripts.filter((s) => !s.defer);
  assert(
    nonDeferred.length === 0,
    `All local application <script> tags must have defer; non-deferred: ${JSON.stringify(nonDeferred)}`
  );

  const execTabsOnMapLoad = requestedUrls.filter((u) => /\/executive\/tabs\/.*\.js/i.test(u));
  assert(
    execTabsOnMapLoad.length === 0,
    `executive/tabs/*.js must NOT be requested on initial main-map load; got: ${JSON.stringify(execTabsOnMapLoad)}`
  );
  console.log(`[PASS] QA-22-06: ${localAppScripts.length} local scripts have defer; 0 executive/tabs/*.js loaded on map view`);

  // Enter Executive View and confirm executive/tabs/*.js ARE loaded on demand
  await page.click('#btn-executive');
  await page.waitForSelector('#executive-view:not([hidden])', { timeout: 15000 });
  await page.waitForTimeout(500);
  const execTabsAfterOpen = requestedUrls.filter((u) => /\/executive\/tabs\/.*\.js/i.test(u));
  assert(
    execTabsAfterOpen.length > 0,
    'executive/tabs/*.js should be dynamically loaded after entering Executive View'
  );
  console.log(`[PASS] QA-22-07: Executive View lazy-loaded ${execTabsAfterOpen.length} tab scripts on demand`);

  // 3. Representative Names in UI (#exec-breadcrumb & #detail-panel)
  console.log('\n--- Section 3: Representative Names in UI ---');

  await page.goto(`${BASE_URL}?executive=1&tab=panorama&macro=SUR&dept=AREQUIPA`, {
    waitUntil: 'networkidle',
    timeout: 30000,
  });
  await page.waitForSelector('#executive-view:not([hidden])', { timeout: 15000 });
  await page.waitForSelector('#exec-sel-n1:not([hidden]) option[value="AREQUIPA_1"]', {
    state: 'attached',
    timeout: 15000,
  });
  await page.selectOption('#exec-sel-n1', 'AREQUIPA_1');
  await page.waitForTimeout(600);

  const breadcrumbN1 = (await page.locator('#exec-breadcrumb').innerText()).trim();
  assert(
    breadcrumbN1.includes('AREQUIPA') && breadcrumbN1.includes('AREQUIPA_1'),
    `#exec-breadcrumb must preserve AREQUIPA_1 code for QA 17 compatibility, got: "${breadcrumbN1}"`
  );
  assert(
    !/\bZona\s+AREQUIPA_1\b/i.test(breadcrumbN1),
    `#exec-breadcrumb must replace generic "Zona AREQUIPA_1" with representative nombre, got: "${breadcrumbN1}"`
  );
  console.log(`[PASS] QA-22-08: #exec-breadcrumb N1 shows representative name + code: "${breadcrumbN1.replace(/\s+/g, ' ')}"`);

  // Select N1.5 and check breadcrumb + switch to Map View to inspect #detail-panel
  await page.waitForSelector('#exec-sel-n15:not([hidden]) option:not([value=""])', {
    state: 'attached',
    timeout: 10000,
  });
  const n15Values = await page.locator('#exec-sel-n15 option').evaluateAll((opts) =>
    opts.map((o) => o.value).filter(Boolean)
  );
  assert(n15Values.length > 0, '#exec-sel-n15 should have options for AREQUIPA_1');
  const chosenN15 = n15Values[0];
  await page.selectOption('#exec-sel-n15', chosenN15);
  await page.waitForTimeout(600);

  const breadcrumbN15 = (await page.locator('#exec-breadcrumb').innerText()).trim();
  assert(
    breadcrumbN15.includes(chosenN15) && !new RegExp(`\\bSubzona\\s+${chosenN15.replace('.', '\\.')}\\b`, 'i').test(breadcrumbN15),
    `#exec-breadcrumb N1.5 must show representative name + code (${chosenN15}), got: "${breadcrumbN15}"`
  );

  // Switch to Map View and verify #detail-panel shows representative name
  await page.click('#btn-mode-map');
  await page.waitForSelector('#map-view:not([hidden])', { timeout: 10000 });
  await page.waitForTimeout(600);

  const detailText = await page.evaluate(() => {
    const panel = document.getElementById('detail-panel');
    const title = document.getElementById('panel-title');
    return {
      title: title ? title.textContent.trim() : '',
      panelText: panel ? panel.innerText.trim() : '',
    };
  });
  assert(detailText.panelText.length > 0, '#detail-panel must have rendered content');
  assert(
    !/^Zona\s+AREQUIPA_1$/i.test(detailText.title) && !/^Subzona\s+/i.test(detailText.title),
    `#detail-panel title must use representative nombre instead of generic "Zona/Subzona ...", got: "${detailText.title}"`
  );
  console.log(`[PASS] QA-22-09: #detail-panel title shows representative name: "${detailText.title}"`);

  assert(consoleErrors.length === 0, `Console/page errors detected: ${JSON.stringify(consoleErrors)}`);
  await context.close();
}

async function run() {
  console.log('===================================================================');
  console.log('QA 22 · Performance HTTP, Critical Path & Nombres Representativos');
  console.log(`Target: ${BASE_URL}`);
  console.log('===================================================================');

  const browser = await chromium.launch({
    headless: true,
    args: ['--no-sandbox', '--disable-setuid-sandbox'],
  });

  try {
    await testHttpCachingAndIndex();
    await testCriticalRenderingPathAndUi(browser);
    console.log('\n[SUCCESS] QA 22 completed all assertions.');
  } finally {
    await browser.close();
  }
}

run().catch((err) => {
  console.error('\n[FAIL]', err && err.stack ? err.stack : err);
  process.exit(1);
});
