/*
 * GRIDMIND · Right-Side Live Telemetry Studio Controller
 * Step 03 — deterministic physics-grounded simulation engine + DOM controller.
 * External chart libraries: none. API: window.GRIDMIND_TELEMETRY
 */
(function () {
  'use strict';

  const CHARTS = window.GRIDMIND_TELEMETRY_CHARTS;
  if (!CHARTS) {
    console.error('[GRIDMIND] telemetry_charts.js must load before telemetry_panel.js');
    return;
  }
  const { palette: getPalette, TELEMETRY_PALETTES } = CHARTS;
  const TOPO = () => window.GRIDMIND_TOPOLOGY || null;
  const CONNECTOR = () => window.GRIDMIND_BUILDING_CONNECTOR || null;
  const T_AMB = 34;
  const MOBILE_BREAKPOINT = 768;

  // ───────────────────────────────────────────────────────────────────────────
  // Deterministic PRNG & math helpers
  // ───────────────────────────────────────────────────────────────────────────
  function hashString(str) {
    let h = 2166136261 >>> 0;
    const s = String(str || '');
    for (let i = 0; i < s.length; i += 1) {
      h ^= s.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return h >>> 0;
  }

  function mulberry32(seed) {
    let a = seed >>> 0;
    return function () {
      a = (a + 0x6d2b79f5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function makeGauss(rng) {
    let spare = null;
    return function () {
      if (spare !== null) {
        const v = spare;
        spare = null;
        return v;
      }
      let u = 0;
      let v = 0;
      while (u === 0) u = rng();
      while (v === 0) v = rng();
      const mag = Math.sqrt(-2 * Math.log(u));
      spare = mag * Math.sin(2 * Math.PI * v);
      return mag * Math.cos(2 * Math.PI * v);
    };
  }

  function clamp(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v));
  }

  function avg(arr) {
    if (!arr || !arr.length) return 0;
    return arr.reduce((a, b) => a + b, 0) / arr.length;
  }

  function fmt(value, digits) {
    if (!Number.isFinite(value)) return '—';
    const d = digits === undefined ? 1 : digits;
    return Number(value)
      .toFixed(d)
      .replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  }

  function firstFinite() {
    for (let i = 0; i < arguments.length; i += 1) {
      const v = arguments[i];
      if (Number.isFinite(v)) return v;
    }
    return null;
  }

  function parseCapacity(text) {
    const out = { mw: null, mva: null, kva: null, kwh: null, mwh: null, kw: null };
    const s = String(text || '').replace(/,/g, '');
    const re = /([\d.]+)\s*(mwh|kwh|mva|kva|mw|kw)/gi;
    let m;
    while ((m = re.exec(s))) {
      const v = parseFloat(m[1]);
      const unit = m[2].toLowerCase();
      if (Number.isFinite(v) && out[unit] === null) out[unit] = v;
    }
    if (out.mw === null && out.mva === null && out.kva === null && out.mwh === null && out.kwh === null) {
      const n = parseFloat(s);
      if (Number.isFinite(n)) out.mw = n;
    }
    return out;
  }

  const KW_STEPS = [1, 1.5, 2, 2.5, 3, 4, 5, 6].concat([8, 10, 12, 15, 20, 25, 30, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300]);
  function standardKw(raw) {
    const v = Math.max(1.5, raw);
    for (let i = 0; i < KW_STEPS.length; i += 1) {
      if (KW_STEPS[i] >= v) return KW_STEPS[i];
    }
    return Math.ceil(v / 500) * 500;
  }

  function shortName(name, max) {
    let s = String(name || 'Grid Asset');
    s = s
      .replace(/\s+Substation$/i, '')
      .replace(/\s+\d{2,3}(?:\/\d{2,3})+\s*kV(?:\s+GIS)?/gi, '')
      .replace(/\s+Thermal Power Station$/i, '')
      .replace(/\s+Power Station$/i, '')
      .replace(/\s+GIS\s+Substation$/i, ' GIS')
      .replace(/\s{2,}/g, ' ')
      .trim();
    const lim = max || 24;
    return s.length > lim ? s.slice(0, lim - 1) + '…' : s;
  }

  function trendOf(arr) {
    if (!Array.isArray(arr) || arr.length < 2) return 'flat';
    const a = arr[arr.length - 1];
    const b = arr[arr.length - 2];
    if (!Number.isFinite(a) || !Number.isFinite(b)) return 'flat';
    const diff = a - b;
    const eps = Math.max(1e-5, Math.abs(a) * 0.0004);
    if (diff > eps) return 'up';
    if (diff < -eps) return 'down';
    return 'flat';
  }

  function escHtml(v) {
    return String(v === undefined || v === null ? '' : v).replace(/[&<>"]/g, (c) => {
      if (c === '&') return '&amp;';
      if (c === '<') return '&lt;';
      if (c === '>') return '&gt;';
      return '&quot;';
    });
  }

  // ───────────────────────────────────────────────────────────────────────────
  // State & DOM
  // ───────────────────────────────────────────────────────────────────────────
  let panelEl = null;
  let refs = null;
  const state = {
    open: false,
    theme: 'day',
    tab: 'all',
    paused: false,
    tickCount: 0,
    active: null,
    sim: null,
    charts: [],
    tickTimer: null,
    overrides: new Map(),
    mitigations: new Map(),
    lastMetrics: null,
    resizeRaf: 0,
    journeyExpanded: false,
    mobileExpanded: false
  };

  function warmWebFonts() {
    if (!document.fonts || typeof document.fonts.load !== 'function') return;
    [
      '400 12px Poppins',
      '500 12px Poppins',
      '600 12px Poppins',
      '700 12px Poppins'
    ].forEach((spec) => {
      document.fonts.load(spec).catch(() => {});
    });
  }

  function initPanel() {
    panelEl = document.getElementById('telemetryPanel');
    if (!panelEl) return;
    state.theme = document.body.dataset.theme || 'day';
    panelEl.innerHTML = `
      <div class="telemetry-scroll" id="tpBody" tabindex="0" aria-label="Live asset visualizations">
        <div class="telemetry-viz-grid" id="tpGrid"></div>
      </div>
      <button class="telemetry-close" id="tpClose" type="button" title="Close telemetry" aria-label="Close telemetry">×</button>`;
    refs = {
      close: document.getElementById('tpClose'),
      body: document.getElementById('tpBody'),
      grid: document.getElementById('tpGrid')
    };
    bindPanelEvents();
    if (typeof ResizeObserver === 'function') {
      const ro = new ResizeObserver(() => scheduleRedraw());
      ro.observe(panelEl);
    }
    window.addEventListener('resize', scheduleRedraw);
    window.addEventListener('resize', syncResponsiveState);
    document.addEventListener('visibilitychange', onVisibilityChange);
    warmWebFonts();
    window.addEventListener('load', warmWebFonts, { once: true });
    if (document.fonts && document.fonts.ready && typeof document.fonts.ready.then === 'function') {
      document.fonts.ready
        .then(() => {
          if (state.open) {
            redrawCharts();
            scheduleRedraw();
          }
        })
        .catch(() => {});
    }
  }

  function isMobileViewport() {
    return typeof window !== 'undefined' && window.innerWidth <= MOBILE_BREAKPOINT;
  }

  function syncDockGraphsToggle() {
    const button = document.getElementById('ddGraphsBtn');
    if (!button) return;
    button.setAttribute('aria-expanded', String(Boolean(state.mobileExpanded)));
    button.classList.toggle('is-active', Boolean(state.mobileExpanded));
  }

  function bindPanelEvents() {
    if (!refs) return;
    refs.close.addEventListener('click', () => {
      if (isMobileViewport()) {
        setMobileExpanded(false);
        return;
      }
      const api = window.GRIDMIND_MAP;
      if (api && typeof api.clearTrace === 'function') api.clearTrace();
      else close();
    });
  }

  function scheduleRedraw() {
    if (state.resizeRaf) return;
    state.resizeRaf = window.requestAnimationFrame(() => {
      state.resizeRaf = 0;
      if (state.open) redrawCharts();
    });
  }

  function onVisibilityChange() {
    if (document.hidden) {
      stopTicker();
    } else if (state.open && !state.paused) {
      startTicker();
      scheduleRedraw();
    }
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Selection normalisation & helpers
  // ───────────────────────────────────────────────────────────────────────────
  function resolveSelection(selection) {
    if (!selection || typeof selection !== 'object') return null;
    let subject = null;
    let type = selection.type || null;
    if (selection.building && typeof selection.building === 'object') {
      subject = selection.building;
      type = 'building';
    } else if (selection.asset && typeof selection.asset === 'object') {
      subject = selection.asset;
      type = 'asset';
    } else if (
      selection.kind === 'building' ||
      selection.classification ||
      selection.loadKw !== undefined ||
      selection.buildingId
    ) {
      subject = selection;
      type = 'building';
    } else {
      subject = selection.subject || selection;
      type = type || (subject.kind === 'building' ? 'building' : 'asset');
    }
    if (!subject || !subject.id) return null;
    const coords = subject.coordinates
      ? subject.coordinates.slice(0, 2)
      : [subject.lng, subject.lat];
    return {
      selection,
      type,
      subject,
      id: String(subject.id),
      coordinates: Array.isArray(coords) && Number.isFinite(coords[0]) ? coords : null
    };
  }

  function suiteFor(info) {
    const s = info.subject;
    if (info.type === 'building' || s.kind === 'building' || s.classification) return 'building';
    const kind = String(s.kind || '');
    if (kind === 'power_plant' || kind === 'eht_gate') return 'plant';
    if (kind === 'substation_400' || kind === 'substation_230' || kind === 'substation_110' || kind === 'distribution_33') return 'substation';
    if (kind === 'street_dt' || kind === 'ward_dt') return 'dt';
    if (kind === 'der_solar' || kind === 'der_wind' || kind === 'der_bess' || String(s.category || '') === 'der') return 'der';
    if (s.loadKw !== undefined) return 'building';
    return 'substation';
  }

  function zoneFor(subject) {
    if (subject.zoneName) return subject.zoneName;
    if (subject.dtZone) return subject.dtZone;
    if (subject.zoneId) return subject.zoneId;
    const topology = TOPO();
    if (topology) {
      const parentId = subject.dtId || subject.streetDtId || subject.wardMasterDtId || subject.parentId;
      if (parentId) {
        const node = topology.getNode(parentId);
        if (node && node.zoneName) return node.zoneName;
      }
    }
    return 'Greater Chennai';
  }

  function makeSimBase(info, suite) {
    const subject = info.subject;
    const id = info.id;
    const rng = mulberry32(hashString(id + ':gm-telemetry-v1'));
    const sim = {
      suite,
      id,
      subject,
      selection: info.selection,
      info,
      name: subject.name || (suite === 'building' ? `Building ${id}` : id),
      zone: zoneFor(subject),
      metered: Boolean(subject.metered),
      coordinates: info.coordinates,
      rng,
      gauss: makeGauss(rng),
      elapsed: 0,
      waves: {},
      overrides: () => state.overrides.get(id) || {}
    };
    return sim;
  }

  function seedWave(sim, key, meanFn, sigma, damp) {
    const arr = new Array(60);
    const d = clamp(damp, 0.05, 0.99);
    const scale = Math.sqrt(1 - d * d);
    let dev = 0;
    for (let i = 0; i < 60; i += 1) {
      const t = i - 59;
      dev = dev * d + sim.gauss() * sigma * scale;
      arr[i] = meanFn(t) + dev;
    }
    const w = { arr, meanFn, sigma, damp: d, dev };
    sim.waves[key] = w;
    return w;
  }

  function stepWave(sim, key, t) {
    const w = sim.waves[key];
    if (!w) return 0;
    const scale = Math.sqrt(1 - w.damp * w.damp);
    w.dev = w.dev * w.damp + sim.gauss() * w.sigma * scale;
    const mean = w.meanFn(t);
    w.arr.push(mean + w.dev);
    w.arr.shift();
    return w.arr[59];
  }

  function advanceAtMean(sim, key, mean) {
    const w = sim.waves[key];
    if (!w) return 0;
    const scale = Math.sqrt(1 - w.damp * w.damp);
    w.dev = w.dev * w.damp + sim.gauss() * w.sigma * scale;
    w.arr.push(mean + w.dev);
    w.arr.shift();
    return w.arr[59];
  }

  function corridorHubs(subject, rng, count) {
    const topo = TOPO();
    const primary = [];
    const fallback = [];
    if (topo && topo.nodes) {
      topo.nodes.forEach((node) => {
        if (!node || node.id === subject.id) return;
        if (node.kind !== 'substation_400' && node.kind !== 'substation_230') return;
        if (Array.isArray(node.upstreamChain) && node.upstreamChain.includes(subject.id)) primary.push(node);
        fallback.push(node);
      });
    }
    let list = primary.slice();
    if (list.length < 3) {
      fallback.forEach((n) => {
        if (!list.includes(n) && list.length < 4) list.push(n);
      });
    }
    list = list.slice(0, count || 4);
    if (!list.length) list = [{ name: 'Chennai 400 kV Grid', capacity: '630 MVA' }];
    const weights = list.map((n) => {
      const cap = parseCapacity(n.capacity);
      return (cap.mva || 300) * (0.62 + rng() * 0.95);
    });
    const sum = weights.reduce((a, b) => a + b, 0) || 1;
    return list.map((n, i) => ({
      id: n.id || `hub-${i}`,
      name: n.name || n.id || `Corridor ${i + 1}`,
      share: weights[i] / sum
    }));
  }

  function nearestTies(subject, rng, count) {
    const topo = TOPO();
    const found = [];
    if (topo && topo.ties && Array.isArray(subject.coordinates)) {
      topo.ties.forEach((tie) => {
        if (!tie || !Array.isArray(tie.coordinates)) return;
        const d = topo.haversineMeters(subject.coordinates, tie.coordinates);
        found.push({ tie, d });
      });
    }
    found.sort((a, b) => a.d - b.d);
    const picked = found.slice(0, count).map(({ tie, d }) => {
      const mva = parseCapacity(tie.capacity).mva || 8;
      const capA = (mva * 1000) / (Math.sqrt(3) * 11);
      const committed = capA * (0.3 + rng() * 0.12);
      return {
        id: tie.id,
        code: tie.code || tie.id,
        name: tie.name || tie.id,
        capacity: tie.capacity || `${mva} MVA`,
        mva,
        distanceM: d,
        capA,
        committedA: committed,
        headroomA: Math.max(0, capA - committed)
      };
    });
    while (picked.length < count) {
      const mva = 8;
      const capA = (mva * 1000) / (Math.sqrt(3) * 11);
      const committed = capA * 0.36;
      picked.push({
        id: `TIE-0${picked.length + 1}`,
        code: `TIE-0${picked.length + 1}`,
        name: `FLISR Backup Tie 0${picked.length + 1}`,
        capacity: '8 MVA',
        mva,
        distanceM: null,
        capA,
        committedA: committed,
        headroomA: capA - committed
      });
    }
    return picked;
  }

  function buildingDropLength(subject) {
    let len = 0;
    const topo = TOPO();
    if (Array.isArray(subject.drop) && subject.drop.length >= 2 && topo && topo.haversineMeters) {
      for (let i = 1; i < subject.drop.length; i += 1) {
        const a = subject.drop[i - 1];
        const b = subject.drop[i];
        if (Array.isArray(a) && Array.isArray(b)) len += topo.haversineMeters(a, b);
      }
    }
    if (!len) len = Number(subject.streetDtDistanceM) || Number(subject.dtDistanceM) || 16.8;
    return Math.max(0.1, Math.round(len * 10) / 10);
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Simulation builders — physics-grounded & deterministic
  // ───────────────────────────────────────────────────────────────────────────
  function createPlantSim(info) {
    const sim = makeSimBase(info, 'plant');
    const subject = sim.subject;
    const rng = sim.rng;
    const isGate = subject.kind === 'eht_gate';
    const cap = parseCapacity(subject.capacity);
    const ratedMW = cap.mw || cap.mva || 1000;
    const pctBase = isGate ? 0.56 + rng() * 0.24 : 0.56 + rng() * 0.26;
    const pfBase = 0.885 + rng() * 0.055;
    const freqBase = 49.972 + (rng() - 0.5) * 0.045;
    const vpuBase = 0.988 + rng() * 0.026;
    const harmBase = 0.82 + rng() * 0.42;
    const ph1 = rng() * 6.283;
    const ph2 = rng() * 6.283;
    const ph3 = rng() * 6.283;
    const baseHarm = { H3: 0.52, H5: 0.78, H7: 0.44, H9: 0.2, H11: 0.32, H13: 0.16, H15: 0.1 };
    const baseThd = Math.sqrt(Object.keys(baseHarm).reduce((s, k) => s + baseHarm[k] * baseHarm[k], 0));
    const pMwBase = ratedMW * pctBase;
    const mvarBase = pMwBase * Math.tan(Math.acos(pfBase));
    const profile = [0.84, 0.8, 0.81, 0.86, 0.91, 0.95, 0.98, 1.0, 0.97, 0.93, 0.87, 0.83];
    const avgP = avg(profile);
    const schedule = profile.map((f) => ratedMW * pctBase * (f / avgP) * (0.97 + rng() * 0.05));
    const actualBase = schedule.map((v) => v * (0.96 + rng() * 0.08));
    const heatBase = [];
    for (let h = 0; h < 24; h += 1) {
      const pos = h / 2;
      const i0 = Math.floor(pos) % 12;
      const i1 = Math.min(11, i0 + 1);
      const tf = pos - Math.floor(pos);
      const f = profile[i0] * (1 - tf) + profile[i1] * tf;
      heatBase.push(clamp(pctBase * 100 * (0.72 + 0.36 * (f / avgP)) + (rng() - 0.5) * 8, 8, 98));
    }
    Object.assign(sim, {
      isGate,
      ratedMW,
      capText: subject.capacity || `${ratedMW} MW`,
      pctBase,
      pfBase,
      freqBase,
      vpuBase,
      harmBase,
      baseHarm,
      baseThd,
      hubList: corridorHubs(subject, rng, 4),
      schedule,
      actualBase,
      heatBase
    });
    seedWave(sim, 'mw', (t) => pMwBase * (1 + 0.012 * Math.sin(t / 17 + ph1) + 0.004 * Math.sin(t / 5.3 + ph3)), ratedMW * 0.0022, 0.9);
    seedWave(sim, 'mvar', (t) => mvarBase * (1 + 0.02 * Math.sin(t / 23 + ph2)), Math.max(0.5, mvarBase * 0.01), 0.88);
    seedWave(sim, 'freq', (t) => freqBase + 0.009 * Math.sin(t / 14 + ph3), 0.0055, 0.82);

    sim.refresh = function () {
      const ov = sim.overrides();
      const t = sim.elapsed;
      const wM = sim.waves.mw;
      const wQ = sim.waves.mvar;
      const wF = sim.waves.freq;
      let mw = wM.arr[59];
      let mvar = wQ.arr[59];
      let freq = wF.arr[59];
      let vpu = clamp(sim.vpuBase + 0.004 * Math.sin(t / 37 + ph1), 0.93, 1.07);
      const outage = Boolean(ov.outage || ov.blackout || ov.breakerOpen);
      if (outage) {
        mw = 0;
        mvar = 0;
      }
      if (Number.isFinite(ov.mw)) mw = ov.mw;
      if (Number.isFinite(ov.powerMw)) mw = ov.powerMw;
      if (Number.isFinite(ov.loadPct)) mw = (sim.ratedMW * ov.loadPct) / 100;
      if (Number.isFinite(ov.mvar)) mvar = ov.mvar;
      if (Number.isFinite(ov.pf)) mvar = mw * Math.tan(Math.acos(clamp(ov.pf, 0.5, 1)));
      if (Number.isFinite(ov.frequencyHz)) freq = ov.frequencyHz;
      if (Number.isFinite(ov.voltagePu)) vpu = ov.voltagePu;
      else if (Number.isFinite(ov.voltageKv)) vpu = ov.voltageKv / 400;
      mw = Math.max(0, mw);
      wM.arr[59] = mw;
      wQ.arr[59] = mvar;
      wF.arr[59] = freq;
      const S = Math.hypot(mw, mvar);
      const pf = S > 0.0001 ? mw / S : 0;
      const pct = sim.ratedMW > 0 ? (mw / sim.ratedMW) * 100 : 0;
      let scale = sim.harmBase * (1 + 0.03 * Math.sin(t / 19 + ph2));
      if (Number.isFinite(ov.thdV)) scale = Math.max(0.05, ov.thdV) / sim.baseThd;
      const harmonics = [{ label: 'H1', value: 100 }];
      let sumSq = 0;
      Object.keys(sim.baseHarm).forEach((k, i) => {
        const jit = 1 + 0.025 * Math.sin(t / 13 + i * 1.7 + ph3);
        const val = sim.baseHarm[k] * scale * jit;
        sumSq += val * val;
        harmonics.push({ label: k, value: val });
      });
      const thdV = Math.sqrt(sumSq);
      let thdI = thdV * (0.89 + 0.08 * Math.sin(t / 17 + ph2));
      if (Number.isFinite(ov.thdI)) thdI = ov.thdI;
      const rr = clamp(pct / 100, 0, 1.3);
      const hotSpotC = Number.isFinite(ov.tempC)
        ? ov.tempC
        : Number.isFinite(ov.hotSpotC)
          ? ov.hotSpotC
          : 34 + 28 * Math.pow(rr, 1.6) + 34 * Math.pow(rr, 1.8);
      sim.metrics = {
        mw,
        mvar,
        S,
        pf,
        pct,
        freq,
        vpu,
        busKv: 400 * vpu,
        thdV,
        thdI,
        harmonics,
        hotSpotC,
        breakerOpen: outage,
        imbalancePct: 0.16 + Math.abs(Math.sin(t / 31 + ph1)) * 0.24,
        currentSlot: Math.floor(new Date().getHours() / 2),
        currentHour: new Date().getHours()
      };
    };
    sim.tick = function () {
      const t = (sim.elapsed += 1);
      stepWave(sim, 'mw', t);
      stepWave(sim, 'mvar', t);
      stepWave(sim, 'freq', t);
      sim.refresh();
    };
    sim.getKpi = function () {
      const m = sim.metrics;
      const freqOk = m.freq >= 49.9 && m.freq <= 50.05;
      const freqAlarm = m.freq < 49.85 || m.freq > 50.1;
      const health = 96.4 + clamp(1.8 * Math.sin(sim.elapsed / 41 + ph1), -1.5, 1.5);
      return [
        {
          label: 'Active Output',
          value: fmt(m.mw, m.mw >= 100 ? 0 : 1),
          unit: 'MW',
          sub: `${m.pct.toFixed(1)}% of ${fmt(sim.ratedMW, 0)} MW`,
          status: m.pct > 95 || m.pct < 30 ? 'alarm' : m.pct > 88 || m.pct < 45 ? 'elevated' : 'optimal',
          trend: trendOf(sim.waves.mw.arr)
        },
        {
          label: 'Bus Voltage',
          value: fmt(m.busKv, 1),
          unit: 'kV',
          sub: `${m.vpu.toFixed(3)} p.u. · 400 kV bus`,
          status: m.vpu >= 0.97 && m.vpu <= 1.03 ? 'optimal' : Math.abs(m.vpu - 1) > 0.06 ? 'alarm' : 'elevated',
          trend: trendOf(sim.waves.mw.arr)
        },
        {
          label: 'Grid Frequency',
          value: m.freq.toFixed(3),
          unit: 'Hz',
          sub: 'IEGC 49.90–50.05 Hz',
          status: freqOk ? 'optimal' : freqAlarm ? 'alarm' : 'elevated',
          trend: trendOf(sim.waves.freq.arr)
        },
        {
          label: 'Power Factor',
          value: m.pf.toFixed(3),
          unit: '',
          sub: `THD-V ${m.thdV.toFixed(2)}% · Health ${health.toFixed(1)}%`,
          status: m.pf >= 0.88 ? 'optimal' : m.pf >= 0.82 ? 'elevated' : 'alarm',
          trend: trendOf(sim.waves.mw.arr)
        }
      ];
    };
    sim.refresh();
    return sim;
  }

  function createSubstationSim(info) {
    const sim = makeSimBase(info, 'substation');
    const subject = sim.subject;
    const rng = sim.rng;
    const cap = parseCapacity(subject.capacity);
    const ratedMva = cap.mva || cap.mw || 16;
    const levelMatch = String(subject.voltage || '110/33 kV').match(/\d+(?:\.\d+)?/g);
    const levels = levelMatch ? levelMatch.map(Number) : [110, 33];
    const hvKv = levels[0] || 110;
    const lvKv = levels[1] || Math.max(11, Math.round(hvKv / 3));
    const pctBase = 0.48 + rng() * 0.34;
    const pfBase = 0.945 + rng() * 0.035;
    const vpuBase = 0.985 + rng() * 0.032;
    const ph1 = rng() * 6.283;
    const ph2 = rng() * 6.283;
    const ph3 = rng() * 6.283;
    const sBase = ratedMva * pctBase;
    const pBase = sBase * pfBase;
    const profile = [0.72, 0.64, 0.62, 0.68, 0.78, 0.88, 0.95, 0.98, 0.96, 0.96, 0.92, 0.84];
    const avgP = avg(profile);
    const actual24 = profile.map((f) => ratedMva * pctBase * (f / avgP) * (0.97 + rng() * 0.05));
    const forecast24 = actual24.map((v, i) => v * (0.988 + 0.02 * Math.sin(i * 1.3 + ph1) + (rng() - 0.5) * 0.012));
    const baseHarm = { H3: 1.8, H5: 2.5, H7: 1.35, H9: 0.65, H11: 1.05, H13: 0.48, H15: 0.28 };
    const baseThd = Math.sqrt(Object.keys(baseHarm).reduce((s, k) => s + baseHarm[k] * baseHarm[k], 0));
    const harmBase = 0.82 + rng() * 0.28;
    const imbBase = 0.016 + rng() * 0.024;
    const mixBase =
      subject.kind === 'substation_400'
        ? [0.3, 0.32, 0.28, 0.1]
        : subject.kind === 'substation_230'
          ? [0.36, 0.3, 0.24, 0.1]
          : subject.kind === 'substation_110'
            ? [0.44, 0.28, 0.19, 0.09]
            : [0.48, 0.26, 0.18, 0.08];
    const mixJit = mixBase.map((v) => Math.max(0.04, v + (rng() - 0.5) * 0.08));
    const mixSum = mixJit.reduce((a, b) => a + b, 0) || 1;
    const mix = ['Residential', 'Commercial', 'Industrial', 'Priority Landmarks'].map((label, i) => ({
      label,
      value: (mixJit[i] / mixSum) * 100
    }));
    const ties = nearestTies(subject, rng, 2);
    const parentNode = TOPO() && subject.parentId ? TOPO().getNode(subject.parentId) : null;
    const parentName = subject.parentName || (parentNode && parentNode.name) || 'Transmission Grid';
    const feederCount = 6 + Math.floor(rng() * 7);
    Object.assign(sim, {
      ratedMva,
      hvKv,
      lvKv,
      pctBase,
      pfBase,
      vpuBase,
      baseHarm,
      baseThd,
      harmBase,
      imbBase,
      mix,
      ties,
      parentName,
      feederCount,
      actual24,
      forecast24,
      mape: 1.1 + rng() * 0.7,
      tapBase: clamp(Math.round((1.0 - vpuBase) * 24), -4, 4)
    });
    const sMean = (t) => sBase * (1 + 0.015 * Math.sin(t / 21 + ph1) + 0.004 * Math.sin(t / 7.4 + ph2));
    seedWave(sim, 'sMva', sMean, ratedMva * 0.003, 0.9);
    seedWave(sim, 'pMw', (t) => sMean(t) * pfBase * (1 + 0.004 * Math.sin(t / 16 + ph3)), ratedMva * 0.0026, 0.9);
    seedWave(sim, 'vR', (t) => vpuBase * (1 + 0.003 * Math.sin(t / 25 + ph1)) + 0.0012, 0.0011, 0.78);
    seedWave(sim, 'vY', (t) => vpuBase * (1 + 0.003 * Math.sin(t / 25 + ph1 + 2.094)) - 0.0007, 0.0011, 0.78);
    seedWave(sim, 'vB', (t) => vpuBase * (1 + 0.003 * Math.sin(t / 25 + ph1 + 4.188)) - 0.0005, 0.0011, 0.78);
    const rAt = (t) => clamp(sMean(t) / ratedMva, 0.05, 1.25);
    seedWave(sim, 'oilC', (t) => T_AMB + 26 * Math.pow(rAt(t), 1.6), 0.55, 0.92);
    seedWave(sim, 'hotSpotC', (t) => T_AMB + 26 * Math.pow(rAt(t), 1.6) + 36 * Math.pow(rAt(t), 1.8), 0.65, 0.92);

    function effectiveS(ov) {
      let s = sim.waves.sMva.arr[59];
      if (ov.outage || ov.blackout || ov.breakerOpen) return 0;
      const sVal = firstFinite(
        ov.powerMva,
        ov.loadMva,
        ov.loadPct !== undefined ? (sim.ratedMva * ov.loadPct) / 100 : null
      );
      if (sVal !== null) s = sVal;
      return Math.max(0, s);
    }

    sim.refresh = function (fromTick) {
      const ov = sim.overrides();
      const t = sim.elapsed;
      const outage = Boolean(ov.outage || ov.blackout || ov.breakerOpen);
      const sVal = firstFinite(
        ov.powerMva,
        ov.loadMva,
        ov.loadPct !== undefined ? (sim.ratedMva * ov.loadPct) / 100 : null
      );
      const sChanged = sVal !== null;
      let s = outage ? 0 : sChanged ? sVal : sim.waves.sMva.arr[59];
      s = Math.max(0, s);
      let p = sim.waves.pMw.arr[59];
      if (outage) p = 0;
      else if (sChanged) p = s * sim.pfBase;
      if (Number.isFinite(ov.pf) && !outage) p = s * clamp(ov.pf, 0.5, 1);
      if (!outage && !sChanged && Number.isFinite(ov.pf)) p = s * clamp(ov.pf, 0.5, 1);
      p = Math.max(0, Math.min(s || p, p));
      const pf = s > 0.0001 ? clamp(p / s, 0.2, 1) : 0;
      const q = Math.sqrt(Math.max(0, s * s - p * p));
      let vR = sim.waves.vR.arr[59];
      let vY = sim.waves.vY.arr[59];
      let vB = sim.waves.vB.arr[59];
      if (Number.isFinite(ov.voltagePu)) {
        vR = ov.voltagePu + 0.0012;
        vY = ov.voltagePu - 0.0007;
        vB = ov.voltagePu - 0.0005;
      } else if (Number.isFinite(ov.voltageKv)) {
        const pu = ov.voltageKv / sim.hvKv;
        vR = pu + 0.0012;
        vY = pu - 0.0007;
        vB = pu - 0.0005;
      }
      sim.waves.sMva.arr[59] = s;
      sim.waves.pMw.arr[59] = p;
      sim.waves.vR.arr[59] = vR;
      sim.waves.vY.arr[59] = vY;
      sim.waves.vB.arr[59] = vB;
      const vAvg = (vR + vY + vB) / 3;
      const r = clamp(s / sim.ratedMva, 0, 1.35);
      let oil;
      let hotSpot;
      if (fromTick) {
        oil = sim.waves.oilC.arr[59];
        hotSpot = sim.waves.hotSpotC.arr[59];
      } else {
        oil = T_AMB + 26 * Math.pow(r, 1.6);
        hotSpot = oil + 36 * Math.pow(r, 1.8);
      }
      if (Number.isFinite(ov.tempC)) oil = ov.tempC;
      if (Number.isFinite(ov.hotSpotC)) hotSpot = ov.hotSpotC;
      else if (Number.isFinite(ov.tempC)) hotSpot = ov.tempC;
      if (Number.isFinite(ov.windingTempC)) hotSpot = ov.windingTempC;
      sim.waves.oilC.arr[59] = oil;
      sim.waves.hotSpotC.arr[59] = hotSpot;
      const iRated = (sim.ratedMva * 1000) / (Math.sqrt(3) * sim.lvKv);
      const iMean = s > 0 ? (s * 1000) / (Math.sqrt(3) * sim.lvKv) : 0;
      const imb = sim.imbBase * (1 + 0.12 * Math.sin(t / 43 + ph2));
      const IR = iMean * (1 + imb * 0.55);
      const IY = iMean * (1 - imb * 0.18);
      const IB = iMean * (1 - imb * 0.37);
      const nx = IR - 0.5 * (IY + IB);
      const ny = -0.8660254 * IY + 0.8660254 * IB;
      const IN = Math.hypot(nx, ny);
      const tap = clamp(sim.tapBase + Math.round((1 - vAvg) * 18), -5, 5);
      const tapText = `${tap >= 0 ? '+' : ''}${tap}`;
      const risk = clamp(((hotSpot - 55) / 40) * 100, 0, 100);
      let scale = sim.harmBase * (1 + 0.03 * Math.sin(t / 29 + ph2));
      if (Number.isFinite(ov.thdV)) scale = Math.max(0.05, ov.thdV) / sim.baseThd;
      const harmonics = [{ label: 'H1', value: 100 }];
      let sumSq = 0;
      Object.keys(sim.baseHarm).forEach((k, i) => {
        const val = sim.baseHarm[k] * scale * (1 + 0.025 * Math.sin(t / 13 + i * 1.6 + ph3));
        sumSq += val * val;
        harmonics.push({ label: k, value: val });
      });
      const thdV = Math.sqrt(sumSq);
      let thdI = thdV * 1.14;
      if (Number.isFinite(ov.thdI)) thdI = ov.thdI;
      sim.metrics = {
        sMva: s,
        pMw: p,
        qMvar: q,
        pf,
        loadPct: r * 100,
        voltageKv: vAvg * sim.hvKv,
        vpu: vAvg,
        vR,
        vY,
        vB,
        oilC: oil,
        hotSpotC: hotSpot,
        m1Risk: risk,
        iRated,
        iMean,
        IR,
        IY,
        IB,
        IN,
        imbPct: imb * 100,
        tap,
        tapText,
        harmonics,
        thdV,
        thdI,
        ties: sim.ties,
        feederCount: sim.feederCount,
        breakerOpen: outage,
        currentSlot: Math.floor(new Date().getHours() / 2)
      };
    };
    sim.tick = function () {
      const t = (sim.elapsed += 1);
      stepWave(sim, 'sMva', t);
      stepWave(sim, 'pMw', t);
      stepWave(sim, 'vR', t);
      stepWave(sim, 'vY', t);
      stepWave(sim, 'vB', t);
      const sEst = effectiveS(sim.overrides());
      const r = clamp(sEst / sim.ratedMva, 0.02, 1.3);
      advanceAtMean(sim, 'oilC', T_AMB + 26 * Math.pow(r, 1.6));
      advanceAtMean(sim, 'hotSpotC', T_AMB + 26 * Math.pow(r, 1.6) + 36 * Math.pow(r, 1.8));
      sim.refresh(true);
    };
    sim.getKpi = function () {
      const m = sim.metrics;
      return [
        {
          label: 'Substation Load',
          value: fmt(m.sMva, 1),
          unit: 'MVA',
          sub: `${m.loadPct.toFixed(1)}% of ${sim.ratedMva} MVA · P ${m.pMw.toFixed(1)} MW`,
          status: m.loadPct > 95 ? 'alarm' : m.loadPct > 85 ? 'elevated' : 'optimal',
          trend: trendOf(sim.waves.sMva.arr)
        },
        {
          label: 'Bus Voltage',
          value: m.vpu.toFixed(3),
          unit: 'p.u.',
          sub: `${m.voltageKv.toFixed(1)} kV · OLTC ${m.tapText}`,
          status: m.vpu >= 0.95 && m.vpu <= 1.05 ? 'optimal' : m.vpu >= 0.93 && m.vpu <= 1.07 ? 'elevated' : 'alarm',
          trend: trendOf(sim.waves.vR.arr)
        },
        {
          label: 'Hot-Spot Temp',
          value: m.hotSpotC.toFixed(1),
          unit: '°C',
          sub: `M1 Risk ${m.m1Risk.toFixed(0)}% · +60 min`,
          status: m.hotSpotC >= 95 ? 'alarm' : m.hotSpotC >= 80 ? 'elevated' : 'optimal',
          trend: trendOf(sim.waves.hotSpotC.arr)
        },
        {
          label: 'Power Factor',
          value: m.pf.toFixed(3),
          unit: '',
          sub: `THD-V ${m.thdV.toFixed(2)}% · M3 MAPE ${sim.mape.toFixed(1)}%`,
          status: m.pf >= 0.93 ? 'optimal' : m.pf >= 0.88 ? 'elevated' : 'alarm',
          trend: trendOf(sim.waves.sMva.arr)
        }
      ];
    };
    sim.refresh();
    return sim;
  }

  function createDtSim(info) {
    const sim = makeSimBase(info, 'dt');
    const subject = sim.subject;
    const rng = sim.rng;
    const kva = Number(subject.kva) || parseCapacity(subject.capacity).kva || 250;
    const isStreet = subject.kind === 'street_dt' || subject.category === 'street_dt';
    const givenLoad = Number(subject.loadPct);
    const loadPctBase = Number.isFinite(givenLoad) && givenLoad > 0 ? givenLoad : 48 + rng() * 30;
    const rBase = loadPctBase / 100;
    const pfBase = 0.9 + rng() * 0.055;
    const vllBase = 415 * (0.985 + rng() * 0.032);
    const unbBase = 0.024 + rng() * 0.044;
    const ntlBase = 18 + rng() * 46;
    const ph1 = rng() * 6.283;
    const ph2 = rng() * 6.283;
    const ph3 = rng() * 6.283;
    const connector = CONNECTOR();
    let homesList = [];
    if (isStreet && connector && typeof connector.getBuildingsForStreetDt === 'function') {
      try {
        homesList = connector.getBuildingsForStreetDt(subject.id) || [];
      } catch (e) {
        homesList = [];
      }
    }
    const homesTotal = Math.max(1, Number(isStreet ? subject.connectedHomes : subject.connectedConsumers) || homesList.length || 24);
    let meteredHomes;
    if (homesList.length) {
      const ratio = homesList.filter((h) => h.metered).length / homesList.length;
      meteredHomes = Math.round(homesTotal * ratio);
    } else {
      meteredHomes = Math.round(homesTotal * (0.28 + rng() * 0.1));
    }
    meteredHomes = clamp(meteredHomes, 0, homesTotal);
    const homesUnmetered = homesTotal - meteredHomes;
    const parentNode = TOPO() && subject.parentId ? TOPO().getNode(subject.parentId) : null;
    const parentName = subject.parentName || subject.parentLabel || (parentNode && parentNode.name) || 'Ward Distribution Hub';
    const baseHarm = { H3: 3.4, H5: 2.3, H7: 1.55, H9: 0.85, H11: 0.62, H13: 0.36, H15: 0.24 };
    const baseThd = Math.sqrt(Object.keys(baseHarm).reduce((s, k) => s + baseHarm[k] * baseHarm[k], 0));
    const harmBase = 0.95 + rng() * 0.32;
    const techLoss = 4.9 + rng() * 1.1;
    const ntlLoss = 3.9 + rng() * 1.2;
    Object.assign(sim, {
      kva,
      isStreet,
      loadPctBase,
      pfBase,
      vllBase,
      unbBase,
      ntlBase,
      homesTotal,
      meteredHomes,
      homesUnmetered,
      parentName,
      baseHarm,
      baseThd,
      harmBase,
      techLoss,
      ntlLoss
    });
    const sMean = (t) => kva * rBase * (1 + 0.018 * Math.sin(t / 19 + ph1) + 0.005 * Math.sin(t / 6.1 + ph2));
    seedWave(sim, 'sKva', sMean, kva * 0.004, 0.9);
    seedWave(sim, 'kw', (t) => sMean(t) * pfBase * (1 + 0.006 * Math.sin(t / 15 + ph3)), kva * 0.0032, 0.9);
    seedWave(sim, 'vll', (t) => vllBase + 0.7 * Math.sin(t / 27 + ph2), 0.5, 0.86);
    const rAt = (t) => clamp(sMean(t) / kva, 0.05, 1.25);
    seedWave(sim, 'oilC', (t) => T_AMB + 34 * Math.pow(rAt(t), 1.6), 0.55, 0.93);
    seedWave(sim, 'hotSpotC', (t) => T_AMB + 34 * Math.pow(rAt(t), 1.6) + 42 * Math.pow(rAt(t), 1.8), 0.65, 0.93);

    function readLoad(ov) {
      if (ov.outage || ov.blackout || ov.breakerOpen) return { s: 0, p: 0, forced: true };
      const sOverride = firstFinite(
        ov.powerKva,
        ov.loadKva,
        ov.powerMva !== undefined ? ov.powerMva * 1000 : null,
        ov.loadPct !== undefined ? (kva * ov.loadPct) / 100 : null
      );
      const pOverride = firstFinite(ov.loadKw, ov.kw, ov.powerKw);
      const s = sOverride !== null ? Math.max(0, sOverride) : null;
      const p = pOverride !== null ? Math.max(0, pOverride) : null;
      return { s, p, forced: s !== null || p !== null };
    }

    sim.refresh = function (fromTick) {
      const ov = sim.overrides();
      const t = sim.elapsed;
      const loadOv = readLoad(ov);
      let s = loadOv.forced ? loadOv.s : sim.waves.sKva.arr[59];
      let p;
      if (loadOv.forced) {
        if (loadOv.p !== null) p = loadOv.p;
        else p = (s !== null ? s : 0) * sim.pfBase;
        if (s === null) s = p / clamp(sim.pfBase, 0.5, 1);
      } else {
        s = sim.waves.sKva.arr[59];
        p = sim.waves.kw.arr[59];
      }
      s = Math.max(0, s);
      p = Math.max(0, p);
      if (Number.isFinite(ov.pf)) p = s * clamp(ov.pf, 0.5, 1);
      if (p > s && s > 0) p = s;
      const pf = s > 0.0001 ? clamp(p / s, 0.2, 1) : 0;
      sim.waves.sKva.arr[59] = s;
      sim.waves.kw.arr[59] = p;
      let vll = sim.waves.vll.arr[59];
      if (Number.isFinite(ov.voltageV)) vll = ov.voltageV;
      else if (Number.isFinite(ov.voltageKv)) vll = ov.voltageKv < 10 ? ov.voltageKv * 1000 : ov.voltageKv;
      vll = Math.max(100, vll);
      sim.waves.vll.arr[59] = vll;
      const vln = vll / Math.sqrt(3);
      const vpu = vll / 415;
      const r = clamp(s / kva, 0, 1.35);
      let oil;
      let hotSpot;
      if (fromTick) {
        oil = sim.waves.oilC.arr[59];
        hotSpot = sim.waves.hotSpotC.arr[59];
      } else {
        oil = T_AMB + 34 * Math.pow(r, 1.6);
        hotSpot = oil + 42 * Math.pow(r, 1.8);
      }
      if (Number.isFinite(ov.tempC)) oil = ov.tempC;
      if (Number.isFinite(ov.hotSpotC)) hotSpot = ov.hotSpotC;
      else if (Number.isFinite(ov.tempC)) hotSpot = ov.tempC;
      if (Number.isFinite(ov.windingTempC)) hotSpot = ov.windingTempC;
      sim.waves.oilC.arr[59] = oil;
      sim.waves.hotSpotC.arr[59] = hotSpot;
      const iRated = (kva * 1000) / (Math.sqrt(3) * 415);
      const iMean = s > 0 ? (s * 1000) / (Math.sqrt(3) * vll) : 0;
      const unb = sim.unbBase * (1 + 0.08 * Math.sin(t / 41 + ph2));
      const fI = [1 + unb * 0.62, 1 - unb * 0.22, 1 - unb * 0.4];
      const fV = [1 + unb * 0.35, 1 - unb * 0.12, 1 - unb * 0.23];
      const IR = iMean * fI[0];
      const IY = iMean * fI[1];
      const IB = iMean * fI[2];
      const nx = IR - 0.5 * (IY + IB);
      const ny = -0.8660254 * IY + 0.8660254 * IB;
      const IN = Math.hypot(nx, ny);
      let ntlRisk = clamp(sim.ntlBase + 1.4 * Math.sin(t / 33 + ph1) + (r - 0.6) * 12, 2, 98);
      if (Number.isFinite(ov.ntlRisk)) ntlRisk = clamp(ov.ntlRisk, 0, 100);
      let scale = sim.harmBase * (1 + 0.03 * Math.sin(t / 23 + ph2));
      if (Number.isFinite(ov.thdV)) scale = Math.max(0.05, ov.thdV) / sim.baseThd;
      const harmonics = [{ label: 'H1', value: 100 }];
      let sumSq = 0;
      Object.keys(sim.baseHarm).forEach((k, i) => {
        const val = sim.baseHarm[k] * scale * (1 + 0.025 * Math.sin(t / 11 + i * 1.8 + ph3));
        sumSq += val * val;
        harmonics.push({ label: k, value: val });
      });
      const thdI = Math.sqrt(sumSq);
      let thdV = thdI * 0.42;
      if (Number.isFinite(ov.thdI)) thdV = ov.thdI * 0.42;
      sim.metrics = {
        sKva: s,
        pKw: p,
        pf,
        qKvar: Math.sqrt(Math.max(0, s * s - p * p)),
        loadPct: r * 100,
        vll,
        vln,
        vpu,
        IR,
        IY,
        IB,
        IN,
        iRated,
        iMean,
        fV,
        unbPct: unb * 100,
        oilC: oil,
        hotSpotC: hotSpot,
        thermalHeadroom: 90 - hotSpot,
        ntlRisk,
        techLoss: sim.techLoss,
        ntlLoss: sim.ntlLoss,
        deliveredPct: 100 - sim.techLoss - sim.ntlLoss,
        harmonics,
        thdI,
        thdV,
        homesTotal: sim.homesTotal,
        meteredHomes: sim.meteredHomes,
        homesUnmetered: sim.homesUnmetered,
        breakerOpen: Boolean(ov.outage || ov.blackout || ov.breakerOpen),
        currentSlot: Math.floor(new Date().getHours() / 2)
      };
    };

    // M4 WLS scatter dataset (deterministic for this DT)
    (function buildScatter() {
      const n = clamp(homesList.length || 28, 16, 36);
      const sigmaPu = 0.0068 + rng() * 0.0012;
      let meteredSeen = 0;
      const points = [];
      for (let i = 0; i < n; i += 1) {
        const metered = homesList[i] !== undefined ? Boolean(homesList[i].metered) : rng() < 0.31;
        if (metered) meteredSeen += 1;
        let y = 0;
        // Draw from seeded gaussian via Box-Muller using rng
        const u1 = Math.max(1e-6, rng());
        const u2 = rng();
        const g = Math.sqrt(-2 * Math.log(u1)) * Math.cos(2 * Math.PI * u2);
        y = clamp(g * (metered ? 0.55 : 1.15), -2.85, 2.85);
        if (i === 7 && !metered) y = clamp(y + 1.4, -2.6, 2.9);
        points.push({ index: i + 1, y, metered, id: homesList[i] ? homesList[i].id : null });
      }
      if (meteredSeen === 0 && n > 3) points[2].metered = true;
      const rms = Math.sqrt(points.reduce((acc, p) => acc + p.y * p.y, 0) / n);
      const inBand = Math.round((points.filter((p) => Math.abs(p.y) <= 3).length / n) * 100);
      sim.scatter = {
        points,
        sigmaPu,
        stats: { rmse: (rms * sigmaPu).toFixed(4), inBandPct: inBand, meteredPct: Math.round((meteredSeen / n) * 100) }
      };
    })();

    sim.tick = function () {
      const t = (sim.elapsed += 1);
      stepWave(sim, 'sKva', t);
      stepWave(sim, 'kw', t);
      stepWave(sim, 'vll', t);
      const loadOv = readLoad(sim.overrides());
      let sEst = loadOv.forced ? loadOv.s : sim.waves.sKva.arr[59];
      if (sEst === null) sEst = (loadOv.p || 0) / clamp(sim.pfBase, 0.5, 1);
      const r = clamp(sEst / kva, 0.02, 1.3);
      advanceAtMean(sim, 'oilC', T_AMB + 34 * Math.pow(r, 1.6));
      advanceAtMean(sim, 'hotSpotC', T_AMB + 34 * Math.pow(r, 1.6) + 42 * Math.pow(r, 1.8));
      sim.refresh(true);
    };
    sim.getKpi = function () {
      const m = sim.metrics;
      const atc = m.techLoss + m.ntlLoss;
      return [
        {
          label: 'DT Loading',
          value: m.loadPct.toFixed(1),
          unit: '%',
          sub: `${m.sKva.toFixed(1)} / ${sim.kva} kVA · ${m.pKw.toFixed(1)} kW`,
          status: m.loadPct > 95 ? 'alarm' : m.loadPct > 80 ? 'elevated' : 'optimal',
          trend: trendOf(sim.waves.sKva.arr)
        },
        {
          label: 'Winding Temp',
          value: m.hotSpotC.toFixed(1),
          unit: '°C',
          sub: `M1 headroom ${Math.max(0, m.thermalHeadroom).toFixed(1)}°C · oil ${m.oilC.toFixed(1)}°C`,
          status: m.hotSpotC >= 90 ? 'alarm' : m.hotSpotC >= 80 ? 'elevated' : 'optimal',
          trend: trendOf(sim.waves.hotSpotC.arr)
        },
        {
          label: 'Secondary Voltage',
          value: m.vll.toFixed(1),
          unit: 'V',
          sub: `${m.vln.toFixed(1)} V L-N · ${m.vpu.toFixed(3)} p.u.`,
          status: m.vll >= 390 && m.vll <= 440 ? 'optimal' : m.vll >= 380 && m.vll <= 450 ? 'elevated' : 'alarm',
          trend: trendOf(sim.waves.vll.arr)
        },
        {
          label: 'M5 NTL Risk',
          value: m.ntlRisk.toFixed(0),
          unit: '/100',
          sub: `AT&C ${atc.toFixed(1)}% · auto_disconnect:false`,
          status: m.ntlRisk >= 65 ? 'alarm' : m.ntlRisk >= 35 ? 'elevated' : 'optimal',
          trend: 'flat'
        }
      ];
    };
    sim.refresh();
    return sim;
  }

  function createDerSim(info) {
    const sim = makeSimBase(info, 'der');
    const subject = sim.subject;
    const rng = sim.rng;
    const kindRaw = String(subject.derKind || subject.kind || 'solar').toLowerCase();
    const kind = kindRaw.includes('bess') ? 'bess' : kindRaw.includes('wind') ? 'wind' : 'solar';
    const isBess = kind === 'bess';
    const cap = parseCapacity(subject.capacity);
    const ratedMw = isBess ? cap.mw || 5 : cap.mw || cap.mva || 5;
    const ratedMwh = isBess ? cap.mwh || (cap.kwh ? cap.kwh / 1000 : 10) : 0;
    const pfBase = isBess ? 0.982 + rng() * 0.012 : 0.985 + rng() * 0.011;
    const effBase = 96.6 + rng() * 2.0;
    const vpuBase = 0.995 + rng() * 0.024;
    const ph1 = rng() * 6.283;
    const ph2 = rng() * 6.283;
    const ph3 = rng() * 6.283;
    const envPctBase = kind === 'solar' ? 64 + rng() * 22 : kind === 'wind' ? 40 + rng() * 28 : 0;
    const slotVar = isBess
      ? [-0.46, -0.48, -0.46, -0.4, -0.3, -0.18, -0.06, 0.14, 0.22, 0.3, 0.42, 0.5].map((v) =>
          clamp(v * (0.85 + rng() * 0.3) + (rng() - 0.5) * 0.03, -0.52, 0.54)
        )
      : [];
    const baseHarm = { H3: 0.55, H5: 1.05, H7: 0.82, H9: 0.24, H11: 0.42, H13: 0.28, H15: 0.2 };
    const baseThd = Math.sqrt(Object.keys(baseHarm).reduce((s, k) => s + baseHarm[k] * baseHarm[k], 0));
    const harmBase = 1.0 + rng() * 0.32;
    const parentNode = TOPO() && subject.parentId ? TOPO().getNode(subject.parentId) : null;
    const parentName = subject.parentName || (parentNode && parentNode.name) || 'Chennai Feeder';
    const vLevels = String(subject.voltage || '33 kV').match(/\d+(?:\.\d+)?/g);
    const pccKv = vLevels ? Number(vLevels[0]) : 33;
    const slotNow = Math.floor(new Date().getHours() / 2);
    const dispatchBase = isBess ? ratedMw * slotVar[slotNow] : ratedMw * (envPctBase / 100);
    const socBase = isBess ? 44 + rng() * 30 : 0;
    const savingLakh = 12 + Math.floor(rng() * 36);
    Object.assign(sim, {
      kind,
      isBess,
      ratedMw,
      ratedMwh,
      pfBase,
      effBase,
      vpuBase,
      envPctBase,
      slotVar,
      baseHarm,
      baseThd,
      harmBase,
      parentName,
      pccKv,
      dispatchBase,
      savingLakh,
      envPhase: rng() * 6.283
    });
    if (isBess) {
      const socRate = -(dispatchBase * 100) / (3600 * ratedMwh);
      sim.soc = socBase;
      const socArr = [];
      let dev = 0;
      const damp = 0.9;
      const scale = Math.sqrt(1 - damp * damp);
      for (let i = 0; i < 60; i += 1) {
        const t = i - 59;
        dev = dev * damp + sim.gauss() * 0.07 * scale;
        socArr.push(clamp(socBase + socRate * t + dev, 6, 96));
      }
      sim.waves.socPct = { arr: socArr, sigma: 0.07, damp, dev, meanFn: (t) => clamp(socBase + socRate * t, 6, 96) };
      sim.soc = socArr[59];
      seedWave(
        sim,
        'powerMw',
        (t) => dispatchBase + 0.06 * ratedMw * Math.sin(t / 13 + ph1),
        ratedMw * 0.012,
        0.86
      );
      sim.dispatchBase = dispatchBase;
    } else {
      seedWave(
        sim,
        'powerMw',
        (t) => {
          const wave = Math.sin(t / 11 + ph1);
          const dip = kind === 'solar' ? Math.max(0, Math.sin(t / 8.5 + ph1)) ** 4 * 0.1 : 0.04 * wave;
          return Math.max(0.18 * ratedMw, dispatchBase * (1 + 0.04 * wave + 0.015 * Math.sin(t / 3.7 + ph2) - dip));
        },
        Math.max(0.01, dispatchBase * 0.014),
        0.82
      );
      seedWave(
        sim,
        'forecastMw',
        (t) => dispatchBase * (1 + 0.012 * Math.sin(t / 19 + ph2) + 0.006 * Math.sin(t / 7.1 + ph3)),
        Math.max(0.008, dispatchBase * 0.003),
        0.92
      );
    }
    const diurnal12 =
      kind === 'solar'
        ? [0, 0, 0, 0.02, 0.16, 0.44, 0.68, 0.72, 0.52, 0.24, 0.04, 0]
        : kind === 'wind'
          ? [0.52, 0.48, 0.46, 0.44, 0.46, 0.5, 0.54, 0.58, 0.6, 0.64, 0.66, 0.6]
          : [];
    sim.diurnal12 = diurnal12;
    sim.allocation = (function () {
      const p1 = isBess ? 44 + rng() * 5 : 36 + rng() * 6;
      const p2 = isBess ? 26 + rng() * 5 : 40 + rng() * 6;
      return [
        { label: 'Peak Shaving', value: p1 },
        { label: 'Local Feeder Support', value: p2 },
        { label: 'Reserve Headroom', value: Math.max(8, 100 - p1 - p2) },
        { label: 'Curtailed', value: 0 }
      ];
    })();

    function effectivePower(ov, raw) {
      if (ov.outage || ov.blackout || ov.breakerOpen) return 0;
      let p = raw;
      if (Number.isFinite(ov.powerMw)) p = ov.powerMw;
      else if (Number.isFinite(ov.mw)) p = ov.mw;
      else if (Number.isFinite(ov.loadPct)) {
        const sign = sim.isBess ? (raw >= 0 ? 1 : -1) : 1;
        p = sim.ratedMw * (ov.loadPct / 100) * sign;
      }
      if (!sim.isBess) p = Math.max(0, p);
      return p;
    }

    sim.refresh = function (fromTick) {
      const ov = sim.overrides();
      const t = sim.elapsed;
      let raw = sim.waves.powerMw.arr[59];
      const p = effectivePower(ov, raw);
      sim.waves.powerMw.arr[59] = p;
      const absP = Math.abs(p);
      const dispatchPct = clamp((absP / sim.ratedMw) * 100, 0, 125);
      let soc = sim.soc || 0;
      if (sim.isBess) {
        if (Number.isFinite(ov.socPct)) {
          soc = clamp(ov.socPct, 0, 100);
          sim.waves.socPct.arr[59] = soc;
        }
        sim.soc = clamp(soc, 0, 100);
        soc = sim.soc;
      }
      let envPct = sim.envPctBase * (1 + 0.015 * Math.sin(t / 29 + ph2));
      if (!sim.isBess) envPct = clamp(envPct, 2, 100);
      const pf = Number.isFinite(ov.pf) ? clamp(ov.pf, 0.8, 1) : sim.pfBase;
      const qMvar = -Math.tan(Math.acos(pf)) * absP * 0.65;
      const efficiency = clamp(
        sim.effBase - 0.9 * Math.pow(Math.max(0, 1 - Math.min(1, absP / sim.ratedMw)), 1.7) + 0.12 * Math.sin(t / 17 + ph1),
        88,
        99.4
      );
      let vpu = clamp(sim.vpuBase + 0.003 * Math.sin(t / 33 + ph1), 0.92, 1.06);
      if (Number.isFinite(ov.voltagePu)) vpu = ov.voltagePu;
      const S = Math.hypot(p, qMvar);
      let scale = sim.harmBase * (1 + 0.025 * Math.sin(t / 21 + ph2));
      if (Number.isFinite(ov.thdV)) scale = Math.max(0.05, ov.thdV) / sim.baseThd;
      const harmonics = [{ label: 'H1', value: 100 }];
      let sumSq = 0;
      Object.keys(sim.baseHarm).forEach((k, i) => {
        const val = sim.baseHarm[k] * scale * (1 + 0.025 * Math.sin(t / 12 + i * 1.7 + ph3));
        sumSq += val * val;
        harmonics.push({ label: k, value: val });
      });
      const thdI = Math.sqrt(sumSq);
      let thdV = thdI * 0.62;
      if (Number.isFinite(ov.thdI)) thdV = ov.thdI * 0.62;
      sim.metrics = {
        kind: sim.kind,
        powerMw: p,
        absPowerMw: absP,
        dispatchPct,
        socPct: soc,
        envPct,
        efficiency,
        pf,
        qMvar,
        S,
        vpu,
        pccKv: vpu * sim.pccKv,
        harmonics,
        thdI,
        thdV,
        breakerOpen: Boolean(ov.outage || ov.blackout || ov.breakerOpen),
        currentSlot: Math.floor(new Date().getHours() / 2)
      };
    };
    sim.tick = function () {
      const t = (sim.elapsed += 1);
      stepWave(sim, 'powerMw', t);
      if (!sim.isBess) stepWave(sim, 'forecastMw', t);
      if (sim.isBess) {
        const ov = sim.overrides();
        const pEff = effectivePower(ov, sim.waves.powerMw.arr[59]);
        if (Number.isFinite(ov.socPct)) {
          sim.soc = clamp(ov.socPct, 0, 100);
        } else {
          sim.soc = clamp(sim.soc - (pEff * 100) / (3600 * sim.ratedMwh), 6, 96);
        }
        const sw = sim.waves.socPct;
        const scale = Math.sqrt(1 - sw.damp * sw.damp);
        sw.dev = sw.dev * sw.damp + sim.gauss() * 0.03 * scale;
        sw.arr.push(clamp(sim.soc + sw.dev * 0.5, 4, 98));
        sw.arr.shift();
        sw.arr[59] = sim.soc;
      }
      sim.refresh(true);
    };
    sim.getKpi = function () {
      const m = sim.metrics;
      const B = sim.isBess;
      return [
        {
          label: B ? 'Power Flow' : 'Live Generation',
          value: (B ? (m.powerMw >= 0 ? '+' : '') + m.powerMw.toFixed(2) : m.absPowerMw.toFixed(2)),
          unit: 'MW',
          sub: `${m.dispatchPct.toFixed(1)}% of ${sim.ratedMw} MW · ${B ? (m.powerMw >= 0 ? 'discharging' : 'charging') : 'M3 dispatched'}`,
          status: m.dispatchPct > 98 ? 'elevated' : 'optimal',
          trend: trendOf(sim.waves.powerMw.arr)
        },
        B
          ? {
              label: 'BESS SoC',
              value: m.socPct.toFixed(1),
              unit: '%',
              sub: `${sim.ratedMwh} MWh · 20% reserve floor`,
              status: m.socPct < 20 || m.socPct > 95 ? 'alarm' : m.socPct > 90 ? 'elevated' : 'optimal',
              trend: trendOf(sim.waves.socPct.arr)
            }
          : {
              label: sim.kind === 'solar' ? 'Irradiance Factor' : 'Wind Capacity Factor',
              value: m.envPct.toFixed(0),
              unit: '%',
              sub: sim.kind === 'solar' ? 'GHI · Chennai solar window' : 'Hub-height 65 m winds',
              status: m.envPct >= 30 ? 'optimal' : 'elevated',
              trend: trendOf(sim.waves.powerMw.arr)
            },
        {
          label: 'Inverter Efficiency',
          value: m.efficiency.toFixed(1),
          unit: '%',
          sub: `IEEE 1547 · THD-I ${m.thdI.toFixed(2)}%`,
          status: m.efficiency >= 94 ? 'optimal' : m.efficiency >= 90 ? 'elevated' : 'alarm',
          trend: 'flat'
        },
        {
          label: 'Power Factor',
          value: m.pf.toFixed(3),
          unit: '',
          sub: `Q ${m.qMvar >= 0 ? '+' : ''}${m.qMvar.toFixed(2)} MVAr · M3 MILP`,
          status: m.pf >= 0.97 ? 'optimal' : m.pf >= 0.92 ? 'elevated' : 'alarm',
          trend: 'flat'
        }
      ];
    };
    sim.refresh();
    return sim;
  }

  const PROFILE_24 = {
    residential: [0.3, 0.24, 0.22, 0.24, 0.3, 0.45, 0.72, 0.86, 0.7, 0.55, 0.5, 0.56, 0.62, 0.58, 0.55, 0.6, 0.72, 0.92, 1.0, 0.96, 0.9, 0.8, 0.58, 0.4],
    commercial: [0.18, 0.16, 0.16, 0.18, 0.22, 0.32, 0.48, 0.68, 0.86, 0.94, 0.98, 1.0, 0.97, 0.95, 0.96, 0.92, 0.8, 0.54, 0.34, 0.26, 0.22, 0.2, 0.18, 0.16],
    baseload: [0.78, 0.76, 0.75, 0.76, 0.8, 0.85, 0.9, 0.94, 0.96, 0.98, 1.0, 0.99, 0.98, 0.97, 0.96, 0.97, 0.95, 0.92, 0.9, 0.88, 0.86, 0.84, 0.82, 0.8]
  };

  function createBuildingSim(info) {
    const sim = makeSimBase(info, 'building');
    const subject = sim.subject;
    const rng = sim.rng;
    const estimatedKw = Math.max(0.6, Number(subject.loadKw) || Number(subject.estimatedKw) || Number(subject.areaM2 || 90) * 0.018);
    const cls = String(subject.classification || subject.buildingType || '');
    let profileType = 'residential';
    if (/commercial|office/i.test(cls)) profileType = 'commercial';
    else if (/hospital|industrial/i.test(cls)) profileType = 'baseload';
    const profileLabel = profileType === 'commercial' ? 'Commercial / Office' : profileType === 'baseload' ? '24/7 Baseload' : 'Residential';
    const sanctionedKw = standardKw(Math.max(estimatedKw * 1.32, 1.5) * (0.94 + rng() * 0.14));
    const baseLoadKw = clamp(estimatedKw * (0.52 + rng() * 0.32), 0.25, sanctionedKw * 0.86);
    const pfBase = (profileType === 'commercial' ? 0.935 : 0.905) + rng() * 0.045;
    const vlnBase = 230 * (0.985 + rng() * 0.036);
    const ph1 = rng() * 6.283;
    const ph2 = rng() * 6.283;
    const ph3 = rng() * 6.283;
    const ph4 = rng() * 6.283;
    const singlePhase = profileType === 'residential' && estimatedKw < 10;
    const phase = ['R', 'Y', 'B'][hashString(subject.id) % 3];
    const metered = Boolean(subject.metered);
    const rmse = 0.0048 + rng() * 0.0024;
    const baseHarm = {
      H3: 2.9 + rng() * 1.2,
      H5: 1.8 + rng() * 1.0,
      H7: 1.1 + rng() * 0.7,
      H9: 0.45 + rng() * 0.4,
      H11: 0.3 + rng() * 0.3,
      H13: 0.2 + rng() * 0.2,
      H15: 0.15 + rng() * 0.15
    };
    const baseThd = Math.sqrt(Object.keys(baseHarm).reduce((s, k) => s + baseHarm[k] * baseHarm[k], 0));
    const profile24 = PROFILE_24[profileType];
    const profileMean = avg(profile24) || 1;
    const profileNorm24 = profile24.map((v) => v / profileMean);
    const profileNorm12 = [];
    const slotNoise = [];
    for (let i = 0; i < 12; i += 1) {
      profileNorm12.push((profileNorm24[i * 2] + profileNorm24[i * 2 + 1]) / 2);
      slotNoise.push(0.93 + rng() * 0.1);
    }
    const heatVar = [];
    for (let i = 0; i < 24; i += 1) heatVar.push((rng() - 0.5) * 10);
    const dropLen = buildingDropLength(subject);
    const dtName = subject.streetDtName || subject.dtName || subject.streetDtId || subject.dtId || 'Local Street DT';
    const dtId = subject.streetDtId || subject.dtId || 'DT';
    const dtKva = Number(subject.streetDtKva || subject.kva) || 250;
    const dtLoadPct = Number.isFinite(Number(subject.streetDtLoadPct)) && Number(subject.streetDtLoadPct) > 0
      ? Number(subject.streetDtLoadPct)
      : Number.isFinite(Number(subject.loadPct)) && Number(subject.loadPct) > 0
        ? Number(subject.loadPct)
        : null;
    const endUseBase =
      profileType === 'commercial'
        ? [
            { label: 'HVAC / Chillers', value: 52 },
            { label: 'IT / Servers', value: 22 },
            { label: 'Lighting', value: 18 },
            { label: 'Lifts / Aux', value: 8 }
          ]
        : profileType === 'baseload'
          ? [
              { label: 'Medical / Process', value: 34 },
              { label: 'HVAC / Chillers', value: 38 },
              { label: 'Lighting', value: 16 },
              { label: 'Pumps / Aux', value: 12 }
            ]
          : [
              { label: 'HVAC / Air-Con', value: 46 },
              { label: 'Appliances', value: 24 },
              { label: 'Lighting', value: 14 },
              { label: 'Water / Pump', value: 16 }
            ];
    const euJit = endUseBase.map((it) => Math.max(4, it.value + (rng() - 0.5) * 7));
    const euSum = euJit.reduce((a, b) => a + b, 0) || 1;
    const endUse = endUseBase.map((it, i) => ({ label: it.label, value: (euJit[i] / euSum) * 100 }));
    Object.assign(sim, {
      estimatedKw,
      sanctionedKw,
      baseLoadKw,
      pfBase,
      vlnBase,
      singlePhase,
      phase,
      metered,
      meterLabel: metered ? 'Ecrio iota-e' : 'M4 WLS',
      rmse,
      profileType,
      profileLabel,
      profile24,
      profileNorm24,
      profileNorm12,
      slotNoise,
      heatVar,
      dropLen,
      dtName,
      dtId,
      dtKva,
      dtLoadPct,
      endUse,
      baseHarm,
      baseThd,
      harmBase: 0.95 + rng() * 0.28
    });
    seedWave(
      sim,
      'kw',
      (t) =>
        clamp(
          baseLoadKw *
            (1 + 0.06 * Math.sin(t / 17 + ph1) + 0.035 * Math.sin(t / 5.3 + ph2) + 0.02 * Math.sin(t / 2.7 + ph3)),
          0.05,
          sanctionedKw * 1.05
        ),
      Math.max(0.015, baseLoadKw * 0.012),
      0.78
    );
    seedWave(
      sim,
      'voltLn',
      (t) =>
        vlnBase +
        0.35 * Math.sin(t / 29 + ph4) -
        0.4 * (0.06 * Math.sin(t / 17 + ph1) + 0.035 * Math.sin(t / 5.3 + ph2)),
      metered ? 0.12 : 0.28,
      0.86
    );
    sim.refresh = function () {
      const ov = sim.overrides();
      const t = sim.elapsed;
      let liveKw = sim.waves.kw.arr[59];
      const v1 = firstFinite(ov.loadKw, ov.kw, ov.powerKw);
      const v2 = firstFinite(ov.loadPct);
      if (ov.outage || ov.blackout || ov.breakerOpen || ov.zeroKw) liveKw = 0;
      else if (v1 !== null) liveKw = Math.max(0, v1);
      else if (v2 !== null) liveKw = Math.max(0, (sim.sanctionedKw * v2) / 100);
      if (Number.isFinite(ov.loadScale) && !ov.outage) liveKw *= ov.loadScale;
      liveKw = Math.max(0, liveKw);
      sim.waves.kw.arr[59] = liveKw;
      let vln = sim.waves.voltLn.arr[59];
      if (Number.isFinite(ov.voltageV)) vln = ov.voltageV > 300 ? ov.voltageV / Math.sqrt(3) : ov.voltageV;
      else if (Number.isFinite(ov.voltagePu)) vln = 230 * ov.voltagePu;
      else if (Number.isFinite(ov.voltageKv)) vln = ov.voltageKv < 2 ? ov.voltageKv * 1000 : (ov.voltageKv * 1000) / Math.sqrt(3);
      vln = Math.max(50, vln);
      sim.waves.voltLn.arr[59] = vln;
      const pct = (liveKw / sim.sanctionedKw) * 100;
      const vll = vln * Math.sqrt(3);
      const vpu = vln / 230;
      let pf = sim.pfBase + 0.008 * Math.sin(t / 21 + ph3) - 0.006 * Math.max(0, pct / 100 - 0.6);
      pf = clamp(pf, 0.82, 0.995);
      if (Number.isFinite(ov.pf)) pf = clamp(ov.pf, 0.4, 1);
      const phi = (Math.acos(pf) * 180) / Math.PI;
      const currentA = sim.singlePhase
        ? (liveKw * 1000) / (vln * pf)
        : (liveKw * 1000) / (Math.sqrt(3) * vll * pf);
      let scale = sim.harmBase * (1 + 0.04 * Math.sin(t / 23 + ph2));
      if (Number.isFinite(ov.thdI)) scale = Math.max(0.05, ov.thdI) / sim.baseThd;
      else if (Number.isFinite(ov.thdV)) scale = Math.max(0.05, ov.thdV) / sim.baseThd;
      const harmonics = [{ label: 'H1', value: 100 }];
      let sumSq = 0;
      Object.keys(sim.baseHarm).forEach((k, i) => {
        const val = sim.baseHarm[k] * scale * (1 + 0.03 * Math.sin(t / 12 + i * 1.8 + ph3));
        sumSq += val * val;
        harmonics.push({ label: k, value: val });
      });
      const thdI = Math.sqrt(sumSq);
      let thdV = thdI * 0.26;
      if (Number.isFinite(ov.thdV) && Number.isFinite(ov.thdI)) thdV = ov.thdV * 0.26;
      sim.metrics = {
        liveKw,
        pct,
        vln,
        vll,
        vpu,
        pf,
        phi,
        currentA,
        harmonics,
        thdI,
        thdV,
        metered: sim.metered,
        breakerOpen: Boolean(ov.outage || ov.blackout || ov.breakerOpen),
        currentSlot: Math.floor(new Date().getHours() / 2),
        currentHour: new Date().getHours()
      };
    };
    sim.tick = function () {
      const t = (sim.elapsed += 1);
      stepWave(sim, 'kw', t);
      stepWave(sim, 'voltLn', t);
      sim.refresh();
    };
    sim.getKpi = function () {
      const m = sim.metrics;
      const profile24Heat = sim.profileNorm24;
      const currentHour = new Date().getHours();
      const heatVal = clamp(profile24Heat[currentHour] * (0.42 + (m.pct / 100) * 0.55) * 78 + 8 + sim.heatVar[currentHour], 6, 98);
      sim.metrics.heatNow = heatVal;
      return [
        {
          label: 'Building Demand',
          value: m.liveKw >= 100 ? fmt(m.liveKw, 0) : m.liveKw.toFixed(2),
          unit: 'kW',
          sub: `${m.pct.toFixed(1)}% of ${sim.sanctionedKw} kW sanctioned`,
          status: m.pct > 95 ? 'alarm' : m.pct > 80 ? 'elevated' : 'optimal',
          trend: trendOf(sim.waves.kw.arr)
        },
        {
          label: 'Service Voltage',
          value: m.vln.toFixed(1),
          unit: 'V',
          sub: `${m.vpu.toFixed(3)} p.u. · 230 V L-N`,
          status: m.vln >= 216 && m.vln <= 244 ? 'optimal' : m.vln >= 210 && m.vln <= 250 ? 'elevated' : 'alarm',
          trend: trendOf(sim.waves.voltLn.arr)
        },
        {
          label: 'Power Factor',
          value: m.pf.toFixed(3),
          unit: '',
          sub: `φ ${m.phi.toFixed(1)}° lag · ${sim.singlePhase ? '1ø 230 V' : '3ø 415 V'}`,
          status: m.pf >= 0.9 ? 'optimal' : m.pf >= 0.85 ? 'elevated' : 'alarm',
          trend: 'flat'
        },
        {
          label: 'Telemetry Confidence',
          value: sim.metered ? '±0.2' : '±1.5',
          unit: '%',
          sub: sim.metered ? 'Ecrio iota-e direct meter' : `M4 WLS · RMSE ${sim.rmse.toFixed(4)} p.u.`,
          status: sim.metered ? 'optimal' : 'elevated',
          trend: 'flat'
        }
      ];
    };
    sim.refresh();
    return sim;
  }

  function captureNaturalWaveLast(sim) {
    const out = {};
    if (!sim || !sim.waves) return out;
    Object.keys(sim.waves).forEach((key) => {
      const w = sim.waves[key];
      if (w && Array.isArray(w.arr) && w.arr.length) out[key] = w.arr[w.arr.length - 1];
    });
    return out;
  }

  function restoreWaveLast(sim, saved) {
    if (!sim || !sim.waves) return;
    Object.keys(saved || {}).forEach((key) => {
      const w = sim.waves[key];
      if (w && Array.isArray(w.arr) && w.arr.length) w.arr[w.arr.length - 1] = saved[key];
    });
  }

  function phaseCurrentFactors(ov, currentScale, imbPct) {
    const pcs = ov && ov.phaseCurrentScale && typeof ov.phaseCurrentScale === 'object'
      ? ov.phaseCurrentScale
      : null;
    const imb = Math.max(0, Number.isFinite(imbPct) ? imbPct : 2) / 100;
    const base = {
      r: 1 + imb * 0.62,
      y: Math.max(0.08, 1 - imb * 0.22),
      b: Math.max(0.08, 1 - imb * 0.4)
    };
    if (pcs) {
      if (Number.isFinite(pcs.r)) base.r = pcs.r;
      if (Number.isFinite(pcs.y)) base.y = pcs.y;
      if (Number.isFinite(pcs.b)) base.b = pcs.b;
    }
    const scale = Number.isFinite(currentScale) ? Math.max(0, currentScale) : 1;
    const residual =
      Math.abs(base.r - 0.5 * (base.y + base.b)) + Math.abs(base.b - base.y) * 0.866;
    const nFactor = pcs && Number.isFinite(pcs.n) ? pcs.n : residual;
    return {
      r: base.r * scale,
      y: base.y * scale,
      b: base.b * scale,
      n: nFactor * scale
    };
  }

  function applyFaultRuntime(sim, ov) {
    const fa = { ...(ov.fault || {}) };
    const m = sim.metrics || (sim.metrics = {});
    const suite = sim.suite;
    const phase = String(fa.phase || 'fault');
    const tripped = Boolean(
      ov.outage || ov.blackout || ov.breakerOpen || fa.tripped === true || fa.phase === 'trip'
    );
    const powerScale = Number.isFinite(ov.powerScale) ? Math.max(0, ov.powerScale) : 1;
    const reversePower = Boolean(ov.reversePower);
    const currentScale = Number.isFinite(ov.currentScale) ? Math.max(0, ov.currentScale) : 1;
    const reqVpu = Number.isFinite(ov.voltagePu)
      ? ov.voltagePu
      : Number.isFinite(ov.vR) && Number.isFinite(ov.vY) && Number.isFinite(ov.vB)
        ? (ov.vR + ov.vY + ov.vB) / 3
        : null;
    const thdIReq = Number.isFinite(ov.thdI) ? ov.thdI : null;
    const thdVReq = Number.isFinite(ov.thdV) ? ov.thdV : null;
    const freqReq = Number.isFinite(ov.frequencyHz)
      ? ov.frequencyHz
      : Number.isFinite(ov.freq)
        ? ov.freq
        : null;
    const imbReq = Number.isFinite(ov.imbalancePct)
      ? ov.imbalancePct
      : Number.isFinite(ov.unbalancePct)
        ? ov.unbalancePct
        : Number.isFinite(ov.unbPct)
          ? ov.unbPct
          : null;
    const hotReq = Number.isFinite(ov.hotSpotC)
      ? ov.hotSpotC
      : Number.isFinite(ov.windingTempC)
        ? ov.windingTempC
        : Number.isFinite(ov.tempC)
          ? ov.tempC
          : null;
    const oilReq = Number.isFinite(ov.oilC)
      ? ov.oilC
      : Number.isFinite(ov.tempC)
        ? ov.tempC
        : null;
    const baseFreq = Number.isFinite(m.frequencyHz)
      ? m.frequencyHz
      : Number.isFinite(m.freq)
        ? m.freq
        : 49.98;
    const freqVal = freqReq !== null ? freqReq : baseFreq;

    if (suite === 'plant') {
      const rated = sim.ratedMW || 1000;
      const baseMw = Number.isFinite(m.mw) && m.mw > 0 ? m.mw : rated * (sim.pctBase || 0.7);
      const signedScale = reversePower ? -powerScale : powerScale;
      let mw = tripped ? 0 : baseMw * signedScale;
      let mvar = tripped ? 0 : Number.isFinite(m.mvar) ? Math.abs(m.mvar) : baseMw * 0.36;
      if (!tripped && Number.isFinite(ov.pf)) {
        mvar = Math.abs(mw) * Math.tan(Math.acos(clamp(ov.pf, 0.5, 1)));
      }
      if (!tripped && Number.isFinite(ov.mvarScale)) mvar *= ov.mvarScale;
      let rvR = tripped ? 0 : Number.isFinite(ov.vR) ? ov.vR : reqVpu !== null ? reqVpu : m.vpu || 1;
      let rvY = tripped ? 0 : Number.isFinite(ov.vY) ? ov.vY : reqVpu !== null ? reqVpu : m.vpu || 1;
      let rvB = tripped ? 0 : Number.isFinite(ov.vB) ? ov.vB : reqVpu !== null ? reqVpu : m.vpu || 1;
      const vavg = (rvR + rvY + rvB) / 3;
      const S = tripped ? 0 : Math.hypot(mw, mvar);
      const pf = S > 1e-6 ? clamp(Math.abs(mw) / S, 0, 1) : 0;
      const hot = hotReq !== null ? hotReq : Number.isFinite(m.hotSpotC) ? m.hotSpotC : T_AMB + 42;
      const oil = oilReq !== null ? oilReq : Number.isFinite(m.oilC) ? m.oilC : Math.max(T_AMB, hot - 34);
      const factors = phaseCurrentFactors(ov, tripped ? 0 : currentScale, imbReq);
      const baseI = tripped || S <= 0 ? 0 : (S * 1000) / (Math.sqrt(3) * 400);
      m.mw = mw;
      m.pMw = mw;
      m.mvar = mvar;
      m.S = S;
      m.pf = pf;
      m.pct = rated > 0 ? (mw / rated) * 100 : 0;
      m.vpu = vavg;
      m.vR = rvR;
      m.vY = rvY;
      m.vB = rvB;
      m.busKv = 400 * vavg;
      m.hotSpotC = hot;
      m.oilC = oil;
      m.freq = freqVal;
      m.frequencyHz = freqVal;
      m.thdI = tripped ? 0 : thdIReq !== null ? thdIReq : Number.isFinite(m.thdI) ? m.thdI : 1.2;
      m.thdV = tripped ? 0 : thdVReq !== null ? thdVReq : Number.isFinite(m.thdV) ? m.thdV : 1.4;
      m.imbalancePct = tripped ? 0 : imbReq !== null ? imbReq : Number.isFinite(m.imbalancePct) ? m.imbalancePct : 0.25;
      m.iMean = tripped ? 0 : baseI;
      m.IR = tripped ? 0 : baseI * factors.r;
      m.IY = tripped ? 0 : baseI * factors.y;
      m.IB = tripped ? 0 : baseI * factors.b;
      m.IN = tripped ? 0 : baseI * factors.n;
      if (!tripped && Number.isFinite(ov.arcCurrentA) && ov.arcCurrentA > 0) {
        const a = ov.arcCurrentA;
        m.IR = a;
        m.IY = a * 0.05;
        m.IB = a * 0.04;
        m.IN = a * 0.94;
        m.iMean = a;
        m.arcCurrentA = a;
      }
      m.currentScale = tripped ? 0 : currentScale;
      m.breakerOpen = tripped;
      m.outage = tripped;
    } else if (suite === 'substation') {
      const rated = sim.ratedMva || 16;
      const baseS = Number.isFinite(m.sMva) && m.sMva > 0 ? m.sMva : rated * (sim.pctBase || 0.6);
      const s = tripped ? 0 : baseS * powerScale;
      const pf = tripped || s <= 0 ? 0 : clamp(firstFinite(ov.pf, sim.pfBase, m.pf, 0.955), 0.2, 1);
      const p = s * pf * (reversePower ? -1 : 1);
      const q = Math.sqrt(Math.max(0, s * s - p * p));
      const emptyV = tripped ? 0 : firstFinite(reqVpu, m.vpu, 1);
      const rvR = tripped ? 0 : firstFinite(ov.vR, emptyV + 0.0012);
      const rvY = tripped ? 0 : firstFinite(ov.vY, emptyV - 0.0007);
      const rvB = tripped ? 0 : firstFinite(ov.vB, emptyV - 0.0005);
      const vavg = (rvR + rvY + rvB) / 3;
      const hvKv = sim.hvKv || 110;
      const lvKv = sim.lvKv || 33;
      const hot = hotReq !== null ? hotReq : firstFinite(m.hotSpotC, T_AMB + 42);
      const oil = oilReq !== null ? oilReq : firstFinite(m.oilC, Math.max(T_AMB, hot - 30));
      const iRated = (rated * 1000) / (Math.sqrt(3) * lvKv);
      const iMean = tripped || s <= 0 ? 0 : (s * 1000) / (Math.sqrt(3) * lvKv);
      const factors = phaseCurrentFactors(ov, tripped ? 0 : currentScale, imbReq);
      m.sMva = s;
      m.pMw = p;
      m.qMvar = q;
      m.pf = pf;
      m.loadPct = tripped ? 0 : (s / rated) * 100;
      m.vpu = vavg;
      m.vR = rvR;
      m.vY = rvY;
      m.vB = rvB;
      m.voltageKv = vavg * hvKv;
      m.hotSpotC = hot;
      m.oilC = oil;
      m.m1Risk = clamp(((hot - 55) / 40) * 100, 0, 100);
      m.iRated = iRated;
      m.iMean = tripped ? 0 : iMean;
      m.IR = tripped ? 0 : iMean * factors.r;
      m.IY = tripped ? 0 : iMean * factors.y;
      m.IB = tripped ? 0 : iMean * factors.b;
      m.IN = tripped ? 0 : iMean * factors.n;
      if (!tripped && Number.isFinite(ov.arcCurrentA) && ov.arcCurrentA > 0) {
        const a = ov.arcCurrentA;
        m.IR = a;
        m.IY = a * 0.05;
        m.IB = a * 0.04;
        m.IN = a * 0.94;
        m.iMean = a;
        m.arcCurrentA = a;
      }
      m.tap = tripped ? firstFinite(m.tap, 0) : clamp(Math.round((1 - vavg) * 24), -6, 6);
      m.tapText = `${m.tap >= 0 ? '+' : ''}${m.tap}`;
      m.imbalancePct = tripped ? 0 : imbReq !== null ? imbReq : firstFinite(m.imbPct, 2);
      m.imbPct = m.imbalancePct;
      m.thdI = tripped ? 0 : thdIReq !== null ? thdIReq : firstFinite(m.thdI, 1.1);
      m.thdV = tripped ? 0 : thdVReq !== null ? thdVReq : firstFinite(m.thdV, 0.9);
      m.frequencyHz = freqVal;
      m.freq = freqVal;
      m.currentScale = tripped ? 0 : currentScale;
      m.breakerOpen = tripped;
      m.outage = tripped;
    } else if (suite === 'dt') {
      const kva = Number(sim.kva) || 250;
      const baseS = Number.isFinite(m.sKva) && m.sKva > 0 ? m.sKva : kva * 0.65;
      const s = tripped ? 0 : baseS * powerScale;
      const pf = tripped || s <= 0 ? 0 : clamp(firstFinite(ov.pf, sim.pfBase, m.pf, 0.93), 0.2, 1);
      const p = s * pf * (reversePower ? -1 : 1);
      const q = Math.sqrt(Math.max(0, s * s - p * p));
      const vAvg = tripped ? 0 : firstFinite(reqVpu, m.vpu, 1);
      const rvR = tripped ? 0 : firstFinite(ov.vR, vAvg);
      const rvY = tripped ? 0 : firstFinite(ov.vY, vAvg);
      const rvB = tripped ? 0 : firstFinite(ov.vB, vAvg);
      const vavg = (rvR + rvY + rvB) / 3;
      const vll = 415 * vavg;
      const vln = 230 * vavg;
      const safeAvg = vavg > 1e-6 ? vavg : 1;
      const fV = [
        clamp(rvR / safeAvg || 1, 0.05, 3),
        clamp(rvY / safeAvg || 1, 0.05, 3),
        clamp(rvB / safeAvg || 1, 0.05, 3)
      ];
      const iRated = (kva * 1000) / (Math.sqrt(3) * 415);
      const iMean = tripped || s <= 0 || vll <= 0 ? 0 : (s * 1000) / (Math.sqrt(3) * vll);
      const factors = phaseCurrentFactors(ov, tripped ? 0 : currentScale, imbReq);
      const hot = hotReq !== null ? hotReq : firstFinite(m.hotSpotC, T_AMB + 42);
      const oil = oilReq !== null ? oilReq : firstFinite(m.oilC, Math.max(T_AMB, hot - 30));
      m.sKva = s;
      m.pKw = p;
      m.qKvar = q;
      m.pf = pf;
      m.loadPct = tripped ? 0 : (s / kva) * 100;
      m.vpu = vavg;
      m.vll = vll;
      m.vln = vln;
      m.vR = rvR;
      m.vY = rvY;
      m.vB = rvB;
      m.vRln = 230 * rvR;
      m.vYln = 230 * rvY;
      m.vBln = 230 * rvB;
      m.fV = fV;
      m.iRated = iRated;
      m.iMean = tripped ? 0 : iMean;
      m.IR = tripped ? 0 : iMean * factors.r;
      m.IY = tripped ? 0 : iMean * factors.y;
      m.IB = tripped ? 0 : iMean * factors.b;
      m.IN = tripped ? 0 : iMean * factors.n;
      if (!tripped && Number.isFinite(ov.arcCurrentA) && ov.arcCurrentA > 0) {
        const a = ov.arcCurrentA;
        m.IR = a;
        m.IY = a * 0.05;
        m.IB = a * 0.04;
        m.IN = a * 0.94;
        m.iMean = a;
        m.arcCurrentA = a;
      }
      m.unbPct = tripped ? 0 : imbReq !== null ? imbReq : firstFinite(m.unbPct, 3);
      m.imbalancePct = m.unbPct;
      m.oilC = oil;
      m.hotSpotC = hot;
      m.m1Risk = clamp(((hot - 55) / 40) * 100, 0, 100);
      m.thermalHeadroom = 90 - hot;
      m.ntlRisk = clamp(firstFinite(ov.ntlRisk, ov.ntlPct, m.ntlRisk, 24), 0, 100);
      m.ntlPct = clamp(firstFinite(ov.ntlPct, ov.ntlRisk, m.ntlPct, m.ntlRisk), 0, 100);
      m.ntlLoss = firstFinite(ov.ntlLoss, m.ntlLoss, 4.4);
      m.techLoss = firstFinite(ov.techLoss, m.techLoss, 5.2);
      m.deliveredPct = 100 - m.techLoss - m.ntlLoss;
      m.thdI = tripped ? 0 : thdIReq !== null ? thdIReq : firstFinite(m.thdI, 3.5);
      m.thdV = tripped ? 0 : thdVReq !== null ? thdVReq : firstFinite(m.thdV, 1.5);
      m.frequencyHz = freqVal;
      m.freq = freqVal;
      m.currentScale = tripped ? 0 : currentScale;
      m.breakerOpen = tripped;
      m.outage = tripped;
    } else if (suite === 'der') {
      const rated = sim.ratedMw || 5;
      let baseP = Number.isFinite(m.powerMw) ? m.powerMw : 0;
      if (Math.abs(baseP) < 1e-6) baseP = rated * 0.55;
      const p = tripped ? 0 : reversePower ? -Math.abs(baseP) * powerScale : baseP * powerScale;
      const absP = Math.abs(p);
      const dispatchPct = rated > 0 ? (absP / rated) * 100 : 0;
      let soc = firstFinite(ov.socPct, m.socPct, sim.soc, 0);
      if (tripped) soc = firstFinite(ov.socPct, m.socPct, 0);
      let efficiency = firstFinite(ov.efficiency, m.efficiency, sim.effBase, 96);
      if (sim.overrides && sim.overrides().fault && sim.overrides().fault.id === 'cyber_fdi') {
        efficiency = firstFinite(ov.efficiency, 62);
      }
      const env = firstFinite(ov.envPct, m.envPct, sim.envPctBase, 60);
      const pf = tripped || absP <= 0 ? 0 : clamp(firstFinite(ov.pf, sim.pfBase, m.pf, 0.985), 0.5, 1);
      const q = (reversePower ? 1 : -1) * Math.tan(Math.acos(pf || 0.985)) * absP * 0.65;
      const S = tripped ? 0 : Math.hypot(p, q);
      const emptyV = tripped ? 0 : firstFinite(reqVpu, m.vpu, 1);
      const rvR = tripped ? 0 : firstFinite(ov.vR, emptyV + 0.001);
      const rvY = tripped ? 0 : firstFinite(ov.vY, emptyV - 0.001);
      const rvB = tripped ? 0 : firstFinite(ov.vB, emptyV);
      const vavg = (rvR + rvY + rvB) / 3;
      const factors = phaseCurrentFactors(ov, tripped ? 0 : currentScale, imbReq);
      const pccKv = Math.max(1, sim.pccKv || 33);
      const baseI = tripped || S <= 0 ? 0 : (S * 1000) / (Math.sqrt(3) * pccKv);
      m.powerMw = p;
      m.absPowerMw = absP;
      m.dispatchPct = dispatchPct;
      m.socPct = clamp(soc, 0, 100);
      m.envPct = env;
      m.efficiency = efficiency;
      m.pf = pf;
      m.qMvar = q;
      m.S = S;
      m.vpu = vavg;
      m.vR = rvR;
      m.vY = rvY;
      m.vB = rvB;
      m.pccKv = vavg * pccKv;
      m.iMean = tripped ? 0 : baseI;
      m.IR = tripped ? 0 : baseI * factors.r;
      m.IY = tripped ? 0 : baseI * factors.y;
      m.IB = tripped ? 0 : baseI * factors.b;
      m.IN = tripped ? 0 : baseI * factors.n;
      if (!tripped && Number.isFinite(ov.arcCurrentA) && ov.arcCurrentA > 0) {
        const a = ov.arcCurrentA;
        m.IR = a;
        m.IY = a * 0.05;
        m.IB = a * 0.04;
        m.IN = a * 0.94;
        m.iMean = a;
        m.arcCurrentA = a;
      }
      m.thdI = tripped ? 0 : thdIReq !== null ? thdIReq : firstFinite(m.thdI, 2.2);
      m.thdV = tripped ? 0 : thdVReq !== null ? thdVReq : firstFinite(m.thdV, 1.4);
      m.imbalancePct = tripped ? 0 : imbReq !== null ? imbReq : 0.3;
      m.hotSpotC = hotReq !== null ? hotReq : firstFinite(m.hotSpotC, T_AMB + 38);
      m.oilC = oilReq !== null ? oilReq : Math.max(T_AMB, m.hotSpotC - 28);
      m.frequencyHz = freqVal;
      m.freq = freqVal;
      m.currentScale = tripped ? 0 : currentScale;
      m.breakerOpen = tripped;
      m.outage = tripped;
    } else {
      const kwBase = Number.isFinite(m.liveKw) && m.liveKw > 0 ? m.liveKw : sim.baseLoadKw || 1;
      const kw = tripped ? 0 : kwBase * (reversePower ? -powerScale : powerScale);
      const kwAbs = Math.abs(kw);
      const sanctioned = sim.sanctionedKw || 1;
      const pct = (kwAbs / sanctioned) * 100;
      const emptyV = tripped ? 0 : firstFinite(reqVpu, m.vpu, 1);
      const rvR = tripped ? 0 : firstFinite(ov.vR, emptyV);
      const rvY = tripped ? 0 : firstFinite(ov.vY, emptyV);
      const rvB = tripped ? 0 : firstFinite(ov.vB, emptyV);
      const vavg = (rvR + rvY + rvB) / 3;
      const vln = 230 * vavg;
      const vll = vln * Math.sqrt(3);
      const pf = tripped || kwAbs <= 0 ? 0 : clamp(firstFinite(ov.pf, m.pf, sim.pfBase, 0.92), 0.4, 1);
      const phi = pf > 0 ? (Math.acos(pf) * 180) / Math.PI : 0;
      let currentA =
        tripped || kwAbs <= 0
          ? 0
          : sim.singlePhase
            ? (kwAbs * 1000) / (Math.max(50, vln) * pf)
            : (kwAbs * 1000) / (Math.sqrt(3) * Math.max(50, vll) * pf);
      if (!tripped && Number.isFinite(ov.currentScale)) currentA *= ov.currentScale;
      if (!tripped && Number.isFinite(ov.arcCurrentA)) currentA = ov.arcCurrentA;
      const factors = phaseCurrentFactors(ov, tripped ? 0 : currentScale, imbReq);
      m.liveKw = kw;
      m.pct = pct;
      m.vln = vln;
      m.vll = vll;
      m.vpu = vavg;
      m.vR = rvR;
      m.vY = rvY;
      m.vB = rvB;
      m.vRln = 230 * rvR;
      m.vYln = 230 * rvY;
      m.vBln = 230 * rvB;
      m.pf = pf;
      m.phi = phi;
      m.currentA = currentA;
      m.iMean = currentA;
      m.IR = currentA * factors.r;
      m.IY = currentA * factors.y;
      m.IB = currentA * factors.b;
      m.IN = currentA * factors.n;
      m.thdI = tripped ? 0 : thdIReq !== null ? thdIReq : firstFinite(m.thdI, 7.5);
      m.thdV = tripped ? 0 : thdVReq !== null ? thdVReq : firstFinite(m.thdV, 1.8);
      m.imbalancePct = tripped ? 0 : imbReq !== null ? imbReq : sim.singlePhase ? 0 : 2;
      m.hotSpotC = hotReq !== null ? hotReq : firstFinite(m.hotSpotC, T_AMB + 26);
      m.oilC = oilReq !== null ? oilReq : Math.max(T_AMB, m.hotSpotC - 24);
      m.frequencyHz = freqVal;
      m.freq = freqVal;
      m.currentScale = tripped ? 0 : currentScale;
      m.breakerOpen = tripped;
      m.outage = tripped;
    }

    m.faultActive = true;
    m.faultId = fa.id || 'fault';
    m.faultLabel = fa.label || fa.id || 'Fault';
    m.faultMode = fa.mode || 'fault';
    m.faultPhysics = fa.physics || 'fault';
    m.faultPhase = phase;
    m.faultTripped = tripped;
    sim.fault = {
      ...fa,
      physics: fa.physics || 'fault',
      mode: fa.mode || 'fault',
      phase,
      tripped
    };
  }

  function installFaultSupport(sim) {
    const baseRefresh = sim.refresh;
    const naturalOverrides = sim.overrides;
    sim.refresh = function (fromTick) {
      const ov = (naturalOverrides ? naturalOverrides() : sim.overrides()) || {};
      const natural = captureNaturalWaveLast(sim);
      const naturalSoc = sim.soc;
      if (ov && ov.fault && typeof ov.fault === 'object') {
        const liveOverrides = sim.overrides;
        sim.overrides = () => ({});
        try {
          baseRefresh.call(sim, fromTick);
        } finally {
          sim.overrides = liveOverrides;
        }
        restoreWaveLast(sim, natural);
        if (naturalSoc !== undefined) sim.soc = naturalSoc;
        sim.naturalMetrics = { ...sim.metrics };
        applyFaultRuntime(sim, ov);
        sim.preMitigationMetrics = { ...sim.metrics };
        applyMitigationToSim(sim);
      } else {
        baseRefresh.call(sim, fromTick);
        restoreWaveLast(sim, natural);
        if (naturalSoc !== undefined) sim.soc = naturalSoc;
        sim.fault = null;
        sim.naturalMetrics = null;
        sim.preMitigationMetrics = { ...sim.metrics };
        applyMitigationToSim(sim);
      }
    };
    return sim;
  }

  function createSimFor(info) {
    const suite = suiteFor(info);
    let sim;
    if (suite === 'plant') sim = createPlantSim(info);
    else if (suite === 'substation') sim = createSubstationSim(info);
    else if (suite === 'dt') sim = createDtSim(info);
    else if (suite === 'der') sim = createDerSim(info);
    else sim = createBuildingSim(info);
    installFaultSupport(sim);
    sim.healthyMetrics = { ...(sim.metrics || {}) };
    sim.mitigation = state.mitigations.get(String(sim.id)) || null;
    const ov = sim.overrides ? sim.overrides() : {};
    if (ov && Object.keys(ov).length) sim.refresh(false);
    return sim;
  }

  function faultCategory(key, unit) {
    const k = String(key || '');
    const u = String(unit || '');
    if (u === '°C') return 'temp';
    if (u === 'Hz' || /freq/i.test(k)) return 'freq';
    if (/THD/i.test(k)) return 'thd';
    if (k === 'M1') return 'm1';
    if (k === 'PF') return 'pf';
    if (/^Unbal/.test(k)) return 'unbal';
    if (k === 'SoC' || k === 'Res') return 'soc';
    if (k === 'Eff') return 'eff';
    if (k === 'Headroom') return 'headroom';
    if (k === 'NTL') return 'ntl';
    if (k === 'Tech') return 'tech';
    if (k === 'Tap') return 'tap';
    if (/Angle/i.test(k)) return 'angle';
    if (u === 'p.u.' || u === 'V' || u === 'kV' || /^V([_A-Z]|$)/.test(k) || k === 'V_mean') return 'voltage';
    if (u === 'A' || /^I([_A-Z]|$)/.test(k) || k === 'FLISR') return 'current';
    if (
      u === 'MW' || u === 'MVA' || u === 'kW' || u === 'kVA' || u === 'MVAr' || u === 'kVAr' ||
      /^(P|S|Q|M3|Total|HVAC|Base|Ref|Actual|Fcst|Curtail|Sch|Util)$/.test(k)
    ) {
      return 'power';
    }
    if (u === '%') return 'percent';
    return 'misc';
  }

  function tracePhaseLetter(key) {
    const k = String(key || '');
    if (/(^|_)R($|_)/.test(k)) return 'R';
    if (/(^|_)Y($|_)/.test(k)) return 'Y';
    if (/(^|_)B($|_)/.test(k)) return 'B';
    return null;
  }

  function phaseVoltFactor(physics, letter) {
    if (physics === '3ph') return 0.08;
    if (physics === 'slg') return letter === 'R' ? 0.16 : 1.22;
    if (physics === 'll') return letter === 'B' ? 1.0 : 0.45;
    if (physics === 'neutral') return letter === 'R' ? 1.226 : letter === 'Y' ? 0.985 : 0.704;
    return 1;
  }

  function faultSeed(text) {
    const h = hashString(String(text || ''));
    return ((h % 1000) / 1000) * Math.PI * 2;
  }

  function shapeFaultTrace(sim, fa, key, unit, data, ctx) {
    const base = Array.isArray(data) ? data.map((v) => (Number.isFinite(v) ? v : 0)) : [];
    const n = base.length;
    if (!n) return base;
    const physics = String(fa.physics || 'fault');
    const tripped = Boolean(fa.tripped || (sim.metrics && (sim.metrics.breakerOpen || sim.metrics.outage)));
    const keyStr = String(key || '');
    const cat = faultCategory(keyStr, unit);
    const seed = faultSeed(keyStr + ':' + physics);
    const out = new Array(n);
    const sm = (x) => {
      const t = Math.max(0, Math.min(1, x));
      return t * t * (3 - 2 * t);
    };
    if (physics === 'breaker') {
      out.fill(0);
      return out;
    }
    const meanBase = base.reduce((a, b) => a + b, 0) / n;
    const peakCurrent = Math.max(1e-6, ctx.peakCurrent || 0);
    const svcPhase = sim.phase || 'R';

    for (let i = 0; i < n; i += 1) {
      const f = n > 1 ? i / (n - 1) : 1;
      const v = base[i];
      let val = v;
      if (physics === '3ph') {
        const rampIn = sm((f - 0.32) / 0.16);
        const zero = tripped ? 1 - sm((f - 0.76) / 0.24) : 1;
        if (cat === 'freq') val = v + 0.015 * rampIn * Math.sin(f * 18 + seed);
        else if (cat === 'voltage') val = v * (1 + (0.08 - 1) * rampIn) * zero;
        else if (cat === 'current') {
          if (keyStr === 'I_N') {
            val =
              rampIn * Math.max(Math.abs(v) * 9.5, peakCurrent * 2.2) *
              (0.86 + 0.14 * Math.sin(f * 34 + seed)) * zero;
          } else {
            val = v * (1 + (9.5 - 1) * rampIn) * zero;
          }
        } else if (cat === 'power') val = v * (1 - 0.65 * rampIn) * zero;
        else if (cat === 'thd') val = (v * (1 - rampIn) + (14 + 2 * Math.sin(f * 22 + seed)) * rampIn) * zero;
        else if (cat === 'temp') val = v + rampIn * (5 + 2 * Math.sin(f * 9 + seed));
        else if (cat === 'm1' || cat === 'percent') val = (v + 16 * rampIn) * zero;
        else val = v * (1 + 0.05 * rampIn * Math.sin(f * 15 + seed)) * zero;
      } else if (physics === 'cascade') {
        const surge = sm((f - 0.22) / 0.2);
        const zero = 1 - sm((f - 0.68) / 0.32);
        if (cat === 'freq') val = v + 0.05 * surge * Math.sin(f * 20 + seed);
        else if (cat === 'voltage') val = v * (1 + (0.1 - 1) * surge) * zero;
        else if (cat === 'current') {
          if (keyStr === 'I_N') val = Math.max(Math.abs(v) * 8.5, peakCurrent * 3.0) * surge * zero;
          else val = v * (1 + (8.5 - 1) * surge) * zero;
        } else if (cat === 'power') val = v * (0.4 + 0.8 * surge) * zero;
        else if (cat === 'thd') val = (v * (1 - surge) + 18 * surge) * zero;
        else if (cat === 'temp') val = v + 10 * surge * (0.35 + 0.65 * zero);
        else val = v * (1 + 0.1 * surge) * zero;
      } else if (physics === 'slg' || physics === 'll' || physics === 'neutral') {
        const ramp = sm((f - 0.28) / 0.2);
        const zero = tripped ? 1 - sm((f - 0.76) / 0.24) : 1;
        if (cat === 'freq') val = v + 0.04 * ramp * Math.sin(f * 22 + seed);
        else if (cat === 'voltage') {
          let factor = 1;
          if (keyStr === 'V_LN') {
            factor = sim.singlePhase
              ? phaseVoltFactor(physics, svcPhase)
              : (phaseVoltFactor(physics, 'R') + phaseVoltFactor(physics, 'Y') + phaseVoltFactor(physics, 'B')) / 3;
          } else if (keyStr === 'V_Hi') {
            factor = physics === 'neutral' ? 1.226 : 1.0;
          } else if (keyStr === 'V_Lo') {
            factor = phaseVoltFactor(physics, 'R');
          } else if (keyStr === 'V_mean') {
            factor = (phaseVoltFactor(physics, 'R') + phaseVoltFactor(physics, 'Y') + phaseVoltFactor(physics, 'B')) / 3;
          } else {
            const ph = tracePhaseLetter(keyStr);
            factor = ph ? phaseVoltFactor(physics, ph) : 1;
          }
          val = v * (1 + (factor - 1) * ramp) * zero;
        } else if (cat === 'current') {
          if (keyStr === 'I_N') {
            const nf = physics === 'slg' ? 8.0 : physics === 'll' ? 3.2 : 5.4;
            val = ramp * Math.max(Math.abs(v) * nf, peakCurrent * nf * 0.9) *
              (0.86 + 0.14 * Math.sin(f * 33 + seed)) * zero;
          } else if (keyStr === 'FLISR') {
            val = v * (1 - 0.06 * ramp) * zero;
          } else {
            const ph = tracePhaseLetter(keyStr);
            let cf = 1.15;
            if (physics === 'slg') cf = ph === 'R' ? 6.5 : 1.03;
            else if (physics === 'll') cf = ph === 'R' || ph === 'Y' ? 7.5 : 1.2;
            else cf = ph === 'R' ? 1.66 : ph === 'Y' ? 1.0 : ph === 'B' ? 0.55 : 1.2;
            val = v * (1 + (cf - 1) * ramp) * zero;
          }
        } else if (cat === 'power') {
          const pfFactor = physics === 'slg' ? 0.76 : physics === 'll' ? 0.68 : 1.02;
          val = v * (1 + (pfFactor - 1) * ramp) * zero;
        } else if (cat === 'thd') {
          const target = physics === 'slg' ? 10 : physics === 'll' ? 9 : 6.4;
          val = (v * (1 - ramp) + target * ramp) * zero;
        } else if (cat === 'unbal') {
          const target = physics === 'slg' ? 42 : physics === 'll' ? 36 : 38.5;
          val = (v * (1 - ramp) + target * ramp) * zero;
        } else if (cat === 'temp') {
          val = v + ramp * (physics === 'neutral' ? 14 : 8) * (0.5 + 0.5 * Math.abs(Math.sin(f * 7 + seed)));
        } else if (cat === 'm1' || cat === 'percent') {
          val = (v + 12 * ramp) * zero;
        } else if (cat === 'pf') {
          val = (v - 0.04 * ramp) * zero;
        } else if (cat === 'angle') {
          val = (v + 6 * ramp * Math.sin(f * 8 + seed)) * zero;
        } else {
          val = v * (1 + 0.04 * ramp * Math.sin(f * 17 + seed)) * zero;
        }
      } else if (physics === 'hif') {
        const ramp = sm((f - 0.22) / 0.24);
        if (cat === 'freq') val = v + 0.03 * ramp * Math.sin(f * 24 + seed);
        else if (cat === 'voltage') val = v * (1 + 0.08 * ramp * Math.sin(f * 38 + seed + i * 0.7));
        else if (cat === 'current') {
          if (keyStr === 'FLISR') val = v * (1 + 0.03 * ramp * Math.sin(f * 20 + seed));
          else {
            const other = /_Y$|_B$/.test(keyStr);
            const amp = other ? 4.5 : 25;
            val =
              v * (1 - ramp) +
              amp * ramp *
                (0.25 + 0.55 * Math.abs(Math.sin(i * 1.31 + seed)) + 0.2 * Math.abs(Math.sin(i * 3.7 + seed * 2)));
          }
        } else if (cat === 'thd') val = v * (1 - ramp) + (22 + 2.2 * Math.sin(f * 30 + seed)) * ramp;
        else if (cat === 'unbal') val = v * (1 - ramp) + 12 * ramp;
        else if (cat === 'temp') val = v + 4 * ramp;
        else if (cat === 'power') val = v * (1 + 0.04 * ramp * Math.sin(f * 26 + seed));
        else val = v * (1 + 0.04 * ramp * Math.sin(f * 19 + seed));
      } else if (physics === 'thermal') {
        const ramp = sm((f - 0.18) / 0.35);
        const tailZero = tripped ? 1 - sm((f - 0.76) / 0.24) : 1;
        if (cat === 'temp') {
          const isAmb = /^Amb$/i.test(keyStr);
          const target = /Oil/i.test(keyStr) ? 108 : isAmb ? (base[n - 1] || T_AMB) : 132;
          val = v + (target - v) * ramp;
        } else if (cat === 'm1') {
          val = v + (100 - v) * ramp;
        } else if (cat === 'freq') {
          val = v - 0.08 * ramp * Math.sin(f * 18 + seed);
        } else if (cat === 'power') {
          val = v * (1 + 0.65 * ramp) * tailZero;
        } else if (cat === 'current') {
          val = v * (1 + 0.7 * ramp) * tailZero;
        } else if (cat === 'voltage') {
          val = v * (1 - 0.07 * ramp) * tailZero;
        } else if (cat === 'thd') {
          val = (v * (1 - ramp) + 7.5 * ramp) * tailZero;
        } else if (cat === 'pf') {
          val = v * (1 - 0.1 * ramp) * tailZero;
        } else if (cat === 'unbal') {
          val = v * (1 - ramp) + 5.5 * ramp * tailZero;
        } else if (cat === 'ntl' || cat === 'tech') {
          val = v * (1 + 0.25 * ramp) * tailZero;
        } else if (cat === 'soc' || cat === 'eff' || cat === 'headroom') {
          val = v * (1 - 0.08 * ramp) * tailZero;
        } else if (cat === 'm1' || cat === 'percent') {
          val = (v + 15 * ramp) * tailZero;
        } else {
          val = v * (1 + 0.12 * ramp) * tailZero;
        }
      } else if (physics === 'surge') {
        const ramp = sm((f - 0.18) / 0.3);
        if (cat === 'voltage') val = v * (1 - 0.16 * ramp);
        else if (cat === 'current') val = v * (1 + 1.0 * ramp);
        else if (cat === 'power') val = v * (1 + 1.0 * ramp);
        else if (cat === 'thd') val = v * (1 - ramp) + 7 * ramp;
        else if (cat === 'temp') {
          const target = /Oil/i.test(keyStr) ? 82 : /^Amb$/i.test(keyStr) ? (base[n - 1] || T_AMB) : 99;
          val = v + (target - v) * ramp;
        } else if (cat === 'm1') val = v + (75 - v) * ramp;
        else if (cat === 'pf') val = v * (1 - 0.04 * ramp);
        else if (cat === 'unbal') val = v * (1 - ramp) + 6.5 * ramp;
        else if (cat === 'freq') val = v - 0.05 * ramp * Math.sin(f * 20 + seed);
        else if (cat === 'soc' || cat === 'eff' || cat === 'headroom') val = v * (1 - 0.03 * ramp);
        else val = v * (1 + 0.2 * ramp);
      } else if (physics === 'insulation') {
        const ramp = sm((f - 0.08) / 0.5);
        const creep = Math.pow(ramp, 1.4);
        const tailZero = tripped ? 1 - sm((f - 0.76) / 0.24) : 1;
        if (cat === 'temp') {
          const target = /Oil/i.test(keyStr) ? 88 : /^Amb$/i.test(keyStr) ? (base[n - 1] || T_AMB) : 106;
          val = v + (target - v) * creep;
        } else if (cat === 'm1') {
          val = v + (88 - v) * creep;
        } else if (cat === 'freq') val = v - 0.1 * creep * Math.sin(f * 17 + seed);
        else if (cat === 'voltage') val = v * (1 - 0.06 * creep) * tailZero;
        else if (cat === 'current') val = v * (1 + 1.4 * creep) * tailZero;
        else if (cat === 'power') val = v * (1 + 0.28 * creep) * tailZero;
        else if (cat === 'thd') val = (v * (1 - ramp) + (7 + 9 * creep) * ramp) * tailZero;
        else if (cat === 'unbal') val = v * (1 - ramp) + 9 * ramp * tailZero;
        else if (cat === 'pf') val = v * (1 - 0.06 * creep) * tailZero;
        else val = v * (1 + 0.15 * creep) * tailZero;
      } else if (physics === 'cyclone') {
        const start = 0.28;
        const seg = f < start ? 0 : Math.min(7, Math.floor(((f - start) / (1 - start)) * 8));
        const level = f < start ? 1 : [1.05, 0, 0.86, 0, 1.1, 0, 0.52, 0][seg];
        const lock = f > 0.94 ? 0 : 1;
        if (cat === 'freq') val = v + 0.2 * (f < start ? 0 : 1) * Math.sin(f * 42 + seed);
        else if (cat === 'temp') val = v + (f < start ? 0 : 5) * (level > 0 ? 1 : 0.2);
        else if (cat === 'm1' || cat === 'percent') val = (v + (f < start ? 0 : 8) * (level > 0 ? 1 : 0.1)) * lock;
        else if (cat === 'voltage') val = v * (f < start ? 1 : level > 0 ? 0.72 + 0.2 * level : 0.02) * lock;
        else if (cat === 'thd') val = (v + (f < start ? 0 : (level > 0 ? 10 * level : 1))) * lock;
        else if (cat === 'pf') val = v * (level > 0 ? 0.94 : 0.4) * lock;
        else if (cat === 'power' || cat === 'current') val = v * (f < start ? 1 : level) * lock;
        else val = v * (f < start ? 1 : 0.62 + 0.38 * level) * lock;
      } else if (physics === 'flood') {
        const ramp = sm((f - 0.1) / 0.55);
        const zero = tripped ? 1 - sm((f - 0.76) / 0.24) : 1;
        if (cat === 'freq') val = v - 0.15 * ramp * Math.sin(f * 24 + seed);
        else if (cat === 'voltage') val = v * (1 - 0.28 * ramp) * zero;
        else if (cat === 'current') val = v * (1 + 0.9 * ramp) * (1 + 0.15 * ramp * Math.sin(f * 45 + seed)) * zero;
        else if (cat === 'power') val = v * (1 - 0.3 * ramp) * zero;
        else if (cat === 'thd') val = (v * (1 - ramp) + (4 + 8 * ramp) * ramp) * zero;
        else if (cat === 'temp') val = v + 8 * ramp;
        else if (cat === 'unbal') val = v * (1 - ramp) + 8 * ramp * zero;
        else if (cat === 'pf') val = v * (1 - 0.05 * ramp) * zero;
        else val = v * (1 - 0.18 * ramp + 0.04 * Math.sin(f * 35 + seed)) * zero;
      } else if (physics === 'lightning') {
        const spike = Math.exp(-Math.pow((f - 0.66) / 0.055, 2));
        const ring = Math.exp(-Math.pow((f - 0.66) / 0.14, 2)) * Math.sin((f - 0.66) * 100);
        const zero = tripped ? 1 - sm((f - 0.78) / 0.22) : 1;
        if (cat === 'freq') val = v + 0.08 * spike * Math.sin(f * 36 + seed);
        else if (cat === 'temp') val = v + 10 * spike;
        else if (cat === 'm1' || cat === 'percent') val = (v + 22 * spike) * zero;
        else if (cat === 'voltage') val = v * (1 + 0.48 * spike + 0.14 * ring) * zero;
        else if (cat === 'current') {
          if (keyStr === 'I_N') val = Math.max(Math.abs(v) * 5.5, peakCurrent * 3.5) * spike * zero;
          else val = v * (1 + 5.5 * spike + 1.8 * ring) * zero;
        } else if (cat === 'power') val = v * (1 + 1.2 * spike) * zero;
        else if (cat === 'thd') val = Math.max(0, v * (1 - spike * 1.2) + 28 * spike) * zero;
        else if (cat === 'unbal') val = (v + 10 * spike) * zero;
        else val = v * (1 + 0.18 * spike + 0.06 * ring) * zero;
      } else if (physics === 'collapse') {
        const ramp = sm((f - 0.1) / 0.6);
        if (cat === 'voltage') val = v * (1 - 0.22 * ramp);
        else if (cat === 'current') val = v * (1 + 0.12 * ramp);
        else if (cat === 'power') val = v * (1 - 0.18 * ramp);
        else if (cat === 'thd') val = v * (1 - ramp) + 4.5 * ramp;
        else if (cat === 'temp') val = v + 3.5 * ramp;
        else if (cat === 'pf') val = v * (1 - 0.08 * ramp);
        else if (cat === 'angle') val = v + 12 * ramp + 2 * Math.sin(f * 16 + seed);
        else if (cat === 'unbal') val = v * (1 - ramp) + 6 * ramp;
        else if (cat === 'freq') val = v - 0.05 * ramp * Math.sin(f * 18 + seed);
        else if (cat === 'soc' || cat === 'eff' || cat === 'headroom') val = v * (1 - 0.04 * ramp);
        else val = v * (1 - 0.08 * ramp + 0.02 * ramp * Math.sin(f * 20 + seed));
      } else if (physics === 'freq') {
        const ramp = sm((f - 0.1) / 0.38);
        const osc = Math.sin(f * 42 + seed * 0.4);
        if (cat === 'freq') {
          val = meanBase - 1.35 * ramp + 0.18 * Math.exp(-1.15 * ramp) * Math.sin(ramp * 14);
        } else if (cat === 'voltage') {
          val = v * (1 - 0.032 * ramp + 0.015 * ramp * osc);
        } else if (cat === 'current' || cat === 'power') {
          val = v * (1 - 0.06 * ramp + 0.03 * ramp * osc);
        } else if (cat === 'thd') {
          val = v * (1 - ramp) + 5 * ramp;
        } else if (cat === 'temp') {
          val = v + 4 * ramp;
        } else if (cat === 'pf') {
          val = v * (1 - 0.04 * ramp + 0.02 * ramp * osc);
        } else if (cat === 'angle') {
          val = v + 8 * ramp * Math.sin(ramp * 9);
        } else if (cat === 'unbal') {
          val = v * (1 - ramp) + 4.5 * ramp;
        } else if (cat === 'soc' || cat === 'eff' || cat === 'headroom') {
          val = v * (1 - 0.05 * ramp);
        } else {
          val = v * (1 + 0.025 * ramp * osc);
        }
      } else if (physics === 'harmonic') {
        const ramp = sm((f - 0.12) / 0.25);
        const ripple = Math.sin(f * 120 + seed) + 0.5 * Math.sin(f * 197 + seed * 1.7);
        if (cat === 'freq') val = v + 0.06 * ripple * ramp;
        else if (cat === 'thd') val = v * (1 - ramp) + 24 * ramp + 2.5 * ripple * ramp;
        else if (cat === 'voltage') val = v * (1 - 0.04 * ramp + 0.06 * ripple * ramp);
        else if (cat === 'current') val = v * (1 + 0.18 * ramp + 0.16 * ripple * ramp);
        else if (cat === 'power') val = v * (1 + 0.08 * ramp + 0.1 * ripple * ramp);
        else if (cat === 'temp') val = v + 4 * ramp + 0.5 * ripple * ramp;
        else if (cat === 'unbal') val = v * (1 - ramp) + 11 * ramp;
        else if (cat === 'pf') val = v * (1 - 0.03 * ramp + 0.03 * ripple * ramp);
        else if (cat === 'angle') val = v + 5 * ripple * ramp;
        else if (cat === 'soc' || cat === 'eff' || cat === 'headroom') val = v * (1 + 0.02 * ripple * ramp);
        else val = v * (1 + 0.12 * ripple * ramp);
      } else if (physics === 'ntl') {
        const ramp = sm((f - 0.1) / 0.45);
        if (cat === 'power') val = v * (1 + 0.65 * ramp);
        else if (cat === 'current') val = v * (1 + 0.68 * ramp);
        else if (cat === 'voltage') val = v * (1 - 0.045 * ramp);
        else if (cat === 'thd') val = v * (1 - ramp) + 9.2 * ramp;
        else if (cat === 'ntl') val = v * (1 - ramp) + 13.8 * ramp;
        else if (cat === 'tech') val = v * (1 + 0.32 * ramp);
        else if (cat === 'temp') val = v + 30 * ramp;
        else if (cat === 'unbal') val = v * (1 - ramp) + 14.5 * ramp;
        else if (cat === 'pf') val = v * (1 - 0.03 * ramp);
        else if (cat === 'freq') val = v - 0.12 * ramp;
        else if (cat === 'soc' || cat === 'eff' || cat === 'headroom') val = v * (1 - 0.04 * ramp);
        else val = v * (1 + 0.08 * ramp);
      } else if (physics === 'cyber') {
        const ramp = sm((f - 0.25) / 0.16);
        const ns = (i * 12.9898 + seed * 57.3) % 6.283;
        const noise = Math.sin(ns * 3.7) * Math.cos(ns * 1.9);
        const spike = Math.abs(Math.sin(i * 1.93 + seed)) > 0.82 ? 2.9 : 1;
        const drop = (i + Math.floor(seed * 13)) % 9 === 0 ? 0 : 1;
        const isDerSuite = sim.suite === 'der';
        if (isDerSuite) {
          if (cat === 'power') {
            val = v * (1 + ramp * (1.6 + 1.1 * Math.abs(noise)) * (spike > 1 ? 1.5 : 1)) * (drop ? 1 : 0.15);
          } else if (cat === 'soc') {
            val = v * (1 - ramp) + 6 * ramp + 1.2 * noise * ramp;
          } else if (cat === 'eff') {
            val = v * (1 - ramp) + 61.5 * ramp + 1.5 * noise * ramp;
          } else if (cat === 'headroom') {
            val = v * (1 - ramp) + 84 * ramp + 2 * noise * ramp;
          } else if (cat === 'thd') {
            val = v * (1 - ramp) + 19.5 * ramp + 3 * noise * ramp;
          } else if (cat === 'freq') {
            val = v + 0.25 * noise * ramp;
          } else if (cat === 'temp') {
            val = v + ramp * (12 * Math.abs(noise) + 4 * (spike - 1));
          } else {
            val = v * (1 + 0.35 * noise * ramp) * (drop ? 1 : 0.2);
          }
        } else if (cat === 'freq') {
          val = v + 0.35 * noise * ramp;
        } else if (cat === 'thd') {
          val = v * (1 - ramp) + (19.5 + 4 * Math.abs(noise)) * ramp;
        } else if (cat === 'voltage') {
          val = v * (1 + 0.14 * noise * ramp + 0.25 * (spike - 1) * ramp) * (drop ? 1 : 0.1);
        } else if (cat === 'current') {
          const factor = Math.max(0, 1 + ramp * (0.9 * noise + 0.9 * (spike - 1)));
          val = v * factor * drop + ramp * peakCurrent * 0.15 * Math.max(0, (spike - 1)) * (drop ? 1 : 0);
        } else if (cat === 'power') {
          const factor = 1 + ramp * (0.9 * noise + 0.9 * (spike - 1));
          val = v * factor * (drop ? 1 : 0.15);
        } else if (cat === 'temp') {
          val = v + ramp * (12 * Math.abs(noise) + 4 * (spike - 1));
        } else if (cat === 'unbal') {
          val = v * (1 - ramp) + (17 + 5 * noise) * ramp;
        } else if (cat === 'pf') {
          val = v * (1 - 0.1 * ramp * Math.abs(noise));
        } else if (cat === 'angle') {
          val = v + 25 * noise * ramp;
        } else if (cat === 'soc' || cat === 'eff' || cat === 'headroom') {
          val = v * (1 - 0.35 * Math.abs(noise) * ramp);
        } else {
          val = v * (1 + 0.3 * noise * ramp) * (drop ? 1 : 0.15);
        }
      } else if (physics === 'single_phase') {
        const ramp = sm((f - 0.12) / 0.22);
        const ph = tracePhaseLetter(keyStr);
        if (cat === 'voltage') {
          let factor = 0.627;
          if (keyStr === 'V_LN') {
            const svc = sim.singlePhase ? svcPhase : null;
            factor = svc === 'R' ? 0 : svc === 'Y' ? 0.95 : svc === 'B' ? 0.93 : 0.627;
          } else if (keyStr === 'V_Hi') factor = 0.95;
          else if (keyStr === 'V_Lo') factor = 0;
          else if (keyStr === 'V_mean') factor = 0.627;
          else if (ph === 'R') factor = 0;
          else if (ph === 'Y') factor = 0.95;
          else if (ph === 'B') factor = 0.93;
          val = v * (1 + (factor - 1) * ramp);
        } else if (cat === 'current') {
          if (keyStr === 'I_N') val = v * (1 + 0.35 * ramp);
          else if (keyStr === 'FLISR') val = v * (1 + 0.05 * ramp);
          else if (keyStr === 'I_R' || (keyStr === 'I_load' && sim.singlePhase && svcPhase === 'R')) {
            val = v * (1 - ramp);
          } else if (keyStr === 'I_Y' || keyStr === 'I_B' || keyStr === 'I_load') {
            val = v * (1 + 0.72 * ramp);
          } else if (ph === 'R') val = v * (1 - ramp);
          else val = v * (1 + 0.72 * ramp);
        } else if (cat === 'unbal') {
          val = v * (1 - ramp) + 45 * ramp;
        } else if (cat === 'temp') {
          const target = /Oil/i.test(keyStr) ? 84 : /^Amb$/i.test(keyStr) ? base[n - 1] || T_AMB : 112;
          val = v + (target - v) * ramp;
        } else if (cat === 'm1') {
          val = v + (80 - v) * ramp;
        } else if (cat === 'thd') {
          val = v * (1 - ramp) + 6.8 * ramp;
        } else if (cat === 'power') {
          val = v * (1 + 0.1 * ramp);
        } else if (cat === 'freq') {
          val = v - 0.12 * ramp * Math.sin(f * 20 + seed);
        } else if (cat === 'pf') {
          val = v * (1 - 0.03 * ramp);
        } else {
          val = v * (1 + 0.06 * ramp * Math.sin(f * 18 + seed));
        }
      } else if (physics === 'ferro') {
        const ramp = sm((f - 0.16) / 0.28);
        const ph = tracePhaseLetter(keyStr);
        const osc = Math.sin(f * 74 + seed);
        if (cat === 'voltage') {
          let factor = 1.353;
          if (keyStr === 'V_LN') {
            const svc = sim.singlePhase ? svcPhase : null;
            factor = svc === 'R' ? 1.86 : svc === 'Y' ? 1.52 : svc === 'B' ? 0.68 : 1.353;
          } else if (keyStr === 'V_Hi') factor = 1.86;
          else if (keyStr === 'V_Lo') factor = 0.68;
          else if (keyStr === 'V_mean') factor = 1.353;
          else if (ph === 'R') factor = 1.86;
          else if (ph === 'Y') factor = 1.52;
          else if (ph === 'B') factor = 0.68;
          val = v * (1 + (factor - 1) * ramp) * (1 + 0.08 * ramp * osc);
        } else if (cat === 'current') {
          val = v * (1 + 0.28 * ramp) * (1 + 0.22 * ramp * Math.sin(f * 66 + seed * 1.3));
        } else if (cat === 'thd') {
          const target = /^THD-I$|THD-I/i.test(keyStr) ? 21.5 : 25.5;
          val = v * (1 - ramp) + target * ramp + 1.5 * ramp * Math.sin(f * 52 + seed);
        } else if (cat === 'temp') {
          const target = /Oil/i.test(keyStr) ? 78 : /^Amb$/i.test(keyStr) ? base[n - 1] || T_AMB : 106;
          val = v + (target - v) * ramp;
        } else if (cat === 'unbal') {
          val = v * (1 - ramp) + 46 * ramp;
        } else if (cat === 'freq') {
          val = v + 0.15 * ramp * Math.sin(f * 36 + seed);
        } else if (cat === 'power') {
          val = v * (1 + 0.04 * ramp + 0.07 * ramp * Math.sin(f * 47 + seed));
        } else if (cat === 'pf') {
          val = v * (1 - 0.05 * ramp);
        } else {
          val = v * (1 + 0.1 * ramp * Math.sin(f * 28 + seed));
        }
      } else if (physics === 'sympathetic') {
        const cleanZero = 1 - sm((f - 0.32) / 0.16);
        if (cat === 'freq') val = v + 0.01 * cleanZero * Math.sin(f * 18 + seed);
        else if (cat === 'temp') val = v * (1 - 0.25 * (1 - cleanZero));
        else val = v * cleanZero;
      } else if (physics === 'ev_stampede') {
        const ramp = sm((f - 0.15) / 0.3);
        const tailZero = tripped ? 1 - sm((f - 0.74) / 0.26) : 1;
        if (cat === 'temp') {
          const target = /Oil/i.test(keyStr) ? 99 : /^Amb$/i.test(keyStr) ? base[n - 1] || T_AMB : 122;
          val = v + (target - v) * ramp;
        } else if (cat === 'm1') {
          val = v + (100 - v) * ramp;
        } else if (cat === 'freq') {
          val = v - 0.1 * ramp * Math.sin(f * 20 + seed);
        } else if (cat === 'power') {
          val = v * (1 + 0.75 * ramp) * tailZero;
        } else if (cat === 'current') {
          val = v * (1 + 0.8 * ramp) * tailZero;
        } else if (cat === 'voltage') {
          val = v * (1 - 0.13 * ramp) * tailZero;
        } else if (cat === 'thd') {
          val = (v * (1 - ramp) + 19.5 * ramp) * tailZero;
        } else if (cat === 'unbal') {
          val = (v * (1 - ramp) + 7.5 * ramp) * tailZero;
        } else if (cat === 'pf') {
          val = v * (1 - 0.05 * ramp) * tailZero;
        } else if (cat === 'soc' || cat === 'eff' || cat === 'headroom' || cat === 'ntl' || cat === 'tech') {
          val = v * (1 - 0.06 * ramp) * tailZero;
        } else {
          val = v * (1 + 0.1 * ramp * Math.sin(f * 22 + seed)) * tailZero;
        }
      } else if (physics === 'backfeed' || physics === 'pv_overvoltage') {
        const isBackfeed = physics === 'backfeed';
        const ramp = sm((f - 0.12) / 0.3);
        const ph = tracePhaseLetter(keyStr);
        const pMag = isBackfeed ? 0.55 : 0.62;
        const targetThdV = isBackfeed ? 9.5 : 8.6;
        const targetThdI = isBackfeed ? 11.5 : 12.5;
        const freqShift = isBackfeed ? 0.85 : 0.12;
        const vBase = isBackfeed ? 1.16 : 1.16;
        if (cat === 'voltage') {
          let factor = vBase;
          if (keyStr === 'V_LN') {
            const svc = sim.singlePhase ? svcPhase : null;
            factor = svc === 'R' ? 1.165 : svc === 'Y' ? 1.155 : svc === 'B' ? 1.16 : vBase;
          } else if (keyStr === 'V_Hi') factor = 1.17;
          else if (keyStr === 'V_Lo') factor = 1.15;
          else if (keyStr === 'V_mean') factor = vBase;
          else if (ph === 'R') factor = isBackfeed ? 1.16 : 1.165;
          else if (ph === 'Y') factor = isBackfeed ? 1.15 : 1.155;
          else if (ph === 'B') factor = isBackfeed ? 1.17 : 1.16;
          val = v * (1 + (factor - 1) * ramp) * (1 + 0.015 * ramp * Math.sin(f * 18 + seed));
        } else if (cat === 'power') {
          const active = /^(P|Total|HVAC|Actual|Base|Ref|Fcst|Sch|M3)$/.test(keyStr);
          if (active) {
            val = -v * (1 - ramp + pMag * ramp);
          } else if (keyStr === 'S') {
            val = v * (1 - 0.22 * ramp);
          } else if (keyStr === 'Q') {
            val = v * (1 + 0.15 * ramp);
          } else if (keyStr === 'Util') {
            val = v * (1 - 0.4 * ramp + 0.03 * ramp * Math.sin(f * 20 + seed));
          } else if (keyStr === 'Curtail') {
            val = v + 0.12 * Math.abs(v || 1) * ramp;
          } else {
            val = -v * (1 - ramp + pMag * ramp);
          }
        } else if (cat === 'current') {
          val = v * (1 + (isBackfeed ? 0.15 : 0.1) * ramp + 0.08 * ramp * Math.sin(f * 30 + seed));
        } else if (cat === 'thd') {
          const target = /THD-I/i.test(keyStr) || /^THD-I$/.test(keyStr) ? targetThdI : targetThdV;
          val = v * (1 - ramp) + target * ramp + 0.8 * ramp * Math.sin(f * 40 + seed);
        } else if (cat === 'temp') {
          const target = /Oil/i.test(keyStr) ? (isBackfeed ? 46 : 44) : /^Amb$/i.test(keyStr) ? base[n - 1] || T_AMB : isBackfeed ? 58 : 56;
          val = v + (target - v) * ramp;
        } else if (cat === 'freq') {
          val = meanBase + freqShift * ramp + (isBackfeed ? 0.12 : 0.04) * ramp * Math.sin(f * 24 + seed);
        } else if (cat === 'pf') {
          val = v * (1 - 0.04 * ramp);
        } else if (cat === 'unbal') {
          val = v * (1 - ramp) + (isBackfeed ? 5.5 : 4.2) * ramp;
        } else if (cat === 'soc' || cat === 'eff' || cat === 'headroom') {
          val = v * (1 + 0.04 * ramp * Math.sin(f * 16 + seed));
        } else {
          val = v * (1 + 0.06 * ramp * Math.sin(f * 22 + seed));
        }
      } else {
        const ramp = sm((f - 0.28) / 0.3);
        const zero = tripped ? 1 - sm((f - 0.78) / 0.22) : 1;
        val = v * (1 + 0.12 * ramp * Math.sin(f * 18 + seed)) * zero;
      }
      out[i] = Number.isFinite(val) ? val : 0;
    }
    return out;
  }

  function mitigationFor(sim) {
    if (!sim) return null;
    const id = String(sim.id || '');
    return (state.mitigations && state.mitigations.get(id)) || sim.mitigation || null;
  }

  function reliefScaleOf(mit) {
    if (!mit) return 0;
    const raw = Number(mit.relief_scale !== undefined ? mit.relief_scale : mit.reliefScale);
    if (!Number.isFinite(raw)) return mit.mode === 'flisr_restored' ? 1 : 0;
    return clamp(raw, 0, 1);
  }

  function overlayMitigatedMetrics(sim, sourceMetrics) {
    const mit = mitigationFor(sim);
    const base = sourceMetrics && typeof sourceMetrics === 'object' ? { ...sourceMetrics } : {};
    if (!mit) return base;
    const mode = String(mit.mode || '');
    if (mode === 'flisr_restoring') {
      const p = reliefScaleOf(mit);
      const natural = sim && (sim.healthyMetrics || sim.naturalMetrics)
        ? (sim.healthyMetrics || sim.naturalMetrics)
        : base;
      const out = { ...natural };
      const blendKeys = [
        'vpu', 'vR', 'vY', 'vB', 'voltagePu', 'vln', 'vll', 'voltageKv',
        'vRln', 'vYln', 'vBln', 'pMw', 'pKw', 'powerMw', 'liveKw', 'sMva',
        'sKva', 'S', 'mva', 'mw', 'kw', 'IR', 'IY', 'IB', 'IN', 'iMean',
        'currentA', 'pf', 'thdI', 'thdV', 'frequencyHz', 'freq',
        'imbalancePct', 'imbPct', 'unbPct', 'hotSpotC', 'oilC', 'm1Risk',
        'efficiency', 'socPct', 'envPct', 'pct', 'loadPct', 'dispatchPct'
      ];
      blendKeys.forEach((key) => {
        if (!Number.isFinite(base[key])) return;
        if (Number.isFinite(natural[key])) {
          out[key] = base[key] + (natural[key] - base[key]) * p;
        } else if (key === 'vpu' || key === 'voltagePu') {
          out[key] = base[key] + (1.0 - base[key]) * p;
        }
      });
      const restored = p >= 0.999;
      out.breakerOpen = restored ? false : Boolean(base.breakerOpen);
      out.outage = restored ? false : Boolean(base.outage);
      out.zeroKw = restored ? false : Boolean(base.zeroKw);
      out.faultActive = !restored;
      out.faultPhase = 'restoring';
      out.faultMode = 'flisr_restoring';
      out.faultTripped = !restored;
      return out;
    }
    if (mode === 'flisr_restored') {
      const natural = sim && (sim.healthyMetrics || sim.naturalMetrics)
        ? (sim.healthyMetrics || sim.naturalMetrics)
        : base;
      const out = { ...natural };
      delete out.outage;
      delete out.zeroKw;
      out.breakerOpen = false;
      out.outage = false;
      out.faultActive = false;
      out.faultPhase = 'restored';
      out.faultMode = 'restored';
      out.faultTripped = false;
      const vTarget = firstFinite(out.vpu, out.voltagePu, 0.985);
      out.vpu = clamp(vTarget < 0.90 ? 0.985 : vTarget, 0.95, 1.04);
      return out;
    }
    if (mode === 'hif_isolated') {
      const natural = sim && (sim.healthyMetrics || sim.naturalMetrics)
        ? (sim.healthyMetrics || sim.naturalMetrics)
        : base;
      const out = { ...natural };
      delete out.outage;
      delete out.zeroKw;
      out.breakerOpen = false;
      out.outage = false;
      out.faultActive = false;
      out.faultPhase = 'isolated';
      out.faultMode = 'isolated';
      out.faultTripped = false;
      out.thdI = Math.min(3.2, Number.isFinite(out.thdI) ? out.thdI : 3.2);
      out.thdV = Math.min(2.6, Number.isFinite(out.thdV) ? out.thdV : 2.6);
      return out;
    }
    if (mode === 'harmonic_damped') {
      const scale = reliefScaleOf(mit);
      const natural = sim && (sim.healthyMetrics || sim.naturalMetrics)
        ? (sim.healthyMetrics || sim.naturalMetrics)
        : null;
      const out = { ...base };
      const blendKeys = ['vpu', 'vR', 'vY', 'vB', 'voltagePu', 'pMw', 'pKw', 'powerMw', 'liveKw', 'sMva', 'sKva', 'S', 'hotSpotC', 'oilC', 'pf'];
      blendKeys.forEach((key) => {
        if (Number.isFinite(base[key]) && natural && Number.isFinite(natural[key])) {
          out[key] = base[key] + (natural[key] - base[key]) * scale;
        }
      });
      const targetRaw = Number(mit.thd_target_pct !== undefined ? mit.thd_target_pct : mit.thdTargetPct);
      const target = Number.isFinite(targetRaw) ? clamp(targetRaw, 0.5, 3.9) : 3.2;
      out.thdI = target;
      out.thdV = Math.min(target, 3.0);
      out.breakerOpen = false;
      out.outage = false;
      out.faultActive = false;
      out.faultPhase = 'damped';
      out.faultMode = 'harmonic_damped';
      out.faultTripped = false;
      return out;
    }
    if (mode === 'ffr_stabilized') {
      const scale = reliefScaleOf(mit);
      const natural = sim && (sim.healthyMetrics || sim.naturalMetrics)
        ? (sim.healthyMetrics || sim.naturalMetrics)
        : null;
      const out = { ...base };
      const blendKeys = ['vpu', 'vR', 'vY', 'vB', 'voltagePu', 'pMw', 'pKw', 'powerMw', 'liveKw', 'sMva', 'sKva', 'S', 'hotSpotC', 'oilC', 'thdI', 'thdV'];
      blendKeys.forEach((key) => {
        if (Number.isFinite(base[key]) && natural && Number.isFinite(natural[key])) {
          out[key] = base[key] + (natural[key] - base[key]) * scale;
        }
      });
      const targetRaw = Number(mit.freq_target_hz !== undefined ? mit.freq_target_hz : mit.freqTargetHz);
      const target = Number.isFinite(targetRaw) ? targetRaw : 49.96;
      out.frequencyHz = target;
      out.freq = target;
      out.breakerOpen = false;
      out.outage = false;
      out.faultActive = false;
      out.faultPhase = 'stabilized';
      out.faultMode = 'ffr_stabilized';
      out.faultTripped = false;
      return out;
    }
    if (mode === 'volt_var_boosted') {
      const scale = reliefScaleOf(mit);
      const natural = sim && (sim.healthyMetrics || sim.naturalMetrics)
        ? (sim.healthyMetrics || sim.naturalMetrics)
        : null;
      const out = { ...base };
      const blendKeys = ['pMw', 'pKw', 'powerMw', 'liveKw', 'sMva', 'sKva', 'S', 'hotSpotC', 'oilC', 'thdI', 'thdV', 'frequencyHz', 'freq'];
      blendKeys.forEach((key) => {
        if (Number.isFinite(base[key]) && natural && Number.isFinite(natural[key])) {
          out[key] = base[key] + (natural[key] - base[key]) * scale;
        }
      });
      const targetRaw = Number(mit.v_target_pu !== undefined ? mit.v_target_pu : mit.vTargetPu);
      const target = Number.isFinite(targetRaw) ? clamp(targetRaw, 0.9, 1.02) : 0.97;
      out.vpu = target;
      out.voltagePu = target;
      out.vR = target;
      out.vY = target;
      out.vB = target;
      if (Number.isFinite(base.vll)) out.vll = 415 * target;
      if (Number.isFinite(base.vln)) out.vln = 230 * target;
      if (Number.isFinite(base.busKv)) out.busKv = base.busKv * (target / Math.max(0.5, base.vpu || 1));
      if (Number.isFinite(base.voltageKv)) out.voltageKv = base.voltageKv * (target / Math.max(0.5, base.vpu || 1));
      out.breakerOpen = false;
      out.outage = false;
      out.faultActive = false;
      out.faultPhase = 'boosted';
      out.faultMode = 'volt_var_boosted';
      out.faultTripped = false;
      return out;
    }
    if (mode === 'fdi_lockout') {
      const out = { ...base };
      out.breakerOpen = false;
      out.outage = false;
      out.faultActive = false;
      out.faultPhase = 'fdi_lockout';
      out.faultMode = 'fdi_lockout';
      out.faultTripped = false;
      return out;
    }
    if (mode === 'bess_relief' || mode === 'thermal_relief') {
      const scale = reliefScaleOf(mit);
      const natural = sim && (sim.healthyMetrics || sim.naturalMetrics)
        ? (sim.healthyMetrics || sim.naturalMetrics)
        : null;
      const out = { ...base };
      const blendKeys = [
        'vpu', 'vR', 'vY', 'vB', 'vln', 'vll', 'voltagePu', 'voltageKv', 'IR', 'IY', 'IB', 'IN',
        'iMean', 'IRated', 'iRated', 'currentA', 'pMw', 'pKw', 'powerMw', 'liveKw', 'mw', 'kw',
        'sMva', 'sKva', 'S', 'pf', 'hotSpotC', 'oilC', 'imbPct', 'unbPct', 'imbalancePct',
        'thdI', 'thdV', 'frequencyHz', 'freq', 'm1Risk', 'efficiency', 'socPct', 'envPct'
      ];
      blendKeys.forEach((key) => {
        if (Number.isFinite(base[key])) {
          if (natural && Number.isFinite(natural[key])) {
            out[key] = base[key] + (natural[key] - base[key]) * scale;
          } else if (key === 'vpu' || key === 'voltagePu') {
            out[key] = base[key] + (1.0 - base[key]) * scale;
          } else if (key === 'hotSpotC') {
            const ambient = Number.isFinite(base.ambient_c) ? base.ambient_c : T_AMB;
            out[key] = base[key] + (Math.max(ambient + 22, 74) - base[key]) * scale;
          } else if (key === 'oilC') {
            out[key] = base[key] * (1 - 0.28 * scale);
          } else if (key === 'pMw' || key === 'pKw' || key === 'kw' || key === 'liveKw' || key === 'powerMw' || key === 'sMva' || key === 'sKva' || key === 'S' || key === 'mw') {
            out[key] = base[key] * (1 - 0.35 * scale);
          }
        }
      });
      const loadKey = ['loadPct', 'pct', 'dispatchPct'].find((key) => Number.isFinite(out[key]));
      if (loadKey) out[loadKey] = out[loadKey] * (1 - 0.35 * scale);
      if (Number.isFinite(out.hotSpotC) && out.hotSpotC > 95) {
        out.hotSpotC = Math.max(65, 95 - 6 * scale);
      }
      if (Number.isFinite(out.oilC) && out.oilC > 85) out.oilC = Math.min(out.oilC, 84 - 4 * scale);
      if (Number.isFinite(out.vpu) && out.vpu < 0.90) out.vpu = 0.90 + (1.0 - 0.90) * Math.min(1, scale + 0.15);
      out.breakerOpen = false;
      out.outage = false;
      out.faultActive = false;
      out.faultPhase = 'relief';
      out.faultTripped = false;
      return out;
    }
    return base;
  }

  function applyMitigationToSim(sim) {
    if (!sim) return;
    sim.mitigation = mitigationFor(sim);
    const source = sim.preMitigationMetrics || sim.metrics;
    if (source) sim.metrics = overlayMitigatedMetrics(sim, source);
  }

  function applyFaultToConfig(sim, cfg) {
    const fa = sim && sim.fault;
    if (!fa || !cfg || !Array.isArray(cfg.traces)) return;
    const mit = mitigationFor(sim);
    const mode = mit ? String(mit.mode || '') : '';
    if (mode === 'flisr_restored') return;
    if (
      mode === 'hif_isolated' ||
      mode === 'harmonic_damped' ||
      mode === 'ffr_stabilized' ||
      mode === 'volt_var_boosted' ||
      mode === 'fdi_lockout'
    ) {
      cfg.traces.forEach((trace) => {
        if (!trace || !Array.isArray(trace.data)) return;
        const cat = faultCategory(trace.key, trace.unit);
        if (mode === 'hif_isolated' || mode === 'harmonic_damped') {
          if (cat === 'thd' || /THD/i.test(String(trace.key || ''))) {
            trace.data = trace.data.map((v) => Math.min(Math.abs(Number.isFinite(v) ? v : 0), 3.2));
          }
        } else if (mode === 'ffr_stabilized') {
          if (cat === 'freq' || /Freq/i.test(String(trace.key || ''))) {
            trace.data = trace.data.map(() => 49.96);
          }
        } else if (mode === 'volt_var_boosted') {
          if (cat === 'voltage') {
            trace.data = trace.data.map((v) => (Number.isFinite(v) ? v : 0) * 0.97);
          }
        }
      });
      return;
    }
    const originals = cfg.traces.map((trace) =>
      trace && Array.isArray(trace.data) ? trace.data.slice() : []
    );
    let peakCurrent = 0;
    cfg.traces.forEach((trace) => {
      if (!trace || !Array.isArray(trace.data)) return;
      if (faultCategory(trace.key, trace.unit) === 'current') {
        trace.data.forEach((v) => {
          if (Number.isFinite(v)) peakCurrent = Math.max(peakCurrent, Math.abs(v));
        });
      }
    });
    const ctx = { peakCurrent: peakCurrent || 1 };
    cfg.traces.forEach((trace) => {
      if (!trace || !Array.isArray(trace.data)) return;
      trace.data = shapeFaultTrace(sim, fa, trace.key, trace.unit, trace.data, ctx);
    });
    if (mode === 'flisr_restoring') {
      const scale = reliefScaleOf(mit);
      cfg.traces.forEach((trace, traceIndex) => {
        if (!trace || !Array.isArray(trace.data)) return;
        const orig = originals[traceIndex] || [];
        trace.data = trace.data.map((value, index) => {
          const natural = Number.isFinite(orig[index]) ? orig[index] : value;
          if (!Number.isFinite(value)) return natural;
          return value + (natural - value) * scale;
        });
      });
    }
    if (mode === 'bess_relief' || mode === 'thermal_relief') {
      const scale = reliefScaleOf(mit);
      cfg.traces.forEach((trace, traceIndex) => {
        if (!trace || !Array.isArray(trace.data)) return;
        const orig = originals[traceIndex] || [];
        trace.data = trace.data.map((value, index) => {
          const natural = Number.isFinite(orig[index]) ? orig[index] : value;
          if (!Number.isFinite(value)) return natural;
          return natural + (value - natural) * (1 - scale);
        });
      });
    }
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Industrial multi-trace SCADA graph rendering helpers
  // ───────────────────────────────────────────────────────────────────────────
  const GRAPH_HEIGHT = 216;
  const TIME_LABELS = ['-60s', '-45s', '-30s', '-15s', 'NOW'];

  function graphCanvasHeight(entry, canvas) {
    let height = 0;
    if (canvas && typeof canvas.getBoundingClientRect === 'function') {
      const rect = canvas.getBoundingClientRect();
      if (rect && Number.isFinite(rect.height) && rect.height > 0) height = rect.height;
    }
    if (!(height > 0) && entry && entry.el && typeof entry.el.getBoundingClientRect === 'function') {
      const rect = entry.el.getBoundingClientRect();
      if (rect && Number.isFinite(rect.height) && rect.height > 0) height = rect.height;
    }
    if (!(height > 0) && entry && entry.el && Number.isFinite(entry.el.clientHeight)) {
      height = entry.el.clientHeight;
    }
    if (!(height > 0) && entry && entry.el && typeof window.getComputedStyle === 'function') {
      const computed = parseFloat(window.getComputedStyle(entry.el).height || '');
      if (Number.isFinite(computed) && computed > 0) height = computed;
    }
    return Math.max(1, Math.round(height || GRAPH_HEIGHT));
  }

  function redrawCharts() {
    if (!state.sim) return;
    const theme = state.theme || document.body.dataset.theme || 'day';
    state.charts.forEach((entry) => {
      try {
        entry.render(theme);
      } catch (error) {
        console.warn('[GRIDMIND] telemetry chart failed:', entry.id, error);
      }
    });
  }

  function waveArr(sim, key, length) {
    const w = sim.waves && sim.waves[key];
    if (w && Array.isArray(w.arr) && w.arr.length) return w.arr.slice();
    return new Array(length || 60).fill(0);
  }

  function addMultiTraceGraph(sim, index, builder) {
    const el = document.createElement('section');
    el.className = 'telemetry-viz';
    el.dataset.vizId = `graph-${index}`;
    el.dataset.graphIndex = String(index);
    const canvas = document.createElement('canvas');
    canvas.className = 'telemetry-viz__canvas';
    canvas.id = `tpCanvas-graph-${index}`;
    canvas.dataset.chart = `graph-${index}`;
    canvas.dataset.graph = String(index);
    el.appendChild(canvas);
    refs.grid.appendChild(el);
    const entry = {
      id: `graph-${index}`,
      title: `Graph ${index}`,
      el,
      canvas,
      render: (theme) => {
        const pal = getPalette(theme);
        const cfg = builder(sim, pal, theme);
        applyFaultToConfig(sim, cfg);
        CHARTS.drawMultiTraceChart(canvas, {
          ...cfg,
          theme,
          height: graphCanvasHeight(entry, canvas),
          reserveLegendRight: index === 1 ? 40 : 8
        });
      }
    };
    state.charts.push(entry);
    return entry;
  }

  function buildCardsForSuite(sim) {
    refs.grid.innerHTML = '';
    state.charts = [];
    if (sim.suite === 'plant') buildPlantCards(sim);
    else if (sim.suite === 'substation') buildSubstationCards(sim);
    else if (sim.suite === 'dt') buildDtCards(sim);
    else if (sim.suite === 'der') buildDerCards(sim);
    else buildBuildingCards(sim);
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Suite A — Power Plants & 400 kV EHT Infeed Gates · 4 massive multi-trace graphs
  // ───────────────────────────────────────────────────────────────────────────
  function buildPlantCards(sim) {
    addMultiTraceGraph(sim, 1, (s, pal) => {
      const m = s.naturalMetrics || s.metrics;
      const mw = waveArr(s, 'mw');
      const q = waveArr(s, 'mvar');
      const sArr = mw.map((v, i) => Math.hypot(v, q[i]));
      const schBase =
        Array.isArray(s.schedule) && s.schedule[m.currentSlot] !== undefined
          ? s.schedule[m.currentSlot]
          : (s.ratedMW || 1000) * (s.pctBase || 0.7);
      const sch = mw.map((_, i) => schBase * (1 + 0.004 * Math.sin(i * 0.17 + s.elapsed * 0.12)));
      return {
        leftUnit: 'MW/MVA',
        rightUnit: 'MVAr',
        xLabels: TIME_LABELS,
        thresholds: [{ value: s.ratedMW, axis: 'left', color: pal.crimson, dash: [6, 4], width: 1.5, label: 'Rated MW' }],
        traces: [
          { key: 'P', data: mw, unit: 'MW', digits: 1, color: pal.primary, dash: [] },
          { key: 'S', data: sArr, unit: 'MVA', digits: 1, color: pal.emerald, dash: [] },
          { key: 'Q', data: q, unit: 'MVAr', digits: 1, color: pal.violet, axis: 'right', dash: [5, 3] },
          { key: 'Sch', data: sch, unit: 'MW', digits: 1, color: pal.amber, dash: [7, 4] }
        ]
      };
    });
    addMultiTraceGraph(sim, 2, (s, pal) => {
      const m = s.naturalMetrics || s.metrics;
      const mw = waveArr(s, 'mw');
      const q = waveArr(s, 'mvar');
      const freq = waveArr(s, 'freq');
      const util = mw.map((v) => (v / (s.ratedMW || 1)) * 100);
      const angle = mw.map((v, i) => {
        const sv = Math.max(1e-6, Math.hypot(v, q[i]));
        return (Math.acos(clamp(v / sv, 0.01, 1)) * 180) / Math.PI;
      });
      return {
        leftUnit: 'Hz',
        rightUnit: '% / °',
        xLabels: TIME_LABELS,
        bands: [{ yMin: 49.9, yMax: 50.05, axis: 'left', color: pal.emerald, alpha: 0.1 }],
        thresholds: [{ value: 50.0, axis: 'left', color: pal.slate, dash: [5, 4], width: 1.4, label: '50.00 Hz' }],
        traces: [
          { key: 'Freq', data: freq, unit: 'Hz', digits: 3, color: pal.emerald, dash: [] },
          { key: 'Util', data: util, unit: '%', digits: 1, color: pal.sky, axis: 'right', dash: [6, 4] },
          { key: 'Angle', data: angle, unit: '°', digits: 1, color: pal.amber, axis: 'right', dash: [2.5, 3] }
        ]
      };
    });
    addMultiTraceGraph(sim, 3, (s, pal) => {
      const m = s.naturalMetrics || s.metrics;
      const mw = waveArr(s, 'mw');
      const vpu = m.vpu;
      const imb = (m.imbalancePct || 0.2) / 100;
      const vR = mw.map((_, i) => clamp(vpu * (1 + imb * 0.55) + 0.0012 * Math.sin(i * 0.21 + s.elapsed * 0.11), 0.85, 1.15));
      const vY = mw.map((_, i) => clamp(vpu * (1 - imb * 0.2) + 0.0012 * Math.sin(i * 0.21 + 2.094 + s.elapsed * 0.11), 0.85, 1.15));
      const vB = mw.map((_, i) => clamp(vpu * (1 - imb * 0.35) + 0.0012 * Math.sin(i * 0.21 + 4.188 + s.elapsed * 0.11), 0.85, 1.15));
      const vMeanKv = vR.map((v, i) => ((v + vY[i] + vB[i]) / 3) * 400);
      return {
        leftUnit: 'p.u.',
        rightUnit: 'kV',
        xLabels: TIME_LABELS,
        bands: [{ yMin: 0.95, yMax: 1.05, axis: 'left', color: pal.emerald, alpha: 0.1 }],
        traces: [
          { key: 'V_R', data: vR, unit: 'p.u.', digits: 3, color: pal.crimson, dash: [] },
          { key: 'V_Y', data: vY, unit: 'p.u.', digits: 3, color: pal.amber, dash: [] },
          { key: 'V_B', data: vB, unit: 'p.u.', digits: 3, color: pal.phaseB, dash: [] },
          { key: 'V_mean', data: vMeanKv, unit: 'kV', digits: 1, color: pal.cyan, axis: 'right', dash: [5, 3] }
        ]
      };
    });
    addMultiTraceGraph(sim, 4, (s, pal) => {
      const m = s.naturalMetrics || s.metrics;
      const mw = waveArr(s, 'mw');
      const q = waveArr(s, 'mvar');
      const sArr = mw.map((v, i) => Math.hypot(v, q[i]));
      const iBase = sArr.map((v) => (v * 1000) / (Math.sqrt(3) * 400));
      const imb = (m.imbalancePct || 0.2) / 100;
      const iR = iBase.map((v, i) => v * (1 + imb * 0.55) + 0.7 * Math.sin(i * 0.19 + s.elapsed * 0.13));
      const iY = iBase.map((v, i) => v * (1 - imb * 0.2) + 0.6 * Math.sin(i * 0.19 + 2.094 + s.elapsed * 0.13));
      const iB = iBase.map((v, i) => v * (1 - imb * 0.35) + 0.6 * Math.sin(i * 0.19 + 4.188 + s.elapsed * 0.13));
      const thd = mw.map((_, i) => (i === mw.length - 1 ? m.thdV : m.thdV * (0.97 + 0.035 * Math.sin(i * 0.21 + 0.6))));
      return {
        leftUnit: 'A',
        rightUnit: '%',
        xLabels: TIME_LABELS,
        thresholds: [{ value: 1.5, axis: 'right', color: pal.crimson, dash: [5, 4], width: 1.4, label: '1.5%' }],
        traces: [
          { key: 'I_R', data: iR, unit: 'A', digits: 0, color: pal.crimson, dash: [] },
          { key: 'I_Y', data: iY, unit: 'A', digits: 0, color: pal.amber, dash: [] },
          { key: 'I_B', data: iB, unit: 'A', digits: 0, color: pal.phaseB, dash: [] },
          { key: 'THD-V', data: thd, unit: '%', digits: 2, color: pal.violet, axis: 'right', dash: [5, 3] }
        ]
      };
    });
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Suite B — Substations · 4 massive multi-trace graphs
  // ───────────────────────────────────────────────────────────────────────────
  function buildSubstationCards(sim) {
    addMultiTraceGraph(sim, 1, (s, pal) => {
      const m = s.naturalMetrics || s.metrics;
      const sW = waveArr(s, 'sMva');
      const pW = waveArr(s, 'pMw');
      const qW = sW.map((sv, i) => Math.sqrt(Math.max(0, sv * sv - pW[i] * pW[i])));
      const fc = sW.map((v, i) => v * (1.018 + 0.008 * Math.sin(i * 0.21 + 0.6 + s.elapsed * 0.08)) + 0.4);
      return {
        leftUnit: 'MVA/MW',
        rightUnit: 'MVAr',
        xLabels: TIME_LABELS,
        thresholds: [
          { value: s.ratedMva * 0.85, axis: 'left', color: pal.amber, dash: [6, 4], width: 1.4, label: 'N-1 Firm' },
          { value: s.ratedMva, axis: 'left', color: pal.crimson, dash: [6, 4], width: 1.5, label: 'Rated' }
        ],
        traces: [
          { key: 'S', data: sW, unit: 'MVA', digits: 1, color: pal.emerald, dash: [] },
          { key: 'P', data: pW, unit: 'MW', digits: 1, color: pal.primary, dash: [] },
          { key: 'Q', data: qW, unit: 'MVAr', digits: 1, color: pal.violet, axis: 'right', dash: [5, 3] },
          { key: 'M3', data: fc, unit: 'MVA', digits: 1, color: pal.amber, dash: [7, 4] }
        ]
      };
    });
    addMultiTraceGraph(sim, 2, (s, pal) => {
      const m = s.naturalMetrics || s.metrics;
      const vR = waveArr(s, 'vR');
      const vY = waveArr(s, 'vY');
      const vB = waveArr(s, 'vB');
      const tapW = vR.map((_, i) => (i === vR.length - 1 ? m.tap : m.tap + Math.round(0.55 * Math.sin(i * 0.27 + s.elapsed * 0.15))));
      return {
        leftUnit: 'p.u.',
        rightUnit: 'tap',
        xLabels: TIME_LABELS,
        bands: [{ yMin: 0.95, yMax: 1.05, axis: 'left', color: pal.emerald, alpha: 0.09 }],
        traces: [
          { key: 'V_R', data: vR, unit: 'p.u.', digits: 3, color: pal.crimson, dash: [] },
          { key: 'V_Y', data: vY, unit: 'p.u.', digits: 3, color: pal.amber, dash: [] },
          { key: 'V_B', data: vB, unit: 'p.u.', digits: 3, color: pal.phaseB, dash: [] },
          { key: 'Tap', data: tapW, unit: '', digits: 0, color: pal.violet, axis: 'right', dash: [5, 3] }
        ]
      };
    });
    addMultiTraceGraph(sim, 3, (s, pal) => {
      const m = s.naturalMetrics || s.metrics;
      const sW = waveArr(s, 'sMva');
      const iBase = sW.map((v) => (v > 0 ? (v * 1000) / (Math.sqrt(3) * s.lvKv) : 0));
      const fR = m.iMean > 1e-6 ? m.IR / m.iMean : 1;
      const fY = m.iMean > 1e-6 ? m.IY / m.iMean : 1;
      const fB = m.iMean > 1e-6 ? m.IB / m.iMean : 1;
      const iR = iBase.map((v) => v * fR);
      const iY = iBase.map((v) => v * fY);
      const iB = iBase.map((v) => v * fB);
      const iN = iR.map((r, i) => {
        const nx = r - 0.5 * (iY[i] + iB[i]);
        const ny = -0.8660254 * iY[i] + 0.8660254 * iB[i];
        return Math.hypot(nx, ny);
      });
      const h0 = m.ties && m.ties[0] ? m.ties[0].headroomA : 0;
      const flisr = iBase.map((v, i) =>
        Math.max(0, h0 * (1 - 0.06 * (v / Math.max(1, m.iMean) - 1) + 0.008 * Math.sin(i * 0.17 + 0.4)))
      );
      return {
        leftUnit: 'A',
        rightUnit: '',
        xLabels: TIME_LABELS,
        traces: [
          { key: 'I_R', data: iR, unit: 'A', digits: 0, color: pal.crimson, dash: [] },
          { key: 'I_Y', data: iY, unit: 'A', digits: 0, color: pal.amber, dash: [] },
          { key: 'I_B', data: iB, unit: 'A', digits: 0, color: pal.phaseB, dash: [] },
          { key: 'I_N', data: iN, unit: 'A', digits: 0, color: pal.cyan, dash: [2.5, 3] },
          { key: 'FLISR', data: flisr, unit: 'A', digits: 0, color: pal.emerald, dash: [6, 4] }
        ]
      };
    });
    addMultiTraceGraph(sim, 4, (s, pal) => {
      const m = s.naturalMetrics || s.metrics;
      const hs = waveArr(s, 'hotSpotC');
      const oil = waveArr(s, 'oilC');
      const ambient = hs.map((_, i) => 34 + 0.12 * Math.sin(i * 0.09 + s.elapsed * 0.08));
      const risk = hs.map((v) => clamp(((v - 55) / 40) * 100, 0, 100));
      const thd = hs.map((_, i) => (i === hs.length - 1 ? m.thdV : m.thdV * (0.97 + 0.04 * Math.sin(i * 0.19 + 0.3))));
      return {
        leftUnit: '°C',
        rightUnit: '%',
        xLabels: TIME_LABELS,
        thresholds: [{ value: 95, axis: 'left', color: pal.crimson, dash: [6, 4], width: 1.5, label: '95°C' }],
        traces: [
          { key: 'HS', data: hs, unit: '°C', digits: 1, color: pal.crimson, dash: [] },
          { key: 'Oil', data: oil, unit: '°C', digits: 1, color: pal.amber, dash: [] },
          { key: 'Amb', data: ambient, unit: '°C', digits: 1, color: pal.slate, dash: [2.5, 3] },
          { key: 'M1', data: risk, unit: '%', digits: 1, color: pal.violet, axis: 'right', dash: [5, 3] },
          { key: 'THD-V', data: thd, unit: '%', digits: 2, color: pal.cyan, axis: 'right', dash: [2.5, 3] }
        ]
      };
    });
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Suite C — Street / Ward Distribution Transformers · 4 massive multi-trace graphs
  // ───────────────────────────────────────────────────────────────────────────
  function buildDtCards(sim) {
    addMultiTraceGraph(sim, 1, (s, pal) => {
      const m = s.naturalMetrics || s.metrics;
      const sW = waveArr(s, 'sKva');
      const pW = waveArr(s, 'kw');
      const qW = sW.map((sv, i) => Math.sqrt(Math.max(0, sv * sv - pW[i] * pW[i])));
      const fc = sW.map((v, i) => v * (1.018 + 0.009 * Math.sin(i * 0.2 + 0.5 + s.elapsed * 0.08)) + 0.4);
      return {
        leftUnit: 'kVA/kW',
        rightUnit: 'kVAr',
        xLabels: TIME_LABELS,
        thresholds: [
          { value: s.kva * 0.8, axis: 'left', color: pal.amber, dash: [6, 4], width: 1.4, label: '80%' },
          { value: s.kva, axis: 'left', color: pal.crimson, dash: [6, 4], width: 1.5, label: '100%' }
        ],
        traces: [
          { key: 'S', data: sW, unit: 'kVA', digits: 1, color: pal.emerald, dash: [] },
          { key: 'P', data: pW, unit: 'kW', digits: 1, color: pal.primary, dash: [] },
          { key: 'Q', data: qW, unit: 'kVAr', digits: 1, color: pal.violet, axis: 'right', dash: [5, 3] },
          { key: 'M3', data: fc, unit: 'kVA', digits: 1, color: pal.amber, dash: [7, 4] }
        ]
      };
    });
    addMultiTraceGraph(sim, 2, (s, pal) => {
      const m = s.naturalMetrics || s.metrics;
      const vllW = waveArr(s, 'vll');
      const fV = Array.isArray(m.fV) ? m.fV : [1, 1, 1];
      const vR = vllW.map((v, i) => v * fV[0] + 0.35 * Math.sin(i * 0.21 + s.elapsed * 0.12));
      const vY = vllW.map((v, i) => v * fV[1] + 0.32 * Math.sin(i * 0.21 + 2.094 + s.elapsed * 0.12));
      const vB = vllW.map((v, i) => v * fV[2] + 0.32 * Math.sin(i * 0.21 + 4.188 + s.elapsed * 0.12));
      const mean = vR.map((v, i) => (v + vY[i] + vB[i]) / 3);
      const lower = mean.map((v) => v * 0.985);
      const upper = mean.map((v) => v * 1.015);
      return {
        leftUnit: 'V',
        rightUnit: '',
        xLabels: TIME_LABELS,
        bands: [
          { yMin: 390, yMax: 440, axis: 'left', color: pal.emerald, alpha: 0.09 },
          { lower, upper, axis: 'left', color: pal.primary, alpha: 0.1 }
        ],
        traces: [
          { key: 'V_R', data: vR, unit: 'V', digits: 1, color: pal.crimson, dash: [] },
          { key: 'V_Y', data: vY, unit: 'V', digits: 1, color: pal.amber, dash: [] },
          { key: 'V_B', data: vB, unit: 'V', digits: 1, color: pal.phaseB, dash: [] }
        ]
      };
    });
    addMultiTraceGraph(sim, 3, (s, pal) => {
      const m = s.naturalMetrics || s.metrics;
      const sW = waveArr(s, 'sKva');
      const vllW = waveArr(s, 'vll');
      const iBase = sW.map((v, i) => (v > 0 ? (v * 1000) / (Math.sqrt(3) * Math.max(100, vllW[i])) : 0));
      const fR = m.iMean > 1e-6 ? m.IR / m.iMean : 1;
      const fY = m.iMean > 1e-6 ? m.IY / m.iMean : 1;
      const fB = m.iMean > 1e-6 ? m.IB / m.iMean : 1;
      const iR = iBase.map((v) => v * fR);
      const iY = iBase.map((v) => v * fY);
      const iB = iBase.map((v) => v * fB);
      const iN = iR.map((r, i) => {
        const nx = r - 0.5 * (iY[i] + iB[i]);
        const ny = -0.8660254 * iY[i] + 0.8660254 * iB[i];
        return Math.hypot(nx, ny);
      });
      const unbal = iR.map((_, i) => m.unbPct * (1 + 0.05 * Math.sin(i * 0.23 + 0.4)));
      return {
        leftUnit: 'A',
        rightUnit: '%',
        xLabels: TIME_LABELS,
        traces: [
          { key: 'I_R', data: iR, unit: 'A', digits: 1, color: pal.crimson, dash: [] },
          { key: 'I_Y', data: iY, unit: 'A', digits: 1, color: pal.amber, dash: [] },
          { key: 'I_B', data: iB, unit: 'A', digits: 1, color: pal.phaseB, dash: [] },
          { key: 'I_N', data: iN, unit: 'A', digits: 1, color: pal.cyan, dash: [2.5, 3] },
          { key: 'Unbal', data: unbal, unit: '%', digits: 1, color: pal.violet, axis: 'right', dash: [5, 3] }
        ]
      };
    });
    addMultiTraceGraph(sim, 4, (s, pal) => {
      const m = s.naturalMetrics || s.metrics;
      const hs = waveArr(s, 'hotSpotC');
      const oil = waveArr(s, 'oilC');
      const tech = hs.map((_, i) => m.techLoss + 0.04 * Math.sin(i * 0.13 + 0.3));
      const ntl = hs.map((_, i) => m.ntlLoss + 0.05 * Math.sin(i * 0.17 + 0.8));
      return {
        leftUnit: '°C',
        rightUnit: '%',
        xLabels: TIME_LABELS,
        thresholds: [{ value: 90, axis: 'left', color: pal.crimson, dash: [6, 4], width: 1.5, label: '90°C' }],
        traces: [
          { key: 'Winding', data: hs, unit: '°C', digits: 1, color: pal.crimson, dash: [] },
          { key: 'Top-Oil', data: oil, unit: '°C', digits: 1, color: pal.amber, dash: [] },
          { key: 'Tech', data: tech, unit: '%', digits: 2, color: pal.teal, axis: 'right', dash: [5, 3] },
          { key: 'NTL', data: ntl, unit: '%', digits: 2, color: pal.violet, axis: 'right', dash: [2.5, 3] }
        ]
      };
    });
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Suite D — Solar / Wind / BESS DER · 4 massive multi-trace graphs
  // ───────────────────────────────────────────────────────────────────────────
  function buildDerCards(sim) {
    addMultiTraceGraph(sim, 1, (s, pal) => {
      const m = s.naturalMetrics || s.metrics;
      const pW = waveArr(s, 'powerMw');
      const m3 = s.isBess
        ? pW.map((_, i) => (Number.isFinite(s.dispatchBase) ? s.dispatchBase : m.powerMw) + 0.03 * s.ratedMw * Math.sin(i * 0.12 + 0.3))
        : waveArr(s, 'forecastMw');
      const pf = clamp(m.pf || 0.98, 0.8, 1);
      const qW = pW.map((v) => -Math.tan(Math.acos(pf)) * Math.abs(v) * 0.65);
      const curtail = pW.map(() => 0);
      return {
        leftUnit: 'MW',
        rightUnit: 'MVAr',
        xLabels: TIME_LABELS,
        traces: [
          { key: 'P', data: pW, unit: 'MW', digits: 2, color: pal.emerald, dash: [] },
          { key: 'M3', data: m3, unit: 'MW', digits: 2, color: pal.violet, dash: [7, 4] },
          { key: 'Q', data: qW, unit: 'MVAr', digits: 2, color: pal.sky, axis: 'right', dash: [5, 3] },
          { key: 'Curtail', data: curtail, unit: 'MW', digits: 2, color: pal.amber, dash: [2.5, 3] }
        ]
      };
    });
    addMultiTraceGraph(sim, 2, (s, pal) => {
      const m = s.naturalMetrics || s.metrics;
      const pW = waveArr(s, 'powerMw');
      const socArr = s.isBess
        ? waveArr(s, 'socPct')
        : pW.map((_, i) =>
            i === pW.length - 1 ? m.envPct : clamp(m.envPct * (1 + 0.02 * Math.sin(i * 0.19 + 0.7)), 0, 100)
          );
      const effArr = pW.map((_, i) =>
        i === pW.length - 1
          ? m.efficiency
          : clamp(m.efficiency + 0.35 * Math.sin(i * 0.11 + 0.3) - 0.15 * Math.sin(i * 0.27), 88, 100)
      );
      const headroom = socArr.map((v) => Math.max(0, (s.isBess ? 90 : 100) - v));
      return {
        leftUnit: '%',
        rightUnit: '',
        xLabels: TIME_LABELS,
        thresholds: [
          { value: 20, axis: 'left', color: pal.crimson, dash: [5, 4], width: 1.4, label: 'Reserve 20%' },
          { value: 90, axis: 'left', color: pal.amber, dash: [5, 4], width: 1.4, label: 'Cap 90%' }
        ],
        traces: [
          { key: s.isBess ? 'SoC' : 'Res', data: socArr, unit: '%', digits: 1, color: pal.emerald, dash: [] },
          { key: 'Eff', data: effArr, unit: '%', digits: 1, color: pal.primary, dash: [] },
          { key: 'Headroom', data: headroom, unit: '%', digits: 1, color: pal.amber, dash: [5, 3] }
        ]
      };
    });
    addMultiTraceGraph(sim, 3, (s, pal) => {
      const m = s.naturalMetrics || s.metrics;
      const pW = waveArr(s, 'powerMw');
      const vpu = m.vpu;
      const vR = pW.map((_, i) => clamp(vpu * 1.001 + 0.0012 * Math.sin(i * 0.21 + s.elapsed * 0.11), 0.85, 1.15));
      const vY = pW.map((_, i) => clamp(vpu * 0.998 + 0.0012 * Math.sin(i * 0.21 + 2.094 + s.elapsed * 0.11), 0.85, 1.15));
      const vB = pW.map((_, i) => clamp(vpu * 1.0 + 0.0012 * Math.sin(i * 0.21 + 4.188 + s.elapsed * 0.11), 0.85, 1.15));
      return {
        leftUnit: 'p.u.',
        rightUnit: '',
        xLabels: TIME_LABELS,
        bands: [{ yMin: 0.95, yMax: 1.05, axis: 'left', color: pal.emerald, alpha: 0.09 }],
        traces: [
          { key: 'V_R', data: vR, unit: 'p.u.', digits: 3, color: pal.crimson, dash: [] },
          { key: 'V_Y', data: vY, unit: 'p.u.', digits: 3, color: pal.amber, dash: [] },
          { key: 'V_B', data: vB, unit: 'p.u.', digits: 3, color: pal.phaseB, dash: [] }
        ]
      };
    });
    addMultiTraceGraph(sim, 4, (s, pal) => {
      const m = s.naturalMetrics || s.metrics;
      const pW = waveArr(s, 'powerMw');
      const pf = clamp(m.pf || 0.98, 0.8, 1);
      const qW = pW.map((v) => -Math.tan(Math.acos(pf)) * Math.abs(v) * 0.65);
      const sArr = pW.map((v, i) => Math.hypot(v, qW[i]));
      const iBase = sArr.map((v) => (v * 1000) / (Math.sqrt(3) * Math.max(1, s.pccKv)));
      const iR = iBase.map((v, i) => v * 1.004 + 0.4 * Math.sin(i * 0.19 + s.elapsed * 0.1));
      const iY = iBase.map((v, i) => v * 0.998 + 0.35 * Math.sin(i * 0.19 + 2.094 + s.elapsed * 0.1));
      const iB = iBase.map((v, i) => v * 1.002 + 0.35 * Math.sin(i * 0.19 + 4.188 + s.elapsed * 0.1));
      const thd = pW.map((_, i) => (i === pW.length - 1 ? m.thdI : m.thdI * (0.96 + 0.04 * Math.sin(i * 0.18 + 0.5))));
      return {
        leftUnit: 'A',
        rightUnit: '%',
        xLabels: TIME_LABELS,
        thresholds: [{ value: 3.0, axis: 'right', color: pal.crimson, dash: [5, 4], width: 1.4, label: '3.0%' }],
        traces: [
          { key: 'I_R', data: iR, unit: 'A', digits: 1, color: pal.crimson, dash: [] },
          { key: 'I_Y', data: iY, unit: 'A', digits: 1, color: pal.amber, dash: [] },
          { key: 'I_B', data: iB, unit: 'A', digits: 1, color: pal.phaseB, dash: [] },
          { key: 'THD-I', data: thd, unit: '%', digits: 2, color: pal.violet, axis: 'right', dash: [5, 3] }
        ]
      };
    });
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Suite E — Individual Home / Office / Building · 4 massive multi-trace graphs
  // ───────────────────────────────────────────────────────────────────────────
  function buildBuildingCards(sim) {
    addMultiTraceGraph(sim, 1, (s, pal) => {
      const m = s.naturalMetrics || s.metrics;
      const total = waveArr(s, 'kw');
      const hvacItem = Array.isArray(s.endUse) ? s.endUse.find((it) => /HVAC|Chill|Air/i.test(it.label || '')) : null;
      const hvacShare = hvacItem ? hvacItem.value / 100 : 0.46;
      const hvac = total.map((v, i) => Math.max(0, v * hvacShare * (1 + 0.035 * Math.sin(i * 0.25 + 0.4 + s.elapsed * 0.08))));
      const base = total.map((v, i) => Math.max(0.02, v - hvac[i]));
      const ref = total.map((_, i) => Math.max(0.05, s.baseLoadKw * (0.97 + 0.06 * Math.sin(i * 0.14 + 0.6))));
      return {
        leftUnit: 'kW',
        rightUnit: '',
        xLabels: TIME_LABELS,
        thresholds: [{ value: s.sanctionedKw, axis: 'left', color: pal.crimson, dash: [6, 4], width: 1.5, label: 'Sanctioned' }],
        traces: [
          { key: 'Total', data: total, unit: 'kW', digits: 2, color: pal.primary, dash: [] },
          { key: 'HVAC', data: hvac, unit: 'kW', digits: 2, color: pal.amber, dash: [] },
          { key: 'Base', data: base, unit: 'kW', digits: 2, color: pal.emerald, dash: [] },
          { key: 'Ref', data: ref, unit: 'kW', digits: 2, color: pal.violet, dash: [6, 4] }
        ]
      };
    });
    addMultiTraceGraph(sim, 2, (s, pal) => {
      const m = s.naturalMetrics || s.metrics;
      const vlnW = waveArr(s, 'voltLn');
      const confPct = s.metered ? 0.2 : 1.5;
      const lower = vlnW.map((v) => v * (1 - confPct / 100));
      const upper = vlnW.map((v) => v * (1 + confPct / 100));
      let traces;
      if (s.singlePhase) {
        traces = [
          { key: 'V_LN', data: vlnW, unit: 'V', digits: 1, color: pal.primary, dash: [] },
          { key: 'V_Hi', data: upper, unit: 'V', digits: 1, color: pal.emerald, dash: [2.5, 3] },
          { key: 'V_Lo', data: lower, unit: 'V', digits: 1, color: pal.violet, dash: [2.5, 3] }
        ];
      } else {
        const vR = vlnW.map((v, i) => v * (1.003 + 0.0018 * Math.sin(i * 0.21 + 0.4)));
        const vY = vlnW.map((v, i) => v * (0.997 + 0.0018 * Math.sin(i * 0.21 + 2.094)));
        const vB = vlnW.map((v, i) => v * (1.001 + 0.0018 * Math.sin(i * 0.21 + 4.188)));
        traces = [
          { key: 'V_LN', data: vlnW, unit: 'V', digits: 1, color: pal.primary, dash: [] },
          { key: 'V_R', data: vR, unit: 'V', digits: 1, color: pal.crimson, dash: [] },
          { key: 'V_Y', data: vY, unit: 'V', digits: 1, color: pal.amber, dash: [] },
          { key: 'V_B', data: vB, unit: 'V', digits: 1, color: pal.phaseB, dash: [] }
        ];
      }
      return {
        leftUnit: 'V',
        rightUnit: '',
        xLabels: TIME_LABELS,
        bands: [
          { yMin: 216, yMax: 244, axis: 'left', color: pal.emerald, alpha: 0.08 },
          { lower, upper, axis: 'left', color: s.metered ? pal.emerald : pal.primary, alpha: 0.14 }
        ],
        traces
      };
    });
    addMultiTraceGraph(sim, 3, (s, pal) => {
      const m = s.naturalMetrics || s.metrics;
      const kwW = waveArr(s, 'kw');
      const vlnW = waveArr(s, 'voltLn');
      const pfArr = kwW.map((_, i) =>
        i === kwW.length - 1 ? m.pf : clamp(m.pf + 0.007 * Math.sin(i * 0.17 + 0.5), 0.8, 0.999)
      );
      const iArr = kwW.map((v, i) => {
        const kw = Math.max(0, v);
        const vln = Math.max(50, vlnW[i]);
        const pf = Math.max(0.5, pfArr[i]);
        return s.singlePhase ? (kw * 1000) / (vln * pf) : (kw * 1000) / (3 * vln * pf);
      });
      const thdArr = kwW.map((_, i) =>
        i === kwW.length - 1 ? m.thdI : Math.max(0, m.thdI * (0.96 + 0.05 * Math.sin(i * 0.19 + 0.7)))
      );
      return {
        leftUnit: 'A',
        rightUnit: 'cosφ / %',
        xLabels: TIME_LABELS,
        traces: [
          { key: 'I_load', data: iArr, unit: 'A', digits: 2, color: pal.emerald, dash: [] },
          { key: 'PF', data: pfArr, unit: '', digits: 3, color: pal.amber, axis: 'right', dash: [5, 3] },
          { key: 'THD-I', data: thdArr, unit: '%', digits: 2, color: pal.crimson, axis: 'right', dash: [2.5, 3] }
        ]
      };
    });
    addMultiTraceGraph(sim, 4, (s, pal) => {
      const m = s.naturalMetrics || s.metrics;
      const hours = 24;
      const cur = clamp(Math.round(Number.isFinite(m.currentHour) ? m.currentHour : 0), 0, 23);
      const actual = new Array(hours);
      const forecast = new Array(hours);
      const baseline = new Array(hours);
      const profile = Array.isArray(s.profileNorm24) ? s.profileNorm24 : new Array(hours).fill(1);
      for (let h = 0; h < hours; h += 1) {
        const base = s.baseLoadKw * (profile[h] || 1);
        actual[h] = h === cur ? m.liveKw : Math.max(0.05, base * (0.93 + 0.07 * Math.sin(h * 1.3 + 0.5)));
        forecast[h] = Math.max(0.05, base * (1.04 + 0.025 * Math.sin(h * 1.1 + 0.4) + 0.006 * Math.sin(s.elapsed * 0.6 + h)));
        baseline[h] = Math.max(0.05, s.baseLoadKw * 0.22 * (1 + 0.04 * Math.sin(h * 0.5)));
      }
      return {
        leftUnit: 'kW',
        rightUnit: '',
        xLabels: ['00', '06', '12', '18', '24h'],
        legendIndex: cur,
        timeMode: 'hours',
        markerIndex: cur,
        markerColor: pal.crimson,
        shadeX: [{ from: 18 / 23, to: 22 / 23, color: pal.amber, alpha: 0.16 }],
        traces: [
          { key: 'Actual', data: actual, unit: 'kW', digits: 2, color: pal.primary, dash: [] },
          { key: 'Fcst', data: forecast, unit: 'kW', digits: 2, color: pal.violet, dash: [6, 4] },
          { key: 'Base', data: baseline, unit: 'kW', digits: 2, color: pal.emerald, dash: [2.5, 3] }
        ]
      };
    });
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Tick lifecycle
  // ───────────────────────────────────────────────────────────────────────────
  function startTicker() {
    if (!state.open || !state.sim || state.paused || document.hidden) return;
    if (state.tickTimer) return;
    state.tickTimer = window.setInterval(liveTick, 1000);
  }

  function stopTicker() {
    if (state.tickTimer) {
      window.clearInterval(state.tickTimer);
      state.tickTimer = null;
    }
  }

  function liveTick() {
    if (!state.open || !state.sim || state.paused || document.hidden) return;
    state.tickCount += 1;
    state.sim.tick();
    state.lastMetrics = { ...state.sim.metrics };
    redrawCharts();
  }

  function setMobileExpanded(expanded) {
    const next = Boolean(expanded) && state.open && isMobileViewport();
    state.mobileExpanded = next;
    if (panelEl) panelEl.classList.toggle('is-mobile-expanded', next);
    if (document.body) document.body.classList.toggle('mobile-telemetry-expanded', next);
    syncDockGraphsToggle();
    if (next) {
      const mapApi = window.GRIDMIND_MAP;
      if (mapApi && typeof mapApi.setSidebarCollapsed === 'function') {
        try {
          mapApi.setSidebarCollapsed(true);
        } catch (error) {
          console.warn('[GRIDMIND] sidebar collapse failed', error);
        }
      }
      redrawCharts();
      window.requestAnimationFrame(() => {
        if (!state.open || !state.mobileExpanded) return;
        redrawCharts();
        window.requestAnimationFrame(() => {
          if (state.open && state.mobileExpanded) redrawCharts();
        });
      });
    } else if (state.open) {
      scheduleRedraw();
    }
    return next;
  }

  function collapseMobileSheet() {
    return setMobileExpanded(false);
  }

  function toggleMobileSheet() {
    return setMobileExpanded(!state.mobileExpanded);
  }

  function syncResponsiveState() {
    if (!isMobileViewport() || !state.open) {
      state.mobileExpanded = false;
      if (panelEl) panelEl.classList.remove('is-mobile-expanded');
      if (document.body) document.body.classList.remove('mobile-telemetry-expanded');
    }
    syncDockGraphsToggle();
    if (state.open) scheduleRedraw();
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Public open / close / controls
  // ───────────────────────────────────────────────────────────────────────────
  function open(selection) {
    if (!panelEl || !refs) return false;
    const info = resolveSelection(selection);
    if (!info) return false;
    stopTicker();
    const sim = createSimFor(info);
    state.active = { ...info, suite: sim.suite };
    state.sim = sim;
    state.open = true;
    state.paused = false;
    state.tab = 'all';
    state.tickCount = 0;
    state.theme = document.body.dataset.theme || state.theme || 'day';
    state.lastMetrics = { ...sim.metrics };
    state.mobileExpanded = false;
    panelEl.classList.remove('is-mobile-expanded');
    document.body.classList.remove('mobile-telemetry-expanded');
    panelEl.classList.add('is-open');
    panelEl.setAttribute('aria-hidden', 'false');
    panelEl.dataset.open = 'true';
    panelEl.dataset.suite = sim.suite;
    panelEl.dataset.assetId = sim.id;
    panelEl.dataset.metered = sim.metered ? 'true' : 'false';
    panelEl.dataset.kind = String(sim.subject.kind || sim.suite);
    document.body.classList.add('telemetry-open');
    const mapApi = window.GRIDMIND_MAP;
    if (mapApi && typeof mapApi.syncTelemetryPadding === 'function') {
      try {
        mapApi.syncTelemetryPadding(true);
      } catch (error) {
        console.warn('[GRIDMIND] telemetry map padding sync failed', error);
      }
    }
    syncDockGraphsToggle();
    if (CHARTS.resetHoverSync) CHARTS.resetHoverSync();
    buildCardsForSuite(sim);
    if (refs.body) {
      refs.body.scrollTop = 0;
      refs.body.scrollLeft = 0;
    }
    redrawCharts();
    window.requestAnimationFrame(() => {
      if (state.open) redrawCharts();
    });
    startTicker();
    return true;
  }

  function close() {
    stopTicker();
    if (CHARTS.resetHoverSync) CHARTS.resetHoverSync();
    state.open = false;
    state.paused = false;
    state.tab = 'all';
    state.active = null;
    state.sim = null;
    state.mobileExpanded = false;
    if (panelEl) {
      panelEl.classList.remove('is-open');
      panelEl.classList.remove('is-mobile-expanded');
      panelEl.setAttribute('aria-hidden', 'true');
      panelEl.dataset.open = 'false';
    }
    document.body.classList.remove('telemetry-open');
    document.body.classList.remove('mobile-telemetry-expanded');
    const mapApi = window.GRIDMIND_MAP;
    if (mapApi && typeof mapApi.syncTelemetryPadding === 'function') {
      try {
        mapApi.syncTelemetryPadding(false);
      } catch (error) {
        console.warn('[GRIDMIND] telemetry map padding restore failed', error);
      }
    }
    syncDockGraphsToggle();
    if (refs) refs.grid.innerHTML = '';
    state.charts = [];
    const chaos = window.GRIDMIND_CHAOS;
    if (chaos && typeof chaos.closeDock === 'function') {
      try {
        chaos.closeDock();
      } catch (error) {
        console.warn('[GRIDMIND] destruction dock close failed', error);
      }
    }
    return true;
  }

  function setPaused(paused) {
    state.paused = Boolean(paused);
    if (state.open) {
      if (state.paused) stopTicker();
      else startTicker();
    }
    return state.paused;
  }

  function setTab(tabId) {
    if (!['all', 'waveforms', 'diagrams', 'bars', 'ai'].includes(tabId)) return false;
    state.tab = tabId;
    return true;
  }

  function setTheme(theme) {
    if (!['day', 'cad', 'night'].includes(theme)) return false;
    state.theme = theme;
    if (panelEl) panelEl.dataset.theme = theme;
    if (state.open) {
      redrawCharts();
      window.requestAnimationFrame(() => {
        if (state.open) redrawCharts();
      });
    }
    return true;
  }

  function getActiveAsset() {
    if (!state.open || !state.sim || !state.active) return null;
    const sim = state.sim;
    const sub = sim.subject;
    return {
      id: sim.id,
      name: sim.name,
      category: sub.kind || sub.category || state.active.type || 'asset',
      suite: sim.suite,
      zone: sim.zone,
      metered: sim.metered
    };
  }

  function getPanelSummary() {
    const titles = state.charts.map((c) => c.title);
    return {
      open: state.open,
      suite: state.sim ? state.sim.suite : null,
      tab: state.tab,
      paused: state.paused,
      canvasCount: panelEl ? panelEl.querySelectorAll('canvas').length : 0,
      svgCount: panelEl ? panelEl.querySelectorAll('svg').length : 0,
      cardTitles: titles,
      visibleCardTitles: titles,
      latestMetrics: state.sim ? { ...state.sim.metrics } : state.lastMetrics ? { ...state.lastMetrics } : null,
      tickCount: state.tickCount,
      activeAsset: getActiveAsset(),
      theme: state.theme
    };
  }

  function setOverride(assetId, overrides) {
    if (!assetId || !overrides || typeof overrides !== 'object') return false;
    const id = String(assetId);
    const previous = state.overrides.get(id) || {};
    const merged = { ...previous, ...overrides };
    if (previous.fault && overrides.fault && typeof overrides.fault === 'object') {
      merged.fault = { ...previous.fault, ...overrides.fault };
    }
    if (previous.phaseCurrentScale && overrides.phaseCurrentScale) {
      merged.phaseCurrentScale = { ...previous.phaseCurrentScale, ...overrides.phaseCurrentScale };
    }
    state.overrides.set(id, merged);
    if (state.sim && state.sim.id === id) {
      state.sim.refresh(false);
      state.lastMetrics = { ...state.sim.metrics };
      redrawCharts();
    }
    return true;
  }

  function clearOverrides(assetId) {
    if (assetId) state.overrides.delete(String(assetId));
    else state.overrides.clear();
    if (state.sim && (assetId === undefined || String(assetId) === state.sim.id)) {
      state.sim.refresh(false);
      state.lastMetrics = { ...state.sim.metrics };
      redrawCharts();
    }
    return true;
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Clean numerical snapshot & mitigation overlay hooks (no disturbance labels)
  // ───────────────────────────────────────────────────────────────────────────
  function finiteOr(values, fallback) {
    for (let i = 0; i < values.length; i += 1) {
      const v = values[i];
      if (Number.isFinite(v)) return v;
    }
    return fallback;
  }

  function waveSlice(sim, key, mapFn, limit) {
    const w = sim && sim.waves ? sim.waves[key] : null;
    const arr = w && Array.isArray(w.arr) ? w.arr.slice(-(limit || 12)) : [];
    const out = [];
    arr.forEach((v) => {
      if (!Number.isFinite(v)) return;
      const mapped = mapFn ? mapFn(v) : v;
      if (Number.isFinite(mapped)) out.push(Math.round(mapped * 1e6) / 1e6);
    });
    return out;
  }

  function nearestTieCandidates(coordinates) {
    const dist = window.GRIDMIND_CHENNAI_DISTRIBUTION;
    const ties = dist && dist.ties && Array.isArray(dist.ties.features) ? dist.ties.features : [];
    const ids = [];
    const seen = new Set();
    if (Array.isArray(coordinates) && coordinates.length >= 2) {
      const lng = Number(coordinates[0]);
      const lat = Number(coordinates[1]);
      const scored = [];
      ties.forEach((feature) => {
        const props = feature && feature.properties ? feature.properties : {};
        const id = String(props.id || props.assetId || '');
        if (!/^TIE-\d{1,2}$/.test(id)) return;
        const geom = feature.geometry && feature.geometry.coordinates;
        const tx = Array.isArray(geom) ? Number(geom[0]) : Number(props.lng);
        const ty = Array.isArray(geom) ? Number(geom[1]) : Number(props.lat);
        if (!Number.isFinite(tx) || !Number.isFinite(ty)) return;
        const dx = (tx - lng) * Math.cos((lat * Math.PI) / 180);
        const dy = ty - lat;
        scored.push({ id, d: dx * dx + dy * dy });
      });
      scored.sort((a, b) => (a.d - b.d) || a.id.localeCompare(b.id));
      scored.slice(0, 2).forEach((item) => {
        if (!seen.has(item.id)) { seen.add(item.id); ids.push(item.id); }
      });
    }
    if (!ids.length) {
      ties.forEach((feature) => {
        const props = feature && feature.properties ? feature.properties : {};
        const id = String(props.id || props.assetId || '');
        if (/^TIE-\d{1,2}$/.test(id) && !seen.has(id) && ids.length < 2) {
          seen.add(id);
          ids.push(id);
        }
      });
    }
    return ids.length ? ids : ['TIE-04', 'TIE-11'];
  }

  function buildNumericalSnapshot(sim) {
    if (!sim) return null;
    const raw = { ...(sim.preMitigationMetrics || sim.metrics || {}) };
    const m = overlayMitigatedMetrics(sim, raw);
    const suite = sim.suite;
    const pf = clamp(finiteOr([m.pf, 0.95], 0.95), 0.1, 1);
    const vR = finiteOr([m.vR, m.vpu, m.voltagePu], 1.0);
    const vY = finiteOr([m.vY, m.vpu, m.voltagePu], vR);
    const vB = finiteOr([m.vB, m.vpu, m.voltagePu], vR);
    const vPu = finiteOr([m.vpu, m.voltagePu, (vR + vY + vB) / 3, m.vln ? m.vln / 230 : null], 1.0);
    const iR = finiteOr([m.IR, m.currentA, m.iMean], 0);
    const iY = finiteOr([m.IY, m.currentA, m.iMean], iR);
    const iB = finiteOr([m.IB, m.currentA, m.iMean], iR);
    const iN = finiteOr([m.IN], 0);
    const sMva = finiteOr(
      [m.sMva, m.S, Number.isFinite(m.sKva) ? m.sKva / 1000 : null,
        Number.isFinite(m.liveKw) ? m.liveKw / 1000 / Math.max(0.5, pf) : null],
      0
    );
    const pMw = finiteOr(
      [m.pMw, m.mw, m.powerMw, m.powerMw !== undefined ? Math.abs(m.powerMw) : null,
        Number.isFinite(m.pKw) ? m.pKw / 1000 : null,
        Number.isFinite(m.liveKw) ? m.liveKw / 1000 : null,
        Number.isFinite(m.kw) ? m.kw / 1000 : null,
        sMva * pf],
      0
    );
    const qMvar = finiteOr(
      [m.qMvar, m.mvar, Number.isFinite(m.qKvar) ? m.qKvar / 1000 : null],
      Math.sqrt(Math.max(0, sMva * sMva - pMw * pMw))
    );
    const ratedMva = finiteOr(
      [sim.ratedMva, sim.ratedMW, sim.ratedMw,
        Number.isFinite(sim.kva) ? sim.kva / 1000 : null,
        Number.isFinite(sim.sanctionedKw) ? sim.sanctionedKw / 1000 / Math.max(0.5, pf) : null],
      Math.max(0.05, sMva || 1)
    );
    let nominalKv = 11.0;
    if (suite === 'substation') {
      nominalKv = finiteOr([sim.lvKv, sim.hvKv], 11.0);
    } else if (suite === 'plant') {
      nominalKv = 400;
    } else if (suite === 'dt') {
      nominalKv = 0.415;
    } else if (suite === 'der') {
      nominalKv = finiteOr([sim.pccKv], 33.0);
    } else if (suite === 'building') {
      nominalKv = 0.23;
    } else {
      nominalKv = finiteOr([sim.lvKv, sim.hvKv, sim.pccKv], 11.0);
    }
    const loadingPct = finiteOr(
      [m.loadPct, m.pct, m.dispatchPct, ratedMva > 0 ? (sMva / ratedMva) * 100 : null],
      0
    );
    const hotspot = finiteOr([m.hotSpotC, m.hotspotC], null);
    const oil = finiteOr([m.oilC], null);
    const thdV = finiteOr([m.thdV, 0], 0);
    const thdI = finiteOr([m.thdI, 0], 0);
    const imbalance = finiteOr([m.imbalancePct, m.imbPct, m.unbPct, 0], 0);
    const techLoss = finiteOr([m.techLoss], null);
    const rawOverride = typeof sim.overrides === 'function' ? (sim.overrides() || {}) : {};
    const explicitNtl = Number.isFinite(Number(rawOverride.ntlPct)) ? Number(rawOverride.ntlPct) : null;
    const ntlPct = finiteOr([explicitNtl, m.ntlLoss], null);
    const soc = finiteOr([m.socPct, sim.soc], null);
    const currentBaseKv = nominalKv;
    const ratedCurrentA = (() => {
      if (!(ratedMva > 0) || !(nominalKv > 0)) return null;
      if (suite === 'building') {
        return sim.singlePhase
          ? (ratedMva * 1000) / nominalKv
          : (ratedMva * 1000) / (Math.sqrt(3) * 0.415);
      }
      return (ratedMva * 1000) / (Math.sqrt(3) * nominalKv);
    })();
    const derMw = suite === 'der'
      ? finiteOr([m.absPowerMw, Number.isFinite(m.powerMw) ? Math.abs(m.powerMw) : null], 0)
      : null;
    const curtailMw = finiteOr([m.curtailMw, m.curtailmentMw], null);
    const activeMit = mitigationFor(sim);
    const activeMitMode = activeMit ? String(activeMit.mode || '') : '';
    const restoredByMitigation =
      activeMitMode === 'flisr_restored' ||
      activeMitMode === 'bess_relief' ||
      activeMitMode === 'thermal_relief' ||
      activeMitMode === 'hif_isolated' ||
      activeMitMode === 'harmonic_damped' ||
      activeMitMode === 'ffr_stabilized' ||
      activeMitMode === 'volt_var_boosted' ||
      activeMitMode === 'fdi_lockout';
    const breakerOpen = restoredByMitigation
      ? false
      : Boolean(m.breakerOpen || m.outage || (sim.fault && sim.fault.tripped));
    const metrics = {
      v_pu: vPu,
      v_r_pu: vR,
      v_y_pu: vY,
      v_b_pu: vB,
      i_r_a: Math.max(0, iR),
      i_y_a: Math.max(0, iY),
      i_b_a: Math.max(0, iB),
      i_n_a: Math.max(0, iN),
      p_mw: pMw,
      q_mvar: qMvar,
      s_mva: sMva,
      loading_pct: loadingPct,
      pf,
      freq_hz: finiteOr([m.frequencyHz, m.freq, 50], 50),
      thd_v_pct: thdV,
      thd_i_pct: thdI,
      imbalance_pct: imbalance,
      ambient_c: T_AMB,
      tap_pos: finiteOr([m.tap, 0], 0),
      breaker_open: breakerOpen
    };
    if (Number.isFinite(hotspot)) metrics.hotspot_c = hotspot;
    if (Number.isFinite(oil)) metrics.oil_c = oil;
    if (Number.isFinite(techLoss)) metrics.tech_loss_pct = techLoss;
    if (Number.isFinite(ntlPct)) metrics.ntl_pct = ntlPct;
    if (Number.isFinite(currentBaseKv) && currentBaseKv > 0) metrics.current_base_kv = currentBaseKv;
    if (Number.isFinite(ratedCurrentA) && ratedCurrentA > 0) metrics.rated_current_a = ratedCurrentA;
    if (Number.isFinite(soc)) metrics.soc_pct = soc;
    if (Number.isFinite(derMw)) metrics.der_output_mw = derMw;
    if (Number.isFinite(curtailMw)) metrics.curtailment_mw = curtailMw;

    const topo = TOPO();
    let downstreamNodes = 0;
    let downstreamEdges = 0;
    let downstreamHomes = 0;
    if (topo && typeof topo.getDownstreamSubgraph === 'function') {
      try {
        const sub = topo.getDownstreamSubgraph(sim.id);
        if (sub) {
          downstreamNodes = Array.isArray(sub.nodeIds) ? sub.nodeIds.length : 0;
          downstreamEdges = Array.isArray(sub.edgeIds) ? sub.edgeIds.length : 0;
        }
      } catch (e) {
        downstreamNodes = 0;
        downstreamEdges = 0;
      }
    }
    const connector = CONNECTOR();
    if (connector && typeof connector.getBuildingsForStreetDt === 'function' && suite === 'dt') {
      try {
        const homes = connector.getBuildingsForStreetDt(sim.id);
        downstreamHomes = Array.isArray(homes) ? homes.length : 0;
      } catch (e) {
        downstreamHomes = 0;
      }
    }
    if (!downstreamHomes && Number.isFinite(Number(sim.homesTotal))) {
      downstreamHomes = Number(sim.homesTotal);
    }
    let affectedDark = 0;
    const chaos = window.GRIDMIND_CHAOS;
    if (chaos && typeof chaos.getDamageState === 'function') {
      try {
        const ds = chaos.getDamageState();
        affectedDark = Number(ds && ds.blackedOutHomeCount) || 0;
      } catch (e) {
        affectedDark = 0;
      }
    }
    const candidates = nearestTieCandidates(sim.coordinates);

    const historyS = suite === 'dt'
      ? waveSlice(sim, 'sKva', (v) => v / 1000, 12)
      : suite === 'der'
        ? waveSlice(sim, 'powerMw', (v) => Math.abs(v), 12)
        : waveSlice(sim, 'sMva', null, 12);
    const historyV = suite === 'dt'
      ? waveSlice(sim, 'vll', (v) => v / 415, 12)
      : suite === 'building'
        ? waveSlice(sim, 'voltLn', (v) => v / 230, 12)
        : waveSlice(sim, 'vR', null, 12);
    const historyHot = waveSlice(sim, 'hotSpotC', null, 12);
    const snapshot = {
      asset_id: String(sim.id),
      suite: String(suite),
      rated_mva: Math.max(0.001, ratedMva),
      nominal_kv: Math.max(0.001, nominalKv),
      timestamp_ms: Date.now(),
      metrics,
      topology: {
        downstream_nodes: downstreamNodes,
        downstream_edges: downstreamEdges,
        downstream_homes: downstreamHomes,
        affected_homes_dark: affectedDark,
        candidate_ties: candidates
      },
      history: {
        s_mva_60s: historyS.length ? historyS : [Math.round(sMva * 1e6) / 1e6],
        v_pu_60s: historyV.length ? historyV : [Math.round(vPu * 1e6) / 1e6],
        hotspot_c_60s: historyHot.length
          ? historyHot
          : (Number.isFinite(hotspot) ? [hotspot] : [])
      }
    };
    if (Number.isFinite(ratedCurrentA) && ratedCurrentA > 0) {
      snapshot.rated_current_a = ratedCurrentA;
    }
    return snapshot;
  }

  function getCurrentTelemetrySnapshot() {
    if (!state.sim || !state.open) return null;
    return buildNumericalSnapshot(state.sim);
  }

  function getLiveSnapshot() {
    return getCurrentTelemetrySnapshot();
  }

  function resolveInfoForAssetId(rawId) {
    const id = String(rawId || '');
    if (!id) return null;
    const connector = CONNECTOR();
    if (connector && typeof connector.getBuildingInfoById === 'function') {
      try {
        const buildingInfo = connector.getBuildingInfoById(id);
        if (buildingInfo) {
          const info = resolveSelection({ building: buildingInfo });
          if (info) return info;
        }
      } catch (error) {
        // Fall through to the map asset index.
      }
    }
    const mapApi = window.GRIDMIND_MAP;
    if (mapApi && typeof mapApi.getAsset === 'function') {
      try {
        const asset = mapApi.getAsset(id);
        if (asset) {
          const info = resolveSelection({ asset });
          if (info) return info;
        }
      } catch (error) {
        // Fall through to the topology node index.
      }
    }
    const topo = TOPO();
    if (topo && typeof topo.getNode === 'function') {
      try {
        const node = topo.getNode(id);
        if (node) {
          const info = resolveSelection({ asset: node });
          if (info) return info;
        }
      } catch (error) {
        // Unknown identifiers simply produce no snapshot.
      }
    }
    return null;
  }

  function getSnapshotForAssetId(rawId) {
    const id = String(rawId || '');
    if (!id) return null;
    // Prefer the open live simulator so charts and the city-wide scan stay in sync.
    if (state.open && state.sim && String(state.sim.id) === id) {
      return buildNumericalSnapshot(state.sim);
    }
    const info = resolveInfoForAssetId(id);
    if (!info) return null;
    try {
      const sim = createSimFor(info);
      return buildNumericalSnapshot(sim);
    } catch (error) {
      return null;
    }
  }

  function setMitigation(assetId, effect) {
    const id = String(assetId || '');
    if (!id || !effect || typeof effect !== 'object') return false;
    const record = { ...effect };
    state.mitigations.set(id, record);
    if (state.sim && String(state.sim.id) === id) {
      state.sim.mitigation = record;
      state.sim.refresh(false);
      state.lastMetrics = { ...state.sim.metrics };
      redrawCharts();
      if (record.mode !== 'flisr_restoring') {
        window.requestAnimationFrame(() => { if (state.open) redrawCharts(); });
      }
    }
    return true;
  }

  function clearMitigation(assetId) {
    if (assetId === undefined || assetId === null) {
      state.mitigations.clear();
      if (state.sim) {
        state.sim.mitigation = null;
        state.sim.refresh(false);
        state.lastMetrics = { ...state.sim.metrics };
        if (state.open) redrawCharts();
      }
      return true;
    }
    const id = String(assetId);
    state.mitigations.delete(id);
    if (state.sim && String(state.sim.id) === id) {
      state.sim.mitigation = null;
      state.sim.refresh(false);
      state.lastMetrics = { ...state.sim.metrics };
      if (state.open) redrawCharts();
    }
    return true;
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Initialize & export API
  // ───────────────────────────────────────────────────────────────────────────
  initPanel();

  window.GRIDMIND_TELEMETRY = {
    version: '6.2-step03',
    open,
    close,
    isOpen: () => state.open,
    setTheme,
    setTab,
    setPaused,
    getActiveAsset,
    getPanelSummary,
    setMobileExpanded,
    toggleMobileSheet,
    collapseMobileSheet,
    isMobileExpanded: () => Boolean(state.mobileExpanded),
    syncResponsiveState,
    redrawCharts,
    setOverride,
    clearOverrides,
    getCurrentTelemetrySnapshot,
    getLiveSnapshot,
    getSnapshotForAssetId,
    applyMitigation: setMitigation,
    clearMitigation
  };
  window.TELEMETRY_PALETTES = window.TELEMETRY_PALETTES || TELEMETRY_PALETTES;
})();
