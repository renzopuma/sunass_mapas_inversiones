/**
 * Tab 2 · Inversiones · adaptador del contrato territorial MEF / SSI.
 * Version: 20261114-02
 */
(function (window) {
  'use strict';

  if (!window.OlmoTabRegistry || !window.OlmoExecutiveContext) return;

  var registry = window.OlmoTabRegistry;
  var executive = window.OlmoExecutiveContext;
  var PAGE_SIZE = 15;
  var searchQuery = '';
  var lastGlobalSearch = '';
  var lastRequestKey = '';
  var currentPage = 1;
  var activeRenderSeq = 0;
  var filterEstado = '';
  var filterTipo = '';
  var filterFuncion = '';
  var sortBy = 'costo';
  var sortOrder = 'desc';
  var lastRenderedRows = [];

  function value(val) {
    return val === null || val === undefined || val === '' ? 'Sin dato' : String(val);
  }

  var finite = executive.isFiniteNum;
  var number = function (val) { return executive.fmtNumber(val); };
  var money = executive.fmtMoney;
  var pct = function (val) { return executive.fmtPct(val, 1); };

  function computeAvance(payload) {
    if (payload && finite(payload.avance_costo_pct)) return Number(payload.avance_costo_pct);
    var costo = payload && payload.costo_actualizado_total;
    var ejec = payload && payload.presupuesto_ejecutado_total;
    if (finite(costo) && Number(costo) > 0 && finite(ejec)) {
      return (Number(ejec) / Number(costo)) * 100;
    }
    return finite(payload && payload.avance_ponderado_pct) ? Number(payload.avance_ponderado_pct) : null;
  }

  function ubicacionMix(porUbi) {
    if (!porUbi || typeof porUbi !== 'object') return [];
    var items = [
      { key: 'ccpp', label: 'CCPP exacto', color: '#46A500' },
      { key: 'coordenada', label: 'Coordenada', color: '#066EC8' },
      { key: 'distrito', label: 'Distrito (aprox.)', color: '#C6CBCB' }
    ];
    return items.map(function (it) {
      return { label: it.label, count: Number(porUbi[it.key] || 0), color: it.color };
    }).filter(function (it) { return it.count > 0; });
  }

  function saneamientoSharePct(porFuncion, total) {
    if (!porFuncion || typeof porFuncion !== 'object') return null;
    var sum = 0;
    var san = 0;
    Object.keys(porFuncion).forEach(function (k) {
      var v = Number(porFuncion[k] || 0);
      if (!Number.isFinite(v) || v <= 0) return;
      sum += v;
      if (String(k).toUpperCase().indexOf('SANEAMIENTO') !== -1) san += v;
    });
    var denom = sum || Number(total || 0);
    return denom > 0 ? (san / denom) * 100 : null;
  }

  function metadata(payload, territory) {
    return '<dl class="investment-meta"><div><dt>Territorio</dt><dd>' + executive.escapeHtml(territory.label) + '</dd></div><div><dt>Periodo</dt><dd>' + executive.escapeHtml(value(payload && (payload.periodo || payload.period))) + '</dd></div><div><dt>Unidad</dt><dd>' + executive.escapeHtml(value(payload && (payload.unidad || payload.unit))) + '</dd></div><div><dt>Fuente</dt><dd>' + executive.escapeHtml(value(payload && (payload.fuente || payload.source) || 'MEF / SSI · contrato territorial')) + '</dd></div></dl>';
  }

  function state(kind, title, body, action) {
    var mark = kind === 'error' ? '!' : (kind === 'loading' ? '…' : 'i');
    return '<section class="investment-state investment-state-' + kind + '" role="' + (kind === 'error' ? 'alert' : 'status') + '"><span class="investment-state-mark" aria-hidden="true">' + mark + '</span><div><h2>' + title + '</h2><p>' + body + '</p>' + (action || '') + '</div></section>';
  }

  var LOCATION_LABELS = { coordenada: 'Coordenada de la ficha', ccpp: 'CCPP identificado', distrito: 'Distrito (aprox.)' };

  function locationLabel(key) {
    return LOCATION_LABELS[key] || value(key);
  }

  function coverageNote(payload) {
    if (!payload || !Number.isFinite(Number(payload.proyectos_con_costo)) || !Number.isFinite(Number(payload.total_proyectos))) return '';
    return '<p class="investment-note">Costo informado en ' + number(payload.proyectos_con_costo) + ' de ' + number(payload.total_proyectos) + ' proyectos; los totales suman solo los que lo informan. Un proyecto en varios nodos se cuenta en cada uno.</p>';
  }

  function sortTh(label, key, isNum) {
    return executive.sortHeaderHtml(label, key, isNum, sortBy, sortOrder, 'data-inv-sort');
  }

  function projectsTableHtml(slice) {
    return '<div class="exec-table-wrap investment-table-wrap"><table class="exec-data-table investment-table"><caption class="sr-only">Proyectos de inversión del ámbito seleccionado</caption><thead><tr>' +
      sortTh('CUI', 'cui', false) +
      sortTh('Proyecto', 'nombre', false) +
      '<th>Entidad ejecutora</th><th>Tipo / Estado</th><th>Ubicación</th>' +
      sortTh('Costo actualizado', 'costo', true) +
      sortTh('Ejecución acumulada', 'devengado', true) +
      sortTh('Avance', 'avance', true) +
      '<th>Ficha</th></tr></thead><tbody>' + slice.map(function (project) {
      var cui = executive.escapeHtml(value(project.codigo_inversion || project.cui || project.codigo_snip || project.codigo_unico || project.id));
      var nom = executive.escapeHtml(value(project.nombre || project.proyecto));
      var ent = executive.escapeHtml(value(project.entidad || project.unidad_ejecutora || 'Sector saneamiento'));
      var tipo = executive.escapeHtml(value(project.tipo || project.tipo_intervencion || project.funcion || 'Saneamiento'));
      var estado = project.estado ? ' · ' + executive.escapeHtml(project.estado) : '';
      var ubi = project.departamento ? executive.escapeHtml([project.departamento, project.distrito].filter(Boolean).join(' · ')) : executive.escapeHtml(locationLabel(project.ubicacion));
      var costo = project.costo_actualizado != null ? project.costo_actualizado : project.costo;
      var ejec = project.presupuesto_ejecutado != null ? project.presupuesto_ejecutado : project.devengado_acumulado;
      var av = finite(costo) && Number(costo) > 0 && finite(ejec)
        ? (Number(ejec) / Number(costo)) * 100
        : (project.avance_pct != null ? project.avance_pct : project.avance);
      return '<tr><th scope="row"><strong>' + cui + '</strong></th><td>' + nom + '</td><td>' + ent + '</td><td><span class="investment-type-pill">' + tipo + '</span><div class="exec-sub-id">' + executive.escapeHtml(project.funcion || '') + estado + '</div></td><td>' + ubi + '</td><td class="num" title="' + executive.escapeHtml(money(costo)) + '">' + executive.fmtMoneyCompact(costo) + '</td><td class="num" title="' + executive.escapeHtml(money(ejec)) + '">' + executive.fmtMoneyCompact(ejec) + '</td><td class="num">' + (finite(av) ? pct(av) : 'Sin dato') + '</td><td class="action-cell"><button type="button" class="button button-sm button-secondary btn-open-cui360" data-cui="' + cui + '" data-open-project-360="' + cui + '">Ver Ficha 360°</button></td></tr>';
    }).join('') + '</tbody></table></div>';
  }

  function deriveParentId(nodeId, parentMap) {
    if (parentMap && parentMap.has(nodeId)) return parentMap.get(nodeId) || '';
    var dotIdx = nodeId.lastIndexOf('.');
    return dotIdx > 0 ? nodeId.slice(0, dotIdx) : '';
  }

  var renderTab = async function (container, context) {
    var seq = ++activeRenderSeq;
    var territory = executive.investmentContext();
    function pageUrl(page, query) {
      var p = page != null ? page : currentPage;
      var q = query != null ? query : searchQuery;
      var base = executive.investmentUrl(territory, {
        limit: PAGE_SIZE,
        offset: (p - 1) * PAGE_SIZE,
        q: q.trim() || undefined,
        estado: filterEstado || undefined,
        tipo: filterTipo || undefined,
        funcion: filterFuncion || undefined,
        sort: sortBy || undefined,
        order: sortOrder || undefined
      });
      return base;
    }
    function getApply() { return window.applyState || (window.olmoEarthApp && window.olmoEarthApp.applyState); }

    var requestKey = executive.scopeKey(executive.stateSnapshot());
    if (requestKey !== lastRequestKey) {
      lastRequestKey = requestKey;
      currentPage = 1;
    }
    var globalSearch = window.appState && typeof window.appState.search === 'string' ? window.appState.search : '';
    if (globalSearch !== lastGlobalSearch) {
      lastGlobalSearch = globalSearch;
      searchQuery = globalSearch;
      currentPage = 1;
    }

    container.setAttribute('aria-busy', 'true');
    container.innerHTML = '<div class="exec-section-header"><div><p class="eyebrow">Datos territoriales</p><h2>Inversiones</h2><p>La información se muestra solo cuando el contrato territorial confirma su disponibilidad.</p></div></div>' + metadata({}, territory) + state('loading', 'Consultando inversiones', 'Validando periodo, unidad y fuente para el ámbito seleccionado.');

    try {
      var initialUrl = pageUrl(currentPage, searchQuery);
      var payload = await executive.apiFetch(initialUrl, { key: 'executive-investments', ttl: 120000 });
      if (seq !== activeRenderSeq) return;

      payload = payload || {};
      var allProjects = Array.isArray(payload.proyectos) ? payload.proyectos : [];
      var available = Boolean(payload.disponible);
      var status = available ? '<span class="investment-status-chip is-available">Disponible</span>' : '<span class="investment-status-chip">No disponible</span>';

      var activeNodeId = window.appState && (window.appState.t2NodeId || window.appState.selectedT2Node);
      var nodeBannerHtml = activeNodeId ? '<div class="node-filter-banner"><span>Filtrado por unidad territorial: <strong>' + executive.escapeHtml(activeNodeId) + '</strong></span><button type="button" class="button button-sm button-secondary btn-clear-node-filter" id="btn-clear-node-filter">Quitar filtro de nodo ×</button></div>' : '';

      var body = '<div class="exec-section-header"><div><p class="eyebrow">Datos territoriales</p><h2>Inversiones</h2><p>Contrato territorial MEF / SSI para el ámbito seleccionado.</p></div>' + status + '</div>' + metadata(payload, territory) + nodeBannerHtml;

      if (!available) {
        body += state('empty', 'Datos aún no disponibles', executive.escapeHtml(payload.mensaje || 'La fuente no confirmó datos para este ámbito. No se muestran ceros ni cifras estimadas.'));
        container.innerHTML = body;
        container.setAttribute('aria-busy', 'false');
        return;
      }

      var totalCount = payload.total_proyectos != null ? payload.total_proyectos : allProjects.length;
      var avanceVal = computeAvance(payload);
      var avanceBar = finite(avanceVal)
        ? '<div class="exec-progress-track exec-progress-track-sm" aria-hidden="true"><div class="exec-progress-fill ' + (Number(avanceVal) >= 70 ? 'is-high' : (Number(avanceVal) >= 35 ? 'is-mid' : 'is-low')) + '" style="width:' + Math.max(0, Math.min(100, Number(avanceVal))).toFixed(1) + '%"></div></div>'
        : '';
      var brechaVal = finite(payload.brecha_financiera)
        ? Number(payload.brecha_financiera)
        : (finite(payload.costo_actualizado_total) && finite(payload.presupuesto_ejecutado_total)
          ? Math.max(0, Number(payload.costo_actualizado_total) - Number(payload.presupuesto_ejecutado_total))
          : null);
      var sanPct = saneamientoSharePct(payload.por_funcion, totalCount);

      body += '<div class="investment-summary investment-summary-6">' +
        '<div><span>Proyectos</span><strong>' + number(totalCount) + '</strong>' + (finite(payload.multinodo_count) && Number(payload.multinodo_count) > 0 ? '<small>' + number(payload.multinodo_count) + ' multinodo</small>' : '') + '</div>' +
        '<div><span>Costo actualizado</span><strong>' + money(payload.costo_actualizado_total) + '</strong>' + (sanPct !== null ? '<small>' + pct(sanPct) + ' Saneamiento</small>' : '') + '</div>' +
        '<div><span>Ejecución acumulada</span><strong>' + money(payload.presupuesto_ejecutado_total) + '</strong><small>PIM anual: ' + money(payload.pim_total) + '</small></div>' +
        '<div><span>Avance sobre costo</span><strong>' + pct(avanceVal) + '</strong>' + avanceBar + '</div>' +
        '<div><span>Brecha por ejecutar</span><strong class="is-accent-danger">' + money(brechaVal) + '</strong></div>' +
        '<div><span>Concentración Top-5 CUI</span><strong>' + pct(payload.top5_costo_pct) + '</strong><small>Del costo total del ámbito</small></div>' +
        '</div>' + coverageNote(payload);

      var tipoMixHtml = executive.stackedBarHtml(executive.groupTipoMix(payload.por_tipo), 'Composición por tipo de inversión');
      var ubiMixHtml = executive.stackedBarHtml(ubicacionMix(payload.por_ubicacion), 'Calidad de georreferenciación');
      if (tipoMixHtml || ubiMixHtml) {
        body += '<div class="exec-inv-analytics-grid">' +
          (tipoMixHtml ? '<article class="exec-bento-card"><div class="exec-bento-head"><h3>Mix de Cartera (PI / IOARR / IRI)</h3></div>' + tipoMixHtml + '</article>' : '') +
          (ubiMixHtml ? '<article class="exec-bento-card"><div class="exec-bento-head"><h3>Calidad de Georreferenciación</h3></div>' + ubiMixHtml + '</article>' : '') +
          '</div>';
      }

      if (payload.por_estado && typeof payload.por_estado === 'object') {
        var estadoEntries = Object.keys(payload.por_estado).filter(function (k) {
          return Number(payload.por_estado[k]) > 0;
        }).sort(function (a, b) {
          return Number(payload.por_estado[b]) - Number(payload.por_estado[a]);
        });
        if (estadoEntries.length) {
          body += '<div class="exec-status-pills" aria-label="Distribución por estado">' +
            '<span class="exec-status-pills-label">Por estado:</span>' +
            estadoEntries.map(function (k) {
              return '<span class="exec-status-pill">' + executive.escapeHtml(k) + ': <strong>' + number(payload.por_estado[k]) + '</strong></span>';
            }).join('') +
            '</div>';
        }
      }

      var dept = String((window.appState && window.appState.department) || (territory.nivel === 'region' ? territory.id : '') || (payload.departamento || '')).trim().toUpperCase();

      var buildFilterSelect = function (id, labelText, obj, selectedVal) {
        if (!obj || typeof obj !== 'object') return '';
        var keys = Object.keys(obj).filter(function (k) { return Number(obj[k]) > 0; }).sort(function (a, b) { return Number(obj[b]) - Number(obj[a]); });
        if (keys.length < 2) return '';
        return '<label>' + labelText + ' <select id="' + id + '" class="investment-select">' +
          '<option value="">Todos</option>' +
          keys.map(function (k) {
            return '<option value="' + executive.escapeHtml(k) + '"' + (k === selectedVal ? ' selected' : '') + '>' + executive.escapeHtml(k) + ' (' + number(obj[k]) + ')</option>';
          }).join('') +
          '</select></label>';
      };
      var facetSelectors = '<div class="investment-node-selectors">' +
        buildFilterSelect('inv-filter-funcion', 'Función', payload.por_funcion, filterFuncion) +
        buildFilterSelect('inv-filter-tipo', 'Tipo', payload.por_tipo, filterTipo) +
        buildFilterSelect('inv-filter-estado', 'Estado', payload.por_estado, filterEstado) +
        '</div>';

      body += '<div class="investment-toolbar">' + facetSelectors + '<div class="investment-search-wrap"><input type="search" id="inv-search-input" class="investment-search-input" placeholder="Filtrar por CUI, proyecto o entidad…" value="' + executive.escapeHtml(searchQuery) + '"></div><div class="investment-pagination"><button type="button" id="inv-export-csv" class="button button-sm button-secondary">Exportar CSV</button><span id="inv-page-info">Cargando…</span><button type="button" id="inv-prev-page" class="button button-sm button-secondary">Anterior</button><button type="button" id="inv-next-page" class="button button-sm button-secondary">Siguiente</button></div></div>';
      body += '<div id="inv-table-container"></div>';
      container.innerHTML = body;
      container.setAttribute('aria-busy', 'false');

      var searchTimer = null;
      var tableSeq = 0;

      async function updateTable(preloadedPayload) {
        var myTableSeq = ++tableSeq;
        var currentPayload = preloadedPayload;
        if (!currentPayload) {
          var url = pageUrl(currentPage, searchQuery);
          try {
            currentPayload = await executive.apiFetch(url, { key: 'executive-investments-page', ttl: 120000 });
          } catch (e) {
            if (e && e.name === 'AbortError') return;
            if (seq !== activeRenderSeq || myTableSeq !== tableSeq) return;
            var errHost = container.querySelector('#inv-table-container');
            if (errHost) errHost.innerHTML = state('error', 'No se pudo consultar inversiones', executive.escapeHtml(e.message || 'La fuente no respondió.'));
            var errInfo = container.querySelector('#inv-page-info');
            if (errInfo) errInfo.textContent = 'Error de consulta';
            return;
          }
        }
        if (seq !== activeRenderSeq || myTableSeq !== tableSeq) return;

        currentPayload = currentPayload || {};
        var pageSlice = Array.isArray(currentPayload.proyectos) ? currentPayload.proyectos : [];
        lastRenderedRows = pageSlice;
        var totalItems = Number.isFinite(Number(currentPayload.total_filtrado))
          ? Number(currentPayload.total_filtrado)
          : (Number.isFinite(Number(currentPayload.total_proyectos)) ? Number(currentPayload.total_proyectos) : pageSlice.length);
        var totalPages = Math.max(1, Math.ceil(totalItems / PAGE_SIZE));
        if (currentPage > totalPages) currentPage = totalPages;
        var startIdx = (currentPage - 1) * PAGE_SIZE;
        var endIdx = startIdx + pageSlice.length;

        var tableHost = container.querySelector('#inv-table-container');
        if (tableHost) {
          if (!pageSlice.length) {
            var emptyAction = searchQuery.trim()
              ? '<button type="button" class="button button-sm button-secondary" id="inv-clear-search">Limpiar búsqueda</button>'
              : '';
            tableHost.innerHTML = state(
              'empty',
              'Sin proyectos para mostrar',
              searchQuery.trim()
                ? 'No se encontraron proyectos que coincidan con "' + executive.escapeHtml(searchQuery.trim()) + '".'
                : 'No hay proyectos registrados en este ámbito territorial.',
              emptyAction
            );
            var clearSearchBtn = tableHost.querySelector('#inv-clear-search');
            if (clearSearchBtn) {
              clearSearchBtn.addEventListener('click', function () {
                searchQuery = '';
                if (window.appState) window.appState.search = '';
                currentPage = 1;
                var si = container.querySelector('#inv-search-input');
                if (si) si.value = '';
                updateTable(null).catch(function () {});
              });
            }
          } else {
            tableHost.innerHTML = projectsTableHtml(pageSlice);
            tableHost.querySelectorAll('.btn-open-cui360').forEach(function (btn) {
              btn.addEventListener('click', function () {
                var cui = btn.dataset.cui;
                if (cui && typeof window.openProject360 === 'function') window.openProject360(cui);
              });
            });
            tableHost.querySelectorAll('[data-inv-sort]').forEach(function (btn) {
              btn.addEventListener('click', function () {
                var nextSort = btn.dataset.invSort;
                if (sortBy === nextSort) sortOrder = sortOrder === 'asc' ? 'desc' : 'asc';
                else { sortBy = nextSort; sortOrder = (nextSort === 'nombre' || nextSort === 'cui') ? 'asc' : 'desc'; }
                currentPage = 1;
                updateTable(null).catch(function () {});
              });
            });
          }
        }
        var info = container.querySelector('#inv-page-info');
        if (info) {
          info.textContent = totalItems === 0
            ? '0 proyectos'
            : 'Mostrando ' + number(startIdx + 1) + '–' + number(endIdx) + ' de ' + number(totalItems) + ' proyectos';
        }
        var pb = container.querySelector('#inv-prev-page');
        if (pb) pb.disabled = currentPage <= 1;
        var nb = container.querySelector('#inv-next-page');
        if (nb) nb.disabled = currentPage >= totalPages;
      }

      await updateTable(payload).catch(function (err) {
        var th = container.querySelector('#inv-table-container');
        if (th) th.innerHTML = state('error', 'No se pudo renderizar la tabla', executive.escapeHtml((err && err.message) || 'Error inesperado.'));
      });

      var searchInput = container.querySelector('#inv-search-input');
      if (searchInput) {
        searchInput.addEventListener('input', function () {
          searchQuery = searchInput.value;
          if (window.appState) window.appState.search = searchQuery.trim();
          currentPage = 1;
          clearTimeout(searchTimer);
          searchTimer = setTimeout(function () { updateTable(null).catch(function () {}); }, 200);
        });
      }

      var prevBtn = container.querySelector('#inv-prev-page');
      if (prevBtn) prevBtn.addEventListener('click', function () {
        if (currentPage > 1) { currentPage--; updateTable(null).catch(function () {}); }
      });
      var nextBtn = container.querySelector('#inv-next-page');
      if (nextBtn) nextBtn.addEventListener('click', function () {
        currentPage++; updateTable(null).catch(function () {});
      });

      var bindFacet = function (selId, setter) {
        var el = container.querySelector('#' + selId);
        if (el) el.addEventListener('change', function () {
          setter(el.value || '');
          currentPage = 1;
          updateTable(null).catch(function () {});
        });
      };
      bindFacet('inv-filter-funcion', function (v) { filterFuncion = v; });
      bindFacet('inv-filter-tipo', function (v) { filterTipo = v; });
      bindFacet('inv-filter-estado', function (v) { filterEstado = v; });

      var csvBtn = container.querySelector('#inv-export-csv');
      if (csvBtn) {
        csvBtn.addEventListener('click', function () {
          var headers = ['CUI', 'Proyecto', 'Entidad', 'Tipo', 'Estado', 'Funcion', 'Ubicacion', 'N_Nodos', 'Costo_Actualizado', 'Devengado', 'PIM'];
          var rows = (lastRenderedRows || []).map(function (p) {
            return [p.cui, p.nombre, p.entidad, p.tipo, p.estado, p.funcion, p.ubicacion, p.n_nodos, p.costo_actualizado, p.presupuesto_ejecutado, p.pim];
          });
          if (window.OlmoExport && typeof window.OlmoExport.downloadCsv === 'function') {
            window.OlmoExport.downloadCsv('inversiones_' + String(territory.id || 'ambito').toLowerCase() + '.csv', headers, rows);
          }
        });
      }

      var clearBtn = container.querySelector('#btn-clear-node-filter');
      if (clearBtn) {
        clearBtn.addEventListener('click', function () {
          var applyFn = getApply();
          if (typeof applyFn === 'function') {
            currentPage = 1;
            applyFn(Object.assign({}, window.appState || {}, {
              t2NodeId: '', selectedT2Node: '', t2Parent: '', t2ParentView: '', view: dept ? 'region' : 'macros',
              executive: true, executiveTab: 'inversiones'
            }));
          }
        });
      }
    } catch (error) {
      if (error && error.name === 'AbortError') return;
      if (seq !== activeRenderSeq) return;
      container.innerHTML = '<div class="exec-section-header"><div><p class="eyebrow">Datos territoriales</p><h2>Inversiones</h2><p>Contrato territorial MEF / SSI para el ámbito seleccionado.</p></div><span class="investment-status-chip is-error">Error</span></div>' + metadata({}, territory) + state('error', 'No se pudo consultar inversiones', executive.escapeHtml(error.message || 'La fuente no respondió.')) + '<button class="button button-secondary investment-retry" type="button" data-investment-retry>Reintentar</button>';
      container.setAttribute('aria-busy', 'false');
      var retry = container.querySelector('[data-investment-retry]');
      if (retry) retry.addEventListener('click', function () { renderTab(container, context); });
    }
  };

  registry.registerTab('inversiones', {
    id: 'inversiones',
    title: '2. Inversiones',
    enabled: true,
    render: renderTab
  });
})(window);
