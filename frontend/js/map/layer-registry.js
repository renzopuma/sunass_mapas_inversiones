/**
 * Map Layer Registry · Extension Point for Cartographic Layers
 * Version: 20261102-07
 *
 * PUNTO DE EXTENSIÓN CARTOGRÁFICO:
 * Permite registrar dinámicamente nuevas capas espaciales (p.ej. cuencas ANA,
 * alertas de lluvias SENAMHI o polígonos de inversión MEF) mediante:
 *
 *   window.OlmoLayerRegistry.registerLayer('cuencas', {
 *     title: 'Cuencas Hidrográficas (ANA / Aqueduct)',
 *     endpoint: '/api/analytics/cuencas/',
 *     style: (feature) => ({ color: '#0284c7', weight: 1.5, fillOpacity: 0.2 }),
 *     onEachFeature: (feature, layer) => { ... },
 *     legend: { name: 'Cuencas Hidrográficas', swatches: [...] }
 *   });
 */
(function (window) {
  'use strict';

  const registry = new Map();

  function registerLayer(id, config) {
    if (!id || typeof id !== 'string') throw new Error('Layer ID must be a non-empty string');
    if (!config || typeof config !== 'object') throw new Error('Layer config must be an object');
    registry.set(id, {
      id,
      title: config.title || id,
      endpoint: config.endpoint || null,
      fetchData: config.fetchData || null,
      style: config.style || null,
      pointToLayer: config.pointToLayer || null,
      onEachFeature: config.onEachFeature || null,
      filter: config.filter || null,
      legend: config.legend || null,
      fitBounds: config.fitBounds !== false,
      ...config
    });
  }

  function getLayer(id) {
    return registry.get(id) || null;
  }

  function hasLayer(id) {
    return registry.has(id);
  }

  function getAllLayers() {
    return Array.from(registry.values());
  }

  window.OlmoLayerRegistry = {
    registerLayer,
    getLayer,
    hasLayer,
    getAllLayers
  };
})(window);
