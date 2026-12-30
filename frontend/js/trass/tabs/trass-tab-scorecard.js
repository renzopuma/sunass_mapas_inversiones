/**
 * Sub-pestaña 3 · Propuesta 3: Scorecard de Desempeño de EPS y Tasa de Reversión
 * Version: 20261230-01
 */
(function (window) {
  'use strict';

  const C = window.TrassCharts;
  const Api = window.TrassApi;
  const esc = C.esc;

  const localState = {
    min_n: 100
  };

  async function openEpsFicha(epsId, epsName, ctx) {
    ctx.openModal360('FICHA EPS · MOTIVOS DE FALLO', epsName || `EPS ${epsId}`, 'Cargando resoluciones y motivos reales…', '<div class="trass-state">Cargando…</div>');
    try {
      const data = await Api.scorecardFicha(epsId, {
        desde: ctx.filters.desde,
        hasta: ctx.filters.hasta,
        consolidar_sedapal: ctx.filters.consolidar_sedapal ? 'true' : 'false',
        limit: 25
      });
      const motItems = (data.top_motivos || []).map((m) => ({
        label: m.motivo || 'NO ESPECIFICADO',
        total: Number(m.total) || 0,
        values: { tot: Number(m.total) || 0 }
      }));
      const resRows = (data.resoluciones || []).map((r) => `
        <tr>
          <td style="font-family:JetBrains Mono,monospace;">${esc(r.num_exp)}</td>
          <td>${esc(r.fec_res || '—')}</td>
          <td>${esc(r.materia || '—')}</td>
          <td><span class="trass-badge trass-badge-info">${esc(r.fallo || '—')}</span></td>
          <td>${esc(r.motivo || '—')}</td>
          <td class="num">${r.dias_res_eps != null ? r.dias_res_eps : '—'}</td>
        </tr>
      `).join('');

      const html = `
        <h3 style="margin:0 0 8px;font-size:0.9rem;color:var(--sunass-blue-deep);">Top motivos de revocatoria y nulidad (${C.fmtNum(data.total_resoluciones)} resoluciones)</h3>
        ${C.stackedHorizontalBars(motItems.slice(0, 10), [{ key: 'tot', label: 'Resoluciones', color: '#b42318' }], { hideLegend: true })}
        <h3 style="margin:18px 0 8px;font-size:0.9rem;color:var(--sunass-blue-deep);">Últimas resoluciones</h3>
        <div class="trass-table-wrap">
          <table class="trass-table">
            <thead><tr><th>Expediente</th><th>Fecha res.</th><th>Materia</th><th>Fallo</th><th>Motivo</th><th class="num">Días EPS</th></tr></thead>
            <tbody>${resRows || '<tr><td colspan="6">Sin resoluciones.</td></tr>'}</tbody>
          </table>
        </div>
      `;
      ctx.openModal360('FICHA EPS · MOTIVOS DE FALLO', data.eps || epsName, `Total: ${C.fmtNum(data.total_resoluciones)} resoluciones`, html);
    } catch (err) {
      ctx.openModal360('FICHA EPS · MOTIVOS DE FALLO', epsName || `EPS ${epsId}`, 'Error', `<div class="trass-state trass-state--error">${esc(window.OlmoApi.apiErrorMessage(err))}</div>`);
    }
  }

  async function render(host, ctx) {
    const f = ctx.filters;
    const base = {
      desde: f.desde,
      hasta: f.hasta,
      departamento: f.departamento,
      consolidar_sedapal: f.consolidar_sedapal ? 'true' : 'false',
      min_n: localState.min_n
    };
    host.innerHTML = `<div class="trass-state">Cargando Scorecard de EPS (Propuesta 3)…</div>`;

    let resumen;
    let heatmap;
    let tendencia;
    try {
      [resumen, heatmap, tendencia] = await Promise.all([
        Api.scorecardResumen(base),
        Api.scorecardHeatmap(base),
        Api.scorecardTendencia({ desde: f.desde, hasta: f.hasta, granularidad: 'trimestral' })
      ]);
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      host.innerHTML = `<div class="trass-state trass-state--error">Error cargando Scorecard EPS: ${esc(window.OlmoApi.apiErrorMessage(err))}</div>`;
      return;
    }

    const k = resumen.kpis || {};
    const list = resumen.eps_scorecard || [];
    const mayor = k.eps_mayor_reversion || {};

    // Scatter: Volumen (log X) vs Tasa Reversión (Y), tamaño por % nulidad
    const scatterPts = list.map((e, idx) => ({
      x: Math.max(1, Number(e.total_resueltos) || 1),
      y: Number(e.tasa_reversion_pct) || 0,
      r: Math.max(5, Math.min(18, 4 + (Number(e.tasa_nulidad_pct) || 0) * 1.3)),
      color: (Number(e.tasa_reversion_pct) || 0) >= 60 ? '#b42318' : ((Number(e.tasa_reversion_pct) || 0) >= 40 ? '#f59e0b' : '#46A500'),
      stroke: '#0F2942',
      label: e.eps,
      showLabel: idx < 6 || Number(e.total_resueltos) >= 9000,
      tooltip: `${e.eps}\nResueltos: ${C.fmtNum(e.total_resueltos)}\nReversión: ${C.fmtPct(e.tasa_reversion_pct, 1)}\nNulidad: ${C.fmtPct(e.tasa_nulidad_pct, 1)}\nScore: ${e.score_compuesto}`
    }));

    // Stacked 100% bars (sin doble conteo: fundado puro + fundado en parte + nulo + infundado + improcedente)
    const fallosBars = list.slice(0, 15).map((e) => {
      const df = e.desglose_fallos || {};
      const tot = (Number(df.fundado) || 0) + (Number(df.fundado_en_parte) || 0) + (Number(df.nulo) || 0) + (Number(df.infundado) || 0) + (Number(df.improcedente) || 0);
      return {
        label: e.eps,
        total: Math.max(tot, 1),
        revPct: e.tasa_reversion_pct,
        values: {
          fundado: Number(df.fundado) || 0,
          fundado_en_parte: Number(df.fundado_en_parte) || 0,
          nulo: Number(df.nulo) || 0,
          infundado: Number(df.infundado) || 0,
          improcedente: Number(df.improcedente) || 0
        }
      };
    });

    // Heatmap EPS x Materia
    const cellMap = new Map();
    const epsT = {};
    const matT = {};
    (heatmap.cells || []).forEach((c) => {
      epsT[c.eps] = (epsT[c.eps] || 0) + (Number(c.total_resueltos) || 0);
      matT[c.materia] = (matT[c.materia] || 0) + (Number(c.total_resueltos) || 0);
      cellMap.set(`${c.eps}|||${c.materia}`, {
        val: Number(c.tasa_reversion_pct) || 0,
        text: `${Number(c.tasa_reversion_pct || 0).toFixed(0)}%`,
        tip: `${c.eps}\n${c.materia}\nReversión: ${C.fmtPct(c.tasa_reversion_pct, 1)}\nResueltos: ${C.fmtNum(c.total_resueltos)}`
      });
    });
    const hmRows = Object.entries(epsT).sort((a, b) => b[1] - a[1]).slice(0, 10).map(([x]) => x);
    const hmCols = Object.entries(matT).sort((a, b) => b[1] - a[1]).slice(0, 6).map(([x]) => x);

    const tableRows = list.map((e) => {
      const cumpl = e.cumplimiento_plazo_pct !== null && e.cumplimiento_plazo_pct !== undefined
        ? C.fmtPct(e.cumplimiento_plazo_pct, 1)
        : '<span class="trass-badge trass-badge-neutral">Sin fechas</span>';
      return `
        <tr>
          <td><strong>${esc(e.eps)}</strong></td>
          <td class="num">${C.fmtNum(e.total_resueltos)}</td>
          <td class="num"><strong>${C.fmtPct(e.tasa_reversion_pct, 1)}</strong></td>
          <td class="num">${C.fmtPct(e.tasa_nulidad_pct, 1)}</td>
          <td class="num">${e.mediana_dias_res_eps != null ? `${e.mediana_dias_res_eps} d` : 'Sin fechas'}</td>
          <td class="num">${e.mediana_dias_not_eps != null ? `${e.mediana_dias_not_eps} d` : 'Sin fechas'}</td>
          <td class="num">${cumpl}</td>
          <td class="num"><span class="trass-badge ${e.score_compuesto >= 60 ? 'trass-badge-verde' : (e.score_compuesto >= 45 ? 'trass-badge-ambar' : 'trass-badge-rojo')}">${e.score_compuesto}</span></td>
          <td><button type="button" class="trass-btn-sm" data-p3-ficha-id="${esc(e.eps_id)}" data-p3-ficha-name="${esc(e.eps)}">Ficha y motivos</button></td>
        </tr>
      `;
    }).join('');

    host.innerHTML = `
      <div class="trass-local-controls">
        <div class="trass-inline-filters">
          <div class="trass-filter-group">
            <label for="p3-min-n">Muestra mínima (resoluciones)</label>
            <select id="p3-min-n">
              <option value="30" ${localState.min_n === 30 ? 'selected' : ''}>≥ 30</option>
              <option value="100" ${localState.min_n === 100 ? 'selected' : ''}>≥ 100</option>
              <option value="500" ${localState.min_n === 500 ? 'selected' : ''}>≥ 500</option>
            </select>
          </div>
        </div>
      </div>

      <div class="trass-kpi-grid">
        <div class="trass-kpi-card">
          <span class="trass-kpi-label">Tasa de Reversión Nacional</span>
          <div class="trass-kpi-gauge-wrap">
            ${C.gaugeSvg(k.tasa_reversion_nacional_pct, 'Reversión Nacional', '#b42318')}
            <span class="trass-kpi-sub">Fundado + Fundado en parte + Nulo</span>
          </div>
        </div>
        ${C.kpiCard({
          label: 'Tasa de Nulidad Nacional',
          value: C.fmtPct(k.tasa_nulidad_nacional_pct, 2),
          badge: Number(k.tasa_nulidad_nacional_pct) >= 5 ? 'Alta' : 'Controlada',
          badgeKind: Number(k.tasa_nulidad_nacional_pct) >= 5 ? 'rojo' : 'ambar',
          sub: 'Vicios de procedimiento en 1ra instancia'
        })}
        ${C.kpiCard({
          label: 'Mediana Atención EPS',
          value: k.mediana_dias_atencion_eps != null ? `${k.mediana_dias_atencion_eps} días` : 'Sin dato',
          sub: `Cumplimiento plazo legal: ${C.fmtPct(k.cumplimiento_plazo_nacional_pct, 1)}`
        })}
        ${C.kpiCard({
          label: 'Resoluciones Evaluadas',
          value: C.fmtNum(k.total_resoluciones),
          sub: `${list.length} EPS cumplen muestra mínima`
        })}
        ${C.kpiCard({
          label: 'Mayor Tasa de Reversión',
          value: mayor.tasa_reversion_pct != null ? C.fmtPct(mayor.tasa_reversion_pct, 1) : '—',
          badge: mayor.eps || '—',
          badgeKind: 'rojo',
          sub: mayor.total_resueltos ? `${C.fmtNum(mayor.total_resueltos)} resoluciones` : ''
        })}
      </div>

      <div class="trass-grid-2">
        <section class="trass-card">
          <div class="trass-card-header">
            <div>
              <h2 class="trass-card-title">Matriz de Riesgo EPS (Volumen × Reversión)</h2>
              <p class="trass-card-subtitle">Eje X en escala logarítmica; tamaño de burbuja = % nulidad</p>
            </div>
          </div>
          ${C.quadrantScatterSvg(scatterPts, {
            logX: true,
            refY: Number(k.tasa_reversion_nacional_pct) || 46,
            xLabel: 'Resoluciones TRASS (escala log)',
            yLabel: 'Tasa de Reversión (%)',
            yFmt: (v) => `${Math.round(v)}%`,
            ariaLabel: 'Matriz de riesgo EPS',
            legend: [
              { color: '#b42318', label: 'Alta reversión (≥ 60%)' },
              { color: '#f59e0b', label: 'Media (40–60%)' },
              { color: '#46A500', label: 'Baja (< 40%)' }
            ]
          })}
        </section>

        <section class="trass-card">
          <div class="trass-card-header">
            <div>
              <h2 class="trass-card-title">Desglose 100% de fallos (Top 15 EPS)</h2>
              <p class="trass-card-subtitle">Categorías mutuamente excluyentes (sin doble conteo)</p>
            </div>
          </div>
          ${C.stackedHorizontalBars(fallosBars, [
            { key: 'fundado', label: 'Fundado', color: '#b42318' },
            { key: 'fundado_en_parte', label: 'Fundado en parte', color: '#ea580c' },
            { key: 'nulo', label: 'Nulo', color: '#f59e0b' },
            { key: 'infundado', label: 'Infundado', color: '#066EC8' },
            { key: 'improcedente', label: 'Improcedente', color: '#94a3b8' }
          ], { normalized: true, valueFormatter: (it) => `${Number(it.revPct || 0).toFixed(1)}%` })}
        </section>
      </div>

      <div class="trass-grid-2">
        <section class="trass-card">
          <div class="trass-card-header">
            <div>
              <h2 class="trass-card-title">Tendencia trimestral nacional</h2>
              <p class="trass-card-subtitle">Evolución de la Tasa de Reversión (%)</p>
            </div>
          </div>
          ${C.lineBandChartSvg(tendencia.promedio_nacional || [], {
            xKey: 'periodo',
            yTickFmt: (v) => `${v.toFixed(0)}%`,
            ariaLabel: 'Tendencia trimestral nacional de reversión',
            lines: [{ key: 'tasa_reversion_pct', label: 'Reversión Nacional (%)', color: '#05509B', width: 2.3 }]
          })}
        </section>

        <section class="trass-card">
          <div class="trass-card-header">
            <div>
              <h2 class="trass-card-title">Mapa de calor EPS × Materia (% Reversión)</h2>
              <p class="trass-card-subtitle">Top 10 EPS × Top 6 materias</p>
            </div>
          </div>
          ${C.heatmapTable(hmRows, hmCols, cellMap, { rowTitle: 'EPS', maxVal: 100 })}
        </section>
      </div>

      <section class="trass-card">
        <div class="trass-card-header">
          <div>
            <h2 class="trass-card-title">Scorecard comparativo de EPS</h2>
            <p class="trass-card-subtitle">Haz clic en "Ficha y motivos" para ver los motivos reales de nulidad/revocatoria (TRM_MOT_FAL)</p>
          </div>
        </div>
        <div class="trass-table-wrap">
          <table class="trass-table">
            <thead>
              <tr>
                <th>EPS</th>
                <th class="num">Resueltos</th>
                <th class="num">Reversión</th>
                <th class="num">Nulidad</th>
                <th class="num">Med. Res. EPS</th>
                <th class="num">Med. Not. EPS</th>
                <th class="num">Cumpl. Plazo</th>
                <th class="num">Score (0–100)</th>
                <th>Acción</th>
              </tr>
            </thead>
            <tbody>${tableRows || '<tr><td colspan="9">Sin EPS que cumplan el filtro.</td></tr>'}</tbody>
          </table>
        </div>
      </section>
    `;

    const minSel = host.querySelector('#p3-min-n');
    if (minSel) {
      minSel.addEventListener('change', () => {
        localState.min_n = Number(minSel.value) || 100;
        render(host, ctx);
      });
    }

    host.querySelectorAll('[data-p3-ficha-id]').forEach((btn) => {
      btn.addEventListener('click', () => {
        openEpsFicha(btn.dataset.p3FichaId, btn.dataset.p3FichaName, ctx);
      });
    });
  }

  window.TrassTabs = window.TrassTabs || {};
  window.TrassTabs.scorecard = { render };
})(window);
