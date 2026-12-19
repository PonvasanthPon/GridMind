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
  const TABS = [
    { id: 'all', label: 'All' },
    { id: 'waveforms', label: 'Waveforms' },
    { id: 'diagrams', label: 'Diagrams' },
    { id: 'bars', label: 'Bars & Mix' },
    { id: 'ai', label: 'AI M1–M5' }
  ];
  const T_AMB = 34;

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

  const KW_STEPS = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10, 12, 15, 20, 25, 30, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300];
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
    lastMetrics: null,
    resizeRaf: 0,
    journeyExpanded: false
  };

  function initPanel() {
    panelEl = document.getElementById('telemetryPanel');
    if (!panelEl) return;
    state.theme = document.body.dataset.theme || 'day';
    panelEl.innerHTML = `
      <div class="telemetry-panel__shell">
        <header class="telemetry-header">
          <div class="telemetry-header__top">
            <span class="telemetry-tier" id="tpTier">LIVE TELEMETRY</span>
            <span class="telemetry-live" id="tpLive"><span class="telemetry-live__dot" aria-hidden="true"></span><span id="tpLiveText">LIVE 1 Hz</span></span>
            <button class="telemetry-btn" id="tpPause" type="button" title="Pause live stream" aria-label="Pause live stream">⏸ Pause</button>
            <button class="telemetry-close" id="tpClose" type="button" title="Close telemetry studio" aria-label="Close telemetry studio">×</button>
          </div>
          <div class="telemetry-header__title">
            <h2 class="telemetry-name" id="tpName">Select an asset</h2>
            <p class="telemetry-meta">
              <span class="telemetry-id" id="tpId">—</span>
              <span class="telemetry-zone" id="tpZone"></span>
              <span class="telemetry-sensor" id="tpSensor">● Awaiting selection</span>
            </p>
          </div>
        </header>
        <div class="telemetry-kpis" id="tpKpis" aria-label="Live key performance indicators"></div>
        <nav class="telemetry-tabs" id="tpTabs" role="tablist" aria-label="Telemetry visualization sections">
          ${TABS.map(
            (t, i) =>
              `<button class="telemetry-tab${i === 0 ? ' is-active' : ''}" type="button" role="tab" data-tab="${t.id}" aria-selected="${i === 0 ? 'true' : 'false'}">${escHtml(t.label)}</button>`
          ).join('')}
        </nav>
        <div class="telemetry-body" id="tpBody" tabindex="0" aria-label="Scrollable telemetry visualizations">
          <div class="telemetry-grid" id="tpGrid"></div>
        </div>
        <footer class="telemetry-footer" id="tpFooter">
          <button class="telemetry-journey-toggle" id="tpJourneyToggle" type="button" aria-expanded="false" aria-controls="tpJourney">
            <span class="telemetry-journey-toggle__title" id="tpJourneyTitle">⚡ Power Journey · 7 stages</span>
            <span class="telemetry-journey-toggle__chev" id="tpJourneyChev" aria-hidden="true">▾</span>
          </button>
          <div class="telemetry-journey" id="tpJourney" hidden>
            <ol class="telemetry-journey__list" id="tpJourneyList"></ol>
          </div>
          <div class="telemetry-actions">
            <button class="telemetry-action-btn telemetry-action-btn--primary" id="tpFlyJourney" type="button">Fly Full Journey</button>
            <button class="telemetry-action-btn" id="tpZoomAsset" type="button">Zoom to Asset</button>
          </div>
        </footer>
      </div>`;
    refs = {
      tier: document.getElementById('tpTier'),
      live: document.getElementById('tpLive'),
      liveText: document.getElementById('tpLiveText'),
      pause: document.getElementById('tpPause'),
      close: document.getElementById('tpClose'),
      name: document.getElementById('tpName'),
      id: document.getElementById('tpId'),
      zone: document.getElementById('tpZone'),
      sensor: document.getElementById('tpSensor'),
      kpis: document.getElementById('tpKpis'),
      tabs: document.getElementById('tpTabs'),
      body: document.getElementById('tpBody'),
      grid: document.getElementById('tpGrid'),
      footer: document.getElementById('tpFooter'),
      journeyToggle: document.getElementById('tpJourneyToggle'),
      journeyTitle: document.getElementById('tpJourneyTitle'),
      journeyChev: document.getElementById('tpJourneyChev'),
      journey: document.getElementById('tpJourney'),
      journeyList: document.getElementById('tpJourneyList'),
      flyJourney: document.getElementById('tpFlyJourney'),
      zoomAsset: document.getElementById('tpZoomAsset')
    };
    refs.kpis.innerHTML = [0, 1, 2, 3]
      .map(
        (i) => `<div class="telemetry-kpi" data-kpi="${i}">
          <div class="telemetry-kpi__top"><span class="telemetry-kpi__label">—</span><span class="telemetry-kpi__state">—</span></div>
          <div class="telemetry-kpi__value">—<small></small></div>
          <div class="telemetry-kpi__sub"><span class="telemetry-kpi__trend">•</span><span class="telemetry-kpi__detail">—</span></div>
        </div>`
      )
      .join('');
    bindPanelEvents();
    if (typeof ResizeObserver === 'function' && refs.body) {
      const ro = new ResizeObserver(() => scheduleRedraw());
      ro.observe(panelEl);
    }
    window.addEventListener('resize', scheduleRedraw);
    document.addEventListener('visibilitychange', onVisibilityChange);
  }

  function bindPanelEvents() {
    if (!refs) return;
    refs.close.addEventListener('click', () => {
      const api = window.GRIDMIND_MAP;
      if (api && typeof api.clearTrace === 'function') api.clearTrace();
      else close();
    });
    refs.pause.addEventListener('click', () => setPaused(!state.paused));
    refs.tabs.addEventListener('click', (ev) => {
      const btn = ev.target.closest ? ev.target.closest('[data-tab]') : null;
      if (btn) setTab(btn.dataset.tab);
    });
    refs.journeyToggle.addEventListener('click', toggleJourney);
    refs.journeyList.addEventListener('click', (ev) => {
      const btn = ev.target.closest ? ev.target.closest('[data-journey-index]') : null;
      if (!btn || !state.active) return;
      const idx = Number(btn.dataset.journeyIndex);
      const stages = journeyStages();
      const stage = stages[idx];
      if (!stage || !Array.isArray(stage.coordinates)) return;
      const map = window.GRIDMIND_MAP && window.GRIDMIND_MAP.map;
      if (map) {
        map.easeTo({
          center: stage.coordinates,
          zoom: stage.zoom || 16.2,
          pitch: Math.max(map.getPitch(), 44),
          bearing: map.getBearing(),
          duration: 1150,
          essential: true
        });
      }
    });
    refs.flyJourney.addEventListener('click', () => {
      if (!state.active) return;
      const api = window.GRIDMIND_MAP;
      if (api && typeof api.flyToPowerJourney === 'function') api.flyToPowerJourney(state.active.id);
    });
    refs.zoomAsset.addEventListener('click', () => {
      if (!state.active || !state.sim) return;
      const map = window.GRIDMIND_MAP && window.GRIDMIND_MAP.map;
      if (!map) return;
      const coords = state.sim.coordinates;
      if (!Array.isArray(coords)) return;
      const z =
        state.sim.suite === 'building' || state.sim.suite === 'dt'
          ? 16.4
          : state.sim.suite === 'substation'
            ? 14.6
            : 14.4;
      map.easeTo({
        center: coords,
        zoom: Math.max(map.getZoom(), z),
        pitch: Math.max(map.getPitch(), 46),
        bearing: map.getBearing(),
        duration: 1200,
        essential: true
      });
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

  function createSimFor(info) {
    const suite = suiteFor(info);
    if (suite === 'plant') return createPlantSim(info);
    if (suite === 'substation') return createSubstationSim(info);
    if (suite === 'dt') return createDtSim(info);
    if (suite === 'der') return createDerSim(info);
    return createBuildingSim(info);
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Panel rendering helpers
  // ───────────────────────────────────────────────────────────────────────────
  function tierLabel(sim) {
    const s = sim.subject;
    if (sim.suite === 'plant') {
      return sim.isGate
        ? `EHT GATE · ${String(s.voltage || '400 kV').toUpperCase()} INFEED`
        : `POWER PLANT · ${String(s.voltage || '400/230 kV').toUpperCase()}`;
    }
    if (sim.suite === 'substation') {
      return `SUBSTATION · ${String(s.voltage || 'HV').toUpperCase()}`;
    }
    if (sim.suite === 'dt') {
      return `${sim.isStreet ? 'STREET DT' : 'WARD DT'} · 11 KV / 415 V`;
    }
    if (sim.suite === 'der') {
      return `DER · ${sim.kind.toUpperCase()} · ${String(s.voltage || '33 kV').toUpperCase()}`;
    }
    return `BUILDING · 415 V SERVICE${sim.singlePhase ? ' · 1ø' : ' · 3ø'}`;
  }

  function renderHeader() {
    if (!state.sim || !refs) return;
    const sim = state.sim;
    refs.tier.textContent = tierLabel(sim);
    refs.name.textContent = sim.name;
    refs.id.textContent = sim.id;
    refs.zone.textContent = sim.zone ? `Zone · ${sim.zone}` : '';
    refs.sensor.textContent = sim.metered ? '● Ecrio iota-e Smart Meter' : '● M4 WLS State-Estimated';
    refs.sensor.className = 'telemetry-sensor ' + (sim.metered ? 'is-metered' : 'is-wls');
    panelEl.dataset.suite = sim.suite;
    panelEl.dataset.assetId = sim.id;
    panelEl.dataset.metered = sim.metered ? 'true' : 'false';
    panelEl.dataset.kind = String(sim.subject.kind || sim.suite);
  }

  function renderKpis() {
    if (!state.sim || !refs) return;
    const list = state.sim.getKpi();
    const tiles = refs.kpis.querySelectorAll('.telemetry-kpi');
    for (let i = 0; i < 4; i += 1) {
      const k = list[i] || { label: '—', value: '—', unit: '', sub: '', status: 'optimal', trend: 'flat' };
      const tile = tiles[i];
      if (!tile) continue;
      tile.className = `telemetry-kpi is-${k.status || 'optimal'}`;
      const label = tile.querySelector('.telemetry-kpi__label');
      const stateEl = tile.querySelector('.telemetry-kpi__state');
      const valEl = tile.querySelector('.telemetry-kpi__value');
      const sub = tile.querySelector('.telemetry-kpi__detail');
      const trend = tile.querySelector('.telemetry-kpi__trend');
      if (label) label.textContent = k.label;
      if (stateEl) stateEl.textContent = (k.status || 'optimal').toUpperCase();
      if (valEl) {
        valEl.textContent = k.value;
        const small = document.createElement('small');
        small.textContent = k.unit ? ` ${k.unit}` : '';
        valEl.appendChild(small);
      }
      if (sub) sub.textContent = k.sub || '';
      if (trend) {
        trend.textContent = k.trend === 'up' ? '▲' : k.trend === 'down' ? '▼' : '•';
        trend.className = `telemetry-kpi__trend is-${k.trend || 'flat'}`;
      }
    }
  }

  function journeyStages() {
    if (!state.active) return [];
    const sel = state.active.selection || {};
    const stages =
      (sel.journey && Array.isArray(sel.journey.stages) && sel.journey.stages) ||
      (Array.isArray(sel.stages) && sel.stages) ||
      [];
    if (stages.length) return stages;
    return [
      { index: 1, label: 'PRODUCED AT', name: 'Upstream Generation', meta: '400 kV / 230 kV supply chain', coordinates: null },
      { index: 2, label: '400 kV EHT BACKBONE', name: 'EHT Backbone', meta: '', coordinates: null },
      { index: 3, label: '230 kV BULK RING', name: 'Bulk Metro Ring', meta: '', coordinates: null },
      { index: 4, label: '110 kV SUB-TRANSMISSION', name: '110 kV Ring', meta: '', coordinates: null },
      { index: 5, label: '33/11 kV PRIMARY YARD', name: 'Primary Yard', meta: '', coordinates: null },
      { index: 6, label: 'LOCAL STREET TRANSFORMER', name: 'Local Street DT', meta: '', coordinates: null },
      { index: 7, label: 'DESTINATION (415 V SERVICE)', name: state.sim ? state.sim.name : 'Service Point', meta: '', coordinates: state.sim ? state.sim.coordinates : null }
    ];
  }

  function renderJourney() {
    if (!refs) return;
    const stages = journeyStages();
    const count = stages.length || 7;
    refs.journeyTitle.textContent = `⚡ Power Journey · ${count} stages`;
    refs.journeyList.innerHTML = stages
      .map((stage, i) => {
        const clickable = Array.isArray(stage.coordinates) && stage.coordinates.length === 2;
        return `<li class="telemetry-journey__item">
          <button class="telemetry-journey__hop${clickable ? ' is-clickable' : ''}${stage.current ? ' is-current' : ''}" type="button" data-journey-index="${i}" ${clickable ? '' : 'disabled'} title="${clickable ? 'Fly to this journey stage' : 'No coordinates for this stage'}">
            <span class="telemetry-journey__num">${String(stage.index || i + 1).padStart(2, '0')}</span>
            <span class="telemetry-journey__copy">
              <span class="telemetry-journey__label">${escHtml(stage.label || `STAGE ${i + 1}`)}</span>
              <span class="telemetry-journey__name">${escHtml(stage.name || '')}</span>
              ${stage.meta ? `<span class="telemetry-journey__meta">${escHtml(stage.meta)}</span>` : ''}
            </span>
            <span class="telemetry-journey__go" aria-hidden="true">${clickable ? '↗' : '·'}</span>
          </button>
        </li>`;
      })
      .join('');
    state.journeyExpanded = false;
    refs.journey.hidden = true;
    refs.journeyToggle.setAttribute('aria-expanded', 'false');
    refs.journeyChev.textContent = '▾';
  }

  function toggleJourney() {
    if (!refs) return;
    state.journeyExpanded = !state.journeyExpanded;
    refs.journey.hidden = !state.journeyExpanded;
    refs.journeyToggle.setAttribute('aria-expanded', String(state.journeyExpanded));
    refs.journeyChev.textContent = state.journeyExpanded ? '▴' : '▾';
  }

  function setTabButtons() {
    if (!refs) return;
    refs.tabs.querySelectorAll('[data-tab]').forEach((btn) => {
      const active = btn.dataset.tab === state.tab;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-selected', String(active));
    });
  }

  function applyTabFilter() {
    state.charts.forEach((entry) => {
      const show = state.tab === 'all' || (entry.groups || []).includes(state.tab);
      entry.card.hidden = !show;
    });
    if (state.open) redrawCharts();
  }

  function setCardMeta(entry, badge, pill) {
    if (!entry) return;
    if (entry.badgeEl && badge !== undefined && badge !== null) entry.badgeEl.textContent = badge;
    if (entry.pillEl && pill !== undefined && pill !== null) {
      entry.pillEl.textContent = pill;
      entry.pillEl.hidden = !pill;
    }
  }

  function redrawCharts() {
    if (!state.sim) return;
    const theme = state.theme || document.body.dataset.theme || 'day';
    state.charts.forEach((entry) => {
      if (entry.card.hidden) return;
      try {
        entry.render(theme);
      } catch (error) {
        console.warn('[GRIDMIND] telemetry chart failed:', entry.id, error);
      }
    });
  }

  function createCard(id, title, groups, pill, extraClass) {
    const card = document.createElement('section');
    card.className = `telemetry-card${extraClass ? ' ' + extraClass : ''}`;
    card.dataset.cardId = id;
    card.dataset.groups = (groups || []).join(' ');
    card.dataset.title = title;
    const head = document.createElement('div');
    head.className = 'telemetry-card__head';
    const h3 = document.createElement('h3');
    h3.className = 'telemetry-card__title';
    h3.textContent = title;
    const metaWrap = document.createElement('div');
    metaWrap.className = 'telemetry-card__meta';
    const badge = document.createElement('span');
    badge.className = 'telemetry-card__badge';
    badge.textContent = '—';
    const pillEl = document.createElement('span');
    pillEl.className = 'telemetry-card__pill';
    pillEl.textContent = pill || '';
    if (!pill) pillEl.hidden = true;
    metaWrap.appendChild(badge);
    metaWrap.appendChild(pillEl);
    head.appendChild(h3);
    head.appendChild(metaWrap);
    const body = document.createElement('div');
    body.className = 'telemetry-card__body';
    card.appendChild(head);
    card.appendChild(body);
    refs.grid.appendChild(card);
    return { id, title, groups: groups || [], card, body, badgeEl: badge, pillEl };
  }

  function makeCanvas(body, id, height, extraClass) {
    const wrap = document.createElement('div');
    wrap.className = `telemetry-chart${extraClass ? ' ' + extraClass : ''}`;
    wrap.style.height = `${height}px`;
    const canvas = document.createElement('canvas');
    canvas.className = 'telemetry-canvas';
    canvas.id = `tpCanvas-${id}`;
    canvas.dataset.chart = id;
    wrap.appendChild(canvas);
    body.appendChild(wrap);
    return canvas;
  }

  function addGaugeCard(sim, title, pill, buildConfigs) {
    const groups = ['diagrams', 'ai'];
    const entry = createCard('gauges', title, groups, pill);
    const row = document.createElement('div');
    row.className = 'telemetry-gauges';
    entry.body.appendChild(row);
    const canvases = [];
    for (let i = 0; i < 3; i += 1) {
      const cell = document.createElement('div');
      cell.className = 'telemetry-gauge';
      const wrap = document.createElement('div');
      wrap.className = 'telemetry-chart';
      wrap.style.height = '118px';
      const canvas = document.createElement('canvas');
      canvas.className = 'telemetry-canvas';
      canvas.id = `tpCanvas-gauge-${i + 1}`;
      canvas.dataset.chart = `gauge-${i + 1}`;
      wrap.appendChild(canvas);
      cell.appendChild(wrap);
      row.appendChild(cell);
      canvases.push(canvas);
    }
    entry.render = (theme) => {
      const pal = getPalette(theme);
      const cfg = buildConfigs(sim, pal);
      const gauges = cfg.gauges || [];
      for (let i = 0; i < 3; i += 1) {
        const g = gauges[i] || {};
        CHARTS.drawRadialArcGauge(canvases[i], { ...g, theme });
      }
      setCardMeta(entry, cfg.badge, cfg.pill || pill);
    };
    state.charts.push(entry);
    return entry;
  }

  function addSldCard(sim, title, pill, buildConfig) {
    const entry = createCard('sld', title, ['diagrams'], pill);
    const wrap = document.createElement('div');
    wrap.className = 'telemetry-chart telemetry-chart--sld';
    wrap.style.height = '174px';
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', 'telemetry-sld');
    svg.setAttribute('data-sld', 'mini');
    svg.setAttribute('id', 'tpSld');
    wrap.appendChild(svg);
    entry.body.appendChild(wrap);
    entry.render = (theme) => {
      const pal = getPalette(theme);
      const cfg = buildConfig(theme, pal);
      cfg.theme = theme;
      const meta = CHARTS.drawMiniSLDDiagram(svg, cfg);
      if (meta) {
        wrap.style.height = `${meta.height}px`;
        svg.style.height = `${meta.height}px`;
      }
      setCardMeta(entry, cfg.badge, cfg.pill || pill);
    };
    state.charts.push(entry);
    return entry;
  }

  function addWaveCard(sim, opts) {
    const entry = createCard(opts.id, opts.title, opts.groups, opts.pill);
    const canvas = makeCanvas(entry.body, opts.canvasId, opts.height);
    entry.render = (theme) => {
      const pal = getPalette(theme);
      const built = opts.build(sim, pal, theme);
      const cfg = { ...built.cfg, theme, width: undefined, height: opts.height };
      cfg.pulse = 0.5 + 0.5 * Math.sin((sim.elapsed / 2.2) * Math.PI * 2);
      CHARTS.drawTimeSeriesWaveform(canvas, cfg);
      setCardMeta(entry, built.badge, built.pill || opts.pill);
    };
    state.charts.push(entry);
    return entry;
  }

  function addPhasorCard(sim, opts) {
    const entry = createCard(opts.id || 'phasor', opts.title, ['diagrams'], opts.pill);
    const canvas = makeCanvas(entry.body, opts.canvasId || `${sim.suite}-phasor`, opts.height || 182);
    entry.render = (theme) => {
      const pal = getPalette(theme);
      const built = opts.build(sim, pal);
      CHARTS.drawPhasorDiagram(canvas, { ...built.cfg, theme, height: opts.height || 182 });
      setCardMeta(entry, built.badge, built.pill || opts.pill);
    };
    state.charts.push(entry);
    return entry;
  }

  function addHarmonicCard(sim, opts) {
    const entry = createCard('harmonics', opts.title, ['bars', 'ai'], opts.pill);
    const canvas = makeCanvas(entry.body, opts.canvasId || `${sim.suite}-harm`, opts.height || 172);
    entry.render = (theme) => {
      const pal = getPalette(theme);
      const built = opts.build(sim, pal);
      CHARTS.drawHarmonicSpectrumBars(canvas, {
        theme,
        harmonics: built.harmonics,
        limit: built.limit,
        limitLabel: built.limitLabel,
        readouts: built.readouts,
        height: opts.height || 172
      });
      setCardMeta(entry, built.badge, built.pill || opts.pill);
    };
    state.charts.push(entry);
    return entry;
  }

  function addBarsCard(sim, opts) {
    const entry = createCard(opts.id, opts.title, opts.groups, opts.pill);
    const canvas = makeCanvas(entry.body, opts.canvasId, opts.height);
    entry.render = (theme) => {
      const pal = getPalette(theme);
      const built = opts.build(sim, pal);
      CHARTS.drawGroupedStackedBars(canvas, { ...built.cfg, theme, height: opts.height });
      setCardMeta(entry, built.badge, built.pill || opts.pill);
    };
    state.charts.push(entry);
    return entry;
  }

  function addDonutCard(sim, opts) {
    const entry = createCard(opts.id, opts.title, opts.groups, opts.pill);
    const canvas = makeCanvas(entry.body, opts.canvasId, opts.height);
    entry.render = (theme) => {
      const built = opts.build(sim, getPalette(theme));
      CHARTS.drawDonutBreakdown(canvas, { ...built.cfg, theme, height: opts.height });
      setCardMeta(entry, built.badge, built.pill || opts.pill);
    };
    state.charts.push(entry);
    return entry;
  }

  function addScatterCard(sim, opts) {
    const entry = createCard('scatter-wls', opts.title, ['ai'], opts.pill);
    const canvas = makeCanvas(entry.body, opts.canvasId, opts.height || 182);
    entry.render = (theme) => {
      const pal = getPalette(theme);
      const built = opts.build(sim, pal);
      CHARTS.drawScatterResidualPlot(canvas, { theme, ...built.cfg, height: opts.height || 182 });
      setCardMeta(entry, built.badge, built.pill || opts.pill);
    };
    state.charts.push(entry);
    return entry;
  }

  function addHeatmapCard(sim, opts) {
    const entry = createCard('heatmap', opts.title, ['bars', 'ai'], opts.pill);
    const canvas = makeCanvas(entry.body, opts.canvasId, opts.height || 86);
    entry.render = (theme) => {
      const pal = getPalette(theme);
      const built = opts.build(sim, pal);
      CHARTS.drawThermalHeatmapStrip(canvas, { ...built.cfg, theme, height: opts.height || 86 });
      setCardMeta(entry, built.badge, built.pill || opts.pill);
    };
    state.charts.push(entry);
    return entry;
  }

  const HOUR_LABELS = ['00', '02', '04', '06', '08', '10', '12', '14', '16', '18', '20', '22'];
  const SLOT_COLORS = (pal) => [pal.primary, pal.emerald, pal.amber, pal.violet, pal.crimson];

  // ───────────────────────────────────────────────────────────────────────────
  // Suite A — Power Plants & 400 kV EHT Infeed Gates
  // ───────────────────────────────────────────────────────────────────────────
  function buildPlantCards(sim) {
    const m = () => sim.metrics;
    addGaugeCard(sim, 'Plant Operating Gauges', 'IEGC / ANSI thresholds', (s, pal) => {
      const x = s.metrics;
      return {
        pill: 'IEGC · IEEE 519',
        badge: `${fmt(x.mw, 0)} MW · ${x.freq.toFixed(3)} Hz`,
        gauges: [
          {
            label: 'Unit Output',
            value: x.pct,
            min: 0,
            max: 100,
            unit: '%',
            digits: 1,
            sublabel: `${fmt(x.mw, 0)} / ${fmt(s.ratedMW, 0)} MW`,
            zones: [
              { from: 0, to: 75, color: pal.emerald },
              { from: 75, to: 90, color: pal.amber },
              { from: 90, to: 100, color: pal.crimson }
            ]
          },
          {
            label: 'Grid Frequency',
            value: x.freq,
            min: 49.5,
            max: 50.5,
            unit: 'Hz',
            digits: 3,
            sublabel: 'IEGC 49.90–50.05 Hz',
            zones: [
              { from: 49.5, to: 49.85, color: pal.crimson },
              { from: 49.85, to: 49.9, color: pal.amber },
              { from: 49.9, to: 50.05, color: pal.emerald },
              { from: 50.05, to: 50.1, color: pal.amber },
              { from: 50.1, to: 50.5, color: pal.crimson }
            ]
          },
          {
            label: 'Power Factor',
            value: x.pf,
            min: 0.8,
            max: 1.0,
            unit: 'cos φ',
            digits: 3,
            sublabel: 'Excitation · ANSI ±5%',
            zones: [
              { from: 0.8, to: 0.88, color: pal.crimson },
              { from: 0.88, to: 0.92, color: pal.amber },
              { from: 0.92, to: 1.0, color: pal.emerald }
            ]
          }
        ]
      };
    });
    addSldCard(sim, 'Switchyard Single-Line Diagram', 'IEC symbols · animated flow', (theme, pal) => {
      const x = sim.metrics;
      const hubName = sim.hubList[0] ? sim.hubList[0].name : 'Chennai 400 kV Grid';
      const outage = x.breakerOpen;
      return {
        title: 'LIVE SWITCHYARD SLD · 400 kV',
        ariaLabel: `${sim.name} live single-line diagram`,
        badge: `${fmt(x.mw, 0)} MW · ${x.S.toFixed(0)} MVA`,
        nodes: [
          {
            id: 'src',
            kind: sim.isGate ? 'grid' : 'plant',
            label: sim.isGate ? '400 kV Grid Infeed' : 'Generator G~',
            sub: sim.isGate ? 'TANTRANSCO import' : 'Thermal · Synchronized',
            value: `${fmt(x.mw, 0)} MW`,
            state: outage ? 'muted' : 'live',
            color: pal.amber
          },
          {
            id: 'gsu',
            kind: 'transformer',
            label: sim.isGate ? '400/230 kV ICT' : 'GSU Transformer',
            sub: sim.isGate ? 'Inter-connecting Xfmr' : '21 / 400 kV · YNd11',
            value: `${x.S.toFixed(0)} MVA`,
            state: 'live',
            color: pal.violet
          },
          {
            id: 'cb',
            kind: 'breaker',
            label: '400 kV CB',
            sub: 'SF6 · Bus A',
            value: outage ? 'OPEN' : 'CLOSED',
            state: outage ? 'open' : 'closed'
          },
          {
            id: 'bus',
            kind: 'bus',
            label: '400 kV Bus',
            sub: `${x.vpu.toFixed(3)} p.u. · ${x.busKv.toFixed(1)} kV`,
            value: `${fmt(Math.max(0, x.mvar), 0)} MVAr`,
            state: 'live'
          },
          {
            id: 'grid',
            kind: 'grid',
            label: 'Outgoing Trunk',
            sub: shortName(hubName, 22),
            value: `${x.mw.toFixed(0)} MW · ${sim.hubList.length} feeds`,
            state: outage ? 'muted' : 'live'
          }
        ],
        links: [
          { label: sim.isGate ? '400 kV' : '21 kV', energized: !outage },
          { label: '400 kV', energized: !outage },
          { label: '400 kV', energized: !outage, state: outage ? 'off' : 'live' },
          { label: 'Trunk', energized: !outage, state: outage ? 'off' : 'live' }
        ],
        note: sim.isGate
          ? 'EHT grid infeed gate · 400 kV SF6 switchyard · telemetry 1 Hz'
          : 'Thermal generator · GSU step-up · 400 kV EHV dispatch'
      };
    });
    addWaveCard(sim, {
      id: 'wave-gen',
      canvasId: 'plt-pmvar',
      title: sim.isGate ? 'Infeed MW & Reactive MVAr (60 s)' : 'Generation MW & Reactive MVAr (60 s)',
      groups: ['waveforms'],
      height: 154,
      pill: '60 s rolling · 1 Hz',
      build: (s, pal) => {
        const x = s.metrics;
        return {
          badge: `P ${fmt(x.mw, 0)} MW · Q ${fmt(x.mvar, 0)} MVAr`,
          cfg: {
            unit: '',
            xLabels: ['-60s', '-45s', '-30s', '-15s', 'NOW'],
            limitLines: [{ value: s.ratedMW, label: `Rated ${fmt(s.ratedMW, 0)} MW`, color: pal.crimson }],
            series: [
              { name: 'Active P', color: pal.primary, data: s.waves.mw.arr, unit: 'MW', digits: 1, width: 2 },
              { name: 'Reactive Q', color: pal.violet, data: s.waves.mvar.arr, unit: 'MVAr', digits: 1, dash: [4, 3], area: false, width: 1.6 }
            ]
          }
        };
      }
    });
    addWaveCard(sim, {
      id: 'wave-freq',
      canvasId: 'plt-freq',
      title: 'Grid Frequency & Governor Response (60 s)',
      groups: ['waveforms', 'ai'],
      height: 148,
      pill: 'IEGC 49.90–50.05 Hz',
      build: (s, pal) => {
        const x = s.metrics;
        return {
          badge: `${x.freq.toFixed(3)} Hz`,
          cfg: {
            unit: 'Hz',
            band: { yMin: 49.9, yMax: 50.05, color: pal.emerald },
            limitLines: [{ value: 50.0, label: '50.000 Hz nominal', color: pal.muted, dash: [3, 3] }],
            series: [{ name: 'Frequency', color: pal.primary, data: s.waves.freq.arr, unit: 'Hz', digits: 3, width: 2 }]
          }
        };
      }
    });
    addPhasorCard(sim, {
      id: 'phasor',
      canvasId: 'plt-phasor',
      title: '400 kV Bus Phasor Diagram · R-Y-B',
      pill: '3-phase phasor · p.u. rings',
      height: 182,
      build: (s, pal) => {
        const x = s.metrics;
        const imb = x.imbalancePct / 100;
        const v = [x.vpu * (1 + imb * 0.6), x.vpu * (1 - imb * 0.25), x.vpu * (1 - imb * 0.35)];
        const phi = x.pf > 0.01 ? (Math.acos(x.pf) * 180) / Math.PI : 0;
        const lineI = (x.S * 1000) / (Math.sqrt(3) * 400);
        const magI = clamp((x.S / sim.ratedMW) * 0.82 + 0.1, 0.08, 1.0);
        return {
          badge: `400 kV · PF ${x.pf.toFixed(3)}`,
          cfg: {
            mode: '3phase',
            phiDeg: phi,
            refAngle: 0,
            phiLead: false,
            voltages: [
              { label: 'V_R', mag: v[0], angle: 0, phase: 'R', text: `${(v[0] * 400).toFixed(1)} kV` },
              { label: 'V_Y', mag: v[1], angle: -120, phase: 'Y', text: `${(v[1] * 400).toFixed(1)} kV` },
              { label: 'V_B', mag: v[2], angle: 120, phase: 'B', text: `${(v[2] * 400).toFixed(1)} kV` }
            ],
            currents: [
              { label: 'I_R', mag: magI, angle: -phi, phase: 'R' },
              { label: 'I_Y', mag: magI, angle: -120 - phi, phase: 'Y' },
              { label: 'I_B', mag: magI, angle: 120 - phi, phase: 'B' }
            ],
            stats: [
              { label: 'Bus voltage (400 kV base)', value: `${x.busKv.toFixed(2)} kV` },
              { label: 'Active / Reactive', value: `${fmt(x.mw, 0)} MW / ${fmt(x.mvar, 0)} MVAr` },
              { label: 'Line current', value: `${fmt(lineI, 0)} A` },
              { label: 'Power factor', value: x.pf.toFixed(3) }
            ],
            badge: {
              label: 'Phase imbalance · PF angle',
              value: `${x.imbalancePct.toFixed(2)}% · φ ${phi.toFixed(1)}°`,
              status: x.imbalancePct < 2 ? 'optimal' : 'elevated'
            }
          }
        };
      }
    });
    addBarsCard(sim, {
      id: 'bars-24h',
      canvasId: 'plt-24h',
      title: '24-Hour Generation Schedule vs Live Dispatch',
      groups: ['bars', 'ai'],
      height: 160,
      pill: 'M3 dispatch · 2-hour blocks',
      build: (s, pal) => {
        const x = s.metrics;
        const slot = x.currentSlot;
        const actual = s.actualBase.slice();
        actual[slot] = x.mw;
        return {
          badge: `${fmt(x.mw, 0)} MW now · ${HOUR_LABELS[slot] || '—'}:00`,
          cfg: {
            orientation: 'vertical',
            categories: HOUR_LABELS,
            unit: 'MW',
            digits: 0,
            highlightIndex: slot,
            series: [
              { name: 'Scheduled Merit-Order (MW)', color: pal.violet, data: s.schedule },
              { name: 'Live Dispatch (MW)', color: pal.primary, data: actual }
            ]
          }
        };
      }
    });
    addDonutCard(sim, {
      id: 'donut-corridors',
      canvasId: 'plt-donut',
      title: 'Outgoing Corridor Load Distribution',
      groups: ['bars'],
      height: 152,
      pill: 'Metered outflow',
      build: (s, pal) => {
        const x = s.metrics;
        const colors = SLOT_COLORS(pal);
        const items = s.hubList.map((h, i) => ({
          label: shortName(h.name, 24),
          value: Math.max(0.01, x.mw * h.share),
          color: colors[i % colors.length]
        }));
        return {
          badge: `${fmt(x.mw, 0)} MW split · ${s.hubList.length} corridors`,
          cfg: {
            items,
            unit: 'MW',
            centerValue: fmt(x.mw, 0),
            centerLabel: 'MW dispatched',
            centerSub: `${s.hubList.length} corridors`
          }
        };
      }
    });
    addHarmonicCard(sim, {
      title: 'EHT Bus Harmonic Spectrum (IEEE 519)',
      canvasId: 'plt-harm',
      pill: 'IEEE 519 · 1.5% HV',
      build: (s) => {
        const x = s.metrics;
        return {
          harmonics: x.harmonics,
          limit: 1.5,
          limitLabel: 'IEEE 519 · 1.5% HV',
          readouts: [
            { label: 'THD-V', value: `${x.thdV.toFixed(2)}%` },
            { label: 'THD-I', value: `${x.thdI.toFixed(2)}%` }
          ],
          badge: `THD-V ${x.thdV.toFixed(2)}% · THD-I ${x.thdI.toFixed(2)}%`
        };
      }
    });
    addHeatmapCard(sim, {
      title: '24-Hour Thermal & Dispatch Stress Strip',
      canvasId: 'plt-heat',
      height: 86,
      pill: 'Chennai peak 13–16 & 19–22',
      build: (s) => {
        const x = s.metrics;
        const slots = s.heatBase.slice();
        slots[x.currentHour] = clamp(x.pct * (0.86 + 0.14 * Math.sin(x.currentHour * 0.8)), 5, 98);
        return {
          badge: `${x.pct.toFixed(0)}% dispatch now`,
          cfg: {
            slots,
            currentIndex: x.currentHour,
            unit: '%',
            metricLabel: '24H DISPATCH STRESS · %',
            warn: 70,
            high: 85
          }
        };
      }
    });
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Suite B — Substations (400 / 230 / 110 / 33 kV)
  // ───────────────────────────────────────────────────────────────────────────
  function buildSubstationCards(sim) {
    addGaugeCard(sim, 'Substation Operating Gauges', 'M1 thermal · statutory p.u.', (s, pal) => {
      const x = s.metrics;
      return {
        pill: 'M1 · OLTC regulation',
        badge: `${x.loadPct.toFixed(1)}% · ${x.hotSpotC.toFixed(0)}°C`,
        gauges: [
          {
            label: 'Substation Load',
            value: x.loadPct,
            min: 0,
            max: 100,
            unit: '%',
            digits: 1,
            sublabel: `${x.sMva.toFixed(1)} / ${s.ratedMva} MVA`,
            zones: [
              { from: 0, to: 80, color: pal.emerald },
              { from: 80, to: 95, color: pal.amber },
              { from: 95, to: 100, color: pal.crimson }
            ]
          },
          {
            label: 'Hot-Spot Temp',
            value: x.hotSpotC,
            min: 20,
            max: 120,
            unit: '°C',
            digits: 1,
            sublabel: `M1 risk ${x.m1Risk.toFixed(0)}% · +60 min`,
            zones: [
              { from: 20, to: 75, color: pal.emerald },
              { from: 75, to: 95, color: pal.amber },
              { from: 95, to: 120, color: pal.crimson }
            ]
          },
          {
            label: 'Bus Voltage',
            value: x.vpu,
            min: 0.9,
            max: 1.1,
            unit: 'p.u.',
            digits: 3,
            sublabel: `OLTC Tap ${x.tapText}`,
            zones: [
              { from: 0.9, to: 0.93, color: pal.crimson },
              { from: 0.93, to: 0.95, color: pal.amber },
              { from: 0.95, to: 1.05, color: pal.emerald },
              { from: 1.05, to: 1.07, color: pal.amber },
              { from: 1.07, to: 1.1, color: pal.crimson }
            ]
          }
        ]
      };
    });
    addSldCard(sim, 'Substation Bay Single-Line Diagram', 'M2 FLISR readiness', (theme, pal) => {
      const x = sim.metrics;
      const outage = x.breakerOpen;
      return {
        title: `LIVE SUBSTATION SLD · ${sim.hvKv}/${sim.lvKv} kV`,
        ariaLabel: `${sim.name} live substation single-line diagram`,
        badge: `${x.sMva.toFixed(1)} MVA · Tap ${x.tapText}`,
        nodes: [
          {
            id: 'line',
            kind: 'grid',
            label: `Incoming ${sim.hvKv} kV`,
            sub: shortName(sim.parentName, 21),
            value: `${x.voltageKv.toFixed(1)} kV`,
            state: outage ? 'muted' : 'live'
          },
          {
            id: 'hvcb',
            kind: 'breaker',
            label: 'HV Breaker',
            sub: `${sim.hvKv} kV SF6`,
            value: outage ? 'OPEN' : 'CLOSED',
            state: outage ? 'open' : 'closed'
          },
          {
            id: 'ict',
            kind: 'transformer',
            label: `ICT ${sim.hvKv}/${sim.lvKv} kV`,
            sub: `OLTC Tap ${x.tapText} · ${x.sMva.toFixed(1)} MVA`,
            value: `${x.pMw.toFixed(1)} MW`,
            state: 'live',
            color: pal.violet
          },
          {
            id: 'bus',
            kind: 'bus',
            label: `LV Bus ${sim.lvKv} kV`,
            sub: `${x.vpu.toFixed(3)} p.u. · ${x.IB.toFixed(0)} A`,
            value: `${x.iMean.toFixed(0)} A avg`,
            state: 'live'
          },
          {
            id: 'feeders',
            kind: 'load',
            label: 'Outgoing Feeders',
            sub: `${x.feederCount} bays · ${sim.lvKv} kV`,
            value: `${x.loadPct.toFixed(0)}% loaded`,
            state: 'live'
          }
        ],
        links: [
          { label: `${sim.hvKv} kV`, energized: !outage },
          { label: `${sim.hvKv} kV`, energized: !outage },
          { label: `${sim.lvKv} kV`, energized: !outage, state: outage ? 'off' : 'live' },
          { label: `${sim.lvKv} kV feeders`, energized: !outage, state: outage ? 'off' : 'live' }
        ],
        branch: {
          attachIndex: 3,
          node: {
            id: 'tie',
            kind: 'breaker',
            label: `Tie ${x.ties[0].code}`,
            sub: `OPEN · requires_operator_approval: true`,
            value: `Headroom ${fmt(x.ties[0].headroomA, 0)} A-eq`,
            state: 'open',
            color: pal.amber
          }
        },
        note: 'M2 FLISR readiness only · requires_operator_approval: true · auto_close disabled'
      };
    });
    addWaveCard(sim, {
      id: 'wave-sp',
      canvasId: 'sub-sp',
      title: 'Substation Demand · S (MVA) & P (MW) (60 s)',
      groups: ['waveforms'],
      height: 154,
      pill: 'N-1 firm 85% · thermal 100%',
      build: (s, pal) => {
        const x = s.metrics;
        return {
          badge: `${x.sMva.toFixed(1)} MVA · ${x.loadPct.toFixed(1)}%`,
          cfg: {
            unit: '',
            limitLines: [
              { value: s.ratedMva * 0.85, label: `N-1 Firm ${fmt(s.ratedMva * 0.85, 0)} MVA`, color: pal.amber },
              { value: s.ratedMva, label: `Thermal ${s.ratedMva} MVA`, color: pal.crimson }
            ],
            series: [
              { name: 'Apparent S', color: pal.primary, data: s.waves.sMva.arr, unit: 'MVA', digits: 1, width: 2 },
              { name: 'Active P', color: pal.emerald, data: s.waves.pMw.arr, unit: 'MW', digits: 1, area: false, width: 1.6 }
            ]
          }
        };
      }
    });
    addWaveCard(sim, {
      id: 'wave-voltage',
      canvasId: 'sub-voltage',
      title: 'Bus Voltage Profile R/Y/B (p.u.) & OLTC (60 s)',
      groups: ['waveforms'],
      height: 150,
      pill: 'Statutory 0.95–1.05 p.u.',
      build: (s, pal) => {
        const x = s.metrics;
        return {
          badge: `${x.vpu.toFixed(3)} p.u. · Tap ${x.tapText}`,
          cfg: {
            unit: 'p.u.',
            yMin: 0.92,
            yMax: 1.08,
            band: { yMin: 0.95, yMax: 1.05, color: pal.emerald },
            series: [
              { name: 'V_R', color: pal.phaseR, data: s.waves.vR.arr, unit: 'p.u.', digits: 3, area: false, width: 1.5 },
              { name: 'V_Y', color: pal.phaseY, data: s.waves.vY.arr, unit: 'p.u.', digits: 3, area: false, width: 1.5 },
              { name: 'V_B', color: pal.phaseB, data: s.waves.vB.arr, unit: 'p.u.', digits: 3, area: false, width: 1.5 }
            ]
          }
        };
      }
    });
    addWaveCard(sim, {
      id: 'wave-thermal',
      canvasId: 'sub-thermal',
      title: 'M1 Transformer Thermal · Oil & Hot-Spot (°C)',
      groups: ['waveforms', 'ai'],
      height: 152,
      pill: 'M1 +60 min horizon',
      build: (s, pal) => {
        const x = s.metrics;
        return {
          badge: `M1 risk ${x.m1Risk.toFixed(0)}% · ${Math.max(0, 95 - x.hotSpotC).toFixed(1)}°C headroom`,
          cfg: {
            unit: '°C',
            limitLines: [{ value: 95, label: 'Alarm 95°C', color: pal.crimson }],
            series: [
              { name: 'Top-Oil', color: pal.primary, data: s.waves.oilC.arr, unit: '°C', digits: 1, area: true, width: 1.8 },
              { name: 'Winding Hot-Spot', color: pal.violet, data: s.waves.hotSpotC.arr, unit: '°C', digits: 1, area: false, width: 2 }
            ]
          }
        };
      }
    });
    addPhasorCard(sim, {
      id: 'phasor',
      canvasId: 'sub-phasor',
      title: 'Substation 3-Phase Phasor Diagram',
      pill: 'Unbalance & phase angle',
      height: 182,
      build: (s, pal) => {
        const x = s.metrics;
        const phi = x.pf > 0.01 ? (Math.acos(x.pf) * 180) / Math.PI : 0;
        const magI = clamp(x.iMean / Math.max(1, x.iRated), 0.05, 1);
        return {
          badge: `I ${x.iMean.toFixed(0)} A · PF ${x.pf.toFixed(3)}`,
          cfg: {
            mode: '3phase',
            phiDeg: phi,
            phiLead: false,
            voltages: [
              { label: 'V_R', mag: x.vR, angle: 0, phase: 'R', text: `${(x.vR * s.lvKv).toFixed(1)} kV` },
              { label: 'V_Y', mag: x.vY, angle: -120, phase: 'Y', text: `${(x.vY * s.lvKv).toFixed(1)} kV` },
              { label: 'V_B', mag: x.vB, angle: 120, phase: 'B', text: `${(x.vB * s.lvKv).toFixed(1)} kV` }
            ],
            currents: [
              { label: 'I_R', mag: clamp(x.IR / Math.max(1, x.iRated), 0.05, 1.02), angle: -phi, phase: 'R' },
              { label: 'I_Y', mag: clamp(x.IY / Math.max(1, x.iRated), 0.05, 1.02), angle: -120 - phi, phase: 'Y' },
              { label: 'I_B', mag: clamp(x.IB / Math.max(1, x.iRated), 0.05, 1.02), angle: 120 - phi, phase: 'B' }
            ],
            stats: [
              { label: 'Bus voltage (LV base)', value: `${(x.vpu * s.lvKv).toFixed(2)} kV` },
              { label: 'Phase current avg', value: `${x.iMean.toFixed(0)} A` },
              { label: 'Active / Reactive', value: `${x.pMw.toFixed(1)} MW / ${x.qMvar.toFixed(1)} MVAr` },
              { label: 'Power factor', value: x.pf.toFixed(3) }
            ],
            badge: {
              label: 'Current unbalance · φ',
              value: `${x.imbPct.toFixed(1)}% · φ ${phi.toFixed(1)}°`,
              status: x.imbPct < 3 ? 'optimal' : x.imbPct < 5 ? 'elevated' : 'alarm'
            }
          }
        };
      }
    });
    addBarsCard(sim, {
      id: 'bars-phases',
      canvasId: 'sub-bars',
      title: 'Phase Current & FLISR Backup Tie Headroom',
      groups: ['bars', 'ai'],
      height: 192,
      pill: 'requires_operator_approval: true',
      build: (s, pal) => {
        const x = s.metrics;
        const t1 = x.ties[0];
        const t2 = x.ties[1];
        const cats = ['Phase R', 'Phase Y', 'Phase B', 'Neutral', `Tie ${t1.code}`, `Tie ${t2.code}`];
        const committed = [x.IR, x.IY, x.IB, x.IN, t1.committedA, t2.committedA];
        const headroom = [
          Math.max(0, x.iRated - x.IR),
          Math.max(0, x.iRated - x.IY),
          Math.max(0, x.iRated - x.IB),
          0,
          t1.headroomA,
          t2.headroomA
        ];
        return {
          badge: `I_N ${x.IN.toFixed(1)} A · M2 approval required`,
          cfg: {
            orientation: 'horizontal',
            stacked: true,
            categories: cats,
            unit: 'A-eq',
            digits: 0,
            series: [
              { name: 'Loaded / Committed (A-eq)', color: pal.primary, data: committed },
              { name: 'Available Headroom (A-eq)', color: pal.emerald, data: headroom }
            ]
          }
        };
      }
    });
    addHarmonicCard(sim, {
      canvasId: 'sub-harm',
      title: 'Substation Harmonic Spectrum (IEEE 519)',
      pill: 'IEEE 519 · 5.0% MV',
      build: (s) => {
        const x = s.metrics;
        return {
          harmonics: x.harmonics,
          limit: 5.0,
          limitLabel: 'IEEE 519 · 5.0% MV',
          readouts: [
            { label: 'THD-V', value: `${x.thdV.toFixed(2)}%` },
            { label: 'THD-I', value: `${x.thdI.toFixed(2)}%` }
          ],
          badge: `THD-I ${x.thdI.toFixed(2)}% · THD-V ${x.thdV.toFixed(2)}%`
        };
      }
    });
    addBarsCard(sim, {
      id: 'bars-24h',
      canvasId: 'sub-24h',
      title: '24-Hour Substation Load vs M3 Forecast',
      groups: ['bars', 'ai'],
      height: 158,
      pill: 'M3 forecast overlay',
      build: (s, pal) => {
        const x = s.metrics;
        const slot = x.currentSlot;
        const actual = s.actual24.slice();
        actual[slot] = x.sMva;
        return {
          badge: `M3 MAPE ${s.mape.toFixed(1)}% · ${x.sMva.toFixed(1)} MVA`,
          cfg: {
            categories: HOUR_LABELS,
            unit: 'MVA',
            digits: 1,
            highlightIndex: slot,
            series: [
              { name: 'Actual Load (MVA)', color: pal.primary, data: actual },
              { name: 'M3 Forecast (MVA)', color: pal.violet, data: s.forecast24 }
            ]
          }
        };
      }
    });
    addDonutCard(sim, {
      id: 'donut-mix',
      canvasId: 'sub-donut',
      title: 'Downstream Customer & Feeder Mix',
      groups: ['bars'],
      height: 152,
      pill: 'Customer class share',
      build: (s, pal) => {
        const x = s.metrics;
        const colors = [pal.primary, pal.emerald, pal.amber, pal.violet];
        const items = s.mix.map((it, i) => ({ label: it.label, value: it.value, color: colors[i % colors.length] }));
        return {
          badge: `${x.sMva.toFixed(1)} MVA · ${x.feederCount} feeders`,
          cfg: {
            items,
            unit: '%',
            centerValue: `${x.sMva.toFixed(1)}`,
            centerLabel: 'MVA served',
            centerSub: `${x.feederCount} outgoing bays`
          }
        };
      }
    });
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Suite C — Street & Ward Distribution Transformers
  // ───────────────────────────────────────────────────────────────────────────
  function buildDtCards(sim) {
    addGaugeCard(sim, 'DT Operating Gauges', 'M1 thermal · M5 NTL', (s, pal) => {
      const x = s.metrics;
      return {
        pill: 'M5 · auto_disconnect: false',
        badge: `${x.loadPct.toFixed(1)}% · NTL ${x.ntlRisk.toFixed(0)}`,
        gauges: [
          {
            label: 'DT Loading',
            value: x.loadPct,
            min: 0,
            max: 100,
            unit: '%',
            digits: 1,
            sublabel: `${x.sKva.toFixed(0)} / ${s.kva} kVA`,
            zones: [
              { from: 0, to: 80, color: pal.emerald },
              { from: 80, to: 95, color: pal.amber },
              { from: 95, to: 100, color: pal.crimson }
            ]
          },
          {
            label: 'Winding Temp',
            value: x.hotSpotC,
            min: 20,
            max: 115,
            unit: '°C',
            digits: 1,
            sublabel: 'M1 · Alarm 90°C',
            zones: [
              { from: 20, to: 80, color: pal.emerald },
              { from: 80, to: 90, color: pal.amber },
              { from: 90, to: 115, color: pal.crimson }
            ]
          },
          {
            label: 'M5 NTL Risk',
            value: x.ntlRisk,
            min: 0,
            max: 100,
            unit: 'score',
            digits: 0,
            sublabel: 'Field audit only',
            zones: [
              { from: 0, to: 35, color: pal.emerald },
              { from: 35, to: 65, color: pal.amber },
              { from: 65, to: 100, color: pal.crimson }
            ]
          }
        ]
      };
    });
    addSldCard(sim, 'Distribution Transformer Single-Line Diagram', '11 kV / 415 V · Dyn11', (theme, pal) => {
      const x = sim.metrics;
      const outage = x.breakerOpen;
      return {
        title: 'LIVE STREET DT SLD · 11 kV → 415 V',
        ariaLabel: `${sim.name} live distribution transformer SLD`,
        badge: `${x.homesTotal} homes · ${x.meteredHomes} metered`,
        nodes: [
          {
            id: 'feeder',
            kind: 'grid',
            label: '11 kV Feeder Spur',
            sub: shortName(sim.parentName, 22),
            value: sim.subject.spurLengthM ? `${Number(sim.subject.spurLengthM).toFixed(0)} m spur` : '11 kV',
            state: outage ? 'muted' : 'live'
          },
          {
            id: 'fuse',
            kind: 'fuse',
            label: 'Drop-Out Fuse',
            sub: '11 kV DO fuse',
            value: outage ? 'OPEN' : 'CLOSED',
            state: outage ? 'open' : 'closed'
          },
          {
            id: 'dt',
            kind: 'transformer',
            label: `DT ${sim.kva} kVA`,
            sub: '11 kV / 415 V · Dyn11',
            value: `${x.loadPct.toFixed(1)}% load`,
            state: 'live',
            color: pal.amber
          },
          {
            id: 'pillar',
            kind: 'pillar',
            label: 'LT Pillar Box',
            sub: '415 V distribution',
            value: `${x.vll.toFixed(1)} V`,
            state: 'live',
            color: pal.primary
          },
          {
            id: 'homes',
            kind: 'load',
            label: 'Street Mains · Homes',
            sub: `${x.homesTotal} homes · ${x.meteredHomes} iota-e / ${x.homesUnmetered} WLS`,
            value: `${x.pKw.toFixed(1)} kW`,
            state: outage ? 'muted' : 'live'
          }
        ],
        links: [
          { label: '11 kV spur', energized: !outage },
          { label: '11 kV', energized: !outage },
          { label: '415 V', energized: !outage, state: outage ? 'off' : 'live' },
          { label: '415 V mains', energized: !outage, state: outage ? 'off' : 'live' }
        ],
        note: 'M5 NTL analytics · auto_disconnect: false · field-inspection scoring only'
      };
    });
    addWaveCard(sim, {
      id: 'wave-demand',
      canvasId: 'dt-demand',
      title: 'Transformer Demand · kVA & kW (60 s)',
      groups: ['waveforms'],
      height: 152,
      pill: 'Rated vs 80% optimal',
      build: (s, pal) => {
        const x = s.metrics;
        return {
          badge: `${x.sKva.toFixed(1)} kVA · ${x.loadPct.toFixed(1)}%`,
          cfg: {
            unit: '',
            limitLines: [
              { value: s.kva * 0.8, label: '80% Optimal', color: pal.amber },
              { value: s.kva, label: `Rated ${s.kva} kVA`, color: pal.crimson }
            ],
            series: [
              { name: 'Demand S (kVA)', color: pal.primary, data: s.waves.sKva.arr, unit: 'kVA', digits: 1, width: 2 },
              { name: 'Active P (kW)', color: pal.emerald, data: s.waves.kw.arr, unit: 'kW', digits: 1, area: false, width: 1.6 }
            ]
          }
        };
      }
    });
    addWaveCard(sim, {
      id: 'wave-voltage',
      canvasId: 'dt-voltage',
      title: 'Secondary Voltage 415 V L-L / 240 V L-N · M4 WLS',
      groups: ['waveforms', 'ai'],
      height: 148,
      pill: 'Statutory 390–440 V',
      build: (s, pal) => {
        const x = s.metrics;
        return {
          badge: `${x.vll.toFixed(1)} V LL · ${x.vln.toFixed(1)} V LN`,
          cfg: {
            unit: 'V',
            band: { yMin: 390, yMax: 440, color: pal.emerald },
            series: [{ name: 'V L-L (415 V base)', color: pal.primary, data: s.waves.vll.arr, unit: 'V', digits: 1, width: 2 }]
          }
        };
      }
    });
    addWaveCard(sim, {
      id: 'wave-thermal',
      canvasId: 'dt-thermal',
      title: 'Winding & Top-Oil Thermal · M1 Risk (60 s)',
      groups: ['waveforms', 'ai'],
      height: 150,
      pill: 'M1 thermal risk',
      build: (s, pal) => {
        const x = s.metrics;
        return {
          badge: `M1 headroom ${x.thermalHeadroom.toFixed(1)}°C`,
          cfg: {
            unit: '°C',
            limitLines: [{ value: 90, label: 'Alarm 90°C', color: pal.crimson }],
            series: [
              { name: 'Top-Oil', color: pal.primary, data: s.waves.oilC.arr, unit: '°C', digits: 1, width: 1.7 },
              { name: 'Winding Hot-Spot', color: pal.violet, data: s.waves.hotSpotC.arr, unit: '°C', digits: 1, area: false, width: 2 }
            ]
          }
        };
      }
    });
    addPhasorCard(sim, {
      id: 'phasor',
      canvasId: 'dt-phasor',
      title: 'Secondary 415 V Phasor · R-Y-B & Neutral',
      pill: 'LT phase unbalance',
      height: 182,
      build: (s, pal) => {
        const x = s.metrics;
        const phi = x.pf > 0.01 ? (Math.acos(x.pf) * 180) / Math.PI : 0;
        const vmag = [x.vpu * x.fV[0], x.vpu * x.fV[1], x.vpu * x.fV[2]];
        const imax = Math.max(1, x.iRated);
        return {
          badge: `I_N ${x.IN.toFixed(1)} A · PF ${x.pf.toFixed(3)}`,
          cfg: {
            mode: '3phase',
            phiDeg: phi,
            phiLead: false,
            voltages: [
              { label: 'V_R', mag: vmag[0], angle: 0, phase: 'R', text: `${(x.vln * x.fV[0]).toFixed(1)} V` },
              { label: 'V_Y', mag: vmag[1], angle: -120, phase: 'Y', text: `${(x.vln * x.fV[1]).toFixed(1)} V` },
              { label: 'V_B', mag: vmag[2], angle: 120, phase: 'B', text: `${(x.vln * x.fV[2]).toFixed(1)} V` }
            ],
            currents: [
              { label: 'I_R', mag: clamp(x.IR / imax, 0.03, 1.03), angle: -phi, phase: 'R' },
              { label: 'I_Y', mag: clamp(x.IY / imax, 0.03, 1.03), angle: -120 - phi, phase: 'Y' },
              { label: 'I_B', mag: clamp(x.IB / imax, 0.03, 1.03), angle: 120 - phi, phase: 'B' }
            ],
            stats: [
              { label: 'Secondary V L-L / L-N', value: `${x.vll.toFixed(1)} V / ${x.vln.toFixed(1)} V` },
              { label: 'Phase current avg', value: `${x.iMean.toFixed(1)} A` },
              { label: 'Neutral current I_N', value: `${x.IN.toFixed(1)} A` },
              { label: 'Power factor', value: x.pf.toFixed(3) }
            ],
            badge: {
              label: 'LT voltage unbalance',
              value: `${x.unbPct.toFixed(1)}%`,
              status: x.unbPct < 3 ? 'optimal' : x.unbPct < 5 ? 'elevated' : 'alarm'
            }
          }
        };
      }
    });
    addBarsCard(sim, {
      id: 'bars-phases',
      canvasId: 'dt-phases',
      title: 'Phase R/Y/B Current & Neutral Current (A)',
      groups: ['bars'],
      height: 160,
      pill: 'Rated secondary phase current',
      build: (s, pal) => {
        const x = s.metrics;
        return {
          badge: `I_R ${x.IR.toFixed(1)} A · I_N ${x.IN.toFixed(1)} A`,
          cfg: {
            orientation: 'vertical',
            categories: ['Phase R', 'Phase Y', 'Phase B', 'Neutral'],
            unit: 'A',
            digits: 1,
            showValues: true,
            barColors: [pal.phaseR, pal.phaseY, pal.phaseB, pal.muted],
            limitLines: [{ value: x.iRated, label: `Rated I ${x.iRated.toFixed(0)} A`, color: pal.crimson }],
            series: [{ name: 'Live Current (A)', color: pal.primary, data: [x.IR, x.IY, x.IB, x.IN] }]
          }
        };
      }
    });
    addDonutCard(sim, {
      id: 'donut-loss',
      canvasId: 'dt-donut',
      title: 'M5 AT&C Loss Decomposition',
      groups: ['bars', 'ai'],
      height: 152,
      pill: 'Field Audit Only · auto_disconnect: false',
      build: (s, pal) => {
        const x = s.metrics;
        return {
          badge: `NTL ${x.ntlLoss.toFixed(1)}% · AT&C ${(x.techLoss + x.ntlLoss).toFixed(1)}%`,
          cfg: {
            items: [
              { label: 'Delivered Billed', value: x.deliveredPct, color: pal.emerald },
              { label: 'Technical I²R Loss', value: x.techLoss, color: pal.amber },
              { label: 'Suspected NTL Loss', value: x.ntlLoss, color: pal.crimson }
            ],
            unit: '%',
            centerValue: `${(x.techLoss + x.ntlLoss).toFixed(1)}%`,
            centerLabel: 'AT&C loss',
            centerSub: 'M5 field audit'
          }
        };
      }
    });
    addHarmonicCard(sim, {
      canvasId: 'dt-harm',
      title: 'LT Street Harmonic Spectrum · Triplen H3 Focus',
      pill: 'IEEE 519 · 5.0% LT',
      build: (s) => {
        const x = s.metrics;
        return {
          harmonics: x.harmonics,
          limit: 5.0,
          limitLabel: 'IEEE 519 · 5.0% LT',
          readouts: [
            { label: 'THD-V', value: `${x.thdV.toFixed(2)}%` },
            { label: 'THD-I', value: `${x.thdI.toFixed(2)}%` }
          ],
          badge: `THD-I ${x.thdI.toFixed(2)}% · H3 triplen`
        };
      }
    });
    addScatterCard(sim, {
      canvasId: 'dt-scatter',
      title: 'M4 WLS Observability & Residuals (±3σ)',
      height: 182,
      pill: 'M4 WLS · chi² ±3σ band',
      build: (s) => {
        const st = s.scatter.stats;
        return {
          badge: `RMSE ${st.rmse} p.u. · ${st.meteredPct}% metered`,
          cfg: {
            points: s.scatter.points,
            stats: { rmse: st.rmse, inBandPct: st.inBandPct },
            sigmaPu: s.scatter.sigmaPu
          }
        };
      }
    });
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Suite D — Renewable & Storage DER
  // ───────────────────────────────────────────────────────────────────────────
  function buildDerCards(sim) {
    addGaugeCard(sim, 'DER Operating Gauges', 'IEEE 1547 · M3 dispatch', (s, pal) => {
      const x = s.metrics;
      return {
        pill: s.isBess ? 'BESS · ToU arbitrage' : 'M3 MILP · 0 kWh curtailed',
        badge: `${s.kind.toUpperCase()} · ${x.efficiency.toFixed(1)}% eff`,
        gauges: [
          {
            label: 'Live Dispatch',
            value: x.dispatchPct,
            min: 0,
            max: 100,
            unit: '%',
            digits: 1,
            sublabel: `${x.absPowerMw.toFixed(2)} / ${s.ratedMw} MW`,
            zones: [
              { from: 0, to: 85, color: pal.emerald },
              { from: 85, to: 98, color: pal.amber },
              { from: 98, to: 100, color: pal.crimson }
            ]
          },
          s.isBess
            ? {
                label: 'BESS SoC',
                value: x.socPct,
                min: 0,
                max: 100,
                unit: '%',
                digits: 1,
                sublabel: `${s.ratedMwh} MWh · 20% floor`,
                zones: [
                  { from: 0, to: 20, color: pal.crimson },
                  { from: 20, to: 90, color: pal.emerald },
                  { from: 90, to: 100, color: pal.amber }
                ]
              }
            : {
                label: s.kind === 'solar' ? 'Irradiance Factor' : 'Wind Factor',
                value: x.envPct,
                min: 0,
                max: 100,
                unit: '%',
                digits: 0,
                sublabel: s.kind === 'solar' ? 'GHI · solar window' : 'Hub-height 65 m wind',
                zones: [
                  { from: 0, to: 20, color: pal.amber },
                  { from: 20, to: 85, color: pal.emerald },
                  { from: 85, to: 100, color: pal.amber }
                ]
              },
          {
            label: 'Inverter Efficiency',
            value: x.efficiency,
            min: 88,
            max: 100,
            unit: '%',
            digits: 1,
            sublabel: 'IEEE 1547 compliant',
            zones: [
              { from: 88, to: 94, color: pal.amber },
              { from: 94, to: 100, color: pal.emerald }
            ]
          }
        ]
      };
    });
    addSldCard(sim, 'DER / Microgrid Single-Line Diagram', 'Bidirectional inverter · PCC', (theme, pal) => {
      const x = sim.metrics;
      const outage = x.breakerOpen;
      const switchNode = {
        id: 'pcc-cb',
        kind: 'breaker',
        label: 'PCC Breaker',
        sub: String(sim.subject.voltage || '33 kV'),
        value: outage ? 'OPEN' : 'CLOSED',
        state: outage ? 'open' : 'closed'
      };
      const gridNode = {
        id: 'pcc',
        kind: 'grid',
        label: 'PCC → Feeder',
        sub: shortName(sim.parentName, 22),
        value: `Q ${x.qMvar >= 0 ? '+' : ''}${x.qMvar.toFixed(2)} MVAr`,
        state: outage ? 'muted' : 'live'
      };
      const transNode = {
        id: 'xfm',
        kind: 'transformer',
        label: 'Isolation / Step-Up Xfmr',
        sub: '0.69 / 33 kV',
        value: `${x.S.toFixed(2)} MVA`,
        state: 'live',
        color: pal.violet
      };
      let nodes;
      if (sim.isBess) {
        nodes = [
          {
            id: 'bess',
            kind: 'battery',
            label: 'LFP Battery Rack',
            sub: `${sim.ratedMwh} MWh · ${x.socPct.toFixed(1)}% SoC`,
            value: `${x.powerMw >= 0 ? '+' : ''}${x.powerMw.toFixed(2)} MW`,
            state: 'live',
            color: pal.emerald
          },
          {
            id: 'inv',
            kind: 'inverter',
            label: 'Grid-Forming Inverter',
            sub: `DC/AC · ${x.efficiency.toFixed(1)}%`,
            value: `${x.absPowerMw.toFixed(2)} MW`,
            state: 'live',
            color: pal.primary
          },
          transNode,
          switchNode,
          gridNode
        ];
      } else if (sim.kind === 'solar') {
        nodes = [
          {
            id: 'pv',
            kind: 'solar',
            label: 'PV Array',
            sub: `${x.envPct.toFixed(0)}% irradiance`,
            value: `${sim.ratedMw} MWp`,
            state: 'live',
            color: pal.amber
          },
          {
            id: 'inv',
            kind: 'inverter',
            label: 'String Inverter',
            sub: `MPPT · ${x.efficiency.toFixed(1)}% eff`,
            value: `${x.absPowerMw.toFixed(2)} MW`,
            state: 'live',
            color: pal.primary
          },
          transNode,
          switchNode,
          gridNode
        ];
      } else {
        nodes = [
          {
            id: 'wind',
            kind: 'wind',
            label: 'Wind Turbines',
            sub: `65 m pylons · ${x.envPct.toFixed(0)}%`,
            value: `${sim.ratedMw} MW`,
            state: 'live',
            color: pal.primary
          },
          {
            id: 'inv',
            kind: 'inverter',
            label: 'Full-Converter',
            sub: `AC/DC/AC · ${x.efficiency.toFixed(1)}%`,
            value: `${x.absPowerMw.toFixed(2)} MW`,
            state: 'live',
            color: pal.violet
          },
          transNode,
          switchNode,
          gridNode
        ];
      }
      return {
        title: `LIVE DER SLD · ${sim.kind.toUpperCase()} · PCC`,
        ariaLabel: `${sim.name} live DER single-line diagram`,
        badge: `${sim.kind.toUpperCase()} · ${x.efficiency.toFixed(1)}% eff`,
        nodes,
        links: [
          { label: sim.isBess ? 'DC' : 'DC/AC', bidirectional: sim.isBess, energized: !outage },
          { label: '0.69 / 33 kV', energized: !outage },
          { label: '33 kV', energized: !outage },
          { label: 'PCC', energized: !outage, state: outage ? 'off' : 'live' }
        ]
      };
    });
    addWaveCard(sim, {
      id: 'wave-power',
      canvasId: 'der-power',
      title: sim.isBess ? 'BESS Charge / Discharge Power (MW, 60 s)' : 'Live Generation vs M3 Forecast (MW, 60 s)',
      groups: ['waveforms'],
      height: 154,
      pill: sim.isBess ? 'Centered zero-axis · MW' : 'M3 forecast vs live',
      build: (s, pal) => {
        const x = s.metrics;
        if (s.isBess) {
          return {
            badge: `${x.powerMw >= 0 ? 'Discharging ' : 'Charging '}${x.absPowerMw.toFixed(2)} MW`,
            cfg: {
              unit: 'MW',
              series: [
                {
                  name: '+Discharge / −Charge',
                  data: s.waves.powerMw.arr,
                  splitSign: true,
                  positiveColor: pal.emerald,
                  negativeColor: pal.primary,
                  unit: 'MW',
                  digits: 2,
                  width: 2
                }
              ]
            }
          };
        }
        const fc = s.waves.forecastMw.arr[59];
        return {
          badge: `${x.absPowerMw.toFixed(2)} MW · fcst ${fc.toFixed(2)} MW`,
          cfg: {
            unit: 'MW',
            series: [
              { name: 'Live Output', color: pal.primary, data: s.waves.powerMw.arr, unit: 'MW', digits: 2, width: 2 },
              { name: 'M3 Forecast', color: pal.violet, data: s.waves.forecastMw.arr, unit: 'MW', digits: 2, dash: [4, 3], area: false, width: 1.6 }
            ]
          }
        };
      }
    });
    if (sim.isBess) {
      addWaveCard(sim, {
        id: 'wave-soc',
        canvasId: 'der-soc',
        title: 'BESS State of Charge · 20% Reserve / 90% Ceiling',
        groups: ['waveforms', 'ai'],
        height: 150,
        pill: '20–90% operating band',
        build: (s, pal) => {
          const x = s.metrics;
          return {
            badge: `SoC ${x.socPct.toFixed(1)}% · ${s.ratedMwh} MWh`,
            cfg: {
              unit: '%',
              yMin: 0,
              yMax: 100,
              band: { yMin: 20, yMax: 90, color: pal.emerald, opacity: 0.08 },
              limitLines: [
                { value: 20, label: '20% Reserve Floor', color: pal.crimson },
                { value: 90, label: '90% Upper SoC', color: pal.amber }
              ],
              series: [{ name: 'State of Charge', color: pal.emerald, data: s.waves.socPct.arr, unit: '%', digits: 1, width: 2 }]
            }
          };
        }
      });
    } else {
      addWaveCard(sim, {
        id: 'wave-fcst',
        canvasId: 'der-fcst',
        title: 'Actual vs Forecast · Cloud-Transient Envelope (MW)',
        groups: ['waveforms', 'ai'],
        height: 150,
        pill: 'Cloud-transient envelope',
        build: (s, pal) => {
          const x = s.metrics;
          const fc = s.waves.forecastMw.arr;
          const lower = [];
          const upper = [];
          for (let i = 0; i < fc.length; i += 1) {
            const w = 0.1 + 0.045 * Math.abs(Math.sin(i * 0.65 + s.envPhase));
            lower.push(Math.max(0, fc[i] * (1 - w)));
            upper.push(fc[i] * (1 + w));
          }
          return {
            badge: `${x.absPowerMw.toFixed(2)} MW · band ±10–14%`,
            cfg: {
              unit: 'MW',
              band: { lower, upper, color: pal.primary, opacity: 0.12 },
              series: [
                { name: 'Actual Output', color: pal.primary, data: s.waves.powerMw.arr, unit: 'MW', digits: 2, width: 2 },
                { name: 'Forecast', color: pal.violet, data: s.waves.forecastMw.arr, unit: 'MW', digits: 2, dash: [4, 3], area: false, width: 1.5 }
              ]
            }
          };
        }
      });
    }
    addBarsCard(sim, {
      id: 'bars-24h',
      canvasId: 'der-24h',
      title: 'M3 24-Hour MILP Dispatch & ToU Arbitrage',
      groups: ['bars', 'ai'],
      height: 158,
      pill: 'Curtailment 0.00 kWh',
      build: (s, pal) => {
        const x = s.metrics;
        const slot = x.currentSlot;
        let series;
        if (s.isBess) {
          const charge = s.slotVar.map((v) => (v < 0 ? -v * s.ratedMw : 0));
          const discharge = s.slotVar.map((v) => (v > 0 ? v * s.ratedMw : 0));
          series = [
            { name: 'Off-Peak Charge (MW)', color: pal.primary, data: charge },
            { name: 'Peak / Support Discharge (MW)', color: pal.emerald, data: discharge }
          ];
        } else {
          const forecast = s.diurnal12.map((f) => s.ratedMw * (x.envPct / 100) * f);
          const actual = forecast.map((v, i) => (v === 0 ? 0 : v * (0.93 + 0.11 * Math.abs(Math.sin(i * 1.9 + s.envPhase)))));
          series = [
            { name: 'M3 Forecast Dispatch (MW)', color: pal.primary, data: forecast },
            { name: 'Actual Profile (MW)', color: pal.emerald, data: actual }
          ];
        }
        return {
          badge: `₹${s.savingLakh}L/yr ToU · 0.00 kWh curtailed`,
          cfg: {
            categories: HOUR_LABELS,
            unit: 'MW',
            digits: 2,
            highlightIndex: slot,
            series
          }
        };
      }
    });
    addPhasorCard(sim, {
      id: 'phasor',
      canvasId: 'der-phasor',
      title: 'PCC Inverter Phasor · PF & Volt-VAR Support',
      pill: 'Grid-forming inverter',
      height: 182,
      build: (s, pal) => {
        const x = s.metrics;
        const phi = x.pf > 0.01 ? (Math.acos(x.pf) * 180) / Math.PI : 0;
        const magI = clamp((x.dispatchPct / 100) * 0.8 + 0.15, 0.1, 1.0);
        return {
          badge: `PF ${x.pf.toFixed(3)} leading · Q ${x.qMvar.toFixed(2)} MVAr`,
          cfg: {
            mode: '3phase',
            phiDeg: phi,
            phiLead: true,
            voltages: [
              { label: 'V_R', mag: x.vpu, angle: 0, phase: 'R', text: `${(x.vpu * s.pccKv).toFixed(2)} kV` },
              { label: 'V_Y', mag: x.vpu * 0.999, angle: -120, phase: 'Y', text: `${(x.vpu * 0.999 * s.pccKv).toFixed(2)} kV` },
              { label: 'V_B', mag: x.vpu * 1.001, angle: 120, phase: 'B', text: `${(x.vpu * 1.001 * s.pccKv).toFixed(2)} kV` }
            ],
            currents: [
              { label: 'I_R', mag: magI, angle: phi, phase: 'R' },
              { label: 'I_Y', mag: magI, angle: -120 + phi, phase: 'Y' },
              { label: 'I_B', mag: magI, angle: 120 + phi, phase: 'B' }
            ],
            stats: [
              { label: 'PCC voltage', value: `${x.pccKv.toFixed(2)} kV` },
              { label: 'Active power', value: `${x.absPowerMw.toFixed(2)} MW` },
              { label: 'Reactive support', value: `Q ${x.qMvar >= 0 ? '+' : ''}${x.qMvar.toFixed(2)} MVAr` },
              { label: 'Power factor', value: `${x.pf.toFixed(3)} leading` }
            ],
            badge: {
              label: 'Inverter mode',
              value: `Volt-VAR · φ ${phi.toFixed(1)}°`,
              status: 'optimal'
            }
          }
        };
      }
    });
    addHarmonicCard(sim, {
      canvasId: 'der-harm',
      title: 'Inverter Switching Harmonics (IEEE 1547)',
      pill: 'IEEE 1547 · <3.0%',
      build: (s) => {
        const x = s.metrics;
        return {
          harmonics: x.harmonics,
          limit: 3.0,
          limitLabel: 'IEEE 1547 · <3.0% IHD',
          readouts: [
            { label: 'THD-V', value: `${x.thdV.toFixed(2)}%` },
            { label: 'THD-I', value: `${x.thdI.toFixed(2)}%` }
          ],
          badge: `THD-I ${x.thdI.toFixed(2)}% · THD-V ${x.thdV.toFixed(2)}%`
        };
      }
    });
    addDonutCard(sim, {
      id: 'donut-der',
      canvasId: 'der-donut',
      title: 'M3 Energy Allocation & Reserve Headroom',
      groups: ['bars', 'ai'],
      height: 152,
      pill: 'M3 allocation',
      build: (s, pal) => {
        const colors = [pal.primary, pal.emerald, pal.amber, pal.muted];
        const zeroItem = s.allocation.find((a) => a.value === 0);
        const items = s.allocation.map((it, i) => ({ label: it.label, value: it.value, color: colors[i % colors.length] }));
        return {
          badge: `Reserve ${s.allocation[2].value.toFixed(0)}% · shift ${s.allocation[0].value.toFixed(0)}% · 0% curtailed`,
          cfg: {
            items,
            unit: '%',
            centerValue: zeroItem ? '0.0%' : `${s.allocation[0].value.toFixed(1)}%`,
            centerLabel: 'Curtailed',
            centerSub: 'M3 MILP dispatch'
          }
        };
      }
    });
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Suite E — Individual Homes, Offices & Buildings
  // ───────────────────────────────────────────────────────────────────────────
  function buildBuildingCards(sim) {
    const profileLabel = sim.profileLabel;
    addGaugeCard(sim, 'Building Service Gauges', sim.singlePhase ? '230 V 1ø service' : '415 V 3ø service', (s, pal) => {
      const x = s.metrics;
      return {
        pill: s.metered ? 'Ecrio iota-e direct' : 'M4 WLS state-estimated',
        badge: `${x.liveKw.toFixed(2)} kW · ${x.vln.toFixed(1)} V`,
        gauges: [
          {
            label: 'Building Demand',
            value: x.pct,
            min: 0,
            max: 100,
            unit: '%',
            digits: 1,
            sublabel: `${x.liveKw.toFixed(2)} / ${s.sanctionedKw} kW`,
            zones: [
              { from: 0, to: 80, color: pal.emerald },
              { from: 80, to: 95, color: pal.amber },
              { from: 95, to: 100, color: pal.crimson }
            ]
          },
          {
            label: 'Service Voltage',
            value: x.vln,
            min: 200,
            max: 260,
            unit: 'V',
            digits: 1,
            sublabel: `${x.vpu.toFixed(3)} p.u. · 230 V L-N`,
            zones: [
              { from: 200, to: 210, color: pal.crimson },
              { from: 210, to: 216, color: pal.amber },
              { from: 216, to: 244, color: pal.emerald },
              { from: 244, to: 250, color: pal.amber },
              { from: 250, to: 260, color: pal.crimson }
            ]
          },
          {
            label: 'Power Factor',
            value: x.pf,
            min: 0.8,
            max: 1.0,
            unit: 'cos φ',
            digits: 3,
            sublabel: `φ ${x.phi.toFixed(1)}° · ${s.singlePhase ? '1ø' : '3ø'} service`,
            zones: [
              { from: 0.8, to: 0.85, color: pal.crimson },
              { from: 0.85, to: 0.9, color: pal.amber },
              { from: 0.9, to: 1.0, color: pal.emerald }
            ]
          }
        ]
      };
    });
    addSldCard(sim, 'Service Entry & Metering Single-Line Diagram', sim.singlePhase ? '230 V 1ø service' : '415 V 3ø service', (theme, pal) => {
      const x = sim.metrics;
      const topEndUse = sim.endUse[0] ? `${sim.endUse[0].label} ${sim.endUse[0].value.toFixed(0)}%` : 'Mixed load';
      const secondEndUse = sim.endUse[1] ? `${sim.endUse[1].label} ${sim.endUse[1].value.toFixed(0)}%` : '';
      return {
        title: `LIVE SERVICE SLD · ${sim.singlePhase ? '230 V 1ø' : '415 V 3ø'} · ${sim.metered ? 'IOTA-E' : 'M4 WLS'}`,
        ariaLabel: `${sim.name} live service entry single-line diagram`,
        badge: `${sim.metered ? 'iota-e metered' : 'M4 WLS ±1.5%'} · ${sim.dropLen.toFixed(1)} m drop`,
        nodes: [
          {
            id: 'dt',
            kind: 'transformer',
            label: `Street DT ${sim.dtKva} kVA`,
            sub: `${sim.dtId}${sim.dtLoadPct ? ` · ${sim.dtLoadPct}% load` : ''}`,
            value: '11 kV / 415 V',
            state: 'live',
            color: pal.amber
          },
          {
            id: 'main',
            kind: 'bus',
            label: '415 V Street Main',
            sub: 'LT distribution main',
            value: `${x.vll.toFixed(0)} V L-L`,
            state: x.breakerOpen ? 'muted' : 'live'
          },
          {
            id: 'meter',
            kind: 'meter',
            label: sim.metered ? 'Ecrio iota-e' : 'M4 WLS Meter',
            sub: sim.metered ? 'Direct smart meter' : 'Virtual state-estimated',
            value: sim.metered ? '● METERED' : 'WLS ±1.5%',
            state: sim.metered ? 'metered' : 'live',
            color: sim.metered ? pal.emerald : pal.primary
          },
          {
            id: 'mdb',
            kind: 'pillar',
            label: 'Main DB (MDB)',
            sub: `${sim.singlePhase ? '230 V 1ø' : '415 V 3ø'} · PF ${x.pf.toFixed(2)}`,
            value: `${x.liveKw.toFixed(2)} kW`,
            state: 'live'
          },
          {
            id: 'circuits',
            kind: 'load',
            label: 'Sub-Circuits',
            sub: shortName(`${topEndUse} · ${secondEndUse}`, 27),
            value: `${x.pct.toFixed(0)}% load`,
            state: 'live'
          }
        ],
        links: [
          { label: '415 V', energized: !x.breakerOpen },
          { label: `${sim.dropLen.toFixed(1)} m drop`, energized: !x.breakerOpen, color: sim.metered ? pal.emerald : pal.primary },
          { label: sim.singlePhase ? '1ø 230 V' : '3ø 415 V', energized: !x.breakerOpen },
          { label: 'branch circuits', energized: !x.breakerOpen, state: x.breakerOpen ? 'off' : 'live' }
        ],
        note: sim.metered
          ? `Ecrio iota-e direct telemetry · ±0.2% · service drop ${sim.dropLen.toFixed(1)} m`
          : `M4 WLS state-estimated · ±1.5% confidence envelope · RMSE ${sim.rmse.toFixed(4)} p.u.`
      };
    });
    addWaveCard(sim, {
      id: 'wave-power',
      canvasId: 'bld-power',
      title: 'Building Power Consumption (kW, 60 s)',
      groups: ['waveforms'],
      height: 154,
      pill: `${profileLabel} class · 60 s`,
      build: (s, pal) => {
        const x = s.metrics;
        return {
          badge: `${x.liveKw.toFixed(2)} kW · ${x.pct.toFixed(1)}%`,
          cfg: {
            unit: 'kW',
            limitLines: [{ value: s.sanctionedKw, label: `Sanctioned ${s.sanctionedKw} kW`, color: pal.crimson }],
            series: [{ name: 'Live Demand', color: pal.primary, data: s.waves.kw.arr, unit: 'kW', digits: 2, width: 2 }]
          }
        };
      }
    });
    addWaveCard(sim, {
      id: 'wave-voltage',
      canvasId: 'bld-voltage',
      title: sim.metered
        ? 'Service Voltage 230 V L-N · Direct Telemetry'
        : 'Service Voltage 230 V L-N · M4 WLS ±1.5% Band',
      groups: ['waveforms', 'ai'],
      height: 150,
      pill: sim.metered ? 'Ecrio iota-e direct ±0.2%' : 'M4 WLS ±1.5% envelope',
      build: (s, pal) => {
        const x = s.metrics;
        const data = s.waves.voltLn.arr;
        if (s.metered) {
          return {
            badge: `${x.vln.toFixed(1)} V · ±0.2% direct`,
            cfg: {
              unit: 'V',
              band: { lower: data.map((v) => v * 0.998), upper: data.map((v) => v * 1.002), color: pal.emerald, opacity: 0.18 },
              series: [{ name: 'V L-N (iota-e)', color: pal.emerald, data, unit: 'V', digits: 2, width: 2 }]
            }
          };
        }
        return {
          badge: `${x.vln.toFixed(1)} V · RMSE ${s.rmse.toFixed(4)} p.u.`,
          cfg: {
            unit: 'V',
            band: { lower: data.map((v) => v * 0.985), upper: data.map((v) => v * 1.015), color: pal.primary, opacity: 0.14 },
            series: [{ name: 'V L-N (M4 WLS estimate)', color: pal.primary, data, unit: 'V', digits: 2, width: 2 }]
          }
        };
      }
    });
    addBarsCard(sim, {
      id: 'bars-24h',
      canvasId: 'bld-24h',
      title: '24-Hour Building Demand vs Typical Class Profile',
      groups: ['bars', 'ai'],
      height: 158,
      pill: `M3 class curve · ${profileLabel}`,
      build: (s, pal) => {
        const x = s.metrics;
        const slot = x.currentSlot;
        const actual = s.profileNorm12.map((v, i) => s.baseLoadKw * v * s.slotNoise[i]);
        actual[slot] = x.liveKw;
        const typical = s.profileNorm12.map((v) => s.baseLoadKw * v);
        return {
          badge: `${profileLabel} · live ${x.liveKw.toFixed(2)} kW`,
          cfg: {
            categories: HOUR_LABELS,
            unit: 'kW',
            digits: 2,
            highlightIndex: slot,
            series: [
              { name: 'Actual Demand (kW)', color: pal.primary, data: actual },
              { name: `Typical ${profileLabel} Curve (kW)`, color: pal.violet, data: typical }
            ]
          }
        };
      }
    });
    addDonutCard(sim, {
      id: 'donut-enduse',
      canvasId: 'bld-donut',
      title: 'Estimated End-Use Load Split',
      groups: ['bars'],
      height: 152,
      pill: 'End-use breakdown',
      build: (s, pal) => {
        const x = s.metrics;
        const colors = [pal.primary, pal.emerald, pal.amber, pal.violet];
        const items = s.endUse.map((it, i) => ({ label: it.label, value: it.value, color: colors[i % colors.length] }));
        return {
          badge: `${s.endUse[0].label} ${s.endUse[0].value.toFixed(0)}% · ${profileLabel}`,
          cfg: {
            items,
            unit: '%',
            centerValue: `${x.liveKw.toFixed(1)} kW`,
            centerLabel: 'Live demand',
            centerSub: `${s.sanctionedKw} kW sanctioned`
          }
        };
      }
    });
    addPhasorCard(sim, {
      id: 'phasor',
      canvasId: 'bld-phasor',
      title: sim.singlePhase ? '230 V Single-Phase Service Phasor' : '415 V 3-Phase Balanced Service Phasor',
      pill: `${profileLabel} load`,
      height: 182,
      build: (s, pal) => {
        const x = s.metrics;
        const phi = x.phi;
        if (s.singlePhase) {
          const phaseColor = s.phase === 'R' ? pal.phaseR : s.phase === 'Y' ? pal.phaseY : pal.phaseB;
          return {
            badge: `230 V · 1ø · φ ${phi.toFixed(1)}° lag`,
            cfg: {
              mode: '1phase',
              phiDeg: phi,
              phiLead: false,
              voltages: [
                { label: `${s.phase} V`, mag: clamp(x.vpu, 0.82, 1.1), angle: 0, phase: s.phase, text: `${x.vln.toFixed(1)} V` }
              ],
              currents: [
                {
                  label: `${s.phase} I`,
                  mag: clamp((x.pct / 100) * 0.85 + 0.12, 0.08, 1.0),
                  angle: -phi,
                  phase: s.phase,
                  text: `${x.currentA.toFixed(1)} A`
                }
              ],
              stats: [
                { label: 'Service voltage L-N', value: `${x.vln.toFixed(1)} V` },
                { label: 'Load current', value: `${x.currentA.toFixed(1)} A` },
                { label: 'Active power', value: `${x.liveKw.toFixed(2)} kW` },
                { label: 'Power factor', value: x.pf.toFixed(3) }
              ],
              badge: {
                label: 'Connection type',
                value: '230 V · Single-phase',
                status: 'optimal'
              }
            }
          };
        }
        const magI = clamp((x.pct / 100) * 0.82 + 0.12, 0.08, 1.0);
        return {
          badge: `415 V · 3ø · φ ${phi.toFixed(1)}° lag`,
          cfg: {
            mode: '3phase',
            phiDeg: phi,
            phiLead: false,
            voltages: [
              { label: 'V_R', mag: x.vpu, angle: 0, phase: 'R', text: `${x.vln.toFixed(1)} V` },
              { label: 'V_Y', mag: x.vpu * 0.999, angle: -120, phase: 'Y', text: `${(x.vln * 0.999).toFixed(1)} V` },
              { label: 'V_B', mag: x.vpu * 1.001, angle: 120, phase: 'B', text: `${(x.vln * 1.001).toFixed(1)} V` }
            ],
            currents: [
              { label: 'I_R', mag: magI, angle: -phi, phase: 'R' },
              { label: 'I_Y', mag: magI, angle: -120 - phi, phase: 'Y' },
              { label: 'I_B', mag: magI, angle: 120 - phi, phase: 'B' }
            ],
            stats: [
              { label: 'Service voltage L-L / L-N', value: `${x.vll.toFixed(1)} V / ${x.vln.toFixed(1)} V` },
              { label: 'Line current', value: `${x.currentA.toFixed(1)} A` },
              { label: 'Active power', value: `${x.liveKw.toFixed(2)} kW` },
              { label: 'Power factor', value: x.pf.toFixed(3) }
            ],
            badge: {
              label: 'Connection type',
              value: '415 V · 3-phase balanced',
              status: 'optimal'
            }
          }
        };
      }
    });
    addHarmonicCard(sim, {
      canvasId: 'bld-harm',
      title: 'Consumer Load Harmonics · SMPS / Inverter AC',
      pill: 'IEEE 519 · 5.0%',
      build: (s) => {
        const x = s.metrics;
        return {
          harmonics: x.harmonics,
          limit: 5.0,
          limitLabel: 'IEEE 519 · 5.0%',
          readouts: [
            { label: 'THD-V', value: `${x.thdV.toFixed(2)}%` },
            { label: 'THD-I', value: `${x.thdI.toFixed(2)}%` }
          ],
          badge: `THD-I ${x.thdI.toFixed(2)}% · THD-V ${x.thdV.toFixed(2)}%`
        };
      }
    });
    addHeatmapCard(sim, {
      canvasId: 'bld-heat',
      height: 86,
      title: '24-Hour Consumption & Thermal Comfort Strip',
      pill: 'Peak tariff 18–22h',
      build: (s) => {
        const x = s.metrics;
        const slots = s.profileNorm24.map((nf, h) =>
          clamp(nf * (0.42 + (x.pct / 100) * 0.55) * 78 + 8 + s.heatVar[h], 6, 98)
        );
        slots[x.currentHour] = x.heatNow !== undefined ? x.heatNow : clamp(x.pct, 6, 98);
        return {
          badge: `${profileLabel} · ${x.pct.toFixed(0)}% demand now`,
          cfg: {
            slots,
            currentIndex: x.currentHour,
            unit: '%',
            metricLabel: '24H COMFORT / LOAD INTENSITY · %',
            warn: 70,
            high: 85
          }
        };
      }
    });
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

  function updatePauseUI() {
    if (!refs) return;
    const paused = state.paused;
    refs.live.classList.toggle('is-paused', paused);
    refs.liveText.textContent = paused ? 'PAUSED' : 'LIVE 1 Hz';
    refs.pause.textContent = paused ? '▶ Live' : '⏸ Pause';
    refs.pause.title = paused ? 'Resume live stream' : 'Pause live stream';
    refs.pause.setAttribute('aria-label', paused ? 'Resume live stream' : 'Pause live stream');
    refs.pause.setAttribute('aria-pressed', String(paused));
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
    renderKpis();
    redrawCharts();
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
    panelEl.classList.add('is-open');
    panelEl.setAttribute('aria-hidden', 'false');
    panelEl.dataset.open = 'true';
    document.body.classList.add('telemetry-open');
    renderHeader();
    renderKpis();
    buildCardsForSuite(sim);
    renderJourney();
    updatePauseUI();
    setTabButtons();
    applyTabFilter();
    redrawCharts();
    window.requestAnimationFrame(() => {
      if (state.open) redrawCharts();
    });
    startTicker();
    return true;
  }

  function close() {
    stopTicker();
    state.open = false;
    state.paused = false;
    state.tab = 'all';
    state.active = null;
    state.sim = null;
    state.journeyExpanded = false;
    if (panelEl) {
      panelEl.classList.remove('is-open');
      panelEl.setAttribute('aria-hidden', 'true');
      panelEl.dataset.open = 'false';
    }
    document.body.classList.remove('telemetry-open');
    if (refs) {
      refs.grid.innerHTML = '';
      refs.journey.hidden = true;
      refs.journeyToggle.setAttribute('aria-expanded', 'false');
      refs.journeyChev.textContent = '▾';
      if (state.lastMetrics) {
        // Preserve last snapshot for summary but clear active asset.
      }
    }
    state.charts = [];
    setTabButtons();
    return true;
  }

  function setPaused(paused) {
    state.paused = Boolean(paused);
    if (state.open) {
      if (state.paused) stopTicker();
      else startTicker();
    }
    updatePauseUI();
    return state.paused;
  }

  function setTab(tabId) {
    if (!TABS.some((t) => t.id === tabId)) return false;
    state.tab = tabId;
    setTabButtons();
    if (state.open) applyTabFilter();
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
    const visibleTitles = state.charts.filter((c) => !c.card.hidden).map((c) => c.title);
    return {
      open: state.open,
      suite: state.sim ? state.sim.suite : null,
      tab: state.tab,
      paused: state.paused,
      canvasCount: panelEl ? panelEl.querySelectorAll('canvas').length : 0,
      svgCount: panelEl ? panelEl.querySelectorAll('svg').length : 0,
      cardTitles: state.charts.map((c) => c.title),
      visibleCardTitles: visibleTitles,
      latestMetrics: state.sim ? { ...state.sim.metrics } : state.lastMetrics ? { ...state.lastMetrics } : null,
      tickCount: state.tickCount,
      activeAsset: getActiveAsset(),
      theme: state.theme
    };
  }

  function setOverride(assetId, overrides) {
    if (!assetId || !overrides || typeof overrides !== 'object') return false;
    const id = String(assetId);
    const merged = { ...(state.overrides.get(id) || {}), ...overrides };
    state.overrides.set(id, merged);
    if (state.sim && state.sim.id === id) {
      state.sim.refresh(false);
      state.lastMetrics = { ...state.sim.metrics };
      renderKpis();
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
      renderKpis();
      redrawCharts();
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
    setOverride,
    clearOverrides
  };
  window.TELEMETRY_PALETTES = window.TELEMETRY_PALETTES || TELEMETRY_PALETTES;
})();
