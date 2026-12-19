/*
 * GRIDMIND · Greater Chennai Power Grid Atlas
 * Step 01.5 — isolated 3-skin MapLibre GL JS map controller.
 *
 * Public integration hook: window.GRIDMIND_MAP
 *   .map                         MapLibre Map instance
 *   .data                        Static GeoJSON data contract
 *   .assets                      Flattened asset metadata (including tie switches)
 *   .getAsset(id)                Look up an asset by ID
 *   .selectAsset(id, options?)   Highlight + open the asset card ({ fly = false })
 *   .closePopup()                Close the detail card and clear selection
 *   .on(event, handler)          Subscribe: ready, assetselect, popupclose, layerchange, themechange, camerapreset
 *   .off(event, handler)         Unsubscribe
 *   .setLayerVisibility(key, on) Toggle a named layer group
 *   .showAllLayers()             Turn every layer group on
 *   .setTheme('day' | 'cad' | 'night')  Switch OpenFreeMap basemap skin
 *   .flyToPreset(key)            overview | ennore | ambattur | guindy | omr | egmore
 *   .fitGreaterChennai()         Fit the full metropolitan mask in view
 *   .setSidebarCollapsed(bool)   Collapse / expand the left layer dock
 *   .getState() / .getCamera()   Introspection helpers
 *
 * DOM events are mirrored on window as `gridmind:<event>`.
 */
(function () {
  'use strict';

  const data = window.GRIDMIND_CHENNAI_DATA;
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

  if (!data) {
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
    ennore: { center: [80.3225, 13.2070], zoom: 14.05, pitch: 58, bearing: -28, duration: 1650 },
    ambattur: { center: [80.1510, 13.1000], zoom: 13.85, pitch: 53, bearing: -18, duration: 1600 },
    guindy: { center: [80.1850, 12.9850], zoom: 13.18, pitch: 52, bearing: -18, duration: 1600 },
    omr: { center: [80.2320, 12.9500], zoom: 13.4, pitch: 52, bearing: 12, duration: 1600 },
    egmore: { center: [80.2640, 13.0760], zoom: 13.05, pitch: 50, bearing: -20, duration: 1550 }
  };

  const LAYER_GROUPS = {
    buildings: ['gm-real-buildings-3d'],
    mask: ['gm-isolation-fill', 'gm-isolation-edge', 'gm-isolation-outline'],
    plants: ['gm-footprints-plants', 'gm-plants-icons', 'gm-plants-labels'],
    bulk: ['gm-footprints-bulk', 'gm-bulk-icons', 'gm-bulk-labels'],
    distribution: ['gm-footprints-distribution', 'gm-dist-icons', 'gm-dist-labels'],
    feeders: [
      'gm-line-11-casing',
      'gm-line-11',
      'gm-line-33-casing',
      'gm-line-33',
      'gm-line-110-casing',
      'gm-line-110',
      'gm-line-230-casing',
      'gm-line-230',
      'gm-pulse-halo',
      'gm-pulse-core'
    ],
    ties: ['gm-tie-lines-casing', 'gm-tie-lines', 'gm-tie-labels'],
    der: ['gm-footprints-der', 'gm-der-icons', 'gm-der-labels'],
    landmarks: ['gm-landmarks-icons', 'gm-landmarks-labels']
  };

  const INTERACTIVE_LAYERS = [
    'gm-tie-labels',
    'gm-plants-icons',
    'gm-bulk-icons',
    'gm-dist-icons',
    'gm-der-icons',
    'gm-landmarks-icons',
    'gm-plants-labels',
    'gm-bulk-labels',
    'gm-dist-labels',
    'gm-der-labels',
    'gm-landmarks-labels',
    'gm-footprints-plants',
    'gm-footprints-bulk',
    'gm-footprints-distribution',
    'gm-footprints-der'
  ];

  const VOLTAGE_META = {
    '230': {
      colorKey: 'line230',
      coreWidth: [10.8, 2.2, 12.2, 2.9, 14.2, 3.5],
      casingWidth: [10.8, 5.2, 12.2, 6.4, 14.2, 7.8],
      casingOpacity: 0.93,
      coreOpacity: 1
    },
    '110': {
      colorKey: 'line110',
      coreWidth: [10.8, 1.7, 12.2, 2.25, 14.2, 2.8],
      casingWidth: [10.8, 4.2, 12.2, 5.1, 14.2, 6.3],
      casingOpacity: 0.9,
      coreOpacity: 1
    },
    '33': {
      colorKey: 'line33',
      coreWidth: [10.8, 1.3, 12.2, 1.75, 14.2, 2.2],
      casingWidth: [10.8, 3.4, 12.2, 4.15, 14.2, 5.1],
      casingOpacity: 0.86,
      coreOpacity: 0.98
    },
    '11': {
      colorKey: 'line11',
      coreWidth: [10.8, 0.85, 12.2, 1.15, 14.2, 1.5],
      casingWidth: [10.8, 2.4, 12.2, 3.0, 14.2, 3.8],
      casingOpacity: 0.75,
      coreOpacity: 0.84
    }
  };

  const ASSET_LAYER_META = {
    distribution: {
      prefix: 'gm-dist',
      iconSize: [10.8, 0.62, 12.2, 0.72, 13.6, 0.84, 15.2, 0.94],
      labelMinZoom: 11.15,
      labelSize: [10.8, 8.9, 12.2, 9.5, 13.8, 10.2],
      labelOffset: 1.56,
      bold: false
    },
    der: {
      prefix: 'gm-der',
      iconSize: [10.8, 0.64, 12.2, 0.74, 13.6, 0.86, 15.2, 0.96],
      labelMinZoom: 11.0,
      labelSize: [10.8, 9.3, 12.2, 10.0, 13.8, 10.8],
      labelOffset: 1.68,
      bold: false
    },
    landmarks: {
      prefix: 'gm-landmarks',
      iconSize: [10.8, 0.64, 12.2, 0.74, 13.6, 0.86, 15.2, 0.96],
      labelMinZoom: 11.35,
      labelSize: [10.8, 9.3, 12.2, 10.0, 13.8, 10.8],
      labelOffset: 1.7,
      bold: false
    },
    bulk: {
      prefix: 'gm-bulk',
      iconSize: [10.8, 0.76, 12.2, 0.86, 13.6, 0.98, 15.2, 1.08],
      labelMinZoom: 0,
      labelSize: [10.8, 10.6, 12.2, 11.4, 13.8, 12.3],
      labelOffset: 1.34,
      bold: true
    },
    plants: {
      prefix: 'gm-plants',
      iconSize: [10.8, 0.86, 12.2, 0.96, 13.6, 1.08, 15.2, 1.18],
      labelMinZoom: 0,
      labelSize: [10.8, 11.2, 12.2, 12.0, 13.8, 13.0],
      labelOffset: 1.3,
      bold: true
    }
  };

  const PALETTES = {
    day: {
      maskFill: '#dce8f2',
      maskEdge: '#123e6b',
      maskEdgeOpacity: 0.2,
      maskLine: '#1565c0',
      casing: '#fcfdfe',
      line230: '#1d4ed8',
      line110: '#0b7c86',
      line33: '#c26919',
      line11: '#546b80',
      tie: '#b23a2e',
      buildings: '#d4dde8',
      buildingsOpacity: 0.84,
      footprints: {
        plants: '#263a4a',
        bulk: '#2d5a82',
        distribution: '#a06122',
        der: '#2f6f5b'
      },
      footprintSelected: '#e89b12',
      footprintOpacity: 0.95,
      labelColor: '#13283b',
      labelHalo: '#f7fafd',
      pulseHaloOpacity: 0.26,
      selection: '#c27c0a'
    },
    cad: {
      maskFill: '#e8eef5',
      maskEdge: '#123e6b',
      maskEdgeOpacity: 0.18,
      maskLine: '#1565c0',
      casing: '#ffffff',
      line230: '#1148d8',
      line110: '#007e8a',
      line33: '#bf5a0e',
      line11: '#3f5872',
      tie: '#b3332a',
      buildings: '#d9e2ec',
      buildingsOpacity: 0.86,
      footprints: {
        plants: '#23384d',
        bulk: '#275a8e',
        distribution: '#9c5d1e',
        der: '#2a6f61'
      },
      footprintSelected: '#d88c00',
      footprintOpacity: 0.95,
      labelColor: '#0f2438',
      labelHalo: '#f7fafd',
      pulseHaloOpacity: 0.24,
      selection: '#b87400'
    },
    night: {
      maskFill: '#050608',
      maskEdge: '#38bdf8',
      maskEdgeOpacity: 0.22,
      maskLine: '#38bdf8',
      casing: '#050608',
      line230: '#6ea8ff',
      line110: '#43d3dc',
      line33: '#ff9f4a',
      line11: '#a9bdd0',
      tie: '#ff8274',
      buildings: '#1b1f26',
      buildingsOpacity: 0.92,
      footprints: {
        plants: '#4a5566',
        bulk: '#3f6a94',
        distribution: '#8d6748',
        der: '#3d7b6f'
      },
      footprintSelected: '#ffd166',
      footprintOpacity: 0.94,
      labelColor: '#e9edf2',
      labelHalo: '#07090c',
      pulseHaloOpacity: 0.34,
      selection: '#ffd166'
    }
  };

  const TONE_BY_CATEGORY = {
    power_plant: 'var(--gold)',
    bulk_substation: 'var(--cobalt)',
    distribution_xfm: 'var(--amber)',
    der: 'var(--green)',
    landmark: 'var(--ink-soft)',
    tie_switch: 'var(--danger)'
  };

  const EMPTY_FC = { type: 'FeatureCollection', features: [] };
  const STATIC_PULSE_TIME = 4.2;

  // ───────────────────────────────────────────────────────────────────────────
  // Flattened asset index
  // ───────────────────────────────────────────────────────────────────────────
  const featureSource = [...data.assets.features, ...data.tieAssets.features];
  const ASSET_LIST = featureSource.map((feature) => {
    const properties = feature.properties || {};
    const coordinates = [feature.geometry.coordinates[0], feature.geometry.coordinates[1]];
    return {
      ...properties,
      id: properties.id || properties.assetId,
      coordinates,
      lng: coordinates[0],
      lat: coordinates[1]
    };
  });
  const assetById = new Map(ASSET_LIST.map((asset) => [asset.id, asset]));

  const footprintIdsByAsset = new Map();
  data.footprints.features.forEach((feature) => {
    const assetId = feature.properties.assetId;
    if (!footprintIdsByAsset.has(assetId)) footprintIdsByAsset.set(assetId, []);
    footprintIdsByAsset.get(assetId).push(feature.id);
  });

  // ───────────────────────────────────────────────────────────────────────────
  // State & DOM references
  // ───────────────────────────────────────────────────────────────────────────
  const state = {
    theme: THEME_MODES.includes(document.body.dataset.theme) ? document.body.dataset.theme : 'day',
    layers: {
      buildings: true,
      mask: true,
      plants: true,
      bulk: true,
      distribution: true,
      feeders: true,
      ties: true,
      der: true,
      landmarks: true
    },
    sidebarCollapsed: false,
    activePreset: null,
    selectedAssetId: null,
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

  let map = null;
  let activePopup = null;
  let previousSelectedFootprintIds = [];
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
      // CustomEvent can fail in very old browsers; the local API still works.
    }
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Pulse routes · animated power-flow dots along active 230 / 110 / 33 kV lines
  // ───────────────────────────────────────────────────────────────────────────
  const flowRoutes = data.lines.features
    .filter((feature) => ['230', '110', '33'].includes(String(feature.properties.voltage)))
    .map((feature) => {
      const points = feature.geometry.coordinates;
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
        duration: Math.max(7, Math.min(28, totalMeters / 1000 / 0.8))
      };
    });

  const pulseItems = [];
  flowRoutes.forEach((route, routeIndex) => {
    const count = route.voltage === '230' ? 2 : 1;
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
    const source = map && map.getSource('gm-pulses');
    if (source) source.setData(buildPulseCollection(timeSeconds));
  }

  function pulseTick(now) {
    pulseRaf = 0;
    if (!map || !state.mapReady || !state.layers.feeders || !map.getSource('gm-pulses')) return;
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
    if (!map || !map.getSource('gm-pulses')) return;
    if (reduceMotion.matches) {
      setPulseData(STATIC_PULSE_TIME);
      return;
    }
    if (state.mapReady && state.layers.feeders) {
      lastPulsePaint = -Infinity;
      setPulseData(performance.now() / 1000);
      pulseRaf = window.requestAnimationFrame(pulseTick);
    } else {
      setPulseData(STATIC_PULSE_TIME);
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
    { name: 'gm-airport', shape: 'circle', fill: '#f9fbfa', stroke: '#4a6070', glyph: 'airport' }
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

  // ───────────────────────────────────────────────────────────────────────────
  // Layer builders
  // ───────────────────────────────────────────────────────────────────────────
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

  function buildRealBuildingsLayer(palette) {
    return {
      id: 'gm-real-buildings-3d',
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

  function buildFootprintLayer(group, palette) {
    return {
      id: `gm-footprints-${group}`,
      type: 'fill-extrusion',
      source: 'gm-footprints',
      filter: ['==', ['get', 'group'], group],
      paint: {
        'fill-extrusion-color': [
          'case',
          ['boolean', ['feature-state', 'selected'], false],
          palette.footprintSelected,
          palette.footprints[group]
        ],
        'fill-extrusion-height': ['get', 'height'],
        'fill-extrusion-base': ['get', 'base'],
        'fill-extrusion-opacity': palette.footprintOpacity,
        'fill-extrusion-vertical-gradient': true
      }
    };
  }

  function buildLineCasingLayer(voltage, palette) {
    const meta = VOLTAGE_META[voltage];
    return {
      id: `gm-line-${voltage}-casing`,
      type: 'line',
      source: 'gm-lines',
      filter: ['==', ['get', 'voltage'], voltage],
      layout: {
        'line-cap': 'round',
        'line-join': 'round'
      },
      paint: {
        'line-color': palette.casing,
        'line-width': widthExpression(meta.casingWidth),
        'line-opacity': meta.casingOpacity
      }
    };
  }

  function buildLineLayer(voltage, palette) {
    const meta = VOLTAGE_META[voltage];
    return {
      id: `gm-line-${voltage}`,
      type: 'line',
      source: 'gm-lines',
      filter: ['==', ['get', 'voltage'], voltage],
      layout: {
        'line-cap': 'round',
        'line-join': 'round'
      },
      paint: {
        'line-color': palette[meta.colorKey],
        'line-width': widthExpression(meta.coreWidth),
        'line-opacity': meta.coreOpacity
      }
    };
  }

  function buildTieCasingLayer(palette) {
    return {
      id: 'gm-tie-lines-casing',
      type: 'line',
      source: 'gm-ties',
      filter: ['==', ['get', 'kind'], 'tie'],
      layout: {
        'line-cap': 'butt',
        'line-join': 'round'
      },
      paint: {
        'line-color': palette.casing,
        'line-width': widthExpression([10.8, 3.2, 12.2, 4.0, 14.2, 4.8]),
        'line-opacity': 0.78
      }
    };
  }

  function buildTieLinesLayer(palette) {
    return {
      id: 'gm-tie-lines',
      type: 'line',
      source: 'gm-ties',
      filter: ['==', ['get', 'kind'], 'tie'],
      layout: {
        'line-cap': 'butt',
        'line-join': 'round'
      },
      paint: {
        'line-color': palette.tie,
        'line-width': widthExpression([10.8, 1.5, 12.2, 1.8, 14.2, 2.1]),
        'line-dasharray': [2.4, 1.7],
        'line-opacity': 0.98
      }
    };
  }

  function buildTieLabelsLayer() {
    return {
      id: 'gm-tie-labels',
      type: 'symbol',
      source: 'gm-ties',
      filter: ['==', ['geometry-type'], 'Point'],
      layout: {
        'icon-image': 'gm-tie-badge',
        'icon-text-fit': 'both',
        'icon-text-fit-padding': [3, 6, 3, 6],
        'icon-allow-overlap': true,
        'icon-ignore-placement': true,
        'text-field': ['get', 'code'],
        'text-font': ['Noto Sans Bold'],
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

  function buildPulseHaloLayer(palette) {
    return {
      id: 'gm-pulse-halo',
      type: 'circle',
      source: 'gm-pulses',
      paint: {
        'circle-color': [
          'match',
          ['get', 'voltage'],
          '230',
          palette.line230,
          '110',
          palette.line110,
          '33',
          palette.line33,
          '#8a9ba6'
        ],
        'circle-radius': widthExpression([10.8, 4.8, 12.4, 6.4, 14.2, 8.2]),
        'circle-blur': 0.55,
        'circle-opacity': palette.pulseHaloOpacity,
        'circle-pitch-alignment': 'viewport'
      }
    };
  }

  function buildPulseCoreLayer(palette) {
    return {
      id: 'gm-pulse-core',
      type: 'circle',
      source: 'gm-pulses',
      paint: {
        'circle-color': [
          'match',
          ['get', 'voltage'],
          '230',
          palette.line230,
          '110',
          palette.line110,
          '33',
          palette.line33,
          '#8a9ba6'
        ],
        'circle-radius': widthExpression([10.8, 1.9, 12.4, 2.5, 14.2, 3.2]),
        'circle-stroke-color': palette.casing,
        'circle-stroke-width': widthExpression([10.8, 0.7, 12.4, 0.9, 14.2, 1.1]),
        'circle-opacity': 0.98,
        'circle-pitch-alignment': 'viewport'
      }
    };
  }

  function buildAssetIconLayer(group, palette) {
    const meta = ASSET_LAYER_META[group];
    return {
      id: `${meta.prefix}-icons`,
      type: 'symbol',
      source: 'gm-assets',
      filter: ['==', ['get', 'group'], group],
      layout: {
        'icon-image': ['get', 'icon'],
        'icon-size': widthExpression(meta.iconSize),
        'icon-allow-overlap': true,
        'icon-ignore-placement': true,
        'icon-pitch-alignment': 'viewport',
        'icon-rotation-alignment': 'viewport',
        'symbol-sort-key': ['get', 'rank']
      },
      paint: {
        'icon-opacity': 0.98
      }
    };
  }

  function buildAssetLabelLayer(group) {
    const meta = ASSET_LAYER_META[group];
    const palette = currentPalette();
    return {
      id: `${meta.prefix}-labels`,
      type: 'symbol',
      source: 'gm-assets',
      filter: ['==', ['get', 'group'], group],
      minzoom: meta.labelMinZoom,
      layout: {
        'text-field': ['get', 'label'],
        'text-font': [meta.bold ? 'Noto Sans Bold' : 'Noto Sans Regular'],
        'text-size': ['interpolate', ['linear'], ['zoom'], ...meta.labelSize],
        'text-offset': [0, meta.labelOffset],
        'text-anchor': 'top',
        'text-max-width': 10,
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

  function buildMaskFillLayer(palette) {
    return {
      id: 'gm-isolation-fill',
      type: 'fill',
      source: 'gm-isolation',
      filter: ['==', ['geometry-type'], 'Polygon'],
      paint: {
        'fill-color': palette.maskFill,
        'fill-opacity': 1.0,
        'fill-antialias': true
      }
    };
  }

  function buildMaskEdgeLayer(palette) {
    return {
      id: 'gm-isolation-edge',
      type: 'line',
      source: 'gm-isolation',
      filter: ['==', ['geometry-type'], 'LineString'],
      layout: {
        'line-cap': 'round',
        'line-join': 'round'
      },
      paint: {
        'line-color': palette.maskEdge,
        'line-width': widthExpression([10.8, 7, 14.2, 12]),
        'line-blur': 3,
        'line-opacity': palette.maskEdgeOpacity
      }
    };
  }

  function buildMaskOutlineLayer(palette) {
    return {
      id: 'gm-isolation-outline',
      type: 'line',
      source: 'gm-isolation',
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

  function buildSelectionGlowLayer(palette) {
    return {
      id: 'gm-selection-glow',
      type: 'circle',
      source: 'gm-selection',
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
      id: 'gm-selection-ring',
      type: 'circle',
      source: 'gm-selection',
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
  // Style load: attach real 3D buildings + all custom sources & layers
  // ───────────────────────────────────────────────────────────────────────────
  function ensureSource(id, spec) {
    if (!map.getSource(id)) map.addSource(id, spec);
  }

  function attachCustomLayers() {
    if (!map) return;
    const style = map.getStyle();
    if (!style || !style.layers) return;
    if (map.getSource('gm-lines') && map.getLayer('gm-isolation-fill')) {
      state.styleReady = true;
      applyLayerVisibility();
      restoreSelectionVisuals();
      syncPulseAnimation();
      return;
    }

    ensureMarkerImages();

    const styleLayers = style.layers || [];
    const firstSymbol = styleLayers.find((layer) => layer.type === 'symbol');
    const underId = firstSymbol ? firstSymbol.id : undefined;

    // Our managed extrusion layer supersedes the stock 3D layer.
    if (map.getLayer('building-3d')) {
      map.setLayoutProperty('building-3d', 'visibility', 'none');
    }

    applyBaseSkinTuning();

    const palette = currentPalette();

    ensureSource('gm-isolation', { type: 'geojson', data: data.isolation, tolerance: 0.5 });
    ensureSource('gm-footprints', { type: 'geojson', data: data.footprints });
    ensureSource('gm-lines', { type: 'geojson', data: data.lines });
    ensureSource('gm-ties', { type: 'geojson', data: data.ties });
    ensureSource('gm-assets', { type: 'geojson', data: data.assets });
    ensureSource('gm-pulses', {
      type: 'geojson',
      data: buildPulseCollection(STATIC_PULSE_TIME)
    });
    ensureSource('gm-selection', { type: 'geojson', data: EMPTY_FC });

    function addUnder(layer) {
      if (underId) {
        map.addLayer(layer, underId);
      } else {
        map.addLayer(layer);
      }
    }

    function addTop(layer) {
      map.addLayer(layer);
    }

    // 1. Real OpenFreeMap buildings sit above base polygons but under base labels
    //    and under the isolation fill, so nothing leaks outside Chennai.
    addUnder(buildRealBuildingsLayer(palette));

    // 2. 100% opaque isolation mask: ABOVE every base-map layer (roads, water,
    //    labels, symbols) and BELOW all GRIDMIND power-grid layers.
    addTop(buildMaskFillLayer(palette));

    // 3. GRIDMIND custom Chennai power-grid layers — always above the mask.
    ['distribution', 'der', 'bulk', 'plants'].forEach((group) => {
      addTop(buildFootprintLayer(group, palette));
    });
    ['11', '33', '110', '230'].forEach((voltage) => {
      addTop(buildLineCasingLayer(voltage, palette));
      addTop(buildLineLayer(voltage, palette));
    });
    addTop(buildTieCasingLayer(palette));
    addTop(buildTieLinesLayer(palette));
    addTop(buildPulseHaloLayer(palette));
    addTop(buildPulseCoreLayer(palette));
    ['distribution', 'der', 'landmarks', 'bulk', 'plants'].forEach((group) => {
      addTop(buildAssetIconLayer(group, palette));
      addTop(buildAssetLabelLayer(group));
    });
    addTop(buildSelectionGlowLayer(palette));
    addTop(buildSelectionRingLayer(palette));
    addTop(buildTieLabelsLayer());

    // 4. Soft drop-edge + crisp perimeter line frame the isolated city on top.
    addTop(buildMaskEdgeLayer(palette));
    addTop(buildMaskOutlineLayer(palette));

    state.styleReady = true;
    applyLayerVisibility();
    restoreSelectionVisuals();
    syncPulseAnimation();
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Layer visibility & selection
  // ───────────────────────────────────────────────────────────────────────────
  function applyLayerVisibility() {
    if (!map) return;
    Object.entries(LAYER_GROUPS).forEach(([group, layerIds]) => {
      const visibility = state.layers[group] ? 'visible' : 'none';
      layerIds.forEach((layerId) => {
        if (map.getLayer(layerId)) map.setLayoutProperty(layerId, 'visibility', visibility);
      });
    });
    if (map.getLayer('building-3d')) {
      map.setLayoutProperty('building-3d', 'visibility', 'none');
    }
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
    if (key === 'feeders') syncPulseAnimation();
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
      if (map) map.getCanvas().style.cursor = '';
      emit('layerchange', {
        layer: 'all',
        visible: Boolean(visible),
        layers: { ...state.layers }
      });
    }
    return changed;
  }

  function setFootprintSelection(assetId) {
    if (!map || !map.getSource('gm-footprints')) {
      previousSelectedFootprintIds = [];
      return;
    }
    previousSelectedFootprintIds.forEach((id) => {
      try {
        map.setFeatureState({ source: 'gm-footprints', id }, { selected: false });
      } catch (error) {
        // Feature state is best-effort cosmetic highlighting.
      }
    });
    previousSelectedFootprintIds = assetId ? [...(footprintIdsByAsset.get(assetId) || [])] : [];
    previousSelectedFootprintIds.forEach((id) => {
      try {
        map.setFeatureState({ source: 'gm-footprints', id }, { selected: true });
      } catch (error) {
        // Feature state is best-effort cosmetic highlighting.
      }
    });
  }

  function applySelectionVisuals(assetId) {
    state.selectedAssetId = assetId || null;
    const asset = assetId ? assetById.get(assetId) : null;
    setFootprintSelection(asset ? asset.id : null);
    const selectionSource = map && map.getSource('gm-selection');
    if (selectionSource) {
      if (asset && asset.group !== 'ties') {
        selectionSource.setData({
          type: 'Feature',
          properties: { assetId: asset.id },
          geometry: { type: 'Point', coordinates: asset.coordinates }
        });
      } else {
        selectionSource.setData(EMPTY_FC);
      }
    }
  }

  function restoreSelectionVisuals() {
    if (state.selectedAssetId && assetById.has(state.selectedAssetId)) {
      applySelectionVisuals(state.selectedAssetId);
    } else {
      applySelectionVisuals(null);
    }
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Asset card & popup
  // ───────────────────────────────────────────────────────────────────────────
  function createAssetCard(asset) {
    const card = document.createElement('article');
    card.className = 'asset-card';
    card.style.setProperty('--tone', TONE_BY_CATEGORY[asset.category] || 'var(--accent)');

    const head = document.createElement('header');
    head.className = 'asset-card__head';

    const kicker = document.createElement('p');
    kicker.className = 'asset-card__kicker';
    kicker.textContent = asset.kindLabel;

    const title = document.createElement('h2');
    title.className = 'asset-card__title';
    title.textContent = asset.name;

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
      if (value instanceof Node) {
        detail.appendChild(value);
      } else {
        detail.textContent = value;
      }
      row.append(term, detail);
      rows.appendChild(row);
    }

    addRow('Asset ID', asset.id, { mono: true });
    addRow('Type', asset.kindLabel);
    addRow('Voltage Class', asset.voltage);
    addRow('Rated Capacity', asset.capacity);

    const sensor = document.createElement('span');
    const metered = String(asset.sensorStatus || '').startsWith('Metered');
    sensor.className = `sensor-pill ${metered ? 'is-metered' : 'is-unmetered'}`;
    const dot = document.createElement('span');
    dot.className = 'sensor-pill__dot';
    dot.setAttribute('aria-hidden', 'true');
    sensor.append(dot, document.createTextNode(asset.sensorStatus));
    addRow('Sensor Status', sensor);

    addRow(
      'Coordinates',
      `${asset.lat.toFixed(4)}° N, ${asset.lng.toFixed(4)}° E`,
      { mono: true }
    );

    const foot = document.createElement('footer');
    foot.className = 'asset-card__foot';
    const status = document.createElement('span');
    status.textContent = asset.status || 'Mapped asset';
    const datum = document.createElement('span');
    datum.textContent = 'WGS 84';
    foot.append(status, datum);

    card.append(head, rows, foot);
    return card;
  }

  function closePopup() {
    if (activePopup) {
      const popup = activePopup;
      activePopup = null;
      popup.remove();
      applySelectionVisuals(null);
      return;
    }
    if (state.selectedAssetId) applySelectionVisuals(null);
  }

  function openAssetPopup(asset) {
    if (!asset || !map) return;
    if (activePopup) {
      const previous = activePopup;
      activePopup = null;
      previous.remove();
    }
    applySelectionVisuals(null);
    closePopup();
    applySelectionVisuals(asset.id);

    const popup = new maplibregl.Popup({
      offset: 23,
      closeButton: true,
      className: 'gm-popup',
      maxWidth: '332px',
      focusAfterOpen: false
    });

    popup.setLngLat(asset.coordinates).setDOMContent(createAssetCard(asset)).addTo(map);
    activePopup = popup;

    popup.on('close', () => {
      if (activePopup === popup) {
        activePopup = null;
        applySelectionVisuals(null);
        emit('popupclose', { assetId: asset.id, asset });
      }
    });

    emit('assetselect', { assetId: asset.id, asset });
  }

  function queryAssetAt(point) {
    if (!map) return null;
    const layers = INTERACTIVE_LAYERS.filter((layerId) => map.getLayer(layerId));
    if (!layers.length) return null;
    let hits = [];
    try {
      hits = map.queryRenderedFeatures(point, { layers });
    } catch (error) {
      return null;
    }
    for (let i = 0; i < hits.length; i += 1) {
      const properties = hits[i].properties || {};
      const id = properties.assetId || properties.id;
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

    if (reduceMotion.matches) {
      map.jumpTo(camera);
    } else {
      map.easeTo({ ...camera, duration: 1350 });
    }
    return true;
  }

  function goToPreset(key) {
    const preset = PRESETS[key];
    if (!preset || !map) return false;
    if (key === 'overview') {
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
    if (reduceMotion.matches) {
      map.jumpTo(camera);
    } else {
      map.flyTo({ ...camera, duration: preset.duration });
    }
    emit('camerapreset', { preset: key });
    return true;
  }

  function selectAsset(assetId, options) {
    const asset = assetById.get(assetId);
    if (!asset || !map || !state.mapReady) return false;
    const opts = options || {};
    if (opts.fly) {
      const detailZoom = ['distribution_xfm', 'landmark'].includes(asset.category) ? 14.25 : 14.0;
      const camera = {
        center: asset.coordinates,
        zoom: Math.min(15.1, Math.max(map.getZoom(), detailZoom)),
        pitch: Math.max(map.getPitch(), 42),
        bearing: map.getBearing(),
        essential: true
      };
      if (reduceMotion.matches) {
        map.jumpTo(camera);
      } else {
        map.easeTo({ ...camera, duration: 850 });
      }
    }
    if (opts.openPopup !== false) openAssetPopup(asset);
    return true;
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Camera readout & controls
  // ───────────────────────────────────────────────────────────────────────────
  function updateReadout() {
    if (!map) return;
    const center = map.getCenter();
    readoutLat.textContent = `${Math.abs(center.lat).toFixed(4)}° N`;
    readoutLng.textContent = `${Math.abs(center.lng).toFixed(4)}° E`;
    readoutZoom.textContent = map.getZoom().toFixed(2);
    const pitch = Math.round(map.getPitch()) || 0;
    const bearing = Math.round(map.getBearing()) || 0;
    readoutView.textContent = `${pitch > 8 ? '3D' : '2D'} · ${pitch}° · ${bearing >= 0 ? '+' : ''}${bearing}°`;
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
        if (sidebarEl && sidebarEl.contains(document.activeElement)) {
          sidebarToggle.focus({ preventScroll: true });
        }
      } else if (document.activeElement === sidebarReopen) {
        if (sidebarToggle) sidebarToggle.focus({ preventScroll: true });
      }
    }
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Public API
  // ───────────────────────────────────────────────────────────────────────────
  const api = {
    version: '6.2-step01.5',
    map: null,
    data,
    assets: ASSET_LIST,
    getAsset: (id) => assetById.get(id) || null,
    selectAsset,
    closePopup,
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
    getState: () => ({
      theme: state.theme,
      layers: { ...state.layers },
      sidebarCollapsed: state.sidebarCollapsed,
      activePreset: state.activePreset,
      selectedAssetId: state.selectedAssetId,
      mapReady: state.mapReady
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
      sidebarToggle.addEventListener('click', () => {
        setSidebarCollapsed(!state.sidebarCollapsed);
      });
    }

    if (sidebarReopen) {
      sidebarReopen.addEventListener('click', () => {
        setSidebarCollapsed(false);
      });
    }

    if (layersBtn) {
      layersBtn.addEventListener('click', () => {
        setSidebarCollapsed(!state.sidebarCollapsed);
      });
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
      setStatus('WebGL could not start, so the 3D map is unavailable in this browser.', { error: true });
      console.error('[GRIDMIND] Map initialisation failed', error);
      return false;
    }

    api.map = map;

    // OpenFreeMap's dark style references a sprite image not shipped in its sprite sheet.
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
      emit('ready', api);
    });

    map.on('error', (event) => {
      if (!state.mapReady) {
        const message = event && event.error && event.error.message ? event.error.message : 'unknown map error';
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
      if (asset) openAssetPopup(asset);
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
    // Keep the status message quiet on slow screens while tiles settle.
    updateReadout();
  }
})();
