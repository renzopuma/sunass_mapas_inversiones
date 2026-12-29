/**
 * API Client Service with AbortController, TTL Session Cache and Error Formatting
 * Version: 20261102-07
 */
(function (window) {
  'use strict';

  const API_TIMEOUT_MS = 20000;
  const apiInflight = new Map();     // key -> { ctrl, url, promise }
  const apiInflightByUrl = new Map(); // url -> promise (shared deduplication)
  const apiSessionCache = new Map(); // url -> { value, expires }

  function apiFetch(url, opts) {
    const o = opts || {};
    const key = o.key || null;
    const ttl = o.ttl || 0;
    const timeoutMs = o.timeout || API_TIMEOUT_MS;

    if (ttl > 0) {
      const hit = apiSessionCache.get(url);
      if (hit && hit.expires > Date.now()) return Promise.resolve(hit.value);
    }

    if (key && apiInflight.has(key)) {
      const prev = apiInflight.get(key);
      if (prev.url === url) {
        return prev.promise;
      }
      prev.ctrl.abort();
      apiInflight.delete(key);
    }

    if (!key && ttl > 0 && apiInflightByUrl.has(url)) {
      return apiInflightByUrl.get(url);
    }

    const ctrl = new AbortController();
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      ctrl.abort();
    }, timeoutMs);

    const promise = fetch(url, { signal: ctrl.signal })
      .then((res) => {
        clearTimeout(timer);
        if (key && apiInflight.get(key) && apiInflight.get(key).ctrl === ctrl) apiInflight.delete(key);
        if (apiInflightByUrl.get(url) === promise) apiInflightByUrl.delete(url);
        if (!res.ok) {
          const err = new Error(`HTTP ${res.status}: ${res.statusText}`);
          err.status = res.status;
          return res.json().catch(() => ({})).then((body) => {
            err.detail = body.detail || body.error || res.statusText;
            throw err;
          });
        }
        return res.json();
      })
      .then((data) => {
        if (ttl > 0) apiSessionCache.set(url, { value: data, expires: Date.now() + ttl });
        return data;
      })
      .catch((err) => {
        clearTimeout(timer);
        if (key && apiInflight.get(key) && apiInflight.get(key).ctrl === ctrl) apiInflight.delete(key);
        if (apiInflightByUrl.get(url) === promise) apiInflightByUrl.delete(url);
        if (timedOut) {
          const timeoutSec = Math.max(1, Math.round(timeoutMs / 1000));
          const te = new Error(`La solicitud superó el tiempo de espera (${timeoutSec} s).`);
          te.status = 504;
          throw te;
        }
        throw err;
      });

    if (key) apiInflight.set(key, { ctrl, url, promise });
    if (ttl > 0) apiInflightByUrl.set(url, promise);
    return promise;
  }

  function abortKey(key) {
    if (!key || !apiInflight.has(key)) return;
    apiInflight.get(key).ctrl.abort();
    apiInflight.delete(key);
  }

  function abortPrefix(prefix) {
    if (!prefix) return;
    for (const [k, entry] of apiInflight.entries()) {
      if (k.startsWith(prefix)) {
        entry.ctrl.abort();
        apiInflight.delete(k);
      }
    }
  }

  function apiErrorMessage(error) {
    if (!error) return 'Error de conexión desconocido.';
    if (error.name === 'AbortError') return '';
    if (error.detail) return String(error.detail);
    if (error.status) return `Error del servidor (código HTTP ${error.status}).`;
    return error.message || 'Error de conexión con el servicio.';
  }

  function clearCache() {
    apiSessionCache.clear();
  }

  const client = {
    apiFetch,
    apiErrorMessage,
    clearCache,
    abortKey,
    abortPrefix
  };

  window.OlmoApi = client;
  window.apiFetch = apiFetch;
})(window);
