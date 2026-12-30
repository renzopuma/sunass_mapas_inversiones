/**
 * Sub-pestaña 5 · Propuesta 5: Medidas Correctivas, Fiscalización, Supervisión Positiva y POI Histórico
 * Version: 20261230-01
 */
(function (window) {
  'use strict';

  const C = window.TrassCharts;
  const Api = window.TrassApi;
  const esc = C.esc;

  const localState = {
    subtab: 'mc', // mc | sup_fis | sup_pos | poi
    anio: 'all',
    solo_vencidas: true,
    solo_alerta_90: false,
    q: '',
    limit: 25,
    offset: 0,
    periodo_sup_pos: '2026-I'
  };

  async function renderSubView(host, ctx, resumen) {
    if (localState.subtab === 'mc') {
      const mcParams = {
        anio: localState.anio,
        eps_id: ctx.filters.eps_id,
        solo_vencidas: localState.solo_vencidas ? 'true' : 'false',
        solo_alerta_90: localState.solo_alerta_90 ? 'true' : 'false',
        q: localState.q,
        limit: localState.limit,
        offset: localState.offset
      };
      const alertas = await Api.gsfMcAlertas(mcParams);
      const csvLink = Api.gsfMcCsvUrl(mcParams);

      // Embudo por año
      const byYear = {};
      (resumen.embudo_mc || []).forEach((e) => {
        if (!byYear[e.ano]) byYear[e.ano] = {};
        byYear[e.ano][e.estado] = (byYear[e.ano][e.estado] || 0) + Number(e.total || 0);
      });
      const funnelItems = Object.entries(byYear).sort().map(([ano, vals]) => ({
        label: `Año ${ano}`,
        total: Object.values(vals).reduce((a, b) => a + b, 0),
        values: vals
      }));

      const epsVencItems = (resumen.top_eps_vencidas || []).map((x) => ({
        label: x.eps || 'NO VINCULADA A EPS',
        total: Number(x.total) || 0,
        values: { tot: Number(x.total) || 0 }
      }));

      const concItems = (resumen.top_conceptos_vencidas || []).map((x) => ({
        label: x.concepto || 'SIN CONCEPTO',
        total: Number(x.total) || 0,
        values: { tot: Number(x.total) || 0 }
      }));

      const mcRows = (alertas.items || []).map((m) => `
        <tr class="${m.vencida_abierta ? 'is-row-alert' : ''}">
          <td>${esc(m.ano)}</td>
          <td style="font-family:JetBrains Mono,monospace;">${esc(m.numero)}</td>
          <td><strong>${esc(m.eps || 'NO VINCULADA A EPS')}</strong><br><span class="trass-kpi-sub">Unidad SUNASS: ${esc(m.unidad_sunass || '—')}</span></td>
          <td>${esc(m.obs_inicial || m.tipo_concepto || '—')}</td>
          <td><span class="trass-badge ${m.vencida_abierta ? 'trass-badge-vencida' : 'trass-badge-info'}">${esc(m.estado)}</span></td>
          <td>${esc(m.fecha_vencimiento || '—')}</td>
          <td>${m.ind_alerta_90 ? '<span class="trass-badge trass-badge-rojo">90 días</span>' : '—'}</td>
        </tr>
      `).join('');

      return `
        <div class="trass-grid-2">
          <section class="trass-card">
            <div class="trass-card-header">
              <div><h2 class="trass-card-title">Embudo de estado de Medidas Correctivas</h2><p class="trass-card-subtitle">Comparativo por año (2024–2026)</p></div>
            </div>
            ${C.stackedHorizontalBars(funnelItems, [
              { key: 'IMPLEMENTADA TOTAL', label: 'Impl. total', color: '#46A500' },
              { key: 'IMPLEMENTADA PARCIAL', label: 'Impl. parcial', color: '#73CD1E' },
              { key: 'EN PROCESO (EN PLAZO)', label: 'En plazo', color: '#066EC8' },
              { key: 'EN PROCESO (VENCIDA)', label: 'Vencida abierta', color: '#b42318' },
              { key: 'INCUMPLIDA', label: 'Incumplida', color: '#ea580c' },
              { key: 'ARCHIVADA', label: 'Archivada', color: '#94a3b8' }
            ])}
          </section>
          <section class="trass-card">
            <div class="trass-card-header">
              <div><h2 class="trass-card-title">Top EPS sancionadas con MC vencidas</h2><p class="trass-card-subtitle">Resuelto vía GSF_EXPEDIENTE_FISCALIZACION.IDE_EPS</p></div>
            </div>
            ${C.stackedHorizontalBars(epsVencItems, [{ key: 'tot', label: 'MC vencidas', color: '#b42318' }], { hideLegend: true })}
          </section>
        </div>

        <section class="trass-card">
          <div class="trass-card-header">
            <div><h2 class="trass-card-title">Top conceptos (OBS_INICIAL) con MC vencidas</h2></div>
          </div>
          ${C.stackedHorizontalBars(concItems, [{ key: 'tot', label: 'MC vencidas', color: '#ea580c' }], { hideLegend: true })}
        </section>

        <section class="trass-card">
          <div class="trass-card-header">
            <div>
              <h2 class="trass-card-title">Bandeja accionable de alertas MC</h2>
              <p class="trass-card-subtitle">Exportación CSV UTF-8 con BOM</p>
            </div>
            <div class="trass-card-actions">
              <label class="trass-checkbox-label" style="height:30px;"><input type="checkbox" id="p5-venc" ${localState.solo_vencidas ? 'checked' : ''}><span>Solo vencidas</span></label>
              <label class="trass-checkbox-label" style="height:30px;"><input type="checkbox" id="p5-a90" ${localState.solo_alerta_90 ? 'checked' : ''}><span>Solo alerta 90d</span></label>
              <input type="search" id="p5-q" placeholder="Buscar EPS, N° MC o concepto…" value="${esc(localState.q)}" style="height:32px;padding:0 8px;border:1px solid var(--app-border);border-radius:6px;font-size:0.8rem;">
              <button type="button" class="trass-btn-sm" id="p5-q-btn">Filtrar</button>
              <a class="trass-btn-sm trass-btn-sm--primary" href="${esc(csvLink)}" download>⬇ Descargar CSV</a>
            </div>
          </div>
          <div class="trass-table-wrap">
            <table class="trass-table">
              <thead><tr><th>Año</th><th>Número</th><th>EPS sancionada</th><th>Concepto / Obs.</th><th>Estado</th><th>Vencimiento</th><th>Alerta 90d</th></tr></thead>
              <tbody>${mcRows || '<tr><td colspan="7">Sin medidas correctivas para este filtro.</td></tr>'}</tbody>
            </table>
          </div>
          ${C.paginationHtml(alertas.total, localState.limit, localState.offset, 'p5-mc')}
        </section>
      `;
    }

    if (localState.subtab === 'sup_fis') {
      const evo = resumen.evolucion_sup_fis || [];
      const rowsHtml = evo.map((r) => `
        <tr>
          <td><strong>${esc(r.ano)}</strong></td>
          <td class="num">${C.fmtNum(r.supervisiones_eps)}</td>
          <td class="num">${C.fmtNum(r.supervisiones_no_eps)}</td>
          <td class="num"><strong>${C.fmtNum((r.supervisiones_eps || 0) + (r.supervisiones_no_eps || 0))}</strong></td>
          <td class="num">${C.fmtPct(r.cumplimiento_plazo_informe_pct, 1)}</td>
          <td class="num">${C.fmtNum(r.fiscalizaciones_eps)}</td>
        </tr>
      `).join('');
      return `
        <section class="trass-card">
          <div class="trass-card-header">
            <div>
              <h2 class="trass-card-title">Evolución de Supervisión y Fiscalización (EPS vs. No EPS)</h2>
              <p class="trass-card-subtitle">Cumplimiento de plazo de informes de supervisión</p>
            </div>
          </div>
          <div class="trass-table-wrap">
            <table class="trass-table">
              <thead><tr><th>Año</th><th class="num">Sup. EPS</th><th class="num">Sup. No EPS</th><th class="num">Total Sup.</th><th class="num">Cumpl. Plazo Inf.</th><th class="num">Fiscalizaciones EPS</th></tr></thead>
              <tbody>${rowsHtml || '<tr><td colspan="6">Sin datos.</td></tr>'}</tbody>
            </table>
          </div>
        </section>
      `;
    }

    if (localState.subtab === 'sup_pos') {
      const sp = await Api.gsfSupPos({ periodo: localState.periodo_sup_pos, eps_id: ctx.filters.eps_id });
      const ciclos = (sp.ciclos || []).map((c) => {
        const epsRows = (c.por_eps || []).slice(0, 15).map((e) => `
          <tr>
            <td>${esc(e.eps)}</td>
            <td class="num">${C.fmtNum(e.total_det)}</td>
            <td class="num">${C.fmtNum(e.seleccionados_det)}</td>
            <td class="num">${C.fmtNum(e.procesados_det)}</td>
            <td class="num">${C.fmtPct(e.tasa_cierre_pct, 2)}</td>
          </tr>
        `).join('');
        return `
          <section class="trass-card">
            <div class="trass-card-header">
              <div>
                <h2 class="trass-card-title">Ciclo ${esc(c.periodo)} · ${esc(c.unidad)}</h2>
                <p class="trass-card-subtitle">Fecha proceso: ${esc(c.fec_pro || '—')} · Universo: ${C.fmtNum(c.tot_exp)} · Seleccionados: ${C.fmtNum(c.sel_exp)} (${C.fmtPct(c.cobertura_muestral_pct, 2)})</p>
              </div>
            </div>
            <div class="trass-table-wrap">
              <table class="trass-table">
                <thead><tr><th>EPS</th><th class="num">Universo det.</th><th class="num">Seleccionados</th><th class="num">Procesados</th><th class="num">Tasa cierre</th></tr></thead>
                <tbody>${epsRows || '<tr><td colspan="5">Sin detalle por EPS.</td></tr>'}</tbody>
              </table>
            </div>
          </section>
        `;
      }).join('');
      return `
        <div class="trass-local-controls">
          <div class="trass-subpills" role="group" aria-label="Ciclo SUP_POS">
            ${['2026-I', '2025-II', '2025-I', 'all'].map((p) => `<button type="button" class="trass-subpill ${localState.periodo_sup_pos === p ? 'is-active' : ''}" data-p5-per="${p}">${p === 'all' ? 'Todos' : p}</button>`).join('')}
          </div>
        </div>
        ${ciclos || '<div class="trass-state">Sin ciclos de Supervisión Positiva.</div>'}
      `;
    }

    // POI Histórico (hasta 2025)
    const poi = await Api.gsfPoi({ eps_id: ctx.filters.eps_id });
    const poiRows = (poi.items || []).slice(0, 100).map((it) => `
      <tr>
        <td>${esc(it.ano)}</td>
        <td>${esc(it.mes)}</td>
        <td>${esc(it.unidad || '—')}</td>
        <td>${esc(it.eps || '—')}</td>
        <td class="num">${C.fmtNum(it.ejecutadas)}</td>
        <td class="num">${C.fmtNum(it.poblacion_beneficiada)}</td>
      </tr>
    `).join('');
    return `
      <div class="trass-censo-banner">
        <span class="trass-censo-icon" aria-hidden="true">ℹ</span>
        <div><strong>Pestaña histórica:</strong> ${esc(poi.nota || 'GSF_REG_ACTIVIDAD sin registros en 2026 (vigencia hasta 2025).')}</div>
      </div>
      <section class="trass-card">
        <div class="trass-card-header"><div><h2 class="trass-card-title">Actividades POI históricas (hasta 2025)</h2></div></div>
        <div class="trass-table-wrap">
          <table class="trass-table">
            <thead><tr><th>Año</th><th>Mes</th><th>Unidad</th><th>EPS / ODS</th><th class="num">Ejecutadas</th><th class="num">Población benef.</th></tr></thead>
            <tbody>${poiRows || '<tr><td colspan="6">Sin registros históricos.</td></tr>'}</tbody>
          </table>
        </div>
      </section>
    `;
  }

  async function render(host, ctx) {
    host.innerHTML = `<div class="trass-state">Cargando Medidas Correctivas y GSF (Propuesta 5)…</div>`;
    let resumen;
    let bodyHtml;
    try {
      resumen = await Api.gsfResumen({ anio: localState.anio, eps_id: ctx.filters.eps_id });
      bodyHtml = await renderSubView(host, ctx, resumen);
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      host.innerHTML = `<div class="trass-state trass-state--error">Error cargando GSF/MC: ${esc(window.OlmoApi.apiErrorMessage(err))}</div>`;
      return;
    }

    const k = resumen.kpis || {};
    const uc = k.ultimo_ciclo_sup_pos || {};

    host.innerHTML = `
      <div class="trass-local-controls">
        <div class="trass-subpills" role="tablist" aria-label="Sub-vistas GSF">
          <button type="button" class="trass-subpill ${localState.subtab === 'mc' ? 'is-active' : ''}" data-p5-sub="mc">Medidas Correctivas</button>
          <button type="button" class="trass-subpill ${localState.subtab === 'sup_fis' ? 'is-active' : ''}" data-p5-sub="sup_fis">Supervisión y Fiscalización</button>
          <button type="button" class="trass-subpill ${localState.subtab === 'sup_pos' ? 'is-active' : ''}" data-p5-sub="sup_pos">Supervisión Positiva</button>
          <button type="button" class="trass-subpill ${localState.subtab === 'poi' ? 'is-active' : ''}" data-p5-sub="poi">POI Histórico (≤ 2025)</button>
        </div>
        <div class="trass-filter-group" style="min-width:120px;">
          <label for="p5-anio">Año GSF</label>
          <select id="p5-anio">
            <option value="all" ${localState.anio === 'all' ? 'selected' : ''}>Todos (2024–2026)</option>
            <option value="2026" ${localState.anio === '2026' ? 'selected' : ''}>2026</option>
            <option value="2025" ${localState.anio === '2025' ? 'selected' : ''}>2025</option>
            <option value="2024" ${localState.anio === '2024' ? 'selected' : ''}>2024</option>
          </select>
        </div>
      </div>

      <div class="trass-kpi-grid">
        ${C.kpiCard({ label: 'Total Medidas Correctivas', value: C.fmtNum(k.total_mc), sub: `En plazo: ${C.fmtNum(k.mc_en_plazo)}` })}
        ${C.kpiCard({ label: 'MC Vencidas Abiertas', value: C.fmtNum(k.mc_vencidas_abiertas), badge: 'Backlog crítico', badgeKind: 'vencida', sub: `Alerta 90 días: ${C.fmtNum(k.mc_alerta_90)}` })}
        ${C.kpiCard({ label: 'Implementación Efectiva', value: C.fmtPct(k.pct_implementacion_efectiva, 1), sub: `Total: ${C.fmtNum(k.mc_implementada_total)} · Incumplidas: ${C.fmtNum(k.mc_incumplidas)}` })}
        ${C.kpiCard({ label: 'Supervisiones / Fiscalizaciones', value: C.fmtNum(k.total_supervisiones), sub: `Fiscalizaciones: ${C.fmtNum(k.total_fiscalizaciones)}` })}
        ${C.kpiCard({ label: 'Último Ciclo SUP_POS', value: uc.periodo || '—', sub: uc.tot_exp ? `${uc.unidad}: ${C.fmtNum(uc.sel_exp)} / ${C.fmtNum(uc.tot_exp)} (${C.fmtPct(uc.cobertura_muestral_pct, 2)})` : '' })}
      </div>

      ${bodyHtml}
    `;

    host.querySelectorAll('[data-p5-sub]').forEach((btn) => {
      btn.addEventListener('click', () => {
        localState.subtab = btn.dataset.p5Sub;
        render(host, ctx);
      });
    });

    const anioSel = host.querySelector('#p5-anio');
    if (anioSel) {
      anioSel.addEventListener('change', () => {
        localState.anio = anioSel.value;
        localState.offset = 0;
        render(host, ctx);
      });
    }

    host.querySelectorAll('[data-p5-per]').forEach((btn) => {
      btn.addEventListener('click', () => {
        localState.periodo_sup_pos = btn.dataset.p5Per;
        render(host, ctx);
      });
    });

    const vencChk = host.querySelector('#p5-venc');
    if (vencChk) {
      vencChk.addEventListener('change', () => {
        localState.solo_vencidas = vencChk.checked;
        localState.offset = 0;
        render(host, ctx);
      });
    }

    const a90Chk = host.querySelector('#p5-a90');
    if (a90Chk) {
      a90Chk.addEventListener('change', () => {
        localState.solo_alerta_90 = a90Chk.checked;
        localState.offset = 0;
        render(host, ctx);
      });
    }

    const qBtn = host.querySelector('#p5-q-btn');
    const qInp = host.querySelector('#p5-q');
    if (qBtn && qInp) {
      const go = () => {
        localState.q = qInp.value.trim();
        localState.offset = 0;
        render(host, ctx);
      };
      qBtn.addEventListener('click', go);
      qInp.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); });
    }

    host.querySelectorAll('[data-p5-mc-page]').forEach((btn) => {
      btn.addEventListener('click', () => {
        localState.offset = Number(btn.dataset.p5McPage) || 0;
        render(host, ctx);
      });
    });
  }

  window.TrassTabs = window.TrassTabs || {};
  window.TrassTabs.gsf = { render };
})(window);
