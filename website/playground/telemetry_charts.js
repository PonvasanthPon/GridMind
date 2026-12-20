/*
 * GRIDMIND · Industrial Multi-Trace SCADA Chart Renderer
 * Native high-DPI HTML5 canvas, zero external chart libraries.
 * Transparent clearRect canvas, crisp 2 px traces, dual Y axes, baked inline legend,
 * synchronized vertical hover crosshair across every graph, theme-synchronized halo text.
 */
(function () {
  'use strict';

  const TELEMETRY_PALETTES = {
    day: {
      surface: 'rgba(255, 255, 255, 0.36)',
      border: 'rgba(31, 31, 33, 0.14)',
      card: '#ffffff',
      text: '#1F1F21',
      textSoft: 'rgba(31, 31, 33, 0.72)',
      muted: 'rgba(31, 31, 33, 0.58)',
      grid: 'rgba(31, 31, 33, 0.14)',
      borderSoft: 'rgba(31, 31, 33, 0.22)',
      primary: '#0284c7',
      emerald: '#059669',
      amber: '#d97706',
      crimson: '#dc2626',
      violet: '#7c3aed',
      phaseR: '#dc2626',
      phaseY: '#d97706',
      phaseB: '#2563eb',
      sky: '#0ea5e9',
      cyan: '#0891b2',
      teal: '#0d9488',
      slate: 'rgba(31, 31, 33, 0.58)',
      ring: '#ffffff',
      tooltipBg: 'rgba(255, 255, 255, 0.94)',
      tooltipText: '#1F1F21',
      tooltipBorder: 'rgba(31, 31, 33, 0.14)',
      textHalo: 'rgba(255, 255, 255, 0.88)'
    },
    cad: {
      surface: 'rgba(255, 255, 255, 0.36)',
      border: 'rgba(31, 31, 33, 0.14)',
      card: '#ffffff',
      text: '#1F1F21',
      textSoft: 'rgba(31, 31, 33, 0.72)',
      muted: 'rgba(31, 31, 33, 0.58)',
      grid: 'rgba(31, 31, 33, 0.14)',
      borderSoft: 'rgba(31, 31, 33, 0.22)',
      primary: '#0369a1',
      emerald: '#0f766e',
      amber: '#b45309',
      crimson: '#b91c1c',
      violet: '#4f46e5',
      phaseR: '#b91c1c',
      phaseY: '#b45309',
      phaseB: '#1d4ed8',
      sky: '#0284c7',
      cyan: '#0e7490',
      teal: '#0f766e',
      slate: 'rgba(31, 31, 33, 0.58)',
      ring: '#ffffff',
      tooltipBg: 'rgba(255, 255, 255, 0.94)',
      tooltipText: '#1F1F21',
      tooltipBorder: 'rgba(31, 31, 33, 0.14)',
      textHalo: 'rgba(255, 255, 255, 0.88)'
    },
    night: {
      surface: 'rgba(14, 14, 16, 0.44)',
      border: 'rgba(255, 255, 255, 0.12)',
      card: '#0E0E10',
      text: '#f8fafc',
      textSoft: 'rgba(248, 250, 252, 0.72)',
      muted: 'rgba(248, 250, 252, 0.52)',
      grid: 'rgba(255, 255, 255, 0.12)',
      borderSoft: 'rgba(255, 255, 255, 0.22)',
      primary: '#38bdf8',
      emerald: '#22c55e',
      amber: '#f59e0b',
      crimson: '#f87171',
      violet: '#a78bfa',
      phaseR: '#f87171',
      phaseY: '#fbbf24',
      phaseB: '#60a5fa',
      sky: '#7dd3fc',
      cyan: '#22d3ee',
      teal: '#2dd4bf',
      slate: 'rgba(248, 250, 252, 0.72)',
      ring: '#0E0E10',
      tooltipBg: 'rgba(14, 14, 16, 0.94)',
      tooltipText: '#f8fafc',
      tooltipBorder: 'rgba(255, 255, 255, 0.14)',
      textHalo: 'rgba(14, 14, 16, 0.88)'
    }
  };

  const FONT_SANS = "'Poppins', sans-serif";
  const FONT_MONO = "'Poppins', sans-serif";
  const X_LABELS = ['-60s', '-45s', '-30s', '-15s', 'NOW'];
  const mounted = new Map();
  const syncHover = { ratio: null, owner: null };

  function palette(theme) {
    return TELEMETRY_PALETTES[theme] || TELEMETRY_PALETTES.day;
  }

  function clamp(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v));
  }

  function hexToRgb(color) {
    if (typeof color !== 'string') return null;
    const hex = color.trim();
    if (hex[0] === '#') {
      if (hex.length === 4) {
        return [parseInt(hex[1] + hex[1], 16), parseInt(hex[2] + hex[2], 16), parseInt(hex[3] + hex[3], 16)];
      }
      if (hex.length >= 7) {
        return [parseInt(hex.slice(1, 3), 16), parseInt(hex.slice(3, 5), 16), parseInt(hex.slice(5, 7), 16)];
      }
    }
    const m = hex.match(/^rgba?\(([^)]+)\)$/);
    if (m) {
      const parts = m[1].split(',').map((p) => parseFloat(p));
      if (parts.length >= 3) return [parts[0], parts[1], parts[2]];
    }
    return null;
  }

  function withAlpha(color, alpha) {
    const rgb = hexToRgb(color);
    if (!rgb) return color;
    return `rgba(${Math.round(rgb[0])},${Math.round(rgb[1])},${Math.round(rgb[2])},${alpha})`;
  }

  function setFont(ctx, size, weight, mono) {
    ctx.font = `${weight || 500} ${size}px ${mono ? FONT_MONO : FONT_SANS}`;
  }

  function roundRectPath(ctx, x, y, w, h, r) {
    const rr = Math.max(0, Math.min(r, Math.abs(w) / 2, Math.abs(h) / 2));
    ctx.beginPath();
    ctx.moveTo(x + rr, y);
    ctx.lineTo(x + w - rr, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + rr);
    ctx.lineTo(x + w, y + h - rr);
    ctx.quadraticCurveTo(x + w, y + h, x + w - rr, y + h);
    ctx.lineTo(x + rr, y + h);
    ctx.quadraticCurveTo(x, y + h, x, y + h - rr);
    ctx.lineTo(x, y + rr);
    ctx.quadraticCurveTo(x, y, x + rr, y);
    ctx.closePath();
  }

  function truncateText(ctx, text, maxWidth) {
    const str = String(text === undefined || text === null ? '' : text);
    if (ctx.measureText(str).width <= maxWidth) return str;
    let out = str;
    while (out.length > 1 && ctx.measureText(out + '…').width > maxWidth) {
      out = out.slice(0, -1);
    }
    return out + '…';
  }

  function formatValue(value, digits) {
    if (!Number.isFinite(value)) return '—';
    const d = digits === undefined ? 1 : digits;
    return Number(value)
      .toFixed(d)
      .replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  }

  function installHalo(ctx) {
    if (ctx.__gmHaloInstalled) return;
    const nativeFill = ctx.fillText;
    ctx.__gmHaloInstalled = true;
    ctx.fillText = function (text, x, y, maxWidth) {
      const halo = ctx.__gmHaloColor;
      if (halo) {
        ctx.save();
        ctx.strokeStyle = halo;
        ctx.lineWidth = 2.5;
        ctx.lineJoin = 'round';
        ctx.lineCap = 'round';
        ctx.setLineDash([]);
        if (arguments.length >= 4) ctx.strokeText(text, x, y, maxWidth);
        else ctx.strokeText(text, x, y);
        ctx.restore();
      }
      if (arguments.length >= 4) nativeFill.call(ctx, text, x, y, maxWidth);
      else nativeFill.call(ctx, text, x, y);
    };
  }

  function prepareCanvas(canvas, cfg) {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const theme = (cfg && cfg.theme) || 'day';
    const rect = canvas.getBoundingClientRect ? canvas.getBoundingClientRect() : { width: 0, height: 0 };
    const parent = canvas.parentElement;
    const parentRect = parent && parent.getBoundingClientRect ? parent.getBoundingClientRect() : null;
    const cssW = Math.max(1, Math.round((cfg && cfg.width) || rect.width || canvas.clientWidth || (parentRect && parentRect.width) || 420));
    const cssH = Math.max(1, Math.round((cfg && cfg.height) || rect.height || canvas.clientHeight || (parentRect && parentRect.height) || 212));
    const targetW = Math.round(cssW * dpr);
    const targetH = Math.round(cssH * dpr);
    if (canvas.width !== targetW) canvas.width = targetW;
    if (canvas.height !== targetH) canvas.height = targetH;
    const ctx = canvas.getContext('2d');
    installHalo(ctx);
    ctx.__gmHaloColor = palette(theme).textHalo;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cssW, cssH);
    return { ctx, w: cssW, h: cssH, dpr };
  }

  function niceStep(raw) {
    if (!(raw > 0) || !Number.isFinite(raw)) return 1;
    const exp = Math.pow(10, Math.floor(Math.log10(raw)));
    const f = raw / exp;
    let n;
    if (f <= 1) n = 1;
    else if (f <= 2) n = 2;
    else if (f <= 2.5) n = 2.5;
    else if (f <= 5) n = 5;
    else n = 10;
    return n * exp;
  }

  function axisRange(values, explicitMin, explicitMax) {
    let min = Infinity;
    let max = -Infinity;
    values.forEach((v) => {
      if (!Number.isFinite(v)) return;
      if (v < min) min = v;
      if (v > max) max = v;
    });
    if (!Number.isFinite(min) || !Number.isFinite(max)) {
      min = 0;
      max = 1;
    }
    if (Number.isFinite(explicitMin)) min = explicitMin;
    if (Number.isFinite(explicitMax)) max = explicitMax;
    const span0 = max - min;
    if (span0 < 1e-9) {
      const pad = Math.max(Math.abs(max) * 0.02, 0.5);
      min -= pad;
      max += pad;
    } else {
      const pad = span0 * 0.09;
      min -= pad;
      max += pad;
    }
    const step = niceStep((max - min) / 4);
    const lo = Math.floor(min / step) * step;
    const hi = Math.ceil(max / step) * step;
    const count = Math.max(1, Math.round((hi - lo) / step));
    const ticks = [];
    for (let i = 0; i <= count && ticks.length < 12; i += 1) {
      ticks.push(Number((lo + i * step).toFixed(10)));
    }
    return { min: lo, max: hi, step, ticks };
  }

  function tickDecimals(step) {
    if (step >= 10) return 0;
    if (step >= 1) return Number.isInteger(step) ? 0 : 1;
    if (step >= 0.1) return 1;
    if (step >= 0.01) return 2;
    return 3;
  }

  function layoutLegend(ctx, traces, w, rightPadding, cfg) {
    const left = 8;
    const maxX = w - rightPadding;
    const rowH = 17;
    const top = 8;
    const items = [];
    let x = left;
    let row = 0;
    traces.forEach((t) => {
      setFont(ctx, 11.5, 600, false);
      const len = t.data.length;
      let idx = len - 1;
      if (Number.isFinite(t.legendIndex)) idx = clamp(t.legendIndex, 0, len - 1);
      else if (Number.isFinite(cfg.legendIndex)) idx = clamp(cfg.legendIndex, 0, len - 1);
      const text = `${t.key || t.name || 'Trace'} ${formatValue(t.data[idx], t.digits)}${t.unit ? ' ' + t.unit : ''}`;
      const sw = 14;
      const tw = ctx.measureText(text).width;
      const itemW = sw + 3 + tw;
      if (x > left && x + itemW > maxX) {
        row += 1;
        x = left;
      }
      items.push({ trace: t, text, x, y: top + row * rowH + 6.5, sw });
      x += itemW + 10;
    });
    return { items, rows: row + 1, top, bottom: top + (row + 1) * rowH };
  }

  function traceAxis(t) {
    return t.axis === 'right' ? 'right' : 'left';
  }

  function drawMultiTraceChart(canvas, cfg) {
    if (!canvas) return null;
    const c = cfg || {};
    const pal = palette(c.theme);
    const { ctx, w, h } = prepareCanvas(canvas, c);
    const traces = Array.isArray(c.traces)
      ? c.traces.filter((t) => t && Array.isArray(t.data) && t.data.length && Number.isFinite(t.data[0]))
      : [];
    if (!traces.length) return null;
    const count = traces[0].data.length;
    const legendRightPad = Number.isFinite(c.reserveLegendRight) ? c.reserveLegendRight : 8;
    const legend = layoutLegend(ctx, traces, w, legendRightPad, c);
    const closeReserve = legendRightPad >= 40;
    const legendGap = closeReserve ? 20 : 6;
    const plotTop = Math.min(
      h - 80,
      Math.max(closeReserve ? 48 : 40, legend.bottom + legendGap)
    );
    const leftTraces = traces.filter((t) => traceAxis(t) === 'left');
    const rightTraces = traces.filter((t) => traceAxis(t) === 'right');
    const thresholds = Array.isArray(c.thresholds) ? c.thresholds.filter((t) => t && Number.isFinite(t.value)) : [];
    const bands = Array.isArray(c.bands) ? c.bands : [];
    const leftThresholds = thresholds.filter((t) => t.axis !== 'right');
    const rightThresholds = thresholds.filter((t) => t.axis === 'right');
    const hasRight = rightTraces.length > 0 || rightThresholds.length > 0;
    const px = 56;
    const pw = Math.max(40, w - px - (hasRight ? 54 : 14));
    const py = plotTop;
    const ph = Math.max(40, h - plotTop - 24);

    const leftVals = [];
    leftTraces.forEach((t) => t.data.forEach((v) => { if (Number.isFinite(v)) leftVals.push(v); }));
    leftThresholds.forEach((t) => leftVals.push(t.value));
    bands.forEach((b) => {
      if (b.axis === 'right') return;
      if (Number.isFinite(b.yMin)) leftVals.push(b.yMin);
      if (Number.isFinite(b.yMax)) leftVals.push(b.yMax);
      if (Array.isArray(b.lower)) b.lower.forEach((v) => { if (Number.isFinite(v)) leftVals.push(v); });
      if (Array.isArray(b.upper)) b.upper.forEach((v) => { if (Number.isFinite(v)) leftVals.push(v); });
    });
    const rightVals = [];
    rightTraces.forEach((t) => t.data.forEach((v) => { if (Number.isFinite(v)) rightVals.push(v); }));
    rightThresholds.forEach((t) => rightVals.push(t.value));
    bands.forEach((b) => {
      if (b.axis !== 'right') return;
      if (Number.isFinite(b.yMin)) rightVals.push(b.yMin);
      if (Number.isFinite(b.yMax)) rightVals.push(b.yMax);
    });
    if (!leftVals.length && rightVals.length) rightVals.forEach((v) => leftVals.push(v));
    if (!rightVals.length) {
      leftTraces.forEach((t) => t.data.forEach((v) => { if (Number.isFinite(v)) rightVals.push(v); }));
    }
    const leftAxis = axisRange(leftVals, c.leftMin, c.leftMax);
    const rightAxis = axisRange(rightVals, c.rightMin, c.rightMax);
    const yLeft = (v) => py + (1 - (v - leftAxis.min) / (leftAxis.max - leftAxis.min || 1)) * ph;
    const yRight = (v) => py + (1 - (v - rightAxis.min) / (rightAxis.max - rightAxis.min || 1)) * ph;
    const xAt = (i) => px + (count > 1 ? (i / (count - 1)) * pw : pw / 2);

    const plotTraces = traces.map((t) => ({ ...t, __axis: traceAxis(t), width: clamp(t.width || 2.0, 2.0, 2.4) }));

    canvas.dataset.traceCount = String(plotTraces.length);
    canvas.dataset.traceKeys = plotTraces.map((t) => t.key || t.name || '').join(',');
    const uniqColors = Array.from(new Set(plotTraces.map((t) => t.color)));
    canvas.dataset.traceColors = String(uniqColors.length);
    canvas.dataset.traceColorList = uniqColors.join(',');

    ctx.save();
    ctx.beginPath();
    ctx.rect(px, py, pw, ph);
    ctx.clip();

    // Shaded X windows (e.g., peak tariff)
    (Array.isArray(c.shadeX) ? c.shadeX : []).forEach((s) => {
      if (!s) return;
      const x0 = px + clamp(s.from, 0, 1) * pw;
      const x1 = px + clamp(s.to, 0, 1) * pw;
      ctx.fillStyle = withAlpha(s.color || pal.amber, s.alpha === undefined ? 0.15 : s.alpha);
      ctx.fillRect(Math.min(x0, x1), py, Math.max(1, Math.abs(x1 - x0)), ph);
    });

    // Confidence / statutory bands
    bands.forEach((b) => {
      if (!b) return;
      const yMap = b.axis === 'right' ? yRight : yLeft;
      ctx.fillStyle = withAlpha(b.color || pal.primary, b.alpha === undefined ? 0.11 : b.alpha);
      if (Array.isArray(b.lower) && Array.isArray(b.upper)) {
        ctx.beginPath();
        const n = Math.min(b.lower.length, b.upper.length, count);
        for (let i = 0; i < n; i += 1) {
          const lv = b.lower[i];
          if (!Number.isFinite(lv)) continue;
          const x = xAt(i);
          const y = yMap(lv);
          if (i === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
        for (let i = n - 1; i >= 0; i -= 1) {
          const uv = b.upper[i];
          if (!Number.isFinite(uv)) continue;
          ctx.lineTo(xAt(i), yMap(uv));
        }
        ctx.closePath();
        ctx.fill();
      } else if (Number.isFinite(b.yMin) && Number.isFinite(b.yMax)) {
        const y0 = yMap(b.yMax);
        const y1 = yMap(b.yMin);
        ctx.fillRect(px, y0, pw, Math.max(0, y1 - y0));
      }
    });

    // Vertical & horizontal engineering grid lines
    const xLabels = Array.isArray(c.xLabels) && c.xLabels.length === 5 ? c.xLabels : X_LABELS;
    ctx.lineWidth = 1;
    ctx.strokeStyle = pal.grid;
    for (let t = 0; t < 5; t += 1) {
      const x = Math.round(px + (pw * t) / 4) + 0.5;
      ctx.beginPath();
      ctx.moveTo(x, py);
      ctx.lineTo(x, py + ph);
      ctx.stroke();
    }
    leftAxis.ticks.forEach((tick) => {
      const y = Math.round(yLeft(tick)) + 0.5;
      if (y < py - 1 || y > py + ph + 1) return;
      ctx.beginPath();
      ctx.moveTo(px, y);
      ctx.lineTo(px + pw, y);
      ctx.stroke();
    });

    // Threshold lines
    thresholds.forEach((th) => {
      const axis = th.axis === 'right' ? rightAxis : leftAxis;
      const yMap = th.axis === 'right' ? yRight : yLeft;
      const y = yMap(th.value);
      if (y < py - 1 || y > py + ph + 1) return;
      ctx.save();
      ctx.strokeStyle = th.color || pal.crimson;
      ctx.lineWidth = th.width || 1.4;
      ctx.setLineDash(th.dash || [6, 4]);
      ctx.beginPath();
      ctx.moveTo(px, y + 0.5);
      ctx.lineTo(px + pw, y + 0.5);
      ctx.stroke();
      ctx.restore();
      if (th.label) {
        setFont(ctx, 10.5, 500, false);
        ctx.fillStyle = th.color || pal.crimson;
        ctx.textAlign = 'right';
        ctx.textBaseline = 'bottom';
        ctx.fillText(th.label, px + pw - 3, y - 2);
      }
    });

    // Traces (2 px anti-aliased solid/dashed/dotted polylines)
    plotTraces.forEach((t) => {
      const yMap = t.__axis === 'right' ? yRight : yLeft;
      const dash = Array.isArray(t.dash) ? t.dash : [];
      ctx.save();
      ctx.strokeStyle = t.color;
      ctx.lineWidth = t.width;
      ctx.lineJoin = 'round';
      ctx.lineCap = 'round';
      if (dash.length) ctx.setLineDash(dash);
      if (t.area) {
        ctx.beginPath();
        let started = false;
        t.data.forEach((v, i) => {
          if (!Number.isFinite(v)) return;
          const x = xAt(i);
          const y = yMap(v);
          if (!started) {
            ctx.moveTo(x, y);
            started = true;
          } else ctx.lineTo(x, y);
        });
        if (started) {
          ctx.lineTo(xAt(t.data.length - 1), py + ph);
          ctx.lineTo(xAt(0), py + ph);
          ctx.closePath();
          ctx.fillStyle = withAlpha(t.color, 0.1);
          ctx.fill();
        }
      }
      ctx.beginPath();
      let started = false;
      t.data.forEach((v, i) => {
        if (!Number.isFinite(v)) return;
        const x = xAt(i);
        const y = yMap(v);
        if (!started) {
          ctx.moveTo(x, y);
          started = true;
        } else ctx.lineTo(x, y);
      });
      ctx.stroke();
      ctx.restore();
      // Latest sample tip dot
      const lastV = t.data[t.data.length - 1];
      if (Number.isFinite(lastV)) {
        const lx = xAt(t.data.length - 1);
        const ly = yMap(lastV);
        ctx.fillStyle = t.color;
        ctx.strokeStyle = pal.ring;
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.arc(lx, ly, 2.4, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
      }
    });

    // Live current-hour / event marker
    if (Number.isFinite(c.markerIndex)) {
      const mi = clamp(c.markerIndex, 0, count - 1);
      const mx = Math.round(xAt(mi)) + 0.5;
      ctx.save();
      ctx.strokeStyle = c.markerColor || pal.crimson;
      ctx.lineWidth = 1.5;
      ctx.setLineDash([4, 3]);
      ctx.beginPath();
      ctx.moveTo(mx, py);
      ctx.lineTo(mx, py + ph);
      ctx.stroke();
      ctx.restore();
    }

    // Synchronized hover crosshair & data dots
    let hoverIndex = -1;
    if (syncHover.ratio !== null && syncHover.ratio !== undefined) {
      hoverIndex = clamp(Math.round(syncHover.ratio * (count - 1)), 0, count - 1);
    }
    if (hoverIndex >= 0) {
      const hx = xAt(hoverIndex);
      ctx.save();
      ctx.strokeStyle = withAlpha(pal.text, 0.55);
      ctx.lineWidth = 1.1;
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(Math.round(hx) + 0.5, py);
      ctx.lineTo(Math.round(hx) + 0.5, py + ph);
      ctx.stroke();
      ctx.restore();
      plotTraces.forEach((t) => {
        const v = t.data[hoverIndex];
        if (!Number.isFinite(v)) return;
        const yMap = t.__axis === 'right' ? yRight : yLeft;
        const yy = yMap(v);
        ctx.fillStyle = t.color;
        ctx.strokeStyle = pal.ring;
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.arc(hx, yy, 3.3, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
      });
    }
    ctx.restore();

    // Left & right axis tick labels
    setFont(ctx, 10.5, 500, false);
    ctx.textBaseline = 'middle';
    ctx.fillStyle = pal.textSoft;
    const lDec = tickDecimals(leftAxis.step);
    leftAxis.ticks.forEach((tick) => {
      const y = yLeft(tick);
      if (y < py - 2 || y > py + ph + 2) return;
      ctx.textAlign = 'right';
      ctx.fillText(formatValue(tick, lDec), px - 6, y);
    });
    if (hasRight) {
      const rDec = tickDecimals(rightAxis.step);
      const rTicks = rightAxis.ticks.filter((tick) => {
        const y = yRight(tick);
        return y >= py - 2 && y <= py + ph + 2;
      });
      rTicks.forEach((tick) => {
        const y = yRight(tick);
        ctx.textAlign = 'left';
        ctx.fillText(formatValue(tick, rDec), px + pw + 6, y);
      });
    }
    // X-axis time labels
    ctx.textBaseline = 'middle';
    ctx.textAlign = 'center';
    for (let t = 0; t < 5; t += 1) {
      ctx.textAlign = t === 0 ? 'left' : t === 4 ? 'right' : 'center';
      ctx.fillText(xLabels[t], px + (pw * t) / 4, h - 7);
    }
    // Engineering axis unit labels
    setFont(ctx, 10.5, 500, false);
    if (c.leftUnit) {
      ctx.textAlign = 'left';
      ctx.fillText(c.leftUnit, 4, h - 7);
    }
    if (c.rightUnit && hasRight) {
      ctx.textAlign = 'right';
      ctx.fillText(c.rightUnit, w - 4, h - 7);
    }

    // Baked inline multi-channel legend (crisp halo, right padding reserved for close on Graph 1)
    legend.items.forEach((item) => {
      const t = item.trace;
      ctx.save();
      ctx.strokeStyle = t.color;
      ctx.lineWidth = 2.1;
      ctx.lineCap = 'round';
      if (Array.isArray(t.dash) && t.dash.length) ctx.setLineDash(t.dash);
      ctx.beginPath();
      ctx.moveTo(item.x, item.y);
      ctx.lineTo(item.x + item.sw, item.y);
      ctx.stroke();
      ctx.restore();
      setFont(ctx, 11.5, 600, false);
      ctx.fillStyle = pal.text;
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      ctx.fillText(item.text, item.x + item.sw + 3, item.y);
    });

    // Hover readout tooltip (hovered graph only, values at exact synchronized timestamp)
    const localHover = canvas.__gmHover && canvas.__gmHover.active ? canvas.__gmHover : null;
    if (localHover && hoverIndex >= 0) {
      const header =
        c.timeMode === 'hours'
          ? `${String(hoverIndex).padStart(2, '0')}:00`
          : hoverIndex >= count - 1
            ? 'NOW'
            : `-${count - 1 - hoverIndex}s`;
      const lines = [{ text: header, header: true }];
      plotTraces.forEach((t) => {
        const v = t.data[hoverIndex];
        if (!Number.isFinite(v)) return;
        lines.push({
          text: `${t.key || t.name || 'Trace'} ${formatValue(v, t.digits)}${t.unit ? ' ' + t.unit : ''}`,
          color: t.color
        });
      });
      drawHoverTooltip(ctx, pal, localHover.mx, localHover.my, lines, { w, h });
    }

    canvas.__gmCfg = cfg;
    canvas.__gmCssW = w;
    canvas.__gmCssH = h;
    canvas.__gmGeom = {
      px,
      py,
      pw,
      ph,
      count,
      hit: (mx, my) => {
        if (mx < px - 4 || mx > px + pw + 4 || my < py - 4 || my > py + ph + 4) return null;
        const i = clamp(Math.round(((mx - px) / pw) * (count - 1)), 0, count - 1);
        return { key: i, i, mx, my };
      }
    };
    mounted.set(canvas, true);
    if (!canvas.__gmHoverBound) bindHover(canvas);
    return { width: w, height: h };
  }

  function drawHoverTooltip(ctx, pal, x, y, lines, bounds) {
    if (!lines || !lines.length) return;
    const padX = 8;
    const padY = 6;
    const lineH = 16;
    let maxLineW = 0;
    lines.forEach((line) => {
      setFont(ctx, 10.5, line.header ? 700 : 600, false);
      const sw = line.header ? 0 : 10;
      maxLineW = Math.max(maxLineW, sw + ctx.measureText(line.text).width);
    });
    const boxW = Math.min(bounds.w - 8, Math.max(110, maxLineW + padX * 2));
    const boxH = lines.length * lineH + padY * 2 - 2;
    let bx = x + 12;
    let by = y - boxH - 10;
    if (bx + boxW > bounds.w - 4) bx = x - boxW - 12;
    if (bx < 4) bx = 4;
    if (by < 4) by = y + 12;
    if (by + boxH > bounds.h - 4) by = bounds.h - 4 - boxH;
    ctx.save();
    const prevHalo = ctx.__gmHaloColor;
    ctx.__gmHaloColor = pal.textHalo;
    ctx.fillStyle = pal.tooltipBg;
    roundRectPath(ctx, bx, by, boxW, boxH, 6);
    ctx.fill();
    ctx.strokeStyle = pal.tooltipBorder;
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.textBaseline = 'middle';
    lines.forEach((line, idx) => {
      const cy = by + padY + idx * lineH + lineH / 2 - 1;
      if (!line.header) {
        ctx.fillStyle = line.color || pal.tooltipText;
        roundRectPath(ctx, bx + padX, cy - 3, 6, 6, 1.5);
        ctx.fill();
      }
      setFont(ctx, 10.5, line.header ? 700 : 600, false);
      ctx.fillStyle = pal.tooltipText;
      ctx.textAlign = 'left';
      ctx.globalAlpha = line.header ? 0.8 : 1;
      ctx.fillText(line.text, bx + padX + (line.header ? 0 : 10), cy);
      ctx.globalAlpha = 1;
    });
    ctx.__gmHaloColor = prevHalo;
    ctx.restore();
  }

  function redrawMountedCharts() {
    Array.from(mounted.keys()).forEach((canvas) => {
      if (!canvas.isConnected) {
        mounted.delete(canvas);
        return;
      }
      if (canvas.__gmCfg) drawMultiTraceChart(canvas, canvas.__gmCfg);
    });
  }

  function bindHover(canvas) {
    if (canvas.__gmHoverBound) return;
    canvas.__gmHoverBound = true;
    canvas.addEventListener('mousemove', (ev) => {
      const geom = canvas.__gmGeom;
      if (!geom) return;
      const rect = canvas.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const mx = ((ev.clientX - rect.left) * canvas.__gmCssW) / rect.width;
      const my = ((ev.clientY - rect.top) * canvas.__gmCssH) / rect.height;
      if (mx < geom.px - 4 || mx > geom.px + geom.pw + 4 || my < geom.py - 4 || my > geom.py + geom.ph + 4) {
        return;
      }
      const ratio = clamp((mx - geom.px) / geom.pw, 0, 1);
      syncHover.ratio = ratio;
      syncHover.owner = canvas;
      mounted.forEach((_v, c) => {
        c.__gmHover = c === canvas ? { active: true, ratio, mx, my } : c.__gmHover && c.__gmHover.active ? { active: false } : c.__gmHover || null;
      });
      redrawMountedCharts();
    });
    canvas.addEventListener('mouseleave', () => {
      const wasActive = canvas.__gmHover && canvas.__gmHover.active;
      canvas.__gmHover = null;
      if (syncHover.owner === canvas || wasActive) {
        syncHover.ratio = null;
        syncHover.owner = null;
        mounted.forEach((_v, c) => {
          if (c.__gmHover) c.__gmHover = { active: false };
        });
        redrawMountedCharts();
      }
    });
  }

  function resetHoverSync() {
    syncHover.ratio = null;
    syncHover.owner = null;
    mounted.forEach((_v, c) => {
      c.__gmHover = null;
    });
    mounted.clear();
  }

  if (document.fonts && document.fonts.ready && typeof document.fonts.ready.then === 'function') {
    document.fonts.ready
      .then(() => {
        redrawMountedCharts();
      })
      .catch(() => {});
  }
  window.addEventListener('load', () => redrawMountedCharts(), { once: true });

  window.TELEMETRY_PALETTES = TELEMETRY_PALETTES;
  window.GRIDMIND_TELEMETRY_CHARTS = {
    TELEMETRY_PALETTES,
    palette,
    drawMultiTraceChart,
    resetHoverSync
  };
})();
