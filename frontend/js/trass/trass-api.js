/**
 * TRASS API Client · Wrapper delgado sobre window.OlmoApi.apiFetch para /api/v1/trass/*
 * Version: 20261230-01
 */
(function (window) {
  'use strict';

  const BASE = '/api/v1/trass';
  const CATALOG_TTL_MS = 600000;
  const DEFAULT_TTL_MS = 120000;

  function buildQuery(params) {
    const sp = new URLSearchParams();
    Object.entries(params || {}).forEach(([k, v]) => {
      if (v === null || v === undefined || v === '') return;
      sp.set(k, String(v));
    });
    const qs = sp.toString();
    return qs ? `?${qs}` : '';
  }

  function request(path, params, opts) {
    const url = `${BASE}${path}${buildQuery(params)}`;
    const o = opts || {};
    return window.OlmoApi.apiFetch(url, {
      key: o.key || null,
      ttl: o.ttl !== undefined ? o.ttl : DEFAULT_TTL_MS,
      timeout: o.timeout || 30000
    });
  }

  function csvUrl(path, params) {
    return `${BASE}${path}${buildQuery(params)}`;
  }

  function getCatalogos(consolidarSedapal) {
    return request(
      '/catalogos/',
      { consolidar_sedapal: consolidarSedapal ? 'true' : 'false' },
      { key: 'trass:catalogos', ttl: CATALOG_TTL_MS }
    );
  }

  // Utilidad pura compartida: detecta la franja intermedia de Propuesta 6
  // ("Alta conflictividad · Inversión media": tasa >= Q75 y Q25 < dev_pc < Q75).
  function computeP6DisplayClasses(items) {
    const rows = Array.isArray(items) ? items : [];
    const devVals = rows
      .map((r) => Number(r.devengado_per_capita))
      .filter((v) => Number.isFinite(v))
      .sort((a, b) => a - b);
    const recVals = rows
      .map((r) => Number(r.tasa_reclamos_10k))
      .filter((v) => Number.isFinite(v))
      .sort((a, b) => a - b);

    function quartile(sorted, p) {
      if (!sorted.length) return 0;
      const pos = p * (sorted.length - 1);
      const lo = Math.floor(pos);
      const hi = Math.min(lo + 1, sorted.length - 1);
      return sorted[lo] + (pos - lo) * (sorted[hi] - sorted[lo]);
    }

    const q25Dev = quartile(devVals, 0.25);
    const q75Dev = quartile(devVals, 0.75);
    const q75Rec = quartile(recVals, 0.75);

    function classify(row) {
      const dev = Number(row.devengado_per_capita);
      const rec = Number(row.tasa_reclamos_10k);
      const rawQuad = String(row.cuadrante || row.cuadrante_brecha || 'BAJA_PRIORIDAD').toUpperCase();
      if (
        rawQuad === 'BAJA_PRIORIDAD' &&
        Number.isFinite(rec) && rec >= q75Rec && rec > 0 &&
        Number.isFinite(dev) && dev > q25Dev && dev < q75Dev
      ) {
        return {
          code: 'ALTA_CONF_INV_MEDIA',
          backendCode: rawQuad,
          label: 'Alta conflictividad · Inversión media',
          badgeClass: 'trass-badge-media',
          color: '#f59e0b',
          stroke: '#92400e',
          dashed: true
        };
      }
      if (rawQuad === 'ZONA_DESATENDIDA') {
        return {
          code: rawQuad,
          backendCode: rawQuad,
          label: 'Zona desatendida',
          badgeClass: 'trass-badge-desatendida',
          color: '#b42318',
          stroke: '#7f1d1d',
          dashed: false
        };
      }
      if (rawQuad === 'INVERSION_INEFICAZ') {
        return {
          code: rawQuad,
          backendCode: rawQuad,
          label: 'Inversión ineficaz',
          badgeClass: 'trass-badge-ineficaz',
          color: '#ea580c',
          stroke: '#9a3412',
          dashed: false
        };
      }
      if (rawQuad === 'ATENDIDA_ESTABLE') {
        return {
          code: rawQuad,
          backendCode: rawQuad,
          label: 'Atendida estable',
          badgeClass: 'trass-badge-verde',
          color: '#46A500',
          stroke: '#2E6F00',
          dashed: false
        };
      }
      return {
        code: rawQuad,
        backendCode: rawQuad,
        label: 'Baja prioridad',
        badgeClass: 'trass-badge-neutral',
        color: '#64748b',
        stroke: '#334155',
        dashed: false
      };
    }

    return { q25Dev, q75Dev, q75Rec, classify };
  }

  window.TrassApi = {
    BASE,
    buildQuery,
    request,
    csvUrl,
    getCatalogos,
    computeP6DisplayClasses,
    // Propuesta 1
    focosResumen: (p) => request('/focos/resumen/', p, { key: 'trass:p1:resumen' }),
    focosMapa: (p) => request('/focos/mapa.geojson', p, { key: 'trass:map' }),
    focosMicrozonas: (p) => request('/focos/microzonas.geojson', p, { key: 'trass:map:micro' }),
    focosSerie: (p) => request('/focos/serie-temporal/', p, { key: 'trass:p1:serie' }),
    focosExpedientes: (p) => request('/focos/expedientes/', p, { key: 'trass:p1:exp' }),
    focosCsvUrl: (p) => csvUrl('/focos/expedientes/export.csv', p),
    // Propuesta 2
    reincResumen: (p) => request('/reincidencia/resumen/', p, { key: 'trass:p2:resumen' }),
    reincCronicos: (p) => request('/reincidencia/puntos-cronicos/', p, { key: 'trass:p2:cronicos' }),
    reincTimeline: (epsId, codSum, p) =>
      request(`/reincidencia/suministros/${encodeURIComponent(epsId)}/${encodeURIComponent(codSum)}/timeline/`, p, { key: 'trass:modal' }),
    // Propuesta 3
    scorecardResumen: (p) => request('/scorecard/resumen/', p, { key: 'trass:p3:resumen' }),
    scorecardHeatmap: (p) => request('/scorecard/heatmap-eps-materia/', p, { key: 'trass:p3:hm' }),
    scorecardTendencia: (p) => request('/scorecard/tendencia/', p, { key: 'trass:p3:ten' }),
    scorecardFicha: (epsId, p) =>
      request(`/scorecard/eps/${encodeURIComponent(epsId)}/ficha/`, p, { key: 'trass:modal' }),
    // Propuesta 4
    puenteResumen: (p) => request('/puente-gsf/resumen/', p, { key: 'trass:p4:resumen' }),
    puenteCorrelacion: (epsId, p) =>
      request(`/puente-gsf/eps/${encodeURIComponent(epsId)}/correlacion/`, p, { key: 'trass:modal' }),
    puenteMapa: (p) => request('/puente-gsf/mapa.geojson', p, { key: 'trass:map' }),
    // Propuesta 5
    gsfResumen: (p) => request('/gsf/resumen/', p, { key: 'trass:p5:resumen' }),
    gsfMcAlertas: (p) => request('/gsf/mc/alertas/', p, { key: 'trass:p5:mc' }),
    gsfMcCsvUrl: (p) => csvUrl('/gsf/mc/alertas/export.csv', p),
    gsfSupPos: (p) => request('/gsf/supervision-positiva/', p, { key: 'trass:p5:suppos' }),
    gsfPoi: (p) => request('/gsf/poi-historico/', p, { key: 'trass:p5:poi' }),
    // Propuesta 6
    invResumen: (p) => request('/inversion-conflictividad/resumen/', p, { key: 'trass:p6:resumen' }),
    invMapa: (p) => request('/inversion-conflictividad/mapa.geojson', p, { key: 'trass:map' }),
    invEvolucion: (p) => request('/inversion-conflictividad/evolucion/', p, { key: 'trass:p6:evo' }),
    invRanking: (p) => request('/inversion-conflictividad/ranking/', p, { key: 'trass:p6:rank' }),
    invCsvUrl: (p) => csvUrl('/inversion-conflictividad/ranking/export.csv', p)
  };
})(window);
