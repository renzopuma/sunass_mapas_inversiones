/**
 * Sub-pestaña 2 · Propuesta 2: Radar de Reincidencia por Suministro y Puntos Crónicos
 * Version: 20261230-01
 */
(function (window) {
  'use strict';

  const C = window.TrassCharts;
  const Api = window.TrassApi;
  const esc = C.esc;

  const localState = {
    ventana: 'all',
    min_exp: 3,
    tipo_alerta: 'todos',
    limit: 25,
    offset: 0
  };

  async function openTimeline(epsId, codSum, ctx) {
    ctx.openModal360('TIMELINE DE SUMINISTRO', `Suministro ${codSum}`, 'Cargando historial cronológico…', '<div class="trass-state">Cargando…</div>');
    try {
      const data = await Api.reincTimeline(epsId, codSum, {
        desde: ctx.filters.desde,
        hasta: ctx.filters.hasta
      });
      const events = (data.timeline || []).map((ev) => {
        const fallo = String(ev.fallo || '').toUpperCase();
        const cls = ev.es_duplicado ? 'is-duplicado' : (fallo.includes('FUNDADO') && !fallo.includes('INFUNDADO') ? 'is-fundado' : '');
        const periodos = (ev.periodos_reclamados || []).join(', ');
        return `
          <div class="trass-timeline-item ${cls}">
            <div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;">
              <strong>${esc(ev.num_exp || ev.ide_exp)}</strong>
              <span class="trass-kpi-sub">Ingreso: ${esc(ev.fec_ing || '—')} ${ev.fec_res ? `· Res.: ${esc(ev.fec_res)}` : ''}</span>
            </div>
            <div style="margin-top:4px;display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
              <span class="trass-badge trass-badge-info">${esc(ev.materia || 'SIN MATERIA')}</span>
              ${ev.fallo ? `<span class="trass-badge ${fallo.includes('FUNDADO') && !fallo.includes('INFUNDADO') ? 'trass-badge-verde' : 'trass-badge-neutral'}">${esc(ev.fallo)}</span>` : ''}
              ${ev.es_duplicado ? '<span class="trass-badge trass-badge-rojo">DUPLICADO</span>' : ''}
              ${ev.tipo_asunto ? `<span class="trass-kpi-sub">${esc(ev.tipo_asunto)}</span>` : ''}
            </div>
            ${periodos ? `<div class="trass-kpi-sub" style="margin-top:4px;">Periodos reclamados: ${esc(periodos)}</div>` : ''}
          </div>
        `;
      }).join('');
      ctx.openModal360(
        'TIMELINE DE SUMINISTRO',
        `${data.eps || ''} · Suministro ${data.cod_sum || codSum}`,
        `${data.dir_sum && data.dir_sum !== ',' ? data.dir_sum + ' · ' : ''}${C.fmtNum(data.total_expedientes)} expedientes`,
        `<div class="trass-timeline">${events || '<div class="trass-state">Sin expedientes registrados.</div>'}</div>`
      );
    } catch (err) {
      ctx.openModal360('TIMELINE DE SUMINISTRO', `Suministro ${codSum}`, 'Error', `<div class="trass-state trass-state--error">${esc(window.OlmoApi.apiErrorMessage(err))}</div>`);
    }
  }

  async function render(host, ctx) {
    const f = ctx.filters;
    const base = {
      ventana: localState.ventana,
      min_exp: localState.min_exp,
      eps_id: f.eps_id,
      tipo_alerta: localState.tipo_alerta
    };
    host.innerHTML = `<div class="trass-state">Cargando Radar de Reincidencia (Propuesta 2)…</div>`;

    let resumen;
    let cronicos;
    try {
      [resumen, cronicos] = await Promise.all([
        Api.reincResumen(base),
        Api.reincCronicos({ ...base, limit: localState.limit, offset: localState.offset })
      ]);
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      host.innerHTML = `<div class="trass-state trass-state--error">Error cargando Reincidencia: ${esc(window.OlmoApi.apiErrorMessage(err))}</div>`;
      return;
    }

    const k = resumen.kpis || {};
    const rankItems = (resumen.ranking_eps || []).slice(0, 12).map((r) => ({
      label: r.eps || `EPS ${r.eps_id}`,
      total: Number(r.expedientes_reincidentes) || 0,
      values: { cronicos: Number(r.cronicos) || 0, exp: Number(r.expedientes_reincidentes) || 0 }
    }));

    // Build EPS x Materia matrix (top 8 EPS x top 6 materias)
    const matList = resumen.matriz_eps_materia || [];
    const epsTotals = {};
    const mTotals = {};
    const cellMap = new Map();
    matList.forEach((c) => {
      epsTotals[c.eps] = (epsTotals[c.eps] || 0) + (Number(c.expedientes) || 0);
      mTotals[c.materia] = (mTotals[c.materia] || 0) + (Number(c.expedientes) || 0);
      cellMap.set(`${c.eps}|||${c.materia}`, {
        val: Number(c.expedientes) || 0,
        text: C.fmtNum(c.expedientes),
        tip: `${c.eps}\n${c.materia}\nExpedientes: ${C.fmtNum(c.expedientes)}\nSuministros: ${C.fmtNum(c.suministros)}`
      });
    });
    const topEps = Object.entries(epsTotals).sort((a, b) => b[1] - a[1]).slice(0, 8).map(([x]) => x);
    const topMat = Object.entries(mTotals).sort((a, b) => b[1] - a[1]).slice(0, 6).map(([x]) => x);
    const maxCell = Math.max(...Array.from(cellMap.values()).map((c) => c.val), 1);

    const rowsHtml = (cronicos.items || []).map((it) => `
      <tr>
        <td style="font-family:JetBrains Mono,monospace;font-weight:700;">${esc(it.cod_sum)}</td>
        <td>${esc(it.eps || '—')}</td>
        <td>${esc(it.distrito || it.cod_ubi || '—')}<br><span class="trass-kpi-sub">${esc(it.dir_sum && it.dir_sum !== ',' ? it.dir_sum : '')}</span></td>
        <td class="num"><strong>${C.fmtNum(it.n_expedientes)}</strong></td>
        <td>${esc(it.materia_predominante || '—')}</td>
        <td class="num">${C.fmtNum(it.n_fundados_previos)}</td>
        <td class="num">${it.dias_promedio_entre_reclamos != null ? Number(it.dias_promedio_entre_reclamos).toFixed(1) : '—'}</td>
        <td>
          ${it.reincidencia_post_fundado ? '<span class="trass-badge trass-badge-rojo">Post-fundado</span> ' : ''}
          ${it.tiene_duplicados ? '<span class="trass-badge trass-badge-ambar">Duplicado</span>' : ''}
          ${!it.reincidencia_post_fundado && !it.tiene_duplicados ? `<span class="trass-badge trass-badge-neutral">${esc(it.nivel_reincidencia || 'LEVE')}</span>` : ''}
        </td>
        <td><button type="button" class="trass-btn-sm" data-p2-tl-eps="${esc(it.eps_id)}" data-p2-tl-sum="${esc(it.cod_sum)}">Ver timeline</button></td>
      </tr>
    `).join('');

    host.innerHTML = `
      <div class="trass-local-controls">
        <div class="trass-inline-filters">
          <div class="trass-filter-group">
            <label for="p2-ventana">Ventana</label>
            <select id="p2-ventana">
              <option value="12m" ${localState.ventana === '12m' ? 'selected' : ''}>Últimos 12 meses</option>
              <option value="24m" ${localState.ventana === '24m' ? 'selected' : ''}>Últimos 24 meses</option>
              <option value="all" ${localState.ventana === 'all' ? 'selected' : ''}>Histórico (2024–2026)</option>
            </select>
          </div>
          <div class="trass-filter-group">
            <label for="p2-min-exp">Mín. expedientes</label>
            <select id="p2-min-exp">
              <option value="2" ${localState.min_exp === 2 ? 'selected' : ''}>≥ 2 expedientes</option>
              <option value="3" ${localState.min_exp === 3 ? 'selected' : ''}>≥ 3 expedientes</option>
              <option value="5" ${localState.min_exp === 5 ? 'selected' : ''}>≥ 5 expedientes</option>
            </select>
          </div>
          <div class="trass-filter-group">
            <label for="p2-alerta">Tipo de alerta</label>
            <select id="p2-alerta">
              <option value="todos" ${localState.tipo_alerta === 'todos' ? 'selected' : ''}>Todos</option>
              <option value="cronicos" ${localState.tipo_alerta === 'cronicos' ? 'selected' : ''}>Solo crónicos</option>
              <option value="post_fundado" ${localState.tipo_alerta === 'post_fundado' ? 'selected' : ''}>Solo post-fallo fundado</option>
              <option value="duplicados" ${localState.tipo_alerta === 'duplicados' ? 'selected' : ''}>Solo duplicados</option>
            </select>
          </div>
        </div>
      </div>

      <div class="trass-kpi-grid">
        <div class="trass-kpi-card">
          <span class="trass-kpi-label">% Expedientes Reincidentes</span>
          <div class="trass-kpi-gauge-wrap">
            ${C.gaugeSvg(k.pct_expedientes_reincidentes, 'Reincidencia', '#05509B')}
            <span class="trass-kpi-sub">${C.fmtNum(k.expedientes_reincidentes)} expedientes de suministros con ≥ 2 ingresos</span>
          </div>
        </div>
        ${C.kpiCard({
          label: 'Suministros "Puntos Crónicos"',
          value: C.fmtNum(k.puntos_cronicos),
          badge: 'Efecto Pareto',
          badgeKind: 'cronico',
          sub: `Concentran ${C.fmtNum(k.expedientes_en_cronicos)} expedientes`
        })}
        ${C.kpiCard({
          label: 'Reincidencia Post-Fallo Fundado',
          value: C.fmtNum(k.casos_post_fallo_fundado),
          badge: 'Posible desacato',
          badgeKind: 'rojo',
          sub: 'Reclaman misma materia tras fallo fundado (≤ 180 días)'
        })}
        ${C.kpiCard({
          label: 'Duplicados / Acumulables',
          value: C.fmtNum(k.duplicados_o_acumulables),
          badge: 'Ahorro TRASS',
          badgeKind: 'ambar',
          sub: 'Asunto 249 o misma materia en ≤ 30 días'
        })}
      </div>

      <div class="trass-grid-2">
        <section class="trass-card">
          <div class="trass-card-header">
            <div>
              <h2 class="trass-card-title">Curva de Pareto de reincidencia</h2>
              <p class="trass-card-subtitle">Distribución de suministros según frecuencia de expedientes</p>
            </div>
          </div>
          ${C.paretoChartSvg(resumen.curva_pareto || [])}
        </section>

        <section class="trass-card">
          <div class="trass-card-header">
            <div>
              <h2 class="trass-card-title">Ranking EPS por expedientes reincidentes</h2>
              <p class="trass-card-subtitle">Top 12 EPS con mayor reincidencia</p>
            </div>
          </div>
          ${C.stackedHorizontalBars(rankItems, [{ key: 'exp', label: 'Expedientes reincidentes', color: '#066EC8' }])}
        </section>
      </div>

      <section class="trass-card">
        <div class="trass-card-header">
          <div>
            <h2 class="trass-card-title">Matriz de calor EPS × Materia (reincidencia)</h2>
            <p class="trass-card-subtitle">Volumen de expedientes reincidentes por materia</p>
          </div>
        </div>
        ${C.heatmapTable(topEps, topMat, cellMap, { rowTitle: 'EPS', maxVal: maxCell })}
      </section>

      <section class="trass-card">
        <div class="trass-card-header">
          <div>
            <h2 class="trass-card-title">Lista priorizada de Puntos Crónicos</h2>
            <p class="trass-card-subtitle">Haz clic en "Ver timeline" para inspeccionar la ficha cronológica del suministro</p>
          </div>
        </div>
        <div class="trass-table-wrap">
          <table class="trass-table">
            <thead>
              <tr>
                <th>Suministro</th>
                <th>EPS</th>
                <th>Distrito / Dirección</th>
                <th class="num"># Exp.</th>
                <th>Materia predominante</th>
                <th class="num">Fundados prev.</th>
                <th class="num">Días prom.</th>
                <th>Alertas</th>
                <th>Acción</th>
              </tr>
            </thead>
            <tbody>${rowsHtml || '<tr><td colspan="9">Sin suministros crónicos para este filtro.</td></tr>'}</tbody>
          </table>
        </div>
        ${C.paginationHtml(cronicos.total, localState.limit, localState.offset, 'p2-chr')}
      </section>
    `;

    ['#p2-ventana', '#p2-min-exp', '#p2-alerta'].forEach((sel) => {
      const el = host.querySelector(sel);
      if (!el) return;
      el.addEventListener('change', () => {
        if (sel === '#p2-ventana') localState.ventana = el.value;
        if (sel === '#p2-min-exp') localState.min_exp = Number(el.value) || 3;
        if (sel === '#p2-alerta') localState.tipo_alerta = el.value;
        localState.offset = 0;
        render(host, ctx);
      });
    });

    host.querySelectorAll('[data-p2-chr-page]').forEach((btn) => {
      btn.addEventListener('click', () => {
        localState.offset = Number(btn.dataset.p2ChrPage) || 0;
        render(host, ctx);
      });
    });

    host.querySelectorAll('[data-p2-tl-eps]').forEach((btn) => {
      btn.addEventListener('click', () => {
        openTimeline(btn.dataset.p2TlEps, btn.dataset.p2TlSum, ctx);
      });
    });
  }

  window.TrassTabs = window.TrassTabs || {};
  window.TrassTabs.reincidencia = { render };
})(window);
