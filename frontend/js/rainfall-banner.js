/* Banner con la actualización más reciente de lluvia disponible. Solo lee la API; si falla, no muestra nada. */
(function () {
  'use strict';
  const el = document.getElementById('rainfall-freshness');
  if (!el) return;
  const MESES = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic'];
  function hoyLima() {
    return new Intl.DateTimeFormat('en-CA', { timeZone: 'America/Lima' }).format(new Date());
  }
  function dias(a, b) {
    return Math.round((Date.parse(b + 'T00:00:00Z') - Date.parse(a + 'T00:00:00Z')) / 86400000);
  }
  function fmt(iso) {
    const [y, m, d] = iso.split('-').map(Number);
    return `${d} ${MESES[m - 1]} ${y}`;
  }
  const fetchJson = (window.OlmoApi && typeof window.OlmoApi.apiFetch === 'function')
    ? (url) => window.OlmoApi.apiFetch(url, { key: 'rainfall-banner', ttl: 300000 })
    : (url) => fetch(url, { headers: { Accept: 'application/json' } })
        .then((r) => (r.ok ? r.json() : Promise.reject(new Error(r.status))));

  fetchJson('/api/olmoearth/metrics/rainfall/monitor/?nivel=t2-macro&fecha=latest&limite=1')
    .then((d) => {
      if (!d || !d.available || !d.fecha) return;
      const hoy = hoyLima();
      const lag = dias(d.fecha, hoy);
      const r = d.resumen || {};
      const alerta = r.poblacion_en_alerta, total = r.poblacion_total;
      const rezago = lag <= 0 ? 'al día (hoy)' : lag === 1 ? 'hace 1 día' : `hace ${lag} días`;
      el.className = 'rainfall-freshness' + (lag > 1 ? ' is-stale' : '');
      el.textContent = '';
      const strong = document.createElement('strong');
      strong.textContent = `Lluvia · última actualización disponible: ${fmt(d.fecha)}`;
      el.append(strong, ` (${rezago}; hoy es ${fmt(hoy)}).`);
      if (lag > 0) el.append(' Aún no hay datos más recientes publicados por la fuente.');
      if (alerta != null && total) {
        el.append(` Población en alerta: ${(alerta / 1e6).toFixed(1).replace('.', ',')} M de ${(total / 1e6).toFixed(1).replace('.', ',')} M.`);
      }
      const ctaBtn = document.createElement('button');
      ctaBtn.type = 'button';
      ctaBtn.className = 'button-link rainfall-banner-cta';
      ctaBtn.setAttribute('data-open-rainfall-map', 'true');
      ctaBtn.textContent = 'Ver mapa de lluvias →';
      ctaBtn.setAttribute('aria-label', 'Activar monitor y ver mapa de lluvias');
      el.append(' ', ctaBtn);
      el.hidden = Boolean(window.appState && window.appState.executive);
    })
    .catch((err) => {
      if (err && err.name !== 'AbortError') {
        console.warn('rainfall-banner:', err);
      }
      el.hidden = true;
    });
})();
