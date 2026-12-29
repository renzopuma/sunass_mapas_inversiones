/**
 * Suite QA 20 · Map Bounds & Legend Overlap for Piura & Tumbes (N1 y N1.5)
 *
 * Verifica:
 * 1. Viewports 1440x900 (desktop) y 390x844 (mobile).
 * 2. Navegación a NORTE -> PIURA (N1, N1.5) y NORTE -> TUMBES (N1, N1.5).
 * 3. El centro del mapa puede panearse libremente hacia el oeste sin quedar
 *    anclado en -81.33 por maxBounds.
 * 4. En desktop 1440x900, una .map-legend visible y expandida solapa <= 15%
 *    del bounding box proyectado de la región.
 *
 * Ejecución:
 *   BASE_URL=http://127.0.0.1:8082/ node tests/e2e/test_qa_20_map_bounds_piura_tumbes.spec.js
 */
'use strict';

const { chromium } = require('playwright');

const BASE_URL = process.env.BASE_URL || 'http://127.0.0.1:8082/';

function assert(cond, msg) {
  if (!cond) {
    throw new Error(`ASSERTION FAILED: ${msg}`);
  }
}

async function selectMacroAndDept(page, isMobile, macro, dept) {
  if (isMobile) {
    await page.click('#btn-open-drawer');
    await page.waitForSelector('#filter-drawer.is-open:not([hidden])', { timeout: 5000 });
    await page.selectOption('#drawer-sel-macro', macro);
    await page.waitForFunction(
      (d) => {
        const sel = document.getElementById('drawer-sel-dept');
        return sel && Array.from(sel.options).some((o) => o.value === d);
      },
      dept,
      { timeout: 10000 }
    );
    await page.selectOption('#drawer-sel-dept', dept);
    await page.click('#btn-close-drawer');
    await page.waitForSelector('#filter-drawer[hidden]', { state: 'attached', timeout: 5000 });
  } else {
    await page.selectOption('#sel-macro', macro);
    await page.waitForFunction(
      (d) => {
        const sel = document.getElementById('sel-dept');
        return sel && Array.from(sel.options).some((o) => o.value === d);
      },
      dept,
      { timeout: 10000 }
    );
    await page.selectOption('#sel-dept', dept);
  }
}

async function selectMapLevel(page, view) {
  const pill = page.locator(`.map-layer-pill[data-view="${view}"]`);
  await pill.waitFor({ state: 'visible', timeout: 10000 });
  await pill.click();
  await page.waitForFunction(
    (v) => {
      const active = document.querySelector(`.map-layer-pill[data-view="${v}"]`);
      const map = window.__olmoMap || window.leafletMap || (window.OlmoMapManager && window.OlmoMapManager.getMap());
      if (!active || !map) return false;
      const isSelected = active.classList.contains('is-active') || active.getAttribute('aria-selected') === 'true';
      let hasGeoJson = false;
      map.eachLayer((layer) => {
        if (window.L && layer instanceof window.L.GeoJSON && typeof layer.getBounds === 'function') {
          const b = layer.getBounds();
          if (b && b.isValid()) hasGeoJson = true;
        }
      });
      return isSelected && hasGeoJson;
    },
    view,
    { timeout: 20000 }
  );
  await page.waitForTimeout(500);
}

async function inspectBoundsAndOverlap(page, label, isDesktop) {
  const metrics = await page.evaluate(() => {
    const map = window.__olmoMap || window.leafletMap || (window.OlmoMapManager && window.OlmoMapManager.getMap());
    const mapEl = document.getElementById('map');
    if (!map || !mapEl) {
      return { error: 'Leaflet map or #map container not found' };
    }

    let unionBounds = null;
    map.eachLayer((layer) => {
      if (window.L && layer instanceof window.L.GeoJSON && typeof layer.getBounds === 'function') {
        const b = layer.getBounds();
        if (b && b.isValid()) {
          if (!unionBounds) {
            unionBounds = window.L.latLngBounds(b.getSouthWest(), b.getNorthEast());
          } else {
            unionBounds.extend(b);
          }
        }
      }
    });

    if (!unionBounds || !unionBounds.isValid()) {
      return { error: 'No valid GeoJSON layer bounds found on map' };
    }

    const mapRect = mapEl.getBoundingClientRect();
    const swPt = map.latLngToContainerPoint(unionBounds.getSouthWest());
    const nePt = map.latLngToContainerPoint(unionBounds.getNorthEast());

    const regionRect = {
      left: mapRect.left + Math.min(swPt.x, nePt.x),
      right: mapRect.left + Math.max(swPt.x, nePt.x),
      top: mapRect.top + Math.min(swPt.y, nePt.y),
      bottom: mapRect.top + Math.max(swPt.y, nePt.y),
    };
    const regionArea = Math.max(0, regionRect.right - regionRect.left) * Math.max(0, regionRect.bottom - regionRect.top);

    const legendEl = document.querySelector('.map-legend');
    let legendInfo = { visible: false, collapsed: false, overlapRatio: 0 };
    if (legendEl) {
      const style = window.getComputedStyle(legendEl);
      const lr = legendEl.getBoundingClientRect();
      const collapsed = legendEl.classList.contains('is-collapsed');
      const visible = style.display !== 'none' && style.visibility !== 'hidden' && lr.width > 0 && lr.height > 0;
      let overlapArea = 0;
      if (visible && !collapsed && regionArea > 0) {
        const ix1 = Math.max(regionRect.left, lr.left);
        const iy1 = Math.max(regionRect.top, lr.top);
        const ix2 = Math.min(regionRect.right, lr.right);
        const iy2 = Math.min(regionRect.bottom, lr.bottom);
        if (ix2 > ix1 && iy2 > iy1) {
          overlapArea = (ix2 - ix1) * (iy2 - iy1);
        }
      }
      legendInfo = {
        visible,
        collapsed,
        overlapRatio: regionArea > 0 ? overlapArea / regionArea : 0,
        legendRect: { left: lr.left, right: lr.right, top: lr.top, bottom: lr.bottom },
      };
    }

    const mapBounds = map.getBounds();
    const centerBefore = map.getCenter();
    const regionCenter = unionBounds.getCenter();
    const maxBoundsWest = map.options.maxBounds && typeof map.options.maxBounds.getWest === 'function'
      ? map.options.maxBounds.getWest()
      : null;

    // Test panning west beyond -81.33 to verify the viewport is NOT pinned by tight maxBounds
    const targetWestLng = Math.min(centerBefore.lng - 1.5, -82.0);
    map.setView([centerBefore.lat, targetWestLng], map.getZoom(), { animate: false });
    const centerAfterSetView = map.getCenter();

    // Restore original center and test panBy west
    map.setView([centerBefore.lat, centerBefore.lng], map.getZoom(), { animate: false });
    map.panBy([-160, 0], { animate: false });
    const centerAfterPanBy = map.getCenter();

    return {
      centerBefore: { lat: centerBefore.lat, lng: centerBefore.lng },
      centerAfterSetView: { lat: centerAfterSetView.lat, lng: centerAfterSetView.lng },
      centerAfterPanBy: { lat: centerAfterPanBy.lat, lng: centerAfterPanBy.lng },
      regionCenter: { lat: regionCenter.lat, lng: regionCenter.lng },
      regionContainedInMapBounds: mapBounds.contains(regionCenter),
      maxBoundsWest,
      regionArea,
      legendInfo,
    };
  });

  assert(!metrics.error, `[${label}] ${metrics.error}`);
  assert(
    metrics.regionContainedInMapBounds,
    `[${label}] Region center ${JSON.stringify(metrics.regionCenter)} is not inside visible map.getBounds()`
  );
  assert(
    metrics.maxBoundsWest !== null && metrics.maxBoundsWest < -82.5,
    `[${label}] maxBounds west (${metrics.maxBoundsWest}) is still pinned near -81.33; expected < -82.5`
  );
  assert(
    metrics.centerAfterSetView.lng < -81.5,
    `[${label}] Map viewport pinned at lng=${metrics.centerAfterSetView.lng.toFixed(3)} (cannot pan west of -81.5)`
  );
  assert(
    metrics.centerAfterPanBy.lng < metrics.centerBefore.lng - 0.05,
    `[${label}] panBy([-160, 0]) did not move center west (${metrics.centerBefore.lng.toFixed(3)} -> ${metrics.centerAfterPanBy.lng.toFixed(3)})`
  );

  if (isDesktop && metrics.legendInfo.visible && !metrics.legendInfo.collapsed) {
    const pct = (metrics.legendInfo.overlapRatio * 100).toFixed(1);
    assert(
      metrics.legendInfo.overlapRatio <= 0.15,
      `[${label}] Expanded .map-legend overlaps ${pct}% of region bounding box (expected <= 15%)`
    );
  }

  return metrics;
}

async function run() {
  console.log('===================================================================');
  console.log('QA 20 · Map Bounds & Legend Overlap (Piura & Tumbes · N1 & N1.5)');
  console.log(`Target: ${BASE_URL}`);
  console.log('===================================================================');

  const browser = await chromium.launch({
    headless: true,
    args: ['--no-sandbox', '--disable-setuid-sandbox'],
  });

  const consoleErrors = [];
  const viewports = [
    { name: 'desktop-1440x900', width: 1440, height: 900, hasTouch: false, isMobile: false },
    { name: 'mobile-390x844', width: 390, height: 844, hasTouch: true, isMobile: true },
  ];
  const targets = [
    { macro: 'NORTE', dept: 'PIURA', views: ['t2-n1', 't2-n1_5'] },
    { macro: 'NORTE', dept: 'TUMBES', views: ['t2-n1', 't2-n1_5'] },
  ];

  try {
    for (const vp of viewports) {
      const context = await browser.newContext({
        viewport: { width: vp.width, height: vp.height },
        hasTouch: vp.hasTouch,
        isMobile: vp.isMobile,
      });
      const page = await context.newPage();
      page.on('console', (msg) => {
        if (msg.type() === 'error') consoleErrors.push(`[${vp.name}] console.error: ${msg.text()}`);
      });
      page.on('pageerror', (err) => consoleErrors.push(`[${vp.name}] pageerror: ${err.message}`));

      await page.goto(BASE_URL, { waitUntil: 'networkidle', timeout: 30000 });
      await page.waitForSelector('#map', { timeout: 15000 });
      await page.waitForTimeout(400);

      for (const target of targets) {
        await selectMacroAndDept(page, vp.isMobile, target.macro, target.dept);
        for (const view of target.views) {
          const label = `${vp.name} ${target.dept} ${view}`;
          await selectMapLevel(page, view);
          const m = await inspectBoundsAndOverlap(page, label, !vp.isMobile);
          const overlapPct = (m.legendInfo.overlapRatio * 100).toFixed(1);
          console.log(
            `[PASS] ${label}: maxBoundsWest=${m.maxBoundsWest}, setViewLng=${m.centerAfterSetView.lng.toFixed(2)}, legendOverlap=${overlapPct}%`
          );
        }
      }

      await context.close();
    }

    assert(consoleErrors.length === 0, `Console/page errors detected:\n${consoleErrors.join('\n')}`);
    console.log('===================================================================');
    console.log('QA 20 COMPLETADO EXITOSAMENTE');
    console.log('===================================================================');
  } finally {
    await browser.close();
  }
}

run().catch((err) => {
  console.error('\n[FAIL]', err.message || err);
  process.exit(1);
});
