/**
 * Executive Tab Registry · Canonical executive reading tabs
 * Version: 20261105-01
 *
 * PUNTO DE EXTENSIÓN EJECUTIVO:
 * Mantiene desacoplados el panorama territorial y el adaptador de inversiones
 * mientras el contrato de datos se completa de forma auditable.
 *
 *   window.OlmoTabRegistry.registerTab('inversiones', {
 *     title: '2. Inversiones MEF (SSI)',
 *     render: (container, data, context) => { ... }
 *   });
 */
(function (window) {
  'use strict';

  const registry = new Map();

  function registerTab(id, config) {
    if (!id || typeof id !== 'string') throw new Error('Tab ID must be a non-empty string');
    if (!config || typeof config !== 'object') throw new Error('Tab config must be an object');
    registry.set(id, {
      id,
      title: config.title || id,
      render: config.render || function (container) { container.innerHTML = '<p>Pestaña en desarrollo.</p>'; },
      ...config
    });
  }

  function getTab(id) {
    return registry.get(id) || null;
  }

  function hasTab(id) {
    return registry.has(id);
  }

  function getAllTabs() {
    return Array.from(registry.values()).filter((tab) => tab.enabled !== false);
  }

  window.OlmoTabRegistry = {
    registerTab,
    getTab,
    hasTab,
    getAllTabs
  };
})(window);
