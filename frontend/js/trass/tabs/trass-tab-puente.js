/**
 * Sub-pestaña 4 · Propuesta 4: Puente Inteligente TRASS ↔ Supervisión y Fiscalización (GSF)
 * Version: 20261230-01
 */
(function (window) {
  'use strict';

  const C = window.TrassCharts;
  const Api = window.TrassApi;
  const esc = C.esc;

  const localState = {
    tipo_prestador: 'eps'
  };

  async function openCorrelacion(epsId, epsName, ctx) {
    ctx.openModal360('CORRELACIÓN MENSUAL TRASS ↔ GSF', epsName || `EPS ${epsId}`, 'Cargando serie mensual…', '<div class="trass-state">Cargando…</div>');
    try {
      const data = await Api.puenteCorrelacion(epsId, {
        desde: ctx.filters.desde,
        hasta: ctx.filters.hasta,
        consolidar_sedapal: ctx.filters.consolidar_sedapal ? 'true' : 'false'
      });
      const serie = data.serie_mensual || [];
      const chart = C.lineBandChartSvg(serie, {
        xKey: 'mes',
        ariaLabel: 'Correlación mensual de apelaciones TRASS vs intervenciones GSF',
        lines: [
          { key: 'apelaciones_trass', label: 'Apelaciones TRASS', color: '#05509B', width: 2.3 },
          { key: 'supervisiones_gsf', label: 'Supervisiones GSF', color: '#46A500', width: 1.9 },
          { key: 'fiscalizaciones_gsf', label: 'Fiscalizaciones GSF', color: '#b42318', width: 1.9 }
        ]
      });
      const html = `
        <p class="trass-card-subtitle" style="margin-bottom:10px;">Contrasta la evolución mensual de apelaciones TRASS frente a las acciones de supervisión y fiscalización GSF.</p>
        ${chart}
      `;
      ctx.openModal360('CORRELACIÓN MENSUAL TRASS ↔ GSF', data.eps || epsName, `${serie.length} meses analizados`, html);
    } catch (err) {
      ctx.openModal360('CORRELACIÓN MENSUAL TRASS ↔ GSF', epsName || `EPS ${epsId}`, 'Error', `<div class="trass-state trass-state--error">${esc(window.OlmoApi.apiErrorMessage(err))}</div>`);
    }
  }

  async function render(host, ctx) {
    const f = ctx.filters;
    const params = {
      desde: f.desde,
      hasta: f.hasta,
      departamento: f.departamento,
      eps_id: f.eps_id,
      tipo_prestador: localState.tipo_prestador,
      consolidar_sedapal: f.consolidar_sedapal ? 'true' : 'false'
    };
    host.innerHTML = `<div class="trass-state">Cargando Puente TRASS ↔ GSF (Propuesta 4)…</div>`;

    let data;
    try {
      data = await Api.puenteResumen(params);
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      host.innerHTML = `<div class="trass-state trass-state--error">Error cargando Puente TRASS↔GSF: ${esc(window.OlmoApi.apiErrorMessage(err))}</div>`;
      return;
    }

    const k = data.kpis || {};
    const rows = data.scorecard_comparativo || [];

    const scatterPts = rows.map((e, idx) => ({
      x: Number(e.acciones_gsf) || 0,
      y: Number(e.irt) || 0,
      r: Math.max(5, Math.min(18, 4 + Math.sqrt(Number(e.resoluciones_trass) || 0) / 14)),
      color: e.es_punto_ciego ? '#b42318' : '#066EC8',
      stroke: e.es_punto_ciego ? '#7f1d1d' : '#05509B',
      label: e.eps,
      showLabel: Boolean(e.es_punto_ciego && idx < 8),
      tooltip: `${e.eps} (${e.departamento || '—'})\nIRT: ${e.irt} · Brecha: ${e.brecha_regulatoria}\nRes. TRASS: ${C.fmtNum(e.resoluciones_trass)} (${C.fmtPct(e.tasa_reversion_pct, 1)} rev.)\nAcciones GSF: ${C.fmtNum(e.acciones_gsf)} (${C.fmtNum(e.supervisiones)} sup., ${C.fmtNum(e.fiscalizaciones)} fis.)`
    }));

    const tableRows = rows.map((e) => `
      <tr class="${e.es_punto_ciego ? 'is-row-alert' : ''}">
        <td><strong>${esc(e.eps)}</strong></td>
        <td>${esc(e.departamento || '—')}</td>
        <td class="num">${C.fmtNum(e.resoluciones_trass)}</td>
        <td class="num">${C.fmtPct(e.tasa_reversion_pct, 1)}</td>
        <td class="num">${C.fmtNum(e.supervisiones)}</td>
        <td class="num">${C.fmtNum(e.fiscalizaciones)}</td>
        <td class="num">${C.fmtNum(e.medidas_correctivas)}</td>
        <td class="num">${e.irt}</td>
        <td class="num"><strong>${e.brecha_regulatoria}</strong></td>
        <td>${e.es_punto_ciego ? '<span class="trass-badge trass-badge-ciego">Punto ciego</span>' : '<span class="trass-badge trass-badge-verde">Cubierta</span>'}</td>
        <td>${e.eps_id ? `<button type="button" class="trass-btn-sm" data-p4-cor-id="${esc(e.eps_id)}" data-p4-cor-name="${esc(e.eps)}">Correlación</button>` : '—'}</td>
      </tr>
    `).join('');

    host.innerHTML = `
      <div class="trass-local-controls">
        <div class="trass-subpills" role="group" aria-label="Tipo de prestador">
          <button type="button" class="trass-subpill ${localState.tipo_prestador === 'eps' ? 'is-active' : ''}" data-p4-tipo="eps">EPS Reguladas</button>
          <button type="button" class="trass-subpill ${localState.tipo_prestador === 'no_eps' ? 'is-active' : ''}" data-p4-tipo="no_eps">Prestadores No EPS</button>
          <button type="button" class="trass-subpill ${localState.tipo_prestador === 'todos' ? 'is-active' : ''}" data-p4-tipo="todos">Todos</button>
        </div>
        <button type="button" class="trass-btn-sm trass-btn-sm--primary" data-p4-open-map>Ver mapa departamental →</button>
      </div>

      <div class="trass-kpi-grid">
        ${C.kpiCard({
          label: 'Resoluciones TRASS',
          value: C.fmtNum(k.resoluciones_trass),
          sub: `Reversión promedio: ${C.fmtPct(k.tasa_reversion_promedio_pct, 1)}`
        })}
        ${C.kpiCard({
          label: 'Supervisiones GSF',
          value: C.fmtNum(k.supervisiones_gsf),
          sub: 'Acciones en el periodo filtrado'
        })}
        ${C.kpiCard({
          label: 'Fiscalizaciones GSF',
          value: C.fmtNum(k.fiscalizaciones_gsf),
          sub: 'Procedimientos iniciados'
        })}
        ${C.kpiCard({
          label: 'EPS en Punto Ciego',
          value: C.fmtNum(k.eps_en_punto_ciego),
          badge: Number(k.eps_en_punto_ciego) > 0 ? 'Prioridad GSF' : 'OK',
          badgeKind: Number(k.eps_en_punto_ciego) > 0 ? 'ciego' : 'verde',
          sub: 'IRT ≥ P60 con cobertura GSF ≤ P40'
        })}
        ${C.kpiCard({
          label: 'MC Impuestas (Fiscalización)',
          value: C.fmtNum(k.medidas_correctivas_impuestas),
          sub: 'SUM(NUMERO_MC_IMPUESTO)'
        })}
      </div>

      <section class="trass-card">
        <div class="trass-card-header">
          <div>
            <h2 class="trass-card-title">Matriz de Brecha Regulatoria (Acciones GSF vs. IRT)</h2>
            <p class="trass-card-subtitle">Cuadrante superior izquierdo (rojo): alto riesgo ciudadano TRASS con baja intensidad fiscalizadora GSF</p>
          </div>
        </div>
        ${C.quadrantScatterSvg(scatterPts, {
          xLabel: 'Acciones GSF (Supervisiones + Fiscalizaciones)',
          yLabel: 'Índice de Riesgo TRASS (IRT 0–100)',
          ariaLabel: 'Matriz de brecha regulatoria TRASS vs GSF',
          legend: [
            { color: '#b42318', label: 'Punto ciego regulatorio' },
            { color: '#066EC8', label: 'Resto de prestadores' }
          ]
        })}
      </section>

      <section class="trass-card">
        <div class="trass-card-header">
          <div>
            <h2 class="trass-card-title">Scorecard Comparativo TRASS ↔ GSF por EPS</h2>
            <p class="trass-card-subtitle">Departamento asignado por moda real de resoluciones TRASS</p>
          </div>
        </div>
        <div class="trass-table-wrap">
          <table class="trass-table">
            <thead>
              <tr>
                <th>EPS / Prestador</th>
                <th>Departamento</th>
                <th class="num">Res. TRASS</th>
                <th class="num">Reversión</th>
                <th class="num">Sup.</th>
                <th class="num">Fis.</th>
                <th class="num">MC</th>
                <th class="num">IRT</th>
                <th class="num">Brecha</th>
                <th>Estado</th>
                <th>Acción</th>
              </tr>
            </thead>
            <tbody>${tableRows || '<tr><td colspan="11">Sin datos para el filtro seleccionado.</td></tr>'}</tbody>
          </table>
        </div>
      </section>
    `;

    host.querySelectorAll('[data-p4-tipo]').forEach((btn) => {
      btn.addEventListener('click', () => {
        localState.tipo_prestador = btn.dataset.p4Tipo;
        render(host, ctx);
      });
    });

    const openMapBtn = host.querySelector('[data-p4-open-map]');
    if (openMapBtn) {
      openMapBtn.addEventListener('click', () => {
        if (window.TrassMapLayer && typeof window.TrassMapLayer.activateLayer === 'function') {
          window.TrassMapLayer.activateLayer('p4_puente', 'DEPARTMENT', false);
        }
        if (window.olmoEarthApp && window.olmoEarthApp.applyState) {
          window.olmoEarthApp.applyState({ ...window.appState, executive: false, trassMode: false });
        }
      });
    }

    host.querySelectorAll('[data-p4-cor-id]').forEach((btn) => {
      btn.addEventListener('click', () => {
        openCorrelacion(btn.dataset.p4CorId, btn.dataset.p4CorName, ctx);
      });
    });
  }

  window.TrassTabs = window.TrassTabs || {};
  window.TrassTabs.puente = { render };
})(window);
