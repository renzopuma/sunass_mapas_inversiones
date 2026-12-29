/**
 * Capa Cartográfica · 1. Macros Territoriales
 * Version: 20261102-07
 */
(function (window) {
  'use strict';

  if (!window.OlmoLayerRegistry) return;

  const core = window.OlmoCore;

  window.OlmoLayerRegistry.registerLayer('macros', {
    id: 'macros',
    title: '1. Macros Territoriales',
    endpoint: '/api/olmoearth/layers/macros/',
    colorFor: function (feature) {
      const p = feature && feature.properties ? feature.properties : {};
      const macro = core.canonicalMacro(p.macro || p.macro_distrito);
      return core.MACRO_COLORS[macro] || '#066EC8';
    },
    featureTitle: function (feature) {
      const p = feature && feature.properties ? feature.properties : {};
      return p.nombre_macro || core.MACRO_LABELS[p.macro] || p.macro || 'Macroterritorio';
    },
    featureSubtitle: function (feature) {
      const p = feature && feature.properties ? feature.properties : {};
      const provs = p.provincias ?? 0;
      const dists = p.distritos ?? 0;
      return `${core.fmt.format(provs)} prov. · ${core.fmt.format(dists)} dist.`;
    },
    legendFor: function () {
      const colors = core.MACRO_COLORS || {};
      const labels = core.MACRO_LABELS || {};
      return {
        name: 'Macros Territoriales',
        swatches: [
          { label: `${labels.NORTE || 'Macro Norte'} (no-SEDAPAL)`, color: colors.NORTE || '#066EC8' },
          { label: `${labels.CENTRO || 'Macro Centro'} (no-SEDAPAL)`, color: colors.CENTRO || '#05509B' },
          { label: `${labels.SUR || 'Macro Sur'} (no-SEDAPAL)`, color: colors.SUR || '#73CD1E' },
          { label: `${labels.ORIENTE || 'Macro Oriente'} (no-SEDAPAL)`, color: colors.ORIENTE || '#46A500' },
          { label: labels.LIMA || 'Ámbito Lima – Callao (SEDAPAL)', color: colors.LIMA || '#23D2FA' }
        ]
      };
    }
  });
})(window);
