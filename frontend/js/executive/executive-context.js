/**
 * Executive context adapter · canonical N1 → N1.5 hierarchy.
 * Version: 20261105-01
 * Missing data stays missing; the adapter never substitutes zeros.
 */
(function (window) {
  'use strict';

  const core = window.OlmoCore;
  const {
    escapeHtml,
    hasFiniteNum: isFiniteNum,
    fmtNumber,
    fmtMoney,
    fmtMoneyCompact,
    fmtPct,
    resolveScope
  } = core;
  let requestSequence = 0;
  const zoneNameCache = new Map();

  function extractZoneId(f) {
    const p = (f && f.properties) || {};
    return String(p.id_nodo || p.id || p.codigo || p.node_id || p.t2_id || (f && f.id) || '').trim();
  }

  function extractZoneName(f, id) {
    const p = (f && f.properties) || {};
    const raw = String(p.nombre || p.name || '').trim();
    if (raw && raw !== id && !/^(?:Zona|Subzona)\s+/i.test(raw)) return raw;
    return '';
  }

  function cacheZoneNames(features) {
    if (!Array.isArray(features)) return;
    features.forEach((f) => {
      const id = extractZoneId(f);
      if (!id) return;
      const nombre = extractZoneName(f, id);
      if (nombre) zoneNameCache.set(id, nombre);
    });
  }

  function zoneDisplayLabel(id, fallbackPrefix) {
    const cleanId = String(id || '').trim();
    if (!cleanId) return '';
    const nombre = zoneNameCache.get(cleanId);
    if (nombre && nombre !== cleanId) {
      return `${nombre} · ${cleanId}`;
    }
    return fallbackPrefix ? `${fallbackPrefix} ${cleanId}` : cleanId;
  }

  function stateSnapshot() {
    const state = window.appState || {};
    return {
      macro: String(state.macro || '').trim().toUpperCase(),
      department: String(state.department || '').trim(),
      view: String(state.view || 'macros'),
      t2Parent: String(state.t2Parent || '').trim(),
      t2ParentView: String(state.t2ParentView || '').trim(),
      t2NodeId: String(state.t2NodeId || state.selectedT2Node || '').trim()
    };
  }

  function scopeKey(snapshot) {
    return [snapshot.macro, snapshot.department, snapshot.view, snapshot.t2Parent, snapshot.t2ParentView, snapshot.t2NodeId].join('|');
  }

  function scopeLabel(snapshot) {
    if (snapshot.department) return core && core.departmentLabel ? core.departmentLabel(snapshot.department) : snapshot.department;
    if (snapshot.macro && core && core.MACRO_LABELS) return core.MACRO_LABELS[snapshot.macro] || snapshot.macro;
    return 'Perú';
  }

  function scopeParams(snapshot, view) {
    const params = new URLSearchParams({ representacion: 'mapa' });
    if (snapshot.macro) params.set('macro', snapshot.macro);
    if (snapshot.department) params.set('departamento', snapshot.department);
    if (view === 't2-n1_5' && snapshot.t2ParentView === 't2-n1' && snapshot.t2Parent) {
      params.set('n1', snapshot.t2Parent);
    }
    if (view === 't2-n2' && snapshot.t2Parent) {
      params.set(snapshot.t2ParentView === 't2-n1_5' ? 'n1_5' : 'n1', snapshot.t2Parent);
    }
    return params;
  }

  function apiFetch(url, options) {
    if (window.OlmoApi && typeof window.OlmoApi.apiFetch === 'function') return window.OlmoApi.apiFetch(url, options);
    if (typeof window.apiFetch === 'function') return window.apiFetch(url, options);
    return Promise.reject(new Error('El cliente de datos territoriales no está disponible.'));
  }

  function loadLayer(view, snapshot, cachePrefix) {
    return apiFetch(`/api/olmoearth/layers/${view}/?${scopeParams(snapshot, view).toString()}`, {
      key: `${cachePrefix || 'executive'}-${view}`,
      ttl: 300000
    });
  }

  const FORECAST_ALERT_RANK = {
    lluvia_extrema: 5,
    lluvia_intensa: 4,
    sequia_extrema: 3,
    sequia_severa: 2,
    sequia_moderada: 1
  };

  function forecastAlertInfo(fcstItem) {
    const horizons = (fcstItem && fcstItem.horizons) || {};
    let best = null;
    ['1', '3', '7', '15'].forEach((hKey) => {
      const h = horizons[hKey];
      if (!h) return;
      const cls = String(h.classification || '');
      const hasClassAlert = Object.prototype.hasOwnProperty.call(FORECAST_ALERT_RANK, cls);
      const ratioVal = isFiniteNum(h.ratio) ? Number(h.ratio) : null;
      const hasRatioAlert = ratioVal !== null && ratioVal >= 1.5;
      if (!hasClassAlert && !hasRatioAlert) return;
      const effectiveState = hasClassAlert ? cls : 'lluvia_intensa';
      const rank = FORECAST_ALERT_RANK[effectiveState] || 0;
      const mmVal = isFiniteNum(h.value_mm) ? Number(h.value_mm) : 0;
      const score = rank * 1000 + (ratioVal || 0) * 10 + mmVal * 0.01;
      if (!best || score > best.score) {
        best = {
          isAlert: true,
          peakState: effectiveState,
          peakHorizon: hKey,
          peakMm: isFiniteNum(h.value_mm) ? Number(h.value_mm) : null,
          peakRatio: ratioVal,
          score
        };
      }
    });
    if (!best) {
      return { isAlert: false, peakState: null, peakHorizon: null, peakMm: null, peakRatio: null };
    }
    return {
      isAlert: true,
      peakState: best.peakState,
      peakHorizon: best.peakHorizon,
      peakMm: best.peakMm,
      peakRatio: best.peakRatio
    };
  }

  function scopedRainfallSummary(monitorPayload, forecastPayload, allowedIds, isScoped) {
    if (!monitorPayload && !forecastPayload) return null;
    const nodos = monitorPayload && Array.isArray(monitorPayload.nodos) ? monitorPayload.nodos : [];
    const monitorMap = new Map();
    nodos.forEach((n) => {
      const id = String((n && n.node_id) || '').trim();
      if (id) monitorMap.set(id, n);
    });

    const forecastAvailable = Boolean(
      forecastPayload && forecastPayload.available !== false && Array.isArray(forecastPayload.items)
    );
    const fcstMap = new Map();
    if (forecastAvailable) {
      forecastPayload.items.forEach((it) => {
        const id = String((it && it.node_id) || '').trim();
        if (id) fcstMap.set(id, it);
      });
    }

    const useAllowed = Boolean(isScoped && allowedIds && allowedIds.size > 0);
    const universe = new Set();
    if (useAllowed) {
      allowedIds.forEach((id) => {
        if (monitorMap.has(id) || fcstMap.has(id)) universe.add(id);
      });
    } else {
      monitorMap.forEach((_, id) => universe.add(id));
      fcstMap.forEach((_, id) => universe.add(id));
    }

    let inAlert = 0;
    let popAlert = 0;
    universe.forEach((id) => {
      const monNode = monitorMap.get(id);
      const fcstItem = fcstMap.get(id);
      const isAlert = forecastAvailable
        ? forecastAlertInfo(fcstItem).isAlert
        : Number((monNode && monNode.severidad) || 0) > 0;
      if (!isAlert) return;
      inAlert += 1;
      const pop = monNode && isFiniteNum(monNode.poblacion)
        ? Number(monNode.poblacion)
        : (fcstItem && isFiniteNum(fcstItem.poblacion) ? Number(fcstItem.poblacion) : 0);
      popAlert += pop;
    });

    const resumenTotal = (!useAllowed && monitorPayload && monitorPayload.resumen && isFiniteNum(monitorPayload.resumen.nodos))
      ? Number(monitorPayload.resumen.nodos)
      : 0;
    const total = Math.max(universe.size, resumenTotal);
    if (!total) return null;

    return {
      date: (forecastPayload && forecastPayload.observed_cutoff_date) || (monitorPayload && monitorPayload.fecha) || '',
      total,
      nodesInAlert: inAlert,
      populationInAlert: popAlert,
      isForecast: forecastAvailable
    };
  }

  async function renderCanonicalKpis() {
    const container = document.getElementById('executive-canonical-kpis');
    if (container) container.hidden = true;
    return Promise.resolve();
  }

  function kpisContext(snapshot) {
    const snap = snapshot || stateSnapshot();
    const scope = resolveScope(snap);
    let label;
    if (scope.nivel === 'n2') label = zoneDisplayLabel(scope.id, 'N2');
    else if (scope.nivel === 'n1_5') label = zoneDisplayLabel(scope.id, 'N1.5');
    else if (scope.nivel === 'n1') label = zoneDisplayLabel(scope.id, 'N1');
    else label = scopeLabel(snap);
    return { nivel: scope.nivel, id: scope.id, label, snapshot: snap };
  }

  function buildQueryUrl(base, params) {
    if (!params || typeof params !== 'object') return base;
    const qs = new URLSearchParams();
    Object.keys(params).forEach((k) => {
      const v = params[k];
      if (v !== undefined && v !== null && String(v).trim() !== '') qs.set(k, String(v));
    });
    const str = qs.toString();
    return str ? `${base}?${str}` : base;
  }

  function kpisUrl(ctx, params) {
    const c = ctx || kpisContext();
    return buildQueryUrl(`/api/olmoearth/${encodeURIComponent(c.nivel)}/${encodeURIComponent(c.id)}/kpis/`, params);
  }

  function fetchKpis(opts) {
    const options = opts || {};
    const ctx = kpisContext();
    const params = {
      include_children: options.include_children === false ? 'false' : 'true',
      include_censo: options.include_censo ? 'true' : 'false'
    };
    if (options.limit != null) params.limit = options.limit;
    if (options.offset != null) params.offset = options.offset;
    const url = kpisUrl(ctx, params);
    return apiFetch(url, { key: 'exec-kpis', ttl: 120000 });
  }

  const CANONICAL_RAIN_CLASSES = (core && core.RAINFALL_CLASSES) || {};
  const RAIN_SEVERITY_META = Object.freeze(
    Object.fromEntries(
      Object.entries(CANONICAL_RAIN_CLASSES).map(([key, meta]) => [
        key,
        Object.freeze({
          label: meta.execLabel || meta.label,
          cls: meta.execCls || 'sev-normal',
          weight: meta.weight != null ? meta.weight : 0
        })
      ])
    )
  );

  function rainSeverityBadgeHtml(estado, available) {
    if (available === false) {
      return '<span class="lluvias-severity-badge sev-normal">Sin dato</span>';
    }
    const key = String(estado || 'sin_dato');
    const meta = RAIN_SEVERITY_META[key] || { label: key, cls: 'sev-normal' };
    return `<span class="lluvias-severity-badge ${meta.cls}">${escapeHtml(meta.label)}</span>`;
  }

  function sortHeaderHtml(label, key, isNum, activeKey, activeDir, attrName) {
    const active = activeKey === key;
    const ariaSort = active ? ` aria-sort="${activeDir === 'asc' ? 'ascending' : 'descending'}"` : '';
    const arrow = active ? (activeDir === 'asc' ? ' ▲' : ' ▼') : '';
    const dataAttr = attrName || 'data-exec-sort';
    return `<th scope="col"${isNum ? ' class="num"' : ''}${ariaSort}><button type="button" class="exec-sort-btn${active ? ' is-sorted' : ''}" ${dataAttr}="${escapeHtml(key)}">${escapeHtml(label)}<span class="exec-sort-icon" aria-hidden="true">${arrow}</span></button></th>`;
  }

  function computeDerivedMetrics(node) {
    const terr = (node && node.territorio) || {};
    const inv = (node && node.inversiones) || {};
    const ccpp = isFiniteNum(terr.ccpp_total) ? Number(terr.ccpp_total) : null;
    const pc = isFiniteNum(terr.pc_total) ? Number(terr.pc_total) : null;
    const urbano = isFiniteNum(terr.urbano_total) ? Number(terr.urbano_total) : null;
    const rural = isFiniteNum(terr.rural_total) ? Number(terr.rural_total) : null;

    const costo = isFiniteNum(inv.costo_actualizado_total) ? Number(inv.costo_actualizado_total) : null;
    const pim = isFiniteNum(inv.pim_total) ? Number(inv.pim_total) : null;
    const devengado = isFiniteNum(inv.devengado_total) ? Number(inv.devengado_total)
      : (isFiniteNum(inv.presupuesto_ejecutado_total) ? Number(inv.presupuesto_ejecutado_total) : null);
    const nProy = isFiniteNum(inv.total_proyectos) ? Number(inv.total_proyectos) : null;

    const avanceFinancieroPct = isFiniteNum(inv.avance_financiero_pct) ? Number(inv.avance_financiero_pct)
      : (pim !== null && pim > 0 && devengado !== null ? (devengado / pim) * 100 : null);
    const avanceCostoPct = isFiniteNum(inv.avance_costo_pct) ? Number(inv.avance_costo_pct)
      : (costo !== null && costo > 0 && devengado !== null ? (devengado / costo) * 100 : null);
    const brechaFinanciera = isFiniteNum(inv.brecha_financiera) ? Number(inv.brecha_financiera)
      : (costo !== null && devengado !== null ? Math.max(0, costo - devengado) : null);
    const pimPorCcpp = isFiniteNum(inv.pim_por_ccpp) ? Number(inv.pim_por_ccpp)
      : (ccpp !== null && ccpp > 0 && pim !== null ? pim / ccpp : null);
    const proyectosPor100Ccpp = isFiniteNum(inv.proyectos_por_100_ccpp) ? Number(inv.proyectos_por_100_ccpp)
      : (ccpp !== null && ccpp > 0 && nProy !== null ? (nProy / ccpp) * 100 : null);
    const ruralidadPct = isFiniteNum(terr.ruralidad_pct) ? Number(terr.ruralidad_pct)
      : (ccpp !== null && ccpp > 0 && rural !== null ? (rural / ccpp) * 100 : null);
    const pcPct = isFiniteNum(terr.pc_pct) ? Number(terr.pc_pct)
      : (ccpp !== null && ccpp > 0 && pc !== null ? (pc / ccpp) * 100 : null);
    const urbanoPct = isFiniteNum(terr.urbano_pct) ? Number(terr.urbano_pct)
      : (ccpp !== null && ccpp > 0 && urbano !== null ? (urbano / ccpp) * 100 : null);
    const pob = isFiniteNum(terr.poblacion_total) && Number(terr.poblacion_total) > 0 ? Number(terr.poblacion_total) : null;
    const costoPerCapita = pob !== null && costo !== null ? costo / pob : null;
    const brechaPerCapita = pob !== null && brechaFinanciera !== null ? brechaFinanciera / pob : null;
    const pimPerCapita = pob !== null && pim !== null ? pim / pob : null;
    const ratioDevengadoPim = pim !== null && pim > 0 && devengado !== null ? devengado / pim : null;

    return {
      avanceFinancieroPct,
      avanceCostoPct,
      brechaFinanciera,
      pimPorCcpp,
      proyectosPor100Ccpp,
      ruralidadPct,
      pcPct,
      urbanoPct,
      costoPerCapita,
      brechaPerCapita,
      pimPerCapita,
      ratioDevengadoPim
    };
  }

  function groupTipoMix(porTipo) {
    if (!porTipo || typeof porTipo !== 'object') return [];
    const buckets = { 'PI / PIP': 0, IOARR: 0, 'IRI / Programas': 0, Otros: 0 };
    Object.keys(porTipo).forEach((rawKey) => {
      const count = Number(porTipo[rawKey] || 0);
      if (!Number.isFinite(count) || count <= 0) return;
      const k = String(rawKey || '').toUpperCase();
      if (k.includes('IOARR')) buckets.IOARR += count;
      else if (k === 'PI' || k.includes('PIP') || k.includes('PROYECTO DE INVERSION') || k.includes('EMBLEMATICO') || k.includes('SANEAMIENTO')) buckets['PI / PIP'] += count;
      else if (k.includes('IRI') || k.includes('PROGRAMA')) buckets['IRI / Programas'] += count;
      else buckets.Otros += count;
    });
    const palette = {
      'PI / PIP': '#066EC8',
      IOARR: '#23D2FA',
      'IRI / Programas': '#46A500',
      Otros: '#C6CBCB'
    };
    return Object.keys(buckets)
      .filter((label) => buckets[label] > 0)
      .map((label) => ({ label, count: buckets[label], color: palette[label] }));
  }

  function stackedBarHtml(segments, ariaLabel) {
    const valid = Array.isArray(segments) ? segments.filter((s) => Number(s.count) > 0) : [];
    const total = valid.reduce((acc, s) => acc + Number(s.count), 0);
    if (!total) return '';
    const bar = valid.map((s) => {
      const pct = (Number(s.count) / total) * 100;
      return `<span class="exec-stacked-seg" style="width:${pct.toFixed(2)}%;background:${escapeHtml(s.color)}" title="${escapeHtml(s.label)}: ${fmtNumber(s.count)} (${fmtPct(pct, 1)})"></span>`;
    }).join('');
    const legend = valid.map((s) => {
      const pct = (Number(s.count) / total) * 100;
      return `<span class="exec-stacked-legend-item"><i style="background:${escapeHtml(s.color)}"></i>${escapeHtml(s.label)}: <strong>${fmtNumber(s.count)}</strong> (${fmtPct(pct, 1)})</span>`;
    }).join('');
    return `<div class="exec-stacked-wrap" aria-label="${escapeHtml(ariaLabel || 'Distribución')}">` +
      `<div class="exec-stacked-bar" aria-hidden="true">${bar}</div>` +
      `<div class="exec-stacked-legend">${legend}</div>` +
      `</div>`;
  }

  function navigateToScope(nivel, id, options) {
    const opts = options || {};
    const applyFn = window.applyState || (window.olmoEarthApp && window.olmoEarthApp.applyState);
    if (typeof applyFn !== 'function') return;
    const current = window.appState || {};
    const next = Object.assign({}, current, {
      executive: opts.executive !== undefined ? Boolean(opts.executive) : Boolean(current.executive),
      executiveTab: opts.executiveTab || current.executiveTab || 'panorama'
    });
    const normLevel = String(nivel || '').toLowerCase();
    if (normLevel === 'nacional' || normLevel === 'pais') {
      next.macro = '';
      next.department = '';
      next.view = 'macros';
      next.t2Parent = '';
      next.t2ParentView = '';
      next.t2NodeId = '';
      next.selectedT2Node = '';
    } else if (normLevel === 'macro' || normLevel === 'macros') {
      next.macro = String(id || '').toUpperCase();
      next.department = '';
      next.view = 'region';
      next.t2Parent = '';
      next.t2ParentView = '';
      next.t2NodeId = '';
      next.selectedT2Node = '';
    } else if (normLevel === 'region' || normLevel === 'departamento') {
      const dept = core && core.canonicalDepartment ? core.canonicalDepartment(id, opts.macro || current.macro) : String(id || '');
      next.department = dept;
      next.macro = opts.macro || (core && core.macroForDepartment ? core.macroForDepartment(dept) : (current.macro || ''));
      next.view = 't2-n1';
      next.t2Parent = '';
      next.t2ParentView = '';
      next.t2NodeId = '';
      next.selectedT2Node = '';
    } else if (normLevel === 'n1' || normLevel === 't2-n1') {
      const dept = opts.department ? (core && core.canonicalDepartment ? core.canonicalDepartment(opts.department, opts.macro || current.macro) : opts.department) : (current.department || '');
      next.department = dept;
      next.macro = opts.macro || (dept && core && core.macroForDepartment ? core.macroForDepartment(dept) : (current.macro || ''));
      next.view = 't2-n1';
      next.t2Parent = String(id || '');
      next.t2ParentView = 't2-n1';
      next.t2NodeId = String(id || '');
      next.selectedT2Node = String(id || '');
    } else if (normLevel === 'n1_5' || normLevel === 'n1.5' || normLevel === 't2-n1_5') {
      const nodeId = String(id || '');
      const parentId = opts.parentId || (nodeId.indexOf('.') > 0 ? nodeId.slice(0, nodeId.lastIndexOf('.')) : '');
      const dept = opts.department ? (core && core.canonicalDepartment ? core.canonicalDepartment(opts.department, opts.macro || current.macro) : opts.department) : (current.department || '');
      next.department = dept;
      next.macro = opts.macro || (dept && core && core.macroForDepartment ? core.macroForDepartment(dept) : (current.macro || ''));
      next.view = 't2-n1_5';
      next.t2Parent = parentId;
      next.t2ParentView = 't2-n1';
      next.t2NodeId = nodeId;
      next.selectedT2Node = nodeId;
    } else if (normLevel === 'n2' || normLevel === 't2-n2') {
      const nodeId = String(id || '');
      const parentId = opts.parentId || (nodeId.indexOf('.') > 0 ? nodeId.slice(0, nodeId.lastIndexOf('.')) : '');
      const dept = opts.department ? (core && core.canonicalDepartment ? core.canonicalDepartment(opts.department, opts.macro || current.macro) : opts.department) : (current.department || '');
      next.department = dept;
      next.macro = opts.macro || (dept && core && core.macroForDepartment ? core.macroForDepartment(dept) : (current.macro || ''));
      next.view = 't2-n2';
      next.t2Parent = parentId;
      next.t2ParentView = 't2-n1_5';
      next.t2NodeId = nodeId;
      next.selectedT2Node = nodeId;
    }
    applyFn(next);
  }

  function investmentContext() {
    const snap = stateSnapshot();
    const scope = resolveScope(snap);
    const isT2 = scope.nivel === 'n1' || scope.nivel === 'n1_5' || scope.nivel === 'n2';
    const label = isT2
      ? `${scope.t2View.toUpperCase()} ${scope.id}`
      : (scope.nivel === 'nacional' ? 'Perú' : scopeLabel(snap));
    return { nivel: scope.t2View, level: scope.t2View, id: scope.id, label, supported: true };
  }

  function investmentUrl(context, params) {
    if (!context || !context.supported) return null;
    return buildQueryUrl(`/api/olmoearth/${encodeURIComponent(context.nivel)}/${encodeURIComponent(context.id)}/inversiones/`, params);
  }

  async function fetchRainfallForecast(options) {
    const opts = options || {};
    const snapshot = opts.snapshot || stateSnapshot();
    const level = String(opts.level || 't2-n1');
    const params = {
      level,
      limit: opts.limit != null ? opts.limit : 2000
    };
    const nodeFilterId = snapshot && (snapshot.t2NodeId || snapshot.t2Parent);
    if (nodeFilterId) {
      if (snapshot.view === 't2-n2' && snapshot.t2NodeId) {
        if (level === 't2-n2') params.node_id = snapshot.t2NodeId;
        else if (level === 't2-n1_5' && snapshot.t2Parent) params.node_id = snapshot.t2Parent;
        else if (level === 't2-n1') {
          const n1Id = snapshot.t2Parent && snapshot.t2Parent.indexOf('.') > 0
            ? snapshot.t2Parent.slice(0, snapshot.t2Parent.lastIndexOf('.'))
            : (snapshot.t2NodeId.indexOf('.') > 0 ? snapshot.t2NodeId.slice(0, snapshot.t2NodeId.indexOf('.')) : '');
          if (n1Id) params.node_id = n1Id;
        }
      } else if (snapshot.view === 't2-n1_5' || (snapshot.view === 't2-n2' && snapshot.t2ParentView === 't2-n1_5')) {
        if (level === 't2-n1_5') params.node_id = nodeFilterId;
        else if (level === 't2-n2') params.parent_node_id = nodeFilterId;
        else if (nodeFilterId.indexOf('.') > 0) params.node_id = nodeFilterId.slice(0, nodeFilterId.lastIndexOf('.'));
      } else if (snapshot.view === 't2-n1' || (snapshot.view === 't2-n2' && snapshot.t2ParentView === 't2-n1')) {
        if (level === 't2-n1') params.node_id = nodeFilterId;
        else params.parent_node_id = nodeFilterId;
      }
    }
    if (opts.node_id) params.node_id = opts.node_id;
    if (opts.parent_node_id) params.parent_node_id = opts.parent_node_id;
    if (opts.ancestor_node_id) params.ancestor_node_id = opts.ancestor_node_id;
    if (opts.horizon != null) params.horizon = opts.horizon;
    const url = buildQueryUrl('/api/v1/olmoearth/metrics/rainfall/forecast/', params);
    const cachePrefix = opts.cachePrefix || 'exec-rain-fcst';
    const payload = await apiFetch(url, { key: `${cachePrefix}-${opts.level || 'all'}`, ttl: 300000 });
    if (window.OlmoExecutiveContext) {
      window.OlmoExecutiveContext.forecast = payload || null;
    }
    return payload;
  }

  let navSequence = 0;
  let navEventsBound = false;

  function resolveNavHierarchy(snapshot) {
    let activeN1Id = '';
    let activeN15Id = '';
    let activeN2Id = '';
    if (snapshot.view === 't2-n1' && snapshot.t2NodeId) {
      activeN1Id = snapshot.t2NodeId;
    } else if (snapshot.view === 't2-n1_5') {
      if (snapshot.t2ParentView === 't2-n1' && snapshot.t2Parent) {
        activeN1Id = snapshot.t2Parent;
      } else if (snapshot.t2NodeId && snapshot.t2NodeId.indexOf('.') > 0) {
        activeN1Id = snapshot.t2NodeId.slice(0, snapshot.t2NodeId.lastIndexOf('.'));
      }
      if (snapshot.t2NodeId) activeN15Id = snapshot.t2NodeId;
    } else if (snapshot.view === 't2-n2') {
      if (snapshot.t2NodeId) activeN2Id = snapshot.t2NodeId;
      if (snapshot.t2ParentView === 't2-n1_5' && snapshot.t2Parent) {
        activeN15Id = snapshot.t2Parent;
        if (snapshot.t2Parent.indexOf('.') > 0) {
          activeN1Id = snapshot.t2Parent.slice(0, snapshot.t2Parent.lastIndexOf('.'));
        }
      } else if (snapshot.t2ParentView === 't2-n1' && snapshot.t2Parent) {
        activeN1Id = snapshot.t2Parent;
        if (activeN2Id && activeN2Id.indexOf('.') > 0) {
          const maybeN15 = activeN2Id.slice(0, activeN2Id.lastIndexOf('.'));
          if (maybeN15.indexOf('.') > 0) activeN15Id = maybeN15;
        }
      } else if (activeN2Id && activeN2Id.indexOf('.') > 0) {
        activeN15Id = activeN2Id.slice(0, activeN2Id.lastIndexOf('.'));
        if (activeN15Id.indexOf('.') > 0) {
          activeN1Id = activeN15Id.slice(0, activeN15Id.lastIndexOf('.'));
        }
      }
    }
    return { activeN1Id, activeN15Id, activeN2Id };
  }

  function populateZoneSelect(selectEl, features, emptyLabel, selectedValue) {
    if (!selectEl) return;
    cacheZoneNames(features);
    const options = [`<option value="">${escapeHtml(emptyLabel)}</option>`];
    const items = (Array.isArray(features) ? features : []).map((f) => {
      const id = extractZoneId(f);
      const nombre = extractZoneName(f, id);
      return { id, label: nombre && nombre !== id ? `${nombre} · ${id}` : id };
    }).filter((item) => item.id);
    items.sort((a, b) => a.label.localeCompare(b.label, 'es', { numeric: true }));
    items.forEach((item) => {
      options.push(`<option value="${escapeHtml(item.id)}">${escapeHtml(item.label)}</option>`);
    });
    selectEl.innerHTML = options.join('');
    selectEl.value = selectedValue || '';
  }

  function renderNavBreadcrumb(snapshot, activeN1Id, activeN15Id, activeN2Id) {
    const breadcrumb = document.getElementById('exec-breadcrumb');
    if (!breadcrumb) return;
    const crumbs = [{ level: 'nacional', id: '', label: 'Perú' }];
    if (snapshot.macro) {
      crumbs.push({
        level: 'macro',
        id: snapshot.macro,
        label: (core && core.MACRO_LABELS && core.MACRO_LABELS[snapshot.macro]) || snapshot.macro
      });
    }
    if (snapshot.department) {
      crumbs.push({
        level: 'region',
        id: snapshot.department,
        label: (core && typeof core.departmentLabel === 'function') ? core.departmentLabel(snapshot.department) : snapshot.department
      });
    }
    if (activeN1Id) {
      crumbs.push({ level: 't2-n1', id: activeN1Id, label: zoneDisplayLabel(activeN1Id, 'Zona') });
    }
    if (activeN15Id) {
      crumbs.push({ level: 't2-n1_5', id: activeN15Id, label: zoneDisplayLabel(activeN15Id, 'Subzona') });
    }
    if (activeN2Id) {
      crumbs.push({ level: 't2-n2', id: activeN2Id, label: zoneDisplayLabel(activeN2Id, 'Subzona N2') });
    }
    breadcrumb.innerHTML = crumbs.map((crumb, idx) => {
      const isLast = idx === crumbs.length - 1;
      const sep = idx > 0 ? '<span class="exec-breadcrumb-sep" aria-hidden="true">›</span>' : '';
      if (isLast) {
        return `<li class="exec-breadcrumb-item">${sep}<span class="exec-breadcrumb-current" aria-current="page">${escapeHtml(crumb.label)}</span></li>`;
      }
      return `<li class="exec-breadcrumb-item">${sep}<button type="button" class="exec-breadcrumb-btn" data-exec-nav-level="${escapeHtml(crumb.level)}" data-exec-nav-id="${escapeHtml(crumb.id)}">${escapeHtml(crumb.label)}</button></li>`;
    }).join('');
  }

  function bindExecutiveNavEvents() {
    if (navEventsBound) return;
    const navBar = document.getElementById('exec-nav-bar');
    if (!navBar) return;
    navEventsBound = true;

    const btnBack = document.getElementById('exec-btn-back-level');
    if (btnBack) {
      btnBack.addEventListener('click', () => {
        const snapshot = stateSnapshot();
        const { activeN1Id, activeN15Id, activeN2Id } = resolveNavHierarchy(snapshot);
        if (activeN2Id && activeN15Id) {
          navigateToScope('t2-n1_5', activeN15Id, { executive: true, parentId: activeN1Id, department: snapshot.department, macro: snapshot.macro });
        } else if (activeN15Id && activeN1Id) {
          navigateToScope('t2-n1', activeN1Id, { executive: true, department: snapshot.department, macro: snapshot.macro });
        } else if (activeN1Id && snapshot.department) {
          navigateToScope('region', snapshot.department, { executive: true, macro: snapshot.macro });
        } else if (snapshot.department && snapshot.macro) {
          navigateToScope('macro', snapshot.macro, { executive: true });
        } else {
          navigateToScope('nacional', '', { executive: true });
        }
      });
    }

    const breadcrumb = document.getElementById('exec-breadcrumb');
    if (breadcrumb) {
      breadcrumb.addEventListener('click', (event) => {
        const btn = event.target.closest('[data-exec-nav-level]');
        if (!btn) return;
        const level = btn.dataset.execNavLevel || 'nacional';
        const id = btn.dataset.execNavId || '';
        const snapshot = stateSnapshot();
        navigateToScope(level, id, {
          executive: true,
          department: snapshot.department,
          macro: snapshot.macro
        });
      });
    }

    const selN1 = document.getElementById('exec-sel-n1');
    if (selN1) {
      selN1.addEventListener('change', () => {
        const snapshot = stateSnapshot();
        const val = selN1.value;
        if (!val) {
          if (snapshot.department) {
            navigateToScope('region', snapshot.department, { executive: true, macro: snapshot.macro });
          } else if (snapshot.macro) {
            navigateToScope('macro', snapshot.macro, { executive: true });
          } else {
            navigateToScope('nacional', '', { executive: true });
          }
          return;
        }
        navigateToScope('t2-n1', val, {
          executive: true,
          department: snapshot.department,
          macro: snapshot.macro
        });
      });
    }

    const selN15 = document.getElementById('exec-sel-n15');
    if (selN15) {
      selN15.addEventListener('change', () => {
        const snapshot = stateSnapshot();
        const { activeN1Id } = resolveNavHierarchy(snapshot);
        const val = selN15.value;
        if (!val) {
          if (activeN1Id) {
            navigateToScope('t2-n1', activeN1Id, { executive: true, department: snapshot.department, macro: snapshot.macro });
          } else if (snapshot.department) {
            navigateToScope('region', snapshot.department, { executive: true, macro: snapshot.macro });
          }
          return;
        }
        navigateToScope('t2-n1_5', val, {
          executive: true,
          parentId: activeN1Id,
          department: snapshot.department,
          macro: snapshot.macro
        });
      });
    }

    const selN2 = document.getElementById('exec-sel-n2');
    if (selN2) {
      selN2.addEventListener('change', () => {
        const snapshot = stateSnapshot();
        const { activeN1Id, activeN15Id } = resolveNavHierarchy(snapshot);
        const val = selN2.value;
        if (!val) {
          if (activeN15Id) {
            navigateToScope('t2-n1_5', activeN15Id, { executive: true, parentId: activeN1Id, department: snapshot.department, macro: snapshot.macro });
          } else if (activeN1Id) {
            navigateToScope('t2-n1', activeN1Id, { executive: true, department: snapshot.department, macro: snapshot.macro });
          } else if (snapshot.department) {
            navigateToScope('region', snapshot.department, { executive: true, macro: snapshot.macro });
          }
          return;
        }
        navigateToScope('t2-n2', val, {
          executive: true,
          parentId: activeN15Id,
          department: snapshot.department,
          macro: snapshot.macro
        });
      });
    }
  }

  function syncExecutiveNavBar() {
    bindExecutiveNavEvents();
    const snapshot = stateSnapshot();
    const { activeN1Id, activeN15Id, activeN2Id } = resolveNavHierarchy(snapshot);

    const btnBack = document.getElementById('exec-btn-back-level');
    if (btnBack) {
      const atRoot = !snapshot.macro && !snapshot.department && !activeN1Id && !activeN15Id && !activeN2Id && snapshot.view === 'macros';
      btnBack.hidden = atRoot;
    }

    renderNavBreadcrumb(snapshot, activeN1Id, activeN15Id, activeN2Id);

    const n1Wrap = document.getElementById('exec-n1-wrap');
    const n15Wrap = document.getElementById('exec-n15-wrap');
    const n2Wrap = document.getElementById('exec-n2-wrap');
    const selN1 = document.getElementById('exec-sel-n1');
    const selN15 = document.getElementById('exec-sel-n15');
    const selN2 = document.getElementById('exec-sel-n2');
    const seq = ++navSequence;

    if (!snapshot.department) {
      if (n1Wrap) n1Wrap.hidden = true;
      if (n15Wrap) n15Wrap.hidden = true;
      if (n2Wrap) n2Wrap.hidden = true;
      if (selN1) selN1.innerHTML = '<option value="">Todas las zonas N1</option>';
      if (selN15) selN15.innerHTML = '<option value="">Todas las subzonas N1.5</option>';
      if (selN2) selN2.innerHTML = '<option value="">Todas las subzonas N2</option>';
      return;
    }

    if (n1Wrap) n1Wrap.hidden = false;
    loadLayer('t2-n1', snapshot, 'exec-nav')
      .then((payload) => {
        if (seq !== navSequence) return;
        populateZoneSelect(selN1, payload && payload.features, 'Todas las zonas N1', activeN1Id);
        if (activeN1Id) renderNavBreadcrumb(snapshot, activeN1Id, activeN15Id, activeN2Id);
      })
      .catch(() => {
        if (seq !== navSequence) return;
        populateZoneSelect(selN1, [], 'Todas las zonas N1', activeN1Id);
      });

    if (!activeN1Id) {
      if (n15Wrap) n15Wrap.hidden = true;
      if (n2Wrap) n2Wrap.hidden = true;
      if (selN15) selN15.innerHTML = '<option value="">Todas las subzonas N1.5</option>';
      if (selN2) selN2.innerHTML = '<option value="">Todas las subzonas N2</option>';
      return;
    }

    if (n15Wrap) n15Wrap.hidden = false;
    const n15Snapshot = Object.assign({}, snapshot, { t2Parent: activeN1Id, t2ParentView: 't2-n1' });
    loadLayer('t2-n1_5', n15Snapshot, 'exec-nav')
      .then((payload) => {
        if (seq !== navSequence) return;
        populateZoneSelect(selN15, payload && payload.features, 'Todas las subzonas N1.5', activeN15Id);
        if (activeN15Id) renderNavBreadcrumb(snapshot, activeN1Id, activeN15Id, activeN2Id);
      })
      .catch(() => {
        if (seq !== navSequence) return;
        populateZoneSelect(selN15, [], 'Todas las subzonas N1.5', activeN15Id);
      });

    if (!activeN15Id) {
      if (n2Wrap) n2Wrap.hidden = true;
      if (selN2) selN2.innerHTML = '<option value="">Todas las subzonas N2</option>';
      return;
    }

    if (n2Wrap) n2Wrap.hidden = false;
    const n2Snapshot = Object.assign({}, snapshot, { t2Parent: activeN15Id, t2ParentView: 't2-n1_5' });
    loadLayer('t2-n2', n2Snapshot, 'exec-nav')
      .then((payload) => {
        if (seq !== navSequence) return;
        populateZoneSelect(selN2, payload && payload.features, 'Todas las subzonas N2', activeN2Id);
        if (activeN2Id) renderNavBreadcrumb(snapshot, activeN1Id, activeN15Id, activeN2Id);
      })
      .catch(() => {
        if (seq !== navSequence) return;
        populateZoneSelect(selN2, [], 'Todas las subzonas N2', activeN2Id);
      });
  }

  window.OlmoExecutiveContext = {
    stateSnapshot,
    scopeKey,
    scopeLabel,
    zoneDisplayLabel,
    cacheZoneNames,
    loadLayer,
    syncExecutiveNavBar,
    renderCanonicalKpis,
    kpisContext,
    kpisUrl,
    fetchKpis,
    forecast: null,
    fetchRainfallForecast,
    forecastAlertInfo,
    scopedRainfallSummary,
    isFiniteNum,
    fmtNumber,
    fmtMoney,
    fmtMoneyCompact,
    fmtPct,
    RAIN_SEVERITY_META,
    rainSeverityBadgeHtml,
    sortHeaderHtml,
    computeDerivedMetrics,
    groupTipoMix,
    stackedBarHtml,
    navigateToScope,
    investmentContext,
    investmentUrl,
    apiFetch,
    escapeHtml
  };
})(window);
