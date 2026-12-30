/**
 * Capa Cartográfica TRASS / GSF / MEF sobre el mapa Leaflet existente (#map).
 * No altera ni borra las capas OlmoEarth existentes: renderiza en L.layerGroup() propios.
 * Version: 20261230-01
 */
(function (window) {
  'use strict';

  const Api = window.TrassApi;
  const core = window.OlmoCore || {};
  const esc = core.escapeHtml || ((v) => String(v == null ? '' : v));
  const fmtNum = core.fmtNumber || ((v) => String(v == null ? '—' : v));
  const fmtPct = core.fmtPct || ((v) => String(v == null ? '—' : `${v}%`));
  const fmtMoneyCompact = core.fmtMoneyCompact || ((v) => `S/ ${v}`);

  let polyGroup = null;
  let pointsGroup = null;
  let eventsReady = false;
  let canvasRenderer = null;

  function $(id) {
    return document.getElementById(id);
  }

  function ensureGroups() {
    const map = window.OlmoMapManager && window.OlmoMapManager.getMap();
    if (!map || typeof L === 'undefined') return null;
    if (!polyGroup) polyGroup = L.layerGroup().addTo(map);
    if (!pointsGroup) pointsGroup = L.layerGroup().addTo(map);
    if (!canvasRenderer && L.canvas) canvasRenderer = L.canvas({ padding: 0.5 });
    return map;
  }

  function setStatus(msg) {
    const el = $('trass-map-status');
    if (el) el.textContent = msg;
  }

  function setSwatches(items) {
    const el = $('trass-map-swatches');
    if (!el) return;
    if (!items || !items.length) {
      el.hidden = true;
      el.innerHTML = '';
      return;
    }
    el.hidden = false;
    el.innerHTML = items
      .map(
        (it) =>
          `<div class="trass-map-swatch-row"><span class="trass-map-swatch-box" style="background:${it.color};${it.dashed ? 'border-style:dashed;border-width:2px;' : ''}"></span><span>${esc(it.label)}</span></div>`
      )
      .join('');
  }

  function setCensoNote(fuente) {
    const el = $('trass-map-censo-note');
    if (!el) return;
    if (!fuente) {
      el.hidden = true;
      el.textContent = '';
      return;
    }
    el.hidden = false;
    el.textContent = `Fuente poblacional (${fuente.anio_referencia || 2017}): ${fuente.nota_usuario || ''}`;
  }

  function openInTrassTab(tabId, filterPatch) {
    if (window.TrassApp && typeof window.TrassApp.setFilters === 'function') {
      window.TrassApp.setFilters(filterPatch || {});
    }
    if (window.olmoEarthApp && typeof window.olmoEarthApp.applyState === 'function') {
      window.olmoEarthApp.applyState({
        ...window.appState,
        executive: false,
        trassMode: true,
        trassTab: tabId
      });
    }
  }

  function showDetailPanel(eyebrow, title, rowsHtml, tabId, filterPatch) {
    const panelEmpty = $('panel-empty');
    const searchResults = $('search-results');
    const featureDetail = $('feature-detail');
    const eyebrowEl = $('panel-eyebrow');
    const titleEl = $('panel-title');
    const metaEl = $('panel-meta');
    const closeBtn = $('btn-close-panel');
    if (panelEmpty) panelEmpty.hidden = true;
    if (searchResults) searchResults.hidden = true;
    if (closeBtn) closeBtn.hidden = false;
    if (eyebrowEl) eyebrowEl.textContent = eyebrow;
    if (titleEl) titleEl.textContent = title;
    if (metaEl) metaEl.textContent = 'Capa temática Reclamos y GSF';
    if (featureDetail) {
      featureDetail.hidden = false;
      featureDetail.innerHTML = `
        <dl class="detail-list">${rowsHtml}</dl>
        <div style="margin-top:12px;">
          <button type="button" class="trass-btn-sm trass-btn-sm--primary" id="btn-trass-panel-open">Abrir en Reclamos y GSF →</button>
        </div>
      `;
      const btn = featureDetail.querySelector('#btn-trass-panel-open');
      if (btn) {
        btn.addEventListener('click', () => openInTrassTab(tabId, filterPatch));
      }
    }
  }

  function colorP1(val) {
    const v = Number(val) || 0;
    if (v >= 5000) return '#b42318';
    if (v >= 2000) return '#ea580c';
    if (v >= 500) return '#f59e0b';
    if (v >= 100) return '#066EC8';
    return '#93c5fd';
  }

  function colorP4(revPct) {
    const v = Number(revPct) || 0;
    if (v >= 70) return '#b42318';
    if (v >= 50) return '#ea580c';
    if (v >= 35) return '#f59e0b';
    return '#46A500';
  }

  async function refreshPolygons() {
    const map = ensureGroups();
    if (!map) return;
    polyGroup.clearLayers();
    setCensoNote(null);

    const layerSel = $('trass-map-layer');
    const levelSel = $('trass-map-level');
    const mode = layerSel ? layerSel.value : 'off';
    const nivel = levelSel ? levelSel.value : 'DEPARTMENT';

    if (mode === 'off') {
      setSwatches([]);
      const microOn = $('chk-trass-microzonas') && $('chk-trass-microzonas').checked;
      setStatus(microOn ? 'Solo Micro-zonas N2 activas.' : 'Capas TRASS apagadas.');
      return;
    }

    setStatus('Cargando capa temática…');
    try {
      if (mode === 'p1_focos') {
        const data = await Api.focosMapa({ nivel });
        const feats = (data.features || []).filter((f) => f.geometry);
        L.geoJSON({ type: 'FeatureCollection', features: feats }, {
          style: (f) => {
            const p = f.properties || {};
            return {
              fillColor: colorP1(p.total_expedientes),
              fillOpacity: 0.65,
              color: p.es_alerta ? '#991b1b' : '#0F2942',
              weight: p.es_alerta ? 2.8 : 0.8
            };
          },
          onEachFeature: (f, layer) => {
            const p = f.properties || {};
            const name = p.distrito || p.departamento || p.code;
            layer.bindTooltip(`<strong>${esc(name)}</strong><br>Exp.: ${fmtNum(p.total_expedientes)}<br>${esc(p.materia_dominante || '')}`);
            layer.on('click', () => {
              showDetailPanel(
                `P1 · Focos Críticos (${nivel})`,
                name,
                `<div><dt>Expedientes</dt><dd>${fmtNum(p.total_expedientes)}</dd></div>` +
                `<div><dt>Suministros únicos</dt><dd>${fmtNum(p.suministros_unicos)}</dd></div>` +
                `<div><dt>Materia dominante</dt><dd>${esc(p.materia_dominante || '—')}</dd></div>` +
                `<div><dt>EPS principal</dt><dd>${esc(p.eps_principal || '—')}</dd></div>` +
                `<div><dt>Z-score semanal</dt><dd>${p.z_score != null ? Number(p.z_score).toFixed(2) : '—'}${p.es_alerta ? ' (ALERTA)' : ''}</dd></div>`,
                'focos',
                { departamento: p.departamento || '' }
              );
            });
          }
        }).addTo(polyGroup);
        setSwatches([
          { color: '#b42318', label: '≥ 5,000 exp.' },
          { color: '#ea580c', label: '2,000–4,999 exp.' },
          { color: '#f59e0b', label: '500–1,999 exp.' },
          { color: '#066EC8', label: '100–499 exp.' },
          { color: '#93c5fd', label: '< 100 exp.' }
        ]);
        setStatus(`P1 Focos: ${feats.length} polígonos (${nivel}).`);
      } else if (mode === 'p4_puente') {
        const data = await Api.puenteMapa({});
        const feats = (data.features || []).filter((f) => f.geometry);
        L.geoJSON({ type: 'FeatureCollection', features: feats }, {
          style: (f) => {
            const p = f.properties || {};
            return {
              fillColor: colorP4(p.tasa_reversion_pct),
              fillOpacity: 0.65,
              color: '#0F2942',
              weight: 1
            };
          },
          onEachFeature: (f, layer) => {
            const p = f.properties || {};
            layer.bindTooltip(`<strong>${esc(p.departamento)}</strong><br>Reversión: ${fmtPct(p.tasa_reversion_pct, 1)}<br>Supervisiones: ${fmtNum(p.supervisiones_gsf)}`);
            layer.on('click', () => {
              showDetailPanel(
                'P4 · Puente TRASS ↔ GSF',
                p.departamento || 'Departamento',
                `<div><dt>Resoluciones TRASS</dt><dd>${fmtNum(p.resoluciones_trass)}</dd></div>` +
                `<div><dt>Tasa de reversión</dt><dd>${fmtPct(p.tasa_reversion_pct, 1)}</dd></div>` +
                `<div><dt>Supervisiones GSF</dt><dd>${fmtNum(p.supervisiones_gsf)}</dd></div>`,
                'puente',
                { departamento: p.departamento || '' }
              );
            });
          }
        }).addTo(polyGroup);
        setSwatches([
          { color: '#b42318', label: 'Reversión ≥ 70%' },
          { color: '#ea580c', label: '50–69%' },
          { color: '#f59e0b', label: '35–49%' },
          { color: '#46A500', label: '< 35%' }
        ]);
        setStatus(`P4 Puente TRASS↔GSF: ${feats.length} departamentos.`);
      } else if (mode === 'p6_inversion') {
        const data = await Api.invMapa({ nivel, tipo_gasto: 'proyecto' });
        const feats = (data.features || []).filter((f) => f.geometry);
        const clsHelper = Api.computeP6DisplayClasses(feats.map((f) => f.properties || {}));
        L.geoJSON({ type: 'FeatureCollection', features: feats }, {
          style: (f) => {
            const dc = clsHelper.classify(f.properties || {});
            return {
              fillColor: dc.color,
              fillOpacity: 0.65,
              color: dc.stroke,
              weight: dc.dashed ? 2 : 0.7,
              dashArray: dc.dashed ? '4 3' : null
            };
          },
          onEachFeature: (f, layer) => {
            const p = f.properties || {};
            const dc = clsHelper.classify(p);
            const name = nivel === 'DEPARTMENT' ? p.departamento : (p.distrito || p.code);
            layer.bindTooltip(`<strong>${esc(name)}</strong><br>${esc(dc.label)}<br>Dev./hab.: ${p.devengado_per_capita != null ? `S/ ${Number(p.devengado_per_capita).toFixed(2)}` : '—'}`);
            layer.on('click', () => {
              showDetailPanel(
                `P6 · Inversión MEF vs Conflictividad (${nivel})`,
                name,
                `<div><dt>Clasificación</dt><dd>${esc(dc.label)}</dd></div>` +
                `<div><dt>PIM Saneamiento</dt><dd>${fmtMoneyCompact(p.pim)}</dd></div>` +
                `<div><dt>Devengado</dt><dd>${fmtMoneyCompact(p.devengado)} (${fmtPct(p.ejecucion_pct, 1)})</dd></div>` +
                `<div><dt>Devengado/hab. (CPV 2017)</dt><dd>${p.devengado_per_capita != null ? `S/ ${Number(p.devengado_per_capita).toFixed(2)}` : '—'}</dd></div>` +
                `<div><dt>Reclamos TRASS</dt><dd>${fmtNum(p.reclamos)}</dd></div>`,
                'inversion',
                { departamento: p.departamento || '' }
              );
            });
          }
        }).addTo(polyGroup);
        setSwatches([
          { color: '#b42318', label: 'Zona desatendida' },
          { color: '#f59e0b', label: 'Alta conf. · Inv. media', dashed: true },
          { color: '#ea580c', label: 'Inversión ineficaz' },
          { color: '#46A500', label: 'Atendida estable' },
          { color: '#64748b', label: 'Baja prioridad' }
        ]);
        setCensoNote(data.fuente_poblacion);
        setStatus(`P6 Inversión MEF: ${feats.length} polígonos (${nivel}).`);
      }
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      setStatus(`Error cargando capa: ${window.OlmoApi.apiErrorMessage(err)}`);
    }
  }

  async function refreshMicrozonas() {
    const map = ensureGroups();
    if (!map) return;
    pointsGroup.clearLayers();
    const chk = $('chk-trass-microzonas');
    if (!chk || !chk.checked) return;
    setStatus('Cargando 2,000 puntos de micro-zonas…');
    try {
      const data = await Api.focosMicrozonas({ limit: 2000 });
      const feats = (data.features || []).filter((f) => f.geometry && Array.isArray(f.geometry.coordinates));
      feats.forEach((f) => {
        const [lon, lat] = f.geometry.coordinates;
        const p = f.properties || {};
        const marker = L.circleMarker([lat, lon], {
          renderer: canvasRenderer || undefined,
          radius: 4,
          fillColor: '#b42318',
          fillOpacity: 0.78,
          color: '#FFFFFF',
          weight: 0.8
        });
        marker.bindTooltip(`<strong>Sum. ${esc(p.cod_sum || '—')}</strong><br>${esc(p.dir_sum || '')}<br>${esc(p.eps || '')}`);
        marker.on('click', () => {
          showDetailPanel(
            'Micro-zona Nivel 2 · Suministro',
            `Suministro ${p.cod_sum || '—'}`,
            `<div><dt>Dirección</dt><dd>${esc(p.dir_sum || '—')}</dd></div>` +
            `<div><dt>EPS</dt><dd>${esc(p.eps || '—')}</dd></div>` +
            `<div><dt>Materia</dt><dd>${esc(p.materia || '—')}</dd></div>` +
            `<div><dt>Último Exp.</dt><dd>${esc(p.num_exp || '—')}</dd></div>`,
            'reincidencia',
            {}
          );
        });
        marker.addTo(pointsGroup);
      });
      setStatus(`Micro-zonas N2: ${feats.length} suministros geocodificados.`);
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      setStatus(`Error cargando micro-zonas: ${window.OlmoApi.apiErrorMessage(err)}`);
    }
  }

  function activateLayer(mode, level, withMicrozonas) {
    const layerSel = $('trass-map-layer');
    const levelSel = $('trass-map-level');
    const chk = $('chk-trass-microzonas');
    if (layerSel) layerSel.value = mode || 'off';
    if (levelSel && level) levelSel.value = level;
    if (chk && withMicrozonas !== undefined) chk.checked = Boolean(withMicrozonas);
    refreshPolygons();
    refreshMicrozonas();
  }

  function initEvents() {
    if (eventsReady) return;
    eventsReady = true;
    const layerSel = $('trass-map-layer');
    const levelSel = $('trass-map-level');
    const chk = $('chk-trass-microzonas');
    if (layerSel) layerSel.addEventListener('change', refreshPolygons);
    if (levelSel) levelSel.addEventListener('change', refreshPolygons);
    if (chk) chk.addEventListener('change', refreshMicrozonas);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initEvents);
  } else {
    initEvents();
  }

  window.TrassMapLayer = {
    activateLayer,
    refreshPolygons,
    refreshMicrozonas
  };
})(window);
