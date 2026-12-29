/**
 * Tab 4 · Interrupciones · Matriz de gravedad (duración × conexiones afectadas) y resumen por macrorregión.
 * Basado en Matriz de gravedad.html sobre datos reales de SUNASS (base saneada y cruda).
 * Version: 20261117-01
 */
(function (window) {
  'use strict';

  if (!window.OlmoTabRegistry || !window.OlmoExecutiveContext) return;

  var registry = window.OlmoTabRegistry;
  var executive = window.OlmoExecutiveContext;
  var activeRenderSeq = 0;

  var NIVELES = ['Bajo', 'Medio', 'Alto', 'Critico'];
  var NIVEL_LABELS = { Bajo: 'Bajo', Medio: 'Medio', Alto: 'Alto', Critico: 'Crítico' };
  var ESTADOS_META = [
    { key: 'vigente', label: 'Vigente ahora' },
    { key: 'abierto_antiguo', label: 'Abierto sin cierre (antiguo)' },
    { key: 'cerrado', label: 'Cerrado' },
    { key: 'programado', label: 'Programado a futuro' }
  ];
  var ESTADO_BADGE = {
    activo_vigente: 'Vigente',
    abierto_antiguo: 'Abierto antiguo',
    cerrado: 'Cerrado',
    programado_futuro: 'Programado'
  };
  var TIPOS_META = [
    { key: 'programado', label: 'Programados' },
    { key: 'no_programado', label: 'No programados' }
  ];
  var BASES_META = [
    { key: 'saneada', label: 'Saneada' },
    { key: 'cruda', label: 'Cruda' }
  ];

  var state = {
    anios: new Set(),
    desde: '2024-01-01',
    hasta: '2026-12-31',
    estados: new Set(['vigente', 'abierto_antiguo', 'cerrado']),
    tipos: new Set(['programado', 'no_programado']),
    macro: '',
    departamento: '',
    nivel: '',
    nodeId: '',
    nodeLabel: '',
    base: 'saneada',
    selectedCell: null,
    detailLimit: 50,
    lastScopeKey: ''
  };

  var fmtInt = executive.fmtNumber;
  var fmtPct1 = function (val, total) {
    if (!total) return '';
    return new Intl.NumberFormat('es-PE', { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format((100 * val) / total) + ' %';
  };

  function mapGlobalMacro(macroName) {
    var m = String(macroName || '').trim().toLowerCase();
    if (!m) return '';
    if (m.indexOf('norte') !== -1) return 'Norte';
    if (m.indexOf('centro') !== -1) return 'Centro';
    if (m.indexOf('sur') !== -1) return 'Sur';
    if (m.indexOf('oriente') !== -1 || m.indexOf('amazon') !== -1) return 'Oriente';
    if (m.indexOf('lima') !== -1) return 'Lima';
    return '';
  }

  function buildQueryUrl() {
    var params = new URLSearchParams();
    params.set('desde', state.desde);
    params.set('hasta', state.hasta);
    params.set('base', state.base);
    params.set('estados', state.estados.size ? Array.from(state.estados).join(',') : 'none');
    params.set('tipos', state.tipos.size ? Array.from(state.tipos).join(',') : 'none');
    if ((state.nivel === 'n1' || state.nivel === 'n1_5' || state.nivel === 'n2') && state.nodeId) {
      params.set('nivel', state.nivel);
      params.set('node_id', state.nodeId);
    } else {
      if (state.macro) params.set('macro', state.macro);
      if (state.departamento) params.set('departamento', state.departamento);
    }
    if (state.selectedCell) {
      params.set('cell', state.selectedCell[0] + ',' + state.selectedCell[1]);
      params.set('offset', '0');
      params.set('limit', String(state.detailLimit));
    }
    return '/api/v1/olmoearth/metrics/interrupciones/matriz/?' + params.toString();
  }

  function renderChips(items, isPressed) {
    return items.map(function (it) {
      var pressed = isPressed(it.key) ? 'true' : 'false';
      return '<button type="button" class="interr-chip" data-interr-chip="' + executive.escapeHtml(it.group) + '" data-interr-key="' + executive.escapeHtml(it.key) + '" aria-pressed="' + pressed + '">' + executive.escapeHtml(it.label) + '</button>';
    }).join('');
  }

  function renderFiltersCardHtml(years) {
    var yearList = Array.isArray(years) && years.length ? years : [2024, 2025, 2026];
    var yearChips = yearList.map(function (y) { return { group: 'anio', key: String(y), label: String(y) }; });
    var estChips = ESTADOS_META.map(function (e) { return { group: 'estado', key: e.key, label: e.label }; });
    var tipoChips = TIPOS_META.map(function (t) { return { group: 'tipo', key: t.key, label: t.label }; });
    var baseChips = BASES_META.map(function (b) { return { group: 'base', key: b.key, label: b.label }; });
    return '<article class="exec-bento-card interr-panel" aria-label="Filtros de interrupciones">' +
      '<div class="interr-filters">' +
        '<div class="interr-f"><span class="interr-lab">Año de inicio</span><div class="interr-chips">' + renderChips(yearChips, function (k) { return state.anios.has(k); }) + '</div></div>' +
        '<div class="interr-f"><span class="interr-lab">Rango de fechas (inicio del corte)</span><div class="interr-dates"><input type="date" id="interr-desde" aria-label="Desde" value="' + executive.escapeHtml(state.desde) + '"><input type="date" id="interr-hasta" aria-label="Hasta" value="' + executive.escapeHtml(state.hasta) + '"></div></div>' +
        '<div class="interr-f"><span class="interr-lab">Estado del corte</span><div class="interr-chips">' + renderChips(estChips, function (k) { return state.estados.has(k); }) + '</div></div>' +
        '<div class="interr-f"><span class="interr-lab">Tipo</span><div class="interr-chips">' + renderChips(tipoChips, function (k) { return state.tipos.has(k); }) + '</div></div>' +
        '<div class="interr-f"><span class="interr-lab">Base de cálculo</span><div class="interr-chips">' + renderChips(baseChips, function (k) { return state.base === k; }) + '</div></div>' +
      '</div>' +
    '</article>';
  }

  function renderView(container, data, context) {
    var tiles = data.tiles || {};
    var clasificados = Number(tiles.clasificados || 0);
    var matrix = Array.isArray(data.matrix) ? data.matrix : [];
    var sevGrid = Array.isArray(data.sev_grid) ? data.sev_grid : [];
    var rowLabels = Array.isArray(data.row_labels) ? data.row_labels : [];
    var colLabels = Array.isArray(data.col_labels) ? data.col_labels : [];
    var byMacro = Array.isArray(data.by_macro) ? data.by_macro : [];
    var macroTotal = data.by_macro_total || {};
    var years = Array.isArray(data.years) && data.years.length ? data.years : [2024, 2025, 2026];
    var lastLoad = data.last_load && data.last_load.finished_at
      ? String(data.last_load.finished_at).slice(0, 10)
      : 'Sin carga';

    var tilesHtml = ['Critico', 'Alto', 'Medio', 'Bajo'].map(function (sev) {
      var count = Number(tiles[sev] || 0);
      var pct = clasificados ? (' · ' + fmtPct1(count, clasificados)) : '';
      return '<div class="interr-tile is-' + sev.toLowerCase() + '">' +
        '<div class="interr-tile-n">' + fmtInt(count) + '</div>' +
        '<div class="interr-tile-l">' + executive.escapeHtml(NIVEL_LABELS[sev] + pct) + '</div>' +
        '</div>';
    }).join('') +
      '<div class="interr-tile"><div class="interr-tile-n">' + fmtInt(tiles.sin || 0) + '</div><div class="interr-tile-l">Sin clasificar (falta duración o conexiones)</div></div>' +
      '<div class="interr-tile"><div class="interr-tile-n">' + fmtInt(tiles.tot || 0) + '</div><div class="interr-tile-l">Eventos en el filtro</div></div>';

    var matrixHtml = '<thead><tr><th class="interr-rh">Tiempo de corte</th>' +
      colLabels.map(function (c) { return '<th>' + executive.escapeHtml(c) + '</th>'; }).join('') +
      '</tr></thead><tbody>' +
      matrix.map(function (row, ri) {
        return '<tr><th class="interr-rh">' + executive.escapeHtml(rowLabels[ri] || '') + '</th>' +
          row.map(function (val, ci) {
            var sev = (sevGrid[ri] && sevGrid[ri][ci]) || 'Bajo';
            var isSel = state.selectedCell && state.selectedCell[0] === ri && state.selectedCell[1] === ci;
            var pct = clasificados ? ('<span class="interr-cell-s">' + fmtPct1(val, clasificados) + '</span>') : '';
            return '<td class="interr-cell is-' + sev + (isSel ? ' is-sel' : '') + '">' +
              '<button type="button" class="interr-cell-btn" data-interr-cell-r="' + ri + '" data-interr-cell-c="' + ci + '" aria-pressed="' + (isSel ? 'true' : 'false') + '" aria-label="' + executive.escapeHtml((rowLabels[ri] || '') + ', ' + (colLabels[ci] || '') + ' conexiones, ' + NIVEL_LABELS[sev] + ': ' + val + ' eventos') + '">' +
              '<span class="interr-cell-c">' + fmtInt(val) + '</span>' +
              '<span class="interr-cell-t">' + executive.escapeHtml(NIVEL_LABELS[sev]) + '</span>' +
              pct + '</button></td>';
          }).join('') + '</tr>';
      }).join('') + '</tbody>';

    var legendHtml = NIVELES.map(function (n) {
      return '<span><i class="is-' + n + '"></i>' + executive.escapeHtml(NIVEL_LABELS[n]) + '</span>';
    }).join('');

    var detailHtml = '';
    if (state.selectedCell && data.detail) {
      var d = data.detail;
      var events = Array.isArray(d.events) ? d.events : [];
      var detailRows = events.map(function (ev) {
        var estLabel = ESTADO_BADGE[ev.vigencia] || ev.vigencia || '—';
        var tipoLabel = ev.tipo === 'PROGRAMADA' ? 'Programado' : 'No programado';
        return '<tr>' +
          '<td class="num">' + executive.escapeHtml(ev.id) + '</td>' +
          '<td class="nowrap">' + executive.escapeHtml(ev.inicio || '—') + '</td>' +
          '<td class="nowrap">' + executive.escapeHtml(ev.fin_estimado || '—') + '</td>' +
          '<td>' + executive.escapeHtml(estLabel) + '</td>' +
          '<td>' + executive.escapeHtml(tipoLabel) + '</td>' +
          '<td>' + executive.escapeHtml(ev.eps || '—') + '</td>' +
          '<td>' + executive.escapeHtml(ev.sector || '—') + '</td>' +
          '<td>' + executive.escapeHtml(ev.distrito || '—') + '</td>' +
          '<td>' + executive.escapeHtml(ev.motivo || '—') + '</td>' +
          '<td class="num">' + fmtInt(ev.conexiones) + '</td>' +
          '<td class="num">' + executive.fmtNumber(ev.horas, 1) + '</td>' +
          '<td class="num">' + fmtInt(ev.conexiones_hora) + '</td>' +
          '</tr>';
      }).join('');

      var remaining = Math.max(0, Number(d.total || 0) - events.length);
      detailHtml = '<article class="exec-bento-card interr-panel" id="interr-detalle">' +
        '<div class="interr-dh"><h3>Detalle: ' + executive.escapeHtml(d.row_label + ' · ' + d.col_label + ' conexiones') + ' <span class="interr-badge is-' + executive.escapeHtml(d.severity) + '">' + executive.escapeHtml(NIVEL_LABELS[d.severity] || d.severity) + '</span></h3>' +
        '<button type="button" class="interr-chip" id="interr-cerrar-detalle">Cerrar detalle</button></div>' +
        '<p class="interr-axis">' + fmtInt(d.total || 0) + ' eventos, ordenados por conexiones-hora (mayor primero). Valores en base ' + executive.escapeHtml(state.base) + '.</p>' +
        (events.length
          ? '<div class="interr-detail-scroll"><table class="interr-detail-table"><thead><tr><th class="num">ID</th><th>Inicio</th><th>Fin estimado</th><th>Estado</th><th>Tipo</th><th>EPS</th><th>Sector</th><th>Distrito</th><th>Motivo</th><th class="num">Conexiones</th><th class="num">Horas</th><th class="num">Con.-hora</th></tr></thead><tbody>' + detailRows + '</tbody></table></div>'
          : '<p>No hay eventos en esta celda con los filtros actuales.</p>') +
        (remaining > 0 ? '<button type="button" class="interr-chip interr-more" id="interr-mas-detalle">Mostrar ' + Math.min(50, remaining) + ' más (quedan ' + fmtInt(remaining) + ')</button>' : '') +
        '</article>';
    }

    var isNationalScope = !state.macro && !state.departamento && !state.nodeId;
    var snapshot = executive.stateSnapshot();
    var scopeTitle = state.nodeId
      ? (state.nodeLabel || ((state.nivel === 'n2' ? 'N2 ' : (state.nivel === 'n1_5' ? 'N1.5 ' : 'N1 ')) + state.nodeId))
      : (state.departamento
        ? executive.scopeLabel(snapshot)
        : (state.macro ? ('Macrorregión ' + state.macro) : 'todo el Perú'));
    var scopeMeta = data.scope_meta || {};
    var atribucionNivel = data.atribucion_nivel || scopeMeta.atribucion_nivel || '';
    var inheritedBadgeHtml = atribucionNivel === 'n1_5_heredada'
      ? '<span class="investment-status-chip" title="Las interrupciones en N2 se atribuyen desde su subzona padre N1.5">Atribución heredada N1.5</span>'
      : '';
    var geoNoteHtml = atribucionNivel === 'n1_5_heredada'
      ? '<p class="interr-note"><b>Atribución heredada (N2 ← N1.5).</b> Las interrupciones del servicio SUNASS no se desagregan por debajo de N1.5; para esta subzona N2 se muestran los eventos atribuidos geoespacialmente a su subzona padre N1.5 (<code>SectorConciliacion</code>). Los eventos sin geometría de sector confiable se contabilizan en los niveles regional, macrorregional y nacional.</p>'
      : (scopeMeta.matching_mode === 'geoespacial_t2'
        ? '<p class="interr-note"><b>Cobertura geoespacial (N1 / N1.5).</b> En niveles subregionales las interrupciones se asignan por solape espacial del sector de corte (<code>SectorConciliacion</code>). Los eventos sin geometría de sector confiable se contabilizan en los niveles regional, macrorregional y nacional, pero se excluyen de N1/N1.5.</p>'
        : '');

    var macroSummaryHtml = isNationalScope
      ? '<article class="exec-bento-card interr-panel">' +
          '<div class="exec-bento-head"><h3>Resumen por macrorregión</h3></div>' +
          '<p class="interr-axis">Distribución nacional de interrupciones por macrorregión para los filtros activos.</p>' +
          '<div class="interr-scroll"><table class="interr-macro-table" id="interr-resumen"><thead><tr><th>Macrorregión</th><th>Crítico</th><th>Alto</th><th>Medio</th><th>Bajo</th><th>Sin clasificar</th><th>Total</th></tr></thead><tbody>' +
          byMacro.map(function (r) {
            return '<tr>' +
              '<td>' + executive.escapeHtml(r.macro) + '</td>' +
              '<td>' + fmtInt(r.Critico) + '</td>' +
              '<td>' + fmtInt(r.Alto) + '</td>' +
              '<td>' + fmtInt(r.Medio) + '</td>' +
              '<td>' + fmtInt(r.Bajo) + '</td>' +
              '<td>' + fmtInt(r.sin) + '</td>' +
              '<td>' + fmtInt(r.tot) + '</td>' +
              '</tr>';
          }).join('') +
          '<tr class="interr-macro-tot"><td>Total</td><td>' + fmtInt(macroTotal.Critico) + '</td><td>' + fmtInt(macroTotal.Alto) + '</td><td>' + fmtInt(macroTotal.Medio) + '</td><td>' + fmtInt(macroTotal.Bajo) + '</td><td>' + fmtInt(macroTotal.sin) + '</td><td>' + fmtInt(macroTotal.tot) + '</td></tr>' +
          '</tbody></table></div>' +
        '</article>'
      : '';

    container.innerHTML =
      '<div class="exec-section-header">' +
        '<div><p class="eyebrow">Continuidad del servicio · SUNASS · ' + executive.escapeHtml(scopeTitle) + '</p>' +
        '<h2>Matriz de gravedad de interrupciones</h2>' +
        '<p>Cada evento se ubica por duración del corte y conexiones afectadas sobre la base <code>interrupciones_sunass</code> (saneamiento y crudo), filtrado según la zonificación activa del mapa.</p></div>' +
        '<div class="exec-actions-group">' + inheritedBadgeHtml + '<span class="investment-status-chip is-available">Última carga: ' + executive.escapeHtml(lastLoad) + '</span></div>' +
      '</div>' +

      renderFiltersCardHtml(years) +

      '<section class="interr-tiles" aria-label="Resumen por nivel de gravedad">' + tilesHtml + '</section>' +

      '<article class="exec-bento-card interr-panel">' +
        '<div class="exec-bento-head"><h3>Matriz de gravedad <span class="interr-sub-inline">· ' + executive.escapeHtml(scopeTitle + ', base ' + state.base) + '</span></h3></div>' +
        '<p class="interr-axis">Filas: tiempo de corte. Columnas: conexiones afectadas. Cada celda muestra cuántos eventos caen ahí; haz clic en una para ver sus cortes.</p>' +
        '<div class="interr-scroll"><table class="interr-matrix" id="interr-matriz">' + matrixHtml + '</table></div>' +
        '<div class="interr-legend">' + legendHtml + '</div>' +
      '</article>' +

      detailHtml +

      macroSummaryHtml +

      geoNoteHtml +

      '<p class="interr-note"><b>Cómo leer.</b> “Vigente ahora” son cortes con inicio reciente y sin cierre. “Abierto sin cierre (antiguo)” son registros que siguen como <i>servicio interrumpido</i> sin fecha de cierre pero con meses de antigüedad; no deben leerse como cortes en curso. “Programado a futuro” no tiene duración y siempre queda sin clasificar. <b>Base saneada</b> excluye duplicados, atípicos y duraciones no plausibles (<code>saneamiento-v1</code>), por eso hay más eventos sin clasificar. <b>Base cruda</b> usa los valores tal como los derivó el importador. Los umbrales de la matriz son límites inferiores inclusivos (4 h entra en 4–8 h).</p>';

    bindEvents(container, context);
  }

  function bindEvents(container, context) {
    container.querySelectorAll('[data-interr-chip]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var group = btn.dataset.interrChip;
        var key = btn.dataset.interrKey;
        if (group === 'anio') {
          if (state.anios.has(key)) state.anios.delete(key);
          else state.anios.add(key);
          if (state.anios.size) {
            var sorted = Array.from(state.anios).sort();
            state.desde = sorted[0] + '-01-01';
            state.hasta = sorted[sorted.length - 1] + '-12-31';
          } else {
            state.desde = '2024-01-01';
            state.hasta = '2026-12-31';
          }
        } else if (group === 'estado') {
          if (state.estados.has(key)) state.estados.delete(key);
          else state.estados.add(key);
        } else if (group === 'tipo') {
          if (state.tipos.has(key)) state.tipos.delete(key);
          else state.tipos.add(key);
        } else if (group === 'base') {
          state.base = key;
        }
        state.detailLimit = 50;
        renderTab(container, context);
      });
    });

    var desdeEl = container.querySelector('#interr-desde');
    if (desdeEl) {
      desdeEl.addEventListener('change', function () {
        state.desde = desdeEl.value || '2024-01-01';
        state.anios.clear();
        renderTab(container, context);
      });
    }
    var hastaEl = container.querySelector('#interr-hasta');
    if (hastaEl) {
      hastaEl.addEventListener('change', function () {
        state.hasta = hastaEl.value || '2026-12-31';
        state.anios.clear();
        renderTab(container, context);
      });
    }

    var matrixEl = container.querySelector('#interr-matriz');
    if (matrixEl) {
      matrixEl.addEventListener('click', function (e) {
        var cell = e.target && e.target.closest ? e.target.closest('.interr-cell') : null;
        if (!cell) return;
        var btn = cell.querySelector('[data-interr-cell-r]');
        if (!btn) return;
        var r = Number(btn.dataset.interrCellR);
        var c = Number(btn.dataset.interrCellC);
        var same = state.selectedCell && state.selectedCell[0] === r && state.selectedCell[1] === c;
        state.selectedCell = same ? null : [r, c];
        state.detailLimit = 50;
        renderTab(container, context, Boolean(state.selectedCell));
      });
    }

    var closeBtn = container.querySelector('#interr-cerrar-detalle');
    if (closeBtn) {
      closeBtn.addEventListener('click', function () {
        state.selectedCell = null;
        renderTab(container, context);
      });
    }
    var moreBtn = container.querySelector('#interr-mas-detalle');
    if (moreBtn) {
      moreBtn.addEventListener('click', function () {
        state.detailLimit += 50;
        renderTab(container, context);
      });
    }
  }

  var renderTab = async function (container, context, scrollToDetail) {
    var seq = ++activeRenderSeq;
    var snapshot = executive.stateSnapshot();
    var ctx = executive.kpisContext(snapshot);
    var isSubRegional = Boolean(ctx && (ctx.nivel === 'n1' || ctx.nivel === 'n1_5' || ctx.nivel === 'n2') && ctx.id);
    var activeNivel = isSubRegional ? ctx.nivel : '';
    var activeNodeId = isSubRegional ? String(ctx.id).trim() : '';
    var scopeKey = [
      snapshot.macro || '',
      snapshot.department || '',
      activeNivel,
      activeNodeId
    ].join('|');
    if (state.lastScopeKey !== scopeKey) {
      state.lastScopeKey = scopeKey;
      state.nivel = activeNivel;
      state.nodeId = activeNodeId;
      state.nodeLabel = isSubRegional ? (ctx.label || '') : '';
      state.macro = isSubRegional ? '' : mapGlobalMacro(snapshot.macro);
      state.departamento = isSubRegional ? '' : (snapshot.department ? String(snapshot.department).trim().toUpperCase() : '');
      state.selectedCell = null;
    }

    container.setAttribute('aria-busy', 'true');
    if (!container.querySelector('#interr-matriz')) {
      container.innerHTML = renderFiltersCardHtml([2024, 2025, 2026]) +
        '<div class="exec-loading-state" role="status"><span class="loading-dot" aria-hidden="true"></span><div><h2>Cargando matriz de gravedad</h2><p>Consultando interrupciones del servicio SUNASS.</p></div></div>';
    }

    try {
      var url = buildQueryUrl();
      var data = await executive.apiFetch(url, { key: 'exec-interr', ttl: 120000 });
      if (seq !== activeRenderSeq) return;
      renderView(container, data || {}, context);
      container.setAttribute('aria-busy', 'false');
      if (scrollToDetail) {
        var det = container.querySelector('#interr-detalle');
        if (det) det.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      }
    } catch (error) {
      if (error && error.name === 'AbortError') return;
      if (seq !== activeRenderSeq) return;
      container.innerHTML = '<div class="exec-error-state" role="alert"><div><h2>No se pudo cargar la matriz de interrupciones</h2><p>' + executive.escapeHtml((error && error.message) || 'Error consultando el servicio.') + '</p><button class="button button-secondary" type="button" data-interr-retry>Reintentar</button></div></div>';
      container.setAttribute('aria-busy', 'false');
      var retry = container.querySelector('[data-interr-retry]');
      if (retry) retry.addEventListener('click', function () { renderTab(container, context); });
    }
  };

  registry.registerTab('interrupciones', {
    id: 'interrupciones',
    title: '4. Interrupciones',
    enabled: true,
    render: renderTab
  });
})(window);
