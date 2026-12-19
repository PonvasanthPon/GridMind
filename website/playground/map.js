/*
 * GRIDMIND · Greater Chennai 6-Tier Power Grid Atlas
 * Step 02 — full-city multi-tier MapLibre GL JS controller.
 *
 * Public integration hook: window.GRIDMIND_MAP
 *   .map                         MapLibre Map instance
 *   .data                        Static grid + boundary contract
 *   .distribution                Full 6-tier distribution dataset
 *   .topology                    Topology engine
 *   .connector                   415 V building-drop connector
 *   .assets                      Flattened asset metadata
 *   .getAsset(id)                Look up an asset by ID
 *   .selectAsset(id, options?)   Highlight + open the asset card ({ fly = false })
 *   .closePopup()                Close the detail card and clear selection/trace
 *   .on(event, handler)          Subscribe to map events
 *   .off(event, handler)         Unsubscribe
 *   .setLayerVisibility(key, on) Toggle a named layer group
 *   .showAllLayers()             Turn every layer group on
 *   .setTheme('day' | 'cad' | 'night')  Switch OpenFreeMap basemap skin
 *   .flyToPreset(key)            Fly to a named camera preset
 *   .fitGreaterChennai()         Fit the full metropolitan mask in view
 *   .setSidebarCollapsed(bool)   Collapse / expand the left layer dock
 *   .setAssetState(id, status)   Step-3 hook: normal | fault | overload | outage
 *   .setEdgeState(id, status)    Step-3 hook: edge health state
 *   .traceUpstream(nodeId)       Trace 415 V → 400 kV upstream supply chain
 *   .clearTrace()                Clear the upstream path highlight
 *   .getNetworkStats()           Live network + viewport building stats
 *   .getState() / .getCamera()   Introspection helpers
 */
(function () {
  'use strict';

  const data = window.GRIDMIND_CHENNAI_DATA;
  const dist = window.GRIDMIND_CHENNAI_DISTRIBUTION;
  const topology = window.GRIDMIND_TOPOLOGY;
  const connector = window.GRIDMIND_BUILDING_CONNECTOR;
  const statusEl = document.getElementById('mapStatus');
  const statusText = document.getElementById('statusText');

  function setStatus(message, options) {
    if (!statusEl || !statusText) return;
    const opts = options || {};
    statusEl.classList.remove('is-hidden');
    statusEl.classList.toggle('is-error', Boolean(opts.error));
    statusText.textContent = message;
  }

  function hideStatus(delayMs) {
    if (!statusEl) return;
    window.setTimeout(() => statusEl.classList.add('is-hidden'), delayMs || 0);
  }

  if (!data || !dist || !topology || !connector) {
    setStatus('Map data failed to load. Reload the page to try again.', { error: true });
    return;
  }

  if (!window.maplibregl) {
    setStatus('MapLibre GL JS could not load. Check your connection and reload.', { error: true });
    return;
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Configuration
  // ───────────────────────────────────────────────────────────────────────────
  const THEME_MODES = ['day', 'cad', 'night'];

  const STYLE_URLS = {
    day: 'https://tiles.openfreemap.org/styles/bright',
    cad: 'https://tiles.openfreemap.org/styles/positron',
    night: 'https://tiles.openfreemap.org/styles/dark'
  };

  const THEME_META_COLORS = {
    day: '#e9eff5',
    cad: '#e8eef5',
    night: '#050608'
  };

  const CAMERA = {
    center: [80.215, 13.065],
    zoom: 11.8,
    pitch: 45,
    bearing: -12,
    minZoom: 10.8,
    maxZoom: 17.5,
    maxBounds: [
      [80.01, 12.82],
      [80.38, 13.26]
    ]
  };

  const CHENNAI_VIEW_BOUNDS = [
    [80.076, 12.846],
    [80.35, 13.244]
  ];

  const PRESETS = {
    overview: { fit: true, duration: 1400 },
    ennore: { center: [80.315, 13.203], zoom: 14.2, pitch: 56, bearing: -26, duration: 1650 },
    pulianthope: { center: [80.263, 13.096], zoom: 14.5, pitch: 54, bearing: -16, duration: 1600 },
    annanagar: { center: [80.2078, 13.0891], zoom: 16.2, pitch: 56, bearing: -18, duration: 1700 },
    tnagar: { center: [80.2350, 13.0412], zoom: 16.2, pitch: 56, bearing: 14, duration: 1700 },
    omr: { center: [80.2390, 12.9270], zoom: 15.6, pitch: 54, bearing: 16, duration: 1700 },
    ambattur: { center: [80.1560, 13.0930], zoom: 14.6, pitch: 54, bearing: -16, duration: 1600 },
    guindy: { center: [80.1770, 12.9950], zoom: 14.4, pitch: 54, bearing: -22, duration: 1600 }
  };

  const PALETTES = {
    day: {
      maskFill: '#dce8f2',
      maskLine: '#1565c0',
      casing: '#ffffff',
      line400: '#dc2626',
      line230: '#1565c0',
      line110: '#0d9488',
      line33: '#c26919',
      line11: '#546b80',
      tie: '#b23a2e',
      street415: '#16a34a',
      street415Opacity: ['interpolate', ['linear'], ['zoom'], 13.8, 0, 15.0, 0.55, 16.5, 0.78],
      street415Width: ['interpolate', ['linear'], ['zoom'], 13.8, 0.7, 16.5, 1.6],
      dropMetered: '#0284c7',
      dropUnmetered: '#16a34a',
      meterMetered: '#0ea5e9',
      meterUnmetered: '#16a34a',
      dtMetered: '#0284c7',
      dtUnmetered: '#16a34a',
      trace: '#00b8d9',
      buildings: '#d4dde8',
      buildingsOpacity: 0.84,
      footprints: {
        plants: '#263a4a',
        eht: '#2d5a82',
        sub110: '#0d7f83',
        dist33: '#a06122',
        der: '#2f6f5b'
      },
      footprintOpacity: 0.95,
      labelColor: '#13283b',
      labelHalo: '#f7fafd',
      selection: '#e89b12'
    },
    cad: {
      maskFill: '#e8eef5',
      maskLine: '#1565c0',
      casing: '#ffffff',
      line400: '#dc2626',
      line230: '#1565c0',
      line110: '#0d9488',
      line33: '#bf5a0e',
      line11: '#3f5872',
      tie: '#b3332a',
      street415: '#0284c7',
      street415Opacity: ['interpolate', ['linear'], ['zoom'], 13.8, 0, 15.5, 0.65, 16.5, 0.78],
      street415Width: ['interpolate', ['linear'], ['zoom'], 13.8, 0.8, 16.5, 1.8],
      dropMetered: '#0284c7',
      dropUnmetered: '#0284c7',
      meterMetered: '#0ea5e9',
      meterUnmetered: '#0284c7',
      dtMetered: '#0284c7',
      dtUnmetered: '#0d9488',
      trace: '#00a8e8',
      buildings: '#d9e2ec',
      buildingsOpacity: 0.86,
      footprints: {
        plants: '#23384d',
        eht: '#275a8e',
        sub110: '#0a6e78',
        dist33: '#9c5d1e',
        der: '#2a6f61'
      },
      footprintOpacity: 0.95,
      labelColor: '#0f2438',
      labelHalo: '#f7fafd',
      selection: '#d88c00'
    },
    night: {
      maskFill: '#050608',
      maskLine: '#38bdf8',
      casing: '#050608',
      line400: '#f97316',
      line230: '#3b82f6',
      line110: '#14b8a6',
      line33: '#ff9f4a',
      line11: '#a9bdd0',
      tie: '#ff8274',
      street415: '#22c55e',
      street415Opacity: ['interpolate', ['linear'], ['zoom'], 13.8, 0, 15.0, 0.55, 16.5, 0.8],
      street415Width: ['interpolate', ['linear'], ['zoom'], 13.8, 0.8, 16.5, 1.8],
      dropMetered: '#38bdf8',
      dropUnmetered: '#22c55e',
      meterMetered: '#38bdf8',
      meterUnmetered: '#22c55e',
      dtMetered: '#38bdf8',
      dtUnmetered: '#22c55e',
      trace: '#00e5ff',
      buildings: '#151820',
      buildingsOpacity: 0.92,
      footprints: {
        plants: '#4a5566',
        eht: '#3f6a94',
        sub110: '#2f8f93',
        dist33: '#8d6748',
        der: '#3d7b6f'
      },
      footprintOpacity: 0.94,
      labelColor: '#e9edf2',
      labelHalo: '#07090c',
      selection: '#ffd166'
    }
  };

  const TONE_BY_CATEGORY = {
    power_plant: 'var(--gold)',
    bulk_substation: 'var(--cobalt)',
    distribution_xfm: 'var(--amber)',
    ward_dt: 'var(--amber)',
    der: 'var(--green)',
    landmark: 'var(--ink-soft)',
    tie_switch: 'var(--danger)'
  };

  const EMPTY_FC = { type: 'FeatureCollection', features: [] };
  const STATIC_PULSE_TIME = 4.2;
  const MINOR_SECONDARY_CLASSES = ['minor', 'service', 'tertiary', 'secondary', 'primary', 'trunk'];

  // ───────────────────────────────────────────────────────────────────────────
  // Flattened asset index
  // ───────────────────────────────────────────────────────────────────────────
  function featureToAsset(feature) {
    const properties = feature.properties || {};
    const geometry = feature.geometry || {};
    const coords = geometry.type === 'Point'
      ? geometry.coordinates
      : [properties.lng ?? 0, properties.lat ?? 0];
    const id = String(properties.id || properties.assetId || feature.id);
    return {
      ...properties,
      id,
      assetId: properties.assetId || id,
      coordinates: [coords[0], coords[1]],
      lng: coords[0],
      lat: coords[1]
    };
  }

  const LANDMARK_FEATURES = (data.assets.features || []).filter(
    (feature) => (feature.properties || {}).group === 'landmarks'
  );
  const LEGACY_FEATURES = [
    ...(data.assets.features || []).filter(
      (feature) => (feature.properties || {}).group !== 'landmarks'
    ),
    ...((data.tieAssets && data.tieAssets.features) || [])
  ];

  const ASSET_LIST = [];
  const assetById = new Map();
  [
    ...(dist.nodes.features || []),
    ...(dist.dts.features || []),
    ...(dist.ties.features || []),
    ...LANDMARK_FEATURES,
    ...LEGACY_FEATURES
  ].forEach((feature) => {
    const asset = featureToAsset(feature);
    if (!asset.id || assetById.has(asset.id)) return;
    ASSET_LIST.push(asset);
    assetById.set(asset.id, asset);
  });

  // ───────────────────────────────────────────────────────────────────────────
  // Combined network node source (substations, plants, DTs, DER, landmarks, ties)
  // ───────────────────────────────────────────────────────────────────────────
  function buildNetworkNodeFeatures() {
    const features = [];
    let plantRank = 1;
    let eht400Rank = 20;
    let eht230Rank = 30;
    let sub110Rank = 60;
    let dist33Rank = 120;
    let derRank = 100;
    let landmarkRank = 200;
    let tieRank = 260;
    (dist.nodes.features || []).forEach((feature) => {
      const props = { ...(feature.properties || {}) };
      if (props.group === 'plants') {
        props.rank = plantRank;
        plantRank += 1;
        props.bold = true;
      } else if (props.kind === 'substation_400') {
        props.rank = eht400Rank;
        eht400Rank += 1;
        props.bold = true;
      } else if (props.kind === 'substation_230') {
        props.rank = eht230Rank;
        eht230Rank += 1;
        props.bold = true;
      } else if (props.group === 'sub110') {
        props.rank = sub110Rank;
        sub110Rank += 1;
        props.bold = false;
      } else if (props.group === 'dist33') {
        props.rank = dist33Rank;
        dist33Rank += 1;
        props.bold = false;
      } else if (props.group === 'der') {
        props.rank = derRank;
        derRank += 1;
        props.bold = false;
      } else {
        props.rank = 180;
        props.bold = false;
      }
      features.push({
        type: 'Feature',
        id: props.id,
        properties: props,
        geometry: feature.geometry
      });
    });
    (dist.dts.features || []).forEach((feature) => {
      const props = { ...(feature.properties || {}), bold: false, rank: 500 };
      features.push({
        type: 'Feature',
        id: props.id,
        properties: props,
        geometry: feature.geometry
      });
    });
    LANDMARK_FEATURES.forEach((feature) => {
      const props = { ...(feature.properties || {}) };
      props.kind = 'landmark';
      props.graphTier = 6;
      props.group = 'landmarks';
      props.bold = false;
      props.rank = landmarkRank;
      landmarkRank += 1;
      features.push({
        type: 'Feature',
        id: props.id,
        properties: props,
        geometry: feature.geometry
      });
    });
    (dist.ties.features || []).forEach((feature) => {
      const props = { ...(feature.properties || {}) };
      props.kind = 'tie_switch';
      props.group = 'ties';
      props.code = props.code || props.label || props.id;
      props.bold = false;
      props.rank = tieRank;
      tieRank += 1;
      features.push({
        type: 'Feature',
        id: props.id,
        properties: props,
        geometry: feature.geometry
      });
    });
    return { type: 'FeatureCollection', features };
  }

  const NETWORK_NODE_FC = buildNetworkNodeFeatures();

  // ───────────────────────────────────────────────────────────────────────────
  // Animated flow pulses along 400 / 230 / 110 / 33 kV trunks
  // ───────────────────────────────────────────────────────────────────────────
  function safeFlowRoutes() {
    return (dist.edges.features || [])
      .filter((feature) => feature.properties && feature.properties.flow)
      .map((feature) => {
        const points = (feature.geometry && feature.geometry.coordinates) || [];
        if (points.length < 2) return null;
        const segmentLengths = [];
        let totalMeters = 0;
        for (let i = 1; i < points.length; i += 1) {
          const dx = (points[i][0] - points[i - 1][0]) * 111320 * Math.cos((13.07 * Math.PI) / 180);
          const dy = (points[i][1] - points[i - 1][1]) * 110700;
          const length = Math.hypot(dx, dy);
          segmentLengths.push(length);
          totalMeters += length;
        }
        return {
          id: feature.properties.id,
          voltage: String(feature.properties.voltage),
          points,
          segmentLengths,
          totalMeters,
          duration: Math.max(7, Math.min(30, totalMeters / 1000 / 0.75))
        };
      })
      .filter(Boolean);
  }

  const flowRoutes = safeFlowRoutes();
  const pulseItems = [];
  flowRoutes.forEach((route, routeIndex) => {
    const count = route.voltage === '400' || route.voltage === '230' ? 2 : 1;
    for (let i = 0; i < count; i += 1) {
      pulseItems.push({
        route,
        phase: (((i / count) + routeIndex * 0.173) % 1 + 1) % 1
      });
    }
  });

  function pointAtDistance(route, distance) {
    let remaining = Math.max(0, Math.min(route.totalMeters, distance));
    for (let i = 0; i < route.segmentLengths.length; i += 1) {
      const segment = route.segmentLengths[i];
      if (remaining <= segment || i === route.segmentLengths.length - 1) {
        const fraction = segment > 0 ? remaining / segment : 0;
        const a = route.points[i];
        const b = route.points[i + 1];
        return [a[0] + (b[0] - a[0]) * fraction, a[1] + (b[1] - a[1]) * fraction];
      }
      remaining -= segment;
    }
    return route.points[route.points.length - 1];
  }

  function buildPulseCollection(timeSeconds) {
    return {
      type: 'FeatureCollection',
      features: pulseItems.map((item) => {
        const cycle = ((timeSeconds / item.route.duration + item.phase) % 1 + 1) % 1;
        const position = pointAtDistance(item.route, cycle * item.route.totalMeters);
        return {
          type: 'Feature',
          properties: {
            voltage: item.route.voltage,
            route: item.route.id
          },
          geometry: {
            type: 'Point',
            coordinates: [Math.round(position[0] * 1e6) / 1e6, Math.round(position[1] * 1e6) / 1e6]
          }
        };
      })
    };
  }

  let pulseRaf = 0;
  let lastPulsePaint = -Infinity;

  function setPulseData(timeSeconds) {
    const source = map && map.getSource('grid-flow');
    if (source) source.setData(buildPulseCollection(timeSeconds));
  }

  function flowLayersVisible() {
    return state.layers.eht || state.layers.ring110 || state.layers.feeders33;
  }

  function pulseTick(now) {
    pulseRaf = 0;
    if (!map || !state.mapReady || !flowLayersVisible() || !map.getSource('grid-flow')) return;
    if (now - lastPulsePaint >= 33) {
      lastPulsePaint = now;
      setPulseData(now / 1000);
    }
    pulseRaf = window.requestAnimationFrame(pulseTick);
  }

  function syncPulseAnimation() {
    if (pulseRaf) {
      window.cancelAnimationFrame(pulseRaf);
      pulseRaf = 0;
    }
    if (!map || !map.getSource('grid-flow')) return;
    if (reduceMotion.matches) {
      setPulseData(STATIC_PULSE_TIME);
      return;
    }
    if (state.mapReady && flowLayersVisible()) {
      lastPulsePaint = -Infinity;
      setPulseData(performance.now() / 1000);
      pulseRaf = window.requestAnimationFrame(pulseTick);
    } else {
      setPulseData(STATIC_PULSE_TIME);
    }
  }

  // ───────────────────────────────────────────────────────────────────────────
  // State & DOM references
  // ───────────────────────────────────────────────────────────────────────────
  const state = {
    theme: THEME_MODES.includes(document.body.dataset.theme) ? document.body.dataset.theme : 'day',
    layers: {
      buildings: true,
      mask: true,
      eht: true,
      ring110: true,
      feeders33: true,
      mesh11: true,
      drops415: true,
      ties: true,
      der: true,
      landmarks: true
    },
    sidebarCollapsed: false,
    activePreset: null,
    selectedAssetId: null,
    selectedBuildingId: null,
    tracedNodeId: null,
    tracedBuildingId: null,
    lastTrace: null,
    assetStates: new Map(),
    edgeStates: new Map(),
    liveBuildingStats: connector.getStats(),
    mapReady: false,
    styleReady: false
  };

  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

  const sidebarEl = document.getElementById('sidebar');
  const sidebarToggle = document.getElementById('sidebarToggle');
  const sidebarReopen = document.getElementById('sidebarReopen');
  const layersBtn = document.getElementById('layersBtn');
  const resetLayersBtn = document.getElementById('resetLayers');
  const layerButtons = Array.from(document.querySelectorAll('.layer-row[data-layer]'));
  const presetButtons = Array.from(document.querySelectorAll('.preset-btn[data-preset]'));
  const themeButtons = Array.from(document.querySelectorAll('[data-theme-btn]'));
  const tiltToggle = document.getElementById('tiltToggle');
  const compassBtn = document.getElementById('compassBtn');
  const compassNeedle = document.getElementById('compassNeedle');
  const zoomInBtn = document.getElementById('zoomInBtn');
  const zoomOutBtn = document.getElementById('zoomOutBtn');
  const fitBtn = document.getElementById('fitBtn');
  const readoutLat = document.getElementById('readoutLat');
  const readoutLng = document.getElementById('readoutLng');
  const readoutZoom = document.getElementById('readoutZoom');
  const readoutView = document.getElementById('readoutView');
  const inventoryCountsEl = document.getElementById('inventoryCounts');
  const inventoryWiredEl = document.getElementById('inventoryWired');

  let map = null;
  let activePopup = null;
  let lastIs3D = null;
  let readoutRaf = 0;
  let hoverRaf = 0;
  let hoverPoint = null;
  let loadTimeout = 0;

  function motionDuration(ms) {
    return reduceMotion.matches ? 0 : ms;
  }

  function currentPalette() {
    return PALETTES[state.theme] || PALETTES.day;
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Event bus
  // ───────────────────────────────────────────────────────────────────────────
  const listeners = new Map();

  function on(event, handler) {
    if (typeof handler !== 'function') return () => {};
    if (!listeners.has(event)) listeners.set(event, new Set());
    listeners.get(event).add(handler);
    return () => off(event, handler);
  }

  function off(event, handler) {
    const set = listeners.get(event);
    if (set) set.delete(handler);
  }

  function emit(event, detail) {
    const set = listeners.get(event);
    if (set) {
      Array.from(set).forEach((handler) => {
        try {
          handler(detail);
        } catch (error) {
          console.error(`[GRIDMIND] listener failed for "${event}"`, error);
        }
      });
    }
    try {
      window.dispatchEvent(new CustomEvent(`gridmind:${event}`, { detail }));
    } catch (error) {
      // CustomEvent unavailable; ignore.
    }
  }

    // ───────────────────────────────────────────────────────────────────────────
  // Canvas marker artwork · crisp 2× symbols registered as MapLibre images
  // ───────────────────────────────────────────────────────────────────────────
  const MARKER_SCALE = 2;
  const MARKER_SIZE = 38;

  const MARKER_SPECS = [
    { name: 'gm-plant', shape: 'circle', fill: '#162c3a', stroke: '#f0b44a', glyph: 'plant' },
    { name: 'gm-bulk', shape: 'circle', fill: '#f9fbfa', stroke: '#1d4ed8', glyph: 'bulk' },
    { name: 'gm-xfm', shape: 'diamond', fill: '#f9fbfa', stroke: '#c26919', glyph: 'xfm' },
    { name: 'gm-solar', shape: 'circle', fill: '#f9fbfa', stroke: '#c88a14', glyph: 'solar' },
    { name: 'gm-wind', shape: 'circle', fill: '#f9fbfa', stroke: '#0b7c86', glyph: 'wind' },
    { name: 'gm-bess', shape: 'square', fill: '#f9fbfa', stroke: '#2f7a58', glyph: 'bess' },
    { name: 'gm-hospital', shape: 'circle', fill: '#f9fbfa', stroke: '#bf4a42', glyph: 'hospital' },
    { name: 'gm-industry', shape: 'square', fill: '#f9fbfa', stroke: '#4a6070', glyph: 'industry' },
    { name: 'gm-it', shape: 'square', fill: '#f9fbfa', stroke: '#5358a6', glyph: 'it' },
    { name: 'gm-airport', shape: 'circle', fill: '#f9fbfa', stroke: '#4a6070', glyph: 'airport' },
    { name: 'gm-sub400', shape: 'circle', fill: '#f9fbfa', stroke: '#dc2626', glyph: 'bulk' },
    { name: 'gm-sub230', shape: 'square', fill: '#f9fbfa', stroke: '#1565c0', glyph: 'bulk' },
    { name: 'gm-sub110', shape: 'diamond', fill: '#f9fbfa', stroke: '#0d9488', glyph: 'bulk' },
    { name: 'gm-dist33', shape: 'square', fill: '#f9fbfa', stroke: '#c26919', glyph: 'xfm' }
  ];

  function roundRectPath(ctx, x, y, width, height, radius) {
    const r = Math.min(radius, width / 2, height / 2);
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.lineTo(x + width - r, y);
    ctx.arcTo(x + width, y, x + width, y + r, r);
    ctx.lineTo(x + width, y + height - r);
    ctx.arcTo(x + width, y + height, x + width - r, y + height, r);
    ctx.lineTo(x + r, y + height);
    ctx.arcTo(x, y + height, x, y + height - r, r);
    ctx.lineTo(x, y + r);
    ctx.arcTo(x, y, x + r, y, r);
    ctx.closePath();
  }

  function createCanvas2D(widthCss, heightCss) {
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(widthCss * MARKER_SCALE);
    canvas.height = Math.round(heightCss * MARKER_SCALE);
    const ctx = canvas.getContext('2d');
    ctx.scale(MARKER_SCALE, MARKER_SCALE);
    return { canvas, ctx };
  }

  function drawMarkerBase(ctx, shape, fill, stroke) {
    ctx.save();
    ctx.shadowColor = 'rgba(7, 22, 31, 0.34)';
    ctx.shadowBlur = 4.2;
    ctx.shadowOffsetY = 1.3;
    ctx.fillStyle = fill;
    ctx.strokeStyle = stroke;
    ctx.lineWidth = 2.2;
    ctx.lineJoin = 'round';
    ctx.beginPath();
    if (shape === 'diamond') {
      const r = 13.4;
      ctx.moveTo(19, 19 - r);
      ctx.lineTo(19 + r, 19);
      ctx.lineTo(19, 19 + r);
      ctx.lineTo(19 - r, 19);
      ctx.closePath();
    } else if (shape === 'square') {
      roundRectPath(ctx, 19 - 13.1, 19 - 13.1, 26.2, 26.2, 5.4);
    } else {
      ctx.arc(19, 19, 13.6, 0, Math.PI * 2);
    }
    ctx.fill();
    ctx.save();
    ctx.shadowColor = 'rgba(0, 0, 0, 0)';
    ctx.stroke();
    ctx.restore();
    ctx.restore();
  }

  function drawMarkerGlyph(ctx, glyph) {
    ctx.save();
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';

    if (glyph === 'plant') {
      ctx.fillStyle = '#f7fafb';
      ctx.beginPath();
      ctx.moveTo(12.4, 24.2);
      ctx.lineTo(13.4, 16.4);
      ctx.quadraticCurveTo(13.6, 15.2, 14.4, 15.2);
      ctx.quadraticCurveTo(15.2, 15.2, 15.4, 16.4);
      ctx.lineTo(16.4, 24.2);
      ctx.closePath();
      ctx.fill();
      ctx.beginPath();
      ctx.moveTo(21.2, 24.2);
      ctx.lineTo(22.3, 13.9);
      ctx.quadraticCurveTo(22.5, 12.7, 23.3, 12.7);
      ctx.quadraticCurveTo(24.1, 12.7, 24.3, 13.9);
      ctx.lineTo(25.4, 24.2);
      ctx.closePath();
      ctx.fill();
      roundRectPath(ctx, 10.9, 24.1, 16.2, 2.1, 1.05);
      ctx.fill();
      ctx.fillStyle = '#f0b44a';
      roundRectPath(ctx, 13.7, 21.5, 1.6, 1.8, 0.5);
      ctx.fill();
      roundRectPath(ctx, 22.6, 20.8, 1.6, 2.5, 0.5);
      ctx.fill();
    } else if (glyph === 'bulk') {
      ctx.fillStyle = '#1d4ed8';
      ctx.beginPath();
      ctx.moveTo(21.8, 10);
      ctx.lineTo(13.8, 19.9);
      ctx.lineTo(18.1, 19.9);
      ctx.lineTo(16.2, 28);
      ctx.lineTo(24.2, 17.8);
      ctx.lineTo(19.9, 17.8);
      ctx.closePath();
      ctx.fill();
    } else if (glyph === 'xfm') {
      ctx.strokeStyle = '#b45d14';
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(15.8, 19, 4.2, 0, Math.PI * 2);
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(22.2, 19, 4.2, 0, Math.PI * 2);
      ctx.stroke();
      ctx.fillStyle = '#b45d14';
      ctx.beginPath();
      ctx.arc(19, 19, 1.35, 0, Math.PI * 2);
      ctx.fill();
    } else if (glyph === 'solar') {
      ctx.fillStyle = '#c48613';
      ctx.strokeStyle = '#c48613';
      ctx.lineWidth = 1.75;
      ctx.beginPath();
      ctx.arc(19, 19, 4.15, 0, Math.PI * 2);
      ctx.fill();
      for (let i = 0; i < 8; i += 1) {
        const angle = (i * Math.PI) / 4 + Math.PI / 8;
        ctx.beginPath();
        ctx.moveTo(19 + Math.cos(angle) * 6.5, 19 + Math.sin(angle) * 6.5);
        ctx.lineTo(19 + Math.cos(angle) * 8.7, 19 + Math.sin(angle) * 8.7);
        ctx.stroke();
      }
    } else if (glyph === 'wind') {
      ctx.strokeStyle = '#0b6e77';
      ctx.fillStyle = '#0b6e77';
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(19, 20);
      ctx.lineTo(19, 28);
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(16.5, 28.1);
      ctx.lineTo(21.5, 28.1);
      ctx.stroke();
      ctx.lineWidth = 2.1;
      [-Math.PI / 2, Math.PI / 6, (5 * Math.PI) / 6].forEach((angle) => {
        ctx.beginPath();
        ctx.moveTo(19, 17.2);
        ctx.lineTo(19 + Math.cos(angle) * 8.5, 17.2 + Math.sin(angle) * 8.5);
        ctx.stroke();
      });
      ctx.beginPath();
      ctx.arc(19, 17.2, 2.15, 0, Math.PI * 2);
      ctx.fill();
    } else if (glyph === 'bess') {
      ctx.strokeStyle = '#26694c';
      ctx.fillStyle = '#26694c';
      ctx.lineWidth = 1.8;
      roundRectPath(ctx, 10.9, 14.2, 14.4, 9.6, 2.2);
      ctx.stroke();
      roundRectPath(ctx, 25.3, 17.2, 2.4, 3.6, 1);
      ctx.fill();
      roundRectPath(ctx, 13.7, 16.9, 2.7, 4.2, 0.8);
      ctx.fill();
      roundRectPath(ctx, 17.5, 16.9, 2.7, 4.2, 0.8);
      ctx.fill();
      ctx.globalAlpha = 0.34;
      roundRectPath(ctx, 21.2, 16.9, 2, 4.2, 0.8);
      ctx.fill();
    } else if (glyph === 'hospital') {
      ctx.fillStyle = '#b9473f';
      roundRectPath(ctx, 16.7, 11.6, 4.6, 14.8, 1.3);
      ctx.fill();
      roundRectPath(ctx, 11.6, 16.7, 14.8, 4.6, 1.3);
      ctx.fill();
    } else if (glyph === 'industry') {
      ctx.fillStyle = '#435968';
      ctx.beginPath();
      ctx.moveTo(11.2, 24.8);
      ctx.lineTo(11.2, 18.8);
      ctx.lineTo(15.6, 21.4);
      ctx.lineTo(15.6, 18.8);
      ctx.lineTo(20, 21.4);
      ctx.lineTo(20, 18.8);
      ctx.lineTo(24.4, 21.4);
      ctx.lineTo(24.4, 24.8);
      ctx.closePath();
      ctx.fill();
      ctx.fillRect(22.2, 12.8, 3, 12);
      roundRectPath(ctx, 10.3, 24.7, 16.8, 2.1, 1.05);
      ctx.fill();
    } else if (glyph === 'it') {
      ctx.fillStyle = '#4e55a3';
      roundRectPath(ctx, 11, 19, 4.5, 9.1, 1);
      ctx.fill();
      roundRectPath(ctx, 16.6, 12.2, 5.2, 15.9, 1);
      ctx.fill();
      roundRectPath(ctx, 22.9, 16.1, 4.3, 12, 1);
      ctx.fill();
      ctx.fillStyle = '#f9fbfa';
      ctx.fillRect(18.1, 14.5, 2.2, 1.3);
      ctx.fillRect(18.1, 17.4, 2.2, 1.3);
      ctx.fillRect(18.1, 20.3, 2.2, 1.3);
      ctx.fillRect(12.2, 21, 2, 1.2);
      ctx.fillRect(12.2, 23.6, 2, 1.2);
      ctx.fillRect(24, 18, 2.1, 1.2);
      ctx.fillRect(24, 20.6, 2.1, 1.2);
    } else if (glyph === 'airport') {
      ctx.fillStyle = '#435968';
      ctx.beginPath();
      ctx.moveTo(19, 9.5);
      ctx.bezierCurveTo(20.8, 10.2, 21.1, 12.4, 20.9, 14.6);
      ctx.lineTo(20.5, 24.8);
      ctx.lineTo(19, 28.2);
      ctx.lineTo(17.5, 24.8);
      ctx.lineTo(17.1, 14.6);
      ctx.bezierCurveTo(16.9, 12.4, 17.2, 10.2, 19, 9.5);
      ctx.closePath();
      ctx.fill();
      ctx.beginPath();
      ctx.moveTo(17.2, 16.2);
      ctx.lineTo(10, 21.2);
      ctx.lineTo(10.6, 22.6);
      ctx.lineTo(17.3, 19.8);
      ctx.closePath();
      ctx.fill();
      ctx.beginPath();
      ctx.moveTo(20.8, 16.2);
      ctx.lineTo(28, 21.2);
      ctx.lineTo(27.4, 22.6);
      ctx.lineTo(20.7, 19.8);
      ctx.closePath();
      ctx.fill();
      ctx.beginPath();
      ctx.moveTo(17.9, 24.3);
      ctx.lineTo(14.5, 26.6);
      ctx.lineTo(14.9, 27.7);
      ctx.lineTo(18.1, 26);
      ctx.closePath();
      ctx.fill();
      ctx.beginPath();
      ctx.moveTo(20.1, 24.3);
      ctx.lineTo(23.5, 26.6);
      ctx.lineTo(23.1, 27.7);
      ctx.lineTo(19.9, 26);
      ctx.closePath();
      ctx.fill();
    }

    ctx.restore();
  }

  function renderMarker(spec) {
    const { canvas, ctx } = createCanvas2D(MARKER_SIZE, MARKER_SIZE);
    drawMarkerBase(ctx, spec.shape, spec.fill, spec.stroke);
    drawMarkerGlyph(ctx, spec.glyph);
    return canvas;
  }

  function renderTieBadge() {
    const { canvas, ctx } = createCanvas2D(48, 28);
    ctx.save();
    ctx.shadowColor = 'rgba(6, 20, 29, 0.36)';
    ctx.shadowBlur = 4;
    ctx.shadowOffsetY = 1.5;
    roundRectPath(ctx, 2, 2, 44, 24, 6.5);
    ctx.fillStyle = '#b23a2e';
    ctx.fill();
    ctx.restore();
    roundRectPath(ctx, 2.6, 2.6, 42.8, 22.8, 6);
    ctx.lineWidth = 1.2;
    ctx.strokeStyle = 'rgba(255, 255, 255, 0.34)';
    ctx.stroke();
    return canvas;
  }

  function registerCanvasImage(name, canvas) {
    const ctx = canvas.getContext('2d');
    const image = ctx.getImageData(0, 0, canvas.width, canvas.height);
    const pixels = new Uint8Array(image.data.length);
    pixels.set(image.data);
    map.addImage(
      name,
      { width: canvas.width, height: canvas.height, data: pixels },
      { pixelRatio: MARKER_SCALE }
    );
  }

  function ensureMarkerImages() {
    if (!map) return;
    MARKER_SPECS.forEach((spec) => {
      if (!map.hasImage(spec.name)) registerCanvasImage(spec.name, renderMarker(spec));
    });
    if (!map.hasImage('gm-tie-badge')) registerCanvasImage('gm-tie-badge', renderTieBadge());
  }

    function widthExpression(values) {
    return ['interpolate', ['linear'], ['zoom'], ...values];
  }

  // Day skin (OpenFreeMap Bright + runtime cool Google-Maps-inspired recolor).
  function createDayBaseOverrides() {
    const o = {
      background: { 'background-color': '#F4F6F9' },
      'landuse-residential': { 'fill-color': '#EEF1F5' },
      'landuse-suburb': { 'fill-color': '#F1F4F7' },
      'landuse-commercial': { 'fill-color': '#E9EEF5' },
      'landuse-industrial': { 'fill-color': '#E5EBF2' },
      'landuse-cemetery': { 'fill-color': '#DDE9E2' },
      'landuse-hospital': { 'fill-color': '#F1EEF4' },
      'landuse-school': { 'fill-color': '#ECF0F7' },
      'landuse-railway': { 'fill-color': '#E6EBF2' },
      park: { 'fill-color': '#D8F3DC', 'fill-opacity': 0.82 },
      'landcover-wood': {
        'fill-color': '#CFEBD5',
        'fill-opacity': 0.55,
        'fill-outline-color': 'rgba(92, 142, 112, 0.12)'
      },
      'landcover-grass': { 'fill-color': '#D8F3DC', 'fill-opacity': 0.78 },
      'landcover-grass-park': { 'fill-color': '#D8F3DC', 'fill-opacity': 0.72 },
      'landcover-sand': { 'fill-color': '#E2E9F0', 'fill-opacity': 1 },
      'landcover-ice-shelf': { 'fill-color': '#F4F6F9', 'fill-opacity': 0.8 },
      'landcover-glacier': { 'fill-color': '#F4F6F9' },
      water: { 'fill-color': '#8AD2F4' },
      'water-intermittent': { 'fill-color': '#A9DDF7', 'fill-opacity': 0.85 },
      building: { 'fill-color': '#E1E6EE' },
      'building-top': { 'fill-color': '#E9EDF3', 'fill-outline-color': '#D7DFE9' },
      'highway-area': { 'fill-color': '#E8EDF4', 'fill-outline-color': '#D5DEE9' },
      'road_area_pier': { 'fill-color': '#E3E9F1' },
      'road_pier': { 'line-color': '#E3E9F1' },
      'aeroway-area': { 'fill-color': '#F8FAFD', 'fill-opacity': 1 },
      'aeroway-runway-casing': { 'line-color': '#C7D2E0' },
      'aeroway-taxiway-casing': { 'line-color': '#C7D2E0' },
      'aeroway-runway': { 'line-color': '#F1F5FA' },
      'aeroway-taxiway': { 'line-color': '#F1F5FA' },
      'boundary_3': { 'line-color': '#C3CEDC' },
      'boundary_2': { 'line-color': '#9FB2C7' },
      'boundary_disputed': { 'line-color': '#D49A95' }
    };

    const setLine = (ids, color) => {
      ids.forEach((id) => {
        o[id] = { ...(o[id] || {}), 'line-color': color };
      });
    };
    const setLabel = (ids, color, halo, haloWidth) => {
      ids.forEach((id) => {
        o[id] = {
          ...(o[id] || {}),
          'text-color': color,
          'text-halo-color': halo,
          'text-halo-width': haloWidth
        };
      });
    };

    // Rivers, canals and reservoirs
    setLine(
      [
        'waterway_tunnel',
        'waterway-other',
        'waterway-other-intermittent',
        'waterway-stream-canal',
        'waterway-stream-canal-intermittent',
        'waterway-river',
        'waterway-river-intermittent'
      ],
      '#7CC8EC'
    );

    // Motorways — cool slate blue
    setLine(
      [
        'highway-motorway',
        'highway-motorway-link',
        'tunnel-motorway',
        'tunnel-motorway-link',
        'bridge-motorway',
        'bridge-motorway-link'
      ],
      '#7B92B2'
    );
    setLine(
      [
        'highway-motorway-casing',
        'highway-motorway-link-casing',
        'tunnel-motorway-casing',
        'tunnel-motorway-link-casing',
        'bridge-motorway-casing',
        'bridge-motorway-link-casing'
      ],
      '#6C84A5'
    );

    // Trunk, primary and link roads — lighter slate blue
    setLine(
      [
        'highway-trunk',
        'highway-primary',
        'highway-link',
        'tunnel-trunk-primary',
        'tunnel-link',
        'bridge-trunk-primary',
        'bridge-link'
      ],
      '#94A8C4'
    );
    setLine(
      [
        'highway-trunk-casing',
        'highway-primary-casing',
        'highway-link-casing',
        'tunnel-trunk-primary-casing',
        'tunnel-link-casing',
        'bridge-trunk-primary-casing',
        'bridge-link-casing'
      ],
      '#8095B3'
    );

    // Secondary roads — crisp white with cool casing
    setLine(
      [
        'highway-secondary-tertiary',
        'tunnel-secondary-tertiary',
        'bridge-secondary-tertiary'
      ],
      '#FFFFFF'
    );
    setLine(
      [
        'highway-secondary-tertiary-casing',
        'tunnel-secondary-tertiary-casing',
        'bridge-secondary-tertiary-casing'
      ],
      '#D3DCE8'
    );

    // Local streets — white with subtle #DDE3EC casing
    setLine(
      ['highway-minor', 'tunnel-minor', 'bridge-minor', 'tunnel-service-track'],
      '#FFFFFF'
    );
    setLine(
      [
        'highway-minor-casing',
        'tunnel-minor-casing',
        'bridge-minor-casing',
        'tunnel-service-track-casing'
      ],
      '#DDE3EC'
    );

    // Footpaths, railways & minor infrastructure
    setLine(['highway-path', 'tunnel-path', 'bridge-path'], '#B6C4D5');
    setLine(['bridge-path-casing'], '#E2E8F0');
    setLine(
      [
        'railway-transit',
        'railway-transit-hatching',
        'railway-service',
        'railway-service-hatching',
        'railway',
        'railway-hatching',
        'bridge-railway',
        'bridge-railway-hatching',
        'tunnel-railway',
        'cablecar',
        'cablecar-dash'
      ],
      '#A6B4C6'
    );

    // Typography — cool ink and clean white halos (no warm cream halos)
    setLabel(['waterway_line_label'], '#3F86AC', '#F4FAFE', 1.4);
    setLabel(['water_name_point_label', 'water_name_line_label'], '#387795', '#F4FAFE', 1.4);
    setLabel(['poi_r20', 'poi_r7', 'poi_r1', 'poi_transit'], '#526479', '#F8FAFD', 1);
    setLabel(['highway-name-path'], '#607286', '#F8FAFD', 1);
    setLabel(['highway-name-minor', 'highway-name-major'], '#586B80', '#F8FAFD', 1.2);
    setLabel(['airport'], '#4B6078', '#F8FAFD', 1);
    setLabel(
      ['label_other', 'label_village', 'label_town', 'label_state', 'label_city', 'label_city_capital'],
      '#243A51',
      '#F8FAFD',
      1
    );
    setLabel(
      ['label_country_3', 'label_country_2', 'label_country_1'],
      '#1D334A',
      '#F8FAFD',
      1
    );

    return o;
  }

  // CAD skin (OpenFreeMap Positron + cool silver / blueprint purity tuning).
  function createCadBaseOverrides() {
    const o = {
      background: { 'background-color': '#EEF2F6' },
      park: { 'fill-color': '#E2EDF3', 'fill-opacity': 0.85 },
      water: { 'fill-color': '#C7DDF0' },
      waterway: { 'line-color': '#C7DDF0' },
      landcover_wood: { 'fill-color': '#DDE9F0' },
      landuse_residential: { 'fill-color': '#EEF2F6' },
      building: { 'fill-color': '#DEE5ED', 'fill-outline-color': '#D2DBE5' },
      road_area_pier: { 'fill-color': '#E4EBF3' },
      road_pier: { 'line-color': '#E4EBF3' },
      highway_path: { 'line-color': '#C3CFDD' },
      highway_minor: { 'line-color': '#F8FAFD' },
      highway_major_casing: { 'line-color': '#C5D0DE' },
      highway_major_inner: { 'line-color': '#FFFFFF' },
      highway_major_subtle: { 'line-color': '#DCE4ED' },
      highway_motorway_casing: { 'line-color': '#AEBFD3' },
      highway_motorway_inner: { 'line-color': '#FFFFFF' },
      highway_motorway_subtle: { 'line-color': '#DCE4ED' },
      highway_motorway_bridge_casing: { 'line-color': '#AEBFD3' },
      highway_motorway_bridge_inner: { 'line-color': '#FFFFFF' },
      tunnel_motorway_casing: { 'line-color': '#B5C4D6' },
      tunnel_motorway_inner: { 'line-color': '#FFFFFF' },
      'aeroway-area': { 'fill-color': '#F8FAFD', 'fill-opacity': 1 },
      'aeroway-runway-casing': { 'line-color': '#C5D0DE' },
      'aeroway-taxiway-casing': { 'line-color': '#C5D0DE' },
      'aeroway-runway': { 'line-color': '#FFFFFF' },
      'aeroway-taxiway': { 'line-color': '#FFFFFF' },
      boundary_2: { 'line-color': '#A6B5C7' },
      boundary_3: { 'line-color': '#C3CFDD' },
      boundary_disputed: { 'line-color': '#D0A5A0' }
    };

    const setLine = (ids, color) => {
      ids.forEach((id) => {
        o[id] = { ...(o[id] || {}), 'line-color': color };
      });
    };
    const setLabel = (ids, color, halo) => {
      ids.forEach((id) => {
        o[id] = {
          ...(o[id] || {}),
          'text-color': color,
          'text-halo-color': halo,
          'text-halo-width': 1
        };
      });
    };

    setLine(
      [
        'railway_transit',
        'railway_transit_dashline',
        'railway_service',
        'railway_service_dashline',
        'railway',
        'railway_dashline'
      ],
      '#C3CFDD'
    );

    setLabel(['waterway_line_label'], '#5B86A0', '#F8FAFD');
    setLabel(['water_name_point_label', 'water_name_line_label'], '#4B738D', '#F8FAFD');
    setLabel(['highway-name-path', 'highway-name-minor', 'highway-name-major'], '#5C6F85', '#F8FAFD');
    setLabel(['airport', 'label_other', 'label_village', 'label_town'], '#3D5268', '#F8FAFD');
    setLabel(
      ['label_state', 'label_city', 'label_city_capital', 'label_country_3', 'label_country_2', 'label_country_1'],
      '#1A324A',
      '#F8FAFD'
    );

    return o;
  }

  // Night skin (OpenFreeMap Dark + neutral jet-black / obsidian recolor).
  function createNightBaseOverrides() {
    const o = {
      background: { 'background-color': '#0A0B0E' },
      water: { 'fill-color': '#06080C' },
      waterway: { 'line-color': '#0C1118' },
      water_name: { 'text-color': '#8B919C', 'text-halo-color': '#0A0B0E', 'text-halo-width': 1.2 },
      landcover_ice_shelf: { 'fill-color': '#0A0B0E', 'fill-opacity': 0.7 },
      landcover_glacier: { 'fill-color': '#0A0B0E' },
      landuse_residential: { 'fill-color': '#0D0E12' },
      landcover_wood: { 'fill-color': '#0F1311' },
      landuse_park: { 'fill-color': '#0F1311' },
      building: { 'fill-color': '#12151A', 'fill-outline-color': '#1B1E24' },
      road_area_pier: { 'fill-color': '#0A0B0E' },
      road_pier: { 'line-color': '#0A0B0E' },
      'aeroway-area': { 'fill-color': '#0E1014' },
      'highway_name_other': {
        'text-color': '#8B919C',
        'text-halo-color': '#0A0B0E',
        'text-halo-width': 1
      },
      'highway_name_motorway': { 'text-color': '#A0A5AF' }
    };

    const setLine = (ids, color) => {
      ids.forEach((id) => {
        o[id] = { ...(o[id] || {}), 'line-color': color };
      });
    };
    const setLabel = (ids, color, halo) => {
      ids.forEach((id) => {
        o[id] = {
          ...(o[id] || {}),
          'text-color': color,
          'text-halo-color': halo,
          'text-halo-width': 1
        };
      });
    };

    // Clean neutral graphite road hierarchy: no teal / navy cast.
    setLine(['highway_major_casing', 'highway_motorway_casing', 'aeroway-runway-casing'], '#282C34');
    setLine(['highway_major_inner', 'highway_motorway_inner', 'highway_minor'], '#1B1E24');
    setLine(['highway_major_subtle', 'highway_motorway_subtle'], '#15171C');
    setLine(['highway_path'], '#20242C');
    setLine(['aeroway-runway', 'aeroway-taxiway'], '#282C34');
    setLine(
      ['railway_transit', 'railway_minor', 'railway'],
      '#1B1E24'
    );
    setLine(['railway_transit_dashline', 'railway_minor_dashline', 'railway_dashline'], '#101216');
    setLine(
      ['boundary_state', 'boundary_country_z0-4', 'boundary_country_z5-'],
      '#22252C'
    );

    setLabel(
      [
        'place_other',
        'place_suburb',
        'place_village',
        'place_town',
        'place_city',
        'place_city_large',
        'place_state',
        'place_country_other',
        'place_country_minor',
        'place_country_major'
      ],
      '#8B919C',
      'rgba(10, 11, 14, 0.84)'
    );

    return o;
  }

  const DAY_BASE_OVERRIDES = createDayBaseOverrides();
  const CAD_BASE_OVERRIDES = createCadBaseOverrides();
  const NIGHT_BASE_OVERRIDES = createNightBaseOverrides();

  function applyPaintOverrides(overrides) {
    if (!map) return;
    Object.entries(overrides).forEach(([layerId, properties]) => {
      if (!map.getLayer(layerId)) return;
      Object.entries(properties).forEach(([property, value]) => {
        try {
          map.setPaintProperty(layerId, property, value);
        } catch (error) {
          console.warn(`[GRIDMIND] Could not tune ${layerId}.${property}`, error);
        }
      });
    });
  }

  function applyBaseSkinTuning() {
    if (state.theme === 'day') applyPaintOverrides(DAY_BASE_OVERRIDES);
    else if (state.theme === 'cad') applyPaintOverrides(CAD_BASE_OVERRIDES);
    else if (state.theme === 'night') applyPaintOverrides(NIGHT_BASE_OVERRIDES);
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Layer builders
  // ───────────────────────────────────────────────────────────────────────────
  function buildRealBuildingsLayer(palette) {
    return {
      id: '3d-city-buildings',
      type: 'fill-extrusion',
      source: 'openmaptiles',
      'source-layer': 'building',
      minzoom: 13.1,
      filter: ['!', ['has', 'hide_3d']],
      paint: {
        'fill-extrusion-color': palette.buildings,
        'fill-extrusion-height': [
          '*',
          ['coalesce', ['get', 'render_height'], ['get', 'height'], 9],
          1.3
        ],
        'fill-extrusion-base': ['coalesce', ['get', 'render_min_height'], ['get', 'min_height'], 0],
        'fill-extrusion-opacity': palette.buildingsOpacity,
        'fill-extrusion-vertical-gradient': true
      }
    };
  }

  function buildStreetMainsLayer(palette, glow) {
    const base = {
      type: 'line',
      source: 'openmaptiles',
      'source-layer': 'transportation',
      minzoom: 13.8,
      filter: ['in', ['get', 'class'], ['literal', MINOR_SECONDARY_CLASSES]],
      layout: {
        'line-cap': 'round',
        'line-join': 'round'
      }
    };
    if (glow) {
      return {
        ...base,
        id: 'grid-415v-street-mains-glow',
        layout: { visibility: state.theme === 'night' ? 'visible' : 'none', ...base.layout },
        paint: {
          'line-color': palette.street415,
          'line-width': ['interpolate', ['linear'], ['zoom'], 13.8, 2.2, 16.5, 4.4],
          'line-blur': 3,
          'line-opacity': ['interpolate', ['linear'], ['zoom'], 13.8, 0, 15.2, 0.24, 16.5, 0.32]
        }
      };
    }
    return {
      ...base,
      id: 'grid-415v-street-mains',
      paint: {
        'line-color': palette.street415,
        'line-width': palette.street415Width,
        'line-opacity': palette.street415Opacity
      }
    };
  }

  function buildMaskFillLayer(palette) {
    return {
      id: 'chennai-isolation-mask',
      type: 'fill',
      source: 'grid-isolation',
      filter: ['==', ['geometry-type'], 'Polygon'],
      paint: {
        'fill-color': palette.maskFill,
        'fill-opacity': 1.0,
        'fill-antialias': true
      }
    };
  }

  function buildMaskOutlineLayer(palette) {
    return {
      id: 'chennai-perimeter-outline',
      type: 'line',
      source: 'grid-isolation',
      filter: ['==', ['geometry-type'], 'LineString'],
      layout: {
        'line-cap': 'round',
        'line-join': 'round'
      },
      paint: {
        'line-color': palette.maskLine,
        'line-width': widthExpression([10.8, 1.5, 12.4, 1.8, 14.2, 2.2]),
        'line-opacity': 1
      }
    };
  }

  function stateLineColor(baseColor) {
    return [
      'case',
      ['==', ['feature-state', 'status'], 'fault'],
      '#ef4444',
      ['==', ['feature-state', 'status'], 'overload'],
      '#f59e0b',
      ['==', ['feature-state', 'status'], 'outage'],
      '#6b7280',
      baseColor
    ];
  }

  function stateLineOpacity(baseOpacity) {
    return [
      'case',
      ['==', ['feature-state', 'status'], 'outage'],
      0.25,
      ['==', ['feature-state', 'status'], 'fault'],
      1,
      baseOpacity
    ];
  }

  function buildGridEdgeLayer(id, voltage, palette, options) {
    const opts = options || {};
    const filter = opts.tie
      ? ['==', ['get', 'kind'], 'tie']
      : [
          'all',
          ['==', ['get', 'voltage'], voltage],
          ['!=', ['get', 'kind'], 'tie']
        ];
    const layer = {
      id,
      type: 'line',
      source: 'grid-edges',
      filter,
      minzoom: opts.minzoom || 0,
      layout: {
        'line-cap': opts.tie ? 'butt' : 'round',
        'line-join': 'round'
      },
      paint: {
        'line-color': opts.tie ? palette.tie : stateLineColor(palette[opts.colorKey]),
        'line-width': opts.width,
        'line-opacity': opts.tie ? 0.96 : stateLineOpacity(opts.opacity === undefined ? 0.95 : opts.opacity)
      }
    };
    if (opts.tie) {
      layer.paint['line-color'] = [
        'case',
        ['==', ['feature-state', 'status'], 'fault'],
        '#ef4444',
        ['==', ['feature-state', 'status'], 'outage'],
        '#6b7280',
        palette.tie
      ];
      layer.paint['line-dasharray'] = [2.4, 1.7];
    }
    return layer;
  }

  function buildPowerStructuresLayer(palette) {
    return {
      id: 'grid-3d-power-structures',
      type: 'fill-extrusion',
      source: 'grid-structures',
      paint: {
        'fill-extrusion-color': [
          'match',
          ['get', 'group'],
          'plants',
          palette.footprints.plants,
          'eht',
          palette.footprints.eht,
          'sub110',
          palette.footprints.sub110,
          'dist33',
          palette.footprints.dist33,
          'der',
          palette.footprints.der,
          palette.footprints.eht
        ],
        'fill-extrusion-height': ['get', 'height'],
        'fill-extrusion-base': ['get', 'base'],
        'fill-extrusion-opacity': palette.footprintOpacity,
        'fill-extrusion-vertical-gradient': true
      }
    };
  }

  function buildTraceLayer(palette) {
    return {
      id: 'grid-trace-highlight',
      type: 'line',
      source: 'grid-trace',
      layout: {
        'line-cap': 'round',
        'line-join': 'round'
      },
      paint: {
        'line-color': palette.trace,
        'line-width': widthExpression([10.8, 3.2, 13, 4.6, 15, 6.4]),
        'line-opacity': 0.92,
        'line-blur': 0.8
      }
    };
  }

  function buildFlowLayer(palette) {
    return {
      id: 'grid-animated-flow',
      type: 'circle',
      source: 'grid-flow',
      paint: {
        'circle-color': [
          'match',
          ['get', 'voltage'],
          '400',
          palette.line400,
          '230',
          palette.line230,
          '110',
          palette.line110,
          '33',
          palette.line33,
          palette.line11
        ],
        'circle-radius': widthExpression([10.8, 1.7, 12.4, 2.2, 14.2, 2.8, 16, 3.2]),
        'circle-stroke-color': palette.casing,
        'circle-stroke-width': 0.7,
        'circle-opacity': 0.96,
        'circle-pitch-alignment': 'viewport'
      }
    };
  }

  function buildBuildingDropsLayer(palette) {
    return {
      id: 'grid-building-drops',
      type: 'line',
      source: 'grid-building-drops',
      minzoom: 15.0,
      layout: {
        'line-cap': 'round',
        'line-join': 'round'
      },
      paint: {
        'line-color': [
          'case',
          ['get', 'metered'],
          palette.dropMetered,
          palette.dropUnmetered
        ],
        'line-width': widthExpression([15.0, 0.9, 16.2, 1.3, 17.5, 1.6]),
        'line-opacity': 0.9
      }
    };
  }

  function buildBuildingMetersLayer(palette) {
    return {
      id: 'grid-building-meters',
      type: 'circle',
      source: 'grid-building-meters',
      minzoom: 15.0,
      paint: {
        'circle-color': [
          'case',
          ['get', 'metered'],
          palette.meterMetered,
          palette.meterUnmetered
        ],
        'circle-radius': widthExpression([15.0, 2.2, 16.2, 2.9, 17.5, 3.4]),
        'circle-stroke-color': palette.casing,
        'circle-stroke-width': 0.9,
        'circle-opacity': 1
      }
    };
  }

  function buildDtNodesLayer(palette) {
    return {
      id: 'grid-dt-nodes',
      type: 'circle',
      source: 'grid-network-nodes',
      filter: ['==', ['get', 'kind'], 'ward_dt'],
      minzoom: 12.6,
      paint: {
        'circle-color': [
          'case',
          ['==', ['feature-state', 'status'], 'fault'],
          '#ef4444',
          ['==', ['feature-state', 'status'], 'overload'],
          '#f59e0b',
          ['==', ['feature-state', 'status'], 'outage'],
          '#6b7280',
          ['get', 'metered'],
          palette.dtMetered,
          palette.dtUnmetered
        ],
        'circle-radius': widthExpression([12.6, 1.5, 14.0, 2.4, 16.0, 3.2, 17.0, 3.8]),
        'circle-stroke-color': palette.casing,
        'circle-stroke-width': widthExpression([12.6, 0.45, 14.0, 0.7, 16.0, 0.9]),
        'circle-opacity': 0.95,
        'circle-pitch-alignment': 'viewport'
      }
    };
  }

  function buildAssetMarkersLayer(palette) {
    return {
      id: 'grid-asset-markers',
      type: 'symbol',
      source: 'grid-network-nodes',
      filter: ['in', ['get', 'group'], ['literal', ['plants', 'eht', 'sub110', 'dist33', 'der', 'landmarks']]],
      layout: {
        'icon-image': ['get', 'icon'],
        'icon-size': widthExpression([10.8, 0.58, 12.4, 0.68, 14.2, 0.78, 16.2, 0.9]),
        'icon-allow-overlap': false,
        'icon-ignore-placement': false,
        'icon-pitch-alignment': 'viewport',
        'symbol-sort-key': ['get', 'rank']
      },
      paint: {
        'icon-opacity': 0.98
      }
    };
  }

  function buildAssetLabelsLayer(palette) {
    return {
      id: 'grid-asset-labels',
      type: 'symbol',
      source: 'grid-network-nodes',
      filter: ['in', ['get', 'group'], ['literal', ['plants', 'eht', 'sub110', 'dist33', 'der', 'landmarks']]],
      minzoom: 10.8,
      layout: {
        'text-field': ['get', 'label'],
        'text-font': ['Noto Sans Regular'],
        'text-size': widthExpression([10.8, 8.8, 12.4, 9.8, 14.0, 10.8, 16.0, 11.8]),
        'text-offset': [0, 1.45],
        'text-anchor': 'top',
        'text-max-width': 11,
        'text-padding': 2,
        'text-allow-overlap': false,
        'text-ignore-placement': false,
        'text-optional': true,
        'text-pitch-alignment': 'viewport',
        'text-rotation-alignment': 'viewport',
        'symbol-sort-key': ['get', 'rank']
      },
      paint: {
        'text-color': palette.labelColor,
        'text-halo-color': palette.labelHalo,
        'text-halo-width': 1.4,
        'text-halo-blur': 0.45,
        'text-opacity': 0.98
      }
    };
  }

  function buildTieLabelsLayer() {
    return {
      id: 'grid-tie-labels',
      type: 'symbol',
      source: 'grid-network-nodes',
      filter: ['==', ['get', 'kind'], 'tie_switch'],
      minzoom: 11.2,
      layout: {
        'icon-image': 'gm-tie-badge',
        'icon-text-fit': 'both',
        'icon-text-fit-padding': [3, 6, 3, 6],
        'icon-allow-overlap': true,
        'icon-ignore-placement': true,
        'text-field': ['get', 'code'],
        'text-font': ['Noto Sans Regular'],
        'text-size': ['interpolate', ['linear'], ['zoom'], 10.8, 8.2, 13, 9.4, 15, 10.2],
        'text-letter-spacing': 0.02,
        'text-anchor': 'center',
        'text-allow-overlap': true,
        'text-ignore-placement': true,
        'text-pitch-alignment': 'viewport',
        'text-rotation-alignment': 'viewport'
      },
      paint: {
        'text-color': '#ffffff'
      }
    };
  }

  function buildSelectionGlowLayer(palette) {
    return {
      id: 'grid-selection-glow',
      type: 'circle',
      source: 'grid-selection',
      paint: {
        'circle-color': palette.selection,
        'circle-opacity': 0,
        'circle-radius': widthExpression([10.8, 21, 12.4, 25, 14.5, 30]),
        'circle-stroke-color': palette.selection,
        'circle-stroke-width': 7,
        'circle-stroke-opacity': 0.18,
        'circle-pitch-alignment': 'viewport'
      }
    };
  }

  function buildSelectionRingLayer(palette) {
    return {
      id: 'grid-selection-ring',
      type: 'circle',
      source: 'grid-selection',
      paint: {
        'circle-color': palette.selection,
        'circle-opacity': 0,
        'circle-radius': widthExpression([10.8, 21, 12.4, 25, 14.5, 30]),
        'circle-stroke-color': palette.selection,
        'circle-stroke-width': 1.8,
        'circle-stroke-opacity': 0.96,
        'circle-pitch-alignment': 'viewport'
      }
    };
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Style load: attach layers in the exact six-tier Z-order
  // ───────────────────────────────────────────────────────────────────────────
  function ensureSource(id, spec) {
    if (!map.getSource(id)) map.addSource(id, spec);
  }

  function attachCustomLayers() {
    if (!map) return;
    const style = map.getStyle();
    if (!style || !style.layers) return;
    if (map.getSource('grid-edges') && map.getLayer('chennai-isolation-mask')) {
      state.styleReady = true;
      applyLayerVisibility();
      restoreSelectionVisuals();
      syncPulseAnimation();
      if (connector) connector.forceRefresh();
      return;
    }

    ensureMarkerImages();

    if (map.getLayer('building-3d')) {
      map.setLayoutProperty('building-3d', 'visibility', 'none');
    }
    applyBaseSkinTuning();
    const palette = currentPalette();

    ensureSource('grid-isolation', { type: 'geojson', data: data.isolation, tolerance: 0.5 });
    ensureSource('grid-edges', {
      type: 'geojson',
      data: dist.edges,
      promoteId: 'id',
      tolerance: 0.4
    });
    ensureSource('grid-network-nodes', {
      type: 'geojson',
      data: NETWORK_NODE_FC,
      promoteId: 'id',
      tolerance: 0.4
    });
    ensureSource('grid-structures', {
      type: 'geojson',
      data: dist.structures,
      promoteId: 'id',
      tolerance: 0.5
    });
    ensureSource('grid-trace', { type: 'geojson', data: EMPTY_FC, tolerance: 0.4 });
    ensureSource('grid-flow', { type: 'geojson', data: buildPulseCollection(STATIC_PULSE_TIME) });
    ensureSource('grid-selection', { type: 'geojson', data: EMPTY_FC });
    ensureSource('grid-building-drops', { type: 'geojson', data: EMPTY_FC, tolerance: 0.3 });
    ensureSource('grid-building-meters', { type: 'geojson', data: EMPTY_FC, tolerance: 0.3 });

    function addTop(layer) {
      map.addLayer(layer);
    }

    // 1. 3D buildings above base layers
    addTop(buildRealBuildingsLayer(palette));
    // 2–3. 415 V street mains (Night glow + mains), still BELOW the isolation mask
    addTop(buildStreetMainsLayer(palette, true));
    addTop(buildStreetMainsLayer(palette, false));
    // 4–5. 100% opaque isolation mask + crisp perimeter outline
    addTop(buildMaskFillLayer(palette));
    addTop(buildMaskOutlineLayer(palette));
    // 6. Live 415 V building service drops + meters
    addTop(buildBuildingDropsLayer(palette));
    addTop(buildBuildingMetersLayer(palette));
    // 7. 11 kV urban mesh + 300+ Ward DTs
    addTop(
      buildGridEdgeLayer('grid-11kv-feeders', '11', palette, {
        colorKey: 'line11',
        minzoom: 12.6,
        width: widthExpression([12.6, 0.75, 14.0, 1.15, 16.0, 1.7]),
        opacity: 0.8
      })
    );
    addTop(buildDtNodesLayer(palette));
    // 8. 33 kV primary feeders + FLISR backup ties
    addTop(
      buildGridEdgeLayer('grid-33kv-feeders', '33', palette, {
        colorKey: 'line33',
        minzoom: 11.2,
        width: widthExpression([11.2, 1.05, 13.0, 1.5, 15.0, 2.2]),
        opacity: 0.9
      })
    );
    addTop(
      buildGridEdgeLayer('grid-flisr-ties', '33', palette, {
        tie: true,
        minzoom: 11.2,
        width: widthExpression([11.2, 1.3, 13.0, 1.7, 15.0, 2.2])
      })
    );
    // 9. 110 / 230 / 400 kV hierarchy
    addTop(
      buildGridEdgeLayer('grid-110kv-ring', '110', palette, {
        colorKey: 'line110',
        width: widthExpression([10.8, 1.35, 12.4, 1.9, 14.4, 2.5]),
        opacity: 0.92
      })
    );
    addTop(
      buildGridEdgeLayer('grid-230kv-trunks', '230', palette, {
        colorKey: 'line230',
        width: widthExpression([10.8, 2.0, 12.4, 2.8, 14.4, 3.6]),
        opacity: 0.95
      })
    );
    addTop(
      buildGridEdgeLayer('grid-400kv-backbone', '400', palette, {
        colorKey: 'line400',
        width: widthExpression([10.8, 2.8, 12.4, 3.8, 14.4, 4.8]),
        opacity: 0.96
      })
    );
    // 10. 3D power structures
    addTop(buildPowerStructuresLayer(palette));
    // 11. Upstream trace highlight
    addTop(buildTraceLayer(palette));
    // 12. Animated power flow pulses
    addTop(buildFlowLayer(palette));
    // 13. Selection halo + ring
    addTop(buildSelectionGlowLayer(palette));
    addTop(buildSelectionRingLayer(palette));
    // 14. Asset markers & labels
    addTop(buildAssetMarkersLayer(palette));
    addTop(buildAssetLabelsLayer(palette));
    // 15. FLISR tie badges
    addTop(buildTieLabelsLayer());

    state.styleReady = true;
    applyLayerVisibility();
    restoreSelectionVisuals();
    syncPulseAnimation();
    if (connector) connector.forceRefresh();
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Layer visibility & filters
  // ───────────────────────────────────────────────────────────────────────────
  function allowedMarkerGroups() {
    const groups = [];
    if (state.layers.eht) groups.push('plants', 'eht');
    if (state.layers.ring110) groups.push('sub110');
    if (state.layers.feeders33) groups.push('dist33');
    if (state.layers.der) groups.push('der');
    if (state.layers.landmarks) groups.push('landmarks');
    return groups;
  }

  function groupFilter(groups) {
    if (!groups.length) return ['==', ['get', 'group'], '__none__'];
    return ['in', ['get', 'group'], ['literal', groups]];
  }

  function applyLayerVisibility() {
    if (!map) return;
    const setVisibility = (layerId, visible) => {
      if (!map.getLayer(layerId)) return;
      map.setLayoutProperty(layerId, 'visibility', visible ? 'visible' : 'none');
    };
    setVisibility('3d-city-buildings', state.layers.buildings);
    setVisibility('chennai-isolation-mask', state.layers.mask);
    setVisibility('chennai-perimeter-outline', state.layers.mask);
    setVisibility('grid-415v-street-mains', state.layers.drops415);
    setVisibility('grid-415v-street-mains-glow', state.layers.drops415 && state.theme === 'night');
    setVisibility('grid-building-drops', state.layers.drops415);
    setVisibility('grid-building-meters', state.layers.drops415);
    setVisibility('grid-11kv-feeders', state.layers.mesh11);
    setVisibility('grid-dt-nodes', state.layers.mesh11);
    setVisibility('grid-33kv-feeders', state.layers.feeders33);
    setVisibility('grid-flisr-ties', state.layers.ties);
    setVisibility('grid-tie-labels', state.layers.ties);
    setVisibility('grid-110kv-ring', state.layers.ring110);
    setVisibility('grid-230kv-trunks', state.layers.eht);
    setVisibility('grid-400kv-backbone', state.layers.eht);
    setVisibility('grid-animated-flow', flowLayersVisible());
    setVisibility('grid-trace-highlight', true);

    const groups = allowedMarkerGroups();
    const markerFilter = groupFilter(groups);
    if (map.getLayer('grid-asset-markers')) {
      map.setFilter('grid-asset-markers', markerFilter);
      setVisibility('grid-asset-markers', groups.length > 0);
    }
    if (map.getLayer('grid-asset-labels')) {
      map.setFilter('grid-asset-labels', markerFilter);
      setVisibility('grid-asset-labels', groups.length > 0);
    }
    const structureGroups = groups.filter((g) =>
      ['plants', 'eht', 'sub110', 'dist33', 'der'].includes(g)
    );
    if (map.getLayer('grid-3d-power-structures')) {
      map.setFilter('grid-3d-power-structures', groupFilter(structureGroups));
      setVisibility('grid-3d-power-structures', structureGroups.length > 0);
    }
    if (map.getLayer('building-3d')) {
      map.setLayoutProperty('building-3d', 'visibility', 'none');
    }
    if (connector) connector.setEnabled(state.layers.drops415);
  }

  function syncLayerUI() {
    layerButtons.forEach((button) => {
      const key = button.dataset.layer;
      button.setAttribute('aria-checked', String(Boolean(state.layers[key])));
    });
    const allOn = Object.values(state.layers).every(Boolean);
    if (resetLayersBtn) resetLayersBtn.disabled = allOn;
  }

  function setLayerVisible(key, visible) {
    if (!Object.prototype.hasOwnProperty.call(state.layers, key)) return false;
    const next = Boolean(visible);
    if (state.layers[key] === next) return true;
    state.layers[key] = next;
    applyLayerVisibility();
    syncLayerUI();
    if (key === 'eht' || key === 'ring110' || key === 'feeders33') syncPulseAnimation();
    if (key === 'buildings' && connector) connector.schedule();
    if (!next && map) map.getCanvas().style.cursor = '';
    emit('layerchange', { layer: key, visible: next, layers: { ...state.layers } });
    return true;
  }

  function setAllLayersVisible(visible) {
    let changed = false;
    Object.keys(state.layers).forEach((key) => {
      if (state.layers[key] !== Boolean(visible)) changed = true;
      state.layers[key] = Boolean(visible);
    });
    if (changed) {
      applyLayerVisibility();
      syncLayerUI();
      syncPulseAnimation();
      if (connector) connector.schedule();
      if (map) map.getCanvas().style.cursor = '';
      emit('layerchange', {
        layer: 'all',
        visible: Boolean(visible),
        layers: { ...state.layers }
      });
    }
    return changed;
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Selection & trace visuals
  // ───────────────────────────────────────────────────────────────────────────
  function setSelectionPoint(coordinates) {
    const selectionSource = map && map.getSource('grid-selection');
    if (!selectionSource) return;
    if (coordinates) {
      selectionSource.setData({
        type: 'Feature',
        properties: {},
        geometry: { type: 'Point', coordinates }
      });
    } else {
      selectionSource.setData(EMPTY_FC);
    }
  }

  function applySelectionVisuals(assetId) {
    state.selectedAssetId = assetId || null;
    const asset = assetId ? assetById.get(assetId) : null;
    if (asset) setSelectionPoint(asset.coordinates);
    else if (!state.selectedBuildingId) setSelectionPoint(null);
  }

  function restoreSelectionVisuals() {
    if (state.selectedBuildingId) {
      const info = connector.getBuildingInfoById(state.selectedBuildingId);
      if (info) setSelectionPoint(info.coordinates);
      return;
    }
    if (state.selectedAssetId && assetById.has(state.selectedAssetId)) {
      applySelectionVisuals(state.selectedAssetId);
    } else {
      applySelectionVisuals(null);
    }
  }

  function setTraceSource(featureCollection) {
    const source = map && map.getSource('grid-trace');
    if (source) source.setData(featureCollection || EMPTY_FC);
  }

  function clearTraceVisuals() {
    setTraceSource(EMPTY_FC);
    state.tracedNodeId = null;
    state.tracedBuildingId = null;
    state.lastTrace = null;
  }

  function traceUpstream(nodeId) {
    if (!nodeId) return null;
    const trace = topology.traceUpstream(nodeId);
    if (!trace) return null;
    setTraceSource(trace.segments);
    state.tracedNodeId = trace.nodeId;
    state.tracedBuildingId = null;
    state.lastTrace = trace;
    const result = {
      nodeId: trace.nodeId,
      requestedId: nodeId,
      hops: trace.hopsCount,
      segments: trace.segments.features.length,
      chain: trace.chain.slice(),
      chainNodes: trace.chainNodes,
      rootId: trace.rootId,
      rootName: trace.rootName,
      reachesBulk400kV: trace.reachesBulk400kV,
      hopsDetail: trace.hops
    };
    emit('trace', { ...result });
    return result;
  }

  function clearTrace(options) {
    clearTraceVisuals();
    if (options && options.closePopup) closePopup();
    else emit('traceclear', {});
    return true;
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Inspector cards
  // ───────────────────────────────────────────────────────────────────────────
  function chainRoleLabel(node) {
    if (!node) return 'Grid Asset';
    switch (node.kind) {
      case 'ward_dt':
        return 'Ward Distribution Transformer';
      case 'distribution_33':
        return '33/11 kV Distribution Substation';
      case 'substation_110':
        return '110 kV Sub-Transmission Hub';
      case 'substation_230':
        return '230 kV Bulk Metro Hub';
      case 'substation_400':
        return '400 kV EHT Super-Grid Hub';
      case 'power_plant':
        return 'Power Plant Generation';
      case 'eht_gate':
        return '400 kV Grid Infeed Gate';
      case 'der_solar':
      case 'der_wind':
      case 'der_bess':
        return 'DER / Storage';
      default:
        return String(node.kind || 'Grid Asset').replace(/_/g, ' ');
    }
  }

  function appendTraceSection(card, trace, options) {
    if (!trace) return;
    const opts = options || {};
    const section = document.createElement('section');
    section.className = 'trace-chain-block';
    const head = document.createElement('div');
    head.className = 'trace-chain-head';
    const title = document.createElement('h3');
    title.textContent = opts.title || '6-Tier Upstream Supply Chain';
    const meta = document.createElement('span');
    meta.textContent = `${trace.hopsCount || 0} hops → ${trace.rootName || 'source'}`;
    head.append(title, meta);
    const list = document.createElement('ol');
    list.className = 'trace-chain';
    const addItem = (tierLabel, role, name, detail, kindClass) => {
      const item = document.createElement('li');
      item.className = `trace-chain__item ${kindClass || ''}`.trim();
      const tier = document.createElement('span');
      tier.className = 'trace-chain__tier';
      tier.textContent = tierLabel;
      const body = document.createElement('span');
      body.className = 'trace-chain__body';
      const strong = document.createElement('strong');
      strong.textContent = name;
      const em = document.createElement('em');
      em.textContent = detail ? `${role} · ${detail}` : role;
      body.append(strong, em);
      item.append(tier, body);
      list.appendChild(item);
    };
    if (opts.dropLabel) {
      addItem('T6', opts.dropLabel.role, opts.dropLabel.name, opts.dropLabel.detail, 'is-drop');
    }
    const nodes = (trace.chainNodes || []).slice();
    if (opts.leafFirst === false) nodes.reverse();
    nodes.forEach((node) => {
      addItem(
        `T${Math.max(1, Number(node.tier || 1))}`,
        chainRoleLabel(node),
        node.name,
        node.voltage || '',
        Number(node.tier) === 1 ? 'is-root' : ''
      );
    });
    section.append(head, list);
    card.appendChild(section);
  }

  function makeClearButton() {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'trace-clear-btn';
    button.textContent = 'Clear Path Trace';
    button.addEventListener('click', (event) => {
      event.stopPropagation();
      clearTrace({ closePopup: true });
    });
    return button;
  }

  function choosePopupAnchor(coordinates) {
    if (!map) return 'top';
    const pt = map.project(coordinates);
    const w = map.getCanvas().clientWidth || window.innerWidth;
    const h = map.getCanvas().clientHeight || window.innerHeight;
    const rx = pt.x / Math.max(1, w);
    const ry = pt.y / Math.max(1, h);
    if (w <= 760) {
      const vertical = ry > 0.5 ? 'bottom' : 'top';
      const px = rx * w;
      if (px < 160) return `${vertical}-left`;
      if (px > w - 160) return `${vertical}-right`;
      return vertical;
    }
    return ry > 0.5 ? 'bottom' : 'top';
  }

  function createAssetCard(asset, trace) {
    const card = document.createElement('article');
    card.className = 'asset-card';
    card.style.setProperty('--tone', TONE_BY_CATEGORY[asset.category] || 'var(--accent)');

    const head = document.createElement('header');
    head.className = 'asset-card__head';

    const kicker = document.createElement('p');
    kicker.className = 'asset-card__kicker';
    kicker.textContent = asset.kindLabel || asset.category || 'Grid Asset';

    const title = document.createElement('h2');
    title.className = 'asset-card__title';
    title.textContent = asset.name || asset.id;

    head.append(kicker, title);

    const rows = document.createElement('dl');
    rows.className = 'asset-card__rows';

    function addRow(label, value, options) {
      const row = document.createElement('div');
      row.className = 'asset-row';
      const term = document.createElement('dt');
      term.textContent = label;
      const detail = document.createElement('dd');
      if (options && options.mono) detail.classList.add('is-mono');
      if (value instanceof Node) detail.appendChild(value);
      else detail.textContent = value;
      row.append(term, detail);
      rows.appendChild(row);
    }

    addRow('Asset ID', asset.id, { mono: true });
    addRow('Type', asset.kindLabel || asset.category || 'Grid asset');
    addRow('Voltage Class', asset.voltage || '—');
    addRow('Rated Capacity', asset.capacity || '—');
    if (asset.zoneName) addRow('GCC Zone', `${asset.zoneId || ''} · ${asset.zoneName}`.trim());
    if (asset.operator) addRow('Operator', asset.operator);

    const sensor = document.createElement('span');
    const metered = String(asset.sensorStatus || '').startsWith('Metered');
    sensor.className = `sensor-pill ${metered ? 'is-metered' : 'is-unmetered'}`;
    const dot = document.createElement('span');
    dot.className = 'sensor-pill__dot';
    dot.setAttribute('aria-hidden', 'true');
    sensor.append(dot, document.createTextNode(asset.sensorStatus || 'Unmetered — M4 WLS'));
    addRow('Sensor Status', sensor);

    addRow(
      'Coordinates',
      `${Number(asset.lat).toFixed(4)}° N, ${Number(asset.lng).toFixed(4)}° E`,
      { mono: true }
    );
    if (asset.osmName || asset.osm) {
      addRow('OSM Record', `${asset.osmId || 'OpenStreetMap'} · ${asset.osmName || asset.name}`);
    }

    card.append(head, rows);
    if (trace && (trace.chainNodes || []).length) {
      appendTraceSection(card, trace, {
        title: 'Upstream Supply Chain',
        leafFirst: false
      });
    }

    const foot = document.createElement('footer');
    foot.className = 'asset-card__foot';
    const status = document.createElement('span');
    status.textContent = asset.status || 'Mapped asset';
    if (trace) {
      foot.append(status, makeClearButton());
    } else {
      const datum = document.createElement('span');
      datum.textContent = 'WGS 84';
      foot.append(status, datum);
    }
    card.appendChild(foot);
    return card;
  }

  function createBuildingCard(info) {
    const card = document.createElement('article');
    card.className = 'asset-card asset-card--building';
    card.style.setProperty('--tone', info.metered ? 'var(--cobalt)' : 'var(--green)');

    const head = document.createElement('header');
    head.className = 'asset-card__head';
    const kicker = document.createElement('p');
    kicker.className = 'asset-card__kicker';
    kicker.textContent = 'Building · 415 V Service Drop';
    const title = document.createElement('h2');
    title.className = 'asset-card__title';
    title.textContent = info.classification;
    head.append(kicker, title);

    const rows = document.createElement('dl');
    rows.className = 'asset-card__rows';
    function addRow(label, value, options) {
      const row = document.createElement('div');
      row.className = 'asset-row';
      const term = document.createElement('dt');
      term.textContent = label;
      const detail = document.createElement('dd');
      if (options && options.mono) detail.classList.add('is-mono');
      if (value instanceof Node) detail.appendChild(value);
      else detail.textContent = value;
      row.append(term, detail);
      rows.appendChild(row);
    }

    addRow('Building ID', info.id, { mono: true });
    addRow(
      'Footprint Area',
      `${Number(info.areaM2).toLocaleString()} m² · ${info.heightM} m (${info.floors} fl)`
    );
    addRow('Estimated Load', `${info.loadKw} kW`);

    const sensor = document.createElement('span');
    sensor.className = `sensor-pill ${info.metered ? 'is-metered' : 'is-unmetered'}`;
    const dot = document.createElement('span');
    dot.className = 'sensor-pill__dot';
    dot.setAttribute('aria-hidden', 'true');
    sensor.append(dot, document.createTextNode(info.meterStatus));
    addRow('Meter Tier', sensor);

    addRow(
      'Serving Ward DT',
      `${info.dtId || '—'} · ${info.dtZone || ''} (${info.dtDistanceM} m)`
    );
    addRow('415 V Connection', info.connection || '415 V street main');

    card.append(head, rows);
    appendTraceSection(card, info.trace, {
      title: '6-Tier Upstream Supply Chain',
      dropLabel: {
        role: 'Service Drop',
        name: '415 V Building Drop',
        detail: `${info.connection || '415 V street main'} · ${info.loadKw} kW`
      },
      leafFirst: true
    });

    const foot = document.createElement('footer');
    foot.className = 'asset-card__foot';
    const status = document.createElement('span');
    status.textContent = `Path traced · ${info.trace ? info.trace.hopsCount : 0} hops`;
    foot.append(status, makeClearButton());
    card.appendChild(foot);
    return card;
  }

  function dismissPopup() {
    if (activePopup) {
      const popup = activePopup;
      activePopup = null;
      popup.remove();
    }
    applySelectionVisuals(null);
    clearTraceVisuals();
  }

  function closePopup() {
    clearTraceVisuals();
    const hadPopup = Boolean(activePopup);
    if (activePopup) {
      const popup = activePopup;
      activePopup = null;
      popup.remove();
    }
    state.selectedBuildingId = null;
    applySelectionVisuals(null);
    setSelectionPoint(null);
    if (hadPopup) emit('popupclose', {});
  }

  function openAssetPopup(asset) {
    if (!asset || !map) return;
    dismissPopup();
    closePopup();
    state.selectedAssetId = asset.id;
    applySelectionVisuals(asset.id);
    let traceResult = null;
    if (topology.nodes.has(asset.id) || topology.ties.has(asset.id)) {
      traceResult = traceUpstream(asset.id);
    }

    const popup = new maplibregl.Popup({
      offset: 12,
      anchor: choosePopupAnchor(asset.coordinates),
      closeButton: true,
      className: 'gm-popup',
      maxWidth: '342px',
      focusAfterOpen: false
    });
    popup.setLngLat(asset.coordinates).setDOMContent(createAssetCard(asset, traceResult)).addTo(map);
    activePopup = popup;
    popup.on('close', () => {
      if (activePopup === popup) {
        activePopup = null;
        applySelectionVisuals(null);
        clearTraceVisuals();
        emit('popupclose', { assetId: asset.id, asset });
      }
    });
    emit('assetselect', { assetId: asset.id, asset, trace: traceResult });
  }

  function openBuildingPopup(info) {
    if (!info || !map) return;
    dismissPopup();
    closePopup();
    state.selectedBuildingId = info.id;
    state.tracedBuildingId = info.id;
    state.tracedNodeId = info.dtId;
    setSelectionPoint(info.coordinates);
    setTraceSource(connector.getBuildingTrace(info));
    state.lastTrace = info.trace;

    const popup = new maplibregl.Popup({
      offset: 12,
      anchor: choosePopupAnchor(info.coordinates),
      closeButton: true,
      className: 'gm-popup gm-popup--building',
      maxWidth: '352px',
      focusAfterOpen: false
    });
    popup.setLngLat(info.coordinates).setDOMContent(createBuildingCard(info)).addTo(map);
    activePopup = popup;
    popup.on('close', () => {
      if (activePopup === popup) {
        activePopup = null;
        state.selectedBuildingId = null;
        setSelectionPoint(null);
        clearTraceVisuals();
        emit('popupclose', { buildingId: info.id, building: info });
      }
    });
    emit('buildingselect', { buildingId: info.id, building: info, trace: info.trace });
  }

  function queryAssetAt(point) {
    if (!map) return null;
    const layers = [
      'grid-tie-labels',
      'grid-asset-markers',
      'grid-dt-nodes',
      'grid-asset-labels'
    ].filter((layerId) => map.getLayer(layerId));
    if (!layers.length) return null;
    let hits = [];
    try {
      hits = map.queryRenderedFeatures(point, { layers });
    } catch (error) {
      return null;
    }
    for (let i = 0; i < hits.length; i += 1) {
      const properties = hits[i].properties || {};
      const id = String(properties.assetId || properties.id || '');
      const asset = assetById.get(id);
      if (asset) return asset;
    }
    return null;
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Camera helpers
  // ───────────────────────────────────────────────────────────────────────────
  function setActivePreset(key) {
    state.activePreset = key || null;
    presetButtons.forEach((button) => {
      const active = button.dataset.preset === state.activePreset;
      button.classList.toggle('is-active', active);
      button.setAttribute('aria-pressed', String(active));
    });
  }

  function fitGreaterChennai(options) {
    if (!map) return false;
    const opts = options || {};
    if (!opts.keepPreset) {
      setActivePreset(null);
      closePopup();
    }
    const narrow = window.innerWidth <= 760;
    const padding = narrow
      ? { top: 72, right: 16, bottom: 124, left: 16 }
      : {
          top: 70,
          right: 56,
          bottom: 104,
          left: state.sidebarCollapsed ? 30 : 356
        };
    let target = null;
    try {
      target = map.cameraForBounds(CHENNAI_VIEW_BOUNDS, { padding });
    } catch (error) {
      target = null;
    }
    const camera = {
      center: target && target.center ? target.center : CAMERA.center,
      zoom: target && typeof target.zoom === 'number' ? target.zoom - 0.05 : CAMERA.zoom,
      pitch: narrow ? 42 : 48,
      bearing: narrow ? 7 : 9,
      essential: true
    };
    if (reduceMotion.matches) map.jumpTo(camera);
    else map.easeTo({ ...camera, duration: 1350 });
    return true;
  }

  function goToPreset(key) {
    const preset = PRESETS[key];
    if (!preset || !map) return false;
    if (key === 'overview' || preset.fit) {
      setActivePreset('overview');
      closePopup();
      fitGreaterChennai({ keepPreset: true });
      emit('camerapreset', { preset: key });
      return true;
    }
    setActivePreset(key);
    closePopup();
    const camera = {
      center: preset.center,
      zoom: preset.zoom,
      pitch: preset.pitch,
      bearing: preset.bearing,
      essential: true
    };
    if (reduceMotion.matches) map.jumpTo(camera);
    else map.flyTo({ ...camera, duration: preset.duration });
    emit('camerapreset', { preset: key });
    return true;
  }

  function selectAsset(assetId, options) {
    const asset = assetById.get(assetId);
    if (!asset || !map || !state.mapReady) return false;
    const opts = options || {};
    if (opts.fly) {
      const detailZoom = ['ward_dt', 'distribution_xfm'].includes(asset.category) ? 15.6 : 14.4;
      const camera = {
        center: asset.coordinates,
        zoom: Math.min(16.2, Math.max(map.getZoom(), detailZoom)),
        pitch: Math.max(map.getPitch(), 42),
        bearing: map.getBearing(),
        essential: true
      };
      if (reduceMotion.matches) map.jumpTo(camera);
      else map.easeTo({ ...camera, duration: 850 });
    }
    if (opts.openPopup !== false) {
      openAssetPopup(asset);
    } else {
      applySelectionVisuals(asset.id);
      if (topology.nodes.has(asset.id)) traceUpstream(asset.id);
    }
    return true;
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Camera readout & controls
  // ───────────────────────────────────────────────────────────────────────────
  function updateReadout() {
    if (!map) return;
    const center = map.getCenter();
    if (readoutLat) readoutLat.textContent = `${Math.abs(center.lat).toFixed(4)}° N`;
    if (readoutLng) readoutLng.textContent = `${Math.abs(center.lng).toFixed(4)}° E`;
    if (readoutZoom) readoutZoom.textContent = map.getZoom().toFixed(2);
    if (readoutView) {
      const pitch = Math.round(map.getPitch()) || 0;
      const bearing = Math.round(map.getBearing()) || 0;
      readoutView.textContent = `${pitch > 8 ? '3D' : '2D'} · ${pitch}° · ${bearing >= 0 ? '+' : ''}${bearing}°`;
    }
  }

  function syncCompass() {
    if (!map || !compassNeedle) return;
    compassNeedle.style.transform = `rotate(${(-map.getBearing()).toFixed(2)}deg)`;
  }

  function syncTiltButton() {
    if (!map) return;
    const is3D = map.getPitch() > 8;
    if (is3D === lastIs3D) return;
    lastIs3D = is3D;
    if (tiltToggle) {
      tiltToggle.textContent = is3D ? '3D' : '2D';
      tiltToggle.setAttribute('aria-pressed', String(is3D));
      const label = is3D ? 'Switch to 2D view' : 'Switch to 3D view';
      tiltToggle.setAttribute('aria-label', label);
      tiltToggle.title = label;
    }
    updateReadout();
  }

  function scheduleReadout() {
    if (readoutRaf) return;
    readoutRaf = window.requestAnimationFrame(() => {
      readoutRaf = 0;
      updateReadout();
      syncCompass();
      syncTiltButton();
    });
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Theme
  // ───────────────────────────────────────────────────────────────────────────
  function syncThemeButtons() {
    themeButtons.forEach((button) => {
      const active = button.dataset.themeBtn === state.theme;
      button.classList.toggle('is-active', active);
      button.setAttribute('aria-pressed', String(active));
    });
  }

  function applyTheme(mode) {
    if (!THEME_MODES.includes(mode)) return false;
    if (state.theme === mode) return false;
    state.theme = mode;
    document.body.dataset.theme = mode;
    const themeMeta = document.querySelector('meta[name="theme-color"]');
    if (themeMeta) themeMeta.setAttribute('content', THEME_META_COLORS[mode] || '#e9eff5');
    syncThemeButtons();
    closePopup();
    emit('themechange', { theme: mode });
    if (map && state.mapReady) {
      state.styleReady = false;
      map.setStyle(STYLE_URLS[mode], { diff: false });
    }
    return true;
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Sidebar
  // ───────────────────────────────────────────────────────────────────────────
  function setSidebarCollapsed(collapsed, options) {
    const value = Boolean(collapsed);
    const opts = options || { manageFocus: true };
    state.sidebarCollapsed = value;
    document.body.classList.toggle('sidebar-collapsed', value);
    if (sidebarEl) sidebarEl.inert = value;
    if (sidebarToggle) {
      sidebarToggle.setAttribute('aria-expanded', String(!value));
      sidebarToggle.setAttribute('aria-label', value ? 'Expand sidebar' : 'Collapse sidebar');
      sidebarToggle.title = value ? 'Expand map layers' : 'Collapse sidebar';
    }
    if (layersBtn) layersBtn.setAttribute('aria-expanded', String(!value));
    if (sidebarReopen) {
      sidebarReopen.tabIndex = value ? 0 : -1;
      sidebarReopen.setAttribute('aria-hidden', String(!value));
    }
    if (opts.manageFocus !== false) {
      if (value) {
        if (sidebarEl && sidebarEl.contains(document.activeElement) && sidebarToggle) {
          sidebarToggle.focus({ preventScroll: true });
        }
      } else if (document.activeElement === sidebarReopen && sidebarToggle) {
        sidebarToggle.focus({ preventScroll: true });
      }
    }
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Inventory card
  // ───────────────────────────────────────────────────────────────────────────
  function updateInventoryCard() {
    const stats = (data && data.network6Tier) || dist.stats || {};
    if (inventoryCountsEl) {
      const feeders = Math.max(0, Number(stats.edges || 0) - Number(stats.ties || 0));
      inventoryCountsEl.textContent = `${stats.plants || 0} Plants · ${stats.substations || 0} Substations · ${stats.wardDts || 0} Ward DTs · ${feeders} Feeders`;
    }
    const live = connector.getStats();
    state.liveBuildingStats = live;
    if (inventoryWiredEl) {
      inventoryWiredEl.textContent = `Live Viewport Buildings Wired: ${live.viewportBuildingsWired || 0}`;
    }
    const card = document.getElementById('inventoryCard');
    if (card) {
      card.dataset.buildingsWired = String(live.viewportBuildingsWired || 0);
      card.dataset.metered = String(live.meteredCount || 0);
      card.dataset.unmetered = String(live.unmeteredCount || 0);
    }
    if (data) data.liveBuildingDrops = live.viewportBuildingsWired || 0;
  }

  function handleBuildingsUpdate(stats) {
    state.liveBuildingStats = stats;
    updateInventoryCard();
    emit('buildingswired', stats);
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Step-3 programmatic state hooks
  // ───────────────────────────────────────────────────────────────────────────
  function normaliseStatus(status) {
    const value = String(status || 'normal').toLowerCase();
    if (['normal', 'ok', 'clear', 'energized'].includes(value)) return 'normal';
    if (['fault', 'trip', 'tripped', 'alert'].includes(value)) return 'fault';
    if (['overload', 'warning', 'overloaded'].includes(value)) return 'overload';
    if (['outage', 'offline', 'deenergized', 'blackout'].includes(value)) return 'outage';
    return value;
  }

  function setAssetState(id, status) {
    if (!id) return false;
    const assetId = String(id);
    if (!topology.nodes.has(assetId) && !topology.ties.has(assetId)) return false;
    const normalised = normaliseStatus(status);
    if (normalised === 'normal') state.assetStates.delete(assetId);
    else state.assetStates.set(assetId, normalised);
    if (map && map.getSource('grid-network-nodes')) {
      try {
        map.setFeatureState(
          { source: 'grid-network-nodes', id: assetId },
          { status: normalised === 'normal' ? null : normalised }
        );
      } catch (error) {
        console.warn('[GRIDMIND] setAssetState feature-state failed', error);
      }
    }
    emit('assetstate', { id: assetId, status: normalised });
    return true;
  }

  function setEdgeState(id, status) {
    if (!id) return false;
    const edgeId = String(id);
    if (!topology.edges.has(edgeId)) return false;
    const normalised = normaliseStatus(status);
    if (normalised === 'normal') state.edgeStates.delete(edgeId);
    else state.edgeStates.set(edgeId, normalised);
    if (map && map.getSource('grid-edges')) {
      try {
        map.setFeatureState(
          { source: 'grid-edges', id: edgeId },
          { status: normalised === 'normal' ? null : normalised }
        );
      } catch (error) {
        console.warn('[GRIDMIND] setEdgeState feature-state failed', error);
      }
    }
    emit('edgestate', { id: edgeId, status: normalised });
    return true;
  }

  function getNetworkStats() {
    const network = topology.getNetworkStats();
    const live = connector.getStats();
    return {
      ...network,
      inventory: {
        plants: network.plants,
        substations: network.substations,
        wardDts: network.wardDts,
        feeders: network.feeders,
        edges: network.edges,
        ties: network.ties,
        zones: network.zones
      },
      liveBuildings: live,
      viewportBuildingsWired: live.viewportBuildingsWired,
      meteredBuildingMeters: live.meteredCount,
      unmeteredBuildingMeters: live.unmeteredCount,
      meterSplitPercent: {
        metered: live.meteredPercent,
        unmetered: Math.round((100 - live.meteredPercent) * 10) / 10
      },
      trace: {
        nodeId: state.tracedNodeId,
        buildingId: state.tracedBuildingId,
        hops: state.lastTrace ? state.lastTrace.hopsCount : 0,
        segments: state.lastTrace ? state.lastTrace.segments.features.length : 0
      },
      assetStates: Object.fromEntries(state.assetStates),
      edgeStates: Object.fromEntries(state.edgeStates)
    };
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Public API
  // ───────────────────────────────────────────────────────────────────────────
  const api = {
    version: '6.2-step02',
    map: null,
    data,
    distribution: dist,
    topology,
    connector,
    assets: ASSET_LIST,
    getAsset: (id) => assetById.get(id) || null,
    selectAsset,
    closePopup,
    openBuildingPopup,
    on,
    off,
    emit,
    setTheme: applyTheme,
    getTheme: () => state.theme,
    setLayerVisibility: setLayerVisible,
    showAllLayers: () => setAllLayersVisible(true),
    getLayerVisibility: () => ({ ...state.layers }),
    flyToPreset: goToPreset,
    fitGreaterChennai: () => fitGreaterChennai({ keepPreset: false }),
    setSidebarCollapsed: (collapsed) => {
      setSidebarCollapsed(collapsed, { manageFocus: false });
      return state.sidebarCollapsed;
    },
    setAssetState,
    setEdgeState,
    traceUpstream,
    clearTrace,
    getNetworkStats,
    getState: () => ({
      theme: state.theme,
      layers: { ...state.layers },
      sidebarCollapsed: state.sidebarCollapsed,
      activePreset: state.activePreset,
      selectedAssetId: state.selectedAssetId,
      selectedBuildingId: state.selectedBuildingId,
      tracedNodeId: state.tracedNodeId,
      tracedBuildingId: state.tracedBuildingId,
      liveBuildingStats: connector.getStats(),
      mapReady: state.mapReady,
      styleReady: state.styleReady
    }),
    getCamera: () => {
      if (!map) return null;
      const center = map.getCenter();
      return {
        center: [center.lng, center.lat],
        zoom: map.getZoom(),
        pitch: map.getPitch(),
        bearing: map.getBearing()
      };
    }
  };

  window.GRIDMIND_MAP = api;

  // ───────────────────────────────────────────────────────────────────────────
  // UI bindings
  // ───────────────────────────────────────────────────────────────────────────
  function bindInterface() {
    themeButtons.forEach((button) => {
      button.addEventListener('click', () => applyTheme(button.dataset.themeBtn));
    });
    layerButtons.forEach((button) => {
      button.addEventListener('click', () => {
        const key = button.dataset.layer;
        setLayerVisible(key, !state.layers[key]);
      });
    });
    if (resetLayersBtn) {
      resetLayersBtn.addEventListener('click', () => setAllLayersVisible(true));
    }
    presetButtons.forEach((button) => {
      button.addEventListener('click', () => goToPreset(button.dataset.preset));
    });
    if (sidebarToggle) {
      sidebarToggle.addEventListener('click', () => setSidebarCollapsed(!state.sidebarCollapsed));
    }
    if (sidebarReopen) {
      sidebarReopen.addEventListener('click', () => setSidebarCollapsed(false));
    }
    if (layersBtn) {
      layersBtn.addEventListener('click', () => setSidebarCollapsed(!state.sidebarCollapsed));
    }
    if (compassBtn) {
      compassBtn.addEventListener('click', () => {
        if (!map) return;
        setActivePreset(null);
        map.easeTo({ bearing: 0, duration: motionDuration(450), essential: true });
      });
    }
    if (tiltToggle) {
      tiltToggle.addEventListener('click', () => {
        if (!map) return;
        setActivePreset(null);
        const nextIs3D = map.getPitch() <= 8;
        map.easeTo({
          pitch: nextIs3D ? 55 : 0,
          bearing: nextIs3D ? -15 : 0,
          duration: motionDuration(650),
          essential: true
        });
      });
    }
    if (zoomInBtn) {
      zoomInBtn.addEventListener('click', () => {
        if (!map) return;
        setActivePreset(null);
        map.easeTo({
          zoom: map.getZoom() + 1,
          duration: motionDuration(260),
          essential: true
        });
      });
    }
    if (zoomOutBtn) {
      zoomOutBtn.addEventListener('click', () => {
        if (!map) return;
        setActivePreset(null);
        map.easeTo({
          zoom: map.getZoom() - 1,
          duration: motionDuration(260),
          essential: true
        });
      });
    }
    if (fitBtn) {
      fitBtn.addEventListener('click', () => fitGreaterChennai({ keepPreset: false }));
    }
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && activePopup) closePopup();
    });
    syncLayerUI();
    syncThemeButtons();
    setSidebarCollapsed(window.innerWidth <= 760, { manageFocus: false });
    updateInventoryCard();
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Map initialisation
  // ───────────────────────────────────────────────────────────────────────────
  function initMap() {
    try {
      map = new maplibregl.Map({
        container: 'map',
        style: STYLE_URLS[state.theme],
        center: CAMERA.center,
        zoom: CAMERA.zoom,
        pitch: CAMERA.pitch,
        bearing: CAMERA.bearing,
        minZoom: CAMERA.minZoom,
        maxZoom: CAMERA.maxZoom,
        maxBounds: CAMERA.maxBounds,
        maxPitch: 68,
        attributionControl: false,
        canvasContextAttributes: { antialias: true },
        fadeDuration: 180,
        refreshExpiredTiles: true
      });
    } catch (error) {
      setStatus('WebGL could not start, so the 3D map is unavailable in this browser.', {
        error: true
      });
      console.error('[GRIDMIND] Map initialisation failed', error);
      return false;
    }

    api.map = map;

    map.on('styleimagemissing', (event) => {
      if (!event || !event.id || map.hasImage(event.id)) return;
      map.addImage(event.id, { width: 1, height: 1, data: new Uint8Array(4) }, { pixelRatio: 1 });
    });

    map.on('style.load', () => {
      attachCustomLayers();
    });

    map.on('load', () => {
      if (!state.styleReady) attachCustomLayers();
      state.mapReady = true;
      window.clearTimeout(loadTimeout);
      hideStatus(350);
      applyLayerVisibility();
      restoreSelectionVisuals();
      syncPulseAnimation();
      updateReadout();
      syncCompass();
      syncTiltButton();
      updateInventoryCard();
      emit('ready', api);
    });

    map.on('error', (event) => {
      if (!state.mapReady) {
        const message =
          event && event.error && event.error.message ? event.error.message : 'unknown map error';
        console.warn('[GRIDMIND] Basemap warning:', message);
      }
    });

    map.on('move', scheduleReadout);
    map.on('pitchend', syncTiltButton);
    map.on('moveend', syncTiltButton);
    map.on('dragstart', () => setActivePreset(null));
    map.on('zoomstart', (event) => {
      if (event && event.originalEvent) setActivePreset(null);
    });
    map.on('rotatestart', (event) => {
      if (event && event.originalEvent) setActivePreset(null);
    });
    map.on('pitchstart', (event) => {
      if (event && event.originalEvent) setActivePreset(null);
    });
    map.getCanvas().addEventListener('wheel', () => setActivePreset(null), { passive: true });

    map.on('click', (event) => {
      const asset = queryAssetAt(event.point);
      if (asset) {
        openAssetPopup(asset);
        return;
      }
      const building = connector.getBuildingAtPoint(event.point);
      if (building) openBuildingPopup(building);
    });

    map.on('mousemove', (event) => {
      hoverPoint = event.point;
      if (hoverRaf) return;
      hoverRaf = window.requestAnimationFrame(() => {
        hoverRaf = 0;
        if (!map || !hoverPoint) return;
        map.getCanvas().style.cursor = queryAssetAt(hoverPoint) ? 'pointer' : '';
      });
    });

    map.on('mouseout', () => {
      if (map) map.getCanvas().style.cursor = '';
    });

    if (typeof reduceMotion.addEventListener === 'function') {
      reduceMotion.addEventListener('change', syncPulseAnimation);
    }

    connector.attach(map, { onUpdate: handleBuildingsUpdate });

    loadTimeout = window.setTimeout(() => {
      if (!state.mapReady) {
        setStatus('OpenFreeMap tiles are taking longer than expected. Check your network connection.', {
          error: true
        });
      }
    }, 12000);

    return true;
  }

  // Boot
  bindInterface();
  if (initMap()) {
    updateReadout();
  }
})();
