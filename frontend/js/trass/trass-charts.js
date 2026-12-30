/**
 * TRASS Charts · Componentes SVG nativos accesibles con tokens SUNASS (cero CDN externos)
 * Version: 20261230-01
 */
(function (window) {
  'use strict';

  const core = window.OlmoCore || {};
  const esc = core.escapeHtml || ((v) => String(v == null ? '' : v));
  const fmtNum = core.fmtNumber || ((v) => (v == null ? 'Sin dato' : String(v)));
  const fmtPct = core.fmtPct || ((v) => (v == null ? 'Sin dato' : `${v}%`));

  function attrTip(text) {
    return `data-tooltip="${esc(text)}" tabindex="0"`;
  }

  function kpiCard(opts) {
    const o = opts || {};
    const badge = o.badge
      ? `<span class="trass-badge trass-badge-${esc(o.badgeKind || 'info')}">${esc(o.badge)}</span>`
      : '';
    return `
      <div class="trass-kpi-card">
        <span class="trass-kpi-label">${esc(o.label || '')}</span>
        <span class="trass-kpi-value">${esc(o.value != null ? o.value : 'Sin dato')}</span>
        ${badge}
        ${o.sub ? `<span class="trass-kpi-sub">${esc(o.sub)}</span>` : ''}
      </div>
    `;
  }

  function gaugeSvg(pctVal, label, color) {
    const p = Math.max(0, Math.min(100, Number(pctVal) || 0));
    const col = color || '#066EC8';
    const r = 38;
    const cx = 50;
    const cy = 50;
    const circ = Math.PI * r;
    const offset = circ * (1 - p / 100);
    return `
      <svg viewBox="0 0 100 60" width="96" height="58" role="img" aria-label="${esc(label || '')}: ${p.toFixed(1)}%">
        <title>${esc(label || '')}: ${p.toFixed(1)}%</title>
        <path d="M ${cx - r} ${cy} A ${r} ${r} 0 0 1 ${cx + r} ${cy}" fill="none" stroke="#EBF0F0" stroke-width="10" stroke-linecap="round"/>
        <path d="M ${cx - r} ${cy} A ${r} ${r} 0 0 1 ${cx + r} ${cy}" fill="none" stroke="${col}" stroke-width="10" stroke-linecap="round" stroke-dasharray="${circ.toFixed(2)}" stroke-dashoffset="${offset.toFixed(2)}"/>
        <text x="${cx}" y="${cy - 4}" text-anchor="middle" font-family="JetBrains Mono, monospace" font-size="14" font-weight="800" fill="#0F2942">${p.toFixed(1)}%</text>
      </svg>
    `;
  }

  function sparklineSvg(values, color, width, height) {
    const vals = Array.isArray(values) ? values.map((v) => Number(v) || 0) : [];
    const w = width || 110;
    const h = height || 26;
    if (!vals.length) return `<span class="trass-kpi-sub">—</span>`;
    const max = Math.max(...vals, 1);
    const min = Math.min(...vals, 0);
    const span = Math.max(max - min, 1);
    const pts = vals.map((v, i) => {
      const x = vals.length === 1 ? w / 2 : (i / (vals.length - 1)) * (w - 4) + 2;
      const y = h - 3 - ((v - min) / span) * (h - 6);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });
    const lastX = pts[pts.length - 1].split(',')[0];
    const lastY = pts[pts.length - 1].split(',')[1];
    const col = color || '#066EC8';
    return `
      <svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" role="img" aria-label="Tendencia 12 semanas">
        <title>12 sem.: ${vals.join(', ')}</title>
        <polyline points="${pts.join(' ')}" fill="none" stroke="${col}" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"/>
        <circle cx="${lastX}" cy="${lastY}" r="2.6" fill="${col}"/>
      </svg>
    `;
  }

  function stackedHorizontalBars(items, segments, opts) {
    const list = Array.isArray(items) ? items : [];
    const o = opts || {};
    if (!list.length) return `<div class="trass-state">Sin datos para mostrar.</div>`;
    const is100 = Boolean(o.normalized);
    const maxTotal = is100 ? 100 : Math.max(...list.map((it) => it.total || 0), 1);

    const rowsHtml = list.map((it) => {
      const denom = is100 ? Math.max(it.total || 1, 1) : maxTotal;
      const segsHtml = segments.map((seg) => {
        const val = Number((it.values && it.values[seg.key]) || 0);
        if (val <= 0) return '';
        const wPct = (val / denom) * 100;
        const tip = is100
          ? `${it.label}\n${seg.label}: ${fmtNum(val)} (${((val / denom) * 100).toFixed(1)}%)`
          : `${it.label}\n${seg.label}: ${fmtNum(val)}`;
        return `<div class="trass-hbar-seg" style="width:${wPct.toFixed(2)}%;background:${seg.color};" ${attrTip(tip)}></div>`;
      }).join('');
      const displayVal = o.valueFormatter ? o.valueFormatter(it) : fmtNum(it.total || 0);
      return `
        <div class="trass-hbar-row">
          <span class="trass-hbar-label" title="${esc(it.label)}">${esc(it.label)}</span>
          <div class="trass-hbar-track">${segsHtml}</div>
          <span class="trass-hbar-val">${esc(displayVal)}</span>
        </div>
      `;
    }).join('');

    const legendHtml = o.hideLegend ? '' : `
      <div class="trass-chart-legend">
        ${segments.map((s) => `<span class="trass-legend-item"><span class="trass-legend-dot" style="background:${s.color};"></span>${esc(s.label)}</span>`).join('')}
      </div>
    `;
    return `<div class="trass-hbar-list">${rowsHtml}</div>${legendHtml}`;
  }

  function lineBandChartSvg(series, opts) {
    const data = Array.isArray(series) ? series : [];
    if (!data.length) return `<div class="trass-state">Sin serie temporal disponible.</div>`;
    const o = opts || {};
    const W = o.width || 680;
    const H = o.height || 240;
    const padL = 54;
    const padR = 18;
    const padT = 16;
    const padB = 34;
    const pw = W - padL - padR;
    const ph = H - padT - padB;

    const lines = o.lines || [{ key: 'valor', label: 'Valor', color: '#066EC8', width: 2.2 }];
    let allY = [];
    data.forEach((d) => {
      lines.forEach((l) => {
        const v = Number(d[l.key]);
        if (Number.isFinite(v)) allY.push(v);
      });
      if (o.band) {
        if (Number.isFinite(Number(d[o.band.sup]))) allY.push(Number(d[o.band.sup]));
        if (Number.isFinite(Number(d[o.band.inf]))) allY.push(Math.max(0, Number(d[o.band.inf])));
      }
    });
    if (!allY.length) return `<div class="trass-state">Sin valores numéricos.</div>`;
    const minY = o.minY !== undefined ? o.minY : Math.min(0, ...allY);
    const maxY = Math.max(...allY, minY + 1) * 1.08;
    const spanY = Math.max(maxY - minY, 1);

    const xAt = (i) => padL + (data.length === 1 ? pw / 2 : (i / (data.length - 1)) * pw);
    const yAt = (v) => padT + ph - ((v - minY) / spanY) * ph;

    // Grid horizontal lines
    const gridTicks = 4;
    let gridSvg = '';
    for (let t = 0; t <= gridTicks; t += 1) {
      const val = minY + (t / gridTicks) * spanY;
      const y = yAt(val);
      gridSvg += `
        <line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" stroke="#EBF0F0" stroke-width="1"/>
        <text x="${padL - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" font-size="10" fill="#4A5D6E" font-family="JetBrains Mono, monospace">${esc(o.yTickFmt ? o.yTickFmt(val) : fmtNum(Math.round(val)))}</text>
      `;
    }

    // Optional band polygon (mu +/- 2 sigma)
    let bandSvg = '';
    if (o.band) {
      const upper = data.map((d, i) => `${xAt(i).toFixed(1)},${yAt(Math.max(minY, Number(d[o.band.sup]) || 0)).toFixed(1)}`);
      const lower = data.slice().reverse().map((d, idx) => {
        const i = data.length - 1 - idx;
        return `${xAt(i).toFixed(1)},${yAt(Math.max(minY, Number(d[o.band.inf]) || 0)).toFixed(1)}`;
      });
      bandSvg = `<polygon points="${upper.concat(lower).join(' ')}" fill="rgba(6, 110, 200, 0.12)" stroke="none"/>`;
    }

    const xKey = o.xKey || 'periodo';
    const step = Math.max(1, Math.ceil(data.length / 8));
    let xLabelsSvg = '';
    data.forEach((d, i) => {
      if (i % step === 0 || i === data.length - 1) {
        xLabelsSvg += `<text x="${xAt(i).toFixed(1)}" y="${H - 10}" text-anchor="middle" font-size="10" fill="#4A5D6E">${esc(d[xKey] || '')}</text>`;
      }
    });

    let pathsSvg = '';
    lines.forEach((l) => {
      const pts = [];
      let dots = '';
      data.forEach((d, i) => {
        const v = Number(d[l.key]);
        if (!Number.isFinite(v)) return;
        const x = xAt(i);
        const y = yAt(v);
        pts.push(`${x.toFixed(1)},${y.toFixed(1)}`);
        const tip = `${d[xKey] || ''}\n${l.label}: ${o.yTickFmt ? o.yTickFmt(v) : fmtNum(v)}`;
        dots += `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3.4" fill="${l.color}" stroke="#FFFFFF" stroke-width="1" ${attrTip(tip)}/>`;
      });
      const dash = l.dashed ? 'stroke-dasharray="5 4"' : '';
      pathsSvg += `<polyline points="${pts.join(' ')}" fill="none" stroke="${l.color}" stroke-width="${l.width || 2.1}" ${dash} stroke-linejoin="round" stroke-linecap="round"/>${dots}`;
    });

    const legend = `
      <div class="trass-chart-legend">
        ${o.band ? `<span class="trass-legend-item"><span class="trass-legend-dot" style="background:rgba(6,110,200,0.28);"></span>${esc(o.band.label || 'Banda μ ± 2σ')}</span>` : ''}
        ${lines.map((l) => `<span class="trass-legend-item"><span class="trass-legend-dot" style="background:${l.color};"></span>${esc(l.label)}</span>`).join('')}
      </div>
    `;

    return `
      <div class="trass-svg-wrap">
        <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(o.ariaLabel || 'Serie temporal')}">
          ${gridSvg}${bandSvg}${pathsSvg}${xLabelsSvg}
        </svg>
      </div>${legend}
    `;
  }

  function paretoChartSvg(buckets) {
    const data = Array.isArray(buckets) ? buckets : [];
    if (!data.length) return `<div class="trass-state">Sin datos de Pareto.</div>`;
    const W = 540;
    const H = 240;
    const padL = 56;
    const padR = 46;
    const padT = 18;
    const padB = 34;
    const pw = W - padL - padR;
    const ph = H - padT - padB;
    const maxExp = Math.max(...data.map((d) => Number(d.expedientes) || 0), 1) * 1.1;
    const bw = pw / data.length;

    let barsSvg = '';
    const linePts = [];
    data.forEach((d, i) => {
      const exp = Number(d.expedientes) || 0;
      const sum = Number(d.suministros) || 0;
      const pctAc = Math.max(0, Math.min(100, Number(d.pct_acumulado) || 0));
      const bh = (exp / maxExp) * ph;
      const bx = padL + i * bw + bw * 0.16;
      const by = padT + ph - bh;
      const w = bw * 0.68;
      const cx = padL + i * bw + bw / 2;
      const ly = padT + ph - (pctAc / 100) * ph;
      linePts.push(`${cx.toFixed(1)},${ly.toFixed(1)}`);
      const tip = `${d.etiqueta} expediente(s)\nSuministros: ${fmtNum(sum)}\nExpedientes: ${fmtNum(exp)}\nAcumulado: ${pctAc.toFixed(1)}%`;
      barsSvg += `
        <rect x="${bx.toFixed(1)}" y="${by.toFixed(1)}" width="${w.toFixed(1)}" height="${bh.toFixed(1)}" rx="4" fill="${i >= 3 ? '#05509B' : '#066EC8'}" ${attrTip(tip)}/>
        <text x="${cx.toFixed(1)}" y="${H - 12}" text-anchor="middle" font-size="11" font-weight="600" fill="#0F2942">${esc(d.etiqueta)} exp.</text>
        <text x="${cx.toFixed(1)}" y="${Math.max(padT + 10, by - 4).toFixed(1)}" text-anchor="middle" font-size="9.5" fill="#4A5D6E" font-family="JetBrains Mono, monospace">${fmtNum(exp)}</text>
        <circle cx="${cx.toFixed(1)}" cy="${ly.toFixed(1)}" r="3.6" fill="#46A500" stroke="#FFFFFF" stroke-width="1.2" ${attrTip(tip)}/>
      `;
    });

    return `
      <div class="trass-svg-wrap">
        <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Curva de Pareto de reincidencia">
          <line x1="${padL}" y1="${padT + ph}" x2="${W - padR}" y2="${padT + ph}" stroke="#C6CBCB"/>
          <line x1="${W - padR}" y1="${padT}" x2="${W - padR}" y2="${padT + ph}" stroke="#C6CBCB"/>
          <text x="${W - padR + 6}" y="${padT + 4}" font-size="10" fill="#2E6F00">100%</text>
          <text x="${W - padR + 6}" y="${padT + ph / 2 + 4}" font-size="10" fill="#2E6F00">50%</text>
          <text x="${W - padR + 6}" y="${padT + ph + 4}" font-size="10" fill="#2E6F00">0%</text>
          ${barsSvg}
          <polyline points="${linePts.join(' ')}" fill="none" stroke="#46A500" stroke-width="2.2"/>
        </svg>
      </div>
      <div class="trass-chart-legend">
        <span class="trass-legend-item"><span class="trass-legend-dot" style="background:#066EC8;"></span>Expedientes</span>
        <span class="trass-legend-item"><span class="trass-legend-dot" style="background:#46A500;"></span>% acumulado de carga</span>
      </div>
    `;
  }

  function quadrantScatterSvg(points, opts) {
    const data = Array.isArray(points) ? points : [];
    if (!data.length) return `<div class="trass-state">Sin puntos para graficar.</div>`;
    const o = opts || {};
    const W = o.width || 660;
    const H = o.height || 310;
    const padL = 62;
    const padR = 24;
    const padT = 22;
    const padB = 42;
    const pw = W - padL - padR;
    const ph = H - padT - padB;

    const xs = data.map((p) => Number(p.x) || 0);
    const ys = data.map((p) => Number(p.y) || 0);
    const useLogX = Boolean(o.logX);
    const tx = (v) => (useLogX ? Math.log10(Math.max(1, v)) : v);
    const txs = xs.map(tx);
    const minX = Math.min(...txs, useLogX ? 0 : 0);
    const maxX = Math.max(...txs, minX + 1) * 1.05;
    const minY = o.minY !== undefined ? o.minY : Math.min(0, ...ys);
    const maxY = o.maxY !== undefined ? o.maxY : Math.max(...ys, minY + 1) * 1.08;

    const xAt = (v) => padL + ((tx(v) - minX) / Math.max(maxX - minX, 0.001)) * pw;
    const yAt = (v) => padT + ph - ((v - minY) / Math.max(maxY - minY, 0.001)) * ph;

    let guides = '';
    if (o.refX !== undefined && o.refX !== null) {
      const rx = xAt(o.refX);
      if (rx >= padL && rx <= W - padR) {
        guides += `<line x1="${rx.toFixed(1)}" y1="${padT}" x2="${rx.toFixed(1)}" y2="${padT + ph}" stroke="#94a3b8" stroke-dasharray="4 4" stroke-width="1.2"/>`;
      }
    }
    if (o.refX2 !== undefined && o.refX2 !== null) {
      const rx2 = xAt(o.refX2);
      if (rx2 >= padL && rx2 <= W - padR) {
        guides += `<line x1="${rx2.toFixed(1)}" y1="${padT}" x2="${rx2.toFixed(1)}" y2="${padT + ph}" stroke="#94a3b8" stroke-dasharray="4 4" stroke-width="1.2"/>`;
      }
    }
    if (o.refY !== undefined && o.refY !== null) {
      const ry = yAt(o.refY);
      if (ry >= padT && ry <= padT + ph) {
        guides += `<line x1="${padL}" y1="${ry.toFixed(1)}" x2="${W - padR}" y2="${ry.toFixed(1)}" stroke="#94a3b8" stroke-dasharray="4 4" stroke-width="1.2"/>`;
      }
    }

    let grid = '';
    for (let t = 0; t <= 4; t += 1) {
      const yv = minY + (t / 4) * (maxY - minY);
      const y = yAt(yv);
      grid += `<line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" stroke="#EBF0F0"/>`;
      grid += `<text x="${padL - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" font-size="10" fill="#4A5D6E" font-family="JetBrains Mono, monospace">${esc(o.yFmt ? o.yFmt(yv) : fmtNum(Math.round(yv)))}</text>`;
    }

    let circles = '';
    let labels = '';
    data.forEach((p) => {
      const cx = Math.max(padL, Math.min(W - padR, xAt(Number(p.x) || 0)));
      const cy = Math.max(padT, Math.min(padT + ph, yAt(Number(p.y) || 0)));
      const r = Math.max(4, Math.min(18, Number(p.r) || 6));
      const dash = p.dashed ? 'stroke-dasharray="2.5 2"' : '';
      circles += `<circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="${r.toFixed(1)}" fill="${p.color || '#066EC8'}" fill-opacity="0.72" stroke="${p.stroke || '#0F2942'}" stroke-width="${p.dashed ? 2 : 1.1}" ${dash} ${attrTip(p.tooltip || p.label || '')}/>`;
      if (p.showLabel) {
        labels += `<text x="${(cx + r + 3).toFixed(1)}" y="${(cy + 3).toFixed(1)}" font-size="9.5" font-weight="700" fill="#0F2942">${esc(String(p.label || '').slice(0, 22))}</text>`;
      }
    });

    const legend = o.legend && o.legend.length
      ? `<div class="trass-chart-legend">${o.legend.map((l) => `<span class="trass-legend-item"><span class="trass-legend-dot ${l.dashed ? 'trass-legend-dot--dashed' : ''}" ${l.dashed ? '' : `style="background:${l.color};"`}></span>${esc(l.label)}</span>`).join('')}</div>`
      : '';

    return `
      <div class="trass-svg-wrap">
        <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(o.ariaLabel || 'Gráfico de dispersión')}">
          ${grid}
          <line x1="${padL}" y1="${padT + ph}" x2="${W - padR}" y2="${padT + ph}" stroke="#C6CBCB" stroke-width="1.2"/>
          <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${padT + ph}" stroke="#C6CBCB" stroke-width="1.2"/>
          ${guides}${circles}${labels}
          <text x="${(padL + W - padR) / 2}" y="${H - 8}" text-anchor="middle" font-size="11" font-weight="700" fill="#0F2942">${esc(o.xLabel || '')}</text>
          <text x="16" y="${(padT + H - padB) / 2}" text-anchor="middle" font-size="11" font-weight="700" fill="#0F2942" transform="rotate(-90 16 ${(padT + H - padB) / 2})">${esc(o.yLabel || '')}</text>
        </svg>
      </div>${legend}
    `;
  }

  function heatColor(val, maxVal) {
    if (val === null || val === undefined || !Number.isFinite(Number(val))) return '#F8FAFC';
    const ratio = Math.max(0, Math.min(1, Number(val) / Math.max(maxVal || 100, 1)));
    if (ratio >= 0.75) return '#b42318';
    if (ratio >= 0.5) return '#ea580c';
    if (ratio >= 0.25) return '#f59e0b';
    return '#dcfce7';
  }

  function heatInk(val, maxVal) {
    const ratio = Math.max(0, Math.min(1, (Number(val) || 0) / Math.max(maxVal || 100, 1)));
    return ratio >= 0.5 ? '#FFFFFF' : '#0F2942';
  }

  function heatmapTable(rowLabels, colLabels, cellMap, opts) {
    const o = opts || {};
    if (!rowLabels.length || !colLabels.length) return `<div class="trass-state">Sin datos para la matriz.</div>`;
    const head = `<tr><th>${esc(o.rowTitle || 'EPS')}</th>${colLabels.map((c) => `<th>${esc(c.slice(0, 18))}</th>`).join('')}</tr>`;
    const body = rowLabels.map((r) => {
      const cells = colLabels.map((c) => {
        const entry = cellMap.get(`${r}|||${c}`);
        if (!entry) return `<td class="trass-hm-cell" style="background:#F8FAFC;color:#94a3b8;">—</td>`;
        const val = entry.val;
        const bg = heatColor(val, o.maxVal || 100);
        const ink = heatInk(val, o.maxVal || 100);
        return `<td class="trass-hm-cell" style="background:${bg};color:${ink};" ${attrTip(entry.tip || '')}>${esc(entry.text)}</td>`;
      }).join('');
      return `<tr><td style="font-weight:600;white-space:nowrap;">${esc(r.slice(0, 28))}</td>${cells}</tr>`;
    }).join('');
    return `<div class="trass-table-wrap"><table class="trass-table"><thead>${head}</thead><tbody>${body}</tbody></table></div>`;
  }

  function censo2017Banner(fuente) {
    const f = fuente || {
      nombre: 'INEI - Censo Nacional 2017 (CPV 2017)',
      anio_referencia: 2017,
      nota_usuario:
        'Los indicadores per cápita y tasas por cada 10,000 habitantes utilizan la población oficial del Censo Nacional INEI 2017 (CPV 2017).'
    };
    return `
      <div class="trass-censo-banner" role="note" data-testid="censo-2017-banner">
        <span class="trass-censo-icon" aria-hidden="true">ℹ</span>
        <div>
          <strong>Fuente poblacional: ${esc(f.nombre || 'INEI - Censo Nacional 2017')}</strong><br>
          ${esc(f.nota_usuario || '')}
        </div>
      </div>
    `;
  }

  function paginationHtml(total, limit, offset, attrPrefix) {
    const t = Number(total) || 0;
    const lim = Number(limit) || 25;
    const off = Number(offset) || 0;
    if (t <= lim) return `<div class="trass-pager"><span>Mostrando ${fmtNum(t)} registros.</span></div>`;
    const from = off + 1;
    const to = Math.min(off + lim, t);
    const prevOff = Math.max(0, off - lim);
    const nextOff = off + lim;
    return `
      <div class="trass-pager">
        <span>Mostrando ${fmtNum(from)}–${fmtNum(to)} de ${fmtNum(t)} registros</span>
        <div class="trass-pager-btns">
          <button type="button" class="trass-btn-sm" ${off <= 0 ? 'disabled' : ''} data-${attrPrefix}-page="${prevOff}">← Anterior</button>
          <button type="button" class="trass-btn-sm" ${nextOff >= t ? 'disabled' : ''} data-${attrPrefix}-page="${nextOff}">Siguiente →</button>
        </div>
      </div>
    `;
  }

  window.TrassCharts = {
    esc,
    fmtNum,
    fmtPct,
    attrTip,
    kpiCard,
    gaugeSvg,
    sparklineSvg,
    stackedHorizontalBars,
    lineBandChartSvg,
    paretoChartSvg,
    quadrantScatterSvg,
    heatmapTable,
    censo2017Banner,
    paginationHtml
  };
})(window);
