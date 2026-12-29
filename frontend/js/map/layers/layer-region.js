/**
 * Capa Cartográfica · 2. Regiones Oficiales
 * Version: 20261102-07
 */
(function (window) {
  'use strict';

  if (!window.OlmoLayerRegistry) return;

  const core = window.OlmoCore;

  window.OlmoLayerRegistry.registerLayer('region', {
    id: 'region',
    title: '2. Regiones',
    endpoint: '/api/olmoearth/layers/region/',
    colorFor: function (feature) {
      const p = feature && feature.properties ? feature.properties : {};
      const dept = core.canonicalDepartment(p.unidad_territorial || p.departamento || p.NOMBDEP);
      return core.paletteColorFor(dept);
    },
    featureTitle: function (feature) {
      const p = feature && feature.properties ? feature.properties : {};
      const dept = p.unidad_territorial || p.departamento || p.NOMBDEP;
      return core.departmentLabel(core.canonicalDepartment(dept));
    },
    featureSubtitle: function (feature) {
      const p = feature && feature.properties ? feature.properties : {};
      const provs = p.provincias ?? 0;
      const dists = p.distritos ?? 0;
      const habs = p.poblacion_distrital ?? 0;
      return `${core.fmt.format(provs)} prov. · ${core.fmt.format(dists)} dist. · ${core.fmt.format(habs)} hab.`;
    },
    legend: {
      name: 'Regiones Oficiales',
      swatches: [
        { label: 'Unidades departamentales', color: '#066EC8' }
      ]
    }
  });
})(window);
