/**
 * QA 16 · Tab 4 Interrupciones · Dynamic Regional & Macro Consistency Reproduction
 *
 * Discovers all t2-region features dynamically from /api/olmoearth/layers/region/
 * (zero hardcoded department lists) and verifies:
 * 1. Every t2-region returns > 0 events in /api/v1/olmoearth/metrics/interrupciones/matriz/
 *    both with departamento=<region> alone AND with departamento=<region>&macro=<mapped_macro>.
 * 2. Opening Tab 4 Interrupciones in the Executive UI with macro + dept from t2-region
 *    renders > 0 events (reproduces APURIMAC/AYACUCHO/ICA/LIMA* 0-event bug).
 * 3. Selecting a single year chip (e.g. 2026) keeps all available years visible in AÑO DE INICIO.
 *
 * Run:
 *   node tests/e2e/test_qa_16_interrupciones_dept_bug.spec.js
 */
'use strict';

const { chromium } = require('playwright');

const BASE_URL = process.env.BASE_URL || 'http://127.0.0.1:8082/';

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

function mapGlobalMacro(macroName) {
  const m = String(macroName || '').trim().toLowerCase();
  if (!m) return '';
  if (m.includes('norte')) return 'Norte';
  if (m.includes('centro')) return 'Centro';
  if (m.includes('sur')) return 'Sur';
  if (m.includes('oriente') || m.includes('amazon')) return 'Oriente';
  if (m.includes('lima')) return 'Lima';
  return '';
}

async function run() {
  console.log('===================================================================');
  console.log('QA 16 · Tab 4 Interrupciones · Regional & Macro Consistency');
  console.log('Target:', BASE_URL);
  console.log('===================================================================');

  const browser = await chromium.launch({ headless: true });
  const failures = [];

  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const page = await context.newPage();

    // 1. Dynamically discover all regions from t2-region layer
    const regionUrl = new URL('/api/olmoearth/layers/region/', BASE_URL).toString();
    const regionResp = await page.request.get(regionUrl);
    assert(regionResp.status() === 200, `Expected 200 from ${regionUrl}, got ${regionResp.status()}`);
    const regionGeo = await regionResp.json();
    const features = Array.isArray(regionGeo.features) ? regionGeo.features : [];
    assert(features.length > 0, 'Expected non-empty t2-region features');

    const regions = features.map((f) => {
      const p = f.properties || {};
      return {
        dept: String(p.departamento || p.unidad_territorial || p.nombre || '').trim(),
        macroRaw: String(p.macro || p.nombre_macro || '').trim(),
      };
    }).filter((r) => r.dept);

    console.log(`Discovered ${regions.length} t2-region entries dynamically.`);

    // 2. Cross-check every region against /api/v1/olmoearth/metrics/interrupciones/matriz/
    for (const reg of regions) {
      const u1 = new URL('/api/v1/olmoearth/metrics/interrupciones/matriz/', BASE_URL);
      u1.searchParams.set('departamento', reg.dept);
      const r1 = await page.request.get(u1.toString());
      assert(r1.status() === 200, `Expected 200 for ${reg.dept}`);
      const d1 = await r1.json();
      const totDeptOnly = Number(d1.tiles && d1.tiles.tot || 0);

      const mappedMacro = mapGlobalMacro(reg.macroRaw);
      const u2 = new URL('/api/v1/olmoearth/metrics/interrupciones/matriz/', BASE_URL);
      u2.searchParams.set('departamento', reg.dept);
      if (mappedMacro) u2.searchParams.set('macro', mappedMacro);
      const r2 = await page.request.get(u2.toString());
      assert(r2.status() === 200, `Expected 200 for ${reg.dept} + macro=${mappedMacro}`);
      const d2 = await r2.json();
      const totDeptAndMacro = Number(d2.tiles && d2.tiles.tot || 0);

      if (totDeptOnly === 0) {
        failures.push(`[API dept_only=0] ${reg.dept} (macro=${reg.macroRaw}) returned 0 events`);
      } else if (totDeptAndMacro !== totDeptOnly) {
        failures.push(
          `[API dept+macro mismatch] ${reg.dept} (macro=${reg.macroRaw} -> ${mappedMacro}): dept_only=${totDeptOnly}, dept+macro=${totDeptAndMacro}`
        );
      }
    }

    // 3. UI check for first region with macro mismatch (or APURIMAC via canonical macro+dept)
    const apurimacReg = regions.find((r) => r.dept === 'APURIMAC');
    assert(apurimacReg, 'Expected APURIMAC in t2-region');
    const uiUrl = new URL(BASE_URL);
    uiUrl.searchParams.set('executive', '1');
    uiUrl.searchParams.set('tab', 'interrupciones');
    uiUrl.searchParams.set('macro', apurimacReg.macroRaw);
    uiUrl.searchParams.set('dept', apurimacReg.dept);

    await page.goto(uiUrl.toString(), { waitUntil: 'domcontentloaded', timeout: 30000 });
    await page.waitForSelector('#exec-interrupciones:not([hidden]) #interr-matriz .interr-cell', { timeout: 25000 });
    await page.waitForTimeout(300);

    const uiTotText = await page.locator('.interr-tile').last().locator('.interr-tile-n').innerText();
    const uiTot = Number(uiTotText.replace(/[^\d]/g, ''));
    if (uiTot === 0) {
      failures.push(`[UI 0 events] ${uiUrl.toString()} rendered 0 events in tiles`);
    }

    // 4. Year chip disappearance check: click 2026 and verify 2024 & 2025 chips remain
    const chip2026 = page.locator('[data-interr-chip="anio"][data-interr-key="2026"]');
    if (await chip2026.count()) {
      await chip2026.click();
      await page.waitForTimeout(500);
      const yearKeys = await page.locator('[data-interr-chip="anio"]').evaluateAll(
        (els) => els.map((el) => el.getAttribute('data-interr-key'))
      );
      if (!yearKeys.includes('2024') || !yearKeys.includes('2025')) {
        failures.push(`[UI year chips vanished] After clicking 2026, remaining year chips: ${JSON.stringify(yearKeys)}`);
      }
    }

    // 5. Dynamic N1 and N1.5 geospatial filtering check (zero hardcoding)
    const pageErrors = [];
    page.on('pageerror', (e) => pageErrors.push(e.message));

    const n1LayerUrl = new URL(`/api/olmoearth/layers/t2-n1/?departamento=${encodeURIComponent(apurimacReg.dept)}`, BASE_URL).toString();
    const n1LayerResp = await page.request.get(n1LayerUrl);
    assert(n1LayerResp.status() === 200, `Expected 200 from ${n1LayerUrl}, got ${n1LayerResp.status()}`);
    const n1LayerGeo = await n1LayerResp.json();
    const n1Features = (Array.isArray(n1LayerGeo.features) ? n1LayerGeo.features : []).filter((f) => {
      const p = f.properties || {};
      return !p.departamento || String(p.departamento).toUpperCase() === apurimacReg.dept;
    });
    assert(n1Features.length > 0, `Expected non-empty t2-n1 features for ${apurimacReg.dept}`);

    let chosenN1 = null;
    let chosenN1Tot = 0;
    for (const f of n1Features) {
      const p = f.properties || {};
      const nid = String(p.id_nodo || p.node_id || p.id || '').trim();
      if (!nid) continue;
      const u = new URL('/api/v1/olmoearth/metrics/interrupciones/matriz/', BASE_URL);
      u.searchParams.set('nivel', 'n1');
      u.searchParams.set('node_id', nid);
      const r = await page.request.get(u.toString());
      if (r.status() !== 200) continue;
      const d = await r.json();
      const tot = Number(d.tiles && d.tiles.tot || 0);
      if (tot > 0) {
        chosenN1 = nid;
        chosenN1Tot = tot;
        break;
      }
    }
    assert(chosenN1, `Could not find any N1 node with > 0 reconciled interruptions in ${apurimacReg.dept}`);

    const n15LayerUrl = new URL(`/api/olmoearth/layers/t2-n1_5/?n1=${encodeURIComponent(chosenN1)}`, BASE_URL).toString();
    const n15LayerResp = await page.request.get(n15LayerUrl);
    assert(n15LayerResp.status() === 200, `Expected 200 from ${n15LayerUrl}, got ${n15LayerResp.status()}`);
    const n15LayerGeo = await n15LayerResp.json();
    const n15Features = (Array.isArray(n15LayerGeo.features) ? n15LayerGeo.features : []).filter((f) => {
      const p = f.properties || {};
      const nid = String(p.id_nodo || p.node_id || p.id || '').trim();
      return p.padre === chosenN1 || p.n1_canonico === chosenN1 || nid.startsWith(chosenN1 + '.');
    });
    assert(n15Features.length > 0, `Expected non-empty t2-n1_5 features for ${chosenN1}`);

    let chosenN15 = null;
    let chosenN15Tot = 0;
    for (const f of n15Features) {
      const p = f.properties || {};
      const n15id = String(p.id_nodo || p.node_id || p.id || '').trim();
      if (!n15id) continue;
      const u = new URL('/api/v1/olmoearth/metrics/interrupciones/matriz/', BASE_URL);
      u.searchParams.set('nivel', 'n1_5');
      u.searchParams.set('node_id', n15id);
      const r = await page.request.get(u.toString());
      if (r.status() !== 200) continue;
      const d = await r.json();
      const tot = Number(d.tiles && d.tiles.tot || 0);
      if (tot > 0) {
        chosenN15 = n15id;
        chosenN15Tot = tot;
        break;
      }
    }
    assert(chosenN15, `Could not find any N1.5 node with > 0 reconciled interruptions in ${chosenN1}`);
    assert(chosenN15Tot <= chosenN1Tot, `Expected N1.5 (${chosenN15Tot}) <= parent N1 (${chosenN1Tot})`);

    // UI check for N1
    const n1UiUrl = new URL(BASE_URL);
    n1UiUrl.searchParams.set('executive', '1');
    n1UiUrl.searchParams.set('tab', 'interrupciones');
    n1UiUrl.searchParams.set('view', 't2-n1');
    n1UiUrl.searchParams.set('dept', apurimacReg.dept);
    n1UiUrl.searchParams.set('node', chosenN1);

    await page.goto(n1UiUrl.toString(), { waitUntil: 'domcontentloaded', timeout: 30000 });
    await page.waitForSelector('#exec-interrupciones:not([hidden]) #interr-matriz .interr-cell', { timeout: 25000 });
    await page.waitForTimeout(300);

    const n1Audit = await page.evaluate((expectedNode) => {
      const root = document.getElementById('exec-interrupciones');
      const text = root ? (root.textContent || '') : '';
      const sub = root ? (root.querySelector('.interr-sub-inline')?.textContent || '') : '';
      const totText = root ? (root.querySelector('.interr-tile:last-child .interr-tile-n')?.textContent || '0') : '0';
      return {
        tot: Number(totText.replace(/[^\d]/g, '')),
        sub,
        hasResumen: Boolean(root && root.querySelector('#interr-resumen')),
        hasNaN: /\bNaN\b|\bundefined\b/.test(text),
        hasNodeLabel: sub.includes(expectedNode)
      };
    }, chosenN1);

    if (n1Audit.tot === 0) failures.push(`[UI N1 0 events] ${chosenN1} rendered 0 events`);
    if (!n1Audit.hasNodeLabel) failures.push(`[UI N1 subtitle] Expected ${chosenN1} in subtitle, got "${n1Audit.sub}"`);
    if (n1Audit.hasResumen) failures.push(`[UI N1 resumen] Expected #interr-resumen hidden for ${chosenN1}`);
    if (n1Audit.hasNaN) failures.push(`[UI N1 NaN] Found NaN/undefined for ${chosenN1}`);

    // UI check for N1.5
    const n15UiUrl = new URL(BASE_URL);
    n15UiUrl.searchParams.set('executive', '1');
    n15UiUrl.searchParams.set('tab', 'interrupciones');
    n15UiUrl.searchParams.set('view', 't2-n1_5');
    n15UiUrl.searchParams.set('dept', apurimacReg.dept);
    n15UiUrl.searchParams.set('n1', chosenN1);
    n15UiUrl.searchParams.set('node', chosenN15);

    await page.goto(n15UiUrl.toString(), { waitUntil: 'domcontentloaded', timeout: 30000 });
    await page.waitForSelector('#exec-interrupciones:not([hidden]) #interr-matriz .interr-cell', { timeout: 25000 });
    await page.waitForTimeout(300);

    const n15Audit = await page.evaluate((expectedNode) => {
      const root = document.getElementById('exec-interrupciones');
      const text = root ? (root.textContent || '') : '';
      const sub = root ? (root.querySelector('.interr-sub-inline')?.textContent || '') : '';
      const totText = root ? (root.querySelector('.interr-tile:last-child .interr-tile-n')?.textContent || '0') : '0';
      return {
        tot: Number(totText.replace(/[^\d]/g, '')),
        sub,
        hasResumen: Boolean(root && root.querySelector('#interr-resumen')),
        hasNaN: /\bNaN\b|\bundefined\b/.test(text),
        hasNodeLabel: sub.includes(expectedNode)
      };
    }, chosenN15);

    if (n15Audit.tot === 0) failures.push(`[UI N1.5 0 events] ${chosenN15} rendered 0 events`);
    if (n15Audit.tot > n1Audit.tot) failures.push(`[UI N1.5 > N1] ${chosenN15}=${n15Audit.tot} > ${chosenN1}=${n1Audit.tot}`);
    if (!n15Audit.hasNodeLabel) failures.push(`[UI N1.5 subtitle] Expected ${chosenN15} in subtitle, got "${n15Audit.sub}"`);
    if (n15Audit.hasResumen) failures.push(`[UI N1.5 resumen] Expected #interr-resumen hidden for ${chosenN15}`);
    if (n15Audit.hasNaN) failures.push(`[UI N1.5 NaN] Found NaN/undefined for ${chosenN15}`);
    if (pageErrors.length) failures.push(`[UI pageerror] ${pageErrors.join('; ')}`);

    console.log(`[PASS] Dynamic N1 (${chosenN1}: ${n1Audit.tot}) & N1.5 (${chosenN15}: ${n15Audit.tot}) UI & API verified.`);

    await context.close();
  } finally {
    await browser.close();
  }

  if (failures.length) {
    console.error('\nFAILURES DETECTED:');
    for (const f of failures) console.error(' -', f);
    process.exit(1);
  }
  console.log('\n[PASS] All t2-region departments, macro combinations, UI, and year chips passed.');
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
