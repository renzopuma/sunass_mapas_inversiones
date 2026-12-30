/**
 * App Router · Bidirectional URL Synchronization (?view=&macro=&dept=&n1=&n1_5=&tab=)
 * Version: 20261105-02
 */
(function (window) {
  'use strict';

  const VALID_VIEWS = window.APP_VIEWS || Object.freeze(['macros', 'region', 't2-n1', 't2-n1_5', 't2-n2']);
  const VALID_TABS = window.APP_EXECUTIVE_TABS || Object.freeze(['panorama', 'inversiones', 'lluvias', 'interrupciones']);
  const VALID_TRASS_TABS = window.APP_TRASS_TABS || Object.freeze(['focos', 'reincidencia', 'scorecard', 'puente', 'gsf', 'inversion']);
  const LEGACY_VIEW_MIGRATIONS = Object.freeze({ macro: 'macros', eje: 't2-n1', 'voronoi-pc': 't2-n1_5', 't2-n2': 't2-n1_5' });

  function read() {
    const params = new URLSearchParams(window.location.search);
    const viewParam = params.get('view');
    let view;

    if (viewParam && VALID_VIEWS.includes(viewParam)) {
      view = viewParam;
    } else if (viewParam && LEGACY_VIEW_MIGRATIONS[viewParam]) {
      view = LEGACY_VIEW_MIGRATIONS[viewParam];
    } else if (params.get('eje')) {
      view = 't2-n1';
    } else if (params.get('dept')) {
      view = 'region';
    } else {
      view = 'macros';
    }

    const executiveTab = VALID_TABS.includes(params.get('tab')) ? params.get('tab') : 'panorama';
    const trassMode = params.get('mode') === 'trass';
    const trassTab = VALID_TRASS_TABS.includes(params.get('trassTab')) ? params.get('trassTab') : 'focos';
    const node = (params.get('node') || params.get('t2NodeId') || '').trim();
    let t2Parent = (params.get('n1_5') || params.get('n1') || '').trim();
    let t2ParentView = params.get('n1_5')
      ? 't2-n1_5'
      : ((params.get('n1') && (view === 't2-n1' || view === 't2-n1_5' || view === 't2-n2')) ? 't2-n1' : '');

    if (!t2Parent && view === 't2-n1_5' && /^.+_\d+\.[^.]+$/.test(node)) {
      t2Parent = node.split('.')[0];
      t2ParentView = 't2-n1';
    }

    const macro = (params.get('macro') || '').trim().toUpperCase();
    const rawDept = (params.get('dept') || '').trim();
    const department = (window.OlmoCore && typeof window.OlmoCore.canonicalDepartment === 'function')
      ? window.OlmoCore.canonicalDepartment(rawDept, macro)
      : rawDept;

    return {
      view,
      macro,
      department,
      t2Parent,
      t2ParentView,
      t2NodeId: node,
      selectedT2Node: node,
      executive: !trassMode && params.get('executive') === '1',
      executiveTab,
      trassMode,
      trassTab,
      search: (params.get('q') || '').trim()
    };
  }

  function write(state, replace) {
    const params = new URLSearchParams();
    if (state.macro) params.set('macro', state.macro);
    if (state.department) params.set('dept', state.department);
    if (state.t2Parent && (state.view === 't2-n1' || state.view === 't2-n1_5')) {
      params.set('n1', String(state.t2Parent));
    }
    if (state.t2Parent && state.view === 't2-n2') {
      params.set(state.t2ParentView === 't2-n1_5' ? 'n1_5' : 'n1', String(state.t2Parent));
    }
    const activeNode = String(state.t2NodeId || state.selectedT2Node || '').trim();
    if (activeNode && (state.view === 't2-n1' || state.view === 't2-n1_5' || state.view === 't2-n2')) {
      params.set('node', activeNode);
    }
    if (state.view && state.view !== 'macros') params.set('view', state.view);
    if (state.trassMode) {
      params.set('mode', 'trass');
      if (state.trassTab && state.trassTab !== 'focos') params.set('trassTab', state.trassTab);
    } else if (state.executive) {
      params.set('executive', '1');
      if (state.executiveTab && state.executiveTab !== 'panorama') params.set('tab', state.executiveTab);
    }
    if (state.search) params.set('q', state.search);

    const query = params.toString();
    const url = window.location.pathname + (query ? `?${query}` : '') + window.location.hash;
    const current = window.location.pathname + window.location.search + window.location.hash;
    if (url === current) return;
    const method = replace ? 'replaceState' : 'pushState';
    window.history[method](state, '', url);
  }

  const router = {
    read,
    write,
    onNavigate(callback) {
      window.addEventListener('popstate', () => callback(read()));
    }
  };

  window.appRouter = router;
  window.OlmoRouter = router;
})(window);
