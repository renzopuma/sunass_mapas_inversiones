/**
 * Monitor de lluvia actual vs histórico sobre los nodos FORMA (macro, región, N1, N1.5, N2).
 *
 * Solo consulta filas preagregadas (API /metrics/rainfall/monitor/): nunca baja un raster, no calcula valores en el navegador
 * y no convierte una fila ausente en cero. Une por node_id FORMA (id_nodo de la capa = node_id de la fila). Una sola petición
 * por nivel y fecha trae las cuatro ventanas (1, 7, 15 y 30 días); cambiar de ventana o de métrica no vuelve a consultar.
 */
(function (window) {
  'use strict';

  const DEFAULT_DATE = 'latest';
  const DEFAULT_METRIC = 'classification';
  const DEFAULT_WINDOW = 7;
  const DEFAULT_MODE = 'observed';
  const DEFAULT_FORECAST_HORIZON = 7;
  const WINDOWS = Object.freeze([1, 7, 15, 30]);
  const FORECAST_HORIZONS = Object.freeze([1, 3, 7, 15]);
  const MISSING_COLOR = '#C6CBCB';
  const MAP_LEVELS = Object.freeze(['t2-n1', 't2-n1_5', 't2-n2']);
  const LEVEL_LABELS = Object.freeze({
    't2-macro': 'Macro', 't2-region': 'Región', 't2-n1': 'N1', 't2-n1_5': 'N1.5', 't2-n2': 'N2'
  });
  const CANONICAL_CLASSES = (window.OlmoCore && window.OlmoCore.RAINFALL_CLASSES) || {};
  const CLASSES = Object.freeze(
    Object.fromEntries(
      Object.entries(CANONICAL_CLASSES).map(([key, meta]) => [
        key,
        Object.freeze({
          label: meta.label,
          color: meta.mapColor || MISSING_COLOR,
          severity: meta.severity || 0
        })
      ])
    )
  );
  const METRICS = Object.freeze({
    classification: { label: 'Estado (lluvia intensa / sequía)', unit: 'clase', field: 'classification', categorical: true },
    anomaly_pct: { label: 'Variación vs histórico', unit: '%', field: 'anomaly_pct' },
    zscore: { label: 'SPI empírico (Z)', unit: 'desv.', field: 'zscore' },
    percentile: { label: 'Percentil histórico', unit: 'percentil (0–100)', field: 'percentile' },
    anomaly: { label: 'Diferencia vs histórico', unit: 'mm', field: 'anomaly' },
    value_mm: { label: 'Lluvia acumulada observada', unit: 'mm', field: 'value_mm' }
  });
  const DEFAULT_SCALE_CONFIG = {
    anomaly_pct: { min: -100, max: 100, diverging: true },
    zscore: { min: -3, max: 3, diverging: true },
    percentile: { min: 0, max: 100, diverging: false },
    anomaly: { diverging: true },
    value_mm: { diverging: false }
  };
  const SCALE_CONFIG = Object.fromEntries(
    Object.entries(DEFAULT_SCALE_CONFIG).map(([metric, config]) => [metric, { ...config }])
  );
  const state = {
    enabled: false,
    mode: DEFAULT_MODE,
    date: DEFAULT_DATE,
    windowDays: DEFAULT_WINDOW,
    forecastHorizon: DEFAULT_FORECAST_HORIZON,
    metric: DEFAULT_METRIC,
    level: '',
    parentId: '',
    payload: null,
    forecastPayload: null,
    nodes: new Map(),
    forecastNodes: new Map(),
    rowsByNodeId: new Map(),
    error: null,
    loading: false
  };

  const finite = window.OlmoCore.hasFiniteNum;

  function metricConfig(metric) {
    return METRICS[metric] || METRICS[DEFAULT_METRIC];
  }

  function metricValue(row, metric) {
    if (!row) return null;
    const config = metricConfig(metric);
    if (config.categorical) return row[config.field] || null;
    return finite(row[config.field]) ? Number(row[config.field]) : null;
  }

  function metricLabel(metric) { return metricConfig(metric).label; }
  function metricUnit(metric) { return metricConfig(metric).unit; }
  function levelLabel(level) { return LEVEL_LABELS[level] || level; }
  function isMapLevel(level) { return MAP_LEVELS.includes(level); }

  function classInfo(name) {
    return CLASSES[name] || CLASSES.sin_dato;
  }

  function joinByNodeId(features, series) {
    const rows = new Map();
    (Array.isArray(series) ? series : []).forEach((row) => {
      if (!row || row.node_id === null || row.node_id === undefined) return;
      rows.set(String(row.node_id), row);
    });
    return new Map((Array.isArray(features) ? features : []).map((feature) => {
      const nodeId = feature && feature.properties && (feature.properties.id_nodo || feature.properties.node_id);
      return [String(nodeId || ''), rows.get(String(nodeId || '')) || null];
    }));
  }

  function resolveMetric(rows, requested) {
    if (requested && METRICS[requested]) {
      if (metricConfig(requested).categorical || rows.some((row) => metricValue(row, requested) !== null)) return requested;
    }
    if (requested === 'anomaly_pct' && rows.some((row) => Object.prototype.hasOwnProperty.call(row, 'anomaly_pct'))) {
      return requested;
    }
    for (const candidate of ['classification', 'anomaly_pct', 'anomaly', 'percentile', 'value_mm']) {
      if (rows.some((row) => metricValue(row, candidate) !== null)) return candidate;
    }
    return requested && METRICS[requested] ? requested : DEFAULT_METRIC;
  }

  function scaleFor(rows, metric) {
    const config = SCALE_CONFIG[metric] || {};
    const values = (Array.isArray(rows) ? rows : [])
      .map((row) => metricValue(row, metric))
      .filter((value) => value !== null);
    if (!values.length) return { min: null, max: null, count: 0, configured: false };
    if (Number.isFinite(config.min) && Number.isFinite(config.max)) {
      return { min: config.min, max: config.max, count: values.length, configured: true };
    }
    if (config.diverging) {
      const extent = Math.max(Math.abs(Math.min(...values)), Math.abs(Math.max(...values)), 1);
      return { min: -extent, max: extent, count: values.length, configured: false };
    }
    return { min: Math.min(...values), max: Math.max(...values), count: values.length, configured: false };
  }

  function colorForValue(value, scale, metric) {
    if (metricConfig(metric || state.metric).categorical) return classInfo(value).color;
    if (!finite(value) || !scale || scale.min === null || scale.max === null) return MISSING_COLOR;
    const span = scale.max - scale.min;
    const ratio = span === 0 ? 0.5 : Math.max(0, Math.min(1, (Number(value) - scale.min) / span));
    const config = SCALE_CONFIG[metric || state.metric] || {};
    // Divergente: rojo (déficit) - gris - azul (exceso). Secuencial: gris claro - azul profundo.
    const start = config.diverging ? [220, 38, 38] : [235, 240, 240];
    const end = [5, 80, 155];
    const middle = config.diverging ? [235, 240, 240] : null;
    const mix = (from, to, t) => from.map((channel, index) => Math.round(channel + ((to[index] - channel) * t)));
    const channels = middle
      ? (ratio < 0.5 ? mix(start, middle, ratio * 2) : mix(middle, end, (ratio - 0.5) * 2))
      : mix(start, end, ratio);
    return `rgb(${channels[0]} ${channels[1]} ${channels[2]})`;
  }

  function currentRows() {
    return Array.from(state.rowsByNodeId.values()).filter(Boolean);
  }

  let cachedScaleKey = '';
  let cachedScaleValue = null;

  function currentScale() {
    if (metricConfig(state.metric).categorical) return null;
    const key = `${state.mode}|${state.level}|${state.date}|${state.windowDays}|${state.forecastHorizon}|${state.metric}|${state.rowsByNodeId.size}`;
    if (key !== cachedScaleKey) {
      cachedScaleKey = key;
      cachedScaleValue = scaleFor(currentRows(), state.metric);
    }
    return cachedScaleValue;
  }

  function styleFor(feature, baseStyle) {
    const props = feature && feature.properties ? feature.properties : {};
    const row = state.rowsByNodeId.get(String(props.id_nodo || props.node_id || '')) || null;
    const value = metricValue(row, state.metric);
    const scale = currentScale();
    const known = value !== null && !(metricConfig(state.metric).categorical && !CLASSES[value]);
    return {
      ...baseStyle,
      fillColor: colorForValue(value, scale, state.metric),
      fillOpacity: row && known ? 0.74 : 0.5
    };
  }

  function selectedRows() { return currentRows(); }

  function numberFmt(value, digits) {
    return new Intl.NumberFormat('es-PE', { maximumFractionDigits: digits }).format(Number(value));
  }

  function legendFor(level) {
    const rows = currentRows();
    const isForecast = state.mode === 'forecast';
    const payload = (isForecast ? state.forecastPayload : state.payload) || {};
    const total = rows.length;
    const measured = rows.filter((row) => row.value_mm !== null && row.value_mm !== undefined).length;
    const product = isForecast
      ? (payload.model_name || null)
      : (payload.nodos && payload.nodos.length ? payload.nodos[0].product : null);
    const baselineProduct = isForecast
      ? (payload.baseline_product || null)
      : (payload.nodos && payload.nodos.length ? payload.nodos[0].baseline_product : null);
    const comparable = isForecast ? !payload.mixed_product : (!product || !baselineProduct || product === baselineProduct);
    const title = isForecast
      ? `Pronóstico ${metricLabel(state.metric)} · ${levelLabel(level)} · +${state.forecastHorizon} día${state.forecastHorizon === 1 ? '' : 's'}`
      : `${metricLabel(state.metric)} · ${levelLabel(level)} · ${state.windowDays} día${state.windowDays === 1 ? '' : 's'}`;
    let swatches;
    if (metricConfig(state.metric).categorical) {
      const present = new Set(rows.map((row) => row.classification || 'sin_dato'));
      swatches = Object.entries(CLASSES)
        .filter(([key]) => present.has(key) || ['lluvia_intensa', 'normal', 'sequia_severa'].includes(key))
        .map(([key, info]) => ({ kind: 'fill', color: info.color, label: info.label }));
    } else {
      const scale = scaleFor(rows, state.metric);
      swatches = scale.count
        ? [0, 0.25, 0.5, 0.75, 1].map((ratio) => {
          const value = scale.min + ((scale.max - scale.min) * ratio);
          return { kind: 'fill', color: colorForValue(value, scale, state.metric), label: `${numberFmt(value, 2)} ${metricUnit(state.metric)}` };
        })
        : [];
      swatches.push({ kind: 'fill', color: MISSING_COLOR, label: 'Sin dato / sin fila publicada' });
    }
    const status = state.loading
      ? 'Consultando filas preagregadas…'
      : state.error
        ? `Error de consulta: ${state.error}`
        : total
          ? `${measured}/${total} nodos con dato; gris = sin dato (no equivale a cero).`
          : (state.message || 'Sin filas publicadas para esta fecha; no equivale a cero.');
    if (isForecast) {
      const firstRow = rows.find((r) => r && r.target_date);
      const targetDate = firstRow ? firstRow.target_date : 'sin fecha';
      const issue = [payload.issue_date, payload.issue_cycle].filter(Boolean).join(' ') || 'sin emisión';
      return {
        name: title,
        swatches,
        note: `Pronóstico +${state.forecastHorizon}d · fecha objetivo ${targetDate} (emisión ${issue}). ${status}`,
        source: `Modelo: ${product || 'sin modelo'} · corte observado ${payload.observed_cutoff_date || 'sin dato'} · ` +
          `histórico: ${baselineProduct || 'sin dato'} · ${payload.mixed_product ? 'referencia cruzada vs. CPC' : 'misma base'}.`
      };
    }
    return {
      name: title,
      swatches,
      note: `${metricLabel(state.metric)} · fecha observada ${payload.fecha || state.date}. ${status}`,
      source: `Producto: ${product || 'sin producto publicado'} · histórico: ${baselineProduct || 'sin dato'} · ` +
        `${comparable ? 'mismo producto (comparable)' : 'producto distinto: comparabilidad no calibrada'} · ` +
        `ventana ±7 días, acumulado de ${state.windowDays} día(s) · umbrales SPI empírico ±1,0/1,5/2,0.`
    };
  }

  function rowForWindow(node, windowDays) {
    const w = node && node.windows ? node.windows[String(windowDays)] : null;
    return w ? {
      ...w, node_id: node.node_id, parent_node_id: node.parent_node_id, estado: node.estado, poblacion: node.poblacion,
      inversiones: node.inversiones || null, product: node.product, baseline_product: node.baseline_product,
      observed_date: state.payload ? state.payload.fecha : null,
      is_forecast: false
    } : null;
  }

  function rowForForecastHorizon(item, horizonDays) {
    const h = item && item.horizons ? item.horizons[String(horizonDays)] : null;
    if (!h) return null;
    const fp = state.forecastPayload || {};
    return {
      ...h,
      node_id: item.node_id,
      parent_node_id: item.parent_node_id,
      area_km2: item.area_km2,
      estado: h.classification || 'sin_dato',
      model_name: fp.model_name || null,
      issue_date: fp.issue_date || null,
      issue_cycle: fp.issue_cycle || null,
      observed_cutoff_date: fp.observed_cutoff_date || null,
      baseline_product: fp.baseline_product || null,
      is_forecast: true
    };
  }

  function rebuildRows() {
    state.rowsByNodeId = new Map();
    if (state.mode === 'forecast') {
      state.forecastNodes.forEach((item, id) => {
        const row = rowForForecastHorizon(item, state.forecastHorizon);
        if (row) state.rowsByNodeId.set(id, row);
      });
    } else {
      state.nodes.forEach((node, id) => {
        const row = rowForWindow(node, state.windowDays);
        if (row) state.rowsByNodeId.set(id, row);
      });
    }
    state.metric = resolveMetric(currentRows(), state.metric);
  }

  function setRows(payload, level) {
    state.payload = payload || null;
    state.level = level || state.level;
    state.nodes = new Map((payload && Array.isArray(payload.nodos) ? payload.nodos : [])
      .filter((node) => node && node.node_id !== null && node.node_id !== undefined)
      .map((node) => [String(node.node_id), node]));
    state.message = payload && payload.mensaje ? payload.mensaje : null;
    if (payload && payload.fecha && state.date === DEFAULT_DATE) state.resolvedDate = payload.fecha;
    state.error = null;
    state.loading = false;
    rebuildRows();
    return state.rowsByNodeId;
  }

  function setForecastRows(payload, level) {
    state.forecastPayload = payload || null;
    state.level = level || state.level;
    state.forecastNodes = new Map((payload && Array.isArray(payload.items) ? payload.items : [])
      .filter((item) => item && item.node_id !== null && item.node_id !== undefined)
      .map((item) => [String(item.node_id), item]));
    state.message = payload && payload.mensaje ? payload.mensaje : null;
    state.error = null;
    state.loading = false;
    rebuildRows();
    return state.rowsByNodeId;
  }

  function setError(error) {
    state.payload = null;
    state.forecastPayload = null;
    state.nodes = new Map();
    state.forecastNodes = new Map();
    state.rowsByNodeId = new Map();
    state.error = error ? String(error.message || error) : 'No se pudo consultar lluvia.';
    state.loading = false;
  }

  function setMode(mode) {
    const next = mode === 'forecast' ? 'forecast' : 'observed';
    state.mode = next;
    rebuildRows();
  }

  function setForecastHorizon(days) {
    const value = Number(days);
    if (FORECAST_HORIZONS.includes(value)) {
      state.forecastHorizon = value;
      rebuildRows();
    }
  }

  function setMetric(metric) { if (METRICS[metric]) state.metric = metric; }

  function setWindow(days) {
    const value = Number(days);
    if (WINDOWS.includes(value)) {
      state.windowDays = value;
      rebuildRows();
    }
  }

  function setScale(metric, bounds) {
    if (!METRICS[metric] || METRICS[metric].categorical) return;
    if (!bounds) { SCALE_CONFIG[metric] = { ...DEFAULT_SCALE_CONFIG[metric] }; return; }
    const min = Number(bounds.min);
    const max = Number(bounds.max);
    if (!Number.isFinite(min) || !Number.isFinite(max) || min >= max) throw new Error('Escala de lluvia inválida.');
    SCALE_CONFIG[metric] = { min, max, diverging: Boolean(bounds.diverging) };
  }

  function setDate(date) {
    const text = String(date || '');
    if (text === DEFAULT_DATE || /^\d{4}-\d{2}-\d{2}$/.test(text)) {
      state.date = text;
      state.resolvedDate = null;
    }
  }

  function setParent(parentId) { state.parentId = String(parentId || ''); }
  function setEnabled(enabled) { state.enabled = Boolean(enabled); }
  function getRow(nodeId) { return state.rowsByNodeId.get(String(nodeId || '')) || null; }
  function getNode(nodeId) { return state.nodes.get(String(nodeId || '')) || null; }

  function monitorUrl(level, extra) {
    const params = new URLSearchParams({ nivel: level, fecha: state.date, limite: '5000' });
    Object.entries(extra || {}).forEach(([key, value]) => {
      if (value !== null && value !== undefined && value !== '') params.set(key, String(value));
    });
    return `/api/olmoearth/metrics/rainfall/monitor/?${params.toString()}`;
  }

  function forecastUrl(level, extra) {
    const params = new URLSearchParams({ level, limite: '5000' });
    Object.entries(extra || {}).forEach(([key, value]) => {
      if (value !== null && value !== undefined && value !== '') params.set(key, String(value));
    });
    return `/api/v1/olmoearth/metrics/rainfall/forecast/?${params.toString()}`;
  }

  async function fetchForecastBatch(level, apiFetch) {
    if (!level || !apiFetch) throw new Error('No hay nivel T2 o cliente API para pronóstico.');
    state.level = level;
    state.loading = true;
    state.error = null;
    if (level === 't2-n2' && !state.parentId) {
      setForecastRows({ items: [], mensaje: 'Elija un N1 para ver el pronóstico de sus N2.' }, level);
      return state.forecastPayload;
    }
    const extra = level === 't2-n2' ? { ancestro: state.parentId } : {};
    const payload = await apiFetch(forecastUrl(level, extra), {
      key: `t2-rain-forecast-${level}-${state.parentId}`,
      ttl: 300000
    });
    setForecastRows(payload, level);
    return payload;
  }

  async function fetchBatch(level, apiFetch) {
    if (!level || !apiFetch) throw new Error('No hay nivel T2 o cliente API para lluvia.');
    if (state.mode === 'forecast') return fetchForecastBatch(level, apiFetch);
    state.level = level;
    state.loading = true;
    state.error = null;
    // N2 son ~50 mil: solo se piden los de un ancestro (el N1 elegido), nunca todos.
    if (level === 't2-n2' && !state.parentId) {
      setRows({ nodos: [], mensaje: 'Elija un N1 para ver la lluvia de sus N2.' }, level);
      return state.payload;
    }
    const extra = level === 't2-n2' ? { ancestro: state.parentId } : {};
    const payload = await apiFetch(monitorUrl(level, extra), {
      key: `t2-rain-monitor-${level}-${state.date}-${state.parentId}`,
      ttl: 300000
    });
    setRows(payload, level);
    return payload;
  }

  /** Nodos en alerta (lluvia intensa o sequía) de cualquier nivel, ordenados por gravedad y población. */
  async function fetchAlerts(level, apiFetch, extra) {
    return apiFetch(monitorUrl(level, { estado: 'alerta', limite: 15, ...(extra || {}) }), {
      key: `t2-rain-alerts-${level}-${state.date}-${JSON.stringify(extra || {})}`,
      ttl: 300000
    });
  }

  function alertsSummary(payload) {
    const nodes = payload && Array.isArray(payload.nodos) ? payload.nodos : [];
    const resumen = payload && payload.resumen ? payload.resumen : {};
    const byState = resumen.por_estado || {};
    const inAlert = Object.entries(byState).filter(([key]) => (classInfo(key).severity || 0) > 0 && CLASSES[key]);
    return {
      date: payload && payload.fecha,
      total: resumen.nodos || 0,
      nodesInAlert: inAlert.reduce((sum, [, v]) => sum + (v.nodos || 0), 0),
      populationInAlert: resumen.poblacion_en_alerta || 0,
      populationTotal: resumen.poblacion_total || 0,
      byState,
      top: nodes
    };
  }

  function forecastAlertsSummary() {
    const rows = currentRows();
    const alerts = rows
      .filter((r) => (classInfo(r.classification).severity || 0) > 0 || (finite(r.ratio) && Number(r.ratio) >= 1.5))
      .sort((a, b) => {
        const sevDiff = (classInfo(b.classification).severity || 0) - (classInfo(a.classification).severity || 0);
        if (sevDiff !== 0) return sevDiff;
        return (Number(b.value_mm) || 0) - (Number(a.value_mm) || 0);
      });
    return {
      total: rows.length,
      nodesInAlert: alerts.length,
      top: alerts
    };
  }

  window.OlmoRainfall = {
    DEFAULT_DATE,
    DEFAULT_METRIC,
    DEFAULT_WINDOW,
    DEFAULT_MODE,
    DEFAULT_FORECAST_HORIZON,
    WINDOWS,
    FORECAST_HORIZONS,
    MAP_LEVELS,
    METRICS,
    CLASSES,
    MISSING_COLOR,
    state,
    finite,
    metricValue,
    metricLabel,
    metricUnit,
    levelLabel,
    isMapLevel,
    classInfo,
    joinByNodeId,
    resolveMetric,
    scaleFor,
    colorForValue,
    styleFor,
    legendFor,
    setRows,
    setForecastRows,
    setError,
    setMode,
    setForecastHorizon,
    setMetric,
    setWindow,
    setScale,
    SCALE_CONFIG,
    setDate,
    setParent,
    setEnabled,
    getState: () => ({ ...state }),
    getRow,
    getNode,
    monitorUrl,
    forecastUrl,
    fetchBatch,
    fetchForecastBatch,
    fetchAlerts,
    alertsSummary,
    forecastAlertsSummary,
    selectedRows
  };
})(window);
