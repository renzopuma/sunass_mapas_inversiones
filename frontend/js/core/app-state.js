/**
 * Core Application State & Territorial Domain Constants (Decisiones D1 y D5)
 * Version: 20261105-02
 */
(function (window) {
  'use strict';

  const API_VERSION = '20261102-06';

  const PERU_BOUNDS = (typeof L !== 'undefined' && L.latLngBounds)
    ? L.latLngBounds([[-28.0, -98.0], [10.0, -55.0]])
    : [[-28.0, -98.0], [10.0, -55.0]];

  const VIEW_LABELS = {
    macros: '1. Macros Territoriales',
    region: '2. Regiones',
    't2-n1': 'N1',
    't2-n1_5': 'N1.5',
    't2-n2': 'N2'
  };

  // D1: Lima Región Norte pertenece a NORTE. Lima Región Sur pertenece a SUR. Sin macro compartida.
  const MACRO_REGIONS = {
    NORTE: ['ANCASH', 'CAJAMARCA', 'LA LIBERTAD', 'LAMBAYEQUE', 'LIMA REGION NORTE', 'PIURA', 'TUMBES'],
    CENTRO: ['APURIMAC', 'AYACUCHO', 'HUANCAVELICA', 'HUANUCO', 'JUNIN', 'PASCO'],
    SUR: ['AREQUIPA', 'CUSCO', 'ICA', 'LIMA REGION SUR', 'MOQUEGUA', 'PUNO', 'TACNA'],
    ORIENTE: ['AMAZONAS', 'LORETO', 'MADRE DE DIOS', 'SAN MARTIN', 'UCAYALI'],
    LIMA: ['LIMA METROPOLITANA', 'CALLAO', 'LIMA METROPOLITANA - CALLAO']
  };

  const MACRO_LABELS = {
    NORTE: 'Macro Norte',
    CENTRO: 'Macro Centro',
    SUR: 'Macro Sur',
    ORIENTE: 'Macro Oriente',
    LIMA: 'Ámbito Lima – Callao (SEDAPAL)'
  };

  const MACRO_COLORS = {
    NORTE: '#066EC8',
    CENTRO: '#05509B',
    ORIENTE: '#46A500',
    SUR: '#73CD1E',
    LIMA: '#23D2FA'
  };

  const DEPARTMENT_LABELS = {
    'LIMA METROPOLITANA - CALLAO': 'Lima Metropolitana y Callao',
    'LIMA REGION NORTE': 'Lima Región Norte',
    'LIMA REGION SUR': 'Lima Región Sur'
  };

  const ENUM_FORMATTERS = {
    categoria_semilla: (val) => {
      const v = String(val || '').toUpperCase();
      if (v === 'PEQUENA_CIUDAD' || v.includes('CIUDAD')) return 'Pequeña Ciudad (≥ 2k hab.)';
      if (v === 'AUXILIAR' || v.includes('AUX')) return 'Semilla Auxiliar (< 2k hab.)';
      return val || '—';
    },
    criterio_sedapal: (val) => {
      const v = String(val || '').toUpperCase();
      if (v.includes('NO')) return 'Ámbito fuera de SEDAPAL (EPS / Prestador Regional)';
      if (v.includes('SEDAPAL')) return 'Ámbito de cobertura SEDAPAL';
      return val || '—';
    }
  };

  const REGION_PALETTE = ['#005ea8', '#0f766e', '#b45309', '#6d28d9', '#be123c', '#15803d', '#0284c7', '#4338ca'];

  const RAINFALL_MISSING_COLOR = '#C6CBCB';

  const RAINFALL_CLASSES = Object.freeze({
    lluvia_extrema: Object.freeze({
      label: 'Lluvia extrema',
      mapColor: '#05509B',
      severity: 3,
      execCls: 'sev-extreme-rain',
      weight: 4
    }),
    lluvia_intensa: Object.freeze({
      label: 'Lluvia intensa',
      mapColor: '#066EC8',
      severity: 2,
      execCls: 'sev-intense-rain',
      weight: 3
    }),
    humedo: Object.freeze({
      label: 'Más húmedo de lo normal',
      execLabel: 'Húmedo',
      mapColor: '#23D2FA',
      severity: 0,
      execCls: 'sev-humid',
      weight: 1
    }),
    normal: Object.freeze({
      label: 'Normal',
      mapColor: '#EBF0F0',
      severity: 0,
      execCls: 'sev-normal',
      weight: 0
    }),
    estacion_seca: Object.freeze({
      label: 'Periodo seco esperado',
      mapColor: '#f1ece1',
      severity: 0,
      execCls: 'sev-normal',
      weight: 0
    }),
    sequia_moderada: Object.freeze({
      label: 'Sequía moderada',
      mapColor: '#fcd34d',
      severity: 1,
      execCls: 'sev-moderate-drought',
      weight: 2
    }),
    sequia_severa: Object.freeze({
      label: 'Sequía severa',
      mapColor: '#f97316',
      severity: 2,
      execCls: 'sev-severe-drought',
      weight: 3
    }),
    sequia_extrema: Object.freeze({
      label: 'Sequía extrema',
      mapColor: '#b91c1c',
      severity: 3,
      execCls: 'sev-extreme-drought',
      weight: 4
    }),
    no_calculable: Object.freeze({
      label: 'No calculable (sin histórico)',
      mapColor: RAINFALL_MISSING_COLOR,
      severity: 0,
      execCls: 'sev-normal',
      weight: 0
    }),
    sin_dato: Object.freeze({
      label: 'Sin dato',
      mapColor: RAINFALL_MISSING_COLOR,
      severity: 0,
      execCls: 'sev-normal',
      weight: 0
    })
  });

  const fmt = new Intl.NumberFormat('es-PE');

  function hasFiniteNum(v) {
    return v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v));
  }

  function fmtNumber(val, maxFrac = 0) {
    if (!hasFiniteNum(val)) return 'Sin dato';
    return new Intl.NumberFormat('es-PE', { maximumFractionDigits: maxFrac }).format(Number(val));
  }

  function fmtDec(val, digits = 1) {
    return fmtNumber(val, digits);
  }

  function fmtMoney(val) {
    if (!hasFiniteNum(val)) return 'Sin dato';
    return `S/ ${new Intl.NumberFormat('es-PE', { maximumFractionDigits: 0 }).format(Number(val))}`;
  }

  function fmtMoneyCompact(val) {
    if (!hasFiniteNum(val)) return 'Sin dato';
    const n = Number(val);
    if (Math.abs(n) >= 1e9) return `S/ ${new Intl.NumberFormat('es-PE', { maximumFractionDigits: 2 }).format(n / 1e9)} MM`;
    if (Math.abs(n) >= 1e6) return `S/ ${new Intl.NumberFormat('es-PE', { maximumFractionDigits: 1 }).format(n / 1e6)} M`;
    if (Math.abs(n) >= 1e3) return `S/ ${new Intl.NumberFormat('es-PE', { maximumFractionDigits: 1 }).format(n / 1e3)} k`;
    return fmtMoney(n);
  }

  function fmtPct(val, decimals = 1) {
    if (!hasFiniteNum(val)) return 'Sin dato';
    return `${new Intl.NumberFormat('es-PE', { maximumFractionDigits: decimals }).format(Number(val))}%`;
  }

  function escapeHtml(val) {
    return String(val === null || val === undefined ? '' : val)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function canonicalDepartment(value, macroHint) {
    if (!value) return '';
    let val = String(value).trim().toUpperCase();
    val = val.normalize('NFD').replace(/[\u0300-\u036f]/g, '');
    if (val.includes('CALLAO') && (val.includes('LIMA') || val.includes('METROPOLITANA'))) {
      return 'LIMA METROPOLITANA - CALLAO';
    }
    if (val === 'CALLAO' || val === 'LIMA METROPOLITANA' || val === 'LIMA PROVINCIA') {
      return 'LIMA METROPOLITANA - CALLAO';
    }
    if (val.includes('LIMA REGION NORTE') || val.includes('LIMA NORTE')) {
      return 'LIMA REGION NORTE';
    }
    if (val.includes('LIMA REGION SUR') || val.includes('LIMA SUR')) {
      return 'LIMA REGION SUR';
    }
    if (val === 'LIMA' || val === 'LIMA DPTO' || val === 'LIMA DEPARTAMENTO' || val === 'LIMA REGION') {
      const macro = String(macroHint || '').trim().toUpperCase();
      if (macro === 'NORTE') {
        return 'LIMA REGION NORTE';
      }
      if (macro === 'SUR') {
        return 'LIMA REGION SUR';
      }
      return 'LIMA METROPOLITANA - CALLAO';
    }
    return val;
  }

  const VALID_MACRO_SET = new Set(['NORTE', 'CENTRO', 'SUR', 'ORIENTE', 'LIMA']);

  function canonicalMacro(value) {
    if (!value) return '';
    const norm = String(value).trim().toUpperCase();
    if (norm.includes('SEDAPAL')) return 'LIMA';
    return VALID_MACRO_SET.has(norm) ? norm : '';
  }

  function macroForDepartment(dept) {
    const canonical = canonicalDepartment(dept);
    if (canonical === 'LIMA REGION NORTE') return 'NORTE';
    if (canonical === 'LIMA REGION SUR') return 'SUR';
    if (canonical === 'LIMA METROPOLITANA - CALLAO') return 'LIMA';
    for (const [macro, depts] of Object.entries(MACRO_REGIONS)) {
      if (depts.includes(canonical)) return macro;
    }
    return 'NORTE';
  }

  function departmentLabel(value) {
    return DEPARTMENT_LABELS[value] || value;
  }

  function normalizeText(str) {
    return String(str || '')
      .normalize('NFD')
      .replace(/[\u0300-\u036f]/g, '')
      .replace(/_/g, ' ')
      .replace(/\s+/g, ' ')
      .trim()
      .toLowerCase();
  }

  function paletteColorFor(key, palette) {
    const pal = Array.isArray(palette) && palette.length ? palette : REGION_PALETTE;
    const str = String(key || '');
    if (!str || !pal.length) return pal[0] || '#066EC8';
    let hash = 0;
    for (let i = 0; i < str.length; i += 1) {
      hash = (hash * 31 + str.charCodeAt(i)) & 0xffffffff;
    }
    return pal[Math.abs(hash) % pal.length];
  }

  // Separa "LA_LIBERTAD_1.2" -> { dept: "LA LIBERTAD", ordinal: "1.2" } y
  // "CUSCO_1.1.G1" -> ordinal "1.1.G1": el ordinal empieza en el primer segmento con dígito.
  function splitNodeId(idNodo) {
    const parts = String(idNodo || '').split('_');
    const idx = parts.findIndex((p, i) => i > 0 && /^\d/.test(p));
    if (idx === -1) {
      const ordinal = parts.length > 1 ? parts.pop() : '';
      return { dept: parts.join(' '), ordinal };
    }
    return { dept: parts.slice(0, idx).join(' '), ordinal: parts.slice(idx).join('_') };
  }

  const NODE_KIND_LABELS = { N2: 'Unidad', 'N1.5': 'Subzona', N1: 'Zona' };

  function formatNodeDisplay(idNodo, level, regionLabel) {
    if (!idNodo) return 'Unidad territorial';
    const { dept: deptRaw, ordinal } = splitNodeId(idNodo);
    const deptName = regionLabel || departmentLabel(canonicalDepartment(deptRaw) || deptRaw);
    const kind = NODE_KIND_LABELS[level] || (String(ordinal).includes('.') ? 'Subzona' : 'Zona');
    return ordinal ? `${deptName} · ${kind} ${ordinal}` : String(deptName);
  }

  function resolveScope(appState) {
    const s = appState || window.appState || {};
    const view = String(s.view || 'macros');
    const macro = String(s.macro || '').trim().toUpperCase();
    const department = String(s.department || '').trim();
    const t2Parent = String(s.t2Parent || '').trim();
    const t2ParentView = String(s.t2ParentView || '').trim();
    const t2NodeId = String(s.t2NodeId || s.selectedT2Node || '').trim();

    if (view === 't2-n2' && t2NodeId) {
      return { nivel: 'n2', t2View: 't2-n2', id: t2NodeId, macro, department, t2Parent, t2ParentView, t2NodeId };
    }
    if (view === 't2-n1_5' && t2NodeId) {
      return { nivel: 'n1_5', t2View: 't2-n1_5', id: t2NodeId, macro, department, t2Parent, t2ParentView, t2NodeId };
    }
    if (view === 't2-n2' && t2ParentView === 't2-n1_5' && t2Parent) {
      return { nivel: 'n1_5', t2View: 't2-n1_5', id: t2Parent, macro, department, t2Parent, t2ParentView, t2NodeId };
    }
    if (view === 't2-n1' && t2NodeId) {
      return { nivel: 'n1', t2View: 't2-n1', id: t2NodeId, macro, department, t2Parent, t2ParentView, t2NodeId };
    }
    if ((view === 't2-n1_5' || view === 't2-n2') && (t2ParentView === 't2-n1' || !t2ParentView) && t2Parent) {
      return { nivel: 'n1', t2View: 't2-n1', id: t2Parent, macro, department, t2Parent, t2ParentView, t2NodeId };
    }
    if (department) {
      return { nivel: 'region', t2View: 'region', id: department, macro, department, t2Parent, t2ParentView, t2NodeId };
    }
    if (macro) {
      return { nivel: 'macro', t2View: 'macros', id: macro, macro, department, t2Parent, t2ParentView, t2NodeId };
    }
    return { nivel: 'nacional', t2View: 'nacional', id: 'PERU', macro, department, t2Parent, t2ParentView, t2NodeId };
  }

  // N2 stays available to the API as a source for auditable aggregates, but is
  // intentionally not a navigable dashboard view until its geometry UX is
  // revalidated.
  const views = Object.freeze(['macros', 'region', 't2-n1', 't2-n1_5']);
  const executiveTabs = Object.freeze(['panorama', 'inversiones', 'lluvias', 'interrupciones']);
  const trassTabs = Object.freeze(['focos', 'reincidencia', 'scorecard', 'puente', 'gsf', 'inversion']);

  window.APP_VIEWS = views;
  window.APP_EXECUTIVE_TABS = executiveTabs;
  window.APP_TRASS_TABS = trassTabs;

  if (!window.appState) {
    window.appState = {
      view: 'macros',
      macro: '',
      department: '',
      t2Parent: '',
      t2ParentView: '',
      t2NodeId: '',
      selectedT2Node: '',
      executive: false,
      executiveTab: 'panorama',
      trassMode: false,
      trassTab: 'focos',
      execSort: 'poblacion_influencia',
      execSeedFilter: 'ALL',
      search: ''
    };
  }

  const listeners = new Set();
  function subscribe(fn) {
    listeners.add(fn);
    return () => listeners.delete(fn);
  }

  function notifyStateChange(newState) {
    listeners.forEach((fn) => {
      try { fn(newState); } catch (e) { console.error('Error in state subscriber', e); }
    });
  }

  window.OlmoCore = {
    API_VERSION,
    PERU_BOUNDS,
    VIEW_LABELS,
    MACRO_REGIONS,
    MACRO_LABELS,
    MACRO_COLORS,
    DEPARTMENT_LABELS,
    ENUM_FORMATTERS,
    REGION_PALETTE,
    RAINFALL_CLASSES,
    fmt,
    hasFiniteNum,
    fmtNumber,
    fmtDec,
    fmtMoney,
    fmtMoneyCompact,
    fmtPct,
    escapeHtml,
    canonicalDepartment,
    canonicalMacro,
    macroForDepartment,
    departmentLabel,
    normalizeText,
    paletteColorFor,
    splitNodeId,
    formatNodeDisplay,
    resolveScope,
    subscribe,
    notifyStateChange
  };
})(window);
