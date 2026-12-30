/**
 * Sub-pestaña 1 · Propuesta 1: Mapa de Calor Geoespacial y Focos Críticos (TRASS)
 * Version: 20261230-01
 */
(function (window) {
  'use strict';

  const C = window.TrassCharts;
  const Api = window.TrassApi;
  const esc = C.esc;

  const localState = {
    granularidad: 'semanal',
    q: '',
    limit: 25,
    offset: 0
  };

  function commonParams(filters) {
    return {
      desde: filters.desde,
      hasta: filters.hasta,
      departamento: filters.departamento,
      eps_id: filters.eps_id,
      consolidar_sedapal: filters.consolidar_sedapal ? 'true' : 'false'
    };
  }

  async function render(host, ctx) {
    const f = ctx.filters;
    const base = commonParams(f);
    host.innerHTML = `<div class="trass-state">Cargando Focos Críticos (Propuesta 1)…</div>`;

    let resumen;
    let serie;
    let expedientes;
    try {
      [resumen, serie, expedientes] = await Promise.all([
        Api.focosResumen(base),
        Api.focosSerie({ ...base, granularidad: localState.granularidad }),
        Api.focosExpedientes({ ...base, q: localState.q, limit: localState.limit, offset: localState.offset })
      ]);
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      host.innerHTML = `<div class="trass-state trass-state--error">Error cargando Focos Críticos: ${esc(window.OlmoApi.apiErrorMessage(err))}</div>`;
      return;
    }

    const k = resumen.kpis || {};
    const sem = k.semaforo_alerta || 'verde';
    const mat1 = k.materia_principal || {};
    const csvLink = Api.focosCsvUrl({ ...base, q: localState.q });

    // Top 15 distritos apilados por materia
    const matColors = ['#05509B', '#066EC8', '#23D2FA', '#46A500', '#f59e0b', '#64748b'];
    const matTotals = {};
    (resumen.top_15_distritos || []).forEach((d) => {
      Object.entries(d.por_materia || {}).forEach(([m, v]) => {
        matTotals[m] = (matTotals[m] || 0) + (Number(v) || 0);
      });
    });
    const topMats = Object.entries(matTotals)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 5)
      .map(([m]) => m);
    const segments = topMats.map((m, i) => ({ key: m, label: m, color: matColors[i] }));
    segments.push({ key: '__otras__', label: 'Otras materias', color: '#94a3b8' });

    const barItems = (resumen.top_15_distritos || []).map((d) => {
      const vals = {};
      let otras = 0;
      Object.entries(d.por_materia || {}).forEach(([m, v]) => {
        if (topMats.includes(m)) vals[m] = (vals[m] || 0) + Number(v);
        else otras += Number(v);
      });
      vals.__otras__ = otras;
      return {
        label: `${d.distrito || d.cod_ubi} (${d.departamento || ''})`,
        total: Number(d.total) || 0,
        values: vals
      };
    });

    const alertasRows = (resumen.radar_alertas || []).map((a) => {
      const z = a.z_score !== null && a.z_score !== undefined ? Number(a.z_score).toFixed(2) : '—';
      const badgeCls = a.es_alerta ? 'trass-badge-rojo' : 'trass-badge-neutral';
      return `
        <tr class="${a.es_alerta ? 'is-row-alert' : ''}">
          <td><strong>${esc(a.distrito)}</strong><br><span class="trass-kpi-sub">${esc(a.departamento)} · ${esc(a.cod_ubi)}</span></td>
          <td class="num">${C.fmtNum(a.expedientes)}</td>
          <td class="num">${a.media_12sem != null ? Number(a.media_12sem).toFixed(1) : '—'}</td>
          <td><span class="trass-badge ${badgeCls}">Z = ${z}</span></td>
          <td>${C.sparklineSvg(a.sparkline_12sem, a.es_alerta ? '#b42318' : '#066EC8')}</td>
          <td>${esc(a.materia_dominante || '—')}</td>
          <td>${esc(a.eps_principal || '—')}</td>
        </tr>
      `;
    }).join('');

    const expRows = (expedientes.items || []).map((e) => `
      <tr>
        <td style="font-family:JetBrains Mono,monospace;font-weight:700;">${esc(e.num_exp)}</td>
        <td>${esc(e.fec_ing || '—')}</td>
        <td>${esc(e.cod_sum || '—')}</td>
        <td>${esc(e.dir_sum || '—')}</td>
        <td>${esc(e.distrito || e.cod_ubi || '—')}<br><span class="trass-kpi-sub">${esc(e.departamento || '')}</span></td>
        <td>${esc(e.eps || '—')}</td>
        <td>${esc(e.des_mat_rec || '—')}</td>
      </tr>
    `).join('');

    host.innerHTML = `
      <div class="trass-kpi-grid">
        ${C.kpiCard({
          label: 'Total Expedientes TRASS',
          value: C.fmtNum(k.total_expedientes),
          sub: k.variacion_pct != null ? `Variación: ${k.variacion_pct}% vs. periodo ant.` : 'Periodo seleccionado'
        })}
        ${C.kpiCard({
          label: 'Suministros Únicos Afectados',
          value: C.fmtNum(k.suministros_unicos),
          sub: `Ratio: ${k.ratio_exp_suministro != null ? k.ratio_exp_suministro : '—'} exp./suministro`
        })}
        ${C.kpiCard({
          label: 'Distritos en Alerta (Z ≥ 2)',
          value: C.fmtNum(k.distritos_alerta_z2),
          badge: `Semáforo ${sem.toUpperCase()}`,
          badgeKind: sem,
          sub: `Última semana cerrada: ${resumen.ultima_semana || '—'}`
        })}
        ${C.kpiCard({
          label: 'Cobertura Geográfica UBIGEO',
          value: C.fmtPct(k.cobertura_geografica_pct, 1),
          sub: 'Nivel 2: Top 2,000 puntos geocodificados'
        })}
        ${C.kpiCard({
          label: 'Materia #1',
          value: mat1.participacion_pct != null ? C.fmtPct(mat1.participacion_pct, 1) : '—',
          sub: `${mat1.nombre || 'Sin dato'} (${C.fmtNum(mat1.expedientes)} exp.)`
        })}
      </div>

      <div class="trass-grid-2">
        <section class="trass-card">
          <div class="trass-card-header">
            <div>
              <h2 class="trass-card-title">Top 15 distritos por volumen y materia</h2>
              <p class="trass-card-subtitle">Desglose acumulado por materia de reclamo</p>
            </div>
            <div class="trass-card-actions">
              <button type="button" class="trass-btn-sm trass-btn-sm--primary" data-p1-open-map>Ver en mapa Leaflet →</button>
            </div>
          </div>
          ${C.stackedHorizontalBars(barItems, segments)}
        </section>

        <section class="trass-card">
          <div class="trass-card-header">
            <div>
              <h2 class="trass-card-title">Evolución temporal con banda μ ± 2σ</h2>
              <p class="trass-card-subtitle">Detecta picos anómalos frente a la media móvil de 12 periodos</p>
            </div>
            <div class="trass-subpills" role="group" aria-label="Granularidad">
              <button type="button" class="trass-subpill ${localState.granularidad === 'semanal' ? 'is-active' : ''}" data-p1-gran="semanal">Semanal</button>
              <button type="button" class="trass-subpill ${localState.granularidad === 'mensual' ? 'is-active' : ''}" data-p1-gran="mensual">Mensual</button>
            </div>
          </div>
          ${C.lineBandChartSvg(serie.series || [], {
            ariaLabel: 'Evolución temporal de expedientes TRASS con banda de normalidad',
            xKey: 'periodo',
            band: { sup: 'banda_sup', inf: 'banda_inf', label: 'Banda normalidad (μ ± 2σ)' },
            lines: [
              { key: 'media_12', label: 'Media móvil', color: '#64748b', width: 1.6, dashed: true },
              { key: 'valor', label: 'Expedientes', color: '#05509B', width: 2.3 }
            ]
          })}
        </section>
      </div>

      <section class="trass-card">
        <div class="trass-card-header">
          <div>
            <h2 class="trass-card-title">Radar de Alertas Tempranas (semana ${esc(resumen.ultima_semana || '—')})</h2>
            <p class="trass-card-subtitle">Distritos ordenados por severidad de anomalía territorial (Z-score vs. 12 semanas previas)</p>
          </div>
        </div>
        <div class="trass-table-wrap">
          <table class="trass-table">
            <thead>
              <tr>
                <th>Distrito</th>
                <th class="num">Exp. sem.</th>
                <th class="num">Media 12s</th>
                <th>Z-score</th>
                <th>Tendencia 12s</th>
                <th>Materia dominante</th>
                <th>EPS principal</th>
              </tr>
            </thead>
            <tbody>${alertasRows || '<tr><td colspan="7">Sin alertas registradas.</td></tr>'}</tbody>
          </table>
        </div>
      </section>

      <section class="trass-card">
        <div class="trass-card-header">
          <div>
            <h2 class="trass-card-title">Detalle operativo de expedientes (Drill-down)</h2>
            <p class="trass-card-subtitle">Exportación CSV UTF-8 con BOM compatible con Excel</p>
          </div>
          <div class="trass-card-actions">
            <input type="search" id="p1-exp-search" placeholder="Buscar N° exp., suministro o dirección…" value="${esc(localState.q)}" style="height:32px;padding:0 8px;border:1px solid var(--app-border);border-radius:6px;font-size:0.8rem;min-width:220px;">
            <button type="button" class="trass-btn-sm" id="p1-exp-search-btn">Buscar</button>
            <a class="trass-btn-sm trass-btn-sm--primary" href="${esc(csvLink)}" download>⬇ Descargar CSV</a>
          </div>
        </div>
        <div class="trass-table-wrap">
          <table class="trass-table">
            <thead>
              <tr>
                <th>N° Expediente</th>
                <th>Ingreso</th>
                <th>Suministro</th>
                <th>Dirección</th>
                <th>Distrito</th>
                <th>EPS</th>
                <th>Materia</th>
              </tr>
            </thead>
            <tbody>${expRows || '<tr><td colspan="7">Sin expedientes para los filtros actuales.</td></tr>'}</tbody>
          </table>
        </div>
        ${C.paginationHtml(expedientes.total, localState.limit, localState.offset, 'p1-exp')}
      </section>
    `;

    host.querySelectorAll('[data-p1-gran]').forEach((btn) => {
      btn.addEventListener('click', () => {
        localState.granularidad = btn.dataset.p1Gran;
        render(host, ctx);
      });
    });

    const openMapBtn = host.querySelector('[data-p1-open-map]');
    if (openMapBtn) {
      openMapBtn.addEventListener('click', () => {
        if (window.TrassMapLayer && typeof window.TrassMapLayer.activateLayer === 'function') {
          window.TrassMapLayer.activateLayer('p1_focos', 'DISTRICT', true);
        }
        if (window.olmoEarthApp && window.olmoEarthApp.applyState) {
          window.olmoEarthApp.applyState({ ...window.appState, executive: false, trassMode: false });
        }
      });
    }

    const searchBtn = host.querySelector('#p1-exp-search-btn');
    const searchInput = host.querySelector('#p1-exp-search');
    if (searchBtn && searchInput) {
      const doSearch = () => {
        localState.q = searchInput.value.trim();
        localState.offset = 0;
        render(host, ctx);
      };
      searchBtn.addEventListener('click', doSearch);
      searchInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') doSearch();
      });
    }

    host.querySelectorAll('[data-p1-exp-page]').forEach((btn) => {
      btn.addEventListener('click', () => {
        localState.offset = Number(btn.dataset.p1ExpPage) || 0;
        render(host, ctx);
      });
    });
  }

  window.TrassTabs = window.TrassTabs || {};
  window.TrassTabs.focos = { render };
})(window);
