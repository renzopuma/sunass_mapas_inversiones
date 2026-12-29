/**
 * Detail Panel & Feature Inspectors
 * Version: 20261105-07
 */
(function (window) {
  'use strict';

  const core = window.OlmoCore;
  const {
    hasFiniteNum: hasNum,
    fmtNumber: fmtInt,
    fmtDec,
    fmtMoney,
    fmtPct,
    formatNodeDisplay
  } = core;

  const LEVEL_BADGE_LABELS = {
    nacional: 'Ámbito Nacional',
    macro: 'Macroregión',
    region: 'Región',
    n1: 'Zona Operativa (N1)',
    n1_5: 'Subzona Operativa (N1.5)',
    n2: 'Unidad Operativa (N2)'
  };

  function renderKpiBreadcrumb(breadcrumb, currentName) {
    const core = window.OlmoCore;
    const items = Array.isArray(breadcrumb) ? breadcrumb : [];
    if (!items.length && !currentName) return '';
    const parts = [];
    items.forEach((item, idx) => {
      const isLast = idx === items.length - 1 && (!currentName || item.nombre === currentName);
      if (isLast) {
        parts.push(`<span class="breadcrumb-current">${core.escapeHtml(item.nombre || item.id || '')}</span>`);
      } else {
        parts.push(`<button type="button" class="breadcrumb-btn" data-kpi-nav-level="${core.escapeHtml(item.nivel || '')}" data-kpi-nav-id="${core.escapeHtml(item.id || '')}">${core.escapeHtml(item.nombre || item.id || '')}</button>`);
        parts.push('<span class="breadcrumb-sep" aria-hidden="true">›</span>');
      }
    });
    if (currentName && (!items.length || items[items.length - 1].nombre !== currentName)) {
      parts.push(`<span class="breadcrumb-current">${core.escapeHtml(currentName)}</span>`);
    }
    return `<div class="map-breadcrumb detail-breadcrumbs" aria-label="Jerarquía territorial">${parts.join('')}</div>`;
  }

  function renderTerritorialKpis(territorio, gridAttr) {
    const t = territorio || {};
    const pobHtml = hasNum(t.poblacion_total)
      ? `<div class="detail-kpi"><span class="detail-kpi-val">${fmtInt(t.poblacion_total)}</span><span class="detail-kpi-lbl">Población</span></div>`
      : '';
    const attr = gridAttr ? ` ${gridAttr}` : '';
    return `
      <div class="detail-kpis"${attr}>
        <div class="detail-kpi"><span class="detail-kpi-val">${fmtInt(t.ccpp_total)}</span><span class="detail-kpi-lbl">CCPP totales</span></div>
        <div class="detail-kpi"><span class="detail-kpi-val">${fmtInt(t.pc_total)}</span><span class="detail-kpi-lbl">PC</span></div>
        <div class="detail-kpi"><span class="detail-kpi-val">${fmtInt(t.urbano_total)}</span><span class="detail-kpi-lbl">Zona urbana</span></div>
        <div class="detail-kpi"><span class="detail-kpi-val">${fmtInt(t.rural_total)}</span><span class="detail-kpi-lbl">Rural / otros</span></div>
        ${pobHtml}
      </div>
    `;
  }

  function renderScopeRainfallSummaryCard(lluvia) {
    const core = window.OlmoCore;
    const l = lluvia || {};
    if (!l.disponible) {
      return `
        <div class="detail-card detail-rainfall">
          <div class="rainfall-card-heading">
            <h3>Lluvia del ámbito</h3>
            <span class="rainfall-status is-missing">Sin dato</span>
          </div>
          <p class="feature-desc">No hay registros hidrometeorológicos agregados disponibles para este ámbito.</p>
        </div>
      `;
    }
    const alertas = Number(l.nodos_criticos || l.nodos_en_alerta || 0);
    const hasAlert = alertas > 0 || Number(l.severidad || 0) > 0;
    const statusLabel = l.estado ? String(l.estado) : (hasAlert ? 'En alerta' : 'Normal');
    const fechaText = l.fecha ? `Fecha ${core.escapeHtml(String(l.fecha))}` : 'Última fecha disponible';
    return `
      <div class="detail-card detail-rainfall">
        <div class="rainfall-card-heading">
          <h3>Lluvia del ámbito</h3>
          <span class="rainfall-status ${hasAlert ? 'is-alert' : 'is-measured'}">${core.escapeHtml(statusLabel)}</span>
        </div>
        <p class="feature-desc">${fechaText}${l.nivel_fuente ? ` · Fuente ${core.escapeHtml(String(l.nivel_fuente))}` : ''}</p>
        <div class="scope-kpis-mini">
          <div class="scope-kpi-mini">
            <span class="scope-kpi-mini-lbl">Nodos monitoreados</span>
            <span class="scope-kpi-mini-val">${fmtInt(l.nodos_total)}</span>
          </div>
          <div class="scope-kpi-mini">
            <span class="scope-kpi-mini-lbl">Nodos críticos / alerta</span>
            <span class="scope-kpi-mini-val ${alertas > 0 ? 'is-alert' : 'is-accent'}">${fmtInt(l.nodos_criticos ?? l.nodos_en_alerta)}</span>
          </div>
          <div class="scope-kpi-mini">
            <span class="scope-kpi-mini-lbl">Promedio 7 días</span>
            <span class="scope-kpi-mini-val">${hasNum(l.promedio_7d) ? `${fmtDec(l.promedio_7d, 1)} mm` : 'Sin dato'}</span>
          </div>
          <div class="scope-kpi-mini">
            <span class="scope-kpi-mini-lbl">Máximo 7 días</span>
            <span class="scope-kpi-mini-val">${hasNum(l.max_7d) ? `${fmtDec(l.max_7d, 1)} mm` : 'Sin dato'}</span>
          </div>
        </div>
      </div>
    `;
  }

  function renderScopeInvestmentsSummaryCard(inversiones) {
    const inv = inversiones || {};
    if (inv.disponible === false) {
      return `
        <div class="detail-card detail-investments">
          <h3>Inversiones del ámbito</h3>
          <p class="feature-desc">Sin cartera de inversiones confirmada para este ámbito.</p>
        </div>
      `;
    }
    const avance = inv.avance_financiero_pct ?? inv.avance_ponderado_pct;
    return `
      <div class="detail-card detail-investments">
        <h3>Inversiones del ámbito</h3>
        <div class="scope-kpis-mini">
          <div class="scope-kpi-mini">
            <span class="scope-kpi-mini-lbl">Proyectos</span>
            <span class="scope-kpi-mini-val">${fmtInt(inv.total_proyectos)}</span>
          </div>
          <div class="scope-kpi-mini">
            <span class="scope-kpi-mini-lbl">PIM</span>
            <span class="scope-kpi-mini-val">${fmtMoney(inv.pim_total)}</span>
          </div>
          <div class="scope-kpi-mini">
            <span class="scope-kpi-mini-lbl">Devengado</span>
            <span class="scope-kpi-mini-val is-accent">${fmtMoney(inv.devengado_total)}</span>
          </div>
          <div class="scope-kpi-mini">
            <span class="scope-kpi-mini-lbl">% Avance</span>
            <span class="scope-kpi-mini-val">${fmtPct(avance)}</span>
          </div>
        </div>
      </div>
    `;
  }

  function renderScopeActionsBar(kpiPayload, options) {
    const core = window.OlmoCore;
    const opts = options || {};
    const parent = kpiPayload && kpiPayload.parent ? kpiPayload.parent : null;
    const upBtn = parent && parent.nivel
      ? `<button type="button" class="button button-secondary" data-kpi-nav-level="${core.escapeHtml(parent.nivel)}" data-kpi-nav-id="${core.escapeHtml(parent.id || '')}">↑ Subir a ${core.escapeHtml(parent.nombre || parent.id || '')}</button>`
      : '';
    const downBtn = opts.downAction && opts.downAction.label
      ? `<button type="button" class="drilldown-btn" data-kpi-nav-level="${core.escapeHtml(opts.downAction.nivel)}" data-kpi-nav-id="${core.escapeHtml(opts.downAction.id || '')}"><span>${core.escapeHtml(opts.downAction.label)}</span><span aria-hidden="true">→</span></button>`
      : '';
    return `
      <div class="scope-actions-bar">
        ${upBtn}
        ${downBtn}
        <button type="button" class="scope-exec-btn" data-open-exec-scope>Ver en vista ejecutiva →</button>
      </div>
    `;
  }

  function renderScopeKpiFicha(kpiPayload, options) {
    const core = window.OlmoCore;
    const opts = options || {};
    const kpi = kpiPayload || {};
    const nivel = String(kpi.nivel || opts.nivel || 'nacional');
    const badgeLabel = LEVEL_BADGE_LABELS[nivel] || nivel;
    const nombre = kpi.nombre || opts.nombre || 'Perú';
    const t = kpi.territorio || {};
    const subParts = [];
    if (hasNum(t.n_macros) && nivel === 'nacional') subParts.push(`${fmtInt(t.n_macros)} macroregiones`);
    if (hasNum(t.n_regiones) && (nivel === 'nacional' || nivel === 'macro')) subParts.push(`${fmtInt(t.n_regiones)} regiones`);
    if (hasNum(t.n_n1)) subParts.push(`${fmtInt(t.n_n1)} zonas N1`);
    if (hasNum(t.n_n1_5)) subParts.push(`${fmtInt(t.n_n1_5)} subzonas N1.5`);

    return `
      ${renderKpiBreadcrumb(kpi.breadcrumb, nombre)}
      <div class="scope-ficha-header">
        <span class="scope-level-badge" data-level="${core.escapeHtml(nivel)}">${core.escapeHtml(badgeLabel)}</span>
        <div class="feature-title-block" style="margin-bottom:4px;">
          <h2>${core.escapeHtml(nombre)}</h2>
          ${subParts.length ? `<p class="feature-desc">${core.escapeHtml(subParts.join(' · '))}</p>` : ''}
        </div>
      </div>
      ${renderTerritorialKpis(t)}
      ${renderScopeActionsBar(kpi, opts)}
      ${renderScopeRainfallSummaryCard(kpi.lluvia)}
      ${renderScopeInvestmentsSummaryCard(kpi.inversiones)}
      ${opts.extraHtml || ''}
    `;
  }

  function renderMacroDetail(props) {
    const core = window.OlmoCore;
    const macro = core.canonicalMacro(props.macro || props.macro_distrito);
    const depts = core.MACRO_REGIONS[macro] || [];
    const macroName = props.nombre_macro || core.MACRO_LABELS[macro] || macro;
    return `
      <div class="map-breadcrumb detail-breadcrumbs" aria-label="Jerarquía territorial">
        <button type="button" class="breadcrumb-btn" data-kpi-nav-level="nacional" data-kpi-nav-id="PERU">Perú</button>
        <span class="breadcrumb-sep" aria-hidden="true">›</span>
        <span class="breadcrumb-current">${core.escapeHtml(macroName)}</span>
      </div>
      <div class="feature-title-block">
        <span class="scope-level-badge" data-level="macro">Macroregión</span>
        <h2>${core.escapeHtml(macroName)}</h2>
        <p class="feature-desc">${core.escapeHtml(core.ENUM_FORMATTERS.criterio_sedapal(props.criterio_sedapal))}</p>
      </div>
      <div class="detail-kpis" data-macro-kpis-grid>
        <div class="detail-kpi"><span class="detail-kpi-val">${core.fmt.format(props.unidades_count || depts.length)}</span><span class="detail-kpi-lbl">Regiones</span></div>
        <div class="detail-kpi"><span class="detail-kpi-val">${core.fmt.format(props.provincias || 0)}</span><span class="detail-kpi-lbl">Provincias</span></div>
        <div class="detail-kpi"><span class="detail-kpi-val">${core.fmt.format(props.distritos || 0)}</span><span class="detail-kpi-lbl">Distritos</span></div>
        <div class="detail-kpi"><span class="detail-kpi-val">${core.fmt.format(props.poblacion_distrital || 0)}</span><span class="detail-kpi-lbl">Población</span></div>
      </div>
      <div class="scope-actions-bar">
        <button type="button" class="button button-secondary" data-kpi-nav-level="nacional" data-kpi-nav-id="PERU">↑ Subir a Nacional</button>
        <button type="button" class="drilldown-btn" data-drill-view="region" data-drill-macro="${core.escapeHtml(macro)}">
          <span>Explorar regiones</span>
          <span aria-hidden="true">→</span>
        </button>
        <button type="button" class="scope-exec-btn" data-open-exec-scope>Ver en vista ejecutiva →</button>
      </div>
      <div data-scope-kpis-slot>
        <div class="detail-card"><p class="feature-desc">Consultando KPIs agregados de lluvia e inversiones…</p></div>
      </div>
    `;
  }

  function renderRegionDetail(props, metadata) {
    const core = window.OlmoCore;
    const rawDept = props.unidad_territorial || props.departamento || props.NOMBDEP;
    const canonicalDept = core.canonicalDepartment(rawDept);
    const macro = props.subsector_lima || props.macro || props.macro_distrito || core.macroForDepartment(canonicalDept);
    const macroLabel = core.MACRO_LABELS[macro] || macro;
    const deptLabel = core.departmentLabel(canonicalDept);
    const summary = (metadata && Array.isArray(metadata.unit_summaries) ? metadata.unit_summaries : [])
      .find((item) => core.canonicalDepartment(item.departamento) === canonicalDept) || {};
    const value = (key, fallback) => summary[key] === null || summary[key] === undefined ? fallback : summary[key];
    const pc = value('pc_count', props.pequenas_ciudades_count);
    const ccppTotal = value('ccpp_total', props.ccpp_capturados_total);
    const ccppUrban = value('ccpp_urbana', props.ccpp_urbana);
    const ccppRural = hasNum(ccppTotal) && hasNum(ccppUrban) && hasNum(pc)
      ? Math.max(0, Number(ccppTotal) - Number(ccppUrban) - Number(pc))
      : null;

    return `
      <div class="map-breadcrumb detail-breadcrumbs" aria-label="Jerarquía territorial">
        <button type="button" class="breadcrumb-btn" data-kpi-nav-level="nacional" data-kpi-nav-id="PERU">Perú</button>
        <span class="breadcrumb-sep" aria-hidden="true">›</span>
        <button type="button" class="breadcrumb-btn" data-kpi-nav-level="macro" data-kpi-nav-id="${core.escapeHtml(macro)}">${core.escapeHtml(macroLabel)}</button>
        <span class="breadcrumb-sep" aria-hidden="true">›</span>
        <span class="breadcrumb-current">${core.escapeHtml(deptLabel)}</span>
      </div>
      <div class="feature-title-block">
        <span class="scope-level-badge" data-level="region">Región</span>
        <h2>${core.escapeHtml(deptLabel)}</h2>
        <p class="feature-desc">${core.fmt.format(props.distritos || 0)} distritos en ${core.fmt.format(props.provincias || 0)} provincias</p>
      </div>
      ${renderTerritorialKpis({
        ccpp_total: ccppTotal,
        pc_total: pc,
        urbano_total: ccppUrban,
        rural_total: ccppRural,
        poblacion_total: props.poblacion_distrital || 0
      }, 'data-region-kpis-grid')}
      <div class="scope-actions-bar">
        <button type="button" class="button button-secondary" data-kpi-nav-level="macro" data-kpi-nav-id="${core.escapeHtml(macro)}">↑ Subir a ${core.escapeHtml(macroLabel)}</button>
        <button type="button" class="drilldown-btn" data-drill-view="t2-n1" data-drill-dept="${core.escapeHtml(canonicalDept)}" data-drill-macro="${core.escapeHtml(macro)}">
          <span>Explorar zonas N1</span>
          <span aria-hidden="true">→</span>
        </button>
        <button type="button" class="scope-exec-btn" data-open-exec-scope>Ver en vista ejecutiva →</button>
      </div>
      <div data-scope-kpis-slot>
        <div class="detail-card"><p class="feature-desc">Consultando KPIs agregados de lluvia e inversiones…</p></div>
      </div>
      <div class="detail-card detail-censo-gaps" data-dept-censo="${core.escapeHtml(canonicalDept)}">
        <h3>Brechas de Agua y Saneamiento · Censo INEI 2017</h3>
        <div data-dept-censo-content>
          <p class="feature-desc">Consultando indicadores censales oficiales…</p>
        </div>
      </div>
    `;
  }

  function renderRainfallCard(rainfall) {
    const core = window.OlmoCore;
    const rain = window.OlmoRainfall;
    const context = rainfall || {};
    const node = context.node || null;
    const enabled = Boolean(context.enabled);
    if (!enabled) {
      return `
      <div class="detail-card detail-rainfall" data-t2-rainfall>
        <div class="rainfall-card-heading"><h3>Lluvia actual vs histórico</h3><span class="rainfall-status is-missing">Apagada</span></div>
        <p class="rainfall-state">Visualización apagada. Actívala en la leyenda para consultar esta fecha.</p>
        <div class="forecast-strip-slot" data-t2-rainfall-forecast></div>
      </div>`;
    }
    if (!node) {
      return `
      <div class="detail-card detail-rainfall" data-t2-rainfall>
        <div class="rainfall-card-heading"><h3>Lluvia actual vs histórico</h3><span class="rainfall-status is-missing">Sin dato</span></div>
        <p class="rainfall-state">Sin fila publicada para este nodo y fecha; no equivale a cero.</p>
        <div class="forecast-strip-slot" data-t2-rainfall-forecast></div>
      </div>`;
    }
    const info = rain.classInfo(node.estado);
    const rows = rain.WINDOWS.map((w) => {
      const r = node.windows && node.windows[String(w)] ? node.windows[String(w)] : null;
      if (!r) return `<tr><th scope="row">${w} d</th><td colspan="6">Sin fila</td></tr>`;
      const cls = rain.classInfo(r.classification);
      return `<tr${w === context.windowDays ? ' class="is-selected"' : ''}>
        <th scope="row">${w} d</th>
        <td>${fmtDec(r.value_mm, 1)}</td>
        <td>${fmtDec(r.baseline, 1)}</td>
        <td>${r.anomaly_pct === null || r.anomaly_pct === undefined ? '—' : `${fmtDec(r.anomaly_pct, 0)} %`}</td>
        <td>${fmtDec(r.percentile, 0)}</td>
        <td>${fmtDec(r.zscore, 2)}</td>
        <td><span class="rainfall-dot" style="background:${core.escapeHtml(cls.color)}"></span>${core.escapeHtml(cls.label)}</td>
      </tr>`;
    }).join('');
    const w = node.windows && node.windows[String(context.windowDays)] ? node.windows[String(context.windowDays)] : {};
    const inv = node.inversiones;
    const exposure = [
      `Población (censo): ${node.poblacion === null || node.poblacion === undefined ? 'sin dato' : `${fmtInt(node.poblacion)} hab.`}`,
      inv ? `Inversiones asignadas: ${fmtInt(inv.n_proyectos)} proyectos · ${fmtMoney(inv.costo_actualizado)}` : 'Inversiones: sin cruce para este nodo'
    ];
    const nonLeaf = context.level !== 't2-n2';
    const n2Button = nonLeaf
      ? `<div class="rainfall-n2"><button type="button" class="secondary-btn rainfall-n2-btn" data-rainfall-n2="${core.escapeHtml(node.node_id)}"><span>Ver unidades afectadas</span><span>→</span></button><div data-rainfall-n2-list class="rainfall-n2-list"></div></div>`
      : '';
    return `
      <div class="detail-card detail-rainfall" data-t2-rainfall>
        <div class="rainfall-card-heading"><h3>Lluvia actual vs histórico</h3><span class="rainfall-status ${node.severidad ? 'is-alert' : 'is-measured'}" style="border-color:${core.escapeHtml(info.color)}">${core.escapeHtml(info.label)}</span></div>
        <p class="rainfall-state">Fecha ${core.escapeHtml(String(rain.state.payload && rain.state.payload.fecha || ''))} · estado según acumulados de 7, 15 y 30 días · seleccionado: ${context.windowDays} d (${core.escapeHtml(rain.classInfo(w.classification).label)}).</p>
        <div class="rainfall-table-wrap">
          <table class="rainfall-windows">
            <thead><tr><th scope="col">Acum.</th><th scope="col">mm</th><th scope="col">Norm.</th><th scope="col">Var.</th><th scope="col">Pctl</th><th scope="col">SPI</th><th scope="col">Clase</th></tr></thead>
            <tbody>${rows}</tbody>
          </table>
        </div>
        <div class="forecast-strip-slot" data-t2-rainfall-forecast></div>
        <dl class="rainfall-meta">
          <div class="detail-row"><dt>Expuesto</dt><dd>${exposure.map((x) => core.escapeHtml(x)).join('<br>')}</dd></div>
          <div class="detail-row"><dt>Producto</dt><dd>${core.escapeHtml(node.product || '—')} · histórico ${core.escapeHtml(node.baseline_product || '—')}${node.product && node.baseline_product && node.product !== node.baseline_product ? ' (no comparable sin calibración)' : ' (mismo producto)'}</dd></div>
          <div class="detail-row"><dt>Cobertura / calidad</dt><dd>${fmtDec(w.valid_area_pct, 0)} % del área · ${core.escapeHtml(w.quality || '—')}</dd></div>
        </dl>
        ${n2Button}
      </div>`;
  }

  function renderT2Detail(props, view, state, rainfall) {
    const core = window.OlmoCore;
    const level = view === 't2-n2' ? 'N2' : (view === 't2-n1_5' ? 'N1.5' : 'N1');
    const isN1 = level === 'N1';
    const isN15 = level === 'N1.5';
    const isN2 = level === 'N2';
    const value = (key, fallback) => props[key] === null || props[key] === undefined ? fallback : props[key];
    const idNodo = String(value('id_nodo', 'Nodo T-v2'));
    const padre = String(value('padre', ''));
    const n1Canonico = String(value('n1_canonico', isN1 ? idNodo : padre)).split('.')[0];
    const n1Fragmento = isN2 ? String(value('n1_fragmento', value('n1_fragmento_original', padre.includes('.') ? padre : ''))) : '';
    const fragmentosN1 = Array.isArray(props.fragmentos_n1) ? props.fragmentos_n1 : [];
    const departamento = core.canonicalDepartment(value('departamento', value('unidad', '')));
    const macro = value('macro', core.macroForDepartment(departamento));
    const macroLabel = core.MACRO_LABELS[macro] || macro;
    const regionLabel = core.departmentLabel(departamento);
    const isTerminal = Boolean(props.es_terminal || props.tipo_terminal === 'fragmento_n1_hoja' || props.nivel_fuente === 'profundidad_4');
    const total = Number(value('n_ccpp', 0));
    const urban = Number(value('n_ccpp_urbana', 0));
    const small = Number(value('n_ccpp_pequena_ciudad', 0));
    const others = Number(value('n_ccpp_otros', 0));
    const rawNombre = String(value('nombre', value('name', ''))).trim();
    const rawEtiqueta = String(value('etiqueta', '')).trim();
    const displayTitle = rawNombre || (rawEtiqueta ? `Zona ${rawEtiqueta}` : formatNodeDisplay(idNodo, level, regionLabel));
    const hasDistinctCode = Boolean(idNodo && idNodo !== 'Nodo T-v2' && displayTitle !== idNodo);
    const titleHtml = hasDistinctCode
      ? `${core.escapeHtml(displayTitle)} <span class="id-chip">${core.escapeHtml(idNodo)}</span>`
      : core.escapeHtml(displayTitle);
    if (typeof document !== 'undefined') {
      const panelTitleEl = document.getElementById('panel-title');
      if (panelTitleEl) {
        panelTitleEl.innerHTML = titleHtml;
      }
    }
    const parentDisplay = formatNodeDisplay(n1Canonico, 'N1', regionLabel);
    const parentN15Display = n1Fragmento ? formatNodeDisplay(n1Fragmento, 'N1.5', regionLabel) : '';
    const breadcrumbs = `
      <div class="map-breadcrumb detail-breadcrumbs" aria-label="Jerarquía territorial">
        <button type="button" class="breadcrumb-btn" data-select-macro="${core.escapeHtml(macro)}">${core.escapeHtml(macroLabel)}</button>
        <span class="breadcrumb-sep" aria-hidden="true">›</span>
        <button type="button" class="breadcrumb-btn" data-select-dept="${core.escapeHtml(departamento)}" data-select-macro="${core.escapeHtml(macro)}">${core.escapeHtml(regionLabel)}</button>
        <span class="breadcrumb-sep" aria-hidden="true">›</span>
        ${!isN1 && n1Canonico
          ? `<button type="button" class="breadcrumb-btn" data-t2-view="t2-n1" data-t2-dept="${core.escapeHtml(departamento)}" data-t2-macro="${core.escapeHtml(macro)}">${core.escapeHtml(parentDisplay)}</button><span class="breadcrumb-sep" aria-hidden="true">›</span>`
          : ''}
        ${isN2 && n1Fragmento
          ? `<button type="button" class="breadcrumb-btn" data-t2-view="t2-n1_5" data-t2-dept="${core.escapeHtml(departamento)}" data-t2-macro="${core.escapeHtml(macro)}" data-t2-parent="${core.escapeHtml(n1Canonico)}" data-t2-parent-view="t2-n1">${core.escapeHtml(parentN15Display)}</button><span class="breadcrumb-sep" aria-hidden="true">›</span>`
          : ''}
        <span class="breadcrumb-current">${core.escapeHtml(displayTitle)}</span>
      </div>`;
    const badgeHtml = isN2
      ? `<span class="scope-level-badge" data-level="n2">Unidad Operativa (N2)</span>`
      : (isN15
        ? `<span class="scope-level-badge" data-level="n1_5">Subzona Operativa (N1.5)</span>`
        : `<span class="scope-level-badge" data-level="n1">Zona Operativa (N1)</span>`);
    const pobRaw = value('pob', value('pob_ccpp', value('poblacion_censada', null)));
    const upActionHtml = isN2 && n1Fragmento
      ? `<button type="button" class="button button-secondary" data-t2-view="t2-n1_5" data-t2-dept="${core.escapeHtml(departamento)}" data-t2-macro="${core.escapeHtml(macro)}" data-t2-parent="${core.escapeHtml(n1Canonico)}" data-t2-parent-view="t2-n1">↑ Subir a ${core.escapeHtml(parentN15Display || 'Subzona N1.5')}</button>`
      : (isN15 && n1Canonico
        ? `<button type="button" class="button button-secondary" data-t2-view="t2-n1" data-t2-dept="${core.escapeHtml(departamento)}" data-t2-macro="${core.escapeHtml(macro)}">↑ Subir a ${core.escapeHtml(parentDisplay || 'Zonas N1')}</button>`
        : `<button type="button" class="button button-secondary" data-kpi-nav-level="region" data-kpi-nav-id="${core.escapeHtml(departamento)}">↑ Subir a ${core.escapeHtml(regionLabel)}</button>`);
    const subzoneCountText = fragmentosN1.length > 0
      ? ` · ${core.fmt.format(fragmentosN1.length)} subzonas N1.5`
      : '';
    const subzoneBtnLabel = fragmentosN1.length > 0
      ? `Ver las ${core.fmt.format(fragmentosN1.length)} subzonas (N1.5)`
      : 'Ver subzonas (N1.5)';
    const description = isN1
      ? `Subdivisión intrarregional en zonas operativas por departamento${subzoneCountText}`
      : (isN2
        ? `Unidad operativa de nivel N2 para focalización local y monitoreo · Pertenece a ${core.escapeHtml(parentN15Display || parentDisplay)}`
        : `Subzona operativa para focalización de inversiones y monitoreo hidrometeorológico · Pertenece a ${core.escapeHtml(parentDisplay)}`);
    return `
      ${breadcrumbs}
      <div class="feature-title-block">
        ${badgeHtml}
        <h2>${titleHtml}</h2>
        <p class="feature-desc">${description}</p>
      </div>
      ${isTerminal && isN15 ? `
      <div class="detail-card terminal-notice">
        <h3>Subzona terminal de fuente</h3>
        <p class="feature-desc">${core.escapeHtml(props.mensaje_ui || 'Esta subzona no tiene subdivisión interna adicional; se conserva su geometría y sus estadísticas agregadas.')}</p>
      </div>` : ''}
      ${isN1 ? `
        <div class="drilldown-actions">
          <button type="button" class="drilldown-btn" data-drill-view="t2-n1_5" data-drill-dept="${core.escapeHtml(departamento)}" data-drill-macro="${core.escapeHtml(macro)}" data-t2-parent="${core.escapeHtml(idNodo)}" data-t2-parent-view="t2-n1">
            <span>${subzoneBtnLabel}</span>
            <span aria-hidden="true">→</span>
          </button>
        </div>` : ''}
      ${renderTerritorialKpis({
        ccpp_total: total,
        pc_total: small,
        urbano_total: urban,
        rural_total: others,
        poblacion_total: pobRaw
      })}
      <div class="scope-actions-bar">
        ${upActionHtml}
        <button type="button" class="scope-exec-btn" data-open-exec-scope>Ver en vista ejecutiva →</button>
      </div>
      ${renderRainfallCard(rainfall)}
      <div class="detail-card detail-investments" data-t2-investments data-investment-level="${core.escapeHtml(view)}" data-investment-id="${core.escapeHtml(idNodo)}">
        <h3>Inversiones agregadas</h3>
        <div class="feature-desc" data-t2-investments-state>Consultando el agregado de proyectos para este ámbito…</div>
      </div>
      <div class="detail-card detail-censo-gaps" data-t2-censo-gaps data-censo-level="${core.escapeHtml(view)}" data-censo-id="${core.escapeHtml(idNodo)}">
        <h3>Brechas de Agua y Saneamiento · Censo INEI 2017</h3>
        <div data-t2-censo-state><p class="feature-desc">Consultando indicadores censales del nodo…</p></div>
      </div>
      <div class="detail-card ccpp-definition">
        <h3>Clasificación de CCPP</h3>
        <p class="feature-desc">Se usa la población observada del censo en el CCPP, no la categoría censal ni la población imputada. Pequeña ciudad: 2 000 ≤ población &lt; 15 000; zona urbana: población ≥ 15 000; Rural / otros: población &lt; 2 000, cero o sin dato.</p>
      </div>
      <div class="detail-card hierarchy-definition">
        <h3>Jerarquía institucional SUNASS</h3>
        <p class="feature-desc">El color base identifica el departamento; el patrón de borde distingue cada zona operativa (N1) y sus subzonas (N1.5). Esta partición permite la priorización territorial de inversiones y alertas sin perder la trazabilidad administrativa.</p>
      </div>
    `;
  }

  window.OlmoDetailPanel = {
    renderMacroDetail,
    renderRegionDetail,
    renderT2Detail,
    renderScopeKpiFicha,
    renderTerritorialKpis,
    renderScopeRainfallSummaryCard,
    renderScopeInvestmentsSummaryCard,
    renderScopeActionsBar
  };
})(window);
