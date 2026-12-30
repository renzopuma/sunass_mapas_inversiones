/**
 * TRASS App Controller · Orquestador del modo "Reclamos y GSF" (#trass-view)
 * Coordina catálogos, filtros compartidos, sub-pestañas (P1-P6), modal 360° y tooltips.
 * Version: 20261230-01
 */
(function (window) {
  'use strict';

  const Api = window.TrassApi;
  const esc = (window.TrassCharts && window.TrassCharts.esc) || ((v) => String(v == null ? '' : v));

  const state = {
    catalogLoaded: false,
    eventsBound: false,
    activeTab: 'focos',
    filters: {
      desde: '2024-01-01',
      hasta: '2026-12-31',
      eps_id: '',
      departamento: '',
      consolidar_sedapal: true
    }
  };

  let tooltipEl = null;

  function $(id) {
    return document.getElementById(id);
  }

  function ensureTooltip() {
    if (tooltipEl) return tooltipEl;
    tooltipEl = document.createElement('div');
    tooltipEl.className = 'trass-tooltip';
    tooltipEl.setAttribute('role', 'tooltip');
    tooltipEl.hidden = true;
    document.body.appendChild(tooltipEl);

    function show(target, x, y) {
      const txt = target && target.getAttribute && target.getAttribute('data-tooltip');
      if (!txt) return;
      tooltipEl.textContent = txt;
      tooltipEl.hidden = false;
      const rect = tooltipEl.getBoundingClientRect();
      const left = Math.min(window.innerWidth - rect.width - 12, Math.max(8, x + 12));
      const top = Math.min(window.innerHeight - rect.height - 12, Math.max(8, y + 12));
      tooltipEl.style.left = `${left}px`;
      tooltipEl.style.top = `${top}px`;
    }

    function hide() {
      tooltipEl.hidden = true;
    }

    document.addEventListener('pointerover', (e) => {
      const t = e.target && e.target.closest ? e.target.closest('[data-tooltip]') : null;
      if (t) show(t, e.clientX, e.clientY);
    });
    document.addEventListener('pointermove', (e) => {
      if (tooltipEl.hidden) return;
      const t = e.target && e.target.closest ? e.target.closest('[data-tooltip]') : null;
      if (t) show(t, e.clientX, e.clientY);
      else hide();
    });
    document.addEventListener('pointerout', (e) => {
      if (e.target && e.target.closest && e.target.closest('[data-tooltip]')) hide();
    });
    document.addEventListener('focusin', (e) => {
      const t = e.target && e.target.closest ? e.target.closest('[data-tooltip]') : null;
      if (!t) return;
      const r = t.getBoundingClientRect();
      show(t, r.left + r.width / 2, r.top);
    });
    document.addEventListener('focusout', hide);
    return tooltipEl;
  }

  function openModal360(badge, title, subtitle, html) {
    const dlg = $('entity-360-dialog');
    if (!dlg) return;
    const badgeEl = $('entity-360-badge');
    const titleEl = $('entity-360-title');
    const subEl = $('entity-360-sub');
    const bodyEl = $('entity-360-body');
    if (badgeEl) badgeEl.textContent = badge || 'FICHA 360°';
    if (titleEl) titleEl.textContent = title || 'Detalle';
    if (subEl) subEl.textContent = subtitle || '';
    if (bodyEl) bodyEl.innerHTML = html || '';
    if (typeof dlg.showModal === 'function') {
      if (!dlg.open) dlg.showModal();
    } else {
      dlg.hidden = false;
    }
  }

  function updateScopeLabel() {
    const el = $('trass-scope-label');
    if (!el) return;
    const parts = [];
    if (state.filters.departamento) parts.push(state.filters.departamento);
    if (state.filters.eps_id) {
      const sel = $('trass-eps');
      const opt = sel && sel.selectedOptions && sel.selectedOptions[0];
      if (opt && opt.value) parts.push(opt.textContent);
    }
    el.textContent = parts.length ? parts.join(' · ') : 'Ámbito Nacional';
  }

  async function loadCatalogos() {
    try {
      const cat = await Api.getCatalogos(state.filters.consolidar_sedapal);
      const epsSel = $('trass-eps');
      const deptSel = $('trass-dept');
      if (epsSel) {
        const cur = state.filters.eps_id;
        epsSel.innerHTML =
          '<option value="">Todas las EPS</option>' +
          (cat.eps || [])
            .map((e) => `<option value="${esc(e.ide_prc)}">${esc(e.nombre)}</option>`)
            .join('');
        epsSel.value = cur;
      }
      if (deptSel) {
        const cur = state.filters.departamento;
        const depts = Array.from(
          new Set((cat.ubigeos || []).map((u) => String(u.departamento || '').trim()).filter(Boolean))
        ).sort();
        deptSel.innerHTML =
          '<option value="">Todos los departamentos</option>' +
          depts.map((d) => `<option value="${esc(d)}">${esc(d)}</option>`).join('');
        deptSel.value = cur;
      }
      state.catalogLoaded = true;
    } catch (err) {
      console.warn('No se pudo cargar catálogos TRASS:', err);
    }
  }

  function syncFilterInputs() {
    const d = $('trass-desde');
    const h = $('trass-hasta');
    const e = $('trass-eps');
    const dep = $('trass-dept');
    const c = $('trass-consolidar-sedapal');
    if (d) d.value = state.filters.desde;
    if (h) h.value = state.filters.hasta;
    if (e) e.value = state.filters.eps_id;
    if (dep) dep.value = state.filters.departamento;
    if (c) c.checked = Boolean(state.filters.consolidar_sedapal);
    updateScopeLabel();
  }

  function syncTabButtons(tabId) {
    document.querySelectorAll('.trass-tab').forEach((btn) => {
      const active = btn.dataset.trassTab === tabId;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
    });
  }

  function bindEvents() {
    if (state.eventsBound) return;
    state.eventsBound = true;
    ensureTooltip();

    document.querySelectorAll('.trass-tab').forEach((btn) => {
      btn.addEventListener('click', () => {
        const tabId = btn.dataset.trassTab;
        if (!tabId) return;
        if (window.olmoEarthApp && window.olmoEarthApp.applyState) {
          window.olmoEarthApp.applyState({
            ...window.appState,
            executive: false,
            trassMode: true,
            trassTab: tabId
          });
        } else {
          render(tabId);
        }
      });
    });

    const onFilterChange = () => {
      const d = $('trass-desde');
      const h = $('trass-hasta');
      const e = $('trass-eps');
      const dep = $('trass-dept');
      const c = $('trass-consolidar-sedapal');
      state.filters.desde = (d && d.value) || '2024-01-01';
      state.filters.hasta = (h && h.value) || '2026-12-31';
      state.filters.eps_id = (e && e.value) || '';
      state.filters.departamento = (dep && dep.value) || '';
      const prevCons = state.filters.consolidar_sedapal;
      state.filters.consolidar_sedapal = c ? Boolean(c.checked) : true;
      updateScopeLabel();
      if (prevCons !== state.filters.consolidar_sedapal) {
        loadCatalogos();
      }
      render(state.activeTab);
    };

    ['trass-desde', 'trass-hasta', 'trass-eps', 'trass-dept', 'trass-consolidar-sedapal'].forEach((id) => {
      const el = $(id);
      if (el) el.addEventListener('change', onFilterChange);
    });

    const resetBtn = $('trass-btn-reset');
    if (resetBtn) {
      resetBtn.addEventListener('click', () => {
        state.filters = {
          desde: '2024-01-01',
          hasta: '2026-12-31',
          eps_id: '',
          departamento: '',
          consolidar_sedapal: true
        };
        syncFilterInputs();
        render(state.activeTab);
      });
    }
  }

  function setFilters(partial) {
    Object.assign(state.filters, partial || {});
    syncFilterInputs();
  }

  async function render(tabId) {
    bindEvents();
    const host = $('trass-panel-host');
    if (!host) return;
    const validTab = (window.TrassTabs && window.TrassTabs[tabId]) ? tabId : 'focos';
    state.activeTab = validTab;
    syncTabButtons(validTab);

    if (!state.catalogLoaded) {
      await loadCatalogos();
    }
    syncFilterInputs();

    const ctx = {
      filters: state.filters,
      openModal360,
      setFilters,
      render: () => render(state.activeTab)
    };
    const mod = window.TrassTabs && window.TrassTabs[validTab];
    if (mod && typeof mod.render === 'function') {
      await mod.render(host, ctx);
    } else {
      host.innerHTML = `<div class="trass-state">Sub-pestaña no disponible: ${esc(validTab)}</div>`;
    }
  }

  window.TrassApp = {
    render,
    setFilters,
    openModal360,
    getFilters: () => ({ ...state.filters })
  };
})(window);
