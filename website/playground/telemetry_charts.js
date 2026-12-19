/*
 * GRIDMIND · High-DPI Canvas + SVG Industrial Visualization Library
 * Step 03 — native telemetry charts, gauges, phasors, harmonics, SLD, scatter & heatmaps.
 * Zero external chart libraries. Every primitive is theme-synchronised via TELEMETRY_PALETTES.
 */
(function () {
  'use strict';

  const TELEMETRY_PALETTES = {
    day: {
      surface: 'rgba(255, 255, 255, 0.96)',
      border: '#dbe3ee',
      shadow: '0 18px 42px rgba(15, 23, 42, 0.14)',
      card: '#f8fafc',
      cardBorder: '#e2e8f0',
      text: '#0f172a',
      textSoft: '#475569',
      muted: '#64748b',
      grid: 'rgba(148, 163, 184, 0.28)',
      primary: '#0284c7',
      emerald: '#059669',
      amber: '#d97706',
      crimson: '#dc2626',
      violet: '#7c3aed',
      phaseR: '#dc2626',
      phaseY: '#d97706',
      phaseB: '#2563eb',
      track: 'rgba(148, 163, 184, 0.25)',
      tooltipBg: '#0f172a',
      tooltipText: '#f8fafc',
      tooltipBorder: '#334155',
      textHalo: 'rgba(255, 255, 255, 0.86)',
      svgBox: 'rgba(255, 255, 255, 0.46)',
      svgBoxBorder: 'rgba(15, 23, 42, 0.16)',
      heatCool: '#059669',
      heatMid: '#d97706',
      heatHot: '#dc2626'
    },
    cad: {
      surface: 'rgba(248, 250, 252, 0.97)',
      border: '#cbd5e1',
      shadow: '0 16px 36px rgba(15, 23, 42, 0.12)',
      card: '#ffffff',
      cardBorder: '#cbd5e1',
      text: '#0f172a',
      textSoft: '#334155',
      muted: '#64748b',
      grid: 'rgba(100, 116, 139, 0.24)',
      primary: '#0369a1',
      emerald: '#0f766e',
      amber: '#b45309',
      crimson: '#b91c1c',
      violet: '#4f46e5',
      phaseR: '#b91c1c',
      phaseY: '#b45309',
      phaseB: '#1d4ed8',
      track: 'rgba(100, 116, 139, 0.2)',
      tooltipBg: '#0f172a',
      tooltipText: '#f8fafc',
      tooltipBorder: '#334155',
      textHalo: 'rgba(255, 255, 255, 0.86)',
      svgBox: 'rgba(255, 255, 255, 0.46)',
      svgBoxBorder: 'rgba(15, 23, 42, 0.16)',
      heatCool: '#0f766e',
      heatMid: '#b45309',
      heatHot: '#b91c1c'
    },
    night: {
      surface: 'rgba(11, 12, 15, 0.96)',
      border: '#22252C',
      shadow: '0 20px 50px rgba(0, 0, 0, 0.72)',
      card: '#111318',
      cardBorder: '#1e222b',
      text: '#f8fafc',
      textSoft: '#cbd5e1',
      muted: '#7c8596',
      grid: 'rgba(255, 255, 255, 0.08)',
      primary: '#38bdf8',
      emerald: '#22c55e',
      amber: '#f59e0b',
      crimson: '#f87171',
      violet: '#a78bfa',
      phaseR: '#f87171',
      phaseY: '#fbbf24',
      phaseB: '#60a5fa',
      track: 'rgba(255, 255, 255, 0.10)',
      tooltipBg: 'rgba(248, 250, 252, 0.97)',
      tooltipText: '#0b0c0f',
      tooltipBorder: '#cbd5e1',
      textHalo: 'rgba(0, 0, 0, 0.84)',
      svgBox: 'rgba(5, 6, 8, 0.48)',
      svgBoxBorder: 'rgba(255, 255, 255, 0.14)',
      heatCool: '#22c55e',
      heatMid: '#f59e0b',
      heatHot: '#f87171'
    }
  };

  const FONT_SANS = '"Barlow", "Helvetica Neue", Arial, sans-serif';
  const FONT_MONO = '"IBM Plex Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';
  const SERIES_FALLBACK = ['primary', 'emerald', 'amber', 'violet', 'crimson'];

  function palette(theme) {
    return TELEMETRY_PALETTES[theme] || TELEMETRY_PALETTES.day;
  }

  function clamp(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v));
  }

  function fmt(value, digits) {
    if (!Number.isFinite(value)) return '—';
    const d = digits === undefined ? 1 : digits;
    const s = Number(value).toFixed(d);
    return s.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  }

  function fmtAxis(value, span) {
    if (!Number.isFinite(value)) return '—';
    const abs = Math.abs(value);
    if (abs >= 10000) return (value / 1000).toFixed(0) + 'k';
    if (abs >= 1000) return (value / 1000).toFixed(1) + 'k';
    if (span < 1.5) return value.toFixed(2);
    if (span < 12) return value.toFixed(1);
    return value.toFixed(0);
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

  function mixColor(a, b, t) {
    const ra = hexToRgb(a) || [100, 116, 139];
    const rb = hexToRgb(b) || [15, 23, 42];
    const k = clamp(t, 0, 1);
    return `rgb(${Math.round(ra[0] + (rb[0] - ra[0]) * k)},${Math.round(ra[1] + (rb[1] - ra[1]) * k)},${Math.round(ra[2] + (rb[2] - ra[2]) * k)})`;
  }

  function heatColor(pal, value) {
    const t = clamp(value / 100, 0, 1);
    if (t <= 0.55) return mixColor(pal.heatCool, pal.heatMid, t / 0.55);
    return mixColor(pal.heatMid, pal.heatHot, (t - 0.55) / 0.45);
  }

  function setFont(ctx, size, weight, mono) {
    ctx.font = `${weight || 500} ${size}px ${mono ? FONT_MONO : FONT_SANS}`;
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
    const cssW = Math.max(
      1,
      Math.round((cfg && cfg.width) || rect.width || canvas.clientWidth || (parentRect && parentRect.width) || 320)
    );
    const cssH = Math.max(
      1,
      Math.round((cfg && cfg.height) || rect.height || canvas.clientHeight || (parentRect && parentRect.height) || 150)
    );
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

  // ── Hover canvas tooltip plumbing ─────────────────────────────────────────
  function bindHover(canvas) {
    if (canvas.__gmHoverBound) return;
    canvas.__gmHoverBound = true;
    let raf = 0;
    let pending = null;
    const flush = () => {
      raf = 0;
      const geom = canvas.__gmGeom;
      if (!geom || !canvas.__gmRedraw || !pending) return;
      const rect = canvas.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const x = ((pending.clientX - rect.left) * canvas.__gmCssW) / rect.width;
      const y = ((pending.clientY - rect.top) * canvas.__gmCssH) / rect.height;
      const hit = geom.hit ? geom.hit(x, y) : null;
      const prevKey = canvas.__gmHover ? String(canvas.__gmHover.key) : '';
      const nextKey = hit ? String(hit.key) : '';
      canvas.__gmHover = hit || null;
      if (hit || prevKey !== nextKey) canvas.__gmRedraw();
    };
    canvas.addEventListener('mousemove', (ev) => {
      pending = { clientX: ev.clientX, clientY: ev.clientY };
      if (!raf) raf = window.requestAnimationFrame(flush);
    });
    canvas.addEventListener('mouseleave', () => {
      if (canvas.__gmHover) {
        canvas.__gmHover = null;
        if (canvas.__gmRedraw) canvas.__gmRedraw();
      }
    });
  }

  function registerHover(canvas, cssW, cssH, geom, redraw) {
    canvas.__gmCssW = cssW;
    canvas.__gmCssH = cssH;
    canvas.__gmGeom = geom;
    canvas.__gmRedraw = redraw;
    bindHover(canvas);
  }

  function drawTooltip(ctx, pal, x, y, lines, bounds) {
    if (!lines || !lines.length) return;
    const padX = 7;
    const padY = 5;
    const lineH = 12;
    let maxW = 0;
    lines.forEach((line) => {
      setFont(ctx, 9.2, line.weight || 500, true);
      maxW = Math.max(maxW, ctx.measureText(line.text).width);
    });
    const boxW = Math.min(bounds.w - 8, Math.max(78, maxW + padX * 2));
    const boxH = lines.length * lineH + padY * 2 - 2;
    let bx = x + 10;
    let by = y - boxH - 8;
    if (bx + boxW > bounds.w - 4) bx = x - boxW - 10;
    if (bx < 4) bx = 4;
    if (by < 4) by = y + 10;
    if (by + boxH > bounds.h - 4) by = bounds.h - 4 - boxH;
    ctx.save();
    const prevHalo = ctx.__gmHaloColor;
    ctx.__gmHaloColor = pal.tooltipBg;
    ctx.fillStyle = pal.tooltipBg;
    roundRectPath(ctx, bx, by, boxW, boxH, 5);
    ctx.fill();
    ctx.strokeStyle = pal.tooltipBorder;
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    lines.forEach((line, idx) => {
      setFont(ctx, 9.2, line.weight || 500, true);
      ctx.fillStyle = line.color || pal.tooltipText;
      ctx.fillText(truncateText(ctx, line.text, boxW - padX * 2), bx + padX, by + padY + idx * lineH + lineH / 2 - 1);
    });
    ctx.__gmHaloColor = prevHalo;
    ctx.restore();
  }

  function niceCeil(value) {
    if (!Number.isFinite(value) || value <= 0) return 1;
    const exp = Math.pow(10, Math.floor(Math.log10(value)));
    const frac = value / exp;
    let nice = 10;
    if (frac <= 1) nice = 1;
    else if (frac <= 2) nice = 2;
    else if (frac <= 2.5) nice = 2.5;
    else if (frac <= 5) nice = 5;
    return nice * exp;
  }

  // ── 1. Rolling multi-series time-series waveform ──────────────────────────
  function drawTimeSeriesWaveform(canvas, cfg) {
    const c = cfg || {};
    const pal = palette(c.theme);
    const { ctx, w, h } = prepareCanvas(canvas, c);
    const series = Array.isArray(c.series) ? c.series.filter((s) => s && Array.isArray(s.data) && s.data.length) : [];
    if (!series.length) return { width: w, height: h };
    const count = series[0].data.length;
    const tess = Array.isArray(c.thresholds) ? c.thresholds : [];
    const limits = Array.isArray(c.limitLines) ? c.limitLines : [];
    let dataMin = Infinity;
    let dataMax = -Infinity;
    series.forEach((s) => {
      s.data.forEach((v) => {
        if (!Number.isFinite(v)) return;
        if (v < dataMin) dataMin = v;
        if (v > dataMax) dataMax = v;
      });
    });
    if (c.band) {
      if (Array.isArray(c.band.lower) && Array.isArray(c.band.upper)) {
        c.band.lower.forEach((v, i) => {
          if (Number.isFinite(v)) dataMin = Math.min(dataMin, v);
          const u = c.band.upper[i];
          if (Number.isFinite(u)) dataMax = Math.max(dataMax, u);
        });
      } else {
        if (Number.isFinite(c.band.yMin)) dataMin = Math.min(dataMin, c.band.yMin);
        if (Number.isFinite(c.band.yMax)) dataMax = Math.max(dataMax, c.band.yMax);
      }
    }
    limits.forEach((l) => {
      if (Number.isFinite(l.value)) {
        dataMin = Math.min(dataMin, l.value);
        dataMax = Math.max(dataMax, l.value);
      }
    });
    let yMin = Number.isFinite(c.yMin) ? c.yMin : dataMin;
    let yMax = Number.isFinite(c.yMax) ? c.yMax : dataMax;
    if (!Number.isFinite(yMin) || !Number.isFinite(yMax)) {
      yMin = 0;
      yMax = 1;
    }
    if (!Number.isFinite(c.yMin) && !Number.isFinite(c.yMax)) {
      const span0 = yMax - yMin || Math.max(1, Math.abs(yMax));
      yMin -= span0 * 0.08;
      yMax += span0 * 0.08;
      if (dataMin >= 0 && yMin < 0 && dataMin >= 0) yMin = 0;
    }
    if (yMax <= yMin) yMax = yMin + 1;
    const m = { left: 44, right: 10, top: 24, bottom: 18 };
    const px = m.left;
    const py = m.top;
    const pw = Math.max(20, w - m.left - m.right);
    const ph = Math.max(20, h - m.top - m.bottom);
    const xAt = (i) => px + (count > 1 ? (i / (count - 1)) * pw : pw / 2);
    const yAt = (v) => py + (1 - (v - yMin) / (yMax - yMin)) * ph;
    const baseValue = yMin < 0 && yMax > 0 ? 0 : yMin;
    const baseY = clamp(yAt(baseValue), py, py + ph);

    // Minimal metric readout (label · live value)
    if (c.readout) {
      setFont(ctx, 9.6, 700, true);
      ctx.fillStyle = pal.text;
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      ctx.fillText(truncateText(ctx, String(c.readout), w - 16), 8, 11);
    }

    // Grid + Y ticks
    ctx.textBaseline = 'middle';
    for (let t = 0; t <= 3; t += 1) {
      const val = yMin + ((yMax - yMin) * t) / 3;
      const y = yAt(val);
      ctx.strokeStyle = pal.grid;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(px, y + 0.5);
      ctx.lineTo(px + pw, y + 0.5);
      ctx.stroke();
      setFont(ctx, 8, 500, true);
      ctx.fillStyle = pal.muted;
      ctx.textAlign = 'right';
      ctx.fillText(fmtAxis(val, yMax - yMin), px - 5, y);
    }
    // X ticks
    const xLabels = c.xLabels && c.xLabels.length === 5 ? c.xLabels : ['-60s', '-45s', '-30s', '-15s', 'NOW'];
    for (let t = 0; t < 5; t += 1) {
      const x = px + (pw * t) / 4;
      ctx.strokeStyle = pal.grid;
      ctx.globalAlpha = 0.55;
      ctx.beginPath();
      ctx.moveTo(x + 0.5, py);
      ctx.lineTo(x + 0.5, py + ph);
      ctx.stroke();
      ctx.globalAlpha = 1;
      setFont(ctx, 8, 500, true);
      ctx.fillStyle = pal.muted;
      ctx.textAlign = t === 0 ? 'left' : t === 4 ? 'right' : 'center';
      ctx.fillText(xLabels[t], x, h - 8);
    }
    if (yMin < 0 && yMax > 0) {
      ctx.strokeStyle = pal.muted;
      ctx.globalAlpha = 0.5;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(px, yAt(0) + 0.5);
      ctx.lineTo(px + pw, yAt(0) + 0.5);
      ctx.stroke();
      ctx.globalAlpha = 1;
    }

    // Shaded confidence / statutory bands
    ctx.save();
    ctx.beginPath();
    ctx.rect(px, py, pw, ph);
    ctx.clip();
    if (c.band) {
      const bandColor = c.band.color || pal.primary;
      ctx.fillStyle = withAlpha(bandColor, c.band.opacity === undefined ? 0.11 : c.band.opacity);
      if (Array.isArray(c.band.lower) && Array.isArray(c.band.upper)) {
        ctx.beginPath();
        for (let i = 0; i < count; i += 1) {
          const lv = c.band.lower[i];
          const x = xAt(i);
          const y = yAt(Number.isFinite(lv) ? lv : yMin);
          if (i === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
        for (let i = count - 1; i >= 0; i -= 1) {
          const uv = c.band.upper[i];
          ctx.lineTo(xAt(i), yAt(Number.isFinite(uv) ? uv : yMin));
        }
        ctx.closePath();
        ctx.fill();
      } else if (Number.isFinite(c.band.yMin) && Number.isFinite(c.band.yMax)) {
        const yTop = yAt(c.band.yMax);
        const yBot = yAt(c.band.yMin);
        ctx.fillRect(px, yTop, pw, Math.max(0, yBot - yTop));
      }
    }
    if (Array.isArray(tess) && tess.length) {
      tess.forEach((zone) => {
        if (!zone || !Number.isFinite(zone.from) || !Number.isFinite(zone.to)) return;
        const yTop = yAt(zone.to);
        const yBot = yAt(zone.from);
        ctx.fillStyle = withAlpha(zone.color || pal.amber, zone.opacity === undefined ? 0.22 : zone.opacity);
        ctx.fillRect(px, yTop, pw, Math.max(1, yBot - yTop));
      });
    }

    // Limit lines
    limits.forEach((line) => {
      if (!line || !Number.isFinite(line.value)) return;
      const y = yAt(line.value);
      if (y < py - 1 || y > py + ph + 1) return;
      ctx.save();
      ctx.strokeStyle = line.color || pal.crimson;
      ctx.lineWidth = line.width || 1.5;
      ctx.setLineDash(line.dash || [4, 3]);
      ctx.beginPath();
      ctx.moveTo(px, y);
      ctx.lineTo(px + pw, y);
      ctx.stroke();
      ctx.restore();
    });

    // Series rendering
    const drawSeriesPath = (data, color, lineWidth, dash, areaFill, zeroBaseY) => {
      if (areaFill) {
        ctx.beginPath();
        for (let i = 0; i < data.length; i += 1) {
          const x = xAt(i);
          const y = yAt(data[i]);
          if (i === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
        ctx.lineTo(xAt(data.length - 1), zeroBaseY);
        ctx.lineTo(xAt(0), zeroBaseY);
        ctx.closePath();
        ctx.fillStyle = withAlpha(color, 0.13);
        ctx.fill();
      }
      ctx.save();
      ctx.strokeStyle = color;
      ctx.lineWidth = clamp(lineWidth || 2.2, 2.0, 2.4);
      ctx.lineJoin = 'round';
      ctx.lineCap = 'round';
      if (dash) ctx.setLineDash(dash);
      ctx.beginPath();
      let started = false;
      for (let i = 0; i < data.length; i += 1) {
        const v = data[i];
        if (!Number.isFinite(v)) continue;
        const x = xAt(i);
        const y = yAt(v);
        if (!started) {
          ctx.moveTo(x, y);
          started = true;
        } else ctx.lineTo(x, y);
      }
      ctx.stroke();
      ctx.restore();
    };

    series.forEach((s, sIdx) => {
      const color = s.color || pal[SERIES_FALLBACK[sIdx % SERIES_FALLBACK.length]] || pal.primary;
      if (s.splitSign) {
        const posColor = s.positiveColor || pal.emerald;
        const negColor = s.negativeColor || pal.primary;
        const data = s.data;
        const baseZeroY = yAt(0);
        // Fill contiguous sign runs to zero line
        let runStart = 0;
        const signOf = (v) => (v >= 0 ? 1 : -1);
        while (runStart < data.length) {
          let runEnd = runStart;
          const sign = signOf(data[runStart] || 0);
          while (runEnd + 1 < data.length && signOf(data[runEnd + 1] || 0) === sign) runEnd += 1;
          const seg = data.slice(runStart, runEnd + 1);
          drawSeriesPath(seg, sign >= 0 ? posColor : negColor, s.width || 2.2, s.dash, true, baseZeroY);
          if (runStart > 0 || runEnd < data.length - 1) {
            // Draw segments in absolute x positions
            ctx.save();
            ctx.strokeStyle = sign >= 0 ? posColor : negColor;
            ctx.lineWidth = clamp(s.width || 2.2, 2.0, 2.4);
            ctx.lineJoin = 'round';
            ctx.lineCap = 'round';
            if (s.dash) ctx.setLineDash(s.dash);
            ctx.beginPath();
            for (let i = runStart; i <= runEnd; i += 1) {
              const x = xAt(i);
              const y = yAt(data[i]);
              if (i === runStart) ctx.moveTo(x, y);
              else ctx.lineTo(x, y);
            }
            ctx.stroke();
            ctx.restore();
          }
          runStart = runEnd + 1;
        }
        const last = s.data[s.data.length - 1];
        const tipColor = last >= 0 ? posColor : negColor;
        const lx = xAt(s.data.length - 1);
        const ly = yAt(last);
        const pulse = c.pulse === undefined ? 0.55 : c.pulse;
        ctx.fillStyle = withAlpha(tipColor, 0.22 + 0.12 * pulse);
        ctx.beginPath();
        ctx.arc(lx, ly, 5 + pulse * 2.4, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = tipColor;
        ctx.strokeStyle = pal.card;
        ctx.lineWidth = 1.4;
        ctx.beginPath();
        ctx.arc(lx, ly, 2.5, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        return;
      }
      const data = s.data;
      if (s.area !== false) drawSeriesPath(data, color, s.width || 2.2, s.dash, true, baseY);
      else drawSeriesPath(data, color, s.width || 2.2, s.dash, false, baseY);
      // Tip pulse
      const lastV = data[data.length - 1];
      if (Number.isFinite(lastV)) {
        const lx = xAt(data.length - 1);
        const ly = yAt(lastV);
        const pulse = c.pulse === undefined ? 0.55 : c.pulse;
        ctx.fillStyle = withAlpha(color, 0.2 + 0.12 * pulse);
        ctx.beginPath();
        ctx.arc(lx, ly, 4.2 + pulse * 2.2, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = color;
        ctx.strokeStyle = pal.card;
        ctx.lineWidth = 1.4;
        ctx.beginPath();
        ctx.arc(lx, ly, 2.4, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
      }
    });
    ctx.restore();

    // Hover crosshair + tooltip
    const hover = canvas.__gmHover;
    if (hover && Number.isFinite(hover.i) && hover.i >= 0 && hover.i < count) {
      const hi = hover.i;
      const hx = xAt(hi);
      ctx.save();
      ctx.strokeStyle = withAlpha(pal.text, 0.4);
      ctx.lineWidth = 1;
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(hx + 0.5, py);
      ctx.lineTo(hx + 0.5, py + ph);
      ctx.stroke();
      ctx.setLineDash([]);
      const tipLines = [{ text: hi >= count - 1 ? 'NOW' : `-${count - 1 - hi}s`, color: pal.textSoft, weight: 600 }];
      series.forEach((s, idx) => {
        const v = s.data[hi];
        if (!Number.isFinite(v)) return;
        const color = s.color || pal[SERIES_FALLBACK[idx % SERIES_FALLBACK.length]] || pal.primary;
        const yy = yAt(v);
        ctx.fillStyle = color;
        ctx.strokeStyle = pal.card;
        ctx.lineWidth = 1.4;
        ctx.beginPath();
        ctx.arc(hx, yy, 3.2, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        const unit = s.unit !== undefined ? s.unit : c.unit || '';
        tipLines.push({
          text: `${s.name || 'Series'}: ${fmt(v, s.digits === undefined ? 2 : s.digits)}${unit ? ' ' + unit : ''}`,
          color: pal.tooltipText
        });
      });
      drawTooltip(ctx, pal, hx, Number.isFinite(hover.my) ? hover.my : py + 12, tipLines, { w, h });
      ctx.restore();
    }

    registerHover(
      canvas,
      w,
      h,
      {
        hit: (mx, my) => {
          if (mx < px - 4 || mx > px + pw + 4 || my < py - 6 || my > py + ph + 8) return null;
          const idx = Math.round(clamp((mx - px) / pw, 0, 1) * (count - 1));
          return { key: idx, i: idx, mx, my };
        }
      },
      () => drawTimeSeriesWaveform(canvas, cfg)
    );
    return { width: w, height: h };
  }

  // ── 2. Radial arc gauge ───────────────────────────────────────────────────
  function drawRadialArcGauge(canvas, cfg) {
    const c = cfg || {};
    const pal = palette(c.theme);
    const { ctx, w, h } = prepareCanvas(canvas, c);
    const min = Number.isFinite(c.min) ? c.min : 0;
    const max = Number.isFinite(c.max) ? c.max : 100;
    const value = clamp(Number.isFinite(c.value) ? c.value : min, min, max);
    const frac = (value - min) / (max - min || 1);
    const zones =
      Array.isArray(c.zones) && c.zones.length
        ? c.zones
        : [{ from: min, to: max, color: pal.primary }];
    const startA = (150 * Math.PI) / 180;
    const sweepA = (240 * Math.PI) / 180;
    const cx = w / 2;
    const labelY = 11;
    const cy = h * 0.62;
    const radius = Math.max(20, Math.min(w * 0.37, h * 0.37));
    const valA = startA + sweepA * frac;

    // Gauge label
    if (c.label) {
      setFont(ctx, 8.8, 700, false);
      ctx.fillStyle = pal.text;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(truncateText(ctx, c.label, w - 8), cx, labelY);
    }
    // Track
    ctx.lineCap = 'round';
    ctx.strokeStyle = pal.track;
    ctx.lineWidth = 7;
    ctx.beginPath();
    ctx.arc(cx, cy, radius, startA, startA + sweepA);
    ctx.stroke();
    // Threshold zones
    zones.forEach((zone) => {
      const zf0 = clamp((zone.from - min) / (max - min || 1), 0, 1);
      const zf1 = clamp((zone.to - min) / (max - min || 1), 0, 1);
      if (zf1 <= zf0) return;
      ctx.strokeStyle = withAlpha(zone.color, 0.42);
      ctx.lineWidth = 7;
      ctx.lineCap = 'butt';
      ctx.beginPath();
      ctx.arc(cx, cy, radius, startA + sweepA * zf0, startA + sweepA * zf1);
      ctx.stroke();
    });
    // Progress arc + active color
    let statusColor = pal.primary;
    for (let i = 0; i < zones.length; i += 1) {
      if (value >= zones[i].from && value <= zones[i].to) {
        statusColor = zones[i].color;
        break;
      }
    }
    ctx.strokeStyle = statusColor;
    ctx.lineWidth = 4.5;
    ctx.lineCap = 'round';
    ctx.beginPath();
    ctx.arc(cx, cy, radius, startA, valA);
    ctx.stroke();
    // Ticks
    for (let t = 0; t <= 8; t += 1) {
      const a = startA + (sweepA * t) / 8;
      const major = t === 0 || t === 4 || t === 8;
      const r0 = radius - 9.5;
      const r1 = radius - (major ? 5.2 : 6.8);
      ctx.strokeStyle = major ? pal.muted : pal.grid;
      ctx.lineWidth = major ? 1.1 : 0.9;
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(a) * r0, cy + Math.sin(a) * r0);
      ctx.lineTo(cx + Math.cos(a) * r1, cy + Math.sin(a) * r1);
      ctx.stroke();
    }
    // Tip marker
    ctx.fillStyle = statusColor;
    ctx.strokeStyle = pal.card;
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    ctx.arc(cx + Math.cos(valA) * radius, cy + Math.sin(valA) * radius, 4, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
    // Value
    const digits = Number.isFinite(c.digits) ? c.digits : 1;
    const valueSize = Math.max(14, Math.min(20, w * 0.165));
    setFont(ctx, valueSize, 700, true);
    ctx.fillStyle = pal.text;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(fmt(value, digits), cx, cy - 3);
    if (c.unit) {
      setFont(ctx, 8, 700, true);
      ctx.fillStyle = pal.textSoft;
      ctx.fillText(c.unit, cx, cy + valueSize * 0.56);
    }
    return { width: w, height: h, statusColor };
  }

  // ── 3. Three-phase / single-phase phasor diagram ──────────────────────────
  function drawPhasorDiagram(canvas, cfg) {
    const c = cfg || {};
    const pal = palette(c.theme);
    const { ctx, w, h } = prepareCanvas(canvas, c);
    const single = c.mode === '1phase';
    const cx = w * 0.5;
    const cy = Math.round(h * 0.54);
    const R = Math.max(34, Math.min(h * 0.4, w * 0.26));
    const unitLen = R / 1.12;
    if (c.readout) {
      setFont(ctx, 9.6, 700, true);
      ctx.fillStyle = pal.text;
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      ctx.fillText(truncateText(ctx, String(c.readout), w - 16), 8, 11);
    }

    const phaseColor = (phase, fallback) => {
      if (phase === 'R' || phase === 'A') return pal.phaseR;
      if (phase === 'Y' || phase === 'B' || phase === 'B ') return phase === 'B' ? pal.phaseB : pal.phaseY;
      if (phase === 'B') return pal.phaseB;
      return fallback || pal.primary;
    };
    const explicitColor = (item) => {
      if (item.color) return item.color;
      if (item.phase === 'R') return pal.phaseR;
      if (item.phase === 'Y') return pal.phaseY;
      if (item.phase === 'B') return pal.phaseB;
      return pal.primary;
    };

    // Reference rings
    const rings = [0.5, 1.0, 1.1];
    rings.forEach((pu) => {
      ctx.beginPath();
      ctx.arc(cx, cy, pu * unitLen, 0, Math.PI * 2);
      ctx.strokeStyle = pu === 1.0 ? pal.muted : pal.grid;
      ctx.lineWidth = pu === 1.0 ? 1.5 : 1.1;
      ctx.setLineDash(pu === 1.0 ? [] : [4, 3]);
      ctx.stroke();
      ctx.setLineDash([]);
    });
    // Axes crosshair
    ctx.strokeStyle = pal.grid;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(cx - R, cy + 0.5);
    ctx.lineTo(cx + R, cy + 0.5);
    ctx.moveTo(cx + 0.5, cy - R);
    ctx.lineTo(cx + 0.5, cy + R);
    ctx.stroke();

    const toVec = (mag, angleDeg) => {
      const rad = (angleDeg * Math.PI) / 180;
      const len = mag * unitLen;
      return { x: cx + Math.cos(rad) * len, y: cy - Math.sin(rad) * len, rad };
    };
    const drawArrow = (fromX, fromY, toX, toY, color, width, dashed, head) => {
      ctx.save();
      ctx.strokeStyle = color;
      ctx.fillStyle = color;
      ctx.lineWidth = width;
      ctx.lineCap = 'round';
      if (dashed) ctx.setLineDash(dashed);
      ctx.beginPath();
      ctx.moveTo(fromX, fromY);
      const ang = Math.atan2(toY - fromY, toX - fromX);
      const hl = head || 7.5;
      ctx.lineTo(toX - Math.cos(ang) * hl * 0.72, toY - Math.sin(ang) * hl * 0.72);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.beginPath();
      ctx.moveTo(toX, toY);
      ctx.lineTo(toX - Math.cos(ang - 0.42) * hl, toY - Math.sin(ang - 0.42) * hl);
      ctx.lineTo(toX - Math.cos(ang + 0.42) * hl, toY - Math.sin(ang + 0.42) * hl);
      ctx.closePath();
      ctx.fill();
      ctx.restore();
    };

    const voltages = Array.isArray(c.voltages) ? c.voltages : [];
    const currents = Array.isArray(c.currents) ? c.currents : [];

    // Phase angle arc (between reference R and lagging/leading current)
    if (Number.isFinite(c.phiDeg) && Math.abs(c.phiDeg) > 0.5) {
      const vAng = single ? 0 : (c.refAngle === undefined ? 0 : c.refAngle);
      const iAng = vAng + (c.phiLead ? Math.abs(c.phiDeg) : -Math.abs(c.phiDeg));
      const arcR = R * 0.46;
      const canvasStart = (-vAng * Math.PI) / 180;
      const canvasEnd = (-iAng * Math.PI) / 180;
      ctx.save();
      ctx.strokeStyle = pal.amber;
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      const delta = canvasEnd - canvasStart;
      ctx.lineWidth = 1.6;
      ctx.arc(cx, cy, arcR, canvasStart, canvasEnd, delta < 0);
      ctx.stroke();
      ctx.restore();
    }

    // Current vectors (dashed, thinner)
    currents.forEach((cur) => {
      if (!cur) return;
      const mag = clamp(Number.isFinite(cur.mag) ? cur.mag : 0.6, 0.03, 1.09);
      const angle = Number.isFinite(cur.angle) ? cur.angle : 0;
      const v = toVec(mag, angle);
      const color = explicitColor(cur) || pal.primary;
      drawArrow(cx, cy, v.x, v.y, color, 2.0, [5, 4], 7.4);
    });

    // Voltage vectors (solid primary)
    voltages.forEach((vol) => {
      if (!vol) return;
      const mag = clamp(Number.isFinite(vol.mag) ? vol.mag : 1, 0.03, 1.09);
      const angle = Number.isFinite(vol.angle) ? vol.angle : 0;
      const v = toVec(mag, angle);
      const color = explicitColor(vol) || pal.primary;
      drawArrow(cx, cy, v.x, v.y, color, 2.4, null, 8.8);
    });
    // Center hub
    ctx.fillStyle = pal.card;
    ctx.strokeStyle = pal.textSoft;
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    ctx.arc(cx, cy, 3.2, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
    return { width: w, height: h };
  }

  // ── 4. Harmonic spectrum bars (IEEE 519) ───────────────────────────────────
  function drawHarmonicSpectrumBars(canvas, cfg) {
    const c = cfg || {};
    const pal = palette(c.theme);
    const { ctx, w, h } = prepareCanvas(canvas, c);
    const list = Array.isArray(c.harmonics) ? c.harmonics : [];
    if (!list.length) return { width: w, height: h };
    const limit = Number.isFinite(c.limit) ? c.limit : 5;
    const harmonicOnly = list.slice(1);
    let maxVal = limit * 1.6;
    harmonicOnly.forEach((item) => {
      if (item && Number.isFinite(item.value)) maxVal = Math.max(maxVal, item.value * 1.14);
    });
    const yMax = niceCeil(maxVal);
    const m = { left: 36, right: 10, top: 26, bottom: 21 };
    const px = m.left;
    const py = m.top;
    const pw = Math.max(40, w - m.left - m.right);
    const ph = Math.max(30, h - m.top - m.bottom);
    const yAt = (v) => py + ph - (clamp(v, 0, yMax) / yMax) * ph;

    // Grid & Y ticks
    ctx.textBaseline = 'middle';
    for (let t = 0; t <= 3; t += 1) {
      const val = (yMax * t) / 3;
      const y = yAt(val);
      ctx.strokeStyle = pal.grid;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(px, y + 0.5);
      ctx.lineTo(px + pw, y + 0.5);
      ctx.stroke();
      setFont(ctx, 7.4, 500, true);
      ctx.fillStyle = pal.muted;
      ctx.textAlign = 'right';
      ctx.fillText(t === 3 ? `${fmtAxis(val, yMax)}%` : fmtAxis(val, yMax), px - 5, y);
    }
    // Minimal metric readout (label · live value)
    if (c.readout) {
      setFont(ctx, 9.6, 700, true);
      ctx.fillStyle = pal.text;
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      ctx.fillText(truncateText(ctx, String(c.readout), w - 16), 8, 11);
    }

    const n = list.length;
    const slotW = pw / n;
    const barW = Math.max(8, Math.min(24, slotW * 0.56));
    const bars = [];
    let hoverIdx = canvas.__gmHover && Number.isFinite(canvas.__gmHover.idx) ? canvas.__gmHover.idx : -1;

    // Limit line across harmonics (excluding H1)
    const yLimit = yAt(limit);
    ctx.save();
    ctx.strokeStyle = withAlpha(pal.crimson, 0.85);
    ctx.lineWidth = 1.15;
    ctx.setLineDash([5, 3]);
    ctx.beginPath();
    ctx.moveTo(px + slotW, yLimit + 0.5);
    ctx.lineTo(px + pw, yLimit + 0.5);
    ctx.stroke();
    ctx.restore();
    // Slight shaded bad region above limit
    ctx.fillStyle = withAlpha(pal.crimson, 0.05);
    ctx.fillRect(px + slotW, py, pw - slotW, Math.max(0, yLimit - py));

    list.forEach((item, i) => {
      const cx = px + slotW * (i + 0.5);
      const isH1 = i === 0;
      const value = Math.max(0, Number(item.value) || 0);
      const barH = isH1 ? ph : Math.max(1, (clamp(value, 0, yMax) / yMax) * ph);
      const bx = cx - barW / 2;
      const by = py + ph - barH;
      let fill;
      if (isH1) fill = withAlpha(pal.primary, 0.36);
      else if (value > limit) fill = pal.crimson;
      else if (value > limit * 0.75) fill = pal.amber;
      else fill = pal.primary;
      ctx.fillStyle = fill;
      roundRectPath(ctx, bx, by, barW, barH, 2.4);
      ctx.fill();
      if (i === hoverIdx) {
        ctx.strokeStyle = pal.text;
        ctx.lineWidth = 1.4;
        roundRectPath(ctx, bx - 1, by - 1, barW + 2, barH + 2, 3);
        ctx.stroke();
      }
      // H1 hatch lines
      if (isH1) {
        ctx.save();
        roundRectPath(ctx, bx, by, barW, barH, 2.4);
        ctx.clip();
        ctx.strokeStyle = withAlpha(pal.primary, 0.5);
      ctx.lineWidth = 1;
        for (let yy = by + 6; yy < by + barH; yy += 7) {
          ctx.beginPath();
          ctx.moveTo(bx, yy);
          ctx.lineTo(bx + barW, yy - 5);
          ctx.stroke();
        }
        ctx.restore();
      }
      // X label
      setFont(ctx, 8, 700, true);
      ctx.fillStyle = pal.textSoft;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'top';
      ctx.fillText(item.label || `H${i}`, cx, py + ph + 4);
      bars.push({ idx: i, x: bx, y: by, w: barW, h: barH, value, label: item.label || `H${i}` });
    });

    // Axis break subtle zig-zag between H1 and H3
    if (n > 1) {
      const breakX = px + slotW;
      ctx.strokeStyle = pal.cardBorder;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(breakX - 3, py + ph * 0.5 + 3);
      ctx.lineTo(breakX, py + ph * 0.5);
      ctx.lineTo(breakX + 3, py + ph * 0.5 + 3);
      ctx.stroke();
    }

    const hover = canvas.__gmHover;
    if (hover && hover.idx >= 0 && hover.idx < list.length) {
      const item = list[hover.idx];
      const lines = [
        { text: `${item.label || 'H' + hover.idx} · ${fmt(item.value, 2)}%`, color: pal.tooltipText, weight: 600 }
      ];
      drawTooltip(ctx, pal, hover.mx, hover.my, lines, { w, h });
    }

    registerHover(
      canvas,
      w,
      h,
      {
        hit: (mx, my) => {
          if (mx < px || mx > px + pw || my < py - 4 || my > py + ph + 12) return null;
          for (let i = 0; i < bars.length; i += 1) {
            const b = bars[i];
            if (mx >= b.x - 5 && mx <= b.x + b.w + 5) return { key: i, idx: i, mx, my };
          }
          const idx = Math.floor((mx - px) / slotW);
          return idx >= 0 && idx < list.length ? { key: idx, idx, mx, my } : null;
        }
      },
      () => drawHarmonicSpectrumBars(canvas, cfg)
    );
    return { width: w, height: h, bars };
  }

  // ── 5. Grouped / stacked vertical & horizontal bar chart ──────────────────
  function drawGroupedStackedBars(canvas, cfg) {
    const c = cfg || {};
    const pal = palette(c.theme);
    const { ctx, w, h } = prepareCanvas(canvas, c);
    const categories = Array.isArray(c.categories) ? c.categories : [];
    const series = Array.isArray(c.series) ? c.series.filter((s) => s && Array.isArray(s.data)) : [];
    if (!categories.length || !series.length) return { width: w, height: h };
    const horizontal = c.orientation === 'horizontal';
    const stacked = Boolean(c.stacked);
    const unit = c.unit || '';
    const digits = Number.isFinite(c.digits) ? c.digits : 1;
    let vMax = 0;
    let vMin = 0;
    categories.forEach((_, ci) => {
      if (stacked) {
        let sum = 0;
        series.forEach((s) => {
          const v = Number(s.data[ci]) || 0;
          if (v > 0) sum += v;
          else vMin = Math.min(vMin, sum + v);
        });
        vMax = Math.max(vMax, sum);
      } else {
        series.forEach((s) => {
          const v = Number(s.data[ci]) || 0;
          vMax = Math.max(vMax, v);
          vMin = Math.min(vMin, v);
        });
      }
    });
    const limits = Array.isArray(c.limitLines) ? c.limitLines : [];
    limits.forEach((l) => {
      if (Number.isFinite(l.value)) vMax = Math.max(vMax, l.value);
    });
    if (Number.isFinite(c.yMax)) vMax = c.yMax;
    else vMax = niceCeil(Math.max(vMax * 1.1, 0.0001));
    if (Number.isFinite(c.yMin)) vMin = c.yMin;
    if (vMax <= vMin) vMax = vMin + 1;
    const maxCatLen = categories.reduce((acc, cat) => Math.max(acc, String(cat).length), 0);
    const m = horizontal
      ? { left: Math.min(96, Math.max(46, maxCatLen * 5.2 + 10)), right: 16, top: 24, bottom: 16 }
      : { left: 40, right: 10, top: 24, bottom: 22 };
    const px = m.left;
    const py = m.top;
    const pw = Math.max(30, w - m.left - m.right);
    const ph = Math.max(30, h - m.top - m.bottom);

    // Minimal metric readout (label · live value)
    if (c.readout) {
      setFont(ctx, 9.6, 700, true);
      ctx.fillStyle = pal.text;
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      ctx.fillText(truncateText(ctx, String(c.readout), w - 16), 8, 11);
    }

    // Value axis
    if (!horizontal) {
      ctx.textBaseline = 'middle';
      for (let t = 0; t <= 3; t += 1) {
        const val = vMin + ((vMax - vMin) * t) / 3;
        const y = py + ph - ((val - vMin) / (vMax - vMin)) * ph;
        ctx.strokeStyle = pal.grid;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(px, y + 0.5);
        ctx.lineTo(px + pw, y + 0.5);
        ctx.stroke();
        setFont(ctx, 7.3, 500, true);
        ctx.fillStyle = pal.muted;
        ctx.textAlign = 'right';
        ctx.fillText(fmtAxis(val, vMax - vMin), px - 5, y);
      }
    } else {
      ctx.textBaseline = 'middle';
      for (let t = 0; t <= 3; t += 1) {
        const val = vMin + ((vMax - vMin) * t) / 3;
        const x = px + ((val - vMin) / (vMax - vMin)) * pw;
        ctx.strokeStyle = pal.grid;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(Math.round(x) + 0.5, py);
        ctx.lineTo(Math.round(x) + 0.5, py + ph);
        ctx.stroke();
        setFont(ctx, 7.3, 500, true);
        ctx.fillStyle = pal.muted;
        ctx.textAlign = t === 3 ? 'right' : t === 0 ? 'left' : 'center';
        ctx.fillText(fmtAxis(val, vMax - vMin), x, py + ph + 9);
      }
    }

    const bars = [];
    const hover = canvas.__gmHover;
    const highlight = Number.isFinite(c.highlightIndex) ? c.highlightIndex : -1;
    const n = categories.length;

    // Limit lines
    limits.forEach((line) => {
      if (!line || !Number.isFinite(line.value)) return;
      ctx.save();
      ctx.strokeStyle = line.color || pal.crimson;
      ctx.lineWidth = 1.05;
      ctx.setLineDash([4, 3]);
      if (!horizontal) {
        const y = py + ph - ((line.value - vMin) / (vMax - vMin)) * ph;
        if (y < py - 1 || y > py + ph + 1) return;
        ctx.beginPath();
        ctx.moveTo(px, y);
        ctx.lineTo(px + pw, y);
        ctx.stroke();
      } else {
        const x = px + ((line.value - vMin) / (vMax - vMin)) * pw;
        if (x < px - 1 || x > px + pw + 1) return;
        ctx.beginPath();
        ctx.moveTo(x, py);
        ctx.lineTo(x, py + ph);
        ctx.stroke();
      }
      ctx.restore();
    });

    if (!horizontal) {
      const bandW = pw / n;
      categories.forEach((cat, ci) => {
        const bandX = px + bandW * ci;
        if (ci === highlight) {
          ctx.fillStyle = withAlpha(pal.primary, 0.07);
          ctx.fillRect(bandX, py, bandW, ph);
        }
        const groupW = bandW * 0.62;
        const groupX = bandX + (bandW - groupW) / 2;
        let stackPos = 0;
        series.forEach((s, si) => {
          const value = Number(s.data[ci]) || 0;
          const baseColor = s.color || pal[SERIES_FALLBACK[si % SERIES_FALLBACK.length]];
          const color =
            series.length === 1 && Array.isArray(c.barColors) && c.barColors[ci]
              ? c.barColors[ci]
              : baseColor;
          let bx;
          let bw;
          let baseVal;
          if (stacked) {
            bx = groupX;
            bw = groupW;
            baseVal = stackPos;
            stackPos += value;
          } else {
            const slotW = groupW / series.length;
            bx = groupX + slotW * si + 0.6;
            bw = Math.max(2, slotW - 1.2);
            baseVal = 0;
          }
          const yTop = py + ph - ((baseVal + value - vMin) / (vMax - vMin)) * ph;
          const yBase = py + ph - ((baseVal - vMin) / (vMax - vMin)) * ph;
          const bh = Math.max(1, yBase - yTop);
          ctx.fillStyle = color;
          roundRectPath(ctx, bx, yTop, bw, bh, Math.min(2.4, bw / 3));
          ctx.fill();
          if (stacked && bh > 2) {
            ctx.strokeStyle = pal.card;
            ctx.lineWidth = 0.8;
            ctx.stroke();
          }
          bars.push({ x: bx, y: yTop, w: bw, h: bh, ci, si, value, cat: String(cat), series: s.name || '' });
        });
        // Category label (thin if crowded)
        setFont(ctx, n > 8 ? 7.3 : 7.8, 600, true);
        ctx.fillStyle = ci === highlight ? pal.text : pal.muted;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'top';
        const labelEvery = n > 8 ? 1 : 1;
        if (ci % labelEvery === 0) ctx.fillText(truncateText(ctx, String(cat), bandW + 2), bandX + bandW / 2, py + ph + 4);
      });
    } else {
      const bandH = ph / n;
      categories.forEach((cat, ci) => {
        const bandY = py + bandH * ci;
        if (ci === highlight) {
          ctx.fillStyle = withAlpha(pal.primary, 0.07);
          ctx.fillRect(px, bandY, pw, bandH);
        }
        // Category label
        setFont(ctx, 7.8, 600, true);
        ctx.fillStyle = ci === highlight ? pal.text : pal.textSoft;
        ctx.textAlign = 'right';
        ctx.textBaseline = 'middle';
        ctx.fillText(truncateText(ctx, String(cat), px - 6), px - 5, bandY + bandH / 2);
        const groupH = bandH * 0.64;
        const groupY = bandY + (bandH - groupH) / 2;
        let stackPos = 0;
        series.forEach((s, si) => {
          const value = Number(s.data[ci]) || 0;
          const baseColor = s.color || pal[SERIES_FALLBACK[si % SERIES_FALLBACK.length]];
          const color =
            series.length === 1 && Array.isArray(c.barColors) && c.barColors[ci]
              ? c.barColors[ci]
              : baseColor;
          let by;
          let bh;
          let baseVal;
          if (stacked) {
            by = groupY;
            bh = groupH;
            baseVal = stackPos;
            stackPos += value;
          } else {
            const slotH = groupH / series.length;
            by = groupY + slotH * si + 0.6;
            bh = Math.max(2, slotH - 1.2);
            baseVal = 0;
          }
          const xStart = px + ((baseVal - vMin) / (vMax - vMin)) * pw;
          const xEnd = px + ((baseVal + value - vMin) / (vMax - vMin)) * pw;
          const bw = Math.max(1, xEnd - xStart);
          ctx.fillStyle = color;
          roundRectPath(ctx, xStart, by, bw, bh, Math.min(2.4, bh / 3));
          ctx.fill();
          if (stacked && bw > 2) {
            ctx.strokeStyle = pal.card;
            ctx.lineWidth = 0.8;
            ctx.stroke();
          }
          bars.push({ x: xStart, y: by, w: bw, h: bh, ci, si, value, cat: String(cat), series: s.name || '' });
        });
      });
    }

    // Hover
    if (hover && Number.isFinite(hover.barIndex) && bars[hover.barIndex]) {
      const bar = bars[hover.barIndex];
      ctx.save();
      ctx.strokeStyle = pal.text;
      ctx.lineWidth = 1.4;
      roundRectPath(ctx, bar.x - 1, bar.y - 1, bar.w + 2, bar.h + 2, 2.6);
      ctx.stroke();
      ctx.restore();
      drawTooltip(
        ctx,
        pal,
        hover.mx,
        hover.my,
        [{ text: `${bar.cat} · ${fmt(bar.value, digits + 1)}${unit ? ' ' + unit : ''}`, color: pal.tooltipText, weight: 600 }],
        { w, h }
      );
    }

    registerHover(
      canvas,
      w,
      h,
      {
        hit: (mx, my) => {
          if (mx < px - 2 || mx > px + pw + 2 || my < py - 2 || my > py + ph + 2) return null;
          let bestIdx = -1;
          let bestArea = Infinity;
          for (let i = 0; i < bars.length; i += 1) {
            const b = bars[i];
            const inside = mx >= b.x && mx <= b.x + b.w && my >= b.y && my <= b.y + b.h;
            if (inside) return { key: `${i}`, barIndex: i, mx, my };
            const dx = mx - (b.x + b.w / 2);
            const dy = my - (b.y + b.h / 2);
            const d = dx * dx + dy * dy;
            if (d < bestArea) {
              bestArea = d;
              bestIdx = i;
            }
          }
          if (bestIdx >= 0 && bestArea < 900) return { key: `${bestIdx}`, barIndex: bestIdx, mx, my };
          return null;
        }
      },
      () => drawGroupedStackedBars(canvas, cfg)
    );
    return { width: w, height: h, bars };
  }

  // ── 6. Donut breakdown with aligned legend ─────────────────────────────────
  function drawDonutBreakdown(canvas, cfg) {
    const c = cfg || {};
    const pal = palette(c.theme);
    const { ctx, w, h } = prepareCanvas(canvas, c);
    const rawItems = Array.isArray(c.items) ? c.items.filter((it) => it && Number.isFinite(it.value) && it.value >= 0) : [];
    if (!rawItems.length) return { width: w, height: h };
    const total = rawItems.reduce((acc, it) => acc + it.value, 0) || 1;
    const outer = Math.max(24, Math.min(h * 0.44, w * 0.22));
    const inner = outer * 0.64;
    const cx = w / 2;
    const cy = h / 2;
    const unit = c.unit || '';
    const colors = [pal.primary, pal.emerald, pal.amber, pal.violet, pal.crimson, pal.muted];
    const slices = [];
    let angle = -Math.PI / 2;
    rawItems.forEach((item, i) => {
      const frac = item.value / total;
      const start = angle;
      const end = angle + frac * Math.PI * 2;
      slices.push({
        ...item,
        index: i,
        frac,
        start,
        end,
        color: item.color || colors[i % colors.length]
      });
      angle = end;
    });
    const hover = canvas.__gmHover;
    const hoverIdx = hover && Number.isFinite(hover.idx) ? hover.idx : -1;
    slices.forEach((slice) => {
      if (slice.frac <= 0.00001) return;
      const isHover = slice.index === hoverIdx;
      const rOut = outer + (isHover ? 3 : 0);
      ctx.beginPath();
      ctx.arc(cx, cy, rOut, slice.start, slice.end);
      ctx.arc(cx, cy, inner, slice.end, slice.start, true);
      ctx.closePath();
      ctx.fillStyle = slice.color;
      ctx.fill();
      ctx.strokeStyle = pal.card;
      ctx.lineWidth = 2.4;
      ctx.stroke();
    });
    // Minimal center readout (value + tiny label)
    const centerValue = c.centerValue || `${fmt(rawItems[0].value, 1)}`;
    setFont(ctx, Math.max(11, Math.min(15.5, outer * 0.25)), 700, true);
    ctx.fillStyle = pal.text;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(truncateText(ctx, centerValue, inner * 1.95), cx, cy - (c.centerLabel ? 4 : 0));
    if (c.centerLabel) {
      setFont(ctx, 7.4, 700, false);
      ctx.fillStyle = pal.textSoft;
      ctx.fillText(truncateText(ctx, String(c.centerLabel).toUpperCase(), inner * 1.85), cx, cy + 10);
    }

    if (hover && hoverIdx >= 0 && slices[hoverIdx]) {
      const slice = slices[hoverIdx];
      drawTooltip(
        ctx,
        pal,
        hover.mx,
        hover.my,
        [
          { text: slice.label || `Item ${slice.index + 1}`, color: pal.tooltipText, weight: 600 },
          {
            text: `${fmt(slice.value, 2)}${unit ? ' ' + unit : ''} · ${fmt(slice.frac * 100, 1)}%`,
            color: pal.tooltipText
          }
        ],
        { w, h }
      );
    }

    registerHover(
      canvas,
      w,
      h,
      {
        hit: (mx, my) => {
          const dx = mx - cx;
          const dy = my - cy;
          const d = Math.hypot(dx, dy);
          if (d < inner - 3 || d > outer + 4) return null;
          let ang = Math.atan2(dy, dx);
          if (ang < -Math.PI / 2) ang += Math.PI * 2;
          for (let i = 0; i < slices.length; i += 1) {
            const sl = slices[i];
            if (ang >= sl.start && ang <= sl.end) return { key: `${i}`, idx: i, mx, my };
          }
          return null;
        }
      },
      () => drawDonutBreakdown(canvas, cfg)
    );
    return { width: w, height: h };
  }

  // ── 7. Live mini Single-Line Diagram (inline SVG) ──────────────────────────
  function escXml(value) {
    return String(value === undefined || value === null ? '' : value).replace(/[&<>"]/g, (ch) => {
      if (ch === '&') return '&amp;';
      if (ch === '<') return '&lt;';
      if (ch === '>') return '&gt;';
      return '&quot;';
    });
  }

  function truncSvg(value, max) {
    const s = String(value === undefined || value === null ? '' : value);
    return s.length > max ? s.slice(0, max - 1) + '…' : s;
  }

  function sldSymbol(kind, cx, cy, node, pal) {
    const state = node.state || 'live';
    let color = node.color || pal.primary;
    if (state === 'closed' || state === 'metered' || state === 'flow') color = pal.emerald;
    if (state === 'open') color = pal.amber;
    if (state === 'alarm') color = pal.crimson;
    if (state === 'muted') color = pal.muted;
    if (node.color) color = node.color;
    const x = cx;
    const y = cy;
    const parts = [];
    // Symbol container box (translucent frosted glass, never opaque)
    parts.push(
      `<rect x="${(x - 22).toFixed(1)}" y="${(y - 18).toFixed(1)}" width="44" height="36" rx="6" fill="${pal.svgBox}" stroke="${color}" stroke-width="1.45"/>`
    );
    switch (kind) {
      case 'plant':
        parts.push(`<circle cx="${x}" cy="${y}" r="10.5" fill="none" stroke="${color}" stroke-width="1.5"/>`);
        parts.push(
          `<path d="M ${x - 7} ${y} q 3.5 -7 7 0 t 7 0" fill="none" stroke="${color}" stroke-width="1.5" stroke-linecap="round"/>`
        );
        break;
      case 'grid':
        parts.push(`<path d="M ${x - 6} ${y + 10} L ${x} ${y - 11} L ${x + 6} ${y + 10} M ${x - 8} ${y + 2} H ${x + 8} M ${x - 6} ${y + 6} H ${x + 6} M ${x - 5} ${y - 5} L ${x + 5} ${y - 5}" fill="none" stroke="${color}" stroke-width="1.4" stroke-linejoin="round" stroke-linecap="round"/>`);
        break;
      case 'transformer':
        parts.push(`<circle cx="${x - 4.5}" cy="${y}" r="8" fill="none" stroke="${color}" stroke-width="1.5"/>`);
        parts.push(`<circle cx="${x + 4.5}" cy="${y}" r="8" fill="none" stroke="${color}" stroke-width="1.5"/>`);
        parts.push(`<path d="M ${x} ${y - 5.5} V ${y + 5.5}" stroke="${color}" stroke-width="1.1" stroke-dasharray="2 2"/>`);
        break;
      case 'breaker':
      case 'tie':
        parts.push(`<path d="M ${x - 16} ${y} H ${x - 7}" stroke="${color}" stroke-width="1.6"/>`);
        parts.push(`<circle cx="${x - 6}" cy="${y}" r="1.8" fill="${color}"/>`);
        if (state === 'open') {
          parts.push(`<path d="M ${x - 4} ${y - 1} L ${x + 6} ${y - 8}" stroke="${color}" stroke-width="1.8" stroke-linecap="round"/>`);
          parts.push(`<circle cx="${x + 7}" cy="${y}" r="1.8" fill="${color}"/>`);
        } else {
          parts.push(`<path d="M ${x - 4} ${y} H ${x + 7}" stroke="${color}" stroke-width="1.8" stroke-linecap="round"/>`);
          parts.push(`<circle cx="${x + 7}" cy="${y}" r="1.8" fill="${color}"/>`);
        }
        parts.push(`<path d="M ${x + 7} ${y} H ${x + 16}" stroke="${color}" stroke-width="1.6"/>`);
        break;
      case 'bus':
        parts.push(`<path d="M ${x - 17} ${y - 2} H ${x + 17}" stroke="${color}" stroke-width="3" stroke-linecap="round"/>`);
        parts.push(`<path d="M ${x - 10} ${y - 2} V ${y + 8} M ${x} ${y - 2} V ${y + 8} M ${x + 10} ${y - 2} V ${y + 8}" stroke="${color}" stroke-width="1.2"/>`);
        parts.push(`<circle cx="${x - 10}" cy="${y + 8}" r="1.4" fill="${color}"/><circle cx="${x}" cy="${y + 8}" r="1.4" fill="${color}"/><circle cx="${x + 10}" cy="${y + 8}" r="1.4" fill="${color}"/>`);
        break;
      case 'inverter':
        parts.push(`<rect x="${x - 13}" y="${y - 11}" width="26" height="22" rx="2" fill="none" stroke="${color}" stroke-width="1.4"/>`);
        parts.push(`<path d="M ${x - 13} ${y + 11} L ${x + 13} ${y - 11}" stroke="${color}" stroke-width="1" stroke-dasharray="2 2"/>`);
        parts.push(`<path d="M ${x - 10} ${y - 3} H ${x - 3} M ${x - 10} ${y + 2} H ${x - 3}" stroke="${color}" stroke-width="1.4"/>`);
        parts.push(`<path d="M ${x + 2} ${y + 1} q 2.5 -5 5 0 t 5 0" fill="none" stroke="${color}" stroke-width="1.4"/>`);
        break;
      case 'meter':
        parts.push(`<circle cx="${x}" cy="${y}" r="10.5" fill="none" stroke="${color}" stroke-width="1.4"/>`);
        parts.push(`<path d="M ${x - 6} ${y + 3} A 7 7 0 1 1 ${x + 6} ${y + 3}" fill="none" stroke="${color}" stroke-width="1.2"/>`);
        parts.push(`<path d="M ${x} ${y + 2} L ${x + 5} ${y - 4}" stroke="${color}" stroke-width="1.5" stroke-linecap="round"/>`);
        parts.push(`<circle cx="${x}" cy="${y + 2}" r="1.5" fill="${color}"/>`);
        break;
      case 'load':
        parts.push(`<path d="M ${x - 12} ${y + 9} V ${y - 1} L ${x} ${y - 11} L ${x + 12} ${y - 1} V ${y + 9} Z" fill="none" stroke="${color}" stroke-width="1.5" stroke-linejoin="round"/>`);
        parts.push(`<rect x="${x - 3}" y="${y + 1}" width="6" height="8" fill="none" stroke="${color}" stroke-width="1.3"/>`);
        break;
      case 'fuse':
        parts.push(`<rect x="${x - 8}" y="${y - 12}" width="16" height="24" rx="2" fill="none" stroke="${color}" stroke-width="1.3"/>`);
        parts.push(`<path d="M ${x - 8} ${y + 12} L ${x + 8} ${y - 12}" stroke="${color}" stroke-width="1.5"/>`);
        parts.push(`<circle cx="${x}" cy="${y - 12}" r="1.8" fill="${color}"/><circle cx="${x}" cy="${y + 12}" r="1.8" fill="${color}"/>`);
        break;
      case 'pillar':
        parts.push(`<rect x="${x - 12}" y="${y - 11}" width="24" height="22" rx="2" fill="none" stroke="${color}" stroke-width="1.4"/>`);
        parts.push(`<path d="M ${x - 4} ${y + 5} L ${x + 1} ${y - 2} H ${x - 1} L ${x + 4} ${y - 8}" fill="none" stroke="${color}" stroke-width="1.5" stroke-linejoin="round"/>`);
        break;
      case 'battery':
        parts.push(`<rect x="${x - 15}" y="${y - 9}" width="27" height="18" rx="3" fill="none" stroke="${color}" stroke-width="1.4"/>`);
        parts.push(`<rect x="${x + 12}" y="${y - 4}" width="4" height="8" rx="1" fill="${color}"/>`);
        for (let b = 0; b < 3; b += 1) {
          parts.push(`<rect x="${x - 11 + b * 7}" y="${y - 5}" width="5" height="10" rx="1" fill="${b < 2 ? color : 'none'}" stroke="${color}" stroke-width="0.9"/>`);
        }
        break;
      case 'solar':
        parts.push(`<circle cx="${x + 9}" cy="${y - 8}" r="4" fill="none" stroke="${color}" stroke-width="1.2"/>`);
        parts.push(`<path d="M ${x - 15} ${y + 8} L ${x - 8} ${y - 6} H ${x + 10} L ${x + 3} ${y + 8} Z" fill="none" stroke="${color}" stroke-width="1.4" stroke-linejoin="round"/>`);
        parts.push(`<path d="M ${x - 11} ${y + 1} H ${x + 6} M ${x - 12} ${y + 5} H ${x + 4} M ${x - 5} ${y - 6} L ${x - 9} ${y + 8} M ${x + 2} ${y - 6} L ${x - 2} ${y + 8}" stroke="${color}" stroke-width="0.9"/>`);
        break;
      case 'wind':
        parts.push(`<path d="M ${x} ${y + 11} V ${y - 2}" stroke="${color}" stroke-width="1.5" stroke-linecap="round"/>`);
        parts.push(`<path d="M ${x} ${y - 2} L ${x} ${y - 11} M ${x} ${y - 2} L ${x + 9} ${y + 1} M ${x} ${y - 2} L ${x - 9} ${y + 1}" stroke="${color}" stroke-width="1.6" stroke-linecap="round"/>`);
        parts.push(`<circle cx="${x}" cy="${y - 2}" r="2" fill="${color}"/>`);
        break;
      default:
        parts.push(`<rect x="${x - 8}" y="${y - 8}" width="16" height="16" rx="4" fill="none" stroke="${color}" stroke-width="1.4"/>`);
        break;
    }
    return { markup: parts.join(''), color };
  }

  function drawMiniSLDDiagram(svgEl, cfg) {
    if (!svgEl) return null;
    const c = cfg || {};
    const pal = palette(c.theme);
    const nodes = Array.isArray(c.nodes) ? c.nodes : [];
    if (!nodes.length) return null;
    const width = 420;
    const hasBranch = Boolean(c.branch && c.branch.node);
    const height = hasBranch ? 138 : 94;
    const chainY = 38;
    const n = nodes.length;
    const marginX = 16;
    const usableW = width - marginX * 2;
    const slotW = usableW / Math.max(1, n);
    const centers = nodes.map((_, i) => marginX + slotW * (i + 0.5));
    const boxHalf = Math.min(22, slotW * 0.32);
    const haloAttr = `stroke="${pal.textHalo}" stroke-width="2.4" paint-order="stroke" stroke-linejoin="round"`;
    let parts = [];
    const statusColor = (status) =>
      status === 'alarm' ? pal.crimson : status === 'warn' ? pal.amber : status === 'muted' ? pal.muted : pal.emerald;

    parts.push(
      `<defs>
        <marker id="tpSldArrow" viewBox="0 0 8 8" refX="6.5" refY="4" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M 0 0.8 L 7.2 4 L 0 7.2 Z" fill="${pal.emerald}"/>
        </marker>
        <marker id="tpSldArrowMuted" viewBox="0 0 8 8" refX="6.5" refY="4" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M 0 0.8 L 7.2 4 L 0 7.2 Z" fill="${pal.muted}"/>
        </marker>
        <marker id="tpSldArrowAmber" viewBox="0 0 8 8" refX="6.5" refY="4" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M 0 0.8 L 7.2 4 L 0 7.2 Z" fill="${pal.amber}"/>
        </marker>
      </defs>`
    );
    // Links
    const linkColor = pal.emerald;
    for (let i = 0; i < n - 1; i += 1) {
      const link = (Array.isArray(c.links) && c.links[i]) || {};
      const x1 = centers[i] + boxHalf;
      const x2 = centers[i + 1] - boxHalf;
      const mid = (x1 + x2) / 2;
      const off = link.state === 'off' || link.energized === false;
      const color = off ? pal.muted : link.color || linkColor;
      const marker = off ? 'tpSldArrowMuted' : color === pal.amber ? 'tpSldArrowAmber' : 'tpSldArrow';
      parts.push(
        `<g data-sld-link="${i}">` +
          `<line x1="${x1.toFixed(1)}" y1="${chainY}" x2="${x2.toFixed(1)}" y2="${chainY}" stroke="${color}" stroke-width="2" stroke-opacity="0.35"/>` +
          `<line x1="${x1.toFixed(1)}" y1="${chainY}" x2="${(x2 - 2).toFixed(1)}" y2="${chainY}" stroke="${color}" stroke-width="2" stroke-dasharray="5 3" marker-end="url(#${marker})">` +
          (off
            ? ''
            : `<animate attributeName="stroke-dashoffset" from="0" to="-16" dur="1.1s" repeatCount="indefinite"/>`) +
          `</line>` +
          (link.bidirectional
            ? `<line x1="${(x1 + 2).toFixed(1)}" y1="${chainY}" x2="${x1.toFixed(1)}" y2="${chainY}" stroke="${color}" stroke-width="2" marker-start="url(#${marker})"/>`
            : '') +
          (link.label
            ? `<rect x="${(mid - Math.min(24, link.label.length * 2 + 4)).toFixed(1)}" y="${chainY - 25}" width="${Math.min(48, link.label.length * 4 + 8).toFixed(1)}" height="10" rx="3" fill="${pal.svgBox}" stroke="${pal.svgBoxBorder}" stroke-width="0.7"/>` +
              `<text x="${mid.toFixed(1)}" y="${chainY - 18}" text-anchor="middle" font-family="${FONT_MONO}" font-size="6.4" font-weight="600" fill="${link.state === 'off' ? pal.muted : pal.textSoft}" ${haloAttr}>${escXml(truncSvg(link.label, 11))}</text>`
            : '') +
          `</g>`
      );
    }
    // Nodes
    nodes.forEach((node, i) => {
      const cx = centers[i];
      const sym = sldSymbol(node.kind || 'generic', cx, chainY, node, pal);
      parts.push(`<g data-sld-node="${escXml(node.id || i)}" data-sld-kind="${escXml(node.kind || 'generic')}">`);
      parts.push(sym.markup);
      parts.push(
        `<text x="${cx.toFixed(1)}" y="${chainY + 28}" text-anchor="middle" font-family="${FONT_SANS}" font-size="8.1" font-weight="700" fill="${pal.text}" ${haloAttr}>${escXml(truncSvg(node.label, 17))}</text>`
      );
      if (node.value) {
        const valColor = node.valueColor || (node.status ? statusColor(node.status) : pal.text);
        parts.push(
          `<text x="${cx.toFixed(1)}" y="${chainY + 40}" text-anchor="middle" font-family="${FONT_MONO}" font-size="8.1" font-weight="700" fill="${valColor}" ${haloAttr}>${escXml(truncSvg(node.value, 19))}</text>`
        );
      }
      parts.push(`</g>`);
    });
    // Optional branch node (FLISR tie)
    if (hasBranch) {
      const br = c.branch;
      const attachIdx = clamp(Number.isFinite(br.attachIndex) ? br.attachIndex : n - 2, 0, n - 1);
      const ax = centers[attachIdx];
      const by = 112;
      const node = br.node || {};
      const state = node.state || 'open';
      const color = state === 'open' ? pal.amber : pal.emerald;
      const branchRight = ax + boxHalf + 8;
      parts.push(`<g data-sld-link="branch">`);
      parts.push(
        `<path d="M ${ax.toFixed(1)} ${(chainY + 18).toFixed(1)} V ${by - 14}" fill="none" stroke="${color}" stroke-width="2" stroke-dasharray="4 3">` +
          `<animate attributeName="stroke-dashoffset" from="0" to="-12" dur="1.6s" repeatCount="indefinite"/></path>`
      );
      parts.push(`<g data-sld-node="${escXml(node.id || 'branch')}" data-sld-kind="${escXml(node.kind || 'breaker')}">`);
      parts.push(sldSymbol(node.kind || 'breaker', ax, by, node, pal).markup);
      parts.push(
        `<text x="${branchRight.toFixed(1)}" y="${(by - 4).toFixed(1)}" font-family="${FONT_SANS}" font-size="8" font-weight="700" fill="${pal.text}" ${haloAttr}>${escXml(truncSvg(node.label, 22))}</text>` +
          `<text x="${branchRight.toFixed(1)}" y="${(by + 9).toFixed(1)}" font-family="${FONT_MONO}" font-size="7.8" font-weight="700" fill="${color}" ${haloAttr}>${escXml(truncSvg(node.value, 26))}</text>`
      );
      parts.push(`</g></g>`);
    }
    svgEl.setAttribute('viewBox', `0 0 ${width} ${height}`);
    svgEl.setAttribute('preserveAspectRatio', 'xMidYMid meet');
    svgEl.setAttribute('role', 'img');
    svgEl.setAttribute('aria-label', c.ariaLabel || 'Live asset single-line diagram');
    svgEl.innerHTML = parts.join('');
    return { width, height, nodes: n + (hasBranch ? 1 : 0), links: Math.max(0, n - 1) + (hasBranch ? 1 : 0) };
  }

  // ── 8. M4 WLS residual scatter + marginal histogram ───────────────────────
  function drawScatterResidualPlot(canvas, cfg) {
    const c = cfg || {};
    const pal = palette(c.theme);
    const { ctx, w, h } = prepareCanvas(canvas, c);
    const points = Array.isArray(c.points) ? c.points.filter((p) => p && Number.isFinite(p.y)) : [];
    const sigmaMax = 3.6;
    const m = { left: 34, right: 8, top: 24, bottom: 14 };
    const px = m.left;
    const py = m.top;
    const plotW = Math.max(60, w - m.left - m.right);
    const plotH = Math.max(40, h - m.top - m.bottom);
    const scatterW = plotW * 0.69;
    const histX = px + scatterW + 26;
    const histW = Math.max(24, plotW - scatterW - 26);
    const yAt = (v) => py + (1 - (clamp(v, -sigmaMax, sigmaMax) + sigmaMax) / (sigmaMax * 2)) * plotH;
    if (c.readout) {
      setFont(ctx, 9.6, 700, true);
      ctx.fillStyle = pal.text;
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      ctx.fillText(truncateText(ctx, String(c.readout), w - 16), 8, 11);
    }

    // ±3σ validation band
    ctx.fillStyle = withAlpha(pal.emerald, 0.1);
    ctx.fillRect(px, yAt(3), scatterW, yAt(-3) - yAt(3));
    // grid lines at -3..3
    ctx.textBaseline = 'middle';
    for (let s = -3; s <= 3; s += 1) {
      const y = yAt(s);
      ctx.strokeStyle = s === 0 ? pal.border : Math.abs(s) === 3 ? withAlpha(pal.emerald, 0.7) : pal.grid;
      ctx.lineWidth = s === 0 ? 1.1 : 0.9;
      ctx.setLineDash(Math.abs(s) === 3 ? [4, 3] : Math.abs(s) === 1 || Math.abs(s) === 2 ? [2, 3] : []);
      ctx.beginPath();
      ctx.moveTo(px, y + 0.5);
      ctx.lineTo(px + scatterW, y + 0.5);
      ctx.lineTo(histX + histW, y + 0.5);
      ctx.stroke();
      ctx.setLineDash([]);
      if (s === 0 || Math.abs(s) === 3) {
        setFont(ctx, 7.4, 700, true);
        ctx.fillStyle = Math.abs(s) === 3 ? pal.emerald : pal.muted;
        ctx.textAlign = 'right';
        ctx.fillText(`${s > 0 ? '+' : ''}${s}σ`, px - 4, y);
      }
    }
    // Scatter baseline
    ctx.strokeStyle = pal.border;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(px, py);
    ctx.lineTo(px, py + plotH);
    ctx.lineTo(px + scatterW, py + plotH);
    ctx.stroke();
    const count = points.length;
    // Points
    const hoverIdx = canvas.__gmHover && Number.isFinite(canvas.__gmHover.idx) ? canvas.__gmHover.idx : -1;
    const plotted = [];
    points.forEach((pt, i) => {
      const x = px + ((i + 0.5) / count) * scatterW;
      const y = yAt(pt.y);
      plotted.push({ x, y, pt });
      const hovered = i === hoverIdx;
      ctx.beginPath();
      ctx.arc(x, y, hovered ? 4.3 : 3.0, 0, Math.PI * 2);
      if (pt.metered) {
        ctx.fillStyle = pal.emerald;
        ctx.fill();
        ctx.strokeStyle = pal.textHalo;
        ctx.lineWidth = 2.0;
        ctx.stroke();
      } else {
        ctx.fillStyle = withAlpha(pal.primary, 0.22);
        ctx.fill();
        ctx.strokeStyle = pal.primary;
        ctx.lineWidth = 2.0;
        ctx.stroke();
      }
      if (hovered) {
        ctx.strokeStyle = pal.text;
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        ctx.arc(x, y, 5.4, 0, Math.PI * 2);
        ctx.stroke();
      }
    });
    // Marginal histogram (stacked metered / unmetered counts)
    const binCount = 12;
    const binH = plotH / binCount;
    const bins = new Array(binCount).fill(0).map(() => ({ metered: 0, unmetered: 0 }));
    points.forEach((pt) => {
      const bi = clamp(Math.floor(((clamp(pt.y, -sigmaMax, sigmaMax) + sigmaMax) / (sigmaMax * 2)) * binCount), 0, binCount - 1);
      if (pt.metered) bins[bi].metered += 1;
      else bins[bi].unmetered += 1;
    });
    const maxBin = Math.max(1, ...bins.map((b) => b.metered + b.unmetered));
    for (let bi = 0; bi < binCount; bi += 1) {
      const total = bins[bi].metered + bins[bi].unmetered;
      const yTop = py + plotH - (bi + 1) * binH;
      const bwTotal = (total / maxBin) * histW;
      const bwUm = (bins[bi].unmetered / maxBin) * histW;
      const bwM = (bins[bi].metered / maxBin) * histW;
      if (bwTotal > 0) {
        ctx.fillStyle = withAlpha(pal.primary, 0.45);
        ctx.fillRect(histX, yTop + 0.8, bwUm, Math.max(1, binH - 1.6));
        ctx.fillStyle = pal.emerald;
        ctx.fillRect(histX + bwUm, yTop + 0.8, bwM, Math.max(1, binH - 1.6));
      }
    }
    ctx.strokeStyle = pal.grid;
    ctx.lineWidth = 1;
    ctx.strokeRect(histX + 0.5, py + 0.5, histW, plotH);

    if (hoverIdx >= 0 && plotted[hoverIdx]) {
      const item = plotted[hoverIdx];
      const pt = item.pt;
      drawTooltip(
        ctx,
        pal,
        item.x,
        item.y,
        [
          { text: `#${pt.index || hoverIdx + 1} · ${pt.metered ? 'iota-e' : 'WLS'} · ${pt.y >= 0 ? '+' : ''}${pt.y.toFixed(2)}σ`, color: pal.tooltipText, weight: 600 }
        ],
        { w, h }
      );
    }

    registerHover(
      canvas,
      w,
      h,
      {
        hit: (mx, my) => {
          if (mx < px - 4 || mx > px + scatterW + 4 || my < py - 4 || my > py + plotH + 4) return null;
          let best = -1;
          let bestD = 13 * 13;
          plotted.forEach((item, i) => {
            const d = (mx - item.x) * (mx - item.x) + (my - item.y) * (my - item.y);
            if (d < bestD) {
              bestD = d;
              best = i;
            }
          });
          return best >= 0 ? { key: `${best}`, idx: best, mx, my } : null;
        }
      },
      () => drawScatterResidualPlot(canvas, cfg)
    );
    return { width: w, height: h };
  }

  // ── 9. 24-slot thermal / loading heatmap strip ────────────────────────────
  function drawThermalHeatmapStrip(canvas, cfg) {
    const c = cfg || {};
    const pal = palette(c.theme);
    const { ctx, w, h } = prepareCanvas(canvas, c);
    const slots = Array.isArray(c.slots) ? c.slots : [];
    if (!slots.length) return { width: w, height: h };
    const n = slots.length;
    const m = { left: 8, right: 8, top: 24, bottom: 16 };
    const px = m.left;
    const py = m.top;
    const pw = Math.max(40, w - m.left - m.right);
    const ph = Math.max(18, h - m.top - m.bottom);
    const gap = 2;
    const cellW = (pw - gap * (n - 1)) / n;
    const current = Number.isFinite(c.currentIndex) ? c.currentIndex : -1;
    const hoverIdx = canvas.__gmHover && Number.isFinite(canvas.__gmHover.idx) ? canvas.__gmHover.idx : -1;

    // Minimal metric readout (label · live value)
    if (c.readout) {
      setFont(ctx, 9.6, 700, true);
      ctx.fillStyle = pal.text;
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      ctx.fillText(truncateText(ctx, String(c.readout), w - 16), 8, 11);
    }

    const cells = [];
    slots.forEach((raw, i) => {
      const value = clamp(Number(raw) || 0, 0, 100);
      const x = px + i * (cellW + gap);
      const isCur = i === current;
      const isHover = i === hoverIdx;
      ctx.fillStyle = heatColor(pal, value);
      roundRectPath(ctx, x, py, cellW, ph, Math.min(3, cellW / 3));
      ctx.fill();
      if (isCur || isHover) {
        ctx.strokeStyle = pal.text;
        ctx.lineWidth = isCur ? 1.6 : 1.2;
        roundRectPath(ctx, x - 0.8, py - 0.8, cellW + 1.6, ph + 1.6, Math.min(3.4, cellW / 2.8));
        ctx.stroke();
      }
      if (isCur) {
        ctx.fillStyle = pal.text;
        ctx.beginPath();
        ctx.moveTo(x + cellW / 2, py - 5.5);
        ctx.lineTo(x + cellW / 2 - 3, py - 1.5);
        ctx.lineTo(x + cellW / 2 + 3, py - 1.5);
        ctx.closePath();
        ctx.fill();
      }
      cells.push({ x, w: cellW, value, i });
      if (i % 6 === 0) {
        setFont(ctx, 7.4, 700, true);
        ctx.fillStyle = isCur ? pal.text : pal.muted;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'top';
        ctx.fillText(String(i).padStart(2, '0'), x + cellW / 2, py + ph + 4);
      }
    });
    if (hoverIdx >= 0 && cells[hoverIdx]) {
      const cell = cells[hoverIdx];
      drawTooltip(
        ctx,
        pal,
        cell.x + cell.w / 2,
        py + ph / 2,
        [{ text: `${String(hoverIdx).padStart(2, '0')}:00 · ${fmt(cell.value, 1)}${c.unit || '%'}`, color: pal.tooltipText, weight: 600 }],
        { w, h }
      );
    }
    registerHover(
      canvas,
      w,
      h,
      {
        hit: (mx, my) => {
          if (mx < px || mx > px + pw || my < py - 6 || my > py + ph + 4) return null;
          const step = cellW + gap;
          const idx = Math.floor((mx - px) / step);
          if (idx < 0 || idx >= n) return null;
          return { key: idx, idx, mx, my };
        }
      },
      () => drawThermalHeatmapStrip(canvas, cfg)
    );
    return { width: w, height: h };
  }

  window.TELEMETRY_PALETTES = TELEMETRY_PALETTES;
  window.GRIDMIND_TELEMETRY_CHARTS = {
    TELEMETRY_PALETTES,
    palette,
    drawTimeSeriesWaveform,
    drawRadialArcGauge,
    drawPhasorDiagram,
    drawHarmonicSpectrumBars,
    drawGroupedStackedBars,
    drawDonutBreakdown,
    drawMiniSLDDiagram,
    drawScatterResidualPlot,
    drawThermalHeatmapStrip
  };
})();
