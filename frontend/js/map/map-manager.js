/**
 * Map Manager · Leaflet Lifecycle, Viewport, Overlays & Layer Rendering
 * Version: 20261105-07
 */
(function (window) {
  'use strict';

  let mapInstance = null;
  let activeLayer = null;
  let overlayMacroSubsectorsLayer = null;
  let overlayRenderSeq = 0;
  let t2ParentLayer = null;
  let t2SiblingLayers = [];
  let isInteracting = false;

  const layerCache = new Map();
  const featureLayerMap = new WeakMap();

  function t2Colors() {
    return (window.OlmoT2Styles && window.OlmoT2Styles.colors) || {
      n1Fill: '#e2e8f0',
      n1Outline: '#0f172a',
      n2Fill: '#cbd5e1',
      n2Outline: '#64748b',
      n2FocusFill: '#93c5fd',
      n2FocusOutline: '#1d4ed8',
      selected: '#10233f'
    };
  }

  function t2Style(feature, view, options) {
    if (window.OlmoT2Styles && typeof window.OlmoT2Styles.styleFor === 'function') {
      return window.OlmoT2Styles.styleFor(feature, view, options);
    }
    const colors = t2Colors();
    const props = feature && feature.properties ? feature.properties : {};
    if (view === 't2-n1' || view === 't2-n1_5') {
      return {
        color: colors.n1Outline,
        weight: 3,
        opacity: 0.95,
        fillColor: colors.n1Fill,
        fillOpacity: 0.5
      };
    }

    const selectedParent = options && options.t2ParentId;
    const canonicalParent = props.n1_canonico || props.padre;
    const isFocusedChild = selectedParent && String(canonicalParent || '') === String(selectedParent);
    return {
      color: isFocusedChild ? colors.n2FocusOutline : colors.n2Outline,
      weight: isFocusedChild ? 1.8 : 1.1,
      opacity: isFocusedChild ? 1 : 0.72,
      fillColor: isFocusedChild ? colors.n2FocusFill : colors.n2Fill,
      fillOpacity: isFocusedChild ? 0.58 : 0.2
    };
  }

  function styleForFeature(feature, view, options) {
    const opts = options || {};
    const base = t2Style(feature, view, opts);
    if ((view === 't2-n1' || view === 't2-n1_5' || view === 't2-n2') && opts.rainfall && opts.rainfall.enabled
      && window.OlmoRainfall && typeof window.OlmoRainfall.styleFor === 'function') {
      return window.OlmoRainfall.styleFor(feature, base);
    }
    return base;
  }

  function t2HoverStyle(style, view) {
    const colors = t2Colors();
    return {
      ...style,
      color: colors.selected,
      weight: view === 't2-n1' ? 4.5 : (view === 't2-n1_5' ? 3.2 : Math.max(2.4, Number(style.weight || 1.1) + 1)),
      opacity: 1,
      fillOpacity: Math.min(0.78, Number(style.fillOpacity || 0.2) + 0.18)
    };
  }

  function initMap(containerId) {
    if (mapInstance) return mapInstance;
    const el = document.getElementById(containerId || 'map');
    if (!el) return null;

    const core = window.OlmoCore;
    const bounds = core.PERU_BOUNDS;

    mapInstance = L.map(el, {
      preferCanvas: true,
      zoomControl: true,
      attributionControl: true,
      maxBounds: bounds,
      maxBoundsViscosity: 0.35,
      minZoom: 4,
      maxZoom: 16
    }).setView([-9.19, -75.01], 5);

    // MapTiler Outdoor v4 when MAPTILER_API_KEY is injected by the server;
    // falls back to OpenStreetMap standard tiles when unset.
    const metaKey = document.querySelector('meta[name="maptiler-api-key"]');
    const mapTilerKey = (metaKey && metaKey.getAttribute('content') || '').trim();
    if (mapTilerKey && mapTilerKey !== '{{MAPTILER_API_KEY}}') {
      L.tileLayer(`https://api.maptiler.com/maps/outdoor-v4/{z}/{x}/{y}.png?key=${encodeURIComponent(mapTilerKey)}`, {
        attribution: [
          '&copy; <a href="https://www.maptiler.com/copyright/" target="_blank" rel="noopener noreferrer">MapTiler</a>',
          '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap contributors</a>'
        ].join(' '),
        tileSize: 512,
        zoomOffset: -1,
        maxZoom: 16,
        crossOrigin: true
      }).addTo(mapInstance);
    } else {
      L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap contributors</a>',
        maxZoom: 16,
        crossOrigin: true
      }).addTo(mapInstance);
    }

    window.leafletMap = mapInstance;
    try {
      window.__olmoMap = mapInstance;
    } catch {}

    el.addEventListener('pointerdown', () => { isInteracting = true; }, { passive: true });
    window.addEventListener('pointerup', () => { isInteracting = false; }, { passive: true });
    window.addEventListener('pointercancel', () => { isInteracting = false; }, { passive: true });

    return mapInstance;
  }

  function getMap() {
    return mapInstance;
  }

  function safeFitBounds(bounds, options) {
    if (!mapInstance || !bounds || !bounds.isValid()) return;
    try {
      const merged = Object.assign({ maxZoom: 13, animate: false }, options || {});
      const isDesktop = typeof window !== 'undefined' && window.innerWidth > 768;
      const legendEl = document.querySelector('.map-legend');
      let appliedAsymmetric = false;

      if (isDesktop && legendEl && !legendEl.hidden && !legendEl.classList.contains('is-collapsed')) {
        const style = window.getComputedStyle(legendEl);
        const rect = legendEl.getBoundingClientRect();
        const isVisible = style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
        if (isVisible) {
          delete merged.padding;
          merged.paddingTopLeft = [Math.ceil(rect.width) + 32, 48];
          merged.paddingBottomRight = [32, 32];
          appliedAsymmetric = true;
        }
      }

      if (!appliedAsymmetric && !merged.padding && !merged.paddingTopLeft) {
        merged.padding = [24, 24];
      }

      mapInstance.fitBounds(bounds, merged);
    } catch {}
  }

  function invalidateSize() {
    if (mapInstance) {
      mapInstance.invalidateSize({ animate: false, pan: false });
    }
  }

  async function loadLayer(view, department, macro, apiFetch, apiVersion, options) {
    const canonicalView = view === 'macro' ? 'macros' : view;
    const opts = options || {};
    const cacheKey = `${canonicalView}|${department || 'all'}|${macro || 'all'}|${opts.parentView || ''}|${opts.parentId || ''}`;
    if (layerCache.has(cacheKey)) return layerCache.get(cacheKey);

    const params = new URLSearchParams({ representacion: 'mapa' });
    if (department) params.set('departamento', department);
    if (macro) params.set('macro', macro);
    if (opts.parentId && canonicalView === 't2-n1_5') params.set('n1', opts.parentId);
    if (opts.parentId && canonicalView === 't2-n2') {
      params.set(opts.parentView === 't2-n1_5' ? 'n1_5' : 'n1', opts.parentId);
    }

    const role = opts.role || 'primary';
    const abortKey = `olmoearth-${role}-${canonicalView}-${department || 'all'}-${macro || 'all'}-${opts.parentId || 'root'}-${apiVersion}`;
    let data;
    try {
      data = await apiFetch(`/api/olmoearth/layers/${encodeURIComponent(canonicalView)}/?${params.toString()}&v=${apiVersion}`, {
        key: abortKey,
        ttl: 300000
      });
    } catch (err) {
      if (canonicalView === 'macros') {
        data = await apiFetch(`/api/olmoearth/layers/region/?representacion=mapa&v=${apiVersion}`, {
          key: `olmoearth-${role}-region-fallback-${apiVersion}`,
          ttl: 300000
        });
      } else {
        throw err;
      }
    }

    if (data.type !== 'FeatureCollection' || !Array.isArray(data.features)) {
      throw new Error('La capa no cumple el esquema GeoJSON esperado.');
    }
    layerCache.set(cacheKey, data);
    return data;
  }

  function clearActiveLayer() {
    clearT2SiblingHighlight();
    clearT2ParentLayer();
    if (activeLayer && mapInstance) {
      mapInstance.removeLayer(activeLayer);
      activeLayer = null;
    }
  }

  function clearT2ParentLayer() {
    if (t2ParentLayer && mapInstance) {
      mapInstance.removeLayer(t2ParentLayer);
    }
    t2ParentLayer = null;
  }

  function renderT2ParentContours(features, selectedParentId) {
    clearT2ParentLayer();
    if (!mapInstance || !Array.isArray(features) || !features.length) return null;

    if (!mapInstance.getPane('t2ParentPane')) {
      const pane = mapInstance.createPane('t2ParentPane');
      pane.style.zIndex = '420';
      pane.style.pointerEvents = 'none';
    }

    t2ParentLayer = L.geoJSON(features, {
      pane: 't2ParentPane',
      interactive: false,
      style: (feature) => {
        const id = String(feature && feature.properties && feature.properties.id_nodo || '');
        const selected = selectedParentId && id === String(selectedParentId);
        const colors = t2Colors();
        return {
          color: selected ? colors.selected : colors.n1Outline,
          weight: selected ? 4.5 : 2.8,
          opacity: selected ? 1 : 0.95,
          dashArray: null,
          fill: false,
          fillOpacity: 0,
          interactive: false
        };
      },
      onEachFeature: (feature, layer) => {
        const applyNoPointer = () => {
          const el = typeof layer.getElement === 'function' ? layer.getElement() : null;
          if (el) {
            el.style.pointerEvents = 'none';
            el.setAttribute('aria-hidden', 'true');
          }
        };
        layer.on('add', applyNoPointer);
        applyNoPointer();
      }
    }).addTo(mapInstance);
    return t2ParentLayer;
  }

  function renderT2Parent(feature) {
    if (!feature) return null;
    const id = feature.properties && feature.properties.id_nodo;
    return renderT2ParentContours([feature], id);
  }

  function clearT2SiblingHighlight() {
    t2SiblingLayers.forEach(({ layer, style }) => {
      if (layer && typeof layer.setStyle === 'function') layer.setStyle(style);
    });
    t2SiblingLayers = [];
  }

  function highlightT2Siblings(feature, features) {
    if (isInteracting) return;
    clearT2SiblingHighlight();
    if (!feature || !Array.isArray(features)) return;
    const props = feature.properties || {};
    const parentId = String(props.n1_canonico || props.padre || '');
    if (!parentId) return;
    features.forEach((candidate) => {
      if (candidate === feature) return;
      const candidateProps = candidate.properties || {};
      if (String(candidateProps.n1_canonico || candidateProps.padre || '') !== parentId) return;
      const layer = featureLayerMap.get(candidate);
      if (!layer || layer._isSelected || typeof layer.setStyle !== 'function') return;
      const style = { ...(layer._baseStyle || layer.options || {}) };
      t2SiblingLayers.push({ layer, style });
      layer.setStyle({
        opacity: 1,
        weight: 2.5,
        fillOpacity: 0.68,
        color: t2Colors().selected
      });
    });
  }

  function clearOverlays() {
    overlayRenderSeq++;
    if (!mapInstance) return;
    if (overlayMacroSubsectorsLayer) {
      mapInstance.removeLayer(overlayMacroSubsectorsLayer);
      overlayMacroSubsectorsLayer = null;
    }
  }

  async function renderOverlays(view, metadata) {
    clearOverlays();
    if (!mapInstance) return;
    const currentSeq = overlayRenderSeq;

    const core = window.OlmoCore;

    if (view === 'macros') {
      try {
        const regionData = await loadLayer('region', '', '', window.OlmoApi.apiFetch, core.API_VERSION, { role: 'overlay' });
        if (currentSeq !== overlayRenderSeq || view !== 'macros') return;
        if (regionData && Array.isArray(regionData.features) && mapInstance) {
          overlayMacroSubsectorsLayer = L.geoJSON(regionData.features, {
            style: () => ({ color: '#ffffff', weight: 0.8, opacity: 0.45, fill: false, interactive: false })
          }).addTo(mapInstance);
        }
      } catch {}
    }

  }

  function renderMapLayer(data, view, options) {
    clearActiveLayer();
    if (!mapInstance) return null;

    const core = window.OlmoCore;
    const opts = options || {};
    let displayFeatures = (data && data.features) || [];

    if ((view === 't2-n1_5' || view === 't2-n2') && opts.t2ParentId) {
      displayFeatures = displayFeatures.filter((feature) => {
        const props = feature.properties || {};
        if (view === 't2-n1_5') {
          return String(props.n1_canonico || props.padre || '') === String(opts.t2ParentId);
        }
        if (opts.t2ParentView === 't2-n1_5') {
          return String(props.n1_fragmento || props.n1_fragmento_original || props.padre || props.id_nodo || '') === String(opts.t2ParentId);
        }
        return String(props.n1_canonico || props.padre || '') === String(opts.t2ParentId);
      });
    }

    const fallbackFeatures = view === 't2-n2' && Array.isArray(opts.t2FallbackFeatures)
      ? opts.t2FallbackFeatures
      : [];
    const fallbackSet = new Set(fallbackFeatures);
    const renderFeatures = [...fallbackFeatures, ...displayFeatures];

    activeLayer = L.geoJSON(renderFeatures, {
      style: (feature) => {
        if (fallbackSet.has(feature)) {
          if (window.OlmoT2Styles && typeof window.OlmoT2Styles.styleFor === 'function') {
            return {
              ...window.OlmoT2Styles.styleFor(feature, view, { ...opts, isFallback: true }),
              interactive: true
            };
          }
          return {
            color: '#475569',
            weight: 2.0,
            dashArray: '5 3',
            fillColor: '#94a3b8',
            fillOpacity: 0.52,
            interactive: true
          };
        }
        if (view === 't2-n1' || view === 't2-n1_5' || view === 't2-n2') return styleForFeature(feature, view, opts);
        return {
          color: view === 't2-n1' ? '#ffffff' : '#e2e8f0',
          weight: (view === 'macros' || view === 'region') ? 1.5 : 1.8,
          fillColor: opts.colorFor ? opts.colorFor(feature, view) : '#005ea8',
          fillOpacity: view === 'macros' ? 0.42 : (view === 'region' ? 0.35 : 0.7)
        };
      },
      pointToLayer: (feature, latlng) => L.circleMarker(latlng, {
        radius: 7,
        color: '#ffffff',
        weight: 1.5,
        fillColor: opts.colorFor ? opts.colorFor(feature, view) : '#005ea8',
        fillOpacity: 0.88
      }),
      onEachFeature: (feature, layer) => {
        const isFallback = fallbackSet.has(feature);
        featureLayerMap.set(feature, layer);
        layer._geoFeature = feature;
        layer._t2Fallback = isFallback;
        layer._baseStyle = { ...(layer.options || {}) };
        const title = (isFallback && opts.t2FallbackTitle)
          ? opts.t2FallbackTitle(feature)
          : (opts.featureTitle ? opts.featureTitle(feature, view) : 'Entidad territorial');
        const tooltip = opts.featureTooltip ? opts.featureTooltip(feature, view, title) : title;
        layer.bindTooltip(tooltip, { sticky: true, direction: 'top' });
        const setHover = (entering) => {
          if (!layer._isSelected && typeof layer.setStyle === 'function') {
            layer.setStyle(entering ? t2HoverStyle(layer._baseStyle, view) : layer._baseStyle);
          }
          if (opts.onFeatureHover) opts.onFeatureHover(feature, entering, view);
        };
        layer.on('mouseover', () => setHover(true));
        layer.on('mouseout', () => setHover(false));
        layer.on('focus', () => setHover(true));
        layer.on('blur', () => setHover(false));
        layer.on('click', () => {
          if (opts.onFeatureClick) opts.onFeatureClick(feature, layer, view);
        });
        layer.on('add', () => {
          const element = typeof layer.getElement === 'function' ? layer.getElement() : null;
          if (!element || element.dataset.t2KeyboardReady === 'true') return;
          element.dataset.t2KeyboardReady = 'true';
          element.setAttribute('tabindex', '0');
          element.setAttribute('role', 'button');
          element.setAttribute('aria-label', title);
          element.addEventListener('focus', () => setHover(true));
          element.addEventListener('blur', () => setHover(false));
          element.addEventListener('keydown', (event) => {
            if (event.key !== 'Enter' && event.key !== ' ') return;
            event.preventDefault();
            layer.fire('click', { originalEvent: event });
          });
        });
      }
    }).addTo(mapInstance);

    return { activeLayer, displayFeatures, featureLayerMap };
  }

  function updateActiveT2Styles(view, options) {
    if (!activeLayer || !['t2-n1', 't2-n1_5', 't2-n2'].includes(view)) return;
    const opts = options || {};
    activeLayer.eachLayer((layer) => {
      const feature = layer && layer._geoFeature;
      if (!feature || layer._t2Fallback) return;
      const base = styleForFeature(feature, view, opts);
      layer._baseStyle = { ...base };
      if (layer._isSelected) {
        layer.setStyle({
          ...base,
          color: t2Colors().selected,
          weight: view === 't2-n1' || view === 't2-n1_5' ? 4.5 : 3.5,
          fillOpacity: 0.76
        });
      } else {
        layer.setStyle(base);
      }
    });
    return activeLayer;
  }

  window.OlmoMapManager = {
    initMap,
    getMap,
    safeFitBounds,
    invalidateSize,
    loadLayer,
    renderMapLayer,
    updateActiveT2Styles,
    renderOverlays,
    clearActiveLayer,
    clearOverlays,
    renderT2ParentContours,
    renderT2Parent,
    clearT2ParentLayer,
    clearT2SiblingHighlight,
    highlightT2Siblings,
    getFeatureLayer: (feature) => featureLayerMap.get(feature)
  };
})(window);
