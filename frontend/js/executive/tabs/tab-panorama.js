/**
 * Tab 1 · Panorama territorial · Vista Ejecutiva sin interferencia del mapa.
 * Sincronizado con todos los niveles: nacional -> macro -> region -> n1 -> n1_5.
 */
(function (window) {
  'use strict';

  if (!window.OlmoTabRegistry || !window.OlmoExecutiveContext) return;

  var registry = window.OlmoTabRegistry;
  var executive = window.OlmoExecutiveContext;
  var core = window.OlmoCore || {};

  var sortState = { key: 'ccpp_total', dir: 'desc' };
  var activeRenderSeq = 0;
  var PAGE_SIZE = 50;
  var currentPage = 1;
  var lastScopeKey = '';

  var LEVEL_LABELS = {
    nacional: 'Nacional',
    macro: 'Macrorregión',
    region: 'Región / Departamento',
    n1: 'Zona Operativa N1',
    n1_5: 'Subzona Operativa N1.5',
    n2: 'Subzona Operativa N2'
  };

  var CHILD_TITLES = {
    nacional: 'Comparativo por Macrorregiones',
    macro: 'Comparativo por Regiones',
    region: 'Comparativo por Zonas Operativas (N1)',
    n1: 'Comparativo por Subzonas Operativas (N1.5)',
    n1_5: 'Comparativo por Subzonas Operativas (N2)',
    n2: 'Detalle de Subzona Operativa (N2)'
  };

  var CENSO_LABELS = {
    agua_red_publica_pct: 'Agua por red pública',
    continuidad_24h_pct: 'Continuidad 24h',
    saneamiento_red_pct: 'Alcantarillado por red',
    nbi_pct: 'Población con NBI ≥ 1',
    poblacion_censada: 'Población censada',
    viviendas_ocupadas: 'Viviendas ocupadas',
    ccpp_total: 'CCPP totales'
  };

  var normText = core.normalizeText;

  function rainBadgeHtml(lluvia) {
    if (!lluvia || lluvia.disponible === false) {
      return executive.rainSeverityBadgeHtml('sin_dato', false);
    }
    return executive.rainSeverityBadgeHtml(lluvia.estado || 'normal', true);
  }

  function progressBarHtml(pctVal, tone) {
    if (!executive.isFiniteNum(pctVal)) {
      return '<div class="exec-progress-cell"><span class="exec-muted-val">Sin dato</span></div>';
    }
    var raw = Number(pctVal);
    var clamped = Math.max(0, Math.min(100, raw));
    var cls = tone || (raw >= 70 ? 'is-high' : (raw >= 35 ? 'is-mid' : 'is-low'));
    return '<div class="exec-progress-cell">' +
      '<div class="exec-progress-track" aria-hidden="true"><div class="exec-progress-fill ' + cls + '" style="width:' + clamped.toFixed(1) + '%"></div></div>' +
      '<span class="exec-progress-label">' + executive.fmtPct(raw, 1) + '</span>' +
      '</div>';
  }

  function summaryBentoHtml(data) {
    var terr = (data && data.territorio) || {};
    var inv = (data && data.inversiones) || {};
    var rain = (data && data.lluvia) || {};
    var d = executive.computeDerivedMetrics(data);

    var urbanoPct = executive.isFiniteNum(d.urbanoPct) ? Math.max(0, Math.min(100, d.urbanoPct)) : null;
    var ruralPct = executive.isFiniteNum(d.ruralidadPct) ? Math.max(0, Math.min(100, d.ruralidadPct)) : null;

    var compositionBar = (urbanoPct !== null || ruralPct !== null)
      ? '<div class="exec-comp-wrap">' +
          '<div class="exec-comp-head"><span>Composición CCPP</span><span>Urbano ' + executive.fmtPct(urbanoPct, 1) + ' · Rural/Otros ' + executive.fmtPct(ruralPct, 1) + '</span></div>' +
          '<div class="exec-comp-bar" aria-hidden="true">' +
            '<span class="exec-comp-urb" style="width:' + (urbanoPct || 0).toFixed(1) + '%"></span>' +
            '<span class="exec-comp-rur" style="width:' + (ruralPct || 0).toFixed(1) + '%"></span>' +
          '</div>' +
        '</div>'
      : '';

    var terrCard = '<article class="exec-bento-card">' +
      '<div class="exec-bento-head"><h3>Estructura y Cobertura Territorial</h3><span class="exec-bento-tag">Cartografía T2</span></div>' +
      '<div class="exec-metric-grid">' +
        '<div><span>CCPP totales</span><strong>' + executive.fmtNumber(terr.ccpp_total) + '</strong></div>' +
        '<div><span>Pequeñas Ciudades (PC)</span><strong>' + executive.fmtNumber(terr.pc_total) + '</strong><small>Exposición PC: ' + executive.fmtPct(d.pcPct, 1) + '</small></div>' +
        '<div><span>Zona urbana</span><strong>' + executive.fmtNumber(terr.urbano_total) + '</strong><small>' + executive.fmtPct(d.urbanoPct, 1) + ' del universo</small></div>' +
        '<div><span>Rural / otros</span><strong>' + executive.fmtNumber(terr.rural_total) + '</strong><small>Índice ruralidad: ' + executive.fmtPct(d.ruralidadPct, 1) + '</small></div>' +
        '<div><span>Población total</span><strong>' + executive.fmtNumber(terr.poblacion_total) + '</strong></div>' +
        '<div><span>Unidades N1 / N1.5</span><strong>' + executive.fmtNumber(terr.n_n1) + ' / ' + executive.fmtNumber(terr.n_n1_5) + '</strong></div>' +
      '</div>' +
      compositionBar +
      '</article>';

    var invAvailable = inv && inv.disponible !== false;
    var tipoMix = invAvailable ? executive.groupTipoMix(inv.por_tipo) : [];
    var tipoBarHtml = tipoMix.length
      ? '<div class="exec-comp-wrap"><div class="exec-comp-head"><span>Composición de cartera por tipo</span><span>' + executive.fmtNumber(inv.total_proyectos) + ' proyectos</span></div>' + executive.stackedBarHtml(tipoMix, 'Composición de cartera por tipo') + '</div>'
      : '';
    var ratioPimText = executive.isFiniteNum(d.ratioDevengadoPim) ? executive.fmtNumber(d.ratioDevengadoPim, 2) + '×' : 'Sin dato';

    var finCard = '<article class="exec-bento-card">' +
      '<div class="exec-bento-head"><h3>Desempeño Financiero e Intensidad</h3><span class="exec-bento-tag">MEF / SSI + Territorio</span></div>' +
      (invAvailable
        ? '<div class="exec-metric-grid">' +
            '<div><span>Proyectos / PIM por CCPP</span><strong>' + executive.fmtNumber(inv.total_proyectos) + '</strong><small>PIM/CCPP: ' + executive.fmtMoneyCompact(d.pimPerCcpp || d.pimPorCcpp) + '</small></div>' +
            '<div><span>Costo actualizado</span><strong title="' + executive.escapeHtml(executive.fmtMoney(inv.costo_actualizado_total)) + '">' + executive.fmtMoneyCompact(inv.costo_actualizado_total) + '</strong><small>Per cápita: ' + executive.fmtMoney(d.costoPerCapita) + '</small></div>' +
            '<div><span>PIM vigente / Devengado acum.</span><strong title="' + executive.escapeHtml(executive.fmtMoney(inv.pim_total)) + '">' + executive.fmtMoneyCompact(inv.pim_total) + '</strong><small>Dev. acum.: ' + executive.fmtMoneyCompact(inv.devengado_total) + ' (' + ratioPimText + ' PIM)</small></div>' +
            '<div><span>Brecha / Saldo por ejecutar</span><strong class="is-accent-danger" title="' + executive.escapeHtml(executive.fmtMoney(d.brechaFinanciera)) + '">' + executive.fmtMoneyCompact(d.brechaFinanciera) + '</strong><small>Per cápita: ' + executive.fmtMoney(d.brechaPerCapita) + '</small></div>' +
            '<div><span>Avance sobre Costo Act.</span>' + progressBarHtml(d.avanceCostoPct) + '</div>' +
            '<div><span>Avance ponderado / Densidad</span><strong>' + executive.fmtPct(inv.avance_ponderado_pct, 1) + '</strong><small>' + executive.fmtNumber(d.proyectosPor100Ccpp, 2) + ' proy. / 100 CCPP</small></div>' +
          '</div>' + tipoBarHtml
        : '<p class="exec-muted-val">Sin datos de inversión disponibles para este ámbito.</p>') +
      '<div class="exec-rain-strip">' +
        '<div><span>Estado hídrico:</span> ' + rainBadgeHtml(rain) + '</div>' +
        '<div><span>Alerta / Críticos:</span> <strong>' + executive.fmtNumber(rain.nodos_en_alerta) + ' / ' + executive.fmtNumber(rain.nodos_total) + '</strong>' + (executive.isFiniteNum(rain.nodos_criticos) ? ' <small>(' + executive.fmtNumber(rain.nodos_criticos) + ' crít.)</small>' : '') + '</div>' +
        '<div><span>Lluvia 7d (prom / máx):</span> <strong>' + executive.fmtNumber(rain.promedio_7d, 1) + ' / ' + executive.fmtNumber(rain.max_7d, 1) + ' mm</strong></div>' +
        '<div><span>Anomalía 7d:</span> <strong>' + executive.fmtPct(rain.anomalia_pct_promedio_7d, 1) + '</strong></div>' +
      '</div>' +
      '</article>';

    return '<section class="exec-bento-grid" aria-label="Resumen territorial y cálculos ejecutivos">' + terrCard + finCard + '</section>';
  }

  function priorityScore(child) {
    var rain = (child && child.lluvia) || {};
    var inv = (child && child.inversiones) || {};
    var d = executive.computeDerivedMetrics(child);

    var sev = executive.isFiniteNum(rain.severidad) ? Number(rain.severidad) : 0;
    var alertRatio = (executive.isFiniteNum(rain.nodos_total) && Number(rain.nodos_total) > 0 && executive.isFiniteNum(rain.nodos_en_alerta))
      ? (Number(rain.nodos_en_alerta) / Number(rain.nodos_total)) : 0;
    var waterScore = sev * 20 + alertRatio * 35;

    var execPct = executive.isFiniteNum(d.avanceCostoPct) ? Number(d.avanceCostoPct) : null;
    var nProy = executive.isFiniteNum(inv.total_proyectos) ? Number(inv.total_proyectos) : null;
    var gapScore = 0;
    if (nProy === 0) gapScore += 35;
    else if (execPct !== null && execPct < 50) gapScore += (50 - execPct) * 0.7;

    var hasAlert = sev >= 2 || (executive.isFiniteNum(rain.nodos_en_alerta) && Number(rain.nodos_en_alerta) > 0);
    return {
      score: waterScore + gapScore,
      hasAlert: hasAlert,
      waterScore: waterScore,
      gapScore: gapScore,
      execPct: execPct,
      nProy: nProy,
      brecha: d.brechaFinanciera,
      pimPorCcpp: d.pimPorCcpp
    };
  }

  function quadrantChartHtml(children, parentDept) {
    if (!Array.isArray(children) || children.length < 2) return '';
    var pts = children.map(function (c) {
      var d = executive.computeDerivedMetrics(c);
      var rain = c.lluvia || {};
      var terr = c.territorio || {};
      var av = executive.isFiniteNum(d.avanceCostoPct) ? Math.max(0, Math.min(100, Number(d.avanceCostoPct))) : null;
      var anom = executive.isFiniteNum(rain.anomalia_pct_promedio_7d) ? Math.abs(Number(rain.anomalia_pct_promedio_7d)) : null;
      if (av === null || anom === null) return null;
      var estado = String(rain.estado || 'normal');
      var color = estado.indexOf('lluvia') === 0 ? '#066EC8'
        : (estado.indexOf('sequia') === 0 ? '#d97706' : '#46A500');
      var weight = executive.isFiniteNum(d.brechaFinanciera) && Number(d.brechaFinanciera) > 0
        ? Number(d.brechaFinanciera)
        : (executive.isFiniteNum(terr.poblacion_total) ? Number(terr.poblacion_total) : 1);
      return {
        c: c,
        av: av,
        anom: anom,
        rawAnom: Number(rain.anomalia_pct_promedio_7d),
        brecha: d.brechaFinanciera,
        color: color,
        weight: weight,
        estado: estado
      };
    }).filter(Boolean);
    if (pts.length < 2) return '';

    var maxAnom = Math.max(50, Math.max.apply(null, pts.map(function (p) { return p.anom; })) * 1.12);
    var maxWeight = Math.max.apply(null, pts.map(function (p) { return p.weight; })) || 1;
    var sortedAv = pts.map(function (p) { return p.av; }).slice().sort(function (a, b) { return a - b; });
    var medAv = sortedAv[Math.floor(sortedAv.length / 2)];
    var sortedAnom = pts.map(function (p) { return p.anom; }).slice().sort(function (a, b) { return a - b; });
    var medAnom = sortedAnom[Math.floor(sortedAnom.length / 2)];

    var W = 680, H = 276, PAD_L = 54, PAD_R = 24, PAD_T = 30, PAD_B = 38;
    var plotW = W - PAD_L - PAD_R;
    var plotH = H - PAD_T - PAD_B;
    var xOf = function (v) { return PAD_L + (v / 100) * plotW; };
    var yOf = function (v) { return PAD_T + plotH - (Math.min(v, maxAnom) / maxAnom) * plotH; };
    var rOf = function (w) { return 6 + Math.sqrt(w / maxWeight) * 14; };

    var xMed = xOf(medAv);
    var yMed = yOf(medAnom);

    var circles = pts.map(function (p) {
      var cx = xOf(p.av).toFixed(1);
      var cy = yOf(p.anom).toFixed(1);
      var r = rOf(p.weight).toFixed(1);
      var dept = p.c.nivel === 'region' ? p.c.id : (parentDept || '');
      var tip = (p.c.nombre || p.c.id) + ' · Avance: ' + executive.fmtPct(p.av, 1) + ' · Anom. 7d: ' + executive.fmtPct(p.rawAnom, 1) + ' · Brecha: ' + executive.fmtMoneyCompact(p.brecha);
      var canDrill = p.c.nivel !== 'n2';
      return '<g class="exec-quad-pt' + (canDrill ? ' is-clickable' : '') + '"' +
        (canDrill ? ' data-exec-drill-level="' + executive.escapeHtml(p.c.nivel) + '" data-exec-drill-id="' + executive.escapeHtml(p.c.id) + '" data-exec-drill-dept="' + executive.escapeHtml(dept) + '"' : '') +
        '>' +
        '<circle cx="' + cx + '" cy="' + cy + '" r="' + r + '" fill="' + p.color + '" fill-opacity="0.72" stroke="#ffffff" stroke-width="1.5"><title>' + executive.escapeHtml(tip) + '</title></circle>' +
        (pts.length <= 14 ? '<text x="' + cx + '" y="' + (Number(cy) - Number(r) - 3).toFixed(1) + '" text-anchor="middle" class="exec-quad-lbl">' + executive.escapeHtml(String(p.c.nombre || p.c.id).slice(0, 14)) + '</text>' : '') +
        '</g>';
    }).join('');

    return '<section class="exec-quadrant-section" aria-label="Matriz de cuadrante ejecución vs presión hídrica">' +
      '<div class="exec-section-header-inline"><h3>Matriz Cuadrante · Avance de Obra vs Presión Hídrica</h3><span class="exec-bento-tag">Tamaño = Brecha S/</span></div>' +
      '<div class="exec-quad-card">' +
      '<svg viewBox="0 0 ' + W + ' ' + H + '" class="exec-quad-svg" role="img" aria-label="Gráfico de dispersión entre avance sobre costo actualizado y anomalía hídrica">' +
        '<rect x="' + PAD_L + '" y="' + PAD_T + '" width="' + Math.max(0, xMed - PAD_L).toFixed(1) + '" height="' + Math.max(0, yMed - PAD_T).toFixed(1) + '" fill="#066EC8" fill-opacity="0.06"></rect>' +
        '<line x1="' + PAD_L + '" y1="' + (PAD_T + plotH) + '" x2="' + (W - PAD_R) + '" y2="' + (PAD_T + plotH) + '" stroke="#C6CBCB" stroke-width="1"></line>' +
        '<line x1="' + PAD_L + '" y1="' + PAD_T + '" x2="' + PAD_L + '" y2="' + (PAD_T + plotH) + '" stroke="#C6CBCB" stroke-width="1"></line>' +
        '<line x1="' + xMed.toFixed(1) + '" y1="' + PAD_T + '" x2="' + xMed.toFixed(1) + '" y2="' + (PAD_T + plotH) + '" stroke="#05509B" stroke-dasharray="4 4" stroke-opacity="0.45"></line>' +
        '<line x1="' + PAD_L + '" y1="' + yMed.toFixed(1) + '" x2="' + (W - PAD_R) + '" y2="' + yMed.toFixed(1) + '" stroke="#05509B" stroke-dasharray="4 4" stroke-opacity="0.45"></line>' +
        '<text x="' + (PAD_L + 6) + '" y="' + (PAD_T + 13) + '" class="exec-quad-zone">Zona crítica: alta presión + bajo avance</text>' +
        '<text x="' + (W / 2) + '" y="' + (H - 8) + '" text-anchor="middle" class="exec-quad-axis">Avance sobre Costo Actualizado (%) — mediana ' + executive.fmtPct(medAv, 1) + '</text>' +
        '<text x="14" y="' + (H / 2) + '" text-anchor="middle" transform="rotate(-90 14 ' + (H / 2) + ')" class="exec-quad-axis">|Anomalía 7d| (%)</text>' +
        circles +
      '</svg>' +
      '<div class="exec-stacked-legend">' +
        '<span class="exec-stacked-legend-item"><i style="background:#066EC8"></i>Exceso de lluvia</span>' +
        '<span class="exec-stacked-legend-item"><i style="background:#d97706"></i>Déficit / sequía</span>' +
        '<span class="exec-stacked-legend-item"><i style="background:#46A500"></i>Normal</span>' +
        '<span class="exec-muted-val">Clic en burbuja para explorar subunidad</span>' +
      '</div>' +
      '</div>' +
      '</section>';
  }

  function prioritySectionHtml(children, parentDept) {
    if (!Array.isArray(children) || !children.length) return '';
    var ranked = children.map(function (c) {
      return { child: c, p: priorityScore(c) };
    }).filter(function (item) {
      return item.p.hasAlert || item.p.gapScore >= 20;
    }).sort(function (a, b) {
      return b.p.score - a.p.score;
    }).slice(0, 4);

    if (!ranked.length) return '';

    var cards = ranked.map(function (item) {
      var c = item.child;
      var p = item.p;
      var terr = c.territorio || {};
      var reasons = [];
      if (p.hasAlert) reasons.push('Criticidad hídrica (' + (c.lluvia && c.lluvia.nodos_en_alerta != null ? executive.fmtNumber(c.lluvia.nodos_en_alerta) + ' nodos en alerta' : 'alerta activa') + ')');
      if (p.nProy === 0) reasons.push('Sin proyectos registrados');
      else if (p.execPct !== null && p.execPct < 45) reasons.push('Baja ejecución PIM (' + executive.fmtPct(p.execPct, 1) + ')');
      if (!reasons.length) reasons.push('Brecha financiera relevante');

      var drillBtn = c.nivel !== 'n2'
        ? '<button type="button" class="button button-sm button-secondary" data-exec-drill-level="' + executive.escapeHtml(c.nivel) + '" data-exec-drill-id="' + executive.escapeHtml(c.id) + '" data-exec-drill-dept="' + executive.escapeHtml(parentDept || c.id) + '">Explorar</button>'
        : '';

      return '<article class="exec-priority-card">' +
        '<div class="exec-priority-top"><strong>' + executive.escapeHtml(c.nombre || c.id) + '</strong>' + rainBadgeHtml(c.lluvia) + '</div>' +
        '<p class="exec-priority-reason">' + executive.escapeHtml(reasons.join(' · ')) + '</p>' +
        '<div class="exec-priority-stats">' +
          '<span>Pob: <strong>' + executive.fmtNumber(terr.poblacion_total) + '</strong></span>' +
          '<span>Avance costo: <strong>' + executive.fmtPct(p.execPct, 1) + '</strong></span>' +
          '<span>Brecha: <strong>' + executive.fmtMoneyCompact(p.brecha) + '</strong></span>' +
        '</div>' +
        '<div class="exec-priority-actions">' +
          drillBtn +
          '<button type="button" class="button button-sm button-primary" data-exec-map-scope="' + executive.escapeHtml(c.nivel) + '" data-exec-map-id="' + executive.escapeHtml(c.id) + '" data-exec-map-dept="' + executive.escapeHtml(parentDept || '') + '">Ver en mapa</button>' +
        '</div>' +
        '</article>';
    }).join('');

    return '<section class="exec-priority-section" aria-label="Priorización ejecutiva lluvia por inversión">' +
      '<div class="exec-section-header-inline"><h3>Priorización Ejecutiva · Cruce Lluvia × Inversión × Territorio</h3><span class="exec-bento-tag">Cálculo dinámico</span></div>' +
      '<div class="exec-priority-grid">' + cards + '</div>' +
      '</section>';
  }

  function sortValue(child, key) {
    var terr = child.territorio || {};
    var inv = child.inversiones || {};
    var rain = child.lluvia || {};
    var d = executive.computeDerivedMetrics(child);
    switch (key) {
      case 'nombre': return String(child.nombre || child.id || '');
      case 'ccpp_total': return executive.isFiniteNum(terr.ccpp_total) ? Number(terr.ccpp_total) : -Infinity;
      case 'ruralidad_pct': return executive.isFiniteNum(d.ruralidadPct) ? Number(d.ruralidadPct) : -Infinity;
      case 'total_proyectos': return executive.isFiniteNum(inv.total_proyectos) ? Number(inv.total_proyectos) : -Infinity;
      case 'pim_total': return executive.isFiniteNum(inv.pim_total) ? Number(inv.pim_total) : -Infinity;
      case 'avance_costo_pct': return executive.isFiniteNum(d.avanceCostoPct) ? Number(d.avanceCostoPct) : -Infinity;
      case 'brecha_financiera': return executive.isFiniteNum(d.brechaFinanciera) ? Number(d.brechaFinanciera) : -Infinity;
      case 'severidad': return executive.isFiniteNum(rain.severidad) ? Number(rain.severidad) : -Infinity;
      default: return 0;
    }
  }

  function sortChildren(rows) {
    var key = sortState.key;
    var dir = sortState.dir === 'asc' ? 1 : -1;
    return rows.slice().sort(function (a, b) {
      var va = sortValue(a, key);
      var vb = sortValue(b, key);
      if (typeof va === 'string' || typeof vb === 'string') {
        return String(va).localeCompare(String(vb), 'es', { numeric: true }) * dir;
      }
      if (va === vb) return String(a.nombre || a.id).localeCompare(String(b.nombre || b.id), 'es', { numeric: true });
      return (va - vb) * dir;
    });
  }

  function sortHeader(label, key, isNum) {
    return executive.sortHeaderHtml(label, key, isNum, sortState.key, sortState.dir, 'data-exec-sort');
  }

  function matrixHtml(data, children, query, parentDept) {
    var level = String((data && data.nivel) || 'nacional');
    var title = CHILD_TITLES[level] || 'Subunidades Territoriales';

    if (level === 'n2' || (!children.length && !query)) {
      if (level === 'n2') {
        return '<section class="exec-matrix-section"><h3 class="exec-section-header-spaced">' + executive.escapeHtml(title) + '</h3>' +
          '<div class="exec-empty-state" role="status"><div><h2>Nivel operativo final (N2)</h2><p>Esta subzona N2 es el nivel territorial más granular. Puedes revisar sus proyectos de inversión o volver al mapa.</p></div></div></section>';
      }
      return '<section class="exec-matrix-section"><h3 class="exec-section-header-spaced">' + executive.escapeHtml(title) + '</h3>' +
        '<div class="exec-empty-state" role="status"><div><h2>Sin subunidades para mostrar</h2><p>No se encontraron subunidades territoriales en este ámbito.</p></div></div></section>';
    }

    var nq = normText(query);
    var filtered = nq
      ? children.filter(function (c) {
          return normText(c.nombre).indexOf(nq) !== -1 || normText(c.id).indexOf(nq) !== -1;
        })
      : children;
    var sorted = sortChildren(filtered);

    var searchHtml = '<div class="panorama-search">' +
      '<input type="search" id="panorama-search-input" class="investment-search-input" placeholder="Filtrar subunidad territorial…" value="' + executive.escapeHtml(query) + '">' +
      (query ? '<span class="panorama-filter-chip" data-panorama-filter-active>Filtro activo: <strong>' + executive.escapeHtml(query) + '</strong></span>' : '') +
      '</div>';

    if (!sorted.length) {
      return '<section class="exec-matrix-section"><h3 class="exec-section-header-spaced">' + executive.escapeHtml(title) + '</h3>' +
        searchHtml +
        '<div class="exec-empty-state" role="status"><div><h2>Sin coincidencias</h2><p>Ninguna subunidad coincide con "' + executive.escapeHtml(query) + '".</p></div></div></section>';
    }

    var totalPages = Math.max(1, Math.ceil(sorted.length / PAGE_SIZE));
    currentPage = Math.max(1, Math.min(currentPage, totalPages));
    var startIdx = (currentPage - 1) * PAGE_SIZE;
    var paged = sorted.slice(startIdx, startIdx + PAGE_SIZE);
    var paginationHtml = totalPages > 1
      ? '<div class="investment-pagination panorama-pagination">' +
          '<span id="panorama-page-info">Página ' + executive.fmtNumber(currentPage) + ' de ' + executive.fmtNumber(totalPages) + ' · ' + executive.fmtNumber(sorted.length) + ' subunidades</span>' +
          '<button type="button" id="panorama-prev-page" data-page-prev class="button button-sm button-secondary"' + (currentPage <= 1 ? ' disabled' : '') + '>Anterior</button>' +
          '<button type="button" id="panorama-next-page" data-page-next class="button button-sm button-secondary"' + (currentPage >= totalPages ? ' disabled' : '') + '>Siguiente</button>' +
        '</div>'
      : '';

    var rowsHtml = paged.map(function (c) {
      var terr = c.territorio || {};
      var inv = c.inversiones || {};
      var d = executive.computeDerivedMetrics(c);
      var childDept = c.nivel === 'region' ? c.id : (parentDept || '');
      var canDrill = c.nivel !== 'n2';
      var drillBtn = canDrill
        ? '<button type="button" class="button button-sm button-secondary" data-exec-drill-level="' + executive.escapeHtml(c.nivel) + '" data-exec-drill-id="' + executive.escapeHtml(c.id) + '" data-exec-drill-dept="' + executive.escapeHtml(childDept) + '">Explorar</button>'
        : '';

      return '<tr>' +
        '<th scope="row"><strong>' + executive.escapeHtml(c.nombre || c.id) + '</strong><div class="exec-sub-id">' + executive.escapeHtml(c.id) + '</div></th>' +
        '<td class="num">' + executive.fmtNumber(terr.ccpp_total) + '<div class="exec-sub-id">PC: ' + executive.fmtNumber(terr.pc_total) + '</div></td>' +
        '<td class="num">' + progressBarHtml(d.ruralidadPct, 'is-rural') + '</td>' +
        '<td class="num">' + executive.fmtNumber(inv.total_proyectos) + '</td>' +
        '<td class="num" title="' + executive.escapeHtml(executive.fmtMoney(inv.pim_total)) + '">' + executive.fmtMoneyCompact(inv.pim_total) + '</td>' +
        '<td class="num">' + progressBarHtml(d.avanceCostoPct) + '</td>' +
        '<td class="num" title="' + executive.escapeHtml(executive.fmtMoney(d.brechaFinanciera)) + '">' + executive.fmtMoneyCompact(d.brechaFinanciera) + '<div class="exec-sub-id">' + executive.fmtMoney(d.brechaPerCapita) + '/hab</div></td>' +
        '<td>' + rainBadgeHtml(c.lluvia) + '</td>' +
        '<td class="exec-actions-cell"><div class="exec-actions-group">' +
          drillBtn +
          '<button type="button" class="button button-sm button-secondary" data-exec-inv-level="' + executive.escapeHtml(c.nivel) + '" data-exec-inv-id="' + executive.escapeHtml(c.id) + '" data-exec-inv-dept="' + executive.escapeHtml(childDept) + '">Inversiones</button>' +
          '<button type="button" class="button button-sm button-primary" data-exec-map-scope="' + executive.escapeHtml(c.nivel) + '" data-exec-map-id="' + executive.escapeHtml(c.id) + '" data-exec-map-dept="' + executive.escapeHtml(childDept) + '">Ver en mapa</button>' +
        '</div></td>' +
        '</tr>';
    }).join('');

    return '<section class="exec-matrix-section">' +
      '<div class="exec-section-header-inline"><h3 class="exec-section-header-spaced">' + executive.escapeHtml(title) + ' (' + executive.fmtNumber(sorted.length) + ')</h3></div>' +
      searchHtml +
      paginationHtml +
      '<div class="exec-table-wrap"><table class="exec-data-table canonical-table exec-matrix-table">' +
      '<caption class="sr-only">' + executive.escapeHtml(title) + '</caption>' +
      '<thead><tr>' +
        sortHeader('Subunidad', 'nombre', false) +
        sortHeader('CCPP', 'ccpp_total', true) +
        sortHeader('Ruralidad', 'ruralidad_pct', true) +
        sortHeader('Proyectos', 'total_proyectos', true) +
        sortHeader('PIM', 'pim_total', true) +
        sortHeader('Avance Costo', 'avance_costo_pct', true) +
        sortHeader('Brecha S/', 'brecha_financiera', true) +
        sortHeader('Lluvia', 'severidad', false) +
        '<th>Acciones</th>' +
      '</tr></thead>' +
      '<tbody>' + rowsHtml + '</tbody>' +
      '</table></div>' +
      '</section>';
  }

  function censoHtml(m, kpiData) {
    var src = m && (m.brechas_censo_2017 || m.censo_2017 || m.censo || m.brechas || m.metricas || m) || {};
    var entries = Object.keys(src).filter(function (k) {
      return (CENSO_LABELS[k] || /agua_red_publica_pct|agua_sin_red|continuidad_24h_pct|sin_continuidad_24h|saneamiento_red_pct|desague_sin_red|sin_disposicion_sanitaria|nbi_pct|poblacion_censada|viviendas_ocupadas/i.test(k)) && (typeof src[k] === 'number' || typeof src[k] === 'string');
    });
    if (!entries.length) return '';
    var d = kpiData ? executive.computeDerivedMetrics(kpiData) : {};
    var maxVivDeficit = Math.max(
      Number(src.agua_sin_red_viv || 0),
      Number(src.desague_sin_red_viv || 0),
      Number(src.sin_continuidad_24h_viv || 0)
    );
    var brechaPorViv = (maxVivDeficit > 0 && executive.isFiniteNum(d.brechaFinanciera))
      ? Number(d.brechaFinanciera) / maxVivDeficit
      : null;

    var cards = entries.slice(0, 8).map(function (k) {
      var v = src[k];
      var shown = typeof v === 'number'
        ? (/pct|porc|brecha/i.test(k) ? executive.fmtPct(v, 1) : executive.fmtNumber(v))
        : executive.escapeHtml(v);
      return '<article class="kpi-card"><div class="kpi-label">' + executive.escapeHtml(CENSO_LABELS[k] || k.replace(/_/g, ' ')) + '</div><div class="kpi-value">' + shown + '</div></article>';
    });
    if (brechaPorViv !== null) {
      cards.unshift('<article class="kpi-card"><div class="kpi-label">Brecha S/ por vivienda sin servicio</div><div class="kpi-value">' + executive.fmtMoneyCompact(brechaPorViv) + '</div><span class="kpi-note">Cruce brecha cartera / déficit censal máx.</span></article>');
    }
    return '<section data-panorama-censo><h3 class="exec-section-header-spaced">Brechas de Agua y Saneamiento · Censo INEI 2017 × Cartera</h3><div class="kpi-grid">' + cards.join('') + '</div></section>';
  }

  function bindScopeActions(root, parentDept) {
    root.querySelectorAll('[data-exec-drill-level]').forEach(function (btn) {
      if (btn.dataset.scopeBound === '1') return;
      btn.dataset.scopeBound = '1';
      btn.addEventListener('click', function () {
        executive.navigateToScope(btn.dataset.execDrillLevel, btn.dataset.execDrillId, {
          executive: true,
          executiveTab: 'panorama',
          department: btn.dataset.execDrillDept || parentDept
        });
      });
    });

    root.querySelectorAll('[data-exec-inv-level]').forEach(function (btn) {
      if (btn.dataset.scopeBound === '1') return;
      btn.dataset.scopeBound = '1';
      btn.addEventListener('click', function () {
        executive.navigateToScope(btn.dataset.execInvLevel, btn.dataset.execInvId, {
          executive: true,
          executiveTab: 'inversiones',
          department: btn.dataset.execInvDept || parentDept
        });
      });
    });

    root.querySelectorAll('[data-exec-map-scope]').forEach(function (btn) {
      if (btn.dataset.scopeBound === '1') return;
      btn.dataset.scopeBound = '1';
      btn.addEventListener('click', function () {
        executive.navigateToScope(btn.dataset.execMapScope, btn.dataset.execMapId, {
          executive: false,
          department: btn.dataset.execMapDept || parentDept
        });
      });
    });
  }

  function bindMatrixEvents(container, data, snapshot, censoData) {
    var host = container.querySelector('#exec-matrix-host');
    if (!host) return;
    var parentDept = snapshot.department || '';

    bindScopeActions(host, parentDept);

    host.querySelectorAll('[data-exec-sort]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var key = btn.dataset.execSort;
        if (sortState.key === key) {
          sortState.dir = sortState.dir === 'asc' ? 'desc' : 'asc';
        } else {
          sortState.key = key;
          sortState.dir = key === 'nombre' ? 'asc' : 'desc';
        }
        currentPage = 1;
        renderFromData(container, data, snapshot, censoData);
      });
    });

    var psi = host.querySelector('#panorama-search-input');
    if (psi) {
      psi.addEventListener('input', function () {
        var q = psi.value;
        if (window.appState) window.appState.search = q;
        currentPage = 1;
        host.innerHTML = matrixHtml(data, Array.isArray(data.children) ? data.children : [], q, parentDept);
        bindMatrixEvents(container, data, snapshot, censoData);
        var newInput = host.querySelector('#panorama-search-input');
        if (newInput) {
          newInput.focus();
          newInput.setSelectionRange(q.length, q.length);
        }
      });
    }

    var prevPageBtn = host.querySelector('#panorama-prev-page');
    if (prevPageBtn) {
      prevPageBtn.addEventListener('click', function () {
        if (currentPage > 1) {
          currentPage -= 1;
          var q = String((window.appState && window.appState.search) || '').trim();
          host.innerHTML = matrixHtml(data, Array.isArray(data.children) ? data.children : [], q, parentDept);
          bindMatrixEvents(container, data, snapshot, censoData);
        }
      });
    }

    var nextPageBtn = host.querySelector('#panorama-next-page');
    if (nextPageBtn) {
      nextPageBtn.addEventListener('click', function () {
        currentPage += 1;
        var q = String((window.appState && window.appState.search) || '').trim();
        host.innerHTML = matrixHtml(data, Array.isArray(data.children) ? data.children : [], q, parentDept);
        bindMatrixEvents(container, data, snapshot, censoData);
      });
    }
  }

  function renderFromData(container, data, snapshot, censoData) {
    var searchQ = String((window.appState && window.appState.search) || '').trim();
    var children = Array.isArray(data && data.children) ? data.children : [];
    var censoSection = censoHtml(censoData || data, data);
    var isSubZone = data && (data.nivel === 'n1' || data.nivel === 'n1_5' || data.nivel === 'n2');
    var headingTitle = (data && data.nombre)
      ? (data.nombre + (isSubZone && data.id && data.nombre !== data.id ? ' · ' + data.id : ''))
      : executive.scopeLabel(snapshot);

    container.innerHTML =
      '<div class="exec-section-header"><div><p class="eyebrow">Jerarquía territorial · N1 → N1.5 → N2</p><h2>Panorama territorial · ' + executive.escapeHtml(headingTitle) + '</h2><p>Lectura ejecutiva integral con indicadores territoriales, cálculos financieros derivados y matriz comparativa por subunidades.</p></div></div>' +
      summaryBentoHtml(data) +
      quadrantChartHtml(children, snapshot.department) +
      prioritySectionHtml(children, snapshot.department) +
      '<div id="exec-matrix-host">' + matrixHtml(data, children, searchQ, snapshot.department) + '</div>' +
      censoSection;

    container.setAttribute('aria-busy', 'false');
    bindScopeActions(container, snapshot.department || '');
    bindMatrixEvents(container, data, snapshot, censoData);
  }

  var renderPanorama = async function (container, context) {
    var seq = ++activeRenderSeq;
    var snapshot = executive.stateSnapshot();
    var requestKey = executive.scopeKey(snapshot);
    if (requestKey !== lastScopeKey) {
      lastScopeKey = requestKey;
      currentPage = 1;
    }

    container.setAttribute('aria-busy', 'true');
    container.innerHTML = '<div class="exec-loading-state" role="status"><span class="loading-dot" aria-hidden="true"></span><div><h2>Cargando panorama territorial</h2><p>Consultando indicadores agregados, subunidades hijas y métricas financieras.</p></div></div>';

    try {
      var kpiCtx = executive.kpisContext(snapshot);
      var kpiOpts = { include_children: true, include_censo: true };
      if (kpiCtx && kpiCtx.nivel === 'n1_5') {
        kpiOpts.limit = 3000;
      }
      var reqs = [
        executive.fetchKpis(kpiOpts),
        typeof executive.fetchRainfallForecast === 'function'
          ? executive.fetchRainfallForecast({ level: 't2-n1', snapshot: snapshot }).catch(function () { return null; })
          : Promise.resolve(null),
        (snapshot.department || snapshot.macro)
          ? executive.loadLayer('t2-n1', snapshot, 'pano-rain-scope').catch(function () { return null; })
          : Promise.resolve(null)
      ];
      if (snapshot.department) {
        reqs.push(executive.apiFetch('/api/olmoearth/region/' + encodeURIComponent(snapshot.department) + '/metricas/', { key: 'pano-censo', ttl: 300000 }).catch(function () { return null; }));
      }
      var results = await Promise.all(reqs);
      if (seq !== activeRenderSeq || requestKey !== executive.scopeKey(executive.stateSnapshot())) return;

      var data = results[0];
      var fcstPayload = results[1] || null;
      var n1Layer = results[2] || null;
      var censoData = snapshot.department ? (results[3] || null) : null;

      if (data && fcstPayload && fcstPayload.available !== false && Array.isArray(fcstPayload.items) && typeof executive.scopedRainfallSummary === 'function') {
        var allowedIds = null;
        if (snapshot.department || snapshot.macro) {
          allowedIds = new Set();
          (n1Layer && Array.isArray(n1Layer.features) ? n1Layer.features : []).forEach(function (f) {
            var p = (f && f.properties) || {};
            var id = String(p.node_id || p.codigo || f.id || '').trim();
            if (id) allowedIds.add(id);
          });
        }
        var fcstSummary = executive.scopedRainfallSummary(null, fcstPayload, allowedIds, Boolean(snapshot.department || snapshot.macro));
        if (fcstSummary) {
          data.lluvia = data.lluvia || {};
          if (fcstSummary.nodesInAlert > Number(data.lluvia.nodos_en_alerta || 0)) {
            data.lluvia.nodos_en_alerta = fcstSummary.nodesInAlert;
          }
          if (fcstSummary.total > 0 && !executive.isFiniteNum(data.lluvia.nodos_total)) {
            data.lluvia.nodos_total = fcstSummary.total;
          }
        }
      }
      renderFromData(container, data, snapshot, censoData);
    } catch (error) {
      if (error && error.name === 'AbortError') return;
      if (seq !== activeRenderSeq) return;
      container.innerHTML = '<div class="exec-error-state" role="alert"><div><h2>No se pudo cargar el panorama</h2><p>' + executive.escapeHtml(error.message || 'El contrato territorial no respondió.') + '</p><button class="button button-secondary" type="button" data-exec-retry>Reintentar</button></div></div>';
      container.setAttribute('aria-busy', 'false');
      var retry = container.querySelector('[data-exec-retry]');
      if (retry) retry.addEventListener('click', function () { renderPanorama(container, context); });
    }
  };

  registry.registerTab('panorama', {
    id: 'panorama',
    title: '1. Panorama territorial',
    enabled: true,
    render: renderPanorama
  });
})(window);
