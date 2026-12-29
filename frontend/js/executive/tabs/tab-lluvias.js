/**
 * Tab 3 · Lluvias · monitoreo hidrometeorológico 1/7/15/30d y empalme con pronóstico +1..+15d.
 * Version: 20261116-01
 */
(function (window) {
  'use strict';

  if (!window.OlmoTabRegistry || !window.OlmoExecutiveContext) return;

  var registry = window.OlmoTabRegistry;
  var executive = window.OlmoExecutiveContext;
  var core = window.OlmoCore || {};
  var activeRenderSeq = 0;
  var selectedLevel = 't2-n1';
  var searchQuery = '';
  var stateFilter = 'all';
  var PAGE_SIZE = 20;
  var currentPage = 1;
  var lastScopeKey = '';

  var finite = executive.isFiniteNum;
  var number = function (val) { return executive.fmtNumber(val, 0); };
  var fmtDec = function (val, d) {
    return (core && typeof core.fmtDec === 'function')
      ? core.fmtDec(val, d != null ? d : 1)
      : executive.fmtNumber(val, d != null ? d : 1);
  };
  var SEVERITY_META = executive.RAIN_SEVERITY_META;
  var RAIN_CLASSES = (core && core.RAINFALL_CLASSES) || {};

  function isRainExcessState(estado) {
    return estado === 'lluvia_extrema' || estado === 'lluvia_intensa' || estado === 'humedo';
  }

  function isDroughtState(estado) {
    return estado === 'sequia_extrema' || estado === 'sequia_severa' || estado === 'sequia_moderada';
  }

  function decouplingTag(node) {
    var wins = (node && node.windows) || {};
    var z7 = wins['7'] && finite(wins['7'].zscore) ? Number(wins['7'].zscore) : null;
    var z30 = wins['30'] && finite(wins['30'].zscore) ? Number(wins['30'].zscore) : null;
    if (z7 === null || z30 === null) return null;
    if (Math.abs(z7) >= 1.5 && Math.abs(z30) < 1.0) return { label: 'Evento súbito 7d', cls: 'is-sudden' };
    if (Math.abs(z7) >= 1.5 && Math.abs(z30) >= 1.5 && (z7 * z30) > 0) return { label: 'Estrés persistente', cls: 'is-persistent' };
    if (Math.abs(z30) >= 1.5 && Math.abs(z7) < 1.0) return { label: 'Acumulado 30d', cls: 'is-accum' };
    return null;
  }

  function peakWindowMetric(node) {
    var wins = (node && node.windows) || {};
    var best = null;
    ['1', '7', '15', '30'].forEach(function (w) {
      var obj = wins[w];
      if (!obj || !finite(obj.zscore)) return;
      var absZ = Math.abs(Number(obj.zscore));
      if (!best || absZ > best.absZ) {
        best = {
          window: w,
          zscore: Number(obj.zscore),
          absZ: absZ,
          percentile: finite(obj.percentile) ? Number(obj.percentile) : null,
          classification: obj.classification || node.estado || 'sin_dato'
        };
      }
    });
    return best;
  }

  function rainClassInfo(clsKey) {
    var key = String(clsKey || 'sin_dato');
    var entry = RAIN_CLASSES[key] || RAIN_CLASSES.sin_dato || { label: key, mapColor: '#C6CBCB' };
    return {
      label: entry.execLabel || entry.label || key,
      color: entry.mapColor || '#C6CBCB'
    };
  }

  var forecastAlertInfo = executive.forecastAlertInfo;

  function effectiveAlertState(node) {
    if (node && node.fcstAlert && node.fcstAlert.isAlert && node.fcstAlert.peakState) {
      return node.fcstAlert.peakState;
    }
    return (node && node.estado) || 'sin_dato';
  }

  function isNormalMonitoredNode(node) {
    if (!node || node.isAlertNode) return false;
    var state = effectiveAlertState(node);
    return state !== 'sin_dato' && state !== 'no_calculable';
  }

  function isHighForecastHorizon(h) {
    if (!h) return false;
    var cls = String(h.classification || '');
    if (cls === 'lluvia_extrema' || cls === 'lluvia_intensa') return true;
    return finite(h.ratio) && Number(h.ratio) >= 1.5;
  }

  function isCombinedAlert(node, fcstItem) {
    if (!node || !fcstItem || !fcstItem.horizons) return false;
    var obsEstado = node.obsEstado || node.estado;
    var obsSeveridad = node.obsSeveridad != null ? Number(node.obsSeveridad) : Number(node.severidad || 0);
    var obsAlert = obsSeveridad > 0 || (
      obsEstado && obsEstado !== 'normal' && obsEstado !== 'estacion_seca' && obsEstado !== 'sin_dato' && obsEstado !== 'no_calculable'
    );
    if (!obsAlert) return false;
    return ['1', '3', '7', '15'].some(function (k) {
      return isHighForecastHorizon(fcstItem.horizons[k]);
    });
  }

  function nodePriorityScore(node, fcstItem) {
    var fcstAlert = (node && node.fcstAlert) || forecastAlertInfo(fcstItem);
    var isAlert = Boolean((node && node.isAlertNode) || (fcstAlert && fcstAlert.isAlert) || (node && Number(node.severidad || 0) > 0));
    var state = (fcstAlert && fcstAlert.isAlert) ? fcstAlert.peakState : ((node && node.estado) || 'sin_dato');
    var meta = SEVERITY_META[state] || { weight: 0 };
    var alertTier = isAlert ? 10000 : 0;
    var combinedBonus = isCombinedAlert(node, fcstItem) ? 5000 : 0;
    var hasKnownStateBonus = (!isAlert && state !== 'sin_dato' && state !== 'no_calculable') ? 50 : 0;
    var fcstRatioBonus = (fcstAlert && finite(fcstAlert.peakRatio)) ? Math.min(25, Number(fcstAlert.peakRatio) * 5) : 0;
    var fcstMmBonus = (fcstAlert && finite(fcstAlert.peakMm)) ? Math.min(15, Number(fcstAlert.peakMm) / 10) : 0;
    var peak = peakWindowMetric(node);
    var spiBonus = peak ? Math.min(15, peak.absZ * 4) : 0;
    var popBonus = finite(node && node.poblacion) ? Math.min(20, Number(node.poblacion) / 5000) : 0;
    return alertTier + combinedBonus + (meta.weight || 0) * 100 + hasKnownStateBonus + fcstRatioBonus + fcstMmBonus + spiBonus + popBonus;
  }

  function severityBadge(estado) {
    return executive.rainSeverityBadgeHtml(estado, true);
  }

  function windowChip(winDays, winObj) {
    if (!winObj) return '<span class="lluvias-win-chip">' + winDays + 'd: Sin dato</span>';
    var mm = finite(winObj.value_mm) ? fmtDec(winObj.value_mm, 1) + ' mm' : null;
    var anom = finite(winObj.anomaly_pct) ? (Number(winObj.anomaly_pct) >= 0 ? '+' : '') + Math.round(Number(winObj.anomaly_pct)) + '%' : null;
    var cls = winObj.classification && SEVERITY_META[winObj.classification] ? SEVERITY_META[winObj.classification].label : null;
    var detail = [mm, anom].filter(Boolean).join(' · ') || cls || 'Sin dato';
    return '<span class="lluvias-win-chip" title="' + executive.escapeHtml(cls || '') + '"><strong>' + winDays + 'd:</strong> ' + executive.escapeHtml(detail) + '</span>';
  }

  function forecastChip(hDays, hObj) {
    if (!hObj) return '<span class="exec-forecast-chip is-missing">+' + hDays + 'd: Sin dato</span>';
    var mm = finite(hObj.value_mm) ? fmtDec(hObj.value_mm, 1) + ' mm' : 'Sin dato';
    var ratioTxt = finite(hObj.ratio) ? fmtDec(hObj.ratio, 1) + 'x' : null;
    var clsInfo = rainClassInfo(hObj.classification);
    var detail = [mm, ratioTxt].filter(Boolean).join(' · ');
    return '<span class="exec-forecast-chip" title="' + executive.escapeHtml(clsInfo.label + (hObj.target_date ? ' (' + hObj.target_date + ')' : '')) + '">' +
      '<i class="rainfall-dot" style="background:' + executive.escapeHtml(clsInfo.color) + '"></i>' +
      '<strong>+' + hDays + 'd:</strong> ' + executive.escapeHtml(detail) +
      '</span>';
  }

  function resolveN15Parent(snapshot) {
    if (!snapshot) return '';
    if (snapshot.view === 't2-n1_5' && snapshot.t2NodeId) return snapshot.t2NodeId;
    if (snapshot.view === 't2-n2') {
      if (snapshot.t2ParentView === 't2-n1_5' && snapshot.t2Parent) return snapshot.t2Parent;
      if (snapshot.t2NodeId && snapshot.t2NodeId.indexOf('.') > 0) {
        return snapshot.t2NodeId.slice(0, snapshot.t2NodeId.lastIndexOf('.'));
      }
    }
    return '';
  }

  function resolveN1Parent(snapshot) {
    if (!snapshot) return '';
    if (snapshot.view === 't2-n1' && snapshot.t2NodeId) return snapshot.t2NodeId;
    if (snapshot.t2ParentView === 't2-n1' && snapshot.t2Parent) return snapshot.t2Parent;
    var n15 = resolveN15Parent(snapshot);
    if (n15 && n15.indexOf('.') > 0) return n15.slice(0, n15.lastIndexOf('.'));
    return '';
  }

  function nodeShortLabel(id, lookup) {
    var cleanId = String(id || '').trim();
    if (!cleanId) return 'Sin dato';
    var meta = lookup && lookup.get(cleanId);
    var nombre = meta && meta.nombre && meta.nombre !== cleanId ? meta.nombre : '';
    if (nombre) return nombre + ' (' + cleanId + ')';
    if (executive.zoneDisplayLabel) return executive.zoneDisplayLabel(cleanId, 'Nodo');
    return 'Nodo ' + cleanId;
  }

  function filterItemsByScope(items, lookup, hasScopeFilter, snapshot, level) {
    var list = Array.isArray(items) ? items : [];
    var nodeFilterId = snapshot && (snapshot.t2NodeId || snapshot.t2Parent);
    var n15Parent = resolveN15Parent(snapshot);
    var n1Parent = resolveN1Parent(snapshot);
    return list.filter(function (item) {
      var id = String(item.node_id || '');
      if (nodeFilterId) {
        if (snapshot.view === 't2-n2' && snapshot.t2NodeId) {
          if (level === 't2-n2') return id === snapshot.t2NodeId;
          if (level === 't2-n1_5') return n15Parent ? id === n15Parent : false;
          if (level === 't2-n1') return n1Parent ? id === n1Parent : false;
        }
        if (snapshot.view === 't2-n1_5') {
          if (level === 't2-n2') return String(item.parent_node_id || '') === nodeFilterId || id.indexOf(nodeFilterId + '.') === 0;
          if (level === 't2-n1_5') return id === nodeFilterId;
          return n1Parent ? id === n1Parent : false;
        }
        if (snapshot.view === 't2-n1' || (snapshot.view === 't2-n2' && snapshot.t2ParentView === 't2-n1')) {
          if (level === 't2-n1') return id === (n1Parent || nodeFilterId);
          return String(item.parent_node_id || '') === (n1Parent || nodeFilterId) || id.indexOf((n1Parent || nodeFilterId) + '.') === 0;
        }
      }
      if (!hasScopeFilter) return true;
      return lookup.has(id);
    });
  }

  function filterForecastItems(payload, lookup, hasScopeFilter, snapshot, level) {
    return filterItemsByScope(payload && payload.items, lookup, hasScopeFilter, snapshot, level);
  }

  function resolveDirectForecastSpec(snapshot) {
    var snap = snapshot || {};
    var nodeFilterId = snap.t2NodeId || snap.t2Parent || '';
    if (nodeFilterId) {
      if (snap.view === 't2-n2' && snap.t2NodeId) {
        return {
          level: 't2-n2',
          node_id: snap.t2NodeId,
          scopeDesc: executive.zoneDisplayLabel ? executive.zoneDisplayLabel(snap.t2NodeId, 'Subzona N2') : ('Subzona N2 ' + snap.t2NodeId),
          needsExtraFetch: false
        };
      }
      if (snap.view === 't2-n1_5' || (snap.view === 't2-n2' && snap.t2ParentView === 't2-n1_5')) {
        return {
          level: 't2-n1_5',
          node_id: nodeFilterId,
          scopeDesc: executive.zoneDisplayLabel ? executive.zoneDisplayLabel(nodeFilterId, 'Subzona N1.5') : ('Subzona N1.5 ' + nodeFilterId),
          needsExtraFetch: false
        };
      }
      if (snap.view === 't2-n1' || (snap.view === 't2-n2' && snap.t2ParentView === 't2-n1')) {
        return {
          level: 't2-n1',
          node_id: nodeFilterId,
          scopeDesc: executive.zoneDisplayLabel ? executive.zoneDisplayLabel(nodeFilterId, 'Zona N1') : ('Zona N1 ' + nodeFilterId),
          needsExtraFetch: false
        };
      }
    }
    if (snap.department) {
      return {
        level: 't2-region',
        node_id: snap.department,
        scopeDesc: 'Región ' + executive.scopeLabel(snap),
        needsExtraFetch: true
      };
    }
    if (snap.macro) {
      return {
        level: 't2-macro',
        node_id: snap.macro,
        scopeDesc: executive.scopeLabel(snap),
        needsExtraFetch: true
      };
    }
    return {
      level: 't2-nacional',
      node_id: '',
      scopeDesc: 'Nacional (Perú)',
      needsExtraFetch: true
    };
  }

  function buildForecastSeries(items, snapshot, options) {
    if (!items || !items.length) return null;
    var opts = options || {};
    var isDirect = Boolean(opts.isDirect);
    var singleNode = items.length === 1 ? items[0] : null;
    var obsKeys = ['15', '7', '1'];
    var fcstKeys = ['1', '3', '7', '15'];
    function pickOrWeightedAvg(getter) {
      if (isDirect && singleNode) {
        var directVal = getter(singleNode);
        return finite(directVal) ? Number(directVal) : null;
      }
      var sumW = 0;
      var sumVal = 0;
      var count = 0;
      var sumPlain = 0;
      items.forEach(function (it) {
        var val = getter(it);
        if (!finite(val)) return;
        var v = Number(val);
        var w = finite(it.area_km2) && Number(it.area_km2) > 0 ? Number(it.area_km2) : 0;
        if (w > 0) {
          sumVal += v * w;
          sumW += w;
        }
        sumPlain += v;
        count += 1;
      });
      if (!count) return null;
      return sumW > 0 ? (sumVal / sumW) : (sumPlain / count);
    }

    var points = [];
    obsKeys.forEach(function (k) {
      var mm = pickOrWeightedAvg(function (it) { return it.observed_recent && it.observed_recent[k] && it.observed_recent[k].value_mm; });
      var base = pickOrWeightedAvg(function (it) {
        var o = it.observed_recent && it.observed_recent[k];
        if (!o) return null;
        if (finite(o.baseline)) return Number(o.baseline);
        if (finite(o.value_mm) && finite(o.ratio) && Number(o.ratio) > 0) return Number(o.value_mm) / Number(o.ratio);
        return null;
      });
      var ratio = pickOrWeightedAvg(function (it) { return it.observed_recent && it.observed_recent[k] && it.observed_recent[k].ratio; });
      if (!finite(ratio) && finite(mm) && finite(base) && base > 0) ratio = mm / base;
      points.push({ key: '-' + k + 'd', label: 'Obs ' + k + 'd', kind: 'obs', value_mm: mm, baseline_mm: base, ratio: ratio });
    });
    fcstKeys.forEach(function (k) {
      var mm = pickOrWeightedAvg(function (it) { return it.horizons && it.horizons[k] && it.horizons[k].value_mm; });
      var base = pickOrWeightedAvg(function (it) {
        var h = it.horizons && it.horizons[k];
        if (!h) return null;
        if (finite(h.baseline)) return Number(h.baseline);
        if (finite(h.value_mm) && finite(h.ratio) && Number(h.ratio) > 0) return Number(h.value_mm) / Number(h.ratio);
        return null;
      });
      var ratio = pickOrWeightedAvg(function (it) { return it.horizons && it.horizons[k] && it.horizons[k].ratio; });
      if (!finite(ratio) && finite(mm) && finite(base) && base > 0) ratio = mm / base;
      points.push({ key: '+' + k + 'd', label: 'Pron +' + k + 'd', kind: 'fcst', value_mm: mm, baseline_mm: base, ratio: ratio });
    });
    var hasAny = points.some(function (p) { return finite(p.value_mm); });
    if (!hasAny) return null;
    var scopeTitle;
    if (isDirect && opts.scopeDesc) {
      scopeTitle = 'Cálculo directo del nivel (Ámbito ' + opts.scopeDesc + ')';
    } else if (singleNode) {
      scopeTitle = 'Cálculo directo del nivel (Ámbito Nodo ' + singleNode.node_id + ')';
    } else {
      scopeTitle = 'Promedio ponderado por área (' + number(items.length) + ' nodos · ' + executive.scopeLabel(snapshot) + ')';
    }
    return { points: points, scopeTitle: scopeTitle };
  }

  function renderForecastSpliceCard(forecastPayload, scopedItems, snapshot, seriesOptions) {
    if (!forecastPayload || forecastPayload.available === false || !scopedItems.length) {
      return '<article class="exec-bento-card exec-forecast-card">' +
        '<div class="exec-forecast-head">' +
        '<div><h3>Empalme Observado → Pronóstico</h3><p class="exec-forecast-sub">Sin pronóstico publicado para este ámbito.</p></div>' +
        '<span class="exec-forecast-pill is-missing">Sin pronóstico</span>' +
        '</div></article>';
    }

    var cutoff = forecastPayload.observed_cutoff_date || 'Sin fecha';
    var model = forecastPayload.model_name || 'Modelo';
    var issue = [forecastPayload.issue_date, forecastPayload.issue_cycle].filter(Boolean).join(' ');
    var mixedNote = forecastPayload.mixed_product
      ? '<span class="exec-forecast-mixed-badge" title="Observado/Pronóstico comparado contra climatología CPC">Referencia climatológica cruzada vs. CPC</span>'
      : '';

    var series = buildForecastSeries(scopedItems, snapshot, seriesOptions);
    var svgHtml = '';
    var stripHtml = '';
    if (series) {
      var W = 720;
      var H = 205;
      var padL = 44;
      var padR = 20;
      var padT = 26;
      var padB = 34;
      var plotW = W - padL - padR;
      var plotH = H - padT - padB;
      var maxVal = series.points.reduce(function (m, p) {
        var next = m;
        if (finite(p.value_mm)) next = Math.max(next, Number(p.value_mm));
        if (finite(p.baseline_mm)) next = Math.max(next, Number(p.baseline_mm));
        return next;
      }, 1);
      var yMax = Math.max(5, Math.ceil(maxVal * 1.18));
      var nPts = series.points.length;
      var slotW = plotW / nPts;
      var barW = Math.min(44, slotW * 0.52);
      var normBarW = barW + 10;
      var cutoffX = padL + slotW * 3;
      var hasBaseline = series.points.some(function (p) { return finite(p.baseline_mm); });

      var normalBars = '';
      var barsAndDots = '';
      var obsLinePts = [];
      var fcstLinePts = [];

      series.points.forEach(function (pt, idx) {
        var cx = padL + slotW * idx + slotW / 2;
        var val = finite(pt.value_mm) ? Number(pt.value_mm) : null;
        var baseVal = finite(pt.baseline_mm) ? Number(pt.baseline_mm) : null;
        var y = val !== null ? (padT + plotH - (val / yMax) * plotH) : (padT + plotH);
        var h = val !== null ? Math.max(2, (padT + plotH) - y) : 0;
        var isObs = pt.kind === 'obs';
        var tip = pt.label + ': ' + (val !== null ? fmtDec(val, 1) + ' mm' : 'Sin dato') +
          (baseVal !== null ? ' · Normal histórica: ' + fmtDec(baseVal, 1) + ' mm' : '') +
          (finite(pt.ratio) ? ' (' + fmtDec(pt.ratio, 1) + 'x)' : '');

        if (baseVal !== null) {
          var baseY = padT + plotH - (baseVal / yMax) * plotH;
          var baseH = Math.max(2, (padT + plotH) - baseY);
          normalBars += '<g class="exec-forecast-normal-group">' +
            '<title>Normal histórica (' + executive.escapeHtml(pt.key) + '): ' + executive.escapeHtml(fmtDec(baseVal, 1)) + ' mm</title>' +
            '<rect x="' + (cx - normBarW / 2).toFixed(1) + '" y="' + baseY.toFixed(1) + '" width="' + normBarW.toFixed(1) + '" height="' + baseH.toFixed(1) + '" rx="4" class="exec-fcst-bar-normal"></rect>' +
            '<line x1="' + (cx - normBarW / 2).toFixed(1) + '" y1="' + baseY.toFixed(1) + '" x2="' + (cx + normBarW / 2).toFixed(1) + '" y2="' + baseY.toFixed(1) + '" class="exec-fcst-normal-cap"></line>' +
            '</g>';
        }

        if (val !== null) {
          if (isObs) obsLinePts.push(cx.toFixed(1) + ',' + y.toFixed(1));
          else fcstLinePts.push(cx.toFixed(1) + ',' + y.toFixed(1));
        }

        barsAndDots += '<g class="exec-forecast-bar-group">' +
          '<title>' + executive.escapeHtml(tip) + '</title>';
        if (val !== null) {
          barsAndDots += '<rect x="' + (cx - barW / 2).toFixed(1) + '" y="' + y.toFixed(1) + '" width="' + barW.toFixed(1) + '" height="' + h.toFixed(1) + '" rx="4" class="' + (isObs ? 'exec-fcst-bar-obs' : 'exec-fcst-bar-fcst') + '"></rect>' +
            '<circle cx="' + cx.toFixed(1) + '" cy="' + y.toFixed(1) + '" r="3.5" class="' + (isObs ? 'exec-fcst-dot-obs' : 'exec-fcst-dot-fcst') + '"></circle>' +
            '<text x="' + cx.toFixed(1) + '" y="' + Math.max(12, y - 6).toFixed(1) + '" text-anchor="middle" class="exec-fcst-val">' + executive.escapeHtml(fmtDec(val, 1)) + '</text>';
        } else {
          barsAndDots += '<text x="' + cx.toFixed(1) + '" y="' + (padT + plotH - 6).toFixed(1) + '" text-anchor="middle" class="exec-fcst-val is-muted">—</text>';
        }
        barsAndDots += '<text x="' + cx.toFixed(1) + '" y="' + (H - 10) + '" text-anchor="middle" class="exec-fcst-xlabel ' + (isObs ? 'is-obs' : 'is-fcst') + '">' + executive.escapeHtml(pt.key) + '</text></g>';
      });

      var bridgeLine = (obsLinePts.length && fcstLinePts.length)
        ? '<polyline points="' + obsLinePts[obsLinePts.length - 1] + ' ' + fcstLinePts[0] + '" class="exec-fcst-line-fcst"></polyline>'
        : '';

      svgHtml = '<div class="exec-forecast-svg-wrap">' +
        '<svg viewBox="0 0 ' + W + ' ' + H + '" class="exec-forecast-svg" role="img" aria-label="Gráfico continuo de precipitación observada, pronosticada y normal histórica">' +
        '<rect x="' + padL + '" y="' + padT + '" width="' + (cutoffX - padL).toFixed(1) + '" height="' + plotH + '" class="exec-fcst-zone-obs"></rect>' +
        '<rect x="' + cutoffX.toFixed(1) + '" y="' + padT + '" width="' + (padL + plotW - cutoffX).toFixed(1) + '" height="' + plotH + '" class="exec-fcst-zone-fcst"></rect>' +
        '<line x1="' + padL + '" y1="' + (padT + plotH) + '" x2="' + (padL + plotW) + '" y2="' + (padT + plotH) + '" class="exec-fcst-axis"></line>' +
        '<line x1="' + cutoffX.toFixed(1) + '" y1="' + (padT - 8) + '" x2="' + cutoffX.toFixed(1) + '" y2="' + (padT + plotH) + '" class="exec-fcst-cutoff"></line>' +
        '<text x="' + (padL + 6) + '" y="' + (padT + 12) + '" class="exec-fcst-zone-lbl is-obs">Pasado observado (mm)</text>' +
        '<text x="' + (cutoffX + 8).toFixed(1) + '" y="' + (padT + 12) + '" class="exec-fcst-zone-lbl is-fcst">Futuro pronosticado (mm)</text>' +
        '<text x="' + cutoffX.toFixed(1) + '" y="14" text-anchor="middle" class="exec-fcst-cutoff-lbl">Corte observado</text>' +
        '<text x="' + (padL - 6) + '" y="' + (padT + 4) + '" text-anchor="end" class="exec-fcst-y">' + executive.escapeHtml(fmtDec(yMax, 0)) + '</text>' +
        '<text x="' + (padL - 6) + '" y="' + (padT + plotH) + '" text-anchor="end" class="exec-fcst-y">0</text>' +
        normalBars +
        (obsLinePts.length > 1 ? '<polyline points="' + obsLinePts.join(' ') + '" class="exec-fcst-line-obs"></polyline>' : '') +
        bridgeLine +
        (fcstLinePts.length > 1 ? '<polyline points="' + fcstLinePts.join(' ') + '" class="exec-fcst-line-fcst"></polyline>' : '') +
        barsAndDots +
        '</svg></div>' +
        '<div class="exec-forecast-legend">' +
        '<span><i class="exec-fcst-swatch is-obs"></i>Observado (mm)</span>' +
        '<span><i class="exec-fcst-swatch is-fcst"></i>Pronóstico (mm)</span>' +
        (hasBaseline ? '<span><i class="exec-fcst-swatch is-normal"></i>Normal histórica CPC (ancla)</span>' : '') +
        '</div>';

      var fcstSummaryChips = series.points
        .filter(function (p) { return p.kind === 'fcst' && finite(p.value_mm); })
        .map(function (p) {
          var ratioStr = finite(p.ratio) ? ' · ' + fmtDec(p.ratio, 1) + 'x normal' : '';
          var baseStr = finite(p.baseline_mm) ? ' (normal ' + fmtDec(p.baseline_mm, 1) + ' mm)' : '';
          return '<span class="exec-forecast-chip"><strong>' + executive.escapeHtml(p.key) + ':</strong> ' +
            executive.escapeHtml(fmtDec(p.value_mm, 1) + ' mm' + ratioStr + baseStr) + '</span>';
        })
        .join('');
      if (fcstSummaryChips) {
        stripHtml = '<div class="exec-rain-fcst-summary">' + fcstSummaryChips + '</div>';
      }
    }

    return '<article class="exec-bento-card exec-forecast-card" data-exec-forecast-block>' +
      '<div class="exec-forecast-head">' +
      '<div>' +
      '<h3>Empalme Observado → Pronóstico</h3>' +
      '<p class="exec-forecast-sub">Último observado: <strong>' + executive.escapeHtml(cutoff) + '</strong> → Pronóstico: <strong>' + executive.escapeHtml(model + (issue ? ' ' + issue : '')) + '</strong>' + (series ? ' · ' + executive.escapeHtml(series.scopeTitle) : '') + '</p>' +
      '</div>' +
      '<div class="exec-forecast-badges">' + mixedNote + '</div>' +
      '</div>' +
      svgHtml +
      stripHtml +
      '</article>';
  }

  function buildFeatureLookup(layer) {
    var map = new Map();
    if (executive.cacheZoneNames && layer && layer.features) {
      executive.cacheZoneNames(layer.features);
    }
    ((layer && layer.features) || []).forEach(function (f) {
      var p = f.properties || {};
      var id = String(p.id_nodo || p.id || p.codigo || p.node_id || p.t2_id || f.id || '');
      if (!id) return;
      map.set(id, {
        id: id,
        nombre: p.nombre || p.name || (p.etiqueta ? 'Zona ' + p.etiqueta : ''),
        departamento: p.departamento || p.unidad || '',
        padre: String(p.padre || p.parent_node_id || '')
      });
    });
    return map;
  }

  function filterNodesByScope(payload, lookup, hasScopeFilter, snapshot, level) {
    return filterItemsByScope(payload && payload.nodos, lookup, hasScopeFilter, snapshot, level);
  }

  function buildMonitoredNodes(obsNodes, forecastPayload, scopedForecastItems) {
    var obsMap = new Map();
    var fcstMap = new Map();
    var orderedIds = [];
    var seenIds = new Set();

    (obsNodes || []).forEach(function (n) {
      var id = String((n && n.node_id) || '');
      if (!id) return;
      obsMap.set(id, n);
      if (!seenIds.has(id)) {
        seenIds.add(id);
        orderedIds.push(id);
      }
    });

    var forecastAvailable = Boolean(forecastPayload && forecastPayload.available !== false && Array.isArray(scopedForecastItems));
    if (forecastAvailable) {
      scopedForecastItems.forEach(function (fcstItem) {
        var id = String((fcstItem && fcstItem.node_id) || '');
        if (!id) return;
        fcstMap.set(id, fcstItem);
        if (!seenIds.has(id)) {
          seenIds.add(id);
          orderedIds.push(id);
        }
      });
    }

    return orderedIds.map(function (id) {
      var obsNode = obsMap.get(id) || null;
      var fcstItem = fcstMap.get(id) || null;
      var fcstInfo = fcstItem ? forecastAlertInfo(fcstItem) : { isAlert: false, peakState: null, peakHorizon: null, peakMm: null, peakRatio: null };
      var obsEstado = (obsNode && obsNode.estado) || 'sin_dato';
      var obsSeveridad = (obsNode && Number(obsNode.severidad || 0)) || 0;
      var isAlert = forecastAvailable ? Boolean(fcstInfo.isAlert) : (obsSeveridad > 0);
      var pop = (obsNode && finite(obsNode.poblacion))
        ? Number(obsNode.poblacion)
        : (fcstItem && finite(fcstItem.poblacion) ? Number(fcstItem.poblacion) : null);
      var estado = (fcstInfo.isAlert && fcstInfo.peakState)
        ? fcstInfo.peakState
        : obsEstado;
      return Object.assign({}, obsNode || {}, {
        node_id: id,
        parent_node_id: (obsNode && obsNode.parent_node_id) || (fcstItem && fcstItem.parent_node_id) || '',
        poblacion: pop,
        obsEstado: obsEstado,
        obsSeveridad: obsSeveridad,
        fcstAlert: fcstInfo,
        isAlertNode: isAlert,
        estado: estado
      });
    });
  }

  function summarizeRainfall(alertNodes, allObservedNodes, forecastMap, scopedForecastItems) {
    var pop = 0;
    var hasPop = false;
    var monitoredPop = 0;
    var hasMonitoredPop = false;
    var normalCount = 0;
    var normalPop = 0;
    var excessCount = 0;
    var droughtCount = 0;
    var combinedCount = 0;
    var combinedPop = 0;
    var suddenCount = 0;
    var persistentCount = 0;
    var accumCount = 0;
    var sum30Mm = 0;
    var sum30Base = 0;
    var count30 = 0;
    var sumValidPct = 0;
    var countValidPct = 0;
    var terrSum30Mm = 0;
    var terrSum30Base = 0;
    var terrCount30 = 0;
    var terrSumValidPct = 0;
    var terrCountValidPct = 0;
    var max30 = null;
    var maxSpi = null;

    (allObservedNodes || []).forEach(function (n) {
      if (finite(n && n.poblacion)) {
        monitoredPop += Number(n.poblacion);
        hasMonitoredPop = true;
      }
      if (isNormalMonitoredNode(n)) {
        normalCount += 1;
        if (finite(n && n.poblacion)) normalPop += Number(n.poblacion);
      }
    });
    if ((allObservedNodes && allObservedNodes.length) && (!alertNodes || !alertNodes.length)) {
      pop = 0;
      hasPop = true;
    }

    (alertNodes || []).forEach(function (n) {
      var id = String(n.node_id || '');
      var fcstItem = forecastMap ? forecastMap.get(id) : null;
      var state = effectiveAlertState(n);
      if (isRainExcessState(state)) excessCount += 1;
      else if (isDroughtState(state)) droughtCount += 1;

      if (isCombinedAlert(n, fcstItem)) {
        combinedCount += 1;
        if (finite(n.poblacion)) combinedPop += Number(n.poblacion);
      }

      var dec = decouplingTag(n);
      if (dec && dec.cls === 'is-sudden') suddenCount += 1;
      else if (dec && dec.cls === 'is-persistent') persistentCount += 1;
      else if (dec && dec.cls === 'is-accum') accumCount += 1;

      if (finite(n.poblacion)) {
        pop += Number(n.poblacion);
        hasPop = true;
      }

      var w30 = n.windows && n.windows['30'];
      if (w30) {
        if (finite(w30.value_mm)) {
          sum30Mm += Number(w30.value_mm);
          count30 += 1;
        }
        if (finite(w30.baseline)) sum30Base += Number(w30.baseline);
        if (finite(w30.valid_area_pct)) {
          sumValidPct += Number(w30.valid_area_pct);
          countValidPct += 1;
        }
      }
    });

    var obsSource = (allObservedNodes && allObservedNodes.length) ? allObservedNodes : (alertNodes || []);
    obsSource.forEach(function (n) {
      var id = String(n.node_id || '');
      var w30 = n.windows && n.windows['30'];
      if (w30) {
        if (finite(w30.value_mm)) {
          var v30 = Number(w30.value_mm);
          terrSum30Mm += v30;
          terrCount30 += 1;
          if (!max30 || v30 > max30.value_mm) {
            max30 = {
              node_id: id,
              value_mm: v30,
              anomaly_pct: finite(w30.anomaly_pct) ? Number(w30.anomaly_pct) : null
            };
          }
        }
        if (finite(w30.baseline)) terrSum30Base += Number(w30.baseline);
        if (finite(w30.valid_area_pct)) {
          terrSumValidPct += Number(w30.valid_area_pct);
          terrCountValidPct += 1;
        }
      }
      var peak = peakWindowMetric(n);
      if (peak && (!maxSpi || peak.absZ > maxSpi.absZ)) {
        maxSpi = {
          node_id: id,
          window: peak.window,
          zscore: peak.zscore,
          absZ: peak.absZ,
          classification: peak.classification
        };
      }
    });

    var maxFcst15 = null;
    (scopedForecastItems || []).forEach(function (item) {
      var h15 = item && item.horizons && item.horizons['15'];
      if (!h15 || !finite(h15.value_mm)) return;
      var v = Number(h15.value_mm);
      if (!maxFcst15 || v > maxFcst15.value_mm) {
        maxFcst15 = {
          node_id: String(item.node_id || ''),
          value_mm: v,
          ratio: finite(h15.ratio) ? Number(h15.ratio) : null
        };
      }
    });

    return {
      pop: hasPop ? pop : null,
      monitoredPop: hasMonitoredPop ? monitoredPop : null,
      normalCount: normalCount,
      normalPop: hasMonitoredPop ? normalPop : null,
      excessCount: excessCount,
      droughtCount: droughtCount,
      combinedCount: combinedCount,
      combinedPop: combinedPop,
      suddenCount: suddenCount,
      persistentCount: persistentCount,
      accumCount: accumCount,
      avg30Mm: count30 ? (sum30Mm / count30) : null,
      avg30Base: count30 ? (sum30Base / count30) : null,
      avgValidPct: countValidPct ? (sumValidPct / countValidPct) : null,
      terrAvg30Mm: terrCount30 ? (terrSum30Mm / terrCount30) : null,
      terrAvg30Base: terrCount30 ? (terrSum30Base / terrCount30) : null,
      terrAvgValidPct: terrCountValidPct ? (terrSumValidPct / terrCountValidPct) : null,
      max30: max30,
      maxSpi: maxSpi,
      maxFcst15: maxFcst15
    };
  }

  function matchesStateFilter(node, fcstItem, activeStateFilter) {
    if (!activeStateFilter || activeStateFilter === 'all') return true;
    var state = effectiveAlertState(node);
    if (activeStateFilter === 'alerta') return Boolean(node && node.isAlertNode);
    if (activeStateFilter === 'normal') return isNormalMonitoredNode(node);
    if (activeStateFilter === 'lluvia') return Boolean(node && node.isAlertNode) && isRainExcessState(state);
    if (activeStateFilter === 'sequia') return Boolean(node && node.isAlertNode) && isDroughtState(state);
    if (activeStateFilter === 'combinada') return isCombinedAlert(node, fcstItem);
    return true;
  }

  function formatAccumBaselineCell(wins) {
    var w30 = wins && wins['30'];
    var w7 = wins && wins['7'];
    var target = (w30 && finite(w30.value_mm)) ? { days: '30d', obj: w30 } : (w7 && finite(w7.value_mm) ? { days: '7d', obj: w7 } : null);
    if (!target) return '<span class="exec-sub-id">Sin dato</span>';
    var obj = target.obj;
    var valTxt = fmtDec(obj.value_mm, 1) + ' mm';
    var baseTxt = finite(obj.baseline) ? ('Normal: ' + fmtDec(obj.baseline, 1) + ' mm') : null;
    var anomParts = [];
    if (finite(obj.anomaly)) {
      var a = Number(obj.anomaly);
      anomParts.push((a >= 0 ? '+' : '') + fmtDec(a, 1) + ' mm');
    }
    if (finite(obj.anomaly_pct)) {
      var p = Number(obj.anomaly_pct);
      anomParts.push((p >= 0 ? '+' : '') + Math.round(p) + '%');
    }
    return '<strong>' + executive.escapeHtml(target.days + ': ' + valTxt) + '</strong>' +
      (baseTxt ? '<div class="exec-sub-id">' + executive.escapeHtml(baseTxt) + '</div>' : '') +
      (anomParts.length ? '<div class="exec-sub-id">' + executive.escapeHtml(anomParts.join(' · ')) + '</div>' : '');
  }

  function formatSpiCell(node) {
    var peak = peakWindowMetric(node);
    var w30 = node && node.windows && node.windows['30'];
    var validPct = w30 && finite(w30.valid_area_pct) ? Number(w30.valid_area_pct) : null;
    if (!peak) return '<span class="exec-sub-id">Sin SPI</span>';
    var zStr = (peak.zscore >= 0 ? '+' : '') + fmtDec(peak.zscore, 2);
    var pStr = peak.percentile !== null ? ('P' + Math.round(peak.percentile)) : null;
    var subParts = [peak.window + 'd'];
    if (pStr) subParts.push(pStr);
    if (validPct !== null && validPct < 99.5) subParts.push('Cob. ' + Math.round(validPct) + '%');
    return '<strong>SPI ' + executive.escapeHtml(zStr) + '</strong>' +
      '<div class="exec-sub-id">' + executive.escapeHtml(subParts.join(' · ')) + '</div>';
  }

  function filterAndSortNodes(nodes, lookup, q, activeStateFilter, forecastMap) {
    var normQ = String(q || '').trim().toLowerCase();
    return nodes.filter(function (n) {
      var id = String(n.node_id || '');
      var fcstItem = forecastMap ? forecastMap.get(id) : null;
      if (!matchesStateFilter(n, fcstItem, activeStateFilter)) return false;
      if (!normQ) return true;
      var meta = lookup.get(id) || {};
      return id.toLowerCase().indexOf(normQ) !== -1 ||
        String(meta.nombre || '').toLowerCase().indexOf(normQ) !== -1 ||
        String(meta.departamento || '').toLowerCase().indexOf(normQ) !== -1 ||
        String(effectiveAlertState(n)).toLowerCase().indexOf(normQ) !== -1 ||
        String(n.obsEstado || '').toLowerCase().indexOf(normQ) !== -1;
    }).slice().sort(function (a, b) {
      var fa = forecastMap ? forecastMap.get(String(a.node_id || '')) : null;
      var fb = forecastMap ? forecastMap.get(String(b.node_id || '')) : null;
      return nodePriorityScore(b, fb) - nodePriorityScore(a, fa);
    });
  }

  function renderTableHtml(nodes, lookup, level, q, activeStateFilter, forecastMap) {
    var normQ = String(q || '').trim().toLowerCase();
    var filtered = filterAndSortNodes(nodes, lookup, q, activeStateFilter, forecastMap);

    if (!filtered.length) {
      var emptyTitle = (activeStateFilter === 'all' && !normQ)
        ? 'Sin nodos monitoreados'
        : (activeStateFilter === 'alerta' ? 'Sin zonas en alerta climática' : 'Sin zonas para este filtro');
      var emptyBody = normQ
        ? 'No hay nodos que coincidan con "' + executive.escapeHtml(q) + '".'
        : (activeStateFilter === 'all'
          ? 'No se registran nodos monitoreados en este ámbito territorial.'
          : 'No se registran nodos con alerta de lluvia intensa o sequía para este filtro.');
      return '<section class="investment-state investment-state-empty" role="status"><span class="investment-state-mark" aria-hidden="true">i</span><div><h2>' + emptyTitle + '</h2><p>' + emptyBody + '</p></div></section>';
    }

    var totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
    currentPage = Math.max(1, Math.min(currentPage, totalPages));
    var startIdx = (currentPage - 1) * PAGE_SIZE;
    var paged = filtered.slice(startIdx, startIdx + PAGE_SIZE);
    var paginationHtml = totalPages > 1
      ? '<div class="investment-pagination lluvias-pagination">' +
          '<span id="lluvias-page-info">Página ' + number(currentPage) + ' de ' + number(totalPages) + ' · ' + number(filtered.length) + ' nodos</span>' +
          '<button type="button" id="lluvias-prev-page" class="button button-sm button-secondary"' + (currentPage <= 1 ? ' disabled' : '') + '>Anterior</button>' +
          '<button type="button" id="lluvias-next-page" class="button button-sm button-secondary"' + (currentPage >= totalPages ? ' disabled' : '') + '>Siguiente</button>' +
        '</div>'
      : '<div class="investment-pagination lluvias-pagination"><span id="lluvias-page-info">' + number(filtered.length) + ' nodo' + (filtered.length === 1 ? '' : 's') + '</span></div>';

    return paginationHtml + '<div class="exec-table-wrap investment-table-wrap"><table class="exec-data-table canonical-table"><caption class="sr-only">Zonas monitoreadas por lluvia intensa o sequía: acumulado observado, índice SPI, ventanas y pronóstico</caption><thead><tr><th scope="col">Nodo</th><th scope="col">Ámbito</th><th scope="col">Estado / Dinámica</th><th scope="col">Acumulado vs. Normal</th><th scope="col">SPI / Percentil</th><th scope="col">Ventanas (1 / 7 / 15 / 30 d)</th><th scope="col">Pronóstico (+1 / +7 / +15 d)</th><th scope="col" class="num">Población</th><th scope="col">Mapa</th></tr></thead><tbody>' +
      paged.map(function (node) {
        var id = String(node.node_id || '');
        var meta = lookup.get(id) || {};
        var displayNombre = (meta.nombre && meta.nombre !== id) ? meta.nombre : '';
        var label = [meta.departamento, meta.nombre].filter(Boolean).join(' · ') || id;
        var wins = node.windows || {};
        var fcstItem = forecastMap ? forecastMap.get(id) : null;
        var fcstH = (fcstItem && fcstItem.horizons) || {};
        var fcstAlert = node.fcstAlert || forecastAlertInfo(fcstItem);
        var isAlert = Boolean(node.isAlertNode);
        var primaryState = (fcstAlert && fcstAlert.isAlert) ? fcstAlert.peakState : effectiveAlertState(node);
        var sevMeta = SEVERITY_META[primaryState] || {};
        var rowCls = isAlert ? ('exec-rain-row-alert ' + (sevMeta.cls || '')) : 'exec-rain-row-normal';
        var fcstHorizonBadge = (fcstAlert && fcstAlert.isAlert && fcstAlert.peakHorizon)
          ? '<div class="exec-sub-id">Pronóstico +' + executive.escapeHtml(fcstAlert.peakHorizon) + 'd</div>'
          : '';
        var obsEstado = node.obsEstado || node.estado;
        var obsSeveridad = node.obsSeveridad != null ? Number(node.obsSeveridad) : Number(node.severidad || 0);
        var obsAlertBadge = (fcstAlert && fcstAlert.isAlert && obsSeveridad > 0)
          ? '<div class="exec-sub-id">Obs: ' + executive.escapeHtml(rainClassInfo(obsEstado).label) + '</div>'
          : '';
        var combined = isCombinedAlert(node, fcstItem);
        var dec = decouplingTag(node);
        var parentId = (level === 't2-n1_5' || level === 't2-n2')
          ? (node.parent_node_id || meta.padre || (id.indexOf('.') > 0 ? id.slice(0, id.lastIndexOf('.')) : ''))
          : id;
        return '<tr class="' + executive.escapeHtml(rowCls.trim()) + '">' +
          '<th scope="row"><strong>' + executive.escapeHtml(displayNombre || id) + '</strong>' + (displayNombre ? '<div class="exec-sub-id">' + executive.escapeHtml(id) + '</div>' : '') + '</th>' +
          '<td>' + executive.escapeHtml(label) + '</td>' +
          '<td>' + severityBadge(primaryState) +
          fcstHorizonBadge +
          obsAlertBadge +
          (combined ? '<div class="exec-forecast-combined-badge" title="Anomalía observada + lluvia pronosticada alta">Alerta combinada</div>' : '') +
          (dec ? '<div class="exec-sub-id">' + executive.escapeHtml(dec.label) + '</div>' : '') + '</td>' +
          '<td>' + formatAccumBaselineCell(wins) + '</td>' +
          '<td>' + formatSpiCell(node) + '</td>' +
          '<td><div class="lluvias-windows-cell">' + windowChip(1, wins['1']) + windowChip(7, wins['7']) + windowChip(15, wins['15']) + windowChip(30, wins['30']) + '</div></td>' +
          '<td><div class="exec-forecast-cell">' + (fcstItem ? (forecastChip(1, fcstH['1']) + forecastChip(7, fcstH['7']) + forecastChip(15, fcstH['15'])) : '<span class="exec-forecast-chip is-missing">Sin pronóstico</span>') + '</div></td>' +
          '<td class="num">' + number(node.poblacion) + '</td>' +
          '<td class="action-cell"><button type="button" class="button button-sm button-primary" data-lluvias-map-node="' + executive.escapeHtml(id) + '" data-lluvias-level="' + executive.escapeHtml(level) + '" data-lluvias-dept="' + executive.escapeHtml(meta.departamento || '') + '" data-lluvias-parent="' + executive.escapeHtml(parentId) + '">Ver en mapa</button></td>' +
          '</tr>';
      }).join('') +
      '</tbody></table></div>';
  }

  var renderTab = async function (container, context) {
    var seq = ++activeRenderSeq;
    var snapshot = executive.stateSnapshot();
    var hasScopeFilter = Boolean(snapshot.department || snapshot.macro);
    var activeN15Id = resolveN15Parent(snapshot);
    var scopeKey = executive.scopeKey(snapshot);
    if (scopeKey !== lastScopeKey) {
      lastScopeKey = scopeKey;
      currentPage = 1;
      if (snapshot.view === 't2-n2') {
        selectedLevel = 't2-n2';
      } else if (selectedLevel === 't2-n2' && !activeN15Id) {
        selectedLevel = 't2-n1';
      }
    }

    container.setAttribute('aria-busy', 'true');
    container.innerHTML = '<div class="exec-loading-state" role="status"><span class="loading-dot" aria-hidden="true"></span><div><h2>Cargando monitoreo de lluvias</h2><p>Consultando precipitación observada (1/7/15/30d), índice SPI y pronóstico +1..+15d.</p></div></div>';

    try {
      var rainDate = (window.OlmoRainfall && window.OlmoRainfall.state && window.OlmoRainfall.state.date) || 'latest';
      var directSpec = resolveDirectForecastSpec(snapshot);
      var forecastN1Req = typeof executive.fetchRainfallForecast === 'function'
        ? executive.fetchRainfallForecast({ level: 't2-n1', snapshot: snapshot }).catch(function () { return null; })
        : Promise.resolve(null);
      var forecastN15Req = typeof executive.fetchRainfallForecast === 'function'
        ? executive.fetchRainfallForecast({ level: 't2-n1_5', snapshot: snapshot }).catch(function () { return null; })
        : Promise.resolve(null);
      var n2MonitorReq = activeN15Id
        ? executive.apiFetch('/api/olmoearth/metrics/rainfall/monitor/?nivel=t2-n2&padre=' + encodeURIComponent(activeN15Id) + '&fecha=' + encodeURIComponent(rainDate) + '&limite=3000', { key: 'exec-rain-n2-' + activeN15Id + '-' + rainDate, ttl: 300000 }).catch(function () { return null; })
        : Promise.resolve(null);
      var n2LayerReq = activeN15Id
        ? executive.loadLayer('t2-n2', Object.assign({}, snapshot, { t2Parent: activeN15Id, t2ParentView: 't2-n1_5' }), 'exec-rain-scope').catch(function () { return null; })
        : Promise.resolve(null);
      var forecastN2Req = (activeN15Id && typeof executive.fetchRainfallForecast === 'function')
        ? executive.fetchRainfallForecast({ level: 't2-n2', parent_node_id: activeN15Id, limit: 3000, snapshot: snapshot, cachePrefix: 'exec-rain-fcst-n2' }).catch(function () { return null; })
        : Promise.resolve(null);
      var directForecastReq = (directSpec.needsExtraFetch && typeof executive.fetchRainfallForecast === 'function')
        ? executive.fetchRainfallForecast({
            level: directSpec.level,
            node_id: directSpec.node_id || undefined,
            snapshot: snapshot,
            cachePrefix: 'exec-rain-direct'
          }).catch(function () { return null; })
        : Promise.resolve(null);
      var results = await Promise.all([
        executive.apiFetch('/api/olmoearth/metrics/rainfall/monitor/?nivel=t2-n1&fecha=' + encodeURIComponent(rainDate) + '&limite=500', { key: 'exec-rain-all-n1-' + rainDate, ttl: 300000 }),
        executive.apiFetch('/api/olmoearth/metrics/rainfall/monitor/?nivel=t2-n1_5&fecha=' + encodeURIComponent(rainDate) + '&limite=1000', { key: 'exec-rain-all-n15-' + rainDate, ttl: 300000 }),
        executive.loadLayer('t2-n1', snapshot, 'exec-rain-scope').catch(function () { return null; }),
        executive.loadLayer('t2-n1_5', snapshot, 'exec-rain-scope').catch(function () { return null; }),
        forecastN1Req,
        forecastN15Req,
        directForecastReq,
        n2MonitorReq,
        n2LayerReq,
        forecastN2Req
      ]);
      if (seq !== activeRenderSeq) return;

      var n1Payload = results[0] || {};
      var n15Payload = results[1] || {};
      var n1Lookup = buildFeatureLookup(results[2]);
      var n15Lookup = buildFeatureLookup(results[3]);
      var forecastN1Payload = results[4] || null;
      var forecastN15Payload = results[5] || null;
      var directForecastPayload = results[6] || null;
      var n2Payload = results[7] || {};
      var n2Lookup = buildFeatureLookup(results[8]);
      var forecastN2Payload = results[9] || null;

      var allScopedN1Nodes = filterNodesByScope(n1Payload, n1Lookup, hasScopeFilter, snapshot, 't2-n1');
      var allScopedN15Nodes = filterNodesByScope(n15Payload, n15Lookup, hasScopeFilter, snapshot, 't2-n1_5');
      var allScopedN2Nodes = activeN15Id ? filterNodesByScope(n2Payload, n2Lookup, hasScopeFilter, snapshot, 't2-n2') : [];
      var scopedForecastN1 = filterForecastItems(forecastN1Payload, n1Lookup, hasScopeFilter, snapshot, 't2-n1');
      var scopedForecastN15 = filterForecastItems(forecastN15Payload, n15Lookup, hasScopeFilter, snapshot, 't2-n1_5');
      var scopedForecastN2 = activeN15Id ? filterForecastItems(forecastN2Payload, n2Lookup, hasScopeFilter, snapshot, 't2-n2') : [];

      var monitoredN1 = buildMonitoredNodes(allScopedN1Nodes, forecastN1Payload, scopedForecastN1);
      var monitoredN15 = buildMonitoredNodes(allScopedN15Nodes, forecastN15Payload, scopedForecastN15);
      var monitoredN2 = activeN15Id ? buildMonitoredNodes(allScopedN2Nodes, forecastN2Payload, scopedForecastN2) : [];
      var n1Alerts = monitoredN1.filter(function (n) { return n.isAlertNode; });
      var n15Alerts = monitoredN15.filter(function (n) { return n.isAlertNode; });
      var n2Alerts = monitoredN2.filter(function (n) { return n.isAlertNode; });

      var isN2Level = selectedLevel === 't2-n2' && Boolean(activeN15Id);
      var isN15Level = selectedLevel === 't2-n1_5';
      var activePayload = isN2Level ? n2Payload : (isN15Level ? n15Payload : n1Payload);
      var activeAllObserved = isN2Level ? allScopedN2Nodes : (isN15Level ? allScopedN15Nodes : allScopedN1Nodes);
      var activeMonitored = isN2Level ? monitoredN2 : (isN15Level ? monitoredN15 : monitoredN1);
      var activeAlerts = isN2Level ? n2Alerts : (isN15Level ? n15Alerts : n1Alerts);
      var activeLookup = isN2Level ? n2Lookup : (isN15Level ? n15Lookup : n1Lookup);
      var forecastPayload = isN2Level ? forecastN2Payload : (isN15Level ? forecastN15Payload : forecastN1Payload);
      var scopedForecastItems = isN2Level ? scopedForecastN2 : (isN15Level ? scopedForecastN15 : scopedForecastN1);

      var spliceForecastPayload = forecastPayload;
      var spliceForecastItems = scopedForecastItems;
      var spliceSeriesOptions = { isDirect: false, scopeDesc: '' };

      if (!directSpec.needsExtraFetch) {
        var directTargetItems = directSpec.level === 't2-n2'
          ? scopedForecastN2
          : (directSpec.level === 't2-n1_5' ? scopedForecastN15 : scopedForecastN1);
        var directTargetPayload = directSpec.level === 't2-n2'
          ? forecastN2Payload
          : (directSpec.level === 't2-n1_5' ? forecastN15Payload : forecastN1Payload);
        var matchedDirect = directTargetItems.find(function (it) {
          return String((it && it.node_id) || '') === String(directSpec.node_id || '');
        });
        if (matchedDirect) {
          spliceForecastPayload = directTargetPayload;
          spliceForecastItems = [matchedDirect];
          spliceSeriesOptions = { isDirect: true, scopeDesc: directSpec.scopeDesc };
        }
      } else if (directForecastPayload && directForecastPayload.available !== false && Array.isArray(directForecastPayload.items) && directForecastPayload.items.length) {
        var matchedExtra = directSpec.node_id
          ? directForecastPayload.items.find(function (it) { return String((it && it.node_id) || '').toUpperCase() === String(directSpec.node_id).toUpperCase(); })
          : directForecastPayload.items[0];
        var chosenDirect = matchedExtra || directForecastPayload.items[0];
        if (chosenDirect) {
          spliceForecastPayload = directForecastPayload;
          spliceForecastItems = [chosenDirect];
          spliceSeriesOptions = { isDirect: true, scopeDesc: directSpec.scopeDesc };
        }
      }

      if (!spliceSeriesOptions.isDirect && selectedLevel === 't2-n1_5' && !spliceForecastItems.length && scopedForecastN1.length) {
        spliceForecastPayload = forecastN1Payload;
        spliceForecastItems = scopedForecastN1;
      }

      var forecastMap = new Map();
      scopedForecastItems.forEach(function (item) {
        if (item && item.node_id) forecastMap.set(String(item.node_id), item);
      });

      var rainSummary = summarizeRainfall(activeAlerts, activeMonitored, forecastMap, scopedForecastItems);
      var observedDate = (forecastPayload && forecastPayload.observed_cutoff_date) || n1Payload.fecha || n15Payload.fecha || 'Sin fecha';
      var scopePopTotal = (!hasScopeFilter && activePayload.resumen && finite(activePayload.resumen.poblacion_total))
        ? Number(activePayload.resumen.poblacion_total)
        : null;
      var totalMonitored = hasScopeFilter
        ? activeMonitored.length
        : ((activePayload.resumen && finite(activePayload.resumen.nodos)) ? Number(activePayload.resumen.nodos) : activeMonitored.length);
      var popAlertMain = rainSummary.pop !== null ? (number(rainSummary.pop) + ' hab.') : 'Sin dato';
      var monitoredPopRef = (rainSummary.monitoredPop && rainSummary.monitoredPop > 0) ? rainSummary.monitoredPop : scopePopTotal;
      var normalPopRef = rainSummary.normalPop !== null ? rainSummary.normalPop : (monitoredPopRef !== null && rainSummary.pop !== null ? Math.max(0, monitoredPopRef - Number(rainSummary.pop)) : null);
      var popExpPct = (monitoredPopRef && monitoredPopRef > 0 && rainSummary.pop !== null)
        ? (rainSummary.pop === 0
          ? ('0% en alerta · ' + number(normalPopRef != null ? normalPopRef : monitoredPopRef) + ' hab. normal (100%)')
          : (executive.fmtPct((Number(rainSummary.pop) / monitoredPopRef) * 100, 1) + ' alerta · ' + number(normalPopRef || 0) + ' hab. normal (' + executive.fmtPct(((normalPopRef || 0) / monitoredPopRef) * 100, 1) + ')'))
        : (rainSummary.suddenCount + ' súbito · ' + rainSummary.persistentCount + ' persist.');

      var normalNodePct = activeMonitored.length
        ? executive.fmtPct((rainSummary.normalCount / activeMonitored.length) * 100, 0)
        : null;
      var alertSummarySub = number(activeAlerts.length) + ' en alerta · ' + number(rainSummary.normalCount) + ' normal' +
        (normalNodePct ? ' (' + normalNodePct + ')' : '') +
        ((rainSummary.excessCount || rainSummary.droughtCount) ? ' · ' + number(rainSummary.excessCount) + ' lluvia / ' + number(rainSummary.droughtCount) + ' sequía' : '');

      var sevBuckets = {
        'Lluvia extrema/intensa': 0,
        'Sequía severa/extrema': 0,
        'Sequía moderada': 0,
        'Húmedo': 0,
        'Normal / Sin alerta': 0,
        'Sin dato': 0
      };
      activeMonitored.forEach(function (n) {
        var e = String(effectiveAlertState(n) || '');
        if (e === 'lluvia_extrema' || e === 'lluvia_intensa') sevBuckets['Lluvia extrema/intensa'] += 1;
        else if (e === 'sequia_extrema' || e === 'sequia_severa') sevBuckets['Sequía severa/extrema'] += 1;
        else if (e === 'sequia_moderada') sevBuckets['Sequía moderada'] += 1;
        else if (e === 'humedo') sevBuckets['Húmedo'] += 1;
        else if (e === 'sin_dato' || e === 'no_calculable') sevBuckets['Sin dato'] += 1;
        else sevBuckets['Normal / Sin alerta'] += 1;
      });
      var sevBarHtml = executive.stackedBarHtml([
        { label: 'Lluvia intensa/extrema', count: sevBuckets['Lluvia extrema/intensa'], color: '#066EC8' },
        { label: 'Sequía severa/extrema', count: sevBuckets['Sequía severa/extrema'], color: '#b45309' },
        { label: 'Sequía moderada', count: sevBuckets['Sequía moderada'], color: '#d97706' },
        { label: 'Húmedo', count: sevBuckets['Húmedo'], color: '#38bdf8' },
        { label: 'Normal / Sin alerta', count: sevBuckets['Normal / Sin alerta'], color: '#94a3b8' },
        { label: 'Sin dato', count: sevBuckets['Sin dato'], color: '#cbd5e1' }
      ], 'Distribución de nodos monitoreados por estado hídrico');

      var terrAvg30Txt = rainSummary.terrAvg30Mm !== null
        ? fmtDec(rainSummary.terrAvg30Mm, 1) + ' mm' + (rainSummary.terrAvg30Base !== null ? ' (normal ' + fmtDec(rainSummary.terrAvg30Base, 1) + ' mm)' : '')
        : 'Sin dato';
      var avg30Txt = rainSummary.avg30Mm !== null
        ? fmtDec(rainSummary.avg30Mm, 1) + ' mm' + (rainSummary.avg30Base !== null ? ' (normal ' + fmtDec(rainSummary.avg30Base, 1) + ' mm)' : '')
        : 'Sin dato';
      var validCovVal = rainSummary.terrAvgValidPct !== null ? rainSummary.terrAvgValidPct : rainSummary.avgValidPct;
      var validCovTxt = validCovVal !== null ? Math.round(validCovVal) + '%' : 'Sin dato';
      var max30Main = rainSummary.max30 ? fmtDec(rainSummary.max30.value_mm, 1) + ' mm' : 'Sin dato';
      var max30Sub = rainSummary.max30
        ? (nodeShortLabel(rainSummary.max30.node_id, activeLookup) + (rainSummary.max30.anomaly_pct !== null ? ' (' + (rainSummary.max30.anomaly_pct >= 0 ? '+' : '') + Math.round(rainSummary.max30.anomaly_pct) + '%)' : ''))
        : 'Sin acumulado 30d';
      var maxSpiMain = rainSummary.maxSpi ? ((rainSummary.maxSpi.zscore >= 0 ? '+' : '') + fmtDec(rainSummary.maxSpi.zscore, 2)) : 'Sin dato';
      var maxSpiSub = rainSummary.maxSpi
        ? (nodeShortLabel(rainSummary.maxSpi.node_id, activeLookup) + ' · ' + rainSummary.maxSpi.window + 'd · ' + rainClassInfo(rainSummary.maxSpi.classification).label)
        : 'Sin SPI calculado';
      var maxFcstMain = rainSummary.maxFcst15 ? fmtDec(rainSummary.maxFcst15.value_mm, 1) + ' mm' : 'Sin dato';
      var maxFcstSub = rainSummary.maxFcst15
        ? (nodeShortLabel(rainSummary.maxFcst15.node_id, activeLookup) + (rainSummary.maxFcst15.ratio !== null ? ' · ' + fmtDec(rainSummary.maxFcst15.ratio, 1) + 'x normal' : ''))
        : 'Sin pronóstico +15d';

      var levelShort = isN2Level ? 'N2' : (isN15Level ? 'N1.5' : 'N1');
      var alertsSummaryMain = number(n1Alerts.length) + ' N1 · ' + number(n15Alerts.length) + ' N1.5' + (activeN15Id ? (' · ' + number(n2Alerts.length) + ' N2') : '');

      var html = '<div class="exec-section-header"><div><p class="eyebrow">Monitoreo hidrometeorológico · ' + executive.escapeHtml(executive.scopeLabel(snapshot)) + '</p><h2>Lluvias: observado y pronóstico</h2><p>Análisis territorial de precipitación observada (1, 7, 15 y 30 días vs. normal histórica), índice SPI empírico, dinámica temporal y pronóstico a +15 días.</p></div><span class="investment-status-chip is-available">Observado: ' + executive.escapeHtml(observedDate) + '</span></div>';

      html += '<div class="investment-summary investment-summary-6">' +
        '<div><span>Nodos en alerta</span><strong>' + alertsSummaryMain + '</strong><small>' + executive.escapeHtml(alertSummarySub) + '</small></div>' +
        '<div><span>Población en alerta (' + levelShort + ')</span><strong>' + executive.escapeHtml(popAlertMain) + '</strong><small>' + executive.escapeHtml(popExpPct) + '</small></div>' +
        '<div><span>Máximo acumulado 30d</span><strong>' + executive.escapeHtml(max30Main) + '</strong><small>' + executive.escapeHtml(max30Sub) + '</small></div>' +
        '<div><span>Pico de intensidad (SPI) <button type="button" class="exec-glossary-btn" popovertarget="lluvias-glossary-spi" data-glossary-term="spi" aria-label="Qué significa SPI">?</button></span><strong>' + executive.escapeHtml(maxSpiMain) + '</strong><small>' + executive.escapeHtml(maxSpiSub) + '</small></div>' +
        '<div><span>Pronóstico máx. (+15d)</span><strong>' + executive.escapeHtml(maxFcstMain) + '</strong><small>' + executive.escapeHtml(maxFcstSub) + '</small></div>' +
        '<div><span>Alertas combinadas <button type="button" class="exec-glossary-btn" popovertarget="lluvias-glossary-combinada" data-glossary-term="combinada" aria-label="Qué significa Alerta combinada">?</button></span><strong class="is-accent-danger">' + number(rainSummary.combinedCount) + '</strong><small>' + number(rainSummary.combinedPop) + ' hab. · ' + number(rainSummary.suddenCount) + ' súbitos</small></div>' +
        '</div>' +
        '<div id="lluvias-glossary-spi" popover="auto" class="exec-glossary-popover"><h4>Índice SPI empírico (Z)</h4><p>Mide cuántas desviaciones estándar se aleja la precipitación acumulada (1, 7, 15 o 30 días) respecto al histórico del nodo. Valores <code>≥ +1.5</code> indican exceso severo de lluvia y <code>≤ -1.5</code> indican sequía severa o extrema.</p></div>' +
        '<div id="lluvias-glossary-combinada" popover="auto" class="exec-glossary-popover"><h4>Alerta combinada</h4><p>Se activa cuando un nodo tiene alerta observada vigente y el pronóstico (+1 a +15 días) proyecta <code>lluvia_intensa</code>, <code>lluvia_extrema</code> o un acumulado <code>≥ 1.5×</code> su normal histórica.</p></div>' +
        '<div id="lluvias-glossary-cobertura" popover="auto" class="exec-glossary-popover"><h4>Cobertura válida</h4><p>Porcentaje de días con observación satelital válida dentro de la ventana de acumulación. Valores menores al 100% señalan días sin dato válido.</p></div>';

      if (sevBarHtml) {
        html += '<article class="exec-bento-card exec-rain-mix-card">' +
          '<div class="exec-bento-head"><h3>Perfil de Amenazas Hídricas y Dinámica 7d vs 30d</h3><span class="exec-bento-tag">' +
          number(rainSummary.suddenCount) + ' súbitos · ' + number(rainSummary.persistentCount) + ' persistentes · ' + number(rainSummary.accumCount) + ' acumulados</span></div>' +
          sevBarHtml +
          '<div class="exec-rain-meta-strip">' +
          '<span><strong>Promedio 30d territorial:</strong> ' + executive.escapeHtml(terrAvg30Txt) + '</span>' +
          (activeAlerts.length > 0 && rainSummary.avg30Mm !== null ? '<span><strong>Promedio 30d en alerta:</strong> ' + executive.escapeHtml(avg30Txt) + '</span>' : '') +
          '<span><strong>Cobertura válida promedio <button type="button" class="exec-glossary-btn" popovertarget="lluvias-glossary-cobertura" data-glossary-term="cobertura" aria-label="Qué significa Cobertura válida">?</button>:</strong> ' + executive.escapeHtml(validCovTxt) + '</span>' +
          '</div></article>';
      }

      html += renderForecastSpliceCard(spliceForecastPayload, spliceForecastItems, snapshot, spliceSeriesOptions);

      var n1AlertBadge = n1Alerts.length > 0 ? ' <span class="lluvias-alert-count-badge">' + number(n1Alerts.length) + ' alerta' + (n1Alerts.length === 1 ? '' : 's') + '</span>' : '';
      var n15AlertBadge = n15Alerts.length > 0 ? ' <span class="lluvias-alert-count-badge">' + number(n15Alerts.length) + ' alerta' + (n15Alerts.length === 1 ? '' : 's') + '</span>' : '';
      var n2AlertBadge = n2Alerts.length > 0 ? ' <span class="lluvias-alert-count-badge">' + number(n2Alerts.length) + ' alerta' + (n2Alerts.length === 1 ? '' : 's') + '</span>' : '';
      var n2LevelBtn = activeN15Id
        ? '<button type="button" class="button button-sm button-secondary lluvias-level-btn' + (selectedLevel === 't2-n2' ? ' is-active' : '') + '" data-lluvias-select-level="t2-n2" aria-pressed="' + (selectedLevel === 't2-n2' ? 'true' : 'false') + '">Subzonas N2 (' + number(monitoredN2.length) + ')' + n2AlertBadge + '</button>'
        : '';

      html += '<div class="lluvias-toolbar">' +
        '<div class="lluvias-level-switch" role="group" aria-label="Nivel territorial de monitoreo">' +
        '<button type="button" class="button button-sm button-secondary lluvias-level-btn' + (selectedLevel === 't2-n1' ? ' is-active' : '') + '" data-lluvias-select-level="t2-n1" aria-pressed="' + (selectedLevel === 't2-n1' ? 'true' : 'false') + '">Zonas N1 (' + number(monitoredN1.length) + ')' + n1AlertBadge + '</button>' +
        '<button type="button" class="button button-sm button-secondary lluvias-level-btn' + (selectedLevel === 't2-n1_5' ? ' is-active' : '') + '" data-lluvias-select-level="t2-n1_5" aria-pressed="' + (selectedLevel === 't2-n1_5' ? 'true' : 'false') + '">Subzonas N1.5 (' + number(monitoredN15.length) + ')' + n15AlertBadge + '</button>' +
        n2LevelBtn +
        '</div>' +
        '<div class="lluvias-level-switch" role="group" aria-label="Filtrar por tipo de anomalía hídrica">' +
        '<button type="button" class="button button-sm button-secondary lluvias-level-btn' + (stateFilter === 'all' ? ' is-active' : '') + '" data-lluvias-state-filter="all" aria-pressed="' + (stateFilter === 'all' ? 'true' : 'false') + '">Todas (' + number(activeMonitored.length) + ')</button>' +
        '<button type="button" class="button button-sm button-secondary lluvias-level-btn' + (stateFilter === 'alerta' ? ' is-active' : '') + '" data-lluvias-state-filter="alerta" aria-pressed="' + (stateFilter === 'alerta' ? 'true' : 'false') + '">En alerta (' + number(activeAlerts.length) + ')</button>' +
        '<button type="button" class="button button-sm button-secondary lluvias-level-btn' + (stateFilter === 'normal' ? ' is-active' : '') + '" data-lluvias-state-filter="normal" aria-pressed="' + (stateFilter === 'normal' ? 'true' : 'false') + '">Normal (' + number(rainSummary.normalCount) + ')</button>' +
        '<button type="button" class="button button-sm button-secondary lluvias-level-btn' + (stateFilter === 'lluvia' ? ' is-active' : '') + '" data-lluvias-state-filter="lluvia" aria-pressed="' + (stateFilter === 'lluvia' ? 'true' : 'false') + '">Lluvia (' + number(rainSummary.excessCount) + ')</button>' +
        '<button type="button" class="button button-sm button-secondary lluvias-level-btn' + (stateFilter === 'sequia' ? ' is-active' : '') + '" data-lluvias-state-filter="sequia" aria-pressed="' + (stateFilter === 'sequia' ? 'true' : 'false') + '">Sequía (' + number(rainSummary.droughtCount) + ')</button>' +
        '<button type="button" class="button button-sm button-secondary lluvias-level-btn' + (stateFilter === 'combinada' ? ' is-active' : '') + '" data-lluvias-state-filter="combinada" aria-pressed="' + (stateFilter === 'combinada' ? 'true' : 'false') + '">Combinada (' + number(rainSummary.combinedCount) + ')</button>' +
        '</div>' +
        '<div class="investment-search-wrap"><input type="search" id="lluvias-search-input" class="investment-search-input" placeholder="Filtrar nodo, departamento o estado…" value="' + executive.escapeHtml(searchQuery) + '"></div>' +
        '<button type="button" id="lluvias-export-csv" class="button button-sm button-secondary">Exportar CSV</button>' +
        '</div>';

      html += '<div id="lluvias-table-container">' + renderTableHtml(activeMonitored, activeLookup, selectedLevel, searchQuery, stateFilter, forecastMap) + '</div>';

      container.innerHTML = html;
      container.setAttribute('aria-busy', 'false');

      function bindTableEvents() {
        container.querySelectorAll('[data-lluvias-map-node]').forEach(function (btn) {
          btn.addEventListener('click', function () {
            var nodeId = btn.dataset.lluviasMapNode;
            var lvl = btn.dataset.lluviasLevel || 't2-n1';
            var dept = btn.dataset.lluviasDept || (window.appState && window.appState.department) || '';
            var parentId = btn.dataset.lluviasParent || '';
            if (window.OlmoRainfall && typeof window.OlmoRainfall.setEnabled === 'function') {
              window.OlmoRainfall.setEnabled(true);
            }
            var chk = document.getElementById('chk-rainfall');
            if (chk) chk.checked = true;
            var macro = (core.macroForDepartment && dept) ? core.macroForDepartment(dept) : ((window.appState && window.appState.macro) || '');
            var fn = window.applyState || (window.olmoEarthApp && window.olmoEarthApp.applyState);
            if (typeof fn === 'function') {
              fn(Object.assign({}, window.appState || {}, {
                macro: macro,
                department: dept,
                view: lvl,
                t2Parent: (lvl === 't2-n1_5' || lvl === 't2-n2') ? parentId : '',
                t2ParentView: lvl === 't2-n2' ? 't2-n1_5' : (lvl === 't2-n1_5' ? 't2-n1' : ''),
                t2NodeId: nodeId,
                selectedT2Node: nodeId,
                executive: false
              }));
            }
          });
        });

        var prevBtn = container.querySelector('#lluvias-prev-page');
        if (prevBtn) {
          prevBtn.addEventListener('click', function () {
            if (currentPage > 1) {
              currentPage -= 1;
              refreshTable();
            }
          });
        }
        var nextBtn = container.querySelector('#lluvias-next-page');
        if (nextBtn) {
          nextBtn.addEventListener('click', function () {
            currentPage += 1;
            refreshTable();
          });
        }
      }

      function refreshTable() {
        var tableHost = container.querySelector('#lluvias-table-container');
        if (tableHost) {
          tableHost.innerHTML = renderTableHtml(activeMonitored, activeLookup, selectedLevel, searchQuery, stateFilter, forecastMap);
          bindTableEvents();
        }
      }

      bindTableEvents();

      container.querySelectorAll('[data-lluvias-select-level]').forEach(function (btn) {
        btn.addEventListener('click', function () {
          selectedLevel = btn.dataset.lluviasSelectLevel || 't2-n1';
          currentPage = 1;
          renderTab(container, context);
        });
      });

      container.querySelectorAll('[data-lluvias-state-filter]').forEach(function (btn) {
        btn.addEventListener('click', function () {
          stateFilter = btn.dataset.lluviasStateFilter || 'all';
          currentPage = 1;
          container.querySelectorAll('[data-lluvias-state-filter]').forEach(function (b) {
            var isSel = b === btn;
            b.classList.toggle('is-active', isSel);
            b.setAttribute('aria-pressed', isSel ? 'true' : 'false');
          });
          refreshTable();
        });
      });

      var searchInput = container.querySelector('#lluvias-search-input');
      if (searchInput) {
        searchInput.addEventListener('input', function () {
          searchQuery = searchInput.value;
          currentPage = 1;
          refreshTable();
        });
      }

      var rainCsvBtn = container.querySelector('#lluvias-export-csv');
      if (rainCsvBtn) {
        rainCsvBtn.addEventListener('click', function () {
          var headers = [
            'Nodo', 'Departamento', 'Nombre', 'Estado', 'En_Alerta', 'Dinamica_Temporal', 'Alerta_Combinada',
            'Poblacion', 'Obs_1d_mm', 'Obs_7d_mm', 'Obs_15d_mm', 'Obs_30d_mm',
            'Normal_30d_mm', 'Anomalia_30d_mm', 'Anomalia_30d_pct', 'SPI_30d', 'Percentil_30d',
            'Pron_1d_mm', 'Pron_7d_mm', 'Pron_15d_mm'
          ];
          var exportNodes = filterAndSortNodes(activeMonitored, activeLookup, searchQuery, stateFilter, forecastMap);
          var rows = exportNodes.map(function (n) {
            var id = String(n.node_id || '');
            var meta = activeLookup.get(id) || {};
            var wins = n.windows || {};
            var w30 = wins['30'] || {};
            var fcstItem = forecastMap ? forecastMap.get(id) : null;
            var fcstH = (fcstItem && fcstItem.horizons) || {};
            var dec = decouplingTag(n);
            return [
              id, meta.departamento || '', meta.nombre || '', effectiveAlertState(n),
              n.isAlertNode ? 'Si' : 'No',
              dec ? dec.label : '', isCombinedAlert(n, fcstItem) ? 'Si' : 'No',
              n.poblacion,
              wins['1'] ? wins['1'].value_mm : '',
              wins['7'] ? wins['7'].value_mm : '',
              wins['15'] ? wins['15'].value_mm : '',
              w30.value_mm != null ? w30.value_mm : '',
              w30.baseline != null ? w30.baseline : '',
              w30.anomaly != null ? w30.anomaly : '',
              w30.anomaly_pct != null ? w30.anomaly_pct : '',
              w30.zscore != null ? w30.zscore : '',
              w30.percentile != null ? w30.percentile : '',
              fcstH['1'] ? fcstH['1'].value_mm : '',
              fcstH['7'] ? fcstH['7'].value_mm : '',
              fcstH['15'] ? fcstH['15'].value_mm : ''
            ];
          });
          if (window.OlmoExport && typeof window.OlmoExport.downloadCsv === 'function') {
            window.OlmoExport.downloadCsv('lluvias_monitoreo_' + selectedLevel + '.csv', headers, rows);
          }
        });
      }
    } catch (error) {
      if (error && error.name === 'AbortError') return;
      if (seq !== activeRenderSeq) return;
      container.innerHTML = '<div class="exec-error-state" role="alert"><div><h2>No se pudo cargar el monitoreo de lluvias</h2><p>' + executive.escapeHtml(error.message || 'El monitor de lluvias no respondió.') + '</p><button class="button button-secondary" type="button" data-lluvias-retry>Reintentar</button></div></div>';
      container.setAttribute('aria-busy', 'false');
      var retry = container.querySelector('[data-lluvias-retry]');
      if (retry) retry.addEventListener('click', function () { renderTab(container, context); });
    }
  };

  registry.registerTab('lluvias', {
    id: 'lluvias',
    title: '3. Lluvias',
    enabled: true,
    render: renderTab
  });
})(window);
