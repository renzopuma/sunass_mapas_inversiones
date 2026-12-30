/**
 * OlmoEarth Territorial Visualizer · Main Application Orchestrator
 * Decisiones D1 a D5 · Modular Architecture (core/, map/layers/, executive/tabs/)
 * Version: 20261105-06
 */
(function (window) {
  'use strict';

  const core = window.OlmoCore;
  const {
    API_VERSION, fmt, escapeHtml, hasFiniteNum, fmtNumber, fmtMoney, fmtPct,
    canonicalDepartment, canonicalMacro,
    macroForDepartment, departmentLabel, MACRO_REGIONS, MACRO_LABELS,
    MACRO_COLORS, VIEW_LABELS, normalizeText, splitNodeId
  } = core;
  const hasValidNumber = hasFiniteNum;

  let metadata = null, activeData = null, activeFeatures = [];
  let selectedLayer = null, selectedOriginalStyle = null, currentSelectedFeature = null;
  let searchDebounceTimer = null, map = null;
  let lastDialogTrigger = null, executiveBundle = null, stateRequestId = 0;

  const $ = (id) => document.getElementById(id);

  function setStatus(message) {
    const el = $('global-status');
    if (!el) return;
    el.textContent = message || '';
    el.classList.toggle('is-visible', Boolean(message));
  }

  function showBusy(busy) {
    const loading = $('map-loading');
    const mapEl = $('map');
    if (loading) loading.hidden = !busy;
    if (mapEl) mapEl.setAttribute('aria-busy', busy ? 'true' : 'false');
  }

  const { apiFetch, apiErrorMessage } = window.OlmoApi;

  function safeFitBounds(bounds, opts) {
    if (window.OlmoMapManager) {
      window.OlmoMapManager.safeFitBounds(bounds, opts);
    }
  }

  function isRainfallView(view) {
    return view === 't2-n1' || view === 't2-n1_5' || view === 't2-n2';
  }

  function rainfallState() {
    return window.OlmoRainfall && typeof window.OlmoRainfall.getState === 'function'
      ? window.OlmoRainfall.getState()
      : { enabled: false, date: 'latest', metric: 'classification', windowDays: 7 };
  }

  function rainfallPanelContext(props, view) {
    const rainfall = window.OlmoRainfall;
    const state = rainfallState();
    const row = rainfall && typeof rainfall.getRow === 'function'
      ? rainfall.getRow(props && (props.id_nodo || props.node_id)) : null;
    const metric = rainfall && typeof rainfall.metricValue === 'function'
      ? rainfall.metricValue(row, state.metric) : null;
    return {
      enabled: isRainfallView(view) && Boolean(state.enabled),
      level: view,
      windowDays: state.windowDays,
      node: rainfall && typeof rainfall.getNode === 'function'
        ? rainfall.getNode(props && (props.id_nodo || props.node_id)) : null,
      date: state.date,
      product: row && row.product ? row.product : 'sin producto publicado',
      metricValue: metric,
      metricLabel: rainfall && typeof rainfall.metricLabel === 'function'
        ? rainfall.metricLabel(state.metric) : 'Índice seleccionado',
      row
    };
  }

  function refreshRainfallPresentation() {
    const view = window.appState.view;
    const state = rainfallState();
    if (window.OlmoMapManager && isRainfallView(view)) {
      window.OlmoMapManager.updateActiveT2Styles(view, { rainfall: state });
    }
    if (activeData && isRainfallView(view)) renderLayerMeta(view, activeData);
    if (currentSelectedFeature && isRainfallView(view)) {
      if (selectedLayer && selectedLayer._baseStyle) selectedOriginalStyle = { ...selectedLayer._baseStyle };
      renderDetail(currentSelectedFeature);
    }
    renderRainfallAlerts(view);
  }

  // Lista de nodos en alerta (lluvia intensa o sequía) del nivel visible, por gravedad y población expuesta.
  function renderRainfallAlerts(view) {
    const box = $('rainfall-alerts');
    const rain = window.OlmoRainfall;
    if (!box || !rain) return;
    const state = rainfallState();
    const isForecast = state.mode === 'forecast';
    const hasData = isForecast ? Boolean(rain.state.forecastPayload) : Boolean(rain.state.payload);
    if (!isRainfallView(view) || !state.enabled || !hasData) { box.hidden = true; box.innerHTML = ''; return; }
    const fmtInt = (n) => fmt.format(Math.round(Number(n) || 0));
    if (isForecast) {
      const fSummary = rain.forecastAlertsSummary();
      const top = fSummary.top.slice(0, 8);
      const fp = rain.state.forecastPayload || {};
      const modelLabel = [fp.model_name, fp.issue_date, fp.issue_cycle].filter(Boolean).join(' ');
      box.hidden = false;
      box.innerHTML = `<h4>Alertas pronosticadas (+${rain.state.forecastHorizon}d) · ${escapeHtml(rain.levelLabel(view))}</h4>
        <p class="rainfall-alert-total">${fmtInt(fSummary.nodesInAlert)} de ${fmtInt(fSummary.total)} nodos con lluvia intensa/extrema o sequía pronosticada${modelLabel ? ` · ${escapeHtml(modelLabel)}` : ''}.</p>` +
        (top.length
          ? `<ol>${top.map((row) => {
            const info = rain.classInfo(row.classification);
            const mmTxt = row.value_mm !== null && row.value_mm !== undefined ? `${fmtNumber(row.value_mm, 1)} mm` : 'sin mm';
            const ratioTxt = row.ratio !== null && row.ratio !== undefined ? ` · ${fmtNumber(row.ratio, 1)}x` : '';
            return `<li><button type="button" class="rainfall-alert-item" data-rainfall-node="${escapeHtml(row.node_id)}">
              <span class="rainfall-dot" style="background:${escapeHtml(info.color)}"></span>
              <strong>${escapeHtml(row.node_id)}</strong> · ${escapeHtml(info.label)} · ${escapeHtml(mmTxt + ratioTxt)}</button></li>`;
          }).join('')}</ol>`
          : '<p class="rainfall-alert-none">Ningún nodo del nivel visible presenta alerta en este horizonte.</p>');
      bindRainfallAlertNodes(box);
      return;
    }
    const summary = rain.alertsSummary(rain.state.payload);
    const alerts = summary.top
      .filter((node) => rain.classInfo(node.estado).severity > 0)
      .slice(0, 8);
    box.hidden = false;
    box.innerHTML = `<h4>Nodos en alerta · ${escapeHtml(rain.levelLabel(view))}</h4>
      <p class="rainfall-alert-total">${fmtInt(summary.nodesInAlert)} de ${fmtInt(summary.total)} nodos con lluvia intensa o sequía · población expuesta ${fmtInt(summary.populationInAlert)} hab. (censo)</p>` +
      (alerts.length
        ? `<ol>${alerts.map((node) => `<li><button type="button" class="rainfall-alert-item" data-rainfall-node="${escapeHtml(node.node_id)}">
            <span class="rainfall-dot" style="background:${escapeHtml(rain.classInfo(node.estado).color)}"></span>
            <strong>${escapeHtml(node.node_id)}</strong> · ${escapeHtml(rain.classInfo(node.estado).label)}
            · ${node.poblacion === null || node.poblacion === undefined ? 'pob. sin dato' : `${fmtInt(node.poblacion)} hab.`}</button></li>`).join('')}</ol>`
        : '<p class="rainfall-alert-none">Ningún nodo del nivel visible está en alerta para esta fecha.</p>') +
      '<details class="rainfall-regional"><summary>Resumen por macro y región</summary><div data-rainfall-regional>Consultando…</div></details>';
    const regional = box.querySelector('.rainfall-regional');
    if (regional) {
      regional.addEventListener('toggle', async () => {
        const target = regional.querySelector('[data-rainfall-regional]');
        if (!regional.open || !target || target._loaded) return;
        try {
          const [macro, region] = await Promise.all(['t2-macro', 't2-region'].map((level) =>
            apiFetch(rain.monitorUrl(level, { limite: 100 }), { key: `t2-rain-${level}-${rain.state.date}`, ttl: 300000 })));
          const line = (node) => {
            const w = (key) => (node.windows && node.windows[key]) || {};
            const pct = (key) => (w(key).anomaly_pct === null || w(key).anomaly_pct === undefined ? '—' : `${fmtNumber(w(key).anomaly_pct, 0)} %`);
            return `<tr><th scope="row">${escapeHtml(node.node_id)}</th><td><span class="rainfall-dot" style="background:${escapeHtml(rain.classInfo(node.estado).color)}"></span>${escapeHtml(rain.classInfo(node.estado).label)}</td><td>${pct('7')}</td><td>${pct('30')}</td><td>${fmt.format(node.poblacion || 0)}</td></tr>`;
          };
          const table = (title, payload) => `<h5>${title}</h5><table class="rainfall-windows"><thead><tr><th scope="col">Nodo</th><th scope="col">Estado</th><th scope="col">7 d</th><th scope="col">30 d</th><th scope="col">Hab.</th></tr></thead><tbody>${(payload.nodos || []).map(line).join('')}</tbody></table>`;
          target.innerHTML = table('Macro', macro) + table('Región', region);
          target._loaded = true;
        } catch (error) {
          target.textContent = `No se pudo consultar: ${error && error.message ? error.message : error}`;
        }
      });
    }
    bindRainfallAlertNodes(box);
  }

  function bindRainfallAlertNodes(box) {
    box.querySelectorAll('[data-rainfall-node]').forEach((button) => {
      button.addEventListener('click', () => {
        const nodeId = button.getAttribute('data-rainfall-node');
        if (!nodeId) return;
        if (activeData && Array.isArray(activeData.features)) {
          const feat = activeData.features.find((f) => String(f.properties?.id_nodo || f.properties?.id || '').trim() === nodeId);
          if (feat) {
            selectFeature(feat, { zoom: true });
            return;
          }
        }
        const search = $('input-search');
        if (search) {
          search.value = nodeId;
          search.dispatchEvent(new Event('input', { bubbles: true }));
        }
      });
    });
  }

  // Carga perezosa de los N2 afectados de un nodo (botón del detalle).
  function bindRainfallDetail() {
    const rain = window.OlmoRainfall;
    document.querySelectorAll('[data-rainfall-n2]').forEach((button) => {
      if (button._bound) return;
      button._bound = true;
      button.addEventListener('click', async () => {
        const nodeId = button.getAttribute('data-rainfall-n2');
        const target = button.parentElement.querySelector('[data-rainfall-n2-list]');
        if (!rain || !target) return;
        target.textContent = 'Consultando N2 en alerta…';
        try {
          const payload = await rain.fetchAlerts('t2-n2', apiFetch, { ancestro: nodeId, limite: 30 });
          const summary = rain.alertsSummary(payload);
          const fmtInt = (n) => fmt.format(Math.round(Number(n) || 0));
          target.innerHTML = summary.top.length
            ? `<p>${fmtInt(summary.nodesInAlert)} de ${fmtInt(summary.total)} N2 en alerta · ${fmtInt(summary.populationInAlert)} hab.</p><ul>${summary.top.map((node) =>
              `<li><span class="rainfall-dot" style="background:${escapeHtml(rain.classInfo(node.estado).color)}"></span>${escapeHtml(node.node_id)} · ${escapeHtml(rain.classInfo(node.estado).label)} · ${node.poblacion === null || node.poblacion === undefined ? 'pob. sin dato' : `${fmtInt(node.poblacion)} hab.`}</li>`).join('')}</ul>`
            : `Ningún N2 de este nodo está en alerta (${fmtInt(summary.total)} N2 evaluados).`;
        } catch (error) {
          target.textContent = `No se pudo consultar: ${error && error.message ? error.message : error}`;
        }
      });
    });
  }

  async function fetchRainfallForView(view, requestId) {
    const rainfall = window.OlmoRainfall;
    const state = rainfallState();
    if (!rainfall || !isRainfallView(view) || !state.enabled) return;
    try {
      rainfall.setParent(view === 't2-n2' ? (window.appState.t2Parent || '') : '');
      await rainfall.fetchBatch(view, apiFetch);
    } catch (error) {
      rainfall.setError(error);
    }
    if (requestId !== stateRequestId || window.appState.view !== view) return;
    refreshRainfallPresentation();
  }

  function getScopeMetrics() {
    const macroSummaries = (metadata && metadata.macro_summaries) || [];
    const unitSummaries = (metadata && metadata.unit_summaries) || [];
    const sumAvailable = (rows, key) => {
      const values = rows.map((row) => row[key]).filter((value) => value !== null && value !== undefined && Number.isFinite(Number(value)));
      return values.length ? values.reduce((sum, value) => sum + Number(value), 0) : null;
    };

    if (window.appState.department) {
      const canonical = canonicalDepartment(window.appState.department, window.appState.macro);
      const unit = unitSummaries.find((u) => canonicalDepartment(u.departamento) === canonical);
      if (unit) {
        return {
          regiones: 1,
          ejes: unit.ejes || 5,
          distritos: unit.distritos || 0,
          provincias: unit.provincias || 0,
          poblacion: unit.poblacion_distrital || 0,
          pequenas_ciudades: unit.pequenas_ciudades_count ?? Math.max(0, (unit.pc_count || 0) - (unit.auxiliares_count || 0)),
          auxiliares: unit.auxiliares_count ?? 0,
          ccpp_capturados: unit.ccpp_capturados_total ?? 0,
          pc_count: sumAvailable([unit], 'pc_count'),
          ccpp_total: sumAvailable([unit], 'ccpp_total'),
          ccpp_urbana: sumAvailable([unit], 'ccpp_urbana')
        };
      }
    }

    if (window.appState.macro) {
      const allowedDepts = MACRO_REGIONS[window.appState.macro] || [];
      const filtered = unitSummaries.filter((u) => allowedDepts.includes(canonicalDepartment(u.departamento)));
      if (filtered.length) {
        const result = filtered.reduce((acc, u) => {
          acc.regiones += 1;
          acc.ejes += (u.ejes || 5);
          acc.distritos += (u.distritos || 0);
          acc.provincias += (u.provincias || 0);
          acc.poblacion += (u.poblacion_distrital || 0);
          acc.pequenas_ciudades += (u.pequenas_ciudades_count ?? Math.max(0, (u.pc_count || 0) - (u.auxiliares_count || 0)));
          acc.auxiliares += (u.auxiliares_count ?? 0);
          acc.ccpp_capturados += (u.ccpp_capturados_total ?? 0);
          return acc;
        }, { regiones: 0, ejes: 0, distritos: 0, provincias: 0, poblacion: 0, pequenas_ciudades: 0, auxiliares: 0, ccpp_capturados: 0 });
        result.pc_count = sumAvailable(filtered, 'pc_count');
        result.ccpp_total = sumAvailable(filtered, 'ccpp_total');
        result.ccpp_urbana = sumAvailable(filtered, 'ccpp_urbana');
        return result;
      }
    }

    // Derivado del API sin fijos 120/125 ni 5
    const axesFromIndex = metadata && metadata.search_index && Array.isArray(metadata.search_index.axes)
      ? metadata.search_index.axes.length
      : 0;

    const axesFromUnits = unitSummaries.reduce((sum, u) => sum + (u.ejes || 5), 0);
    const ejesCount = axesFromIndex || axesFromUnits || macroSummaries.reduce((acc, m) => acc + (m.ejes_count || 0), 0);
    const totalRegiones = unitSummaries.length || (metadata && metadata.departments && metadata.departments.length) || 26;

    if (macroSummaries.length) {
      const result = macroSummaries.reduce((acc, m) => {
        acc.distritos += (m.distritos || 0);
        acc.provincias += (m.provincias || 0);
        acc.poblacion += (m.poblacion_distrital || 0);
        acc.pequenas_ciudades += (m.pequenas_ciudades_count || 0);
        acc.auxiliares += (m.auxiliares_count || 0);
        acc.ccpp_capturados += (m.ccpp_capturados_total || 0);
        return acc;
      }, {
        regiones: totalRegiones,
        ejes: ejesCount,
        distritos: 0,
        provincias: 0,
        poblacion: 0,
        pequenas_ciudades: 0,
        auxiliares: 0,
        ccpp_capturados: 0
      });
      result.pc_count = sumAvailable(unitSummaries, 'pc_count');
      result.ccpp_total = sumAvailable(unitSummaries, 'ccpp_total');
      result.ccpp_urbana = sumAvailable(unitSummaries, 'ccpp_urbana');
      return result;
    }

    return {
      regiones: totalRegiones,
      ejes: ejesCount,
      distritos: null,
      provincias: null,
      poblacion: null,
      pequenas_ciudades: null,
      auxiliares: null,
      ccpp_capturados: null,
      pc_count: sumAvailable(unitSummaries, 'pc_count'),
      ccpp_total: sumAvailable(unitSummaries, 'ccpp_total'),
      ccpp_urbana: null
    };
  }

  function renderScopeSummary() {
    const panelEmpty = $('panel-empty');
    if (!panelEmpty) return;

    const metrics = getScopeMetrics();
    const displayMetric = (value) => value === null || value === undefined || !Number.isFinite(Number(value))
      ? 'Sin dato'
      : fmt.format(Number(value));
    const eyebrowEl = $('panel-eyebrow');
    const titleEl = $('panel-title');
    const panelMeta = $('panel-meta');

    let eyebrow = 'Ámbito nacional';
    let title = `Perú · ${displayMetric(metrics.regiones)} Regiones`;
    let meta = `${displayMetric(metrics.regiones)} regiones · ${displayMetric(metrics.provincias)} provincias · ${displayMetric(metrics.distritos)} distritos`;

    if (window.appState.department) {
      const deptName = departmentLabel(window.appState.department);
      eyebrow = `Región · ${MACRO_LABELS[window.appState.macro] || window.appState.macro || 'Macro'}`;
      title = deptName;
      meta = `${displayMetric(metrics.provincias)} provincias · ${displayMetric(metrics.distritos)} distritos · ${displayMetric(metrics.poblacion)} hab.`;
    } else if (window.appState.macro) {
      eyebrow = 'Macroterritorio';
      title = MACRO_LABELS[window.appState.macro] || window.appState.macro;
      meta = `${displayMetric(metrics.regiones)} regiones · ${displayMetric(metrics.provincias)} provincias · ${displayMetric(metrics.distritos)} distritos`;
    }

    if (eyebrowEl) eyebrowEl.textContent = eyebrow;
    if (titleEl) titleEl.textContent = title;
    if (panelMeta) panelMeta.textContent = meta;

    let contextualListHtml = '';
    const summaries = (metadata && metadata.unit_summaries) || [];

    if (!window.appState.macro && !window.appState.department) {
      contextualListHtml = `<div class="scope-summary-block"><p class="scope-summary-title">Macroterritorios del Perú</p><div class="scope-items-list">${Object.entries(MACRO_REGIONS).map(([macroKey, depts]) => `
        <button type="button" class="scope-item-btn" data-select-macro="${escapeHtml(macroKey)}">
          <span class="scope-item-pill" style="background:${MACRO_COLORS[macroKey] || '#005ea8'}">${escapeHtml(macroKey)}</span>
          <span class="scope-item-name">${escapeHtml(MACRO_LABELS[macroKey] || macroKey)}</span>
          <span class="scope-item-count">${depts.length} regiones</span>
        </button>`).join('')}</div></div>`;
    } else if (window.appState.macro && !window.appState.department) {
      const allowedDepts = MACRO_REGIONS[window.appState.macro] || [];
      const deptsInMacro = summaries.filter((u) => allowedDepts.includes(canonicalDepartment(u.departamento)));
      contextualListHtml = `<div class="scope-summary-block"><p class="scope-summary-title">Regiones en ${escapeHtml(MACRO_LABELS[window.appState.macro] || window.appState.macro)}</p><div class="scope-items-list">${deptsInMacro.map((u) => {
        const dCanonical = canonicalDepartment(u.departamento);
        let provs = u.provincias || 0, dists = u.distritos || 0, pobs = u.poblacion_distrital || 0;
        if (activeData?.features) {
          const feat = activeData.features.find((f) => canonicalDepartment(f.properties?.departamento) === dCanonical);
          if (feat?.properties) {
            provs = feat.properties.provincias_count ?? feat.properties.provincias ?? provs;
            dists = feat.properties.distritos ?? dists;
            pobs = feat.properties.poblacion_distrital ?? pobs;
          }
        }
        return `<button type="button" class="scope-item-btn" data-select-dept="${escapeHtml(dCanonical)}" data-select-macro="${escapeHtml(window.appState.macro)}"><span class="scope-item-name">${escapeHtml(departmentLabel(dCanonical))}</span><span class="scope-item-subtitle">${fmt.format(provs)} prov. · ${fmt.format(dists)} dist. · ${fmt.format(pobs)} hab.</span></button>`;
      }).join('')}</div></div>`;
    } else if (window.appState.department) {
      const currentDeptCanonical = canonicalDepartment(window.appState.department, window.appState.macro);
      const isN15 = window.appState.view === 't2-n1_5';
      const isN2 = window.appState.view === 't2-n2';
      const isN1 = window.appState.view === 't2-n1';
      const n1Parent = String(window.appState.t2Parent || '');
      const parentView = window.appState.t2ParentView || 't2-n1';
      const hierarchyTitle = isN2
        ? (n1Parent ? `Subdivisiones de ${n1Parent}` : `Subdivisiones operativas de ${departmentLabel(currentDeptCanonical)}`)
        : (isN15
          ? (n1Parent ? `Subzonas operativas dentro de ${n1Parent}` : `Subzonas operativas de ${departmentLabel(currentDeptCanonical)}`)
          : `Zonas operativas de ${departmentLabel(currentDeptCanonical)}`);
      const hierarchyView = isN2 ? (parentView === 't2-n1_5' ? 't2-n1_5' : 't2-n1') : (isN15 ? 't2-n1' : 't2-n1_5');
      const hierarchyAction = isN2
        ? (n1Parent ? `Volver a ${parentView === 't2-n1_5' ? 'Subzonas' : 'Zonas'} ${n1Parent}` : 'Ver zonas operativas')
        : (isN15 ? 'Volver a zonas operativas' : 'Explorar subzonas operativas (N1.5)');
      const hierarchySubtitle = isN2
        ? 'El conteo corresponde únicamente a las subdivisiones visibles en esta vista'
        : (isN15
          ? 'Subzonas operativas para focalización de inversiones y monitoreo hidrometeorológico'
          : 'Subdivisión intrarregional en zonas operativas por departamento');

      const formatT2NodeLabel = (idNodo) => {
        const parts = String(idNodo || '').split('_');
        const idx = parts.findIndex((p, i) => i > 0 && /^\d/.test(p));
        const ordinal = idx === -1 ? (parts.length > 1 ? parts.pop() : '') : parts.slice(idx).join('_');
        const kind = isN2 ? 'Unidad' : (isN15 || String(ordinal).includes('.') ? 'Subzona' : 'Zona');
        return ordinal ? `${departmentLabel(currentDeptCanonical)} · ${kind} ${ordinal}` : String(idNodo);
      };

      const nodeButtonsHtml = (isN1 || isN15 || isN2) && Array.isArray(activeFeatures) && activeFeatures.length
        ? activeFeatures.map((feat) => {
            const p = feat.properties || {};
            const idNodo = String(p.id_nodo || p.id || '');
            if (!idNodo) return '';
            const nCcpp = p.n_ccpp !== null && p.n_ccpp !== undefined ? `${fmt.format(Number(p.n_ccpp))} CCPP` : '';
            const pobVal = p.pob ?? p.pob_ccpp ?? p.poblacion_censada;
            const pobText = pobVal !== null && pobVal !== undefined && Number.isFinite(Number(pobVal)) ? `${fmt.format(Number(pobVal))} hab.` : '';
            const proyText = p.n_proyectos !== null && p.n_proyectos !== undefined && Number.isFinite(Number(p.n_proyectos)) ? `${fmt.format(Number(p.n_proyectos))} proy.` : '';
            const sub = [idNodo, nCcpp, pobText, proyText].filter(Boolean).join(' · ');
            return `<button type="button" class="scope-item-btn" data-select-t2-node="${escapeHtml(idNodo)}">
              <span class="scope-item-name">${escapeHtml(formatT2NodeLabel(idNodo))}</span>
              <span class="scope-item-subtitle">${escapeHtml(sub)}</span>
            </button>`;
          }).join('')
        : '';

      contextualListHtml = `<div class="scope-summary-block"><p class="scope-summary-title">${escapeHtml(hierarchyTitle)}</p><div class="scope-items-list">
        <button type="button" class="scope-item-btn" data-select-t2-view="${hierarchyView}" data-select-dept="${escapeHtml(currentDeptCanonical)}" data-select-macro="${escapeHtml(window.appState.macro || macroForDepartment(currentDeptCanonical))}">
          <span class="scope-item-pill">${hierarchyView === 't2-n1_5' ? 'Subzonas (N1.5)' : 'Zonas (N1)'}</span>
          <span class="scope-item-name">${escapeHtml(hierarchyAction)}</span>
          <span class="scope-item-subtitle">${escapeHtml(hierarchySubtitle)}</span>
        </button>
        ${nodeButtonsHtml}
      </div></div>`;
    }

    // activeData es la respuesta API regional; activeFeatures es lo que queda
    // visible después del filtro N1 canónico aplicado por el map manager.
    const activeT2Count = activeData && Array.isArray(activeFeatures) ? activeFeatures.length : null;
    let activeT2Label = 'Unidades territoriales';
    if (window.appState.view === 'macros') {
      activeT2Label = 'Macroregiones';
    } else if (window.appState.view === 'region') {
      activeT2Label = 'Departamentos';
    } else if (window.appState.view === 't2-n1') {
      activeT2Label = 'Zonas N1';
    } else if (window.appState.view === 't2-n1_5') {
      activeT2Label = 'Subzonas N1.5';
    }
    const displayCount = activeT2Count !== null ? fmt.format(activeT2Count) : '—';
    const scopeInfo = getActiveKpiScope(window.appState);
    const downAction = scopeInfo.nivel === 'nacional'
      ? { nivel: 'macro', id: '', label: 'Explorar macroregiones' }
      : (scopeInfo.nivel === 'macro'
        ? { nivel: 'region', id: '', label: 'Explorar regiones' }
        : (scopeInfo.nivel === 'region'
          ? { nivel: 'n1', id: '', label: 'Explorar zonas N1' }
          : (scopeInfo.nivel === 'n1'
            ? { nivel: 'n1_5', id: scopeInfo.id, label: 'Explorar subzonas N1.5' }
            : null)));
    const fallbackKpiPayload = {
      nivel: scopeInfo.nivel,
      id: scopeInfo.id,
      nombre: title,
      parent: null,
      breadcrumb: [{ nivel: 'nacional', id: 'PERU', nombre: 'Perú' }],
      territorio: {
        ccpp_total: metrics.ccpp_total,
        pc_total: metrics.pc_count,
        urbano_total: metrics.ccpp_urbana,
        rural_total: hasValidNumber(metrics.ccpp_total) && hasValidNumber(metrics.ccpp_urbana) && hasValidNumber(metrics.pc_count)
          ? Math.max(0, Number(metrics.ccpp_total) - Number(metrics.ccpp_urbana) - Number(metrics.pc_count))
          : null,
        poblacion_total: metrics.poblacion
      },
      inversiones: { disponible: false },
      lluvia: { disponible: false }
    };
    if (window.OlmoDetailPanel && typeof window.OlmoDetailPanel.renderScopeKpiFicha === 'function') {
      panelEmpty.innerHTML = window.OlmoDetailPanel.renderScopeKpiFicha(fallbackKpiPayload, {
        downAction,
        extraHtml: contextualListHtml
      });
    } else {
      panelEmpty.innerHTML = `
        <div class="scope-overview-card"><div class="scope-overview-grid">
          <div class="scope-stat"><span class="scope-stat-label">Regiones</span><span class="scope-stat-value">${fmt.format(metrics.regiones)}</span></div>
          <div class="scope-stat"><span class="scope-stat-label">${activeT2Label}</span><span class="scope-stat-value">${displayCount}</span></div>
          <div class="scope-stat"><span class="scope-stat-label">Provincias</span><span class="scope-stat-value">${fmt.format(metrics.provincias)}</span></div>
          <div class="scope-stat"><span class="scope-stat-label">Distritos</span><span class="scope-stat-value">${fmt.format(metrics.distritos)}</span></div>
          <div class="scope-stat"><span class="scope-stat-label">PC</span><span class="scope-stat-value">${displayMetric(metrics.pc_count)}</span></div>
          <div class="scope-stat"><span class="scope-stat-label">CCPP total</span><span class="scope-stat-value">${displayMetric(metrics.ccpp_total)}</span></div>
          <div class="scope-stat"><span class="scope-stat-label">CCPP urbano</span><span class="scope-stat-value">${displayMetric(metrics.ccpp_urbana)}</span></div>
        </div></div>
        ${contextualListHtml}
      `;
    }
    hydrateScopeSummaryKpis(scopeInfo, panelEmpty, downAction, contextualListHtml);
  }

  let scopeKpiRequestSequence = 0;

  function getActiveKpiScope(state) {
    const s = state || window.appState || {};
    if (s.view === 't2-n1_5' && s.t2NodeId) {
      return { nivel: 'n1_5', id: String(s.t2NodeId) };
    }
    if (s.view === 't2-n1' && s.t2NodeId) {
      return { nivel: 'n1', id: String(s.t2NodeId) };
    }
    if (s.view === 't2-n1_5' && s.t2Parent) {
      return { nivel: 'n1', id: String(s.t2Parent) };
    }
    if (s.department) {
      return { nivel: 'region', id: canonicalDepartment(s.department, s.macro) };
    }
    if (s.macro) {
      return { nivel: 'macro', id: canonicalMacro(s.macro) };
    }
    return { nivel: 'nacional', id: 'PERU' };
  }

  async function fetchScopeKpis(nivel, id) {
    if (!nivel || !id) return null;
    return apiFetch(`/api/olmoearth/${encodeURIComponent(nivel)}/${encodeURIComponent(id)}/kpis/?include_children=false`, {
      key: `scope-kpi-${nivel}-${id}`,
      ttl: 120000
    });
  }

  async function hydrateScopeSummaryKpis(scopeInfo, panelEmpty, downAction, contextualListHtml) {
    const seq = ++scopeKpiRequestSequence;
    try {
      const kpiPayload = await fetchScopeKpis(scopeInfo.nivel, scopeInfo.id);
      if (seq !== scopeKpiRequestSequence || !kpiPayload || !panelEmpty || panelEmpty.hidden) return;
      if (window.OlmoDetailPanel && typeof window.OlmoDetailPanel.renderScopeKpiFicha === 'function') {
        panelEmpty.innerHTML = window.OlmoDetailPanel.renderScopeKpiFicha(kpiPayload, {
          downAction,
          extraHtml: contextualListHtml
        });
      }
    } catch {
    }
  }

  function renderDetail(feature) {
    const emptyPanel = $('panel-empty');
    const featureDetail = $('feature-detail');
    const btnClose = $('btn-close-panel');
    const panelMeta = $('panel-meta');

    if (emptyPanel) emptyPanel.hidden = true;
    if (featureDetail) featureDetail.hidden = false;
    if (btnClose) btnClose.hidden = false;
    const detailPanel = $('detail-panel');
    if (detailPanel) detailPanel.classList.add('has-detail', 'is-expanded');

    const props = feature.properties || {};
    const view = window.appState.view;

    if (panelMeta) {
      panelMeta.textContent = `${VIEW_LABELS[view] || view} · Identificador territorial activo`;
    }

    const panel = window.OlmoDetailPanel;
    let detailContent = '';
    if (view === 'macros' && panel) {
      detailContent = panel.renderMacroDetail(props);
    } else if (view === 'region' && panel) {
      detailContent = panel.renderRegionDetail(props, metadata);
    } else if ((view === 't2-n1' || view === 't2-n1_5' || view === 't2-n2') && panel) {
      detailContent = panel.renderT2Detail(props, view, window.appState, rainfallPanelContext(props, view));
    }

    if (featureDetail) featureDetail.innerHTML = detailContent;
    bindRainfallDetail();
    if (view === 'macros' && panel && featureDetail) {
      const macroId = canonicalMacro(props.macro || props.macro_distrito || '');
      if (macroId) hydrateFeatureScopeKpis('macro', macroId, featureDetail, '[data-macro-kpis-grid]');
    }
    if (view === 'region' && panel && featureDetail) {
      const deptId = canonicalDepartment(props.unidad_territorial || props.departamento || props.NOMBDEP || '');
      if (deptId) hydrateFeatureScopeKpis('region', deptId, featureDetail, '[data-region-kpis-grid]');
      loadDepartmentCensoGaps(props, featureDetail);
    }
    if ((view === 't2-n1' || view === 't2-n1_5' || view === 't2-n2') && panel && featureDetail) {
      loadT2InvestmentSummary(props, view, featureDetail);
      loadT2CensoGaps(props, view, featureDetail);
      loadT2RainfallForecast(props, view, featureDetail);
    }
  }

  let featureKpiRequestSequence = 0;

  async function hydrateFeatureScopeKpis(nivel, id, container, gridSelector) {
    const seq = ++featureKpiRequestSequence;
    try {
      const kpiPayload = await fetchScopeKpis(nivel, id);
      if (seq !== featureKpiRequestSequence || !kpiPayload || !container) return;
      const panel = window.OlmoDetailPanel;
      if (!panel) return;
      if (gridSelector && typeof panel.renderTerritorialKpis === 'function') {
        const gridEl = container.querySelector(gridSelector);
        if (gridEl) {
          gridEl.outerHTML = panel.renderTerritorialKpis(kpiPayload.territorio);
        }
      }
      const slot = container.querySelector('[data-scope-kpis-slot]');
      if (slot) {
        const rainHtml = typeof panel.renderScopeRainfallSummaryCard === 'function'
          ? panel.renderScopeRainfallSummaryCard(kpiPayload.lluvia)
          : '';
        const invHtml = typeof panel.renderScopeInvestmentsSummaryCard === 'function'
          ? panel.renderScopeInvestmentsSummaryCard(kpiPayload.inversiones)
          : '';
        slot.innerHTML = `${rainHtml}${invHtml}`;
      }
    } catch {
    }
  }

  function renderCensoGapsHtml(brechas) {
    const fmtPct1 = (val) => hasFiniteNum(val) ? `${Number(val).toFixed(1)}%` : 'Sin dato';
    const fmtNum = (val) => hasFiniteNum(val) ? fmt.format(Number(val)) : 'Sin dato';
    const agua = brechas.agua_red_publica_pct ?? brechas.agua_red_pct ?? (hasFiniteNum(brechas.agua_sin_red_pct) ? 100 - Number(brechas.agua_sin_red_pct) : null);
    const cont = brechas.continuidad_24h_pct ?? brechas.continuidad_pct ?? (hasFiniteNum(brechas.sin_continuidad_pct) ? 100 - Number(brechas.sin_continuidad_pct) : null);
    const desague = brechas.saneamiento_red_pct ?? brechas.desague_red_pct ?? (hasFiniteNum(brechas.desague_sin_red_pct) ? 100 - Number(brechas.desague_sin_red_pct) : null);
    const nbi = brechas.nbi_pct ?? brechas.nbi_1_o_mas_pct ?? null;
    const pob = brechas.poblacion_censada;
    const viv = brechas.viviendas_ocupadas;
    const ccppTotal = brechas.ccpp_total;
    const metaParts = [];
    if (hasFiniteNum(pob)) metaParts.push(`Población censada: ${fmtNum(pob)} hab.`);
    if (hasFiniteNum(viv)) metaParts.push(`Viviendas ocupadas: ${fmtNum(viv)}`);
    if (hasFiniteNum(ccppTotal)) metaParts.push(`CCPP censados: ${fmtNum(ccppTotal)}`);
    return `
      <div class="censo-gaps-grid" style="display:grid;grid-template-columns:1fr 1fr;gap:8px;font-size:0.75rem;">
        <div class="censo-gap-item" style="padding:6px;background:#fff;border-radius:6px;border:1px solid #e2e8f0;">
          <span class="gap-label" style="display:block;color:var(--app-muted);font-size:0.7rem;">Agua por red pública</span>
          <span class="gap-value" style="font-weight:700;font-size:0.95rem;color:#0369a1;">${fmtPct1(agua)}</span>
        </div>
        <div class="censo-gap-item" style="padding:6px;background:#fff;border-radius:6px;border:1px solid #e2e8f0;">
          <span class="gap-label" style="display:block;color:var(--app-muted);font-size:0.7rem;">Continuidad 24h</span>
          <span class="gap-value" style="font-weight:700;font-size:0.95rem;color:#0d9488;">${fmtPct1(cont)}</span>
        </div>
        <div class="censo-gap-item" style="padding:6px;background:#fff;border-radius:6px;border:1px solid #e2e8f0;">
          <span class="gap-label" style="display:block;color:var(--app-muted);font-size:0.7rem;">Alcantarillado / red</span>
          <span class="gap-value" style="font-weight:700;font-size:0.95rem;color:#0284c7;">${fmtPct1(desague)}</span>
        </div>
        <div class="censo-gap-item" style="padding:6px;background:#fff;border-radius:6px;border:1px solid #e2e8f0;">
          <span class="gap-label" style="display:block;color:var(--app-muted);font-size:0.7rem;">Población con NBI ≥ 1</span>
          <span class="gap-value" style="font-weight:700;font-size:0.95rem;color:#b45309;">${fmtPct1(nbi)}</span>
        </div>
      </div>
      ${metaParts.length ? `<p class="censo-meta-note" style="margin:6px 0 0;font-size:0.72rem;color:#334155;">${escapeHtml(metaParts.join(' · '))}</p>` : ''}
      <p class="censo-source-note" style="margin:4px 0 0;font-size:0.68rem;color:var(--app-muted);">Fuente: INEI, Censo Nacional 2017.</p>
    `;
  }

  async function loadDepartmentCensoGaps(props, container) {
    const target = container.querySelector('[data-dept-censo-content], [data-region-censo-gaps], [data-dept-censo]');
    if (!target) return;
    const dept = canonicalDepartment(props.departamento || props.unidad_territorial || props.NOMBDEP || props.id || window.appState.department, props.macro || window.appState.macro);
    if (!dept) return;

    target.innerHTML = '<p class="detail-note">Consultando indicadores censales oficiales…</p>';
    try {
      let brechas = null;
      try {
        const metricas = await apiFetch(`/api/olmoearth/region/${encodeURIComponent(dept)}/metricas/`, {
          key: `censo-region-${dept}`,
          ttl: 300000
        });
        if (metricas && metricas.brechas_censo_2017) {
          brechas = metricas.brechas_censo_2017;
        }
      } catch {
      }

      if (!brechas) {
        let ubigeo2 = '';
        const summaries = (metadata && metadata.unit_summaries) || [];
        const summary = summaries.find((u) => canonicalDepartment(u.departamento) === dept);
        if (summary && summary.ubigeo) {
          ubigeo2 = String(summary.ubigeo).padStart(2, '0').slice(0, 2);
        }
        brechas = await apiFetch(`/api/analytics/territorio/?nivel=DEPARTMENT&codigo=${encodeURIComponent(ubigeo2 || dept)}`, {
          key: `censo-dept-${dept}`,
          ttl: 300000
        });
      }

      if (!brechas || !container.contains(target)) return;
      target.innerHTML = renderCensoGapsHtml(brechas);
    } catch {
      if (container.contains(target)) {
        target.innerHTML = '<p class="detail-note" style="color:var(--app-muted);font-size:0.74rem;">Brechas censales agregadas disponibles en lectura ejecutiva.</p>';
      }
    }
  }

  let forecastT2RequestSequence = 0;

  function renderRainfallForecastStrip(payload, nodeId) {
    const items = payload && Array.isArray(payload.items) ? payload.items : [];
    const item = items.find((it) => String(it.node_id || '') === String(nodeId || '')) || items[0] || null;
    if (!payload || payload.available === false || !item || !item.horizons) {
      return '<div class="forecast-strip is-empty"><div class="forecast-strip-head"><strong>Pronóstico (+1d / +3d / +7d / +15d)</strong><span>Sin pronóstico publicado</span></div></div>';
    }
    const cutoff = payload.observed_cutoff_date || '—';
    const issue = payload.issue_date || '—';
    const rainClasses = (core && core.RAINFALL_CLASSES) || {};
    const fmtDec = (core && core.fmtDec) ? core.fmtDec : (v, d) => (hasValidNumber(v) ? Number(v).toFixed(d != null ? d : 1) : 'Sin dato');
    const cells = [1, 3, 7, 15].map((h) => {
      const hObj = item.horizons[String(h)];
      if (!hObj) {
        return `<div class="forecast-strip-cell is-missing"><span class="forecast-strip-h">+${h}d</span><strong class="forecast-strip-mm">—</strong><span class="forecast-strip-cls">Sin dato</span></div>`;
      }
      const clsKey = String(hObj.classification || 'sin_dato');
      const clsMeta = rainClasses[clsKey] || rainClasses.sin_dato || { label: clsKey, mapColor: '#C6CBCB' };
      const mmTxt = hasValidNumber(hObj.value_mm) ? `${fmtDec(hObj.value_mm, 1)} mm` : 'Sin dato';
      const ratioTxt = hasValidNumber(hObj.ratio) ? `${fmtDec(hObj.ratio, 1)}x` : '';
      return `<div class="forecast-strip-cell" title="${escapeHtml(`${clsMeta.execLabel || clsMeta.label}${ratioTxt ? ' · ' + ratioTxt : ''}`)}">
        <span class="forecast-strip-h">+${h}d</span>
        <strong class="forecast-strip-mm">${escapeHtml(mmTxt)}</strong>
        <span class="forecast-strip-cls"><i class="rainfall-dot" style="background:${escapeHtml(clsMeta.mapColor || '#C6CBCB')}"></i>${escapeHtml(clsMeta.execLabel || clsMeta.label || clsKey)}</span>
      </div>`;
    }).join('');
    const mixedNote = payload.mixed_product ? '<span class="forecast-strip-mixed">Ref. cruzada vs. CPC</span>' : '';
    return `<div class="forecast-strip" data-forecast-strip>
      <div class="forecast-strip-head">
        <strong>Pronóstico (+1d / +3d / +7d / +15d)</strong>
        <span class="forecast-strip-cut">Obs ${escapeHtml(cutoff)} → Pron ${escapeHtml(issue)}</span>
      </div>
      <div class="forecast-strip-grid">${cells}</div>
      ${mixedNote ? `<div class="forecast-strip-foot">${mixedNote}<span>${escapeHtml(payload.model_name || '')}</span></div>` : ''}
    </div>`;
  }

  async function loadT2RainfallForecast(props, view, container) {
    const slot = container.querySelector('[data-t2-rainfall-forecast]');
    if (!slot) return;
    const id = String(props.id_nodo || props.node_id || '').trim();
    if (!id) return;
    const sequence = ++forecastT2RequestSequence;
    slot.innerHTML = '<div class="forecast-strip is-loading">Consultando pronóstico +1/+3/+7/+15d…</div>';
    try {
      const url = `/api/v1/olmoearth/metrics/rainfall/forecast/?level=${encodeURIComponent(view)}&node_id=${encodeURIComponent(id)}`;
      const payload = await apiFetch(url, { key: `t2-rain-fcst-${view}-${id}`, ttl: 300000 });
      if (sequence !== forecastT2RequestSequence || !container.contains(slot)) return;
      slot.innerHTML = renderRainfallForecastStrip(payload, id);
    } catch {
      if (sequence === forecastT2RequestSequence && container.contains(slot)) {
        slot.innerHTML = '<div class="forecast-strip is-empty">Pronóstico temporalmente no disponible.</div>';
      }
    }
  }

  let censoT2RequestSequence = 0;

  async function loadT2CensoGaps(props, view, container) {
    const card = container.querySelector('[data-t2-censo-gaps]');
    if (!card) return;
    const stateEl = card.querySelector('[data-t2-censo-state]') || card;
    const id = String(props.id_nodo || '').trim();
    if (!id) {
      stateEl.innerHTML = '<p class="feature-desc">Sin identificador territorial para consultar brechas censales.</p>';
      return;
    }
    const sequence = ++censoT2RequestSequence;
    try {
      const metricas = await apiFetch(`/api/olmoearth/${encodeURIComponent(view)}/${encodeURIComponent(id)}/metricas/`, {
        key: `t2-metricas-${view}-${id}`,
        ttl: 300000
      });
      if (sequence !== censoT2RequestSequence || !container.contains(card)) return;
      const brechas = metricas && metricas.brechas_censo_2017;
      if (!brechas) {
        stateEl.innerHTML = '<p class="feature-desc">Sin dato censal publicado para este nodo.</p>';
        return;
      }
      stateEl.innerHTML = renderCensoGapsHtml(brechas);
    } catch {
      if (sequence === censoT2RequestSequence && container.contains(card)) {
        stateEl.innerHTML = '<p class="feature-desc">No se pudieron consultar los indicadores censales del nodo.</p>';
      }
    }
  }

  let investmentRequestSequence = 0;

  async function loadT2InvestmentSummary(props, view, container) {
    const target = container.querySelector('[data-t2-investments]');
    if (!target) return;
    const id = String(props.id_nodo || '').trim();
    if (!id || !window.OlmoApi || typeof window.OlmoApi.apiFetch !== 'function') {
      target.querySelector('[data-t2-investments-state]').textContent = 'Sin dato: el contrato de inversiones no está disponible.';
      return;
    }
    const sequence = ++investmentRequestSequence;
    try {
      const payload = await window.OlmoApi.apiFetch(
        `/api/olmoearth/${encodeURIComponent(view)}/${encodeURIComponent(id)}/inversiones/?limit=8`,
        { key: `t2-investments-${view}-${id}-8`, ttl: 120000 }
      );
      if (sequence !== investmentRequestSequence || !container.contains(target)) return;
      const state = target.querySelector('[data-t2-investments-state]');
      if (!payload || !payload.disponible) {
        state.textContent = (payload && payload.mensaje) || 'Sin dato: la fuente no confirmó inversiones para este ámbito.';
        return;
      }
      const pimVal = hasFiniteNum(payload.pim_total) ? payload.pim_total : payload.costo_actualizado_total;
      const devVal = hasFiniteNum(payload.devengado_total) ? payload.devengado_total : payload.presupuesto_ejecutado_total;
      const avanceVal = hasFiniteNum(payload.avance_financiero_pct)
        ? payload.avance_financiero_pct
        : payload.avance_ponderado_pct;
      const avanceStr = hasFiniteNum(avanceVal) ? `${Number(avanceVal).toFixed(1)}%` : 'Sin dato';
      const proyectos = Array.isArray(payload.proyectos) ? payload.proyectos.slice(0, 8) : [];
      const proyectosHtml = proyectos.length
        ? `<div class="t2-projects-list" style="margin-top:8px;display:flex;flex-direction:column;gap:6px;min-width:0;max-width:100%;">
            ${proyectos.map((p) => {
              const cui = String(p.cui || p.codigo_inversion || '');
              const avanceP = hasFiniteNum(p.avance_pct) ? ` · ${Number(p.avance_pct).toFixed(1)}%` : '';
              return `<div data-t2-project-item style="padding:6px 8px;border:1px solid var(--c-border);border-radius:6px;background:var(--c-surface-subtle);display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px;min-width:0;max-width:100%;">
                <div style="min-width:0;flex:1 1 150px;">
                  <div style="font-size:0.74rem;font-weight:700;color:var(--app-ink);">CUI ${escapeHtml(cui)} · ${escapeHtml(fmtMoney(p.costo_actualizado))}</div>
                  <div style="font-size:0.72rem;color:var(--c-ink-700);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${escapeHtml(p.nombre || '')}">${escapeHtml(p.nombre || 'Sin nombre')}</div>
                  <div style="font-size:0.68rem;color:var(--app-muted);">${escapeHtml(p.estado || 'Sin estado')}${escapeHtml(avanceP)}</div>
                </div>
                <button type="button" class="button button-secondary" data-open-cui-360="${escapeHtml(cui)}" style="font-size:0.7rem;padding:4px 8px;white-space:nowrap;cursor:pointer;flex-shrink:0;">Ficha 360°</button>
              </div>`;
            }).join('')}
          </div>`
        : '<p class="feature-desc" style="margin-top:6px;">No registra proyectos asignados en este ámbito.</p>';
      state.innerHTML = `<div class="scope-kpis-mini" style="margin-bottom:8px;">
          <div class="scope-kpi-mini"><span class="scope-kpi-mini-lbl">Proyectos</span><span class="scope-kpi-mini-val">${fmtNumber(payload.total_proyectos, 0)}</span></div>
          <div class="scope-kpi-mini"><span class="scope-kpi-mini-lbl">PIM</span><span class="scope-kpi-mini-val">${fmtMoney(pimVal)}</span></div>
          <div class="scope-kpi-mini"><span class="scope-kpi-mini-lbl">Devengado</span><span class="scope-kpi-mini-val is-accent">${fmtMoney(devVal)}</span></div>
          <div class="scope-kpi-mini"><span class="scope-kpi-mini-lbl">% Avance</span><span class="scope-kpi-mini-val">${escapeHtml(avanceStr)}</span></div>
        </div>
        ${proyectosHtml}
        <div style="margin-top:8px;min-width:0;max-width:100%;">
          <button type="button" class="button button-secondary" data-open-exec-investments style="font-size:0.78rem;padding:6px 10px;cursor:pointer;white-space:normal;word-break:break-word;width:100%;max-width:100%;text-align:center;">Ver todos los proyectos en lectura ejecutiva →</button>
        </div>`;
    } catch (error) {
      if (sequence !== investmentRequestSequence || !container.contains(target)) return;
      const state = target.querySelector('[data-t2-investments-state]');
      if (state) state.textContent = `Sin dato: ${error.message || 'no se pudo consultar la fuente de inversiones.'}`;
    }
  }

  function clearDetail() {
    if (selectedLayer && selectedOriginalStyle) {
      selectedLayer._isSelected = false;
      if (typeof selectedLayer.setStyle === 'function') selectedLayer.setStyle(selectedOriginalStyle);
      selectedLayer = null;
      selectedOriginalStyle = null;
    }
    if (window.OlmoMapManager && typeof window.OlmoMapManager.clearT2SiblingHighlight === 'function') {
      window.OlmoMapManager.clearT2SiblingHighlight();
    }
    currentSelectedFeature = null;

    const emptyPanel = $('panel-empty');
    const searchResults = $('search-results');
    const featureDetail = $('feature-detail');
    const btnClose = $('btn-close-panel');

    if (emptyPanel) emptyPanel.hidden = false;
    if (searchResults) searchResults.hidden = true;
    if (featureDetail) {
      featureDetail.hidden = true;
      featureDetail.innerHTML = '';
    }
    if (btnClose) btnClose.hidden = true;
    const detailPanel = $('detail-panel');
    if (detailPanel) detailPanel.classList.remove('has-detail', 'is-expanded');

    renderScopeSummary();
  }

  function selectFeature(feature, options) {
    if (!feature) return;
    const opts = options || {};
    currentSelectedFeature = feature;
    const selectedProps = feature.properties || {};
    const selectedView = window.appState.view;
    if (selectedView === 't2-n1' || selectedView === 't2-n1_5' || selectedView === 't2-n2') {
      window.appState.t2NodeId = String(selectedProps.id_nodo || '');
      window.appState.selectedT2Node = window.appState.t2NodeId;
      if (!opts.silentRouter && window.appRouter) {
        window.appRouter.write(window.appState, true);
      }
    }

    if (selectedLayer && selectedOriginalStyle && typeof selectedLayer.setStyle === 'function') {
      selectedLayer._isSelected = false;
      selectedLayer.setStyle(selectedOriginalStyle);
      selectedLayer = null;
      selectedOriginalStyle = null;
    }

    const layer = window.OlmoMapManager ? window.OlmoMapManager.getFeatureLayer(feature) : null;
    if (layer) {
      selectedLayer = layer;
      layer._isSelected = true;
      if (typeof layer.setStyle === 'function') {
        const baseStyle = { ...(layer._baseStyle || layer.options || {}) };
        selectedOriginalStyle = baseStyle;
        const isT2 = window.appState.view === 't2-n1' || window.appState.view === 't2-n1_5' || window.appState.view === 't2-n2';
        if (layer instanceof L.CircleMarker) {
          layer.setStyle({ ...baseStyle, radius: 10, color: '#10233f', weight: 3, fillOpacity: 1.0 });
        } else {
          layer.setStyle({
            ...baseStyle,
            color: '#10233f',
            weight: isT2 ? 4.5 : 3.5,
            fillOpacity: isT2 ? 0.76 : 0.72
          });
        }
      }
      if (typeof layer.bringToFront === 'function') layer.bringToFront();

      if (opts.zoom && map) {
        if (layer.getBounds && layer.getBounds().isValid()) {
          const isN2 = window.appState.view === 't2-n2';
          safeFitBounds(layer.getBounds(), { padding: [48, 48], maxZoom: isN2 ? 9 : 10 });
        } else if (layer.getLatLng) {
          map.setView(layer.getLatLng(), Math.min(Math.max(map.getZoom(), 8), 10), { animate: false });
        }
      }
    }

    renderDetail(feature);
  }

  function colorFor(feature, view) {
    const reg = window.OlmoLayerRegistry && window.OlmoLayerRegistry.getLayer(view);
    if (reg && typeof reg.colorFor === 'function') return reg.colorFor(feature);
    return '#005ea8';
  }

  function featureTitle(feature, view) {
    const p = feature && feature.properties ? feature.properties : {};
    const repName = String(p.nombre || p.name || '').trim();
    const reg = window.OlmoLayerRegistry && window.OlmoLayerRegistry.getLayer(view);
    if (reg && typeof reg.featureTitle === 'function') {
      const base = reg.featureTitle(feature);
      if (repName && isRainfallView(view) && !String(base).includes(repName)) {
        return `${repName} · ${base}`;
      }
      return base;
    }
    return repName || p.nombre_ccpp || p.departamento || p.macro || 'Entidad';
  }

  function featureSubtitle(feature, view) {
    const reg = window.OlmoLayerRegistry && window.OlmoLayerRegistry.getLayer(view);
    if (reg && typeof reg.featureSubtitle === 'function') return reg.featureSubtitle(feature);
    return '';
  }

  function featureTooltip(feature, view, title) {
    const props = feature && feature.properties ? feature.properties : {};
    const repName = String(props.nombre || props.name || '').trim();
    const displayTitle = (repName && isRainfallView(view) && title && !String(title).includes(repName))
      ? `${repName} · ${title}`
      : title;
    if (!isRainfallView(view) || !window.OlmoRainfall || !window.OlmoRainfall.state.enabled) return displayTitle;
    const row = window.OlmoRainfall.getRow(props.id_nodo || props.node_id);
    const rain = window.OlmoRainfall;
    if (rain.state.mode === 'forecast') {
      const h = rain.state.forecastHorizon;
      if (!row) return `${displayTitle} · Pronóstico +${h} d: sin dato`;
      const info = rain.classInfo(row.classification);
      const pieces = [`Pronóstico +${h} d: ${info.label}`];
      if (row.value_mm !== null && row.value_mm !== undefined && Number.isFinite(Number(row.value_mm))) {
        pieces.push(`${Number(row.value_mm).toLocaleString('es-PE', { maximumFractionDigits: 1 })} mm`);
      }
      if (row.ratio !== null && row.ratio !== undefined && Number.isFinite(Number(row.ratio))) {
        pieces.push(`${Number(row.ratio).toLocaleString('es-PE', { maximumFractionDigits: 1 })}x normal`);
      }
      return `${displayTitle} · ${pieces.join(' · ')}${row.target_date ? ` · ${row.target_date}` : ''}`;
    }
    const days = rain.state.windowDays;
    const date = row && row.observed_date ? row.observed_date : (rain.state.payload && rain.state.payload.fecha) || rain.state.date;
    if (!row) return `${displayTitle} · Lluvia ${days} d: sin dato · ${date}`;
    const info = rain.classInfo(row.classification);
    const variation = rain.metricValue(row, 'anomaly_pct');
    const value = row.value_mm !== null && row.value_mm !== undefined ? Number(row.value_mm) : null;
    const pieces = [`Lluvia ${days} d: ${info.label}`];
    if (value !== null && Number.isFinite(value)) pieces.push(`${value.toLocaleString('es-PE', { maximumFractionDigits: 1 })} mm`);
    if (variation !== null) pieces.push(`${variation.toLocaleString('es-PE', { maximumFractionDigits: 0 })}% vs histórico`);
    return `${displayTitle} · ${pieces.join(' · ')} · ${date}`;
  }

  async function highlightT2Parent(feature) {
    if (window.appState.view !== 't2-n2') return;
    const parentView = window.appState.t2ParentView || 't2-n1';
    const parentId = feature && feature.properties && (parentView === 't2-n1_5'
      ? (feature.properties.n1_fragmento || feature.properties.n1_fragmento_original || feature.properties.padre || feature.properties.id_nodo)
      : (feature.properties.n1_canonico || feature.properties.padre));
    if (!parentId) return;
    try {
      const parentData = await window.OlmoMapManager.loadLayer(
        parentView,
        window.appState.department,
        window.appState.macro,
        apiFetch,
        API_VERSION
      );
      if (window.appState.view !== 't2-n2' || currentSelectedFeature !== feature) return;
      const parent = (parentData.features || []).find((item) => String(item.properties && item.properties.id_nodo) === String(parentId));
      if (parent) window.OlmoMapManager.renderT2ParentContours(parentData.features || [], parentId);
    } catch (error) {
      // The N2 feature remains usable if the optional parent outline is unavailable.
      if (window.appState.view === 't2-n2') console.warn('No se pudo resaltar el padre N1:', error);
    }
  }

  async function loadActiveLayer(requestId) {
    const requestedView = window.appState.view;
    const requestedDepartment = window.appState.department;
    const requestedMacro = window.appState.macro;
    const requestedT2Parent = window.appState.t2Parent;
    const requestedT2ParentView = window.appState.t2ParentView || '';
    const initialNodeId = String(window.appState.t2NodeId || window.appState.selectedT2Node || '').trim();

    showBusy(true);
    clearDetail();

    try {
      const needsParentLayer = requestedView === 't2-n1_5' || requestedView === 't2-n2';
      const parentView = requestedView === 't2-n1_5' ? 't2-n1' : (requestedT2ParentView || 't2-n1');
      const rain = window.OlmoRainfall;
      const shouldFetchRain = Boolean(rain && isRainfallView(requestedView) && rainfallState().enabled);

      const rainFetchPromise = shouldFetchRain
        ? (() => {
            rain.setParent(requestedView === 't2-n2' ? (requestedT2Parent || '') : '');
            return rain.fetchBatch(requestedView, apiFetch).catch((error) => {
              rain.setError(error);
              return null;
            });
          })()
        : Promise.resolve(null);

      const parentLayerPromise = needsParentLayer
        ? window.OlmoMapManager.loadLayer(
            parentView,
            requestedDepartment,
            requestedMacro,
            apiFetch,
            API_VERSION,
            {}
          ).catch((error) => {
            console.warn('No se pudieron cargar los N1 terminales:', error);
            return null;
          })
        : Promise.resolve(null);

      const [data, , t2ParentData] = await Promise.all([
        window.OlmoMapManager.loadLayer(requestedView, requestedDepartment, requestedMacro, apiFetch, API_VERSION, {
          parentId: requestedT2Parent,
          parentView: requestedT2ParentView
        }),
        rainFetchPromise,
        parentLayerPromise
      ]);

      if (requestId !== stateRequestId || window.appState.executive || window.appState.view !== requestedView || window.appState.department !== requestedDepartment || window.appState.macro !== requestedMacro || window.appState.t2Parent !== requestedT2Parent || window.appState.t2ParentView !== requestedT2ParentView) {
        return;
      }
      activeData = data;
      if ((requestedView === 't2-n1' || requestedView === 't2-n1_5' || requestedView === 't2-n2') && window.OlmoT2Styles) {
        window.OlmoT2Styles.setData(activeData);
      }
      renderLayerMeta(requestedView, activeData);
      if (shouldFetchRain) {
        renderRainfallAlerts(requestedView);
      }

      let t2FallbackFeatures = [];
      if (needsParentLayer && t2ParentData && Array.isArray(t2ParentData.features)) {
        const visibleN2Parents = new Set(
          activeData.features.map((feature) => {
            const props = feature.properties || {};
            return String(props.n1_fragmento || props.n1_fragmento_original || props.n1_canonico || props.padre || '');
          })
        );
        t2FallbackFeatures = requestedView === 't2-n2' && parentView === 't2-n1'
          ? t2ParentData.features.filter((feature) => {
          const id = String(feature.properties && feature.properties.id_nodo || '');
          const n2Children = Number(feature.properties && feature.properties.n2_hermanos || 0);
          return (!requestedT2Parent || id === String(requestedT2Parent)) && n2Children === 0 && !visibleN2Parents.has(id);
        }).map((feature) => {
          const p = feature.properties || {};
          return {
            ...feature,
            properties: {
              ...p,
              es_terminal: true,
              tipo_terminal: 'sin_subdivision_n2',
              nivel_operativo: 'N2',
              nivel_fuente: p.nivel || 'profundidad_3 (N1 canónico)',
              n1_canonico: p.id_nodo,
              n2_del_n1: 1,
              n2_hermanos: 1,
              mensaje_ui: p.mensaje_ui || 'Unidad territorial terminal (sin subdivisiones N2 en la partición territorial).'
            }
          };
        })
          : [];
      }

      const renderResult = window.OlmoMapManager.renderMapLayer(activeData, requestedView, {
        colorFor,
        featureTitle,
        featureTooltip,
        t2ParentId: requestedT2Parent,
        t2ParentView: requestedT2ParentView,
        t2FallbackFeatures,
        rainfall: rainfallState(),
        t2FallbackTitle: window.OlmoLayerRegistry && window.OlmoLayerRegistry.getLayer(requestedView)?.t2FallbackTitle,
        onFeatureClick: (feature, layer, view) => {
          if (view === 'macros') {
            const m = feature.properties?.macro || feature.properties?.macro_distrito;
            if (m) {
              applyState({ ...window.appState, macro: m, department: '', eje: '', t2Parent: '', view: 'region' });
              return;
            }
          } else if (view === 'region') {
            const p = feature.properties || {};
            const rawDept = p.unidad_territorial || p.departamento || p.NOMBDEP;
            const d = canonicalDepartment(rawDept);
            const m = p.subsector_lima || p.macro || p.macro_distrito || macroForDepartment(d);
            applyState({ ...window.appState, department: d, macro: m || window.appState.macro, eje: '', t2Parent: '', view: 't2-n1' });
            return;
          } else if (view === 't2-n1') {
            const p = feature.properties || {};
            const idNodo = p.id_nodo ? String(p.id_nodo).trim() : '';
            const rawDept = p.departamento || p.unidad || '';
            const d = rawDept ? canonicalDepartment(rawDept) : window.appState.department;
            const m = p.macro || (d ? macroForDepartment(d) : '') || window.appState.macro;
            if (idNodo) {
              applyState({
                ...window.appState,
                view: 't2-n1_5',
                macro: m || window.appState.macro,
                department: d || window.appState.department,
                eje: '',
                t2Parent: idNodo,
                t2ParentView: 't2-n1',
                t2NodeId: null,
                selectedT2Node: ''
              });
              return;
            }
            selectFeature(feature, { zoom: true });
            return;
          } else if (view === 't2-n1_5') {
            selectFeature(feature, { zoom: true });
            return;
          }
          selectFeature(feature, { zoom: true });
        },
        onFeatureHover: (feature, entering, view) => {
          if (view !== 't2-n2') return;
          if (entering) {
            window.OlmoMapManager.highlightT2Siblings(feature, activeFeatures);
          } else {
            window.OlmoMapManager.clearT2SiblingHighlight();
          }
        }
      });

      activeFeatures = renderResult ? renderResult.displayFeatures : [];
      renderScopeSummary();

      if (initialNodeId && Array.isArray(activeFeatures)) {
        const matchedFeature = activeFeatures.find((f) => String(f.properties?.id_nodo || '') === initialNodeId);
        if (matchedFeature) {
          selectFeature(matchedFeature, { zoom: false, silentRouter: true });
        }
      }

      let t2ParentLayer = null;
      if ((requestedView === 't2-n1_5' || requestedView === 't2-n2') && t2ParentData) {
        const parentFeatures = requestedT2Parent
          ? t2ParentData.features.filter((feature) => String(feature.properties && feature.properties.id_nodo) === String(requestedT2Parent))
          : t2ParentData.features;
        t2ParentLayer = window.OlmoMapManager.renderT2ParentContours(parentFeatures, requestedT2Parent);
      }

      await window.OlmoMapManager.renderOverlays(requestedView, metadata);

      if ((requestedView === 't2-n1_5' || requestedView === 't2-n2') && requestedT2Parent && t2ParentLayer) {
        safeFitBounds(t2ParentLayer.getBounds(), { padding: [48, 48], maxZoom: 10, animate: false });
      } else if (renderResult && renderResult.activeLayer) {
        safeFitBounds(renderResult.activeLayer.getBounds());
      }

      renderSearchResults();
      setStatus('');
      document.title = `${VIEW_LABELS[requestedView] || requestedView} · Decisiones territoriales`;
    } catch (error) {
      if (requestId !== stateRequestId) return;
      activeData = null;
      activeFeatures = [];
      window.OlmoMapManager.clearActiveLayer();
      window.OlmoMapManager.clearOverlays();
      setStatus(apiErrorMessage(error) || 'No se pudo cargar la capa.');
    } finally {
      showBusy(false);
    }
  }

  function renderLayerMeta(view, data) {
    const nameEl = $('legend-name');
    const swatchesEl = $('legend-swatches');
    const rainfallControls = $('rainfall-controls');
    const rainfallDate = $('rainfall-date');
    const rainfallMetric = $('rainfall-metric');
    const rainfallToggle = $('chk-rainfall');
    const rainfallStatus = $('rainfall-control-status');
    const noteEl = $('legend-note');
    const sourceEl = $('legend-source');

    const rainState = rainfallState();
    const rainfallActive = isRainfallView(view) && Boolean(rainState.enabled) && window.OlmoRainfall;
    if (rainfallControls) rainfallControls.hidden = !isRainfallView(view);
    if (rainfallToggle) rainfallToggle.checked = Boolean(rainState.enabled);
    const isForecastMode = rainState.mode === 'forecast';
    const rainfallModeEl = $('rainfall-mode');
    const rainfallHorizonEl = $('rainfall-forecast-horizon');
    const rainfallForecastMetaEl = $('rainfall-forecast-meta');
    if (rainfallControls) {
      rainfallControls.querySelectorAll('[data-rainfall-observed-row]').forEach((el) => { el.hidden = isForecastMode; });
      rainfallControls.querySelectorAll('[data-rainfall-forecast-row]').forEach((el) => { el.hidden = !isForecastMode; });
    }
    if (rainfallModeEl) rainfallModeEl.value = isForecastMode ? 'forecast' : 'observed';
    if (rainfallHorizonEl) rainfallHorizonEl.value = String(rainState.forecastHorizon || 7);
    if (rainfallForecastMetaEl) {
      const fp = rainState.forecastPayload;
      rainfallForecastMetaEl.textContent = fp && fp.model_name
        ? [fp.model_name, fp.issue_date, fp.issue_cycle].filter(Boolean).join(' · ')
        : 'ECMWF / GFS (+1..+15d)';
    }
    const rainfallWindow = $('rainfall-window');
    if (rainfallDate) {
      const shown = rainState.date === 'latest' ? (rainState.resolvedDate || (rainState.payload && rainState.payload.fecha) || '') : rainState.date;
      rainfallDate.value = shown || '';
    }
    if (rainfallWindow) rainfallWindow.value = String(rainState.windowDays || 7);
    if (rainfallMetric) {
      ['zscore', 'percentile'].forEach((optVal) => {
        const opt = rainfallMetric.querySelector(`option[value="${optVal}"]`);
        if (opt) opt.disabled = isForecastMode;
      });
      rainfallMetric.value = rainState.metric || 'classification';
    }
    if (rainfallStatus) {
      rainfallStatus.textContent = !isRainfallView(view)
        ? ''
        : rainState.loading
          ? 'Consultando filas preagregadas…'
          : rainState.error
            ? `Error: ${rainState.error}`
            : rainState.enabled
              ? (view === 't2-n2' && !window.appState.t2Parent ? 'Elija un N1 o N1.5 para ver sus N2.' : 'Visualización activa.')
              : 'Visualización apagada; el mapa conserva el color territorial.';
    }
    if (nameEl) {
      nameEl.hidden = false;
      nameEl.textContent = VIEW_LABELS[view] || view;
    }

    const reg = window.OlmoLayerRegistry && window.OlmoLayerRegistry.getLayer(view);
    const legend = rainfallActive && typeof window.OlmoRainfall.legendFor === 'function'
      ? window.OlmoRainfall.legendFor(view)
      : reg && typeof reg.legendFor === 'function'
      ? reg.legendFor(data)
      : (reg && reg.legend) || { name: VIEW_LABELS[view] || view, swatches: [] };
    const swatches = legend.swatches || [];
    if (nameEl && legend.name) nameEl.textContent = legend.name;

    if (swatchesEl) {
      swatchesEl.innerHTML = swatches.map((s) => {
        const kind = s.kind || 'fill';
        const color = escapeHtml(s.color || '#cbd5e1');
        const outline = escapeHtml(s.outline || s.color || '#0f172a');
        const weight = Math.max(1, Math.min(6, Number(s.weight || 2)));
        const borderStyle = escapeHtml(s.borderStyle || 'solid');
        const symbol = kind === 'pattern'
          ? `<span class="legend-swatch-symbol legend-symbol-pattern" style="background:${color};border-color:${outline};border-style:${borderStyle}"></span>`
          : kind === 'outline'
          ? `<span class="legend-swatch-symbol legend-symbol-outline" style="border-color:${color};border-width:${weight}px"></span>`
          : kind === 'line'
            ? `<span class="legend-swatch-symbol legend-symbol-line" style="background:${color};height:${weight}px"></span>`
            : kind === 'focus'
              ? `<span class="legend-swatch-symbol legend-symbol-focus" style="background:${color};border-color:${outline}"></span>`
              : `<span class="legend-swatch-dot" style="background:${color}"></span>`;
        return `
          <span class="legend-swatch">
            ${symbol}
            <span>${escapeHtml(s.label)}</span>
          </span>
        `;
      }).join('');
    }

    if (noteEl) {
      noteEl.textContent = legend.note || (view === 't2-n1' || view === 't2-n1_5' || view === 't2-n2'
        ? 'Capa categórica por jerarquía territorial; el color no representa una magnitud.'
        : 'Capa oficial categorizada por jerarquía territorial SUNASS.');
    }
    if (sourceEl) {
      sourceEl.textContent = rainfallActive && legend.source
        ? legend.source
        : (view === 't2-n1' || view === 't2-n1_5' || view === 't2-n2')
        ? `Fuente: T-v2 · hash ${data.hash_salida ? String(data.hash_salida).slice(0, 12) : 'no disponible'} · partición ${data.particion_version ? String(data.particion_version).slice(0, 12) : 'no disponible'}.`
        : 'Fuente: Base consolidada SUNASS / MEF 2026.';
    }
  }

  function renderDepartmentOptions() {
    const selects = [$('sel-dept'), $('drawer-sel-dept')].filter(Boolean);
    if (!selects.length) return;

    const currentMacro = window.appState.macro;
    const current = window.appState.department;
    let depts = (metadata && metadata.departments) || [];

    if (currentMacro && MACRO_REGIONS[currentMacro]) {
      const allowed = MACRO_REGIONS[currentMacro];
      depts = depts.filter((d) => allowed.includes(canonicalDepartment(d)));
    }

    const html = `<option value="">Todas las regiones (${depts.length})</option>` + depts.map((department) => {
      let label = departmentLabel(department);
      return `<option value="${escapeHtml(department)}">${escapeHtml(label)}</option>`;
    }).join('');

    selects.forEach((s) => {
      s.innerHTML = html;
      s.value = canonicalDepartment(current, window.appState.macro);
    });

    if (current && !selects[0].value) window.appState.department = '';
  }

  function syncViewControls() {
    const isTrass = Boolean(window.appState.trassMode);
    const isExec = Boolean(window.appState.executive) && !isTrass;
    const mapView = $('map-view');
    const execView = $('executive-view');
    const trassView = $('trass-view');
    const execDept = $('executive-dept');
    const inputSearch = $('input-search');
    const selMacro = $('sel-macro');
    const selDept = $('sel-dept');
    const drawerSelMacro = $('drawer-sel-macro');
    const drawerSelDept = $('drawer-sel-dept');
    const drawerInputSearch = $('drawer-input-search');
    const drawerBtnModeMap = $('drawer-btn-mode-map');
    const drawerBtnExec = $('drawer-btn-executive');
    const drawerBtnTrass = $('drawer-btn-mode-trass');
    const drawerBtnReset = $('drawer-btn-reset-scope');
    const rainFreshness = $('rainfall-freshness');

    if (mapView) mapView.hidden = isExec || isTrass;
    if (execView) execView.hidden = !isExec;
    if (trassView) trassView.hidden = !isTrass;
    if (document.body) {
      document.body.classList.toggle('is-executive', isExec);
      document.body.classList.toggle('is-trass', isTrass);
    }
    if (rainFreshness) rainFreshness.hidden = Boolean(isExec || isTrass);

    let scopeLabel = 'Todas las regiones';
    if (window.appState.t2NodeId && (window.appState.view === 't2-n1_5' || window.appState.view === 't2-n2')) {
      const deptLbl = window.appState.department ? `${departmentLabel(window.appState.department)} · ` : '';
      scopeLabel = `${deptLbl}Subzona ${window.appState.t2NodeId}`;
    } else if (window.appState.t2NodeId && window.appState.view === 't2-n1') {
      const deptLbl = window.appState.department ? `${departmentLabel(window.appState.department)} · ` : '';
      scopeLabel = `${deptLbl}Zona ${window.appState.t2NodeId}`;
    } else if (window.appState.department) {
      scopeLabel = departmentLabel(window.appState.department);
    } else if (window.appState.macro) {
      scopeLabel = MACRO_LABELS[window.appState.macro] || window.appState.macro;
    }
    if (execDept) execDept.textContent = scopeLabel;

    if (inputSearch) inputSearch.value = window.appState.search;
    if (drawerInputSearch) drawerInputSearch.value = window.appState.search;

    if (selMacro) {
      selMacro.value = window.appState.macro || '';
      selMacro.closest('.scope-control')?.classList.toggle('is-filtered', Boolean(window.appState.macro));
    }
    if (drawerSelMacro) {
      drawerSelMacro.value = window.appState.macro || '';
    }

    renderDepartmentOptions();

    if (selDept) {
      selDept.value = canonicalDepartment(window.appState.department, window.appState.macro);
      selDept.closest('.scope-control')?.classList.toggle('is-filtered', Boolean(window.appState.department));
    }
    if (drawerSelDept) {
      drawerSelDept.value = canonicalDepartment(window.appState.department, window.appState.macro);
    }

    const btnBack = $('btn-back-level');
    if (btnBack) {
      btnBack.hidden = isExec || window.appState.view === 'macros';
    }

    if (isExec && window.OlmoExecutiveContext && typeof window.OlmoExecutiveContext.syncExecutiveNavBar === 'function') {
      window.OlmoExecutiveContext.syncExecutiveNavBar();
    }

    const isFiltered = Boolean(window.appState.macro || window.appState.department || window.appState.t2Parent || window.appState.view !== 'macros');
    const btnReset = $('btn-reset-scope');
    if (btnReset) {
      btnReset.hidden = !isFiltered;
    }
    if (drawerBtnReset) {
      drawerBtnReset.hidden = !isFiltered;
    }

    document.querySelectorAll('.view-tab').forEach((tab) => {
      const active = tab.dataset.view === window.appState.view;
      tab.classList.toggle('is-active', active);
      tab.setAttribute('aria-selected', active ? 'true' : 'false');
    });

    const btnModeMap = $('btn-mode-map');
    const btnExec = $('btn-executive');
    const btnTrass = $('btn-mode-trass');
    if (btnModeMap) {
      btnModeMap.classList.toggle('is-active', !isExec && !isTrass);
      btnModeMap.setAttribute('aria-pressed', !isExec && !isTrass ? 'true' : 'false');
    }
    if (btnExec) {
      btnExec.classList.toggle('is-active', isExec);
      btnExec.setAttribute('aria-pressed', isExec ? 'true' : 'false');
    }
    if (btnTrass) {
      btnTrass.classList.toggle('is-active', isTrass);
      btnTrass.setAttribute('aria-pressed', isTrass ? 'true' : 'false');
    }
    if (drawerBtnModeMap) {
      drawerBtnModeMap.classList.toggle('is-active', !isExec && !isTrass);
      drawerBtnModeMap.setAttribute('aria-pressed', !isExec && !isTrass ? 'true' : 'false');
    }
    if (drawerBtnExec) {
      drawerBtnExec.classList.toggle('is-active', isExec);
      drawerBtnExec.setAttribute('aria-pressed', isExec ? 'true' : 'false');
    }
    if (drawerBtnTrass) {
      drawerBtnTrass.classList.toggle('is-active', isTrass);
      drawerBtnTrass.setAttribute('aria-pressed', isTrass ? 'true' : 'false');
    }

    if (!isExec && !isTrass && window.OlmoMapManager) {
      window.OlmoMapManager.invalidateSize();
    }
  }

  const normalizeSearchText = normalizeText;

  function searchableText(props) {
    return normalizeSearchText(Object.values(props || {}).join(' '));
  }

  let globalRemoteSearchSeq = 0;
  let t2SearchIndex = null;
  let t2SearchIndexPromise = null;

  async function ensureT2SearchIndex() {
    if (t2SearchIndex) return t2SearchIndex;
    if (t2SearchIndexPromise) return t2SearchIndexPromise;
    t2SearchIndexPromise = apiFetch('/api/olmoearth/search-index/', {
      key: `t2-search-index-${API_VERSION}`,
      ttl: 600000
    }).then((payload) => {
      const items = Array.isArray(payload)
        ? payload
        : (payload && (payload.items || payload.nodes || payload.results)) || [];
      const entries = [];
      items.forEach((item) => {
        if (!item) return;
        const nodeId = String(item.id_nodo || '').trim();
        if (!nodeId) return;
        const rawLevel = String(item.nivel || '').toLowerCase();
        const view = rawLevel === 'n1_5' || rawLevel === 't2-n1_5' ? 't2-n1_5' : 't2-n1';
        const kindLabel = view === 't2-n1_5' ? 'Subzona' : 'Zona';
        const dept = canonicalDepartment(item.departamento || item.unidad || '');
        const macro = item.macro || macroForDepartment(dept);
        const parent = view === 't2-n1_5' ? String(item.n1_canonico || item.padre || '') : '';
        const { ordinal } = splitNodeId(nodeId);
        const nombre = String(item.nombre || item.name || '').trim();
        const title = nombre
          ? `${departmentLabel(dept)} · ${nombre}`
          : `${departmentLabel(dept)} · ${kindLabel} ${ordinal}`;
        const subtitle = `${nodeId} · ${fmt.format(Number(item.n_ccpp || 0))} CCPP`;
        entries.push({
          kind: 't2-node',
          badge: view === 't2-n1_5' ? 'Subzona N1.5' : 'Zona N1',
          title,
          subtitle,
          view,
          nodeId,
          parent,
          parentView: view === 't2-n1_5' ? 't2-n1' : '',
          department: dept,
          macro,
          searchText: normalizeSearchText(`${nodeId} ${nombre} ${title} ${dept} ${kindLabel} ${ordinal}`)
        });
      });
      t2SearchIndex = entries;
      return entries;
    }).catch(() => {
      t2SearchIndexPromise = null;
      return [];
    });
    return t2SearchIndexPromise;
  }

  async function renderSearchResults() {
    const rawQuery = (window.appState.search || '').trim();
    const query = normalizeSearchText(rawQuery);
    const root = $('search-results');
    if (!root) return;

    if (!query) {
      root.hidden = true;
      if (currentSelectedFeature) {
        $('panel-empty').hidden = true;
        $('feature-detail').hidden = false;
      } else {
        clearDetail();
      }
      return;
    }

    if (window.appState.executive) {
      renderExecutiveTab(window.appState.executiveTab);
      return;
    }

    const currentMatches = (activeData && activeData.features || [])
      .filter((feature) => searchableText(feature.properties).includes(query))
      .slice(0, 15)
      .map((feature) => ({
        kind: 'current',
        badge: 'Capa activa',
        title: featureTitle(feature, window.appState.view),
        subtitle: featureSubtitle(feature, window.appState.view),
        feature
      }));

    const crossMatches = [];
    if (metadata) {
      Object.entries(MACRO_REGIONS).forEach(([macro, depts]) => {
        if (normalizeSearchText(macro).includes(query) || normalizeSearchText(MACRO_LABELS[macro] || '').includes(query)) {
          crossMatches.push({
            kind: 'macro',
            badge: 'Macroregión',
            title: MACRO_LABELS[macro] || macro,
            subtitle: `${depts.length} departamentos oficiales`,
            macro
          });
        }
      });

      const summaries = metadata.unit_summaries || [];
      summaries.forEach((u) => {
        if (u.departamento && normalizeSearchText(u.departamento).includes(query)) {
          crossMatches.push({
            kind: 'unit',
            badge: 'Departamento',
            title: departmentLabel(u.departamento),
            subtitle: `${fmt.format(u.distritos || 0)} distritos · jerarquía institucional N1/N1.5`,
            department: u.departamento,
            macro: macroForDepartment(u.departamento)
          });
        }
      });
    }

    const currentNodeIds = new Set(
      currentMatches.map((m) => String(m.feature?.properties?.id_nodo || '')).filter(Boolean)
    );
    const getT2Matches = () => {
      if (!t2SearchIndex || query.length < 2) return [];
      return t2SearchIndex
        .filter((item) => !currentNodeIds.has(item.nodeId) && item.searchText.includes(query))
        .slice(0, 10);
    };

    let allResults = [...currentMatches, ...getT2Matches(), ...crossMatches.slice(0, 15)];

    const panelEmpty = $('panel-empty');
    const featureDetail = $('feature-detail');
    const btnClose = $('btn-close-panel');

    if (panelEmpty) panelEmpty.hidden = true;
    if (featureDetail) featureDetail.hidden = true;
    if (btnClose) btnClose.hidden = true;
    const detailPanel = $('detail-panel');
    if (detailPanel) detailPanel.classList.add('has-detail', 'is-expanded');

    function renderResultsList(items, isSearching) {
      root.hidden = false;
      root._results = items;
      root.innerHTML = `
        <div class="search-heading">
          <h3>Resultados de búsqueda</h3>
          <span class="search-count">${fmt.format(items.length)} coincidencias${isSearching ? ' (buscando…)' : ''}</span>
        </div>
        ${items.length ? items.map((item, index) => `
          <button class="result-button" type="button" data-result-index="${index}">
            <div class="result-badge-row">
              <span class="result-title">${escapeHtml(item.title)}</span>
              <span class="result-badge ${item.badgeClass || ''}">${escapeHtml(item.badge)}</span>
            </div>
            <span class="result-subtitle">${escapeHtml(item.subtitle)}</span>
          </button>
        `).join('') : `<p class="result-subtitle">${isSearching ? 'Buscando en zonas N1/N1.5, centros poblados (INEI) y proyectos de inversión (CUI)…' : '0 coincidencias en unidades territoriales, centros poblados ni proyectos CUI.'}</p>`}
      `;
    }

    renderResultsList(allResults, query.length >= 2);

    if (query.length >= 2) {
      const searchSeq = ++globalRemoteSearchSeq;
      try {
        const remoteTasks = [
          !t2SearchIndex ? ensureT2SearchIndex() : Promise.resolve(t2SearchIndex),
          query.length >= 3 ? apiFetch(`/api/centros-poblados/?search=${encodeURIComponent(rawQuery)}&limit=6`) : Promise.resolve(null),
          query.length >= 3 ? apiFetch(`/api/proyectos/?search=${encodeURIComponent(rawQuery)}&limit=6`) : Promise.resolve(null)
        ];
        const [, ccppRes, proyRes] = await Promise.allSettled(remoteTasks);

        if (searchSeq !== globalRemoteSearchSeq || normalizeSearchText(window.appState.search || '') !== query) return;

        allResults = [...currentMatches, ...getT2Matches(), ...crossMatches.slice(0, 15)];

        const ccppMatches = [];
        if (ccppRes.status === 'fulfilled' && ccppRes.value && Array.isArray(ccppRes.value.results)) {
          ccppRes.value.results.forEach((cp) => {
            const loc = [cp.departamento?.name, cp.provincia?.name, cp.distrito?.name].filter(Boolean).join(' · ');
            const pob = cp.poblacion != null ? `${fmt.format(cp.poblacion)} hab.` : 'pob. sin dato';
            ccppMatches.push({
              kind: 'ccpp',
              badge: 'Centro Poblado (INEI)',
              badgeClass: 'badge-ccpp',
              title: cp.nombre || cp.codigo_inei,
              subtitle: `Código INEI: ${cp.codigo_inei} · ${loc} · ${pob}`,
              codigoInei: cp.codigo_inei,
              lat: cp.latitud,
              lon: cp.longitud
            });
          });
        }

        const proyMatches = [];
        if (proyRes.status === 'fulfilled' && proyRes.value && Array.isArray(proyRes.value.results)) {
          proyRes.value.results.forEach((p) => {
            const cui = p.codigo_inversion || p.cui;
            const estado = p.estado ? `Estado: ${p.estado}` : '';
            const costo = p.costo_actualizado != null ? `S/ ${fmt.format(Math.round(p.costo_actualizado))}` : '';
            proyMatches.push({
              kind: 'cui',
              badge: 'Proyecto MEF (CUI)',
              badgeClass: 'badge-cui',
              title: `CUI ${cui}: ${p.nombre || 'Sin nombre'}`,
              subtitle: [estado, costo, p.departamento, p.distrito].filter(Boolean).join(' · '),
              cui: String(cui)
            });
          });
        }

        const combined = [...allResults, ...ccppMatches, ...proyMatches];
        renderResultsList(combined, false);
      } catch {
        if (searchSeq === globalRemoteSearchSeq) {
          renderResultsList(allResults, false);
        }
      }
    }
  }

  window.openProject360 = async function openProject360(cui) {
    const dialog = $('entity-360-dialog');
    const body = $('entity-360-body');
    if (!dialog || !body) return;

    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.hidden = false;

    body.innerHTML = `
      <div style="text-align:center;padding:40px 20px;">
        <div class="map-loading-spinner" style="margin:0 auto 12px;"></div>
        <p style="font-weight:600;color:var(--app-ink);">Consultando Ficha 360° del Proyecto CUI ${escapeHtml(cui)}…</p>
        <p style="font-size:0.8rem;color:var(--app-muted);">Conectando con Banco de Inversiones MEF y Sistema de Seguimiento de Inversiones (SSI)</p>
      </div>
    `;

    try {
      const [projData, ssiData] = await Promise.allSettled([
        apiFetch(`/api/proyectos/${encodeURIComponent(cui)}/`),
        apiFetch(`/api/proyectos/${encodeURIComponent(cui)}/ssi/`)
      ]);

      const project = projData.status === 'fulfilled' ? projData.value : null;
      const ssi = ssiData.status === 'fulfilled' ? ssiData.value : {};

      if (!project) {
        body.innerHTML = `
          <div style="padding:30px;text-align:center;">
            <p style="color:#b91c1c;font-weight:700;">No se encontró información para el CUI ${escapeHtml(cui)}</p>
            <p style="color:var(--app-muted);font-size:0.85rem;">Es posible que el proyecto no pertenezca a la cartera de agua y saneamiento o esté inactivo.</p>
          </div>
        `;
        return;
      }

      const op = project.operador || {};
      const mef = project.mef || {};
      const fechas = project.fechas || mef.fechas || {};
      const ccpps = Array.isArray(project.centros_poblados) ? project.centros_poblados : [];
      const vinculos = Array.isArray(project.vinculos) ? project.vinculos : [];
      const nodosT2 = Array.isArray(project.nodos_t2) ? project.nodos_t2 : [];
      const fmtDate = (val) => val ? String(val).slice(0, 10) : 'Sin dato';

      const pimVal = project.presupuesto_planificado ?? project.pim_anio_actual ?? mef.pim_anio_actual;
      const devengadoVal = project.presupuesto_ejecutado ?? mef.devengado_acumulado;
      const beneficiariosVal = mef.beneficiarios_declarados ?? project.beneficiarios_declarados;
      const avanceFisicoVal = mef.avance_fisico ?? project.avance_fisico;
      const montoViableVal = mef.monto_viable ?? project.monto_viable;

      const isClosed = project.registro_cierre === 'CERRADO' || ssi.registro_cierre === 'SI';
      const estadoBadge = isClosed ? 'Cerrado (registro F9)' : (ssi.situacion_ssi || project.estado || 'En ejecución');
      const ubicacion = [project.departamento, project.provincia, project.distrito].filter(Boolean).join(' › ') || 'Nacional / Sin dato';
      const costoActNum = hasValidNumber(project.costo_actualizado) ? Number(project.costo_actualizado) : null;
      const devengadoNum = hasValidNumber(devengadoVal) ? Number(devengadoVal) : null;
      const avanceFinancieroVal = hasValidNumber(project.avance_ejecucion)
        ? project.avance_ejecucion
        : (hasValidNumber(project.porcentaje_ejecucion_financiera)
          ? project.porcentaje_ejecucion_financiera
          : (costoActNum && costoActNum > 0 && devengadoNum !== null ? (devengadoNum / costoActNum) * 100 : null));

      body.innerHTML = `
        <div class="ficha-360-container">
          <div class="ficha-header-block" style="margin-bottom:16px;border-bottom:1px solid var(--c-border);padding-bottom:12px;">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;margin-bottom:6px;">
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                <span class="badge-cui" style="background:var(--app-brand);color:#fff;padding:2px 8px;border-radius:4px;font-weight:700;font-size:0.82rem;">CUI ${escapeHtml(project.codigo_inversion)}</span>
                <span style="background:var(--c-surface-subtle);color:var(--app-ink);border:1px solid var(--c-border);padding:2px 8px;border-radius:4px;font-size:0.75rem;font-weight:600;">${escapeHtml(estadoBadge)}</span>
                <span style="background:var(--c-success-100);color:var(--c-success-700);padding:2px 8px;border-radius:4px;font-size:0.75rem;font-weight:600;">${escapeHtml(op.tipo_display || op.label || 'Prestador de Saneamiento')}</span>
              </div>
              <button type="button" class="button button-secondary" data-project360-locate style="font-size:0.75rem;padding:4px 10px;cursor:pointer;">📍 Ubicar en el mapa</button>
            </div>
            <h3 style="margin:4px 0 6px;font-size:1.1rem;font-weight:800;color:var(--app-navy);line-height:1.35;">${escapeHtml(project.nombre)}</h3>
            <p style="margin:0;font-size:0.82rem;color:var(--app-muted);">📍 ${escapeHtml(ubicacion)} · Función: ${escapeHtml(project.funcion || 'Saneamiento')}</p>
          </div>

          <div class="ficha-kpi-grid" style="display:grid;grid-template-columns:repeat(auto-fit, minmax(130px, 1fr));gap:10px;margin-bottom:18px;">
            <div class="kpi-box" style="background:var(--c-surface-subtle);padding:8px 12px;border-radius:8px;border:1px solid var(--c-border);">
              <span style="display:block;font-size:0.7rem;color:var(--app-muted);font-weight:600;">Costo Actualizado</span>
              <span style="display:block;font-size:1.05rem;font-weight:800;color:var(--app-brand);">${fmtMoney(project.costo_actualizado)}</span>
            </div>
            <div class="kpi-box" style="background:var(--c-surface-subtle);padding:8px 12px;border-radius:8px;border:1px solid var(--c-border);">
              <span style="display:block;font-size:0.7rem;color:var(--app-muted);font-weight:600;">PIM Actual</span>
              <span style="display:block;font-size:1.05rem;font-weight:800;color:var(--app-navy);">${fmtMoney(pimVal)}</span>
            </div>
            <div class="kpi-box" style="background:var(--c-surface-subtle);padding:8px 12px;border-radius:8px;border:1px solid var(--c-border);">
              <span style="display:block;font-size:0.7rem;color:var(--app-muted);font-weight:600;">Devengado Acumulado</span>
              <span style="display:block;font-size:1.05rem;font-weight:800;color:var(--c-success-700);">${fmtMoney(devengadoVal)}</span>
            </div>
            <div class="kpi-box" style="background:var(--c-surface-subtle);padding:8px 12px;border-radius:8px;border:1px solid var(--c-border);">
              <span style="display:block;font-size:0.7rem;color:var(--app-muted);font-weight:600;">Avance Financiero</span>
              <span style="display:block;font-size:1.05rem;font-weight:800;color:var(--app-brand);">${fmtPct(avanceFinancieroVal)}</span>
            </div>
            <div class="kpi-box" style="background:var(--c-surface-subtle);padding:8px 12px;border-radius:8px;border:1px solid var(--c-border);">
              <span style="display:block;font-size:0.7rem;color:var(--app-muted);font-weight:600;">Avance Físico</span>
              <span style="display:block;font-size:1.05rem;font-weight:800;color:var(--c-success-700);">${fmtPct(avanceFisicoVal)}</span>
            </div>
            <div class="kpi-box" style="background:var(--c-surface-subtle);padding:8px 12px;border-radius:8px;border:1px solid var(--c-border);">
              <span style="display:block;font-size:0.7rem;color:var(--app-muted);font-weight:600;">Beneficiarios Declarados</span>
              <span style="display:block;font-size:1.05rem;font-weight:800;color:var(--app-navy);">${fmtNumber(beneficiariosVal)}</span>
            </div>
          </div>

          <div class="ficha-detail-section" style="background:#fff;border:1px solid #e2e8f0;border-radius:8px;padding:14px;margin-bottom:4px;">
            <h4 style="margin:0 0 8px;font-size:0.85rem;font-weight:700;color:#10233f;">Operador, Viabilidad y Cronograma (D.L. 1280 / MEF)</h4>
            <div class="ficha-meta-grid" style="font-size:0.78rem;">
              <div><strong>Prestador:</strong> ${escapeHtml(op.nombre_prestador || op.label || project.entidad || 'Sin dato')}</div>
              <div><strong>Entidad Ejecutora:</strong> ${escapeHtml(op.entidad_ejecutora || project.entidad_ejecutora_mef || project.entidad || 'Sin dato')}</div>
              <div><strong>Modalidad de Ejecución:</strong> ${escapeHtml(op.modalidad_ejecucion || ssi.modalidad_ejecucion || 'No declarada')}</div>
              <div><strong>Monto Viable:</strong> ${escapeHtml(fmtMoney(montoViableVal))}</div>
              <div><strong>Viabilidad:</strong> ${escapeHtml(fmtDate(fechas.viabilidad))}</div>
              <div><strong>Inicio / Fin Ejecución:</strong> ${escapeHtml(fmtDate(fechas.inicio_ejecucion))} → ${escapeHtml(fmtDate(fechas.fin_ejecucion))}</div>
              ${nodosT2.length ? `<div><strong>Nodos T2:</strong> ${escapeHtml(nodosT2.map((n) => n.id_nodo || n).join(', '))}</div>` : ''}
              <div><strong>Ficha SSI MEF:</strong> <a href="${escapeHtml(project.ssi_url)}" target="_blank" rel="noopener noreferrer" style="color:#0284c7;font-weight:600;">Ver SSI Oficial ↗</a></div>
            </div>
          </div>

          <div class="ficha-vinculos-section">
            <h4 style="margin:0 0 8px;font-size:0.85rem;font-weight:700;color:#10233f;">Centros Poblados Vinculados (${fmt.format(vinculos.length || ccpps.length)})</h4>
            ${(vinculos.length || ccpps.length) ? `
              <div style="overflow-x:auto;max-height:220px;overflow-y:auto;border:1px solid #e2e8f0;border-radius:6px;">
                <table style="width:100%;border-collapse:collapse;font-size:0.76rem;text-align:left;">
                  <thead style="background:#f8fafc;position:sticky;top:0;border-bottom:1px solid #cbd5e1;">
                    <tr>
                      <th style="padding:6px 8px;">Centro Poblado</th>
                      <th style="padding:6px 8px;">Código INEI</th>
                      <th style="padding:6px 8px;">Evidencia</th>
                      <th style="padding:6px 8px;">Población</th>
                      <th style="padding:6px 8px;text-align:right;">Acción</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${(vinculos.length ? vinculos : ccpps).map((cp) => {
                      const inei = cp.codigo_inei || cp.codigo;
                      const nombre = cp.nombre || cp.nombre_cp || 'Sin nombre';
                      const nivel = cp.nivel_evidencia || 'C';
                      const etiqueta = cp.etiqueta_evidencia || 'Vínculo territorial';
                      const pob = cp.poblacion != null ? `${fmt.format(cp.poblacion)} hab.` : '—';
                      return `
                        <tr style="border-bottom:1px solid #f1f5f9;">
                          <td style="padding:6px 8px;font-weight:600;">${escapeHtml(nombre)}</td>
                          <td style="padding:6px 8px;font-family:monospace;">${escapeHtml(inei)}</td>
                          <td style="padding:6px 8px;"><span class="chip-evidencia" style="background:${nivel === 'A' ? '#ecfdf5;color:#065f46' : '#fef3c7;color:#92400e'};padding:1px 6px;border-radius:4px;font-size:0.7rem;font-weight:700;">Nivel ${escapeHtml(nivel)}</span> <span style="font-size:0.68rem;color:var(--app-muted);">${escapeHtml(etiqueta)}</span></td>
                          <td style="padding:6px 8px;">${escapeHtml(pob)}</td>
                          <td style="padding:6px 8px;text-align:right;">
                            <button type="button" class="button button-secondary" style="font-size:0.72rem;padding:2px 6px;" data-open-ccpp-360="${escapeHtml(inei)}">Ver CCPP 360°</button>
                          </td>
                        </tr>
                      `;
                    }).join('')}
                  </tbody>
                </table>
              </div>
            ` : '<p style="font-size:0.8rem;color:var(--app-muted);margin:4px 0;">No registra centros poblados vinculados en el modelo espacial.</p>'}
          </div>
          <div class="forecast-strip-slot" data-ficha360-rainfall-forecast style="margin-top:12px;"></div>
        </div>
      `;
      const f360FcstSlot = body.querySelector('[data-ficha360-rainfall-forecast]');
      const f360T2Node = nodosT2.find((n) => n && (n.n1_5_id || n.n1_id || n.id_nodo));
      const f360NodeId = f360T2Node ? String(f360T2Node.n1_5_id || f360T2Node.id_nodo || f360T2Node.n1_id || '') : '';
      const f360Level = f360NodeId.includes('.') ? 't2-n1_5' : 't2-n1';
      if (f360FcstSlot && f360NodeId) {
        apiFetch(`/api/v1/olmoearth/metrics/rainfall/forecast/?level=${encodeURIComponent(f360Level)}&node_id=${encodeURIComponent(f360NodeId)}`, { key: `f360-fcst-${f360Level}-${f360NodeId}`, ttl: 300000 })
          .then((fcst) => {
            if (body.contains(f360FcstSlot)) {
              f360FcstSlot.innerHTML = renderRainfallForecastStrip(fcst, f360NodeId);
            }
          })
          .catch(() => {});
      }
      const locateBtn = body.querySelector('[data-project360-locate]');
      if (locateBtn) {
        locateBtn.addEventListener('click', async () => {
          if (typeof dialog.close === 'function') dialog.close();
          else dialog.hidden = true;
          const dept = canonicalDepartment(project.departamento || '');
          const macro = dept ? macroForDepartment(dept) : window.appState.macro;
          const firstN15 = nodosT2.find((n) => n.n1_5_id || String(n.id_nodo || n).includes('.'));
          const targetNode = firstN15 ? String(firstN15.n1_5_id || firstN15.id_nodo || firstN15) : '';
          await applyState({
            ...window.appState,
            executive: false,
            department: dept || window.appState.department,
            macro: macro || window.appState.macro,
            view: targetNode ? 't2-n1_5' : (dept ? 't2-n1' : window.appState.view),
            t2Parent: targetNode ? targetNode.split('.')[0] : '',
            t2ParentView: targetNode ? 't2-n1' : '',
            t2NodeId: targetNode,
            selectedT2Node: targetNode
          });
          if (hasValidNumber(project.latitud) && hasValidNumber(project.longitud) && map) {
            map.flyTo([Number(project.latitud), Number(project.longitud)], 12, { duration: 1.0 });
          }
        });
      }
    } catch (err) {
      body.innerHTML = `
        <div style="padding:20px;text-align:center;color:#b91c1c;">
          <p><strong>Error al consultar la Ficha 360°:</strong> ${escapeHtml(err.message || String(err))}</p>
        </div>
      `;
    }
  };

  window.openCcpp360 = async function openCcpp360(codigoInei) {
    const dialog = $('entity-360-dialog');
    const body = $('entity-360-body');
    if (!dialog || !body) return;

    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.hidden = false;

    body.innerHTML = `
      <div style="text-align:center;padding:40px 20px;">
        <div class="map-loading-spinner" style="margin:0 auto 12px;"></div>
        <p style="font-weight:600;color:var(--app-ink);">Consultando Ficha Censal 360° del Centro Poblado ${escapeHtml(codigoInei)}…</p>
        <p style="font-size:0.8rem;color:var(--app-muted);">Recuperando Censo Nacional INEI 2017, priorización SUNASS y cartera de obras vinculadas</p>
      </div>
    `;

    try {
      const [cpRes, priorRes] = await Promise.allSettled([
        apiFetch(`/api/centros-poblados/${encodeURIComponent(codigoInei)}/`),
        apiFetch(`/api/centros-poblados/${encodeURIComponent(codigoInei)}/prioridad/`)
      ]);

      const cp = cpRes.status === 'fulfilled' ? cpRes.value : null;
      const prior = priorRes.status === 'fulfilled' ? priorRes.value : {};

      if (!cp) {
        body.innerHTML = `
          <div style="padding:30px;text-align:center;">
            <p style="color:#b91c1c;font-weight:700;">No se encontró información para el Centro Poblado ${escapeHtml(codigoInei)}</p>
          </div>
        `;
        return;
      }

      const c = cp.censo_2017 || {};
      const op = cp.operador || {};
      const t2 = cp.t2_assignment || {};
      const vinculos = Array.isArray(cp.vinculos) ? cp.vinculos : [];
      const ubicacion = [cp.departamento?.name, cp.provincia?.name, cp.distrito?.name].filter(Boolean).join(' › ') || 'Sin dato distrital';
      const pobCensada = c.poblacion_censada ?? cp.poblacion;
      const totalViviendas = cp.viviendas ?? c.total_viviendas;
      const vivOcupadas = c.viviendas_ocupantes_presentes ?? c.viviendas_particulares_ocupadas ?? cp.viviendas;
      const fmtVal = (val, suffix = '') => hasValidNumber(val) ? `${fmt.format(Number(val))}${suffix}` : 'Sin dato';
      const urgenciaLabel = prior.urgencia || prior.urgency_label || prior.urgency || 'Media';
      const t2Badges = [
        t2.n1_id ? `N1: ${t2.n1_id}` : '',
        t2.n1_5_id ? `N1.5: ${t2.n1_5_id}` : '',
        t2.n2_id ? `N2: ${t2.n2_id}` : ''
      ].filter(Boolean);

      function renderCensoMetric(label, pct, base, desc) {
        const hasBase = base !== null && base !== undefined && Number.isFinite(Number(base));
        const baseNum = hasBase ? Number(base) : null;
        const hasPct = pct !== null && pct !== undefined && Number.isFinite(Number(pct));
        const isSmallSample = hasBase && baseNum < 30;

        let valDisplay = '';
        let noteDisplay = '';

        if (!hasPct) {
          valDisplay = '<span style="color:#64748b;font-weight:600;">Sin dato</span>';
          noteDisplay = hasBase && baseNum === 0
            ? '<span style="color:#94a3b8;font-size:0.68rem;">Sin viviendas respondientes</span>'
            : '<span style="color:#94a3b8;font-size:0.68rem;">No informado en censo</span>';
        } else {
          valDisplay = `<span style="font-weight:800;font-size:1.1rem;color:#10233f;">${Number(pct).toFixed(1)}%</span>`;
          if (isSmallSample) {
            noteDisplay = `<span style="background:#fef3c7;color:#92400e;padding:1px 6px;border-radius:4px;font-size:0.66rem;font-weight:700;">Muestra reducida (n = ${baseNum})</span>`;
          } else {
            noteDisplay = `<span style="color:var(--app-muted);font-size:0.68rem;">n = ${fmt.format(baseNum)} viviendas</span>`;
          }
        }

        return `
          <div class="censo-ind-card" style="background:#fff;border:1px solid #e2e8f0;border-radius:8px;padding:10px;">
            <div style="display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:4px;">
              <span style="font-size:0.75rem;font-weight:700;color:var(--app-ink);">${escapeHtml(label)}</span>
              ${valDisplay}
            </div>
            <div style="margin-bottom:4px;">${noteDisplay}</div>
            <p style="margin:0;font-size:0.68rem;color:var(--app-muted);line-height:1.3;">${escapeHtml(desc)}</p>
          </div>
        `;
      }

      body.innerHTML = `
        <div class="ficha-360-container">
          <div class="ficha-header-block" style="margin-bottom:16px;border-bottom:1px solid #e2e8f0;padding-bottom:12px;">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;margin-bottom:6px;">
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                <span class="badge-ccpp" style="background:#0f766e;color:#fff;padding:2px 8px;border-radius:4px;font-weight:700;font-size:0.82rem;">INEI ${escapeHtml(cp.codigo_inei)}</span>
                <span style="background:#f1f5f9;color:#334155;padding:2px 8px;border-radius:4px;font-size:0.75rem;font-weight:600;">${escapeHtml(cp.tipo || op.ambito || 'Ámbito')}</span>
                ${prior.score != null ? `<span style="background:#fef3c7;color:#78350f;padding:2px 8px;border-radius:4px;font-size:0.75rem;font-weight:700;">Urgencia: ${escapeHtml(urgenciaLabel)} (${Number(prior.score).toFixed(1)})</span>` : ''}
              </div>
              <button type="button" class="button button-secondary" data-ccpp360-map style="font-size:0.75rem;padding:4px 10px;cursor:pointer;">📍 Ubicar en el mapa</button>
            </div>
            <h3 style="margin:4px 0 6px;font-size:1.15rem;font-weight:800;color:#10233f;line-height:1.35;">${escapeHtml(cp.nombre)}</h3>
            <p style="margin:0;font-size:0.82rem;color:var(--app-muted);">📍 ${escapeHtml(ubicacion)}${cp.cuenca?.nombre ? ` · Cuenca: ${escapeHtml(cp.cuenca.nombre)}` : ''}</p>
            ${t2Badges.length ? `<p style="margin:4px 0 0;font-size:0.75rem;color:#0f172a;"><strong>Territorio T2:</strong> ${escapeHtml(t2Badges.join(' · '))}</p>` : ''}
          </div>

          <div class="ficha-demografia-grid" style="background:#f8fafc;padding:12px;border-radius:8px;border:1px solid #e2e8f0;">
            <div>
              <span style="display:block;font-size:0.7rem;color:var(--app-muted);font-weight:600;">Población Censada</span>
              <span style="display:block;font-size:1.1rem;font-weight:800;color:#0369a1;">${escapeHtml(fmtVal(pobCensada, ' hab.'))}</span>
            </div>
            <div>
              <span style="display:block;font-size:0.7rem;color:var(--app-muted);font-weight:600;">Total Viviendas</span>
              <span style="display:block;font-size:1.1rem;font-weight:800;color:#10233f;">${escapeHtml(fmtVal(totalViviendas))}</span>
            </div>
            <div>
              <span style="display:block;font-size:0.7rem;color:var(--app-muted);font-weight:600;">Viviendas Ocupadas (n)</span>
              <span style="display:block;font-size:1.1rem;font-weight:800;color:#166534;">${escapeHtml(fmtVal(vivOcupadas))}</span>
            </div>
          </div>

          <div class="ficha-detail-section" style="background:#fff;border:1px solid #e2e8f0;border-radius:8px;padding:14px;">
            <h4 style="margin:0 0 8px;font-size:0.85rem;font-weight:700;color:#10233f;">Prestador y Gestión (D.L. 1280)</h4>
            <div class="ficha-meta-grid" style="font-size:0.78rem;">
              <div><strong>Prestador:</strong> ${escapeHtml(op.nombre_prestador || op.label || 'Sin dato')}</div>
              <div><strong>Tipo:</strong> ${escapeHtml(op.tipo_display || op.tipo_prestador || 'Sin dato')}</div>
              <div><strong>Mecanismo OyM:</strong> ${escapeHtml(op.mecanismo_oym || 'Sin dato')}</div>
              <div><strong>Supervisión:</strong> ${escapeHtml(op.supervision || 'SUNASS / ATM')}</div>
            </div>
          </div>

          <div>
            <h4 style="margin:0 0 8px;font-size:0.85rem;font-weight:700;color:#10233f;">Indicadores de Acceso y Brechas (Censo INEI 2017)</h4>
            <div class="ficha-censo-grid">
            ${renderCensoMetric('Agua por red pública', c.agua_red_publica_pct, c.viviendas_agua_respuesta, 'Viviendas conectadas a red pública dentro o fuera del lote.')}
            ${renderCensoMetric('Continuidad de agua 24h', c.agua_servicio_diario_pct, c.viviendas_continuidad_respuesta, 'Viviendas con agua continua todos los días de la semana.')}
            ${renderCensoMetric('Alcantarillado / Red', c.desague_red_publica_pct, c.viviendas_saneamiento_respuesta, 'Viviendas con desagüe conectado a red pública de alcantarillado.')}
            ${renderCensoMetric('Necesidades Básicas (NBI)', c.nbi_poblacion_al_menos_una_pct, c.poblacion_censada, 'Población con al menos 1 necesidad básica insatisfecha.')}
            </div>
          </div>

          <div class="ficha-vinculos-section">
          <h4 style="margin:0 0 8px;font-size:0.85rem;font-weight:700;color:#10233f;">Proyectos de Inversión Vinculados (${fmt.format(vinculos.length)})</h4>
          ${vinculos.length ? `
            <div style="overflow-x:auto;max-height:220px;overflow-y:auto;border:1px solid #e2e8f0;border-radius:6px;">
              <table style="width:100%;border-collapse:collapse;font-size:0.76rem;text-align:left;">
                <thead style="background:#f8fafc;position:sticky;top:0;border-bottom:1px solid #cbd5e1;">
                  <tr>
                    <th style="padding:6px 8px;">CUI</th>
                    <th style="padding:6px 8px;">Proyecto</th>
                    <th style="padding:6px 8px;">Evidencia</th>
                    <th style="padding:6px 8px;">Costo Actualizado</th>
                    <th style="padding:6px 8px;text-align:right;">Acción</th>
                  </tr>
                </thead>
                <tbody>
                  ${vinculos.map((v) => {
                    const cui = v.codigo || v.cui || v.codigo_inversion;
                    const costo = v.costo_actualizado != null ? `S/ ${new Intl.NumberFormat('es-PE', { maximumFractionDigits: 0 }).format(v.costo_actualizado)}` : 'Sin dato';
                    const nivel = v.nivel_evidencia || 'C';
                    const etiqueta = v.etiqueta_evidencia || 'Vínculo territorial';
                    return `
                      <tr style="border-bottom:1px solid #f1f5f9;">
                        <td style="padding:6px 8px;font-family:monospace;font-weight:700;color:#0284c7;">${escapeHtml(cui)}</td>
                        <td style="padding:6px 8px;font-weight:600;">${escapeHtml(v.nombre || v.nombre_obra || 'Sin nombre')}</td>
                        <td style="padding:6px 8px;"><span class="chip-evidencia" style="background:${nivel === 'A' ? '#ecfdf5;color:#065f46' : '#fef3c7;color:#92400e'};padding:1px 6px;border-radius:4px;font-size:0.7rem;font-weight:700;">Nivel ${escapeHtml(nivel)}</span> <span style="font-size:0.68rem;color:var(--app-muted);">${escapeHtml(etiqueta)}</span></td>
                        <td style="padding:6px 8px;">${escapeHtml(costo)}</td>
                        <td style="padding:6px 8px;text-align:right;">
                          <button type="button" class="button button-secondary" style="font-size:0.72rem;padding:2px 6px;" data-open-cui-360="${escapeHtml(cui)}">Ver Ficha 360°</button>
                        </td>
                      </tr>
                    `;
                  }).join('')}
                </tbody>
              </table>
            </div>
          ` : '<p style="font-size:0.8rem;color:var(--app-muted);margin:4px 0;">No registra inversiones vinculadas en la base del MEF.</p>'}
          </div>
          <div class="forecast-strip-slot" data-ficha360-rainfall-forecast style="margin-top:12px;"></div>
        </div>
      `;
      const ccppFcstSlot = body.querySelector('[data-ficha360-rainfall-forecast]');
      const ccppNodeId = String(t2.n1_5_id || t2.n1_id || '').trim();
      const ccppLevel = t2.n1_5_id ? 't2-n1_5' : 't2-n1';
      if (ccppFcstSlot && ccppNodeId) {
        apiFetch(`/api/v1/olmoearth/metrics/rainfall/forecast/?level=${encodeURIComponent(ccppLevel)}&node_id=${encodeURIComponent(ccppNodeId)}`, { key: `f360-fcst-${ccppLevel}-${ccppNodeId}`, ttl: 300000 })
          .then((fcst) => {
            if (body.contains(ccppFcstSlot)) {
              ccppFcstSlot.innerHTML = renderRainfallForecastStrip(fcst, ccppNodeId);
            }
          })
          .catch(() => {});
      }
      const mapBtn = body.querySelector('[data-ccpp360-map]');
      if (mapBtn) {
        mapBtn.addEventListener('click', async () => {
          if (typeof dialog.close === 'function') dialog.close();
          else dialog.hidden = true;
          const dept = canonicalDepartment(cp.departamento?.name || '');
          const macro = dept ? macroForDepartment(dept) : window.appState.macro;
          const targetNode = t2.n1_5_id || t2.n1_id || '';
          const targetView = t2.n1_5_id ? 't2-n1_5' : (t2.n1_id ? 't2-n1' : (dept ? 't2-n1' : window.appState.view));
          await applyState({
            ...window.appState,
            executive: false,
            department: dept || window.appState.department,
            macro: macro || window.appState.macro,
            view: targetView,
            t2Parent: t2.n1_5_id && t2.n1_id ? t2.n1_id : '',
            t2ParentView: t2.n1_5_id && t2.n1_id ? 't2-n1' : '',
            t2NodeId: targetNode,
            selectedT2Node: targetNode
          });
          if (hasValidNumber(cp.latitud) && hasValidNumber(cp.longitud) && map) {
            map.flyTo([Number(cp.latitud), Number(cp.longitud)], 13, { duration: 1.0 });
          }
        });
      }
    } catch (err) {
      body.innerHTML = `
        <div style="padding:20px;text-align:center;color:#b91c1c;">
          <p><strong>Error al consultar la Ficha Censal:</strong> ${escapeHtml(err.message || String(err))}</p>
        </div>
      `;
    }
  };

  let executiveBundleLoadPromise = null;

  function resolveJsAssetBase() {
    const olmoScript = document.querySelector('script[src*="olmoearth.js"]');
    if (olmoScript) {
      const src = olmoScript.getAttribute('src') || '';
      const idx = src.indexOf('olmoearth.js');
      if (idx > 0) return src.slice(0, idx);
    }
    return '/static/js/';
  }

  function loadScriptSequential(src) {
    return new Promise((resolve, reject) => {
      const existing = Array.from(document.scripts).find((s) => {
        const attr = s.getAttribute('src') || '';
        return attr === src || attr.split('?')[0] === src.split('?')[0];
      });
      if (existing) {
        if (existing.dataset.loaded === '1') {
          resolve();
          return;
        }
        existing.addEventListener('load', () => resolve(), { once: true });
        existing.addEventListener('error', () => reject(new Error(`No se pudo cargar ${src}`)), { once: true });
        return;
      }
      const script = document.createElement('script');
      script.src = src;
      script.async = false;
      script.addEventListener('load', () => {
        script.dataset.loaded = '1';
        resolve();
      }, { once: true });
      script.addEventListener('error', () => reject(new Error(`No se pudo cargar ${src}`)), { once: true });
      document.head.appendChild(script);
    });
  }

  function loadExecutiveBundle() {
    const requiredTabs = ['panorama', 'inversiones', 'lluvias', 'interrupciones'];
    if (
      window.OlmoTabRegistry &&
      window.OlmoExecutiveContext &&
      requiredTabs.every((id) => window.OlmoTabRegistry.hasTab(id))
    ) {
      return Promise.resolve();
    }
    if (executiveBundleLoadPromise) return executiveBundleLoadPromise;

    const base = resolveJsAssetBase();
    const v = '20261229-01';
    executiveBundleLoadPromise = (async () => {
      await loadScriptSequential(`${base}executive/tab-registry.js?v=${v}`);
      await loadScriptSequential(`${base}executive/executive-context.js?v=${v}`);
      await Promise.all([
        loadScriptSequential(`${base}executive/tabs/tab-panorama.js?v=${v}`),
        loadScriptSequential(`${base}executive/tabs/tab-inversiones.js?v=${v}`),
        loadScriptSequential(`${base}executive/tabs/tab-lluvias.js?v=${v}`),
        loadScriptSequential(`${base}executive/tabs/tab-interrupciones.js?v=${v}`)
      ]);
    })().catch((err) => {
      executiveBundleLoadPromise = null;
      throw err;
    });

    return executiveBundleLoadPromise;
  }

  function renderExecutiveTab(tab) {
    document.querySelectorAll('.executive-tab').forEach((button) => {
      const selected = button.dataset.execTab === tab;
      button.classList.toggle('is-active', selected);
      button.setAttribute('aria-selected', selected ? 'true' : 'false');
    });

    document.querySelectorAll('.executive-panel').forEach((panel) => {
      panel.hidden = panel.id !== `exec-${tab}`;
    });

    const canonicalKpis = $('executive-canonical-kpis');
    if (canonicalKpis) canonicalKpis.hidden = true;

    const panelContainer = $(`exec-${tab}`);
    if (!panelContainer) return;

    const tabConfig = window.OlmoTabRegistry && window.OlmoTabRegistry.getTab(tab);
    if (tabConfig && typeof tabConfig.render === 'function') {
      tabConfig.render(panelContainer, {
        metadata,
        executiveBundle,
        onSortChange: (t) => renderExecutiveTab(t)
      });
    }
  }

  async function loadExecutive(requestId) {
    const requestedDepartment = window.appState.department;
    const requestedMacro = window.appState.macro;
    if (requestId !== stateRequestId || !window.appState.executive) return;
    executiveBundle = { department: requestedDepartment, macro: requestedMacro };
    renderExecutiveTab(window.appState.executiveTab);
    setStatus('');
  }

  async function applyState(nextState, options) {
    const opts = options || {};
    const requestId = ++stateRequestId;

    const prevView = window.appState.view;
    const prevMacro = window.appState.macro;
    const prevDept = window.appState.department;
    const prevT2Parent = window.appState.t2Parent;
    const prevT2ParentView = window.appState.t2ParentView;
    const prevT2NodeId = window.appState.t2NodeId;
    const prevExec = window.appState.executive;
    const prevExecTab = window.appState.executiveTab;

    const allowedViews = Array.from(new Set([...(window.APP_VIEWS || ['macros', 'region', 't2-n1', 't2-n1_5']), 't2-n2']));
    let v = allowedViews.includes(nextState.view) ? nextState.view : 'macros';
    if (v === 'macro') v = 'macros';

    window.appState.view = v;
    window.appState.macro = String(nextState.macro || '').trim().toUpperCase();
    window.appState.department = canonicalDepartment(nextState.department, window.appState.macro) || '';
    window.appState.t2Parent = String(nextState.t2Parent || '').trim();
    window.appState.t2ParentView = String(nextState.t2ParentView || '').trim();
    window.appState.t2NodeId = String(nextState.t2NodeId || nextState.selectedT2Node || '').trim();
    window.appState.selectedT2Node = window.appState.t2NodeId;
    if (v !== 't2-n1_5' && v !== 't2-n2') {
      window.appState.t2Parent = '';
      window.appState.t2ParentView = '';
    }
    if (v !== 't2-n1' && v !== 't2-n1_5' && v !== 't2-n2') {
      window.appState.t2NodeId = '';
      window.appState.selectedT2Node = '';
    }
    const nextTrassMode = Boolean(nextState.trassMode);
    window.appState.trassMode = nextTrassMode;
    window.appState.trassTab = nextState.trassTab || window.appState.trassTab || 'focos';
    window.appState.executive = !nextTrassMode && Boolean(nextState.executive);
    window.appState.executiveTab = nextState.executiveTab || window.appState.executiveTab || 'panorama';
    if (typeof nextState.search === 'string') window.appState.search = nextState.search;

    if (window.appState.executive) {
      try {
        await loadExecutiveBundle();
      } catch (err) {
        console.error('Error cargando módulos ejecutivos:', err);
        setStatus('No se pudo cargar la vista ejecutiva.');
        return;
      }
      if (requestId !== stateRequestId) return;
    }

    syncViewControls();

    if (!opts.silentRouter && window.appRouter) {
      window.appRouter.write(window.appState, Boolean(opts.replace));
    }

    core.notifyStateChange(window.appState);

    const layerChanged = (window.appState.view !== prevView || window.appState.macro !== prevMacro || window.appState.department !== prevDept || window.appState.t2Parent !== prevT2Parent || window.appState.t2ParentView !== prevT2ParentView || window.appState.executive !== prevExec);

    if (window.appState.trassMode) {
      if (window.TrassApp && typeof window.TrassApp.render === 'function') {
        await window.TrassApp.render(window.appState.trassTab);
      }
    } else if (window.appState.executive) {
      if (layerChanged || window.appState.executiveTab !== prevExecTab || window.appState.t2NodeId !== prevT2NodeId) {
        await loadExecutive(requestId);
      } else {
        renderExecutiveTab(window.appState.executiveTab);
      }
    } else {
      if (layerChanged || !activeData) {
        await loadActiveLayer(requestId);
      } else {
        renderSearchResults();
      }
    }
  }

  function exportActiveView() {
    if (!window.OlmoExport) return;
    if (window.appState.executive) {
      if (window.appState.executiveTab === 'inversiones') {
        if (typeof window.OlmoExport.exportInvestmentsCsv === 'function') {
          window.OlmoExport.exportInvestmentsCsv(window.appState);
          return;
        }
        const params = new URLSearchParams();
        if (window.appState.department) params.set('departamento', window.appState.department);
        if (window.appState.macro) params.set('macro', window.appState.macro);
        const nodo = window.appState.t2NodeId || window.appState.selectedT2Node || window.appState.t2Parent || '';
        if (nodo) params.set('nodo', nodo);
        if (window.appState.view) params.set('nivel', window.appState.view);
        const qVal = String(window.appState.search || '').trim();
        if (qVal) params.set('q', qVal);
        window.location.href = `/api/proyectos/export.csv?${params.toString()}`;
        return;
      }
      window.OlmoExport.exportExecutiveCsv(metadata, window.appState.macro, window.appState.department);
    } else {
      window.OlmoExport.exportMapGeoJson(activeData, window.appState.view, window.appState.department, window.appState.macro);
    }
  }

  function initEvents() {
    document.querySelectorAll('.view-tab').forEach((tab) => {
      tab.addEventListener('click', () => {
        applyState({ ...window.appState, view: tab.dataset.view, t2NodeId: '', selectedT2Node: '', executive: false });
      });
    });

    const selMacro = $('sel-macro');
    if (selMacro) {
      selMacro.addEventListener('change', () => {
        const val = selMacro.value;
        const next = { ...window.appState, macro: val, department: '', eje: '', t2Parent: '', t2ParentView: '', t2NodeId: '', selectedT2Node: '' };
        if (val && (window.appState.view === 'macros' || window.appState.view === 't2-n1' || window.appState.view === 't2-n1_5' || window.appState.view === 't2-n2')) next.view = 'region';
        if (!val && window.appState.view !== 'macros') next.view = 'macros';
        applyState(next);
      });
    }

    const selDept = $('sel-dept');
    if (selDept) {
      selDept.addEventListener('change', () => {
        const deptVal = selDept.value;
        const next = { ...window.appState, department: deptVal, eje: '', t2Parent: '', t2ParentView: '', t2NodeId: '', selectedT2Node: '' };
        if (deptVal) {
          next.macro = macroForDepartment(deptVal);
          if (window.appState.view === 'macros' || window.appState.view === 'region' || window.appState.view === 't2-n1_5' || window.appState.view === 't2-n2') next.view = 't2-n1';
        }
        applyState(next);
      });
    }

    const rainfallToggle = $('chk-rainfall');
    const rainfallMode = $('rainfall-mode');
    const rainfallDate = $('rainfall-date');
    const rainfallMetric = $('rainfall-metric');
    const rainfallWindow = $('rainfall-window');
    const rainfallHorizon = $('rainfall-forecast-horizon');
    const rainfallLatest = $('rainfall-latest');
    if (window.OlmoRainfall) {
      const rain = window.OlmoRainfall;
      const initialRainState = rain.getState();
      if (rainfallMode) {
        rainfallMode.value = initialRainState.mode || 'observed';
        rainfallMode.addEventListener('change', () => {
          rain.setMode(rainfallMode.value);
          if (rain.getState().enabled && isRainfallView(window.appState.view)) {
            refreshRainfallPresentation();
            fetchRainfallForView(window.appState.view, stateRequestId);
          } else {
            refreshRainfallPresentation();
          }
        });
      }
      if (rainfallHorizon) {
        rainfallHorizon.value = String(initialRainState.forecastHorizon || 7);
        rainfallHorizon.addEventListener('change', () => {
          rain.setForecastHorizon(rainfallHorizon.value);
          refreshRainfallPresentation();
        });
      }
      if (rainfallDate) {
        rainfallDate.addEventListener('change', () => {
          rain.setDate(rainfallDate.value);
          if (rain.getState().enabled && isRainfallView(window.appState.view)) {
            refreshRainfallPresentation();
            fetchRainfallForView(window.appState.view, stateRequestId);
          }
        });
      }
      if (rainfallLatest) {
        rainfallLatest.addEventListener('click', () => {
          rain.setDate('latest');
          if (rain.getState().enabled && isRainfallView(window.appState.view)) fetchRainfallForView(window.appState.view, stateRequestId);
        });
      }
      if (rainfallWindow) {
        rainfallWindow.value = String(initialRainState.windowDays);
        rainfallWindow.addEventListener('change', () => {
          rain.setWindow(rainfallWindow.value);
          refreshRainfallPresentation();
        });
      }
      if (rainfallMetric) {
        rainfallMetric.value = initialRainState.metric;
        rainfallMetric.addEventListener('change', () => {
          rain.setMetric(rainfallMetric.value);
          refreshRainfallPresentation();
        });
      }
      if (rainfallToggle) {
        rainfallToggle.checked = initialRainState.enabled;
        rainfallToggle.addEventListener('change', () => {
          rain.setEnabled(rainfallToggle.checked);
          if (!rain.getState().enabled) {
            rain.setRows(null, window.appState.view);
            refreshRainfallPresentation();
            return;
          }
          refreshRainfallPresentation();
          fetchRainfallForView(window.appState.view, stateRequestId);
        });
      }
    }


    const btnBack = $('btn-back-level');
    if (btnBack) {
      btnBack.addEventListener('click', () => {
        const currentView = window.appState.view;
        if (currentView === 't2-n2') {
          applyState({ ...window.appState, view: window.appState.t2ParentView === 't2-n1_5' ? 't2-n1_5' : 't2-n1', t2Parent: '', t2ParentView: '', t2NodeId: '', selectedT2Node: '' });
        } else if (currentView === 't2-n1_5') {
          applyState({ ...window.appState, view: 't2-n1', t2Parent: '', t2ParentView: '', t2NodeId: '', selectedT2Node: '' });
        } else if (currentView === 't2-n1') {
          applyState({ ...window.appState, view: 'region', t2Parent: '', t2ParentView: '', t2NodeId: '', selectedT2Node: '' });
        } else if (currentView === 'region') {
          applyState({ ...window.appState, view: 'macros', department: '', macro: '', t2NodeId: '', selectedT2Node: '' });
        }
      });
    }

    const btnReset = $('btn-reset-scope');
    if (btnReset) {
      btnReset.addEventListener('click', () => {
        applyState({ ...window.appState, view: 'macros', macro: '', department: '', eje: '', t2Parent: '', t2ParentView: '', t2NodeId: '', selectedT2Node: '', search: '' });
      });
    }

    const btnClosePanel = $('btn-close-panel');
    if (btnClosePanel) {
      btnClosePanel.addEventListener('click', clearDetail);
    }

    const detailPanel = $('detail-panel');
    const panelHeading = detailPanel ? detailPanel.querySelector('.panel-heading') : null;
    if (detailPanel && panelHeading) {
      panelHeading.addEventListener('click', (e) => {
        if (!window.matchMedia('(max-width: 800px)').matches) return;
        if (e.target && e.target.closest('button')) return;
        detailPanel.classList.toggle('is-expanded');
      });
    }

    if (!('closedBy' in HTMLDialogElement.prototype)) {
      const outside = (e, dlg) => {
        const r = dlg.getBoundingClientRect();
        return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
      };
      document.querySelectorAll('dialog[closedby="any"]').forEach((dlg) => {
        let pressedOutside = false;
        dlg.addEventListener('pointerdown', (e) => { pressedOutside = outside(e, dlg); });
        dlg.addEventListener('pointerup', (e) => { if (pressedOutside && outside(e, dlg)) dlg.close(); });
      });
    }

    const btnModeMap = $('btn-mode-map');
    if (btnModeMap) {
      btnModeMap.addEventListener('click', () => {
        applyState({ ...window.appState, executive: false, trassMode: false });
      });
    }

    const btnExec = $('btn-executive');
    if (btnExec) {
      btnExec.addEventListener('click', () => {
        applyState({ ...window.appState, executive: true, trassMode: false });
      });
    }

    const btnTrass = $('btn-mode-trass');
    if (btnTrass) {
      btnTrass.addEventListener('click', () => {
        applyState({ ...window.appState, executive: false, trassMode: true });
      });
    }

    const btnTrassBackMap = $('btn-trass-back-map');
    if (btnTrassBackMap) {
      btnTrassBackMap.addEventListener('click', () => {
        applyState({ ...window.appState, executive: false, trassMode: false });
      });
    }

    const btnBackMap = $('btn-back-map');
    if (btnBackMap) {
      btnBackMap.addEventListener('click', () => {
        applyState({ ...window.appState, executive: false, trassMode: false });
      });
    }

    document.querySelectorAll('.executive-tab').forEach((tab) => {
      tab.addEventListener('click', () => {
        applyState({ ...window.appState, executiveTab: tab.dataset.execTab });
      });
    });

    const btnExport = $('btn-export');
    if (btnExport) {
      btnExport.addEventListener('click', exportActiveView);
    }

    const inputSearch = $('input-search');
    if (inputSearch) {
      inputSearch.addEventListener('focus', () => {
        ensureT2SearchIndex().catch(() => {});
      }, { once: true });
      inputSearch.addEventListener('input', () => {
        clearTimeout(searchDebounceTimer);
        searchDebounceTimer = setTimeout(() => {
          window.appState.search = inputSearch.value.trim();
          if (window.appRouter) window.appRouter.write(window.appState, true);
          renderSearchResults();
        }, 80);
      });
    }

    function handleKpiPanelNavigation(event) {
      const execBtn = event.target.closest('[data-open-exec-scope]');
      if (execBtn) {
        applyState({ ...window.appState, executive: true });
        return true;
      }
      const navBtn = event.target.closest('[data-kpi-nav-level]');
      if (!navBtn) return false;
      const lvl = String(navBtn.dataset.kpiNavLevel || '');
      const navId = String(navBtn.dataset.kpiNavId || '');
      if (lvl === 'nacional') {
        applyState({
          ...window.appState,
          macro: '',
          department: '',
          eje: '',
          t2Parent: '',
          t2ParentView: '',
          t2NodeId: null,
          selectedT2Node: '',
          view: 'macros'
        });
      } else if (lvl === 'macro') {
        applyState({
          ...window.appState,
          macro: navId || window.appState.macro,
          department: '',
          eje: '',
          t2Parent: '',
          t2ParentView: '',
          t2NodeId: null,
          selectedT2Node: '',
          view: 'region'
        });
      } else if (lvl === 'region') {
        const dept = navId ? canonicalDepartment(navId, window.appState.macro) : window.appState.department;
        applyState({
          ...window.appState,
          department: dept,
          macro: dept ? macroForDepartment(dept) : window.appState.macro,
          eje: '',
          t2Parent: '',
          t2ParentView: '',
          t2NodeId: null,
          selectedT2Node: '',
          view: 't2-n1'
        });
      } else if (lvl === 'n1') {
        applyState({
          ...window.appState,
          eje: '',
          t2Parent: '',
          t2ParentView: '',
          t2NodeId: navId || null,
          selectedT2Node: navId || '',
          view: 't2-n1'
        });
      } else if (lvl === 'n1_5') {
        applyState({
          ...window.appState,
          eje: '',
          t2Parent: navId || window.appState.t2Parent || '',
          t2ParentView: 't2-n1',
          t2NodeId: null,
          selectedT2Node: '',
          view: 't2-n1_5'
        });
      }
      return true;
    }

    // CRIT-EJE-10: Evaluación de deptBtn ANTES que macroBtn para no bloquear drilldown
    const panelEmpty = $('panel-empty');
    if (panelEmpty) {
      panelEmpty.addEventListener('click', (event) => {
        if (handleKpiPanelNavigation(event)) return;
        const nodeBtn = event.target.closest('[data-select-t2-node]');
        if (nodeBtn) {
          const nodeId = String(nodeBtn.dataset.selectT2Node || '');
          const matched = Array.isArray(activeFeatures)
            ? activeFeatures.find((f) => String(f.properties?.id_nodo || f.properties?.id || '') === nodeId)
            : null;
          if (matched) {
            selectFeature(matched, { zoom: true });
          }
          return;
        }

        const deptBtn = event.target.closest('[data-select-dept]');
        if (deptBtn && !deptBtn.dataset.selectEje) {
          applyState({
            ...window.appState,
            department: deptBtn.dataset.selectDept,
            macro: deptBtn.dataset.selectMacro || macroForDepartment(deptBtn.dataset.selectDept),
            eje: '',
            t2Parent: '',
            t2ParentView: '',
            view: deptBtn.dataset.selectT2View || 't2-n1'
          });
          return;
        }

        const t2Btn = event.target.closest('[data-select-t2-view]');
        if (t2Btn) {
          applyState({
            ...window.appState,
            department: t2Btn.dataset.selectDept || window.appState.department,
            macro: t2Btn.dataset.selectMacro || window.appState.macro,
            eje: '',
            t2Parent: '',
            t2ParentView: '',
            view: t2Btn.dataset.selectT2View
          });
          return;
        }

        const macroBtn = event.target.closest('[data-select-macro]');
        if (macroBtn && !macroBtn.dataset.selectDept) {
          applyState({
            ...window.appState,
            macro: macroBtn.dataset.selectMacro,
            department: '',
            eje: '',
            t2Parent: '',
            t2ParentView: '',
            view: 'region'
          });
          return;
        }

      });
    }

    const featureDetail = $('feature-detail');
    if (featureDetail) {
      featureDetail.addEventListener('click', (event) => {
        if (handleKpiPanelNavigation(event)) return;
        const drillBtn = event.target.closest('.drilldown-btn');
        if (drillBtn && drillBtn.dataset.drillView) {
          applyState({
            ...window.appState,
            view: drillBtn.dataset.drillView,
            macro: drillBtn.dataset.drillMacro || window.appState.macro,
            department: drillBtn.dataset.drillDept || window.appState.department,
            eje: drillBtn.dataset.drillEje || '',
            t2Parent: drillBtn.dataset.t2Parent || '',
            t2ParentView: drillBtn.dataset.t2ParentView || '',
            t2NodeId: null,
            selectedT2Node: ''
          });
          return;
        }

        const openInvestments = event.target.closest('[data-open-exec-investments]');
        if (openInvestments) {
          applyState({ ...window.appState, executive: true, executiveTab: 'inversiones' });
          return;
        }

        const t2Breadcrumb = event.target.closest('[data-t2-view]');
        if (t2Breadcrumb) {
          applyState({
            ...window.appState,
            view: t2Breadcrumb.dataset.t2View,
            macro: t2Breadcrumb.dataset.t2Macro || window.appState.macro,
            department: t2Breadcrumb.dataset.t2Dept || window.appState.department,
            t2Parent: t2Breadcrumb.dataset.t2Parent || '',
            t2ParentView: t2Breadcrumb.dataset.t2ParentView || ''
          });
          return;
        }

        const deptBtn = event.target.closest('[data-select-dept]');
        if (deptBtn && !deptBtn.dataset.selectEje) {
          applyState({
            ...window.appState,
            department: deptBtn.dataset.selectDept,
            macro: deptBtn.dataset.selectMacro || macroForDepartment(deptBtn.dataset.selectDept),
            eje: '',
            t2Parent: '',
            t2ParentView: '',
            view: 't2-n1'
          });
          return;
        }

        const macroBtn = event.target.closest('[data-select-macro]');
        if (macroBtn && !macroBtn.dataset.selectDept) {
          applyState({
            ...window.appState,
            macro: macroBtn.dataset.selectMacro,
            department: '',
            eje: '',
            t2Parent: '',
            t2ParentView: '',
            view: 'region'
          });
        }
      });
    }

    const searchResults = $('search-results');
    if (searchResults) {
      searchResults.addEventListener('click', (event) => {
        const btn = event.target.closest('[data-result-index]');
        if (!btn || !searchResults._results) return;
        const item = searchResults._results[Number(btn.dataset.resultIndex)];
        if (!item) return;

        const inputSearchEl = $('input-search');
        if (inputSearchEl) inputSearchEl.value = '';
        window.appState.search = '';
        searchResults.hidden = true;

        if (item.kind === 'current' && item.feature) {
          selectFeature(item.feature, { zoom: true });
        } else if (item.kind === 't2-node') {
          applyState({
            ...window.appState,
            view: item.view,
            department: item.department,
            macro: item.macro,
            t2Parent: item.parent || '',
            t2ParentView: item.parentView || '',
            t2NodeId: item.nodeId,
            selectedT2Node: item.nodeId,
            executive: false,
            search: ''
          });
        } else if (item.kind === 'macro') {
          applyState({ ...window.appState, macro: item.macro, department: '', eje: '', t2Parent: '', view: 'region', search: '' });
        } else if (item.kind === 'unit') {
          applyState({ ...window.appState, department: item.department, macro: item.macro, eje: '', t2Parent: '', view: 't2-n1', search: '' });
        } else if (item.kind === 'ccpp') {
          if (item.lat && item.lon && map) {
            map.flyTo([item.lat, item.lon], 13, { duration: 1.2 });
          }
          window.openCcpp360(item.codigoInei);
        } else if (item.kind === 'cui') {
          window.openProject360(item.cui);
        }
      });
    }

    // Drawer de filtros interactivo en móvil < 768px (Decisión D3)
    const btnOpenDrawer = $('btn-open-drawer');
    const btnCloseDrawer = $('btn-close-drawer');
    const drawer = $('filter-drawer');
    const backdrop = $('filter-drawer-backdrop');

    function toggleDrawer(open) {
      if (!drawer) return;
      const isOpen = Boolean(open);
      drawer.hidden = !isOpen;
      drawer.classList.toggle('is-open', isOpen);
      if (backdrop) backdrop.hidden = !isOpen;
      if (btnOpenDrawer) btnOpenDrawer.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
    }

    if (btnOpenDrawer) btnOpenDrawer.addEventListener('click', () => toggleDrawer(true));
    if (btnCloseDrawer) btnCloseDrawer.addEventListener('click', () => toggleDrawer(false));
    if (backdrop) backdrop.addEventListener('click', () => toggleDrawer(false));

    window.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && drawer && drawer.classList.contains('is-open')) {
        toggleDrawer(false);
      }
    });

    const drawerSelMacro = $('drawer-sel-macro');
    if (drawerSelMacro) {
      drawerSelMacro.addEventListener('change', () => {
        const val = drawerSelMacro.value;
        const next = { ...window.appState, macro: val, department: '', eje: '', t2Parent: '', t2ParentView: '', t2NodeId: '', selectedT2Node: '' };
        if (val && (window.appState.view === 'macros' || window.appState.view === 't2-n1' || window.appState.view === 't2-n1_5' || window.appState.view === 't2-n2')) next.view = 'region';
        if (!val && window.appState.view !== 'macros') next.view = 'macros';
        applyState(next);
      });
    }

    const drawerSelDept = $('drawer-sel-dept');
    if (drawerSelDept) {
      drawerSelDept.addEventListener('change', () => {
        const deptVal = drawerSelDept.value;
        const next = { ...window.appState, department: deptVal, eje: '', t2Parent: '', t2ParentView: '', t2NodeId: '', selectedT2Node: '' };
        if (deptVal) {
          next.macro = macroForDepartment(deptVal);
          if (window.appState.view === 'macros' || window.appState.view === 'region' || window.appState.view === 't2-n1_5' || window.appState.view === 't2-n2') next.view = 't2-n1';
        }
        applyState(next);
      });
    }

    const drawerInputSearch = $('drawer-input-search');
    if (drawerInputSearch) {
      drawerInputSearch.addEventListener('focus', () => {
        ensureT2SearchIndex().catch(() => {});
      }, { once: true });
      drawerInputSearch.addEventListener('input', () => {
        clearTimeout(searchDebounceTimer);
        searchDebounceTimer = setTimeout(() => {
          window.appState.search = drawerInputSearch.value.trim();
          if (window.appRouter) window.appRouter.write(window.appState, true);
          renderSearchResults();
        }, 150);
      });
    }

    const drawerBtnModeMap = $('drawer-btn-mode-map');
    if (drawerBtnModeMap) {
      drawerBtnModeMap.addEventListener('click', () => {
        applyState({ ...window.appState, executive: false, trassMode: false });
        toggleDrawer(false);
      });
    }

    const drawerBtnExec = $('drawer-btn-executive');
    if (drawerBtnExec) {
      drawerBtnExec.addEventListener('click', () => {
        applyState({ ...window.appState, executive: true, trassMode: false });
        toggleDrawer(false);
      });
    }

    const drawerBtnTrass = $('drawer-btn-mode-trass');
    if (drawerBtnTrass) {
      drawerBtnTrass.addEventListener('click', () => {
        applyState({ ...window.appState, executive: false, trassMode: true });
        toggleDrawer(false);
      });
    }

    const drawerBtnReset = $('drawer-btn-reset-scope');
    if (drawerBtnReset) {
      drawerBtnReset.addEventListener('click', () => {
        applyState({ ...window.appState, view: 'macros', macro: '', department: '', eje: '', t2Parent: '', t2ParentView: '', t2NodeId: '', selectedT2Node: '', search: '' });
        toggleDrawer(false);
      });
    }

    function openMethodologyDialog(triggerEl) {
      if (triggerEl) lastDialogTrigger = triggerEl;
      const dialog = $('methodology-dialog');
      if (!dialog) return;
      if (typeof dialog.showModal === 'function') dialog.showModal();
      else dialog.hidden = false;

      const content = $('methodology-content');
      if (content) {
        content.innerHTML = `
          <div class="methodology-section" style="margin-bottom:16px;">
            <h4 style="margin:0 0 4px;font-size:0.92rem;color:#0284c7;font-weight:700;">1. Jerarquía Territorial SUNASS</h4>
            <p style="font-size:0.8rem;line-height:1.4;margin:0 0 6px;">Estructura de partición multinivel oficial compuesta por <strong>5 Macroregiones</strong> (Norte, Centro, Sur, Oriente y el Ámbito Lima – Callao SEDAPAL), <strong>26 unidades territoriales</strong>, <strong>130 Zonas operativas (N1)</strong> y <strong>642 Subzonas operativas (N1.5)</strong> derivadas para focalización de intervenciones y monitoreo de riesgos.</p>
          </div>
          <div class="methodology-section" style="margin-bottom:16px;">
            <h4 style="margin:0 0 4px;font-size:0.92rem;color:#0f766e;font-weight:700;">2. Censo Nacional INEI 2017 y Denominadores Censales</h4>
            <p style="font-size:0.8rem;line-height:1.4;margin:0 0 6px;">Indicadores calculados con base en el XII Censo de Población y VII de Vivienda del INEI. Los porcentajes de agua por red, continuidad 24h y alcantarillado consideran exclusivamente viviendas particulares ocupadas con informante directo. Regla de consistencia: cuando la muestra es menor a 30 observaciones (<em>n &lt; 30</em>) se advierte muestra reducida; y la ausencia de respuesta se etiqueta explícitamente como <em>Sin dato</em> para diferenciarla de una cobertura nula (<em>0.0%</em>).</p>
          </div>
          <div class="methodology-section" style="margin-bottom:16px;">
            <h4 style="margin:0 0 4px;font-size:0.92rem;color:#b45309;font-weight:700;">3. Cartera de Inversiones MEF y Vinculación Espacial (SSI)</h4>
            <p style="font-size:0.8rem;line-height:1.4;margin:0 0 6px;">Proyectos de agua y saneamiento del Banco de Inversiones y Seguimiento SSI del MEF. La vinculación territorial sigue la prelación: 1° coordenadas geográficas declaradas, 2° Centro Poblado beneficiario identificado (Nivel A), 3° proximidad espacial al punto de obra (Nivel C), y 4° distrito de influencia (Nivel D). Los montos de proyectos multinodo se auditan de forma no-aditiva.</p>
          </div>
          <div class="methodology-section" style="margin-bottom:8px;">
            <h4 style="margin:0 0 4px;font-size:0.92rem;color:#6d28d9;font-weight:700;">4. Monitor Hidrometeorológico SENAMHI / NOAA CPC</h4>
            <p style="font-size:0.8rem;line-height:1.4;margin:0;">Vigilancia satelital calibrada con estaciones en tierra en ventanas móviles de 1, 7, 15 y 30 días. La severidad de eventos hidrometeorológicos se clasifica mediante percentiles climatológicos históricos y el Índice de Precipitación Estandarizado (SPI) conforme a los estándares de McKee et al. (1993).</p>
          </div>
          <div class="methodology-section" style="margin-top:16px;">
            <h4 style="margin:0 0 4px;font-size:0.92rem;color:#05509B;font-weight:700;">5. Módulo Reclamos y GSF (TRASS · GSF · MEF · INEI CPV 2017)</h4>
            <p style="font-size:0.8rem;line-height:1.4;margin:0 0 6px;">Datos extraídos en <strong>modo estrictamente solo lectura</strong> desde Oracle SISTRAM/TRASS (<code>TRM_*</code>, <code>GSF_*</code>, <code>SUP_POS_*</code>) y Datos Abiertos MEF (Ejecución Presupuestal Función 18: Saneamiento 2024–2026). <strong>Nota poblacional:</strong> los indicadores per cápita y tasas por cada 10,000 habitantes de la Propuesta 6 utilizan la <strong>población oficial del Censo Nacional INEI 2017 (CPV 2017)</strong> (1,874 distritos, 28,991,212 habitantes).</p>
          </div>
        `;
      }
    }

    const btnMethodology = $('btn-methodology');
    const dialog = $('methodology-dialog');
    const btnCloseDialog = $('btn-close-dialog');
    if (btnMethodology) {
      btnMethodology.addEventListener('click', () => openMethodologyDialog(btnMethodology));
    }
    if (btnCloseDialog && dialog) {
      btnCloseDialog.addEventListener('click', () => {
        if (typeof dialog.close === 'function') dialog.close();
        else dialog.hidden = true;
        if (lastDialogTrigger) lastDialogTrigger.focus();
      });
    }
    if (dialog) {
      dialog.addEventListener('close', () => {
        if (lastDialogTrigger) lastDialogTrigger.focus();
      });
    }

    const dialog360 = $('entity-360-dialog');
    const btnClose360 = $('btn-close-entity-360');
    if (btnClose360 && dialog360) {
      btnClose360.addEventListener('click', () => {
        if (typeof dialog360.close === 'function') dialog360.close();
        else dialog360.hidden = true;
      });
    }

    document.addEventListener('click', (e) => {
      const cuiBtn = e.target.closest('[data-open-cui-360]');
      if (cuiBtn) {
        const cui = cuiBtn.dataset.openCui360;
        if (cui && typeof window.openProject360 === 'function') window.openProject360(cui);
        return;
      }

      const ccppBtn = e.target.closest('[data-open-ccpp-360]');
      if (ccppBtn) {
        const inei = ccppBtn.dataset.openCcpp360;
        if (inei && typeof window.openCcpp360 === 'function') window.openCcpp360(inei);
        return;
      }

      const rainfallCta = e.target.closest('[data-open-rainfall-map]');
      if (rainfallCta) {
        if (window.OlmoRainfall) window.OlmoRainfall.setEnabled(true);
        applyState({ ...window.appState, view: 't2-n1', executive: false });
        return;
      }
    });

    const legendEl = document.querySelector('.map-legend');
    if (legendEl && legendEl.dataset.collapsibleReady !== 'true') {
      legendEl.dataset.collapsibleReady = 'true';
      const toggleBtn = document.createElement('button');
      toggleBtn.type = 'button';
      toggleBtn.className = 'legend-toggle-btn';
      toggleBtn.setAttribute('aria-expanded', 'true');
      toggleBtn.setAttribute('aria-label', 'Plegar o desplegar leyenda cartográfica');
      toggleBtn.title = 'Plegar o desplegar leyenda';
      toggleBtn.innerHTML = '<span class="legend-toggle-icon" aria-hidden="true">▾</span>';
      toggleBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        const collapsed = legendEl.classList.toggle('is-collapsed');
        toggleBtn.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
        const icon = toggleBtn.querySelector('.legend-toggle-icon');
        if (icon) icon.textContent = collapsed ? '▴' : '▾';
      });
      legendEl.prepend(toggleBtn);
    }
  }

  async function init() {
    map = window.OlmoMapManager ? window.OlmoMapManager.initMap('map') : null;
    initEvents();

    const initialState = window.appRouter ? window.appRouter.read() : { ...window.appState };
    if (window.appRouter) {
      window.appRouter.onNavigate((navState) => {
        applyState(navState, { silentRouter: true });
      });
    }

    const metadataPromise = apiFetch(`/api/olmoearth/metadata/?v=${API_VERSION}`, {
      key: `olmoearth-metadata-${API_VERSION}`,
      ttl: 600000
    }).catch(() => ({
      departments: Object.values(MACRO_REGIONS).flat(),
      macro_summaries: [],
      unit_summaries: [],
      search_index: { axes: [], sites: [] }
    }));

    const [loadedMetadata] = await Promise.all([
      metadataPromise,
      initialState && initialState.executive ? loadExecutiveBundle().catch(() => {}) : Promise.resolve()
    ]);
    metadata = loadedMetadata;

    await applyState(initialState, { replace: true });

    if (typeof window.requestIdleCallback === 'function') {
      window.requestIdleCallback(() => {
        ensureT2SearchIndex().catch(() => {});
      }, { timeout: 2500 });
    } else {
      setTimeout(() => {
        ensureT2SearchIndex().catch(() => {});
      }, 1500);
    }
  }

  window.applyState = applyState;
  window.olmoEarthApp = {
    init,
    getMap: () => map || (window.OlmoMapManager && window.OlmoMapManager.getMap()),
    applyState,
    getScopeMetrics
  };
})(window);
