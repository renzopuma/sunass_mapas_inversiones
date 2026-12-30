/**
 * Sub-pestaña 6 · Propuesta 6: Inversión Pública en Saneamiento (MEF) vs. Conflictividad Ciudadana
 *
 * NOTA POBLACIONAL OBLIGATORIA:
 * Los indicadores per cápita (`devengado_per_capita`) y tasas por cada 10,000 hab. (`tasa_reclamos_10k`)
 * utilizan la población oficial del Censo Nacional INEI 2017 (CPV 2017). El banner superior muestra
 * siempre `fuente_poblacion.nota_usuario` proveniente del backend.
 *
 * Version: 20261230-01
 */
(function (window) {
  'use strict';

  const C = window.TrassCharts;
  const Api = window.TrassApi;
  const core = window.OlmoCore || {};
  const esc = C.esc;
  const fmtMoneyCompact = core.fmtMoneyCompact || ((v) => `S/ ${C.fmtNum(v)}`);

  const localState = {
    anio_desde: 2024,
    anio_hasta: 2026,
    nivel_gobierno: 'ALL',
    tipo_gasto: 'proyecto',
    tipo_reclamo: 'todos',
    cuadrante: '',
    limit: 25,
    offset: 0
  };

  async function render(host, ctx) {
    const f = ctx.filters;
    const base = {
      anio_desde: localState.anio_desde,
      anio_hasta: localState.anio_hasta,
      nivel_gobierno: localState.nivel_gobierno,
      tipo_gasto: localState.tipo_gasto,
      tipo_reclamo: localState.tipo_reclamo,
      departamento: f.departamento
    };
    host.innerHTML = `<div class="trass-state">Cargando Inversión MEF vs. Conflictividad (Propuesta 6)…</div>`;

    let resumen;
    let evo;
    let ranking;
    try {
      [resumen, evo, ranking] = await Promise.all([
        Api.invResumen(base),
        Api.invEvolucion({ ...base, granularidad: 'anual' }),
        Api.invRanking({ ...base, cuadrante: localState.cuadrante, limit: localState.limit, offset: localState.offset })
      ]);
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      host.innerHTML = `<div class="trass-state trass-state--error">Error cargando Propuesta 6: ${esc(window.OlmoApi.apiErrorMessage(err))}</div>`;
      return;
    }

    const k = resumen.kpis || {};
    const pts = resumen.cuadrantes || [];
    const clsHelper = Api.computeP6DisplayClasses(pts);
    const csvLink = Api.invCsvUrl({ ...base, cuadrante: localState.cuadrante });

    // Scatter points con resaltado visual explícito para "Alta conflictividad · Inversión media"
    const mediaCount = pts.filter((p) => clsHelper.classify(p).code === 'ALTA_CONF_INV_MEDIA').length;
    const scatterPts = pts
      .filter((p) => p.devengado_per_capita != null && p.tasa_reclamos_10k != null)
      .map((p) => {
        const dc = clsHelper.classify(p);
        const showLbl = dc.code === 'ALTA_CONF_INV_MEDIA' || dc.code === 'ZONA_DESATENDIDA' || dc.code === 'INVERSION_INEFICAZ';
        return {
          x: Number(p.devengado_per_capita) || 0,
          y: Number(p.tasa_reclamos_10k) || 0,
          r: Math.max(4, Math.min(16, 3 + Math.sqrt(Number(p.poblacion) || 1) / 95)),
          color: dc.color,
          stroke: dc.stroke,
          dashed: dc.dashed,
          label: p.distrito || p.code,
          showLabel: showLbl && Number(p.reclamos) >= 1200,
          tooltip: `${p.distrito || p.code} (${p.departamento || ''})\nEtiqueta: ${dc.label}\nPoblación (CPV 2017): ${C.fmtNum(p.poblacion)}\nDevengado/hab.: S/ ${Number(p.devengado_per_capita).toFixed(2)}\nReclamos/10k hab.: ${Number(p.tasa_reclamos_10k).toFixed(1)} (${C.fmtNum(p.reclamos)} exp.)\nEjecución: ${C.fmtPct(p.ejecucion_pct, 1)}`
        };
      });

    const rankRows = (ranking.items || []).map((r) => {
      const dc = clsHelper.classify(r);
      const rowCls = dc.code === 'ALTA_CONF_INV_MEDIA'
        ? 'is-row-media'
        : (dc.code === 'ZONA_DESATENDIDA' ? 'is-row-alert' : '');
      return `
        <tr class="${rowCls}">
          <td><strong>${esc(r.distrito || r.cod_ubi)}</strong><br><span class="trass-kpi-sub">${esc(r.departamento || '')} · ${esc(r.cod_ubi)}</span></td>
          <td class="num">${C.fmtNum(r.poblacion)}</td>
          <td class="num">${fmtMoneyCompact(r.pim)}</td>
          <td class="num">${fmtMoneyCompact(r.devengado)}</td>
          <td class="num">${C.fmtPct(r.ejecucion_pct, 1)}</td>
          <td class="num">${r.devengado_per_capita != null ? `S/ ${Number(r.devengado_per_capita).toFixed(2)}` : '—'}</td>
          <td class="num">${C.fmtNum(r.reclamos)}</td>
          <td class="num">${r.tasa_reclamos_10k != null ? Number(r.tasa_reclamos_10k).toFixed(1) : '—'}</td>
          <td>
            <span class="trass-badge ${dc.badgeClass}">${esc(dc.label)}</span>
            ${dc.code === 'ALTA_CONF_INV_MEDIA' ? `<br><span class="trass-kpi-sub">Backend: ${esc(dc.backendCode)}</span>` : ''}
          </td>
        </tr>
      `;
    }).join('');

    host.innerHTML = `
      ${C.censo2017Banner(resumen.fuente_poblacion)}

      <div class="trass-local-controls">
        <div class="trass-inline-filters">
          <div class="trass-filter-group" style="min-width:110px;">
            <label for="p6-ad">Año desde</label>
            <select id="p6-ad">${[2024, 2025, 2026].map((y) => `<option value="${y}" ${localState.anio_desde === y ? 'selected' : ''}>${y}</option>`).join('')}</select>
          </div>
          <div class="trass-filter-group" style="min-width:110px;">
            <label for="p6-ah">Año hasta</label>
            <select id="p6-ah">${[2024, 2025, 2026].map((y) => `<option value="${y}" ${localState.anio_hasta === y ? 'selected' : ''}>${y}</option>`).join('')}</select>
          </div>
          <div class="trass-filter-group">
            <label for="p6-ng">Nivel gobierno</label>
            <select id="p6-ng">
              <option value="ALL" ${localState.nivel_gobierno === 'ALL' ? 'selected' : ''}>Todos</option>
              <option value="E" ${localState.nivel_gobierno === 'E' ? 'selected' : ''}>Nacional / MVCS</option>
              <option value="R" ${localState.nivel_gobierno === 'R' ? 'selected' : ''}>Regional</option>
              <option value="M" ${localState.nivel_gobierno === 'M' ? 'selected' : ''}>Local / Municipal</option>
            </select>
          </div>
          <div class="trass-filter-group">
            <label for="p6-tg">Tipo gasto MEF</label>
            <select id="p6-tg">
              <option value="proyecto" ${localState.tipo_gasto === 'proyecto' ? 'selected' : ''}>Solo Proyectos</option>
              <option value="actividad" ${localState.tipo_gasto === 'actividad' ? 'selected' : ''}>Solo Actividades</option>
              <option value="todos" ${localState.tipo_gasto === 'todos' ? 'selected' : ''}>Todo Saneamiento</option>
            </select>
          </div>
          <div class="trass-filter-group">
            <label for="p6-tr">Tipo reclamo</label>
            <select id="p6-tr">
              <option value="todos" ${localState.tipo_reclamo === 'todos' ? 'selected' : ''}>Todos</option>
              <option value="comercial" ${localState.tipo_reclamo === 'comercial' ? 'selected' : ''}>Comercial</option>
              <option value="operacional" ${localState.tipo_reclamo === 'operacional' ? 'selected' : ''}>Operacional</option>
            </select>
          </div>
        </div>
        <button type="button" class="trass-btn-sm trass-btn-sm--primary" data-p6-open-map>Ver mapa distrital →</button>
      </div>

      <div class="trass-kpi-grid">
        ${C.kpiCard({
          label: 'PIM Saneamiento (MEF)',
          value: fmtMoneyCompact(k.pim_total),
          sub: `PIA: ${fmtMoneyCompact(k.pia_total)}`
        })}
        ${C.kpiCard({
          label: 'Devengado Total (% Ejec.)',
          value: fmtMoneyCompact(k.devengado_total),
          badge: `${C.fmtPct(k.ejecucion_pct, 1)} ejecutado`,
          badgeKind: Number(k.ejecucion_pct) >= 75 ? 'verde' : 'ambar',
          sub: `${C.fmtNum(k.territorios_evaluados)} distritos evaluados`
        })}
        ${C.kpiCard({
          label: 'Devengado per Cápita',
          value: k.devengado_per_capita_nacional != null ? `S/ ${Number(k.devengado_per_capita_nacional).toFixed(2)}` : '—',
          badge: 'Censo INEI 2017',
          badgeKind: 'info',
          sub: 'S/ por habitante acumulado'
        })}
        ${C.kpiCard({
          label: 'Alertas Territoriales',
          value: C.fmtNum(k.distritos_alta_conflictividad_baja_ejecucion),
          badge: `${C.fmtNum(k.distritos_alta_inversion_conflictividad_persistente)} ineficaces`,
          badgeKind: 'desatendida',
          sub: `${mediaCount} en franja Alta conf. · Inv. media`
        })}
      </div>

      <div class="trass-grid-2">
        <section class="trass-card">
          <div class="trass-card-header">
            <div>
              <h2 class="trass-card-title">Matriz de Cuadrantes: Inversión vs. Conflictividad</h2>
              <p class="trass-card-subtitle">Se resalta en ámbar punteado la franja intermedia (tasa ≥ Q75 y Q25 &lt; Dev/hab &lt; Q75)</p>
            </div>
          </div>
          ${C.quadrantScatterSvg(scatterPts, {
            refX: clsHelper.q25Dev,
            refX2: clsHelper.q75Dev,
            refY: clsHelper.q75Rec,
            xLabel: 'Inversión devengada per cápita (S/ hab. · CPV 2017)',
            yLabel: 'Reclamos por 10,000 hab.',
            ariaLabel: 'Matriz de cuadrantes inversión vs conflictividad',
            legend: [
              { color: '#b42318', label: 'Zona desatendida' },
              { color: '#f59e0b', dashed: true, label: 'Alta conflictividad · Inversión media' },
              { color: '#ea580c', label: 'Inversión ineficaz' },
              { color: '#46A500', label: 'Atendida estable' },
              { color: '#64748b', label: 'Baja prioridad' }
            ]
          })}
        </section>

        <section class="trass-card">
          <div class="trass-card-header">
            <div>
              <h2 class="trass-card-title">Evolución anual: Gasto MEF vs. Reclamos</h2>
              <p class="trass-card-subtitle">Serie anual consolidada (en S/ millones de devengado y PIM)</p>
            </div>
          </div>
          ${C.lineBandChartSvg((evo.series || []).map((s) => ({
            periodo: s.periodo,
            pim_m: Math.round((Number(s.pim) || 0) / 1e6),
            dev_m: Math.round((Number(s.devengado) || 0) / 1e6),
            com: Number(s.reclamos_comerciales) || 0,
            ope: Number(s.reclamos_operacionales) || 0
          })), {
            xKey: 'periodo',
            ariaLabel: 'Evolución anual de gasto MEF en millones',
            yTickFmt: (v) => `S/${Math.round(v)}M`,
            lines: [
              { key: 'pim_m', label: 'PIM (S/ M)', color: '#066EC8', width: 2, dashed: true },
              { key: 'dev_m', label: 'Devengado (S/ M)', color: '#46A500', width: 2.5 }
            ]
          })}
          <div class="trass-table-wrap" style="margin-top:10px;">
            <table class="trass-table">
              <thead><tr><th>Año</th><th class="num">PIM</th><th class="num">Devengado</th><th class="num">Rec. Comerciales</th><th class="num">Rec. Operacionales</th></tr></thead>
              <tbody>
                ${(evo.series || []).map((s) => `
                  <tr>
                    <td><strong>${esc(s.periodo)}</strong></td>
                    <td class="num">${fmtMoneyCompact(s.pim)}</td>
                    <td class="num">${fmtMoneyCompact(s.devengado)}</td>
                    <td class="num">${C.fmtNum(s.reclamos_comerciales)}</td>
                    <td class="num">${C.fmtNum(s.reclamos_operacionales)}</td>
                  </tr>
                `).join('')}
              </tbody>
            </table>
          </div>
        </section>
      </div>

      <section class="trass-card">
        <div class="trass-card-header">
          <div>
            <h2 class="trass-card-title">Ranking ejecutivo de distritos prioritarios (MEF / MVCS)</h2>
            <p class="trass-card-subtitle">Tasas calculadas con población oficial INEI Censo 2017 (CPV 2017)</p>
          </div>
          <div class="trass-card-actions">
            <select id="p6-cuadrante" style="height:32px;padding:0 8px;border:1px solid var(--app-border);border-radius:6px;font-size:0.8rem;">
              <option value="" ${localState.cuadrante === '' ? 'selected' : ''}>Todos los cuadrantes</option>
              <option value="ZONA_DESATENDIDA" ${localState.cuadrante === 'ZONA_DESATENDIDA' ? 'selected' : ''}>Zona desatendida</option>
              <option value="INVERSION_INEFICAZ" ${localState.cuadrante === 'INVERSION_INEFICAZ' ? 'selected' : ''}>Inversión ineficaz</option>
              <option value="ATENDIDA_ESTABLE" ${localState.cuadrante === 'ATENDIDA_ESTABLE' ? 'selected' : ''}>Atendida estable</option>
              <option value="BAJA_PRIORIDAD" ${localState.cuadrante === 'BAJA_PRIORIDAD' ? 'selected' : ''}>Baja prioridad (incl. franja media)</option>
            </select>
            <a class="trass-btn-sm trass-btn-sm--primary" href="${esc(csvLink)}" download>⬇ Descargar CSV</a>
          </div>
        </div>
        <div class="trass-table-wrap">
          <table class="trass-table">
            <thead>
              <tr>
                <th>Distrito</th>
                <th class="num">Pob. (2017)</th>
                <th class="num">PIM</th>
                <th class="num">Devengado</th>
                <th class="num">% Ejec.</th>
                <th class="num">Dev. / hab.</th>
                <th class="num">Reclamos</th>
                <th class="num">x 10k hab.</th>
                <th>Clasificación</th>
              </tr>
            </thead>
            <tbody>${rankRows || '<tr><td colspan="9">Sin distritos para los filtros actuales.</td></tr>'}</tbody>
          </table>
        </div>
        ${C.paginationHtml(ranking.total, localState.limit, localState.offset, 'p6-rnk')}
      </section>
    `;

    ['#p6-ad', '#p6-ah', '#p6-ng', '#p6-tg', '#p6-tr', '#p6-cuadrante'].forEach((sel) => {
      const el = host.querySelector(sel);
      if (!el) return;
      el.addEventListener('change', () => {
        if (sel === '#p6-ad') localState.anio_desde = Number(el.value) || 2024;
        if (sel === '#p6-ah') localState.anio_hasta = Number(el.value) || 2026;
        if (sel === '#p6-ng') localState.nivel_gobierno = el.value;
        if (sel === '#p6-tg') localState.tipo_gasto = el.value;
        if (sel === '#p6-tr') localState.tipo_reclamo = el.value;
        if (sel === '#p6-cuadrante') localState.cuadrante = el.value;
        localState.offset = 0;
        render(host, ctx);
      });
    });

    const openMapBtn = host.querySelector('[data-p6-open-map]');
    if (openMapBtn) {
      openMapBtn.addEventListener('click', () => {
        if (window.TrassMapLayer && typeof window.TrassMapLayer.activateLayer === 'function') {
          window.TrassMapLayer.activateLayer('p6_inversion', 'DISTRICT', false);
        }
        if (window.olmoEarthApp && window.olmoEarthApp.applyState) {
          window.olmoEarthApp.applyState({ ...window.appState, executive: false, trassMode: false });
        }
      });
    }

    host.querySelectorAll('[data-p6-rnk-page]').forEach((btn) => {
      btn.addEventListener('click', () => {
        localState.offset = Number(btn.dataset.p6RnkPage) || 0;
        render(host, ctx);
      });
    });
  }

  window.TrassTabs = window.TrassTabs || {};
  window.TrassTabs.inversion = { render };
})(window);
