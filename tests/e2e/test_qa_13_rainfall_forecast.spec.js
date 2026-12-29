/**
 * QA 13 · Rainfall Forecast Splice v3.0 (Observed -> Forecast)
 *
 * Verifies against live Docker stack (zero hardcoding):
 * 1. GET /api/v1/olmoearth/metrics/rainfall/forecast/?level=t2-macro returns 200 OK, available: true, real items.
 * 2. Lectura ejecutiva -> 3. Lluvias renders the Observed -> Forecast splice block, continuous SVG,
 *    and forecast chips in the territorial table without NaN/undefined or horizontal overflow.
 * 3. Side panel (T2 node) renders the compact forecast strip (+1d / +3d / +7d / +15d) cleanly within panel bounds.
 *
 * Run:
 *   node tests/e2e/test_qa_13_rainfall_forecast.spec.js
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
  console.log('QA 13 · Rainfall Forecast Splice v3.0 (Observed -> Forecast)');
  console.log('Target:', BASE_URL);
  console.log('===================================================================');

  const browser = await chromium.launch({ headless: true });
  const results = [];

  try {
    // 1. Live API contract check
    {
      const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
      const page = await context.newPage();
      const apiUrl = new URL('/api/v1/olmoearth/metrics/rainfall/forecast/?level=t2-macro', BASE_URL).toString();
      const resp = await page.request.get(apiUrl);
      assert(resp.status() === 200, `Expected 200 OK from ${apiUrl}, got ${resp.status()}`);
      const json = await resp.json();
      assert(json.available === true, 'Expected available: true for t2-macro forecast');
      assert(Array.isArray(json.items) && json.items.length >= 1, 'Expected non-empty items array');
      assert(Boolean(json.observed_cutoff_date), 'Expected observed_cutoff_date');
      assert(Boolean(json.issue_date), 'Expected issue_date');
      const first = json.items[0];
      assert(first && first.horizons && first.horizons['1'] && first.horizons['15'], 'Expected horizons 1..15 on first item');
      console.log(`[PASS] QA-FCST-001: API /forecast/?level=t2-macro 200 OK · ${json.n_items} items · cutoff=${json.observed_cutoff_date} · issue=${json.issue_date} (${json.model_name})`);
      results.push({ id: 'QA-FCST-001', passed: true });
      await context.close();
    }

    // 2. Executive -> 3. Lluvias splice block, SVG & table columns across viewports
    for (const vp of [
      { name: 'desktop-1440', width: 1440, height: 900 },
      { name: 'desktop-1280', width: 1280, height: 800 },
      { name: 'mobile-390', width: 390, height: 844 }
    ]) {
      const context = await browser.newContext({ viewport: { width: vp.width, height: vp.height } });
      const page = await context.newPage();
      const errors = [];
      page.on('pageerror', (e) => errors.push(e.message));

      const url = new URL('?executive=1&tab=lluvias', BASE_URL).toString();
      await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 30000 });
      await page.waitForSelector('#exec-lluvias:not([hidden]) [data-exec-forecast-block]', { timeout: 25000 });
      await page.waitForSelector('#exec-lluvias:not([hidden]) #lluvias-table-container .canonical-table tbody tr', { timeout: 25000 });
      await page.waitForTimeout(300);

      const audit = await page.evaluate(() => {
        const docEl = document.documentElement;
        const docOverflow = docEl.scrollWidth > docEl.clientWidth + 1;
        const block = document.querySelector('#exec-lluvias [data-exec-forecast-block]');
        const svg = block ? block.querySelector('svg.exec-forecast-svg') : null;
        const svgRect = svg ? svg.getBoundingClientRect() : null;
        const blockText = block ? (block.textContent || '') : '';
        const table = document.querySelector('#lluvias-table-container .canonical-table');
        const tableText = table ? (table.textContent || '') : '';
        const fcstChips = table ? table.querySelectorAll('.exec-forecast-chip').length : 0;
        const obsBars = svg ? svg.querySelectorAll('.exec-fcst-bar-obs').length : 0;
        const fcstBars = svg ? svg.querySelectorAll('.exec-fcst-bar-fcst').length : 0;
        const normalBars = svg ? svg.querySelectorAll('.exec-fcst-bar-normal').length : 0;
        const hasNormalLegend = Boolean(block && block.querySelector('.exec-forecast-legend .is-normal'));
        return {
          docOverflow,
          hasBlock: Boolean(block),
          hasSvg: Boolean(svg),
          svgWidth: svgRect ? svgRect.width : 0,
          svgHeight: svgRect ? svgRect.height : 0,
          svgContained: svgRect ? svgRect.right <= docEl.clientWidth + 1 : false,
          hasCutoffLabel: blockText.includes('Corte observado'),
          hasNaN: /\bNaN\b|\bundefined\b/.test(blockText) || /\bNaN\b|\bundefined\b/.test(tableText),
          fcstChips,
          obsBars,
          fcstBars,
          normalBars,
          hasNormalLegend
        };
      });

      assert(!errors.length, `Page errors on ${vp.name}: ${errors.join('; ')}`);
      assert(!audit.docOverflow, `Horizontal overflow on ${vp.name}`);
      assert(audit.hasBlock && audit.hasSvg, `Missing forecast block or SVG on ${vp.name}`);
      assert(audit.svgWidth > 100 && audit.svgHeight > 50, `SVG collapsed on ${vp.name}`);
      assert(audit.svgContained, `SVG overflows viewport on ${vp.name}`);
      assert(audit.hasCutoffLabel, `Missing 'Corte observado' in splice block on ${vp.name}`);
      assert(audit.obsBars === 3 && audit.fcstBars === 4, `Expected 3 obs + 4 fcst bars, got ${audit.obsBars}+${audit.fcstBars}`);
      assert(audit.normalBars > 0 && audit.hasNormalLegend, `Expected faded historical normal anchor bars and legend on ${vp.name}`);
      assert(audit.fcstChips > 0, `Expected forecast chips in lluvias table on ${vp.name}`);
      assert(!audit.hasNaN, `Found NaN/undefined in forecast UI on ${vp.name}`);

      if (vp.name === 'desktop-1440') {
        await page.screenshot({ path: path.join(EVIDENCE_DIR, '29-exec-lluvias-forecast.png'), fullPage: false });
      }
      console.log(`[PASS] QA-FCST-002 (${vp.name}): Splice SVG (${audit.obsBars} obs + ${audit.fcstBars} fcst) & ${audit.fcstChips} table forecast chips rendered cleanly`);
      results.push({ id: `QA-FCST-002-${vp.name}`, passed: true });
      await context.close();
    }

    // 3. Side panel compact forecast strip on T2 node selection
    {
      const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
      const page = await context.newPage();
      const url = new URL('?executive=1&tab=lluvias', BASE_URL).toString();
      await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 30000 });
      await page.waitForSelector('#lluvias-table-container [data-lluvias-map-node]', { timeout: 25000 });
      await page.click('#lluvias-table-container [data-lluvias-map-node]');

      await page.waitForSelector('[data-t2-rainfall-forecast] [data-forecast-strip]', { timeout: 25000 });
      await page.waitForTimeout(300);

      const panelAudit = await page.evaluate(() => {
        const panel = document.getElementById('detail-panel');
        const strip = document.querySelector('[data-t2-rainfall-forecast] [data-forecast-strip]');
        const panelRect = panel ? panel.getBoundingClientRect() : null;
        const stripRect = strip ? strip.getBoundingClientRect() : null;
        const cells = strip ? strip.querySelectorAll('.forecast-strip-cell').length : 0;
        const text = strip ? (strip.textContent || '') : '';
        return {
          hasStrip: Boolean(strip),
          cells,
          hasNaN: /\bNaN\b|\bundefined\b/.test(text),
          hasCutArrow: text.includes('Obs') && text.includes('→') && text.includes('Pron'),
          containedInPanel: Boolean(panelRect && stripRect && stripRect.right <= panelRect.right + 1 && stripRect.left >= panelRect.left - 1)
        };
      });

      assert(panelAudit.hasStrip, 'Expected [data-forecast-strip] in side panel');
      assert(panelAudit.cells === 4, `Expected 4 forecast strip cells (+1/+3/+7/+15d), got ${panelAudit.cells}`);
      assert(panelAudit.hasCutArrow, 'Expected Obs -> Pron cut label in side panel strip');
      assert(!panelAudit.hasNaN, 'Found NaN/undefined in side panel forecast strip');
      assert(panelAudit.containedInPanel, 'Forecast strip overflows side panel bounds');

      await page.screenshot({ path: path.join(EVIDENCE_DIR, '30-panel-forecast-strip.png'), fullPage: false });
      console.log('[PASS] QA-FCST-003: Side panel compact forecast strip (+1d/+3d/+7d/+15d) contained within panel bounds');
      results.push({ id: 'QA-FCST-003', passed: true });
      await context.close();
    }

    // 4. Map rainfall overlay in forecast mode (+1..+15d)
    {
      const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
      const page = await context.newPage();
      const errors = [];
      page.on('pageerror', (e) => errors.push(e.message));

      const url = new URL('?view=t2-n1', BASE_URL).toString();
      await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 30000 });
      await page.waitForSelector('#rainfall-controls:not([hidden]) #chk-rainfall', { timeout: 25000 });
      await page.check('#chk-rainfall');
      await page.selectOption('#rainfall-mode', 'forecast');
      await page.waitForFunction(() => {
        const title = document.getElementById('legend-name');
        const alerts = document.getElementById('rainfall-alerts');
        return Boolean(title && title.textContent.includes('Pronóstico') && alerts && !alerts.hidden);
      }, null, { timeout: 20000 });
      await page.selectOption('#rainfall-forecast-horizon', '15');
      await page.waitForFunction(() => {
        const title = document.getElementById('legend-name');
        return Boolean(title && title.textContent.includes('+15 días'));
      }, null, { timeout: 10000 });

      const mapAudit = await page.evaluate(() => {
        const title = document.getElementById('legend-name')?.textContent || '';
        const note = document.getElementById('legend-note')?.textContent || '';
        const meta = document.getElementById('rainfall-forecast-meta')?.textContent || '';
        const alertsText = document.getElementById('rainfall-alerts')?.textContent || '';
        return {
          title,
          note,
          meta,
          hasForecastTitle: title.includes('Pronóstico') && title.includes('+15 días'),
          hasForecastAlerts: alertsText.includes('Alertas pronosticadas (+15d)'),
          hasNaN: /\bNaN\b|\bundefined\b/.test(title + note + meta + alertsText)
        };
      });

      assert(!errors.length, `Page errors in map forecast mode: ${errors.join('; ')}`);
      assert(mapAudit.hasForecastTitle, `Expected Pronóstico +15 días in legend title, got "${mapAudit.title}"`);
      assert(mapAudit.hasForecastAlerts, 'Expected Alertas pronosticadas (+15d) in #rainfall-alerts');
      assert(!mapAudit.hasNaN, 'Found NaN/undefined in map forecast overlay');

      await page.screenshot({ path: path.join(EVIDENCE_DIR, '31-map-forecast-overlay.png'), fullPage: false });
      console.log('[PASS] QA-FCST-004: Map rainfall overlay switches to Pronóstico (+1..+15d) cleanly');
      results.push({ id: 'QA-FCST-004', passed: true });
      await context.close();
    }

    console.log('\nALL QA 13 CHECKS PASSED:', results.length);
  } finally {
    await browser.close();
  }
}

run().catch((err) => {
  console.error('\n[FAIL] QA 13:', err);
  process.exit(1);
});
