/**
 * Export Service · GeoJSON and CSV Data Exporter (CRIT-EJE-15)
 * Version: 20261102-07
 */
(function (window) {
  'use strict';

  function downloadBlob(blob, filename) {
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  }

  function exportMapGeoJson(activeData, view, department, macro) {
    if (!activeData) return;
    const jsonStr = JSON.stringify(activeData, null, 2);
    const blob = new Blob([jsonStr], { type: 'application/geo+json;charset=utf-8' });
    const filename = `olmoearth_${view}_${department || macro || 'peru'}.geojson`.toLowerCase();
    downloadBlob(blob, filename);
  }

  function exportExecutiveCsv(metadata, macro, department) {
    const core = window.OlmoCore;
    let summaries = (metadata && metadata.unit_summaries) || [];
    if (department) {
      const canonDept = core.canonicalDepartment(department);
      summaries = summaries.filter((u) => core.canonicalDepartment(u.departamento) === canonDept);
    } else if (macro) {
      const canonMacro = core.canonicalMacro(macro);
      summaries = summaries.filter((u) => core.canonicalMacro(core.macroForDepartment(u.departamento)) === canonMacro);
    }
    const headers = ['Macro', 'Departamento', 'Ejes', 'Provincias', 'Distritos', 'Poblacion', 'Pequenas_Ciudades', 'Auxiliares'];
    const rows = summaries.map((u) => [
      core.macroForDepartment(u.departamento),
      u.departamento,
      u.ejes || 5,
      u.provincias || 0,
      u.distritos || 0,
      u.poblacion_distrital || 0,
      u.pequenas_ciudades_count || 0,
      u.auxiliares_count || 0
    ]);
    const csvContent = [headers.join(','), ...rows.map((r) => r.join(','))].join('\n');
    const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8' });
    const filename = `resumen_ejecutivo_${department || macro || 'nacional'}.csv`.toLowerCase();
    downloadBlob(blob, filename);
  }

  function exportInvestmentsCsv(stateOrProjects, scopeId) {
    if (Array.isArray(stateOrProjects)) {
      const rows = stateOrProjects;
      const headers = ['CUI', 'Proyecto', 'Entidad', 'Tipo', 'Departamento', 'Distrito', 'Ubicacion', 'Costo_Actualizado', 'Ejecucion_Acumulada', 'Avance_Pct'];
      const csvEscape = (v) => `"${String(v == null ? '' : v).replace(/"/g, '""')}"`;
      const lines = [headers.join(',')].concat(rows.map((p) => [
        csvEscape(p.codigo_inversion || p.cui || p.codigo_unico || p.id || ''),
        csvEscape(p.nombre || p.proyecto || ''),
        csvEscape(p.entidad || p.unidad_ejecutora || ''),
        csvEscape(p.tipo || p.tipo_intervencion || p.funcion || 'Saneamiento'),
        csvEscape(p.departamento || ''),
        csvEscape(p.distrito || ''),
        csvEscape(p.ubicacion || ''),
        Number(p.costo_actualizado ?? p.costo ?? 0) || '',
        Number(p.presupuesto_ejecutado ?? p.devengado_acumulado ?? 0) || '',
        Number(p.avance_financiero_pct ?? p.avance_pct ?? p.avance ?? '') || ''
      ].join(',')));
      const blob = new Blob(['\ufeff' + lines.join('\n')], { type: 'text/csv;charset=utf-8' });
      const cleanScope = String(scopeId || 'nacional').toLowerCase().replace(/[^a-z0-9._-]+/g, '_');
      downloadBlob(blob, `inversiones_${cleanScope}.csv`);
      return;
    }

    const state = stateOrProjects || (typeof window !== 'undefined' ? window.appState : null) || {};
    const params = new URLSearchParams();
    const dept = state.department || state.departamento;
    if (dept) params.set('departamento', dept);
    if (state.macro) params.set('macro', state.macro);
    const nodo = state.t2NodeId || state.selectedT2Node || state.t2Parent;
    if (nodo) params.set('nodo', nodo);
    const nivel = state.view || state.nivel;
    if (nivel) params.set('nivel', nivel);

    const q = String(state.search || '').trim();
    if (q) params.set('q', q);

    const url = `/api/proyectos/export.csv?${params.toString()}`;
    if (typeof window !== 'undefined' && window.location) {
      window.location.href = url;
    }
    return url;
  }

  function downloadCsv(filename, headers, rows) {
    const esc = (cell) => {
      const s = cell == null ? '' : String(cell);
      return /[",\n\r;]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
    };
    const lines = [headers.map(esc).join(',')].concat(
      (rows || []).map((row) => row.map(esc).join(','))
    );
    const blob = new Blob(['\uFEFF' + lines.join('\r\n')], { type: 'text/csv;charset=utf-8;' });
    downloadBlob(blob, filename || 'export_sunass.csv');
  }

  window.OlmoExport = {
    exportMapGeoJson,
    exportExecutiveCsv,
    exportInvestmentsCsv,
    downloadCsv,
    downloadBlob
  };
})(window);
