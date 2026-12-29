/**
 * Capas cartográficas · T-v2 N1/N1.5
 * Version: 20261105-07
 *
 * N1/N1.5/N2 use categorical geometry styles. N1 and N1.5 share the same
 * deterministic region color; the N1 ordinal remains available as a border
 * pattern so the five canonical siblings are still distinguishable.
 * Nothing in this file uses population or another territorial magnitude as a
 * visual variable.
 */
(function (window) {
  'use strict';

  if (!window.OlmoLayerRegistry) return;

  const core = window.OlmoCore;
  const T2_COLORS = Object.freeze({
    n1Fill: '#E0F1FD',
    n1Outline: '#05509B',
    n2Fill: '#EBF0F0',
    n2Outline: '#066EC8',
    n2FocusFill: '#23D2FA',
    n2FocusOutline: '#05509B',
    selected: '#05509B'
  });
  const N1_VARIANTS = Object.freeze([
    { fill: '#E0F1FD', borderStyle: 'solid', dashArray: null, label: 'Zona 1 · continuo' },
    { fill: '#EAF8DD', borderStyle: 'dashed', dashArray: '8 5', label: 'Zona 2 · guiones' },
    { fill: '#DFF8FE', borderStyle: 'dotted', dashArray: '2 5', label: 'Zona 3 · puntos' },
    { fill: '#F7FBD9', borderStyle: 'dashed', dashArray: '10 3 2 3', label: 'Zona 4 · guion-punto' },
    { fill: '#EBF0F0', borderStyle: 'dashed', dashArray: '2 3 8 3', label: 'Zona 5 · mixto' }
  ]);
  let level = 'N1';
  let currentFeatureCount = 0;
  let currentMacro = '';

  function setData(data) {
    const features = data && Array.isArray(data.features) ? data.features : [];
    const firstProps = features[0] && features[0].properties ? features[0].properties : {};
    const rawLevel = firstProps.nivel;
    level = rawLevel === 'N2' ? 'N2' : (rawLevel === 'N1.5' ? 'N1.5' : 'N1');
    currentFeatureCount = features.length;
    currentMacro = core.canonicalMacro(firstProps.macro || firstProps.macro_distrito || '');
  }

  function n1Ordinal(feature) {
    const id = String(feature && feature.properties && feature.properties.id_nodo || '');
    const match = id.match(/_(\d+)(?:\.|_|$)/);
    const ordinal = match ? Number(match[1]) : 1;
    return ordinal >= 1 && ordinal <= N1_VARIANTS.length ? ordinal : 1;
  }

  function regionOutline(feature) {
    const props = feature && feature.properties ? feature.properties : {};
    const macro = core.canonicalMacro(props.macro || props.macro_distrito || '');
    return (core.MACRO_COLORS && core.MACRO_COLORS[macro]) || T2_COLORS.n1Outline;
  }

  function regionColor(feature) {
    const props = feature && feature.properties ? feature.properties : {};
    const department = core.canonicalDepartment(
      props.departamento || props.unidad || props.NOMBDEP || ''
    );
    if (!department) return T2_COLORS.n2Fill;
    return core.paletteColorFor(department);
  }

  function styleFor(feature, view, options) {
    const props = feature && feature.properties ? feature.properties : {};
    if (view === 't2-n1' || view === 't2-n1_5') {
      const variant = N1_VARIANTS[n1Ordinal(feature) - 1];
      return {
        color: regionOutline(feature),
        weight: view === 't2-n1' ? 2.8 : 1.9,
        opacity: 0.98,
        dashArray: view === 't2-n1_5' ? '4 3' : (variant.dashArray || (variant.borderStyle === 'dashed' ? '8 5' : (variant.borderStyle === 'dotted' ? '2 5' : null))),
        fillColor: regionColor(feature),
        fillOpacity: view === 't2-n1_5' ? 0.34 : 0.48
      };
    }
    const selectedParent = options && options.t2ParentId;
    const canonicalParent = props.n1_canonico || props.padre;
    const isFocusedChild = selectedParent && String(canonicalParent || '') === String(selectedParent);
    const isTerminal = Boolean(props.es_terminal || (options && options.isFallback));
    return {
      color: isFocusedChild ? T2_COLORS.n2FocusOutline : (isTerminal ? '#0F2942' : regionOutline(feature)),
      weight: isFocusedChild ? (isTerminal ? 2.4 : 1.9) : (isTerminal ? 1.8 : 1.1),
      opacity: isFocusedChild ? 1 : 0.78,
      dashArray: isTerminal ? '5 3' : null,
      fillColor: isFocusedChild ? T2_COLORS.n2FocusFill : regionColor(feature),
      fillOpacity: isFocusedChild ? 0.35 : (isTerminal ? 0.40 : 0.24)
    };
  }

  function currentColor(feature) {
    const props = feature && feature.properties ? feature.properties : {};
    return regionColor(feature);
  }

  function legendFor(data) {
    const featureCount = data && Array.isArray(data.features) ? data.features.length : currentFeatureCount;
    const macroColors = core.MACRO_COLORS || {};
    const activeMacroColor = (currentMacro && macroColors[currentMacro]) || T2_COLORS.n1Outline;
    const countLabel = featureCount > 0 ? core.fmt.format(featureCount) : '';

    if (level === 'N2') {
      return {
        name: 'Unidades de fuente (N2)',
        swatches: [
          { kind: 'fill', label: 'Color base por departamento', color: T2_COLORS.n1Fill },
          { kind: 'outline', label: 'Borde: macro / región', color: activeMacroColor, weight: 3 },
          { kind: 'outline', label: 'Límite operativo de fuente', color: T2_COLORS.n2Outline, weight: 2 }
        ],
        note: countLabel ? `${countLabel} unidades operativas de fuente visibles.` : 'Unidades operativas de fuente.'
      };
    }
    if (level === 'N1.5') {
      return {
        name: 'Subzonas operativas (N1.5)',
        swatches: [
          { kind: 'fill', label: 'Color base por departamento', color: T2_COLORS.n1Fill },
          { kind: 'line', label: 'Límite de subzona operativa', color: T2_COLORS.n2Outline, weight: 2 },
          { kind: 'focus', label: 'Selección activa: contorno resaltado', color: T2_COLORS.n2FocusFill, outline: T2_COLORS.selected }
        ],
        note: countLabel
          ? `${countLabel} subzonas operativas visibles para focalización de inversiones y monitoreo hidrometeorológico.`
          : 'Subzonas operativas para focalización de inversiones y monitoreo hidrometeorológico.'
      };
    }
    return {
      name: 'Zonas operativas (N1)',
      swatches: [
        { kind: 'fill', label: 'Color base por departamento', color: T2_COLORS.n1Fill },
        { kind: 'pattern', label: 'Borde: zona operativa dentro del departamento', color: T2_COLORS.n2Fill, outline: T2_COLORS.n1Outline, borderStyle: 'dashed' },
        { kind: 'outline', label: 'Borde: macroregión / departamento', color: activeMacroColor, weight: 3 },
        { kind: 'focus', label: 'Selección activa: contorno resaltado', color: T2_COLORS.n2FocusFill, outline: T2_COLORS.selected }
      ],
      note: countLabel
        ? `${countLabel} zonas operativas visibles en el ámbito seleccionado.`
        : 'Subdivisión intrarregional en zonas operativas por departamento.'
    };
  }


  function featureTitle(feature) {
    const props = feature && feature.properties ? feature.properties : {};
    const id = props.id_nodo || 'Zona';
    const dept = props.departamento || '';
    const nCcpp = core.fmt.format(Number(props.n_ccpp || 0));
    const pob = props.pob ? ` · ${core.fmt.format(Number(props.pob))} hab.` : '';
    const proy = (props.n_proyectos !== undefined && props.n_proyectos !== null)
      ? ` · ${core.fmt.format(Number(props.n_proyectos))} proy.`
      : '';
    return `${id} (${dept}) · ${nCcpp} CCPP${pob}${proy}`;
  }

  function featureSubtitle(feature) {
    const props = feature && feature.properties ? feature.properties : {};
    const total = core.fmt.format(Number(props.n_ccpp || 0));
    const small = core.fmt.format(Number(props.n_ccpp_pequena_ciudad || 0));
    const urban = core.fmt.format(Number(props.n_ccpp_urbana || 0));
    const others = core.fmt.format(Number(props.n_ccpp_otros || 0));
    const proy = (props.n_proyectos !== undefined && props.n_proyectos !== null)
      ? ` · ${core.fmt.format(Number(props.n_proyectos))} proy.`
      : '';
    return `${total} CCPP (PC: ${small} · Urbana: ${urban} · Rural: ${others})${proy}`;
  }

  function terminalFeatureTitle(feature) {
    const props = feature && feature.properties ? feature.properties : {};
    return `Subzona ${props.id_nodo || ''} · ${core.fmt.format(Number(props.n_ccpp || 0))} CCPP`;
  }

    const shared = {
    filter: 'departamento, macro, unidad',
    colorFor: currentColor,
    featureTitle,
    featureSubtitle,
    t2FallbackTitle: terminalFeatureTitle,
    legendFor,
    setData
  };

  window.OlmoLayerRegistry.registerLayer('t2-n1', {
    ...shared,
    id: 't2-n1',
    title: 'N1',
    endpoint: '/api/olmoearth/layers/t2-n1/'
  });
  window.OlmoLayerRegistry.registerLayer('t2-n1_5', {
    ...shared,
    id: 't2-n1_5',
    title: 'N1.5',
    endpoint: '/api/olmoearth/layers/t2-n1_5/'
  });
  window.OlmoLayerRegistry.registerLayer('t2-n2', {
    ...shared,
    id: 't2-n2',
    title: 'N2',
    endpoint: '/api/olmoearth/layers/t2-n2/'
  });

  window.OlmoT2Styles = {
    setData,
    colorFor: currentColor,
    styleFor,
    regionColor,
    n1Ordinal,
    variants: N1_VARIANTS,
    legendFor,
    colors: T2_COLORS
  };
})(window);
