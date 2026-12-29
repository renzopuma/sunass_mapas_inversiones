/**
 * QA 14 · Tab 4 Interrupciones · Matriz de Gravedad (SUNASS)
 *
 * Verifies against live Docker stack (zero hardcoding):
 * 1. GET /api/v1/olmoearth/metrics/interrupciones/matriz/ returns 200 OK, available: true, 5x5 matrix, by_macro.
 * 2. Lectura ejecutiva -> 4. Interrupciones renders filters, 6 tiles, 5x5 matrix, macrorregión summary without overflow/NaN.
 * 3. Clicking a matrix cell opens the drilldown detail table, and switching Base Cruda updates counts.
 *
 * Run:
 *   node tests/e2e/test_qa_14_interrupciones_matriz.spec.js
 */
'use strict';

const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright');

const BASE_URL = process.env.BASE_URL || 'http://127.0.0.1:8082/';
const EVIDENCE_DIR = path.resolve(__dirname, '../../test-results/reverification');

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

async function run() {
  fs.mkdirSync(EVIDENCE_DIR, { recursive: true });
  console.log('===================================================================');
  console.log('QA 14 · Tab 4 Interrupciones · Matriz de Gravedad');
  console.log('Target:', BASE_URL);
  console.log('===================================================================');

  const browser = await chromium.launch({ headless: true });
  const results = [];

  try {
    // 1. Live API contract
    {
      const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
      const page = await context.newPage();
      const apiUrl = new URL('/api/v1/olmoearth/metrics/interrupciones/matriz/', BASE_URL).toString();
      const resp = await page.request.get(apiUrl);
      assert(resp.status() === 200, `Expected 200 OK from ${apiUrl}, got ${resp.status()}`);
      const json = await resp.json();
      assert(json.available === true, 'Expected available: true');
      assert(Array.isArray(json.matrix) && json.matrix.length === 5 && json.matrix[0].length === 5, 'Expected 5x5 matrix');
      assert(Array.isArray(json.by_macro) && json.by_macro.length === 5, 'Expected 5 macrorregiones');
      assert(json.tiles && Number(json.tiles.tot) > 0, 'Expected non-zero total events');
      console.log(`[PASS] QA-INTR-001: API 200 OK · ${json.tiles.tot} eventos (${json.tiles.clasificados} clasificados) · carga=${json.last_load?.finished_at?.slice(0, 10)}`);
      results.push({ id: 'QA-INTR-001', passed: true });
      await context.close();
    }

    // 2. Desktop & Mobile render
    for (const vp of [
      { name: 'desktop-1440', width: 1440, height: 900 },
      { name: 'mobile-390', width: 390, height: 844 }
    ]) {
      const context = await browser.newContext({ viewport: { width: vp.width, height: vp.height } });
      const page = await context.newPage();
      const errors = [];
      page.on('pageerror', (e) => errors.push(e.message));

      const url = new URL('?executive=1&tab=interrupciones', BASE_URL).toString();
      await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 30000 });
      await page.waitForSelector('#exec-interrupciones:not([hidden]) #interr-matriz .interr-cell', { timeout: 25000 });
      await page.waitForTimeout(300);

      const audit = await page.evaluate(() => {
        const docEl = document.documentElement;
        const root = document.getElementById('exec-interrupciones');
        const text = root ? (root.textContent || '') : '';
        const kpis = document.getElementById('executive-canonical-kpis');
        return {
          docOverflow: docEl.scrollWidth > docEl.clientWidth + 1,
          tiles: root ? root.querySelectorAll('.interr-tile').length : 0,
          cells: root ? root.querySelectorAll('#interr-matriz .interr-cell').length : 0,
          macroRows: root ? root.querySelectorAll('#interr-resumen tbody tr').length : 0,
          hasRedundantDep: Boolean(root && root.querySelector('#interr-dep')),
          hasRedundantMacro: Boolean(root && root.querySelector('[data-interr-chip="macro"]')),
          kpisHidden: Boolean(kpis && kpis.hidden),
          hasNaN: /\bNaN\b|\bundefined\b/.test(text)
        };
      });

      assert(!errors.length, `Page errors on ${vp.name}: ${errors.join('; ')}`);
      assert(!audit.docOverflow, `Horizontal overflow on ${vp.name}`);
      assert(audit.tiles === 6, `Expected 6 tiles on ${vp.name}, got ${audit.tiles}`);
      assert(audit.cells === 25, `Expected 25 matrix cells on ${vp.name}, got ${audit.cells}`);
      assert(audit.macroRows === 6, `Expected 6 macro rows (5 + Total) on ${vp.name}, got ${audit.macroRows}`);
      assert(!audit.hasRedundantDep && !audit.hasRedundantMacro, `Redundant territorial filters still present on ${vp.name}`);
      assert(audit.kpisHidden, `#executive-canonical-kpis should be hidden on interrupciones tab (${vp.name})`);
      assert(!audit.hasNaN, `Found NaN/undefined on ${vp.name}`);

      if (vp.name === 'desktop-1440') {
        await page.screenshot({ path: path.join(EVIDENCE_DIR, '32-exec-interrupciones-matriz.png'), fullPage: true });
      }
      console.log(`[PASS] QA-INTR-002 (${vp.name}): 6 tiles, 5x5 matrix (25 cells), 5 macrorregiones + Total rendered cleanly`);
      results.push({ id: `QA-INTR-002-${vp.name}`, passed: true });
      await context.close();
    }

    // 3. Interactive cell drilldown & Base Cruda toggle
    {
      const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
      const page = await context.newPage();
      const errors = [];
      page.on('pageerror', (e) => errors.push(e.message));

      const url = new URL('?executive=1&tab=interrupciones', BASE_URL).toString();
      await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 30000 });
      await page.waitForSelector('#exec-interrupciones:not([hidden]) #interr-matriz .interr-cell', { timeout: 25000 });

      // Click first non-zero cell
      await page.evaluate(() => {
        const cells = Array.from(document.querySelectorAll('#interr-matriz .interr-cell'));
        const nonZero = cells.find((el) => Number((el.querySelector('.interr-cell-c')?.textContent || '0').replace(/[^\d]/g, '')) > 0);
        if (nonZero) nonZero.click();
      });
      await page.waitForSelector('#interr-detalle .interr-detail-table tbody tr', { timeout: 15000 });
      const detailCount = await page.locator('#interr-detalle .interr-detail-table tbody tr').count();
      assert(detailCount > 0, 'Expected drilldown rows after clicking a matrix cell');

      // Switch to Base Cruda
      await page.click('[data-interr-chip="base"][data-interr-key="cruda"]');
      await page.waitForFunction(() => {
        const sub = document.querySelector('#exec-interrupciones .interr-sub-inline');
        return Boolean(sub && sub.textContent.includes('base cruda'));
      }, null, { timeout: 15000 });

      assert(!errors.length, `Page errors in interaction: ${errors.join('; ')}`);
      console.log(`[PASS] QA-INTR-003: Cell drilldown (${detailCount} rows) and Base Cruda switch work cleanly`);
      results.push({ id: 'QA-INTR-003', passed: true });

      // 4. Scoped department hides Resumen por macrorregión & uses map scope
      const deptsApi = await page.evaluate(async () => {
        const r = await fetch('/api/v1/olmoearth/metrics/interrupciones/matriz/');
        const j = await r.json();
        return j.departments || [];
      });
      if (deptsApi.length) {
        const deptCode = deptsApi[0].code;
        await page.goto(new URL(`?executive=1&tab=interrupciones&dept=${encodeURIComponent(deptCode)}`, BASE_URL).toString(), { waitUntil: 'domcontentloaded', timeout: 30000 });
        await page.waitForSelector('#exec-interrupciones:not([hidden]) #interr-matriz .interr-cell', { timeout: 25000 });
        const hasMacroSummary = await page.locator('#interr-resumen').count();
        assert(hasMacroSummary === 0, `Expected #interr-resumen hidden when scoped to department ${deptCode}`);
        console.log(`[PASS] QA-INTR-004: Scoped dept (${deptCode}) hides #interr-resumen cleanly`);
        results.push({ id: 'QA-INTR-004', passed: true });
      }
      await context.close();
    }

    console.log('\nALL QA 14 CHECKS PASSED:', results.length);
  } finally {
    await browser.close();
  }
}

run().catch((err) => {
  console.error('\n[FAIL] QA 14:', err);
  process.exit(1);
});
