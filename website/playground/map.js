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
 *   .closePopup()                Clear selection ring and trace visuals
 *   .getSelectedAsset()          Selected asset/building + 7-stage journey trace, or null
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
  const MOBILE_BREAKPOINT = 768;

  const STYLE_URLS = {
    day: 'https://tiles.openfreemap.org/styles/bright',
    cad: 'https://tiles.openfreemap.org/styles/positron',
    night: 'https://tiles.openfreemap.org/styles/dark'
  };

  const THEME_META_COLORS = {
    day: '#e9eff5',
    cad: '#C7DDF0',
    night: '#0E0E10'
  };

  const CAMERA = {
    center: [80.2129145, 13.0435675],
    zoom: 10.9,
    pitch: 45,
    bearing: 0,
    minZoom: 9.5,
    maxZoom: 18.0,
    maxBounds: [
      [79.4, 12.2],
      [81.0, 13.9]
    ]
  };

  function computeOverviewBounds() {
    const ring = data && Array.isArray(data.maskBoundary) ? data.maskBoundary : [];
    let minLng = Infinity;
    let minLat = Infinity;
    let maxLng = -Infinity;
    let maxLat = -Infinity;
    ring.forEach((point) => {
      if (!Array.isArray(point) || point.length < 2) return;
      const lng = Number(point[0]);
      const lat = Number(point[1]);
      if (!Number.isFinite(lng) || !Number.isFinite(lat)) return;
      if (lng < minLng) minLng = lng;
      if (lng > maxLng) maxLng = lng;
      if (lat < minLat) minLat = lat;
      if (lat > maxLat) maxLat = lat;
    });
    if (!Number.isFinite(minLng) || !Number.isFinite(minLat)) {
      return [[80.092931, 12.851977], [80.332898, 13.235158]];
    }
    return [[minLng, minLat], [maxLng, maxLat]];
  }

  const OVERVIEW_BOUNDS = computeOverviewBounds();
  const CHENNAI_VIEW_BOUNDS = OVERVIEW_BOUNDS;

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

  const FLOW_STAGE_CAMERAS = {
    plants: { center: [80.315, 13.203], zoom: 14.2, pitch: 56, bearing: -26 },
    eht400: { center: [80.263, 13.096], zoom: 14.5, pitch: 54, bearing: -16 },
    trunk230: { center: [80.1983, 13.0683], zoom: 14.4, pitch: 52, bearing: -18 },
    ring110: { center: [80.2078, 13.0891], zoom: 14.5, pitch: 54, bearing: -18 },
    feeders33: { center: [80.156, 13.093], zoom: 14.6, pitch: 54, bearing: -16 },
    mesh11: { center: [80.2078, 13.0891], zoom: 15.2, pitch: 54, bearing: -18 },
    streetdts: { center: [80.2078, 13.0891], zoom: 16.4, pitch: 56, bearing: -18 },
    homes415: { center: [80.1779, 13.0407], zoom: 16.47, pitch: 56, bearing: -18 }
  };

  const PALETTES = {
    day: {
      maskFill: '#8AD2F4',
      casing: '#ffffff',
      line400: '#dc2626',
      line230: '#1565c0',
      line110: '#0d9488',
      line33: '#c26919',
      line11: '#546b80',
      tie: '#b23a2e',
      street415: '#86efac',
      street415Opacity: 0.55,
      street415Width: ['interpolate', ['linear'], ['zoom'], 13.8, 1.5, 18.0, 2.2],
      flow415: '#047857',
      flow415Opacity: 0.96,
      flow415Width: ['interpolate', ['linear'], ['zoom'], 13.8, 2.0, 18.0, 2.6],
      dropMetered: '#a7f3d0',
      dropUnmetered: '#bae6fd',
      dropOpacity: 0.65,
      dropWidth: ['interpolate', ['linear'], ['zoom'], 15.0, 1.4, 18.0, 1.8],
      dropFlowMetered: '#059669',
      dropFlowUnmetered: '#0284c7',
      dropFlowOpacity: 0.98,
      dropFlowWidth: ['interpolate', ['linear'], ['zoom'], 15.0, 2.0, 18.0, 2.6],
      sparkCoreMetered: '#f97316',
      sparkCoreUnmetered: '#0369a1',
      sparkStrokeMetered: '#ffffff',
      sparkStrokeUnmetered: '#ffffff',
      sparkRadius: ['interpolate', ['linear'], ['zoom'], 16.2, 2.6, 17.2, 3.0, 18.0, 3.4],
      sparkStrokeWidth: 1.2,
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
      maskFill: '#C7DDF0',
      casing: '#ffffff',
      line400: '#dc2626',
      line230: '#1565c0',
      line110: '#0d9488',
      line33: '#bf5a0e',
      line11: '#3f5872',
      tie: '#b3332a',
      street415: '#94a3b8',
      street415Opacity: 0.55,
      street415Width: ['interpolate', ['linear'], ['zoom'], 13.8, 1.5, 18.0, 2.2],
      flow415: '#0f766e',
      flow415Opacity: 0.96,
      flow415Width: ['interpolate', ['linear'], ['zoom'], 13.8, 2.0, 18.0, 2.6],
      dropMetered: '#a7f3d0',
      dropUnmetered: '#bae6fd',
      dropOpacity: 0.65,
      dropWidth: ['interpolate', ['linear'], ['zoom'], 15.0, 1.4, 18.0, 1.8],
      dropFlowMetered: '#059669',
      dropFlowUnmetered: '#0284c7',
      dropFlowOpacity: 0.98,
      dropFlowWidth: ['interpolate', ['linear'], ['zoom'], 15.0, 2.0, 18.0, 2.6],
      sparkCoreMetered: '#f97316',
      sparkCoreUnmetered: '#0369a1',
      sparkStrokeMetered: '#ffffff',
      sparkStrokeUnmetered: '#ffffff',
      sparkRadius: ['interpolate', ['linear'], ['zoom'], 16.2, 2.6, 17.2, 3.0, 18.0, 3.4],
      sparkStrokeWidth: 1.2,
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
      maskFill: '#0E0E10',
      casing: '#0E0E10',
      line400: '#f97316',
      line230: '#3b82f6',
      line110: '#14b8a6',
      line33: '#ff9f4a',
      line11: '#a9bdd0',
      tie: '#ff8274',
      street415: '#14532d',
      street415Opacity: ['interpolate', ['linear'], ['zoom'], 13.8, 0, 15.0, 0.55, 16.5, 0.70],
      street415Width: ['interpolate', ['linear'], ['zoom'], 13.8, 0.8, 16.5, 1.8],
      flow415: '#d9f99d',
      flow415Opacity: 0.95,
      flow415Width: ['interpolate', ['linear'], ['zoom'], 13.8, 0.9, 15.0, 1.6, 16.5, 2.1, 18.0, 2.4],
      dropMetered: '#065f46',
      dropUnmetered: '#0c4a6e',
      dropOpacity: 0.42,
      dropWidth: ['interpolate', ['linear'], ['zoom'], 15.0, 0.9, 16.2, 1.3, 17.5, 1.6],
      dropFlowMetered: '#a7f3d0',
      dropFlowUnmetered: '#7dd3fc',
      dropFlowOpacity: 0.98,
      dropFlowWidth: ['interpolate', ['linear'], ['zoom'], 15.0, 1.8, 16.2, 2.1, 17.5, 2.5, 18.0, 2.5],
      sparkCoreMetered: '#fef08a',
      sparkCoreUnmetered: '#38bdf8',
      sparkStrokeMetered: '#10b981',
      sparkStrokeUnmetered: '#0284c7',
      sparkRadius: ['interpolate', ['linear'], ['zoom'], 16.2, 2.2, 17.2, 2.6, 18.0, 3.0],
      sparkStrokeWidth: 1.1,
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

  const PALETTE_EXTRAS = {
    day: {
      flowEht: '#f59e0b',
      flowSub: '#10b981',
      flow11: '#2563eb',
      flow415: '#047857',
      traceComet: '#f59e0b',
      meterMetered: '#10b981',
      meterUnmetered: '#0ea5e9',
      dropMetered: '#a7f3d0',
      dropUnmetered: '#bae6fd',
      dtMetered: '#10b981',
      dtUnmetered: '#0ea5e9',
      streetDt: '#d97706',
      structPad: '#d4d4d4',
      structBuilding: '#a3a3a3',
      structTransformer: '#d97706',
      structGantry: '#1c1c1c',
      structStack: '#b91c1c',
      structBoiler: '#6b6b6b',
      structContainer: '#0f766e',
      structSolar: '#1d4ed8',
      damageBlackout: '#262626',
      damageMeterBlackout: '#0E0E10',
      damageFault: '#ef4444',
      damageBrownout: '#f59e0b',
      damageStructure: '#1c1c1c'
    },
    cad: {
      flowEht: '#f59e0b',
      flowSub: '#0d9488',
      flow11: '#0284c7',
      flow415: '#0f766e',
      traceComet: '#f59e0b',
      meterMetered: '#10b981',
      meterUnmetered: '#0284c7',
      dropMetered: '#a7f3d0',
      dropUnmetered: '#bae6fd',
      dtMetered: '#10b981',
      dtUnmetered: '#0284c7',
      streetDt: '#d97706',
      structPad: '#d4d4d4',
      structBuilding: '#8a8a8a',
      structTransformer: '#d97706',
      structGantry: '#3a3a3a',
      structStack: '#b3332a',
      structBoiler: '#666666',
      structContainer: '#0e7490',
      structSolar: '#1565c0',
      damageBlackout: '#262626',
      damageMeterBlackout: '#0E0E10',
      damageFault: '#ef4444',
      damageBrownout: '#f59e0b',
      damageStructure: '#1c1c1c'
    },
    night: {
      flowEht: '#fbbf24',
      flowSub: '#2dd4bf',
      flow11: '#93c5fd',
      flow415: '#d9f99d',
      traceComet: '#fde047',
      meterMetered: '#22c55e',
      meterUnmetered: '#38bdf8',
      dropMetered: '#065f46',
      dropUnmetered: '#0c4a6e',
      dtMetered: '#22c55e',
      dtUnmetered: '#38bdf8',
      streetDt: '#f59e0b',
      structPad: '#0E0E10',
      structBuilding: '#0E0E10',
      structTransformer: '#f59e0b',
      structGantry: '#1a1a1a',
      structStack: '#ef4444',
      structBoiler: '#0E0E10',
      structContainer: '#10b981',
      structSolar: '#3b82f6',
      damageBlackout: '#0E0E10',
      damageMeterBlackout: '#0E0E10',
      damageFault: '#ef4444',
      damageBrownout: '#f59e0b',
      damageStructure: '#0E0E10'
    }
  };
  Object.keys(PALETTE_EXTRAS).forEach((mode) => {
    if (PALETTES[mode]) Object.assign(PALETTES[mode], PALETTE_EXTRAS[mode]);
  });

  const TONE_BY_CATEGORY = {
    power_plant: 'var(--gold)',
    bulk_substation: 'var(--cobalt)',
    distribution_xfm: 'var(--amber)',
    ward_dt: 'var(--amber)',
    street_dt: 'var(--amber)',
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
      features: pulseItems
        .map((item) => {
          const damage = chaos.edgeStates.get(String(item.route.id)) || null;
          if (damage === 'blackout') return null;
          const cycle = ((timeSeconds / item.route.duration + item.phase) % 1 + 1) % 1;
          const position = pointAtDistance(item.route, cycle * item.route.totalMeters);
          const properties = {
            voltage: item.route.voltage,
            route: item.route.id
          };
          if (damage) properties.damage_state = damage;
          return {
            type: 'Feature',
            properties,
            geometry: {
              type: 'Point',
              coordinates: [Math.round(position[0] * 1e6) / 1e6, Math.round(position[1] * 1e6) / 1e6]
            }
          };
        })
        .filter(Boolean)
    };
  }

  const DASH_STEP_COUNT = 12;
  function makeDashPhases(dash, gap) {
    const period = dash + gap;
    const phases = [];
    for (let i = 0; i < DASH_STEP_COUNT; i += 1) {
      const shift = (i / DASH_STEP_COUNT) * period;
      const stub = 0.05;
      if (shift <= gap) {
        phases.push([
          stub,
          Math.max(stub, shift),
          dash,
          Math.max(stub, gap - shift),
          dash,
          gap
        ]);
      } else {
        const intoDash = shift - gap;
        phases.push([
          Math.max(stub, dash - intoDash),
          gap,
          dash,
          gap,
          dash,
          gap
        ]);
      }
    }
    return phases;
  }

  const DASH_PHASES = {
    eht: makeDashPhases(1.35, 1.85),
    sub: makeDashPhases(0.85, 1.45),
    k11: makeDashPhases(0.65, 1.15),
    street415: makeDashPhases(0.9, 2.2),
    drops: makeDashPhases(0.35, 0.85)
  };

  const flowAnim = {
    raf: 0,
    step: 0,
    lastDash: -Infinity,
    lastComet: -Infinity,
    lastHalo: -Infinity,
    lastSpark: -Infinity,
    interacting: false,
    sparkSample: [],
    sparkSampleDirty: true,
    sparksPopulated: false
  };

  const chaos = {
    active: false,
    lastPayload: null,
    nodeStates: new Map(),
    edgeStates: new Map(),
    homeStates: new Map(),
    beacons: [],
    shockwaves: [],
    mitigations: [],
    shockSig: '',
    animRaf: 0,
    beaconT: 0,
    restamping: false
  };

  const SPARK_MAX_COUNT = 600;
  const SPARK_GRID_COLS = 16;
  const SPARK_GRID_ROWS = 10;
  const SPARK_CYCLE_SECONDS = 5.5;
  const SPARK_START_VISIBLE_PROGRESS = 0.16;

  function hashFlowKey(value) {
    const str = String(value || '');
    let h = 2166136261 >>> 0;
    for (let i = 0; i < str.length; i += 1) {
      h ^= str.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return h >>> 0;
  }

  function setPulseData(timeSeconds) {
    const source = map && map.getSource('grid-flow');
    if (source) source.setData(buildPulseCollection(timeSeconds));
  }

  function flowLayersVisible() {
    return state.layers.eht || state.layers.ring110 || state.layers.feeders33;
  }

  function applyFlowDashStep(step) {
    if (!map) return;
    const index = ((step % DASH_STEP_COUNT) + DASH_STEP_COUNT) % DASH_STEP_COUNT;
    const updates = [
      ['grid-flow-eht-pulse', DASH_PHASES.eht[index]],
      ['grid-flow-sub-pulse', DASH_PHASES.sub[index]],
      ['grid-flow-11kv-pulse', DASH_PHASES.k11[index]],
      ['grid-415v-flow-pulse', DASH_PHASES.street415[index]],
      ['grid-building-drops-flow', DASH_PHASES.drops[index]]
    ];
    updates.forEach(([layerId, pattern]) => {
      if (!map.getLayer(layerId)) return;
      try {
        map.setPaintProperty(layerId, 'line-dasharray', pattern);
      } catch (error) {
        // Paint updates are best-effort during style transitions.
      }
    });
  }

  function updateMeterHalo(nowMs) {
    if (!map || !map.getLayer('grid-building-meters-halo')) return;
    const breath = 0.5 + 0.5 * Math.sin((nowMs / 1000) * 2 * Math.PI * 1.4);
    const radius = [
      'interpolate',
      ['linear'],
      ['zoom'],
      15.0,
      3.0 + breath * 3.2,
      16.2,
      4.0 + breath * 3.8,
      17.5,
      4.8 + breath * 4.2
    ];
    try {
      map.setPaintProperty('grid-building-meters-halo', 'circle-radius', radius);
      map.setPaintProperty('grid-building-meters-halo', 'circle-opacity', 0.07 + breath * 0.19);
    } catch (error) {
      // Ignore transient style errors.
    }
  }

  function clearHomeFlowSparks() {
    if (!map) return;
    const source = map.getSource('grid-home-flow-sparks');
    if (!source) return;
    if (flowAnim.sparksPopulated) {
      source.setData(EMPTY_FC);
      flowAnim.sparksPopulated = false;
    }
  }

  function buildSparkSample() {
    flowAnim.sparkSampleDirty = false;
    const source = map && map.getSource('grid-building-drops');
    let features =
      source && source._data && Array.isArray(source._data.features)
        ? source._data.features
        : [];
    if (
      !features.length &&
      connector &&
      typeof connector.getBuildings === 'function' &&
      connector.getBuildings().length
    ) {
      features = connector
        .getBuildings()
        .map((info) => ({
          id: `DROP-${info.id}`,
          properties: {
            buildingId: info.id,
            metered: info.metered,
            kind: 'building_drop'
          },
          geometry: { type: 'LineString', coordinates: info.drop }
        }))
        .filter(
          (feature) =>
            feature.geometry &&
            Array.isArray(feature.geometry.coordinates) &&
            feature.geometry.coordinates.length >= 2
        );
    }
    if (!features.length || !map) {
      flowAnim.sparkSample = [];
      return flowAnim.sparkSample;
    }
    const canvas = map.getCanvas();
    const width = canvas.clientWidth || window.innerWidth || 1;
    const height = canvas.clientHeight || window.innerHeight || 1;
    const cellCount = SPARK_GRID_COLS * SPARK_GRID_ROWS;
    const buckets = Array.from({ length: cellCount }, () => []);
    for (let i = 0; i < features.length; i += 1) {
      const feature = features[i];
      const props = feature.properties || {};
      if (props.kind && props.kind !== 'building_drop') continue;
      const geometry = feature.geometry;
      if (!geometry || geometry.type !== 'LineString') continue;
      const coords = geometry.coordinates;
      if (!Array.isArray(coords) || coords.length < 2) continue;
      const start = [coords[0][0], coords[0][1]];
      const end = [coords[coords.length - 1][0], coords[coords.length - 1][1]];
      if (
        !Number.isFinite(start[0]) ||
        !Number.isFinite(start[1]) ||
        !Number.isFinite(end[0]) ||
        !Number.isFinite(end[1])
      ) {
        continue;
      }
      const p0 = map.project(start);
      const p1 = map.project(end);
      const minX = Math.min(p0.x, p1.x);
      const maxX = Math.max(p0.x, p1.x);
      const minY = Math.min(p0.y, p1.y);
      const maxY = Math.max(p0.y, p1.y);
      if (maxX < -8 || minX > width + 8 || maxY < -8 || minY > height + 8) continue;
      const midX = (p0.x + p1.x) / 2;
      const midY = (p0.y + p1.y) / 2;
      const col = Math.max(
        0,
        Math.min(SPARK_GRID_COLS - 1, Math.floor((midX / width) * SPARK_GRID_COLS))
      );
      const row = Math.max(
        0,
        Math.min(SPARK_GRID_ROWS - 1, Math.floor((midY / height) * SPARK_GRID_ROWS))
      );
      const buildingId = String(
        props.buildingId || props.assetId || feature.id || `${start[0]},${start[1]}`
      );
      if (props.damage_state === 'blackout' || chaos.homeStates.get(buildingId) === 'blackout') {
        continue;
      }
      const hash = hashFlowKey(buildingId);
      buckets[row * SPARK_GRID_COLS + col].push({
        dropId: String(feature.id || `DROP-${buildingId}`),
        buildingId,
        metered: Boolean(props.metered),
        start,
        end,
        hash,
        phase: (hash % 10000) / 10000
      });
    }
    buckets.forEach((bucket) => bucket.sort((a, b) => a.hash - b.hash));
    const sample = [];
    let index = 0;
    while (sample.length < SPARK_MAX_COUNT) {
      let added = false;
      for (let c = 0; c < cellCount && sample.length < SPARK_MAX_COUNT; c += 1) {
        if (index < buckets[c].length) {
          sample.push(buckets[c][index]);
          added = true;
        }
      }
      if (!added) break;
      index += 1;
    }
    flowAnim.sparkSample = sample;
    return sample;
  }

  function sparkProgressAt(phase, timeSeconds) {
    const raw = timeSeconds / SPARK_CYCLE_SECONDS + phase;
    return raw - Math.floor(raw);
  }

  function updateHomeFlowSparks(timeSeconds) {
    if (!map) return;
    const source = map.getSource('grid-home-flow-sparks');
    if (!source) return;
    if (!state.layers.flow || !state.layers.drops415) {
      clearHomeFlowSparks();
      return;
    }
    if (flowAnim.sparkSampleDirty) buildSparkSample();
    const sample = flowAnim.sparkSample || [];
    if (!sample.length) {
      clearHomeFlowSparks();
      return;
    }
    const features = [];
    for (let i = 0; i < sample.length; i += 1) {
      const item = sample[i];
      if (chaos.homeStates.get(item.buildingId) === 'blackout') continue;
      const progress = sparkProgressAt(item.phase, timeSeconds);
      if (progress < SPARK_START_VISIBLE_PROGRESS) continue;
      const lng = item.start[0] + (item.end[0] - item.start[0]) * progress;
      const lat = item.start[1] + (item.end[1] - item.start[1]) * progress;
      features.push({
        type: 'Feature',
        id: `SPARK-${item.buildingId}`,
        properties: {
          id: `SPARK-${item.buildingId}`,
          assetId: item.buildingId,
          buildingId: item.buildingId,
          dropId: item.dropId,
          kind: 'home_flow_spark',
          metered: item.metered,
          progress: Math.round(progress * 10000) / 10000,
          phase: Math.round(item.phase * 10000) / 10000
        },
        geometry: {
          type: 'Point',
          coordinates: [
            Math.round(lng * 1e6) / 1e6,
            Math.round(lat * 1e6) / 1e6
          ]
        }
      });
    }
    source.setData({ type: 'FeatureCollection', features });
    flowAnim.sparksPopulated = true;
  }

  function flowTick(now) {
    flowAnim.raf = 0;
    if (!map || !state.mapReady) return;
    if (
      !state.layers.flow ||
      !state.layers.drops415 ||
      document.hidden ||
      flowAnim.interacting
    ) {
      return;
    }
    if (reduceMotion.matches) {
      applyFlowDashStep(0);
      updateMeterHalo(now);
      updateHomeFlowSparks(STATIC_PULSE_TIME);
      return;
    }
    if (now - flowAnim.lastDash >= 42) {
      flowAnim.lastDash = now;
      flowAnim.step = (flowAnim.step + 1) % DASH_STEP_COUNT;
      applyFlowDashStep(flowAnim.step);
    }
    if (now - flowAnim.lastComet >= 42) {
      flowAnim.lastComet = now;
      setPulseData(now / 1000);
      updateTraceComets(now / 1000);
    }
    if (now - flowAnim.lastHalo >= 70) {
      flowAnim.lastHalo = now;
      updateMeterHalo(now);
    }
    if (now - flowAnim.lastSpark >= 50) {
      flowAnim.lastSpark = now;
      updateHomeFlowSparks(now / 1000);
    }
    flowAnim.raf = window.requestAnimationFrame(flowTick);
  }

  function syncFlowAnimations() {
    if (flowAnim.raf) {
      window.cancelAnimationFrame(flowAnim.raf);
      flowAnim.raf = 0;
    }
    if (!map || !state.mapReady) return;
    if (!state.layers.flow || !state.layers.drops415) {
      applyFlowDashStep(0);
      setPulseData(STATIC_PULSE_TIME);
      updateMeterHalo(performance.now());
      updateTraceComets(STATIC_PULSE_TIME);
      clearHomeFlowSparks();
      return;
    }
    if (reduceMotion.matches) {
      applyFlowDashStep(0);
      setPulseData(STATIC_PULSE_TIME);
      updateMeterHalo(performance.now());
      updateTraceComets(STATIC_PULSE_TIME);
      updateHomeFlowSparks(STATIC_PULSE_TIME);
      return;
    }
    if (document.hidden || flowAnim.interacting) return;
    flowAnim.lastDash = -Infinity;
    flowAnim.lastComet = -Infinity;
    flowAnim.lastHalo = -Infinity;
    flowAnim.lastSpark = -Infinity;
    updateHomeFlowSparks(performance.now() / 1000);
    flowAnim.raf = window.requestAnimationFrame(flowTick);
  }

  function syncPulseAnimation() {
    syncFlowAnimations();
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
      landmarks: true,
      flow: true
    },
    sidebarCollapsed: true,
    activePreset: null,
    selectedAssetId: null,
    selectedBuildingId: null,
    tracedNodeId: null,
    tracedBuildingId: null,
    lastTrace: null,
    traceRouteData: null,
    lastSpurs: null,
    journeyFitting: false,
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
  const flowStageButtons = Array.from(document.querySelectorAll('[data-flow-stage]'));
  const flowChevrons = Array.from(document.querySelectorAll('.flow-chevron'));
  let map = null;
  let selectedContext = null;
  let lastMobileLayout = window.innerWidth <= MOBILE_BREAKPOINT;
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
    { name: 'gm-dist33', shape: 'square', fill: '#f9fbfa', stroke: '#c26919', glyph: 'xfm' },
    { name: 'gm-street-dt', shape: 'square', fill: '#f59e0b', stroke: '#0E0E10', glyph: 'bolt' }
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
    ctx.shadowColor = 'rgba(14, 14, 16, 0.34)';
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
    } else if (glyph === 'bolt') {
      ctx.fillStyle = '#0E0E10';
      ctx.beginPath();
      ctx.moveTo(22.2, 9.4);
      ctx.lineTo(14.8, 20.2);
      ctx.lineTo(18.7, 20.2);
      ctx.lineTo(16.4, 28.6);
      ctx.lineTo(24.2, 17.4);
      ctx.lineTo(20.1, 17.4);
      ctx.closePath();
      ctx.fill();
      ctx.fillStyle = '#fef3c7';
      ctx.font = "700 6px 'Poppins', sans-serif";
      ctx.textAlign = 'center';
      ctx.fillText('TX', 19, 32.5);
    }

    ctx.restore();
  }

  function renderStreetDtMarker() {
    const size = 24;
    const { canvas, ctx } = createCanvas2D(size, size);
    ctx.save();
    ctx.shadowColor = 'rgba(14, 14, 16, 0.34)';
    ctx.shadowBlur = 1.8;
    ctx.shadowOffsetY = 0.6;
    roundRectPath(ctx, 2.5, 2.5, 19, 19, 3.2);
    ctx.fillStyle = '#f59e0b';
    ctx.fill();
    ctx.restore();
    ctx.save();
    roundRectPath(ctx, 2.5, 2.5, 19, 19, 3.2);
    ctx.strokeStyle = '#0E0E10';
    ctx.lineWidth = 1.5;
    ctx.stroke();
    ctx.restore();
    ctx.fillStyle = '#0E0E10';
    ctx.beginPath();
    ctx.moveTo(14.2, 4.9);
    ctx.lineTo(9.4, 12.4);
    ctx.lineTo(12.1, 12.4);
    ctx.lineTo(10.3, 18.8);
    ctx.lineTo(16.2, 10.8);
    ctx.lineTo(13.1, 10.8);
    ctx.closePath();
    ctx.fill();
    return canvas;
  }

  function renderMarker(spec) {
    if (spec && spec.name === 'gm-street-dt') return renderStreetDtMarker();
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
      background: { 'background-color': '#0E0E10' },
      water: { 'fill-color': '#06080C' },
      waterway: { 'line-color': '#0C1118' },
      water_name: { 'text-color': '#8B919C', 'text-halo-color': '#0E0E10', 'text-halo-width': 1.2 },
      landcover_ice_shelf: { 'fill-color': '#0E0E10', 'fill-opacity': 0.7 },
      landcover_glacier: { 'fill-color': '#0E0E10' },
      landuse_residential: { 'fill-color': '#0D0E12' },
      landcover_wood: { 'fill-color': '#0F1311' },
      landuse_park: { 'fill-color': '#0F1311' },
      building: { 'fill-color': '#12151A', 'fill-outline-color': '#1B1E24' },
      road_area_pier: { 'fill-color': '#0E0E10' },
      road_pier: { 'line-color': '#0E0E10' },
      'aeroway-area': { 'fill-color': '#0E1014' },
      'highway_name_other': {
        'text-color': '#8B919C',
        'text-halo-color': '#0E0E10',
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
      '#222224'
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
      'rgba(14, 14, 16, 0.84)'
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

  function damageLineColor(palette, fallback) {
    return [
      'case',
      ['==', ['get', 'damage_state'], 'fault'],
      palette.damageFault || '#ef4444',
      ['==', ['get', 'damage_state'], 'brownout'],
      palette.damageBrownout || '#f59e0b',
      ['==', ['get', 'damage_state'], 'blackout'],
      palette.damageBlackout || '#262626',
      fallback
    ];
  }

  function damageLineOpacity(palette, baseOpacity, healthyOpacity) {
    return [
      'case',
      ['==', ['get', 'damage_state'], 'blackout'],
      0.45,
      ['==', ['get', 'damage_state'], 'fault'],
      1,
      ['==', ['get', 'damage_state'], 'brownout'],
      0.9,
      baseOpacity !== undefined ? baseOpacity : healthyOpacity !== undefined ? healthyOpacity : 1
    ];
  }

  function damageFilter() {
    return ['!=', ['get', 'damage_state'], 'blackout'];
  }

  function stateLineColor(baseColor, palette) {
    return [
      'case',
      ['==', ['get', 'damage_state'], 'fault'],
      '#ef4444',
      ['==', ['get', 'damage_state'], 'brownout'],
      '#f59e0b',
      ['==', ['get', 'damage_state'], 'blackout'],
      (palette && palette.damageBlackout) || '#262626',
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
      ['==', ['get', 'damage_state'], 'blackout'],
      0.45,
      ['==', ['get', 'damage_state'], 'fault'],
      1,
      ['==', ['get', 'damage_state'], 'brownout'],
      0.92,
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
        'line-color': opts.tie
          ? damageLineColor(palette, palette.tie)
          : stateLineColor(palette[opts.colorKey], palette),
        'line-width': opts.width,
        'line-opacity': opts.tie ? 0.96 : stateLineOpacity(opts.opacity === undefined ? 0.95 : opts.opacity)
      }
    };
    if (opts.tie) {
      layer.paint['line-color'] = [
        'case',
        ['==', ['get', 'damage_state'], 'fault'],
        '#ef4444',
        ['==', ['get', 'damage_state'], 'brownout'],
        '#f59e0b',
        ['==', ['get', 'damage_state'], 'blackout'],
        palette.damageBlackout,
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
          'case',
          ['==', ['get', 'damage_state'], 'fault'],
          palette.damageFault,
          ['==', ['get', 'damage_state'], 'brownout'],
          palette.damageBrownout,
          ['==', ['get', 'damage_state'], 'blackout'],
          palette.damageStructure,
          [
            'match',
            ['get', 'tone'],
            'pad',
            palette.structPad,
            'building',
            palette.structBuilding,
            'transformer',
            palette.structTransformer,
            'gantry',
            palette.structGantry,
            'stack',
            palette.structStack,
            'boiler',
            palette.structBoiler,
            'container',
            palette.structContainer,
            'solar',
            palette.structSolar,
            [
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
            ]
          ]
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
      filter: damageFilter(),
      paint: {
        'circle-color': [
          'case',
          ['==', ['get', 'damage_state'], 'fault'],
          palette.damageFault,
          ['==', ['get', 'damage_state'], 'brownout'],
          palette.damageBrownout,
          [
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
          ]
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
        'line-color': damageLineColor(
          palette,
          [
            'case',
            ['get', 'metered'],
            palette.dropMetered,
            palette.dropUnmetered
          ]
        ),
        'line-width': palette.dropWidth,
        'line-opacity': damageLineOpacity(palette, palette.dropOpacity)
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
          ['==', ['get', 'damage_state'], 'fault'],
          palette.damageFault,
          ['==', ['get', 'damage_state'], 'brownout'],
          palette.damageBrownout,
          ['==', ['get', 'damage_state'], 'blackout'],
          palette.damageMeterBlackout,
          ['get', 'metered'],
          palette.meterMetered,
          palette.meterUnmetered
        ],
        'circle-radius': widthExpression([15.0, 2.2, 16.2, 2.9, 17.5, 3.4]),
        'circle-stroke-color': palette.casing,
        'circle-stroke-width': 0.9,
        'circle-opacity': [
          'case',
          ['==', ['get', 'damage_state'], 'blackout'],
          0.55,
          ['==', ['get', 'damage_state'], 'fault'],
          1,
          ['==', ['get', 'damage_state'], 'brownout'],
          0.92,
          1
        ]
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
          ['==', ['get', 'damage_state'], 'fault'],
          '#ef4444',
          ['==', ['get', 'damage_state'], 'brownout'],
          '#f59e0b',
          ['==', ['get', 'damage_state'], 'blackout'],
          palette.damageMeterBlackout,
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
        'circle-opacity': [
          'case',
          ['==', ['get', 'damage_state'], 'blackout'],
          0.58,
          0.95
        ],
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
        'text-color': damageLineColor(palette, palette.labelColor),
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

  function buildStreetFlowLayer(palette) {
    return {
      id: 'grid-415v-flow-pulse',
      type: 'line',
      source: 'openmaptiles',
      'source-layer': 'transportation',
      minzoom: 13.8,
      filter: ['in', ['get', 'class'], ['literal', MINOR_SECONDARY_CLASSES]],
      layout: { 'line-cap': 'round', 'line-join': 'round' },
      paint: {
        'line-color': palette.flow415,
        'line-width': palette.flow415Width,
        'line-dasharray': DASH_PHASES.street415[0],
        'line-opacity': palette.flow415Opacity
      }
    };
  }

  function buildPulseEdgeLayer(id, filter, palette, color, width, opacity, phases, sourceId) {
    return {
      id,
      type: 'line',
      source: sourceId || 'grid-edges',
      filter: ['all', filter, damageFilter()],
      layout: { 'line-cap': 'butt', 'line-join': 'round' },
      paint: {
        'line-color': damageLineColor(palette, color),
        'line-width': width,
        'line-dasharray': phases[0],
        'line-opacity': opacity
      }
    };
  }

  function buildFlowCometsLayer(palette) {
    return {
      id: 'grid-flow-comets',
      type: 'circle',
      source: 'grid-flow',
      filter: damageFilter(),
      paint: {
        'circle-color': [
          'case',
          ['==', ['get', 'damage_state'], 'fault'],
          palette.damageFault,
          ['==', ['get', 'damage_state'], 'brownout'],
          palette.damageBrownout,
          [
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
          ]
        ],
        'circle-radius': widthExpression([10.8, 3.4, 13, 4.0, 15, 4.6]),
        'circle-blur': 0.42,
        'circle-opacity': 0.9,
        'circle-stroke-color': palette.casing,
        'circle-stroke-width': 0.6,
        'circle-pitch-alignment': 'viewport'
      }
    };
  }

  function buildTraceCometsLayer(palette) {
    return {
      id: 'grid-trace-comets',
      type: 'circle',
      source: 'grid-trace-comets-src',
      paint: {
        'circle-color': palette.traceComet,
        'circle-radius': widthExpression([10.8, 4.0, 13, 5.0, 15, 6.0]),
        'circle-blur': 0.3,
        'circle-opacity': 0.96,
        'circle-stroke-color': '#ffffff',
        'circle-stroke-width': 0.8,
        'circle-pitch-alignment': 'viewport'
      }
    };
  }

  function buildBuildingDropsFlowLayer(palette) {
    return {
      id: 'grid-building-drops-flow',
      type: 'line',
      source: 'grid-building-drops',
      minzoom: 15.0,
      filter: damageFilter(),
      layout: { 'line-cap': 'butt', 'line-join': 'round' },
      paint: {
        'line-color': damageLineColor(
          palette,
          [
            'case',
            ['get', 'metered'],
            palette.dropFlowMetered,
            palette.dropFlowUnmetered
          ]
        ),
        'line-width': palette.dropFlowWidth,
        'line-dasharray': DASH_PHASES.drops[0],
        'line-opacity': palette.dropFlowOpacity
      }
    };
  }

  function buildHomeFlowSparksLayer(palette) {
    return {
      id: 'grid-home-flow-sparks',
      type: 'circle',
      source: 'grid-home-flow-sparks',
      minzoom: 16.2,
      paint: {
        'circle-color': [
          'case',
          ['get', 'metered'],
          palette.sparkCoreMetered,
          palette.sparkCoreUnmetered
        ],
        'circle-radius': palette.sparkRadius,
        'circle-blur': 0.22,
        'circle-stroke-color': [
          'case',
          ['get', 'metered'],
          palette.sparkStrokeMetered,
          palette.sparkStrokeUnmetered
        ],
        'circle-stroke-width': palette.sparkStrokeWidth,
        'circle-stroke-opacity': 0.95,
        'circle-opacity': 0.98,
        'circle-pitch-alignment': 'viewport'
      }
    };
  }

  function buildBuildingMetersHaloLayer(palette) {
    return {
      id: 'grid-building-meters-halo',
      type: 'circle',
      source: 'grid-building-meters',
      minzoom: 15.0,
      filter: damageFilter(),
      paint: {
        'circle-color': [
          'case',
          ['==', ['get', 'damage_state'], 'fault'],
          palette.damageFault,
          ['==', ['get', 'damage_state'], 'brownout'],
          palette.damageBrownout,
          ['get', 'metered'],
          palette.meterMetered,
          palette.meterUnmetered
        ],
        'circle-radius': ['interpolate', ['linear'], ['zoom'], 15.0, 4.6, 16.2, 5.9, 17.5, 7.0],
        'circle-blur': 0.65,
        'circle-opacity': 0.16,
        'circle-pitch-alignment': 'viewport'
      }
    };
  }

  function buildStreetMains415Layer(palette) {
    return {
      id: 'grid-street-415v-mains',
      type: 'line',
      source: 'grid-street-415v-mains',
      minzoom: 15.0,
      layout: { 'line-cap': 'round', 'line-join': 'round' },
      paint: {
        'line-color': damageLineColor(palette, palette.street415),
        'line-width': palette.street415Width,
        'line-opacity': ['case',
          ['==', ['get', 'damage_state'], 'blackout'],
          0.45,
          ['==', ['get', 'damage_state'], 'fault'],
          0.96,
          ['==', ['get', 'damage_state'], 'brownout'],
          0.9,
          palette.street415Opacity
        ]
      }
    };
  }

  function buildStreetDtSpursLayer(palette) {
    return {
      id: 'grid-street-dt-spurs',
      type: 'line',
      source: 'grid-street-dt-spurs',
      minzoom: 14.2,
      layout: { 'line-cap': 'round', 'line-join': 'round' },
      paint: {
        'line-color': damageLineColor(palette, palette.line11),
        'line-width': widthExpression([14.2, 1.1, 15.6, 1.5, 17.0, 1.9]),
        'line-dasharray': [1.6, 1.0],
        'line-opacity': ['case',
          ['==', ['get', 'damage_state'], 'blackout'],
          0.45,
          ['==', ['get', 'damage_state'], 'fault'],
          1,
          ['==', ['get', 'damage_state'], 'brownout'],
          0.92,
          0.72
        ]
      }
    };
  }

  function buildStreetDt3dLayer(palette) {
    return {
      id: 'grid-street-dt-3d',
      type: 'fill-extrusion',
      source: 'grid-street-dt-3d',
      minzoom: 14.2,
      paint: {
        'fill-extrusion-color': [
          'case',
          ['==', ['get', 'damage_state'], 'fault'],
          palette.damageFault,
          ['==', ['get', 'damage_state'], 'brownout'],
          palette.damageBrownout,
          ['==', ['get', 'damage_state'], 'blackout'],
          palette.damageStructure,
          [
            'match',
            ['get', 'tone'],
            'pad',
            palette.structGantry,
            'transformer',
            palette.streetDt,
            'gantry',
            palette.structPad,
            palette.streetDt
          ]
        ],
        'fill-extrusion-height': ['get', 'height'],
        'fill-extrusion-base': ['get', 'base'],
        'fill-extrusion-opacity': 0.98,
        'fill-extrusion-vertical-gradient': true
      }
    };
  }

  function buildStreetDtDotsLayer(palette) {
    return {
      id: 'grid-street-dt-dots',
      type: 'circle',
      source: 'grid-street-dt-nodes',
      minzoom: 14.2,
      maxzoom: 16.0,
      paint: {
        'circle-color': [
          'case',
          ['==', ['get', 'damage_state'], 'fault'],
          palette.damageFault,
          ['==', ['get', 'damage_state'], 'brownout'],
          palette.damageBrownout,
          ['==', ['get', 'damage_state'], 'blackout'],
          palette.damageBlackout,
          '#f59e0b'
        ],
        'circle-radius': widthExpression([14.2, 2.5, 16.0, 4.2]),
        'circle-stroke-color': '#0E0E10',
        'circle-stroke-width': 1,
        'circle-opacity': ['case', ['==', ['get', 'damage_state'], 'blackout'], 0.55, 0.96],
        'circle-stroke-opacity': 0.9
      }
    };
  }

  function buildStreetDtMarkersLayer(palette) {
    return {
      id: 'grid-street-dt-markers',
      type: 'symbol',
      source: 'grid-street-dt-nodes',
      minzoom: 16.0,
      layout: {
        'icon-image': 'gm-street-dt',
        'icon-size': widthExpression([16.0, 0.38, 17.0, 0.52, 18.0, 0.62]),
        'icon-allow-overlap': false,
        'icon-ignore-placement': false,
        'icon-padding': 16,
        'icon-pitch-alignment': 'viewport',
        'symbol-sort-key': ['get', 'rank']
      },
      paint: {
        'icon-opacity': ['case', ['==', ['get', 'damage_state'], 'blackout'], 0.35, 1]
      }
    };
  }

  function buildStreetDtLabelsLayer(palette) {
    return {
      id: 'grid-street-dt-labels',
      type: 'symbol',
      source: 'grid-street-dt-nodes',
      minzoom: 16.5,
      layout: {
        'text-field': ['get', 'badge'],
        'text-font': ['Noto Sans Regular'],
        'text-size': 9.5,
        'text-offset': [0, 2.8],
        'text-anchor': 'top',
        'text-max-width': 12,
        'text-padding': 2,
        'text-allow-overlap': false,
        'text-ignore-placement': false,
        'text-optional': true,
        'text-pitch-alignment': 'viewport',
        'text-rotation-alignment': 'viewport',
        'symbol-sort-key': ['get', 'rank']
      },
      paint: {
        'text-color': damageLineColor(palette, palette.labelColor),
        'text-halo-color': palette.labelHalo,
        'text-halo-width': 1.6,
        'text-opacity': 0.98
      }
    };
  }

  function buildMitigationHaloLayer() {
    return {
      id: 'grid-mitigation-halo',
      type: 'circle',
      source: 'grid-mitigation-markers',
      paint: {
        'circle-color': [
          'match',
          ['get', 'mode'],
          'fdi_lockout',
          '#f59e0b',
          'ntl_inspection',
          '#f59e0b',
          'm4_advisory',
          '#38bdf8',
          '#10b981'
        ],
        'circle-radius': ['interpolate', ['linear'], ['zoom'], 10.8, 18, 13.5, 28, 16.5, 42],
        'circle-blur': 0.55,
        'circle-opacity': 0.28,
        'circle-pitch-alignment': 'viewport'
      }
    };
  }

  function buildMitigationRingLayer() {
    return {
      id: 'grid-mitigation-ring',
      type: 'circle',
      source: 'grid-mitigation-markers',
      paint: {
        'circle-color': 'rgba(0, 0, 0, 0)',
        'circle-radius': ['interpolate', ['linear'], ['zoom'], 10.8, 13, 13.5, 20, 16.5, 30],
        'circle-stroke-color': [
          'match',
          ['get', 'mode'],
          'fdi_lockout',
          '#dc2626',
          'ntl_inspection',
          '#f59e0b',
          'm4_advisory',
          '#38bdf8',
          '#10b981'
        ],
        'circle-stroke-width': 2.4,
        'circle-stroke-opacity': 0.94,
        'circle-opacity': 0,
        'circle-pitch-alignment': 'viewport'
      }
    };
  }

  function buildMitigationLabelLayer() {
    return {
      id: 'grid-mitigation-label',
      type: 'symbol',
      source: 'grid-mitigation-markers',
      layout: {
        'text-field': ['get', 'label'],
        'text-font': ['Noto Sans Regular'],
        'text-size': 10.5,
        'text-offset': [0, 1.9],
        'text-anchor': 'top',
        'text-allow-overlap': true,
        'text-ignore-placement': true,
        'text-pitch-alignment': 'viewport',
        'text-rotation-alignment': 'viewport'
      },
      paint: {
        'text-color': [
          'match',
          ['get', 'mode'],
          'fdi_lockout',
          '#b91c1c',
          '#0E0E10'
        ],
        'text-halo-color': 'rgba(255, 255, 255, 0.9)',
        'text-halo-width': 1.4
      }
    };
  }

  function buildMitigationTieGlowLayer() {
    return {
      id: 'grid-mitigation-tie-glow',
      type: 'line',
      source: 'grid-mitigation-ties',
      layout: { 'line-cap': 'round', 'line-join': 'round' },
      paint: {
        'line-color': '#10b981',
        'line-width': ['interpolate', ['linear'], ['zoom'], 10.8, 8, 13, 11, 15.5, 14],
        'line-blur': 4.5,
        'line-opacity': 0.36
      }
    };
  }

  function buildMitigationTieLayer() {
    return {
      id: 'grid-mitigation-tie',
      type: 'line',
      source: 'grid-mitigation-ties',
      layout: { 'line-cap': 'round', 'line-join': 'round' },
      paint: {
        'line-color': '#10b981',
        'line-width': ['interpolate', ['linear'], ['zoom'], 10.8, 2.4, 13, 3.2, 15.5, 4.2],
        'line-dasharray': [2.2, 1.4],
        'line-opacity': 0.98
      }
    };
  }

  function buildMitigationTieBadgeLayer() {
    return {
      id: 'grid-mitigation-tie-badge',
      type: 'symbol',
      source: 'grid-mitigation-ties',
      layout: {
        'symbol-placement': 'line-center',
        'icon-image': 'gm-tie-badge',
        'icon-text-fit': 'both',
        'icon-text-fit-padding': [3, 6, 3, 6],
        'text-field': ['get', 'tieId'],
        'text-font': ['Noto Sans Regular'],
        'text-size': 10,
        'text-anchor': 'center',
        'text-allow-overlap': true,
        'text-ignore-placement': true
      },
      paint: { 'text-color': '#ffffff' }
    };
  }

  function buildFaultShockwaveLayer() {
    return {
      id: 'grid-fault-shockwaves',
      type: 'circle',
      source: 'grid-fault-shockwaves',
      paint: {
        'circle-color': 'rgba(239, 68, 68, 0)',
        'circle-opacity': 0,
        'circle-radius': 16,
        'circle-stroke-color': '#ef4444',
        'circle-stroke-width': 2.8,
        'circle-stroke-opacity': 0.85,
        'circle-pitch-alignment': 'viewport'
      }
    };
  }

  function buildFaultBeaconRingLayer() {
    return {
      id: 'grid-fault-beacons-ring',
      type: 'circle',
      source: 'grid-fault-beacons',
      paint: {
        'circle-color': 'rgba(239, 68, 68, 0)',
        'circle-radius': 18,
        'circle-stroke-color': '#ef4444',
        'circle-stroke-width': 2.2,
        'circle-stroke-opacity': 0.72,
        'circle-opacity': 0,
        'circle-pitch-alignment': 'viewport'
      }
    };
  }

  function buildFaultBeaconLayer() {
    return {
      id: 'grid-fault-beacons',
      type: 'circle',
      source: 'grid-fault-beacons',
      paint: {
        'circle-color': '#ef4444',
        'circle-radius': 7,
        'circle-stroke-color': '#ffffff',
        'circle-stroke-width': 1.8,
        'circle-opacity': 0.95,
        'circle-stroke-opacity': 0.96,
        'circle-pitch-alignment': 'viewport'
      }
    };
  }

  const CHAOS_MODE_RANK = { brownout: 1, fault: 2, blackout: 3 };

  function cloneFeatureWithState(feature, state) {
    const props = { ...(feature.properties || {}) };
    if (state) props.damage_state = state;
    else delete props.damage_state;
    return {
      type: 'Feature',
      id: feature.id,
      properties: props,
      geometry: feature.geometry
    };
  }

  function chaosNodeCoordinates(id) {
    if (!id) return null;
    const node = topology.getNode(id) || (topology.streetDts && topology.streetDts.get(id));
    if (node) {
      if (Array.isArray(node.coordinates) && node.coordinates.length >= 2) {
        return [Number(node.coordinates[0]), Number(node.coordinates[1])];
      }
      if (Number.isFinite(node.lng) && Number.isFinite(node.lat)) return [node.lng, node.lat];
    }
    const asset = assetById.get(String(id));
    if (asset && Array.isArray(asset.coordinates) && asset.coordinates.length >= 2) {
      return [Number(asset.coordinates[0]), Number(asset.coordinates[1])];
    }
    const info = connector && typeof connector.getBuildingInfoById === 'function' ? connector.getBuildingInfoById(String(id)) : null;
    if (info && Array.isArray(info.coordinates) && info.coordinates.length >= 2) {
      return [Number(info.coordinates[0]), Number(info.coordinates[1])];
    }
    return null;
  }

  function restampChaosStaticSources() {
    if (!map || !state.styleReady) return;
    const edgeSource = map.getSource('grid-edges');
    if (edgeSource) {
      const features = (dist.edges.features || []).map((feature) => {
        const p = feature.properties || {};
        const st = chaos.edgeStates.get(String(p.id || feature.id || ''));
        return cloneFeatureWithState(feature, st || null);
      });
      try {
        edgeSource.setData({ type: 'FeatureCollection', features });
      } catch (error) {
        // Ignore transient source update failures.
      }
    }
    const nodeSource = map.getSource('grid-network-nodes');
    if (nodeSource) {
      const features = (NETWORK_NODE_FC.features || []).map((feature) => {
        const p = feature.properties || {};
        const st = chaos.nodeStates.get(String(p.id || feature.id || ''));
        return cloneFeatureWithState(feature, st || null);
      });
      try {
        nodeSource.setData({ type: 'FeatureCollection', features });
      } catch (error) {
        // Ignore transient source update failures.
      }
    }
    const structSource = map.getSource('grid-structures');
    if (structSource) {
      const features = (dist.structures.features || []).map((feature) => {
        const p = feature.properties || {};
        const st = chaos.nodeStates.get(String(p.assetId || p.id || feature.id || ''));
        return cloneFeatureWithState(feature, st || null);
      });
      try {
        structSource.setData({ type: 'FeatureCollection', features });
      } catch (error) {
        // Ignore transient source update failures.
      }
    }
  }

  function restampDynamicChaosSources() {
    if (!map || !state.styleReady) return;
    if (chaos.restamping) return;
    chaos.restamping = true;
    try {
      const dropSource = map.getSource('grid-building-drops');
      const dropData = dropSource && dropSource._data ? dropSource._data : null;
      const dropFeatures = dropData && Array.isArray(dropData.features) ? dropData.features : [];
      const CELL = 0.00035;
      const anchorCells = new Map();
      const addAnchor = (coord, st) => {
        if (!st || !Array.isArray(coord) || !Number.isFinite(coord[0]) || !Number.isFinite(coord[1])) return;
        const cx = Math.floor(coord[0] / CELL);
        const cy = Math.floor(coord[1] / CELL);
        const key = `${cx}:${cy}`;
        let bucket = anchorCells.get(key);
        if (!bucket) {
          bucket = [];
          anchorCells.set(key, bucket);
        }
        bucket.push(st);
      };
      if (chaos.homeStates.size || chaos.nodeStates.size) {
        const dropByBuilding = new Map();
        dropFeatures.forEach((feature) => {
          const p = feature.properties || {};
          const coords = feature.geometry && feature.geometry.coordinates;
          if (p.buildingId && Array.isArray(coords) && coords[0]) {
            dropByBuilding.set(String(p.buildingId), coords[0]);
          }
        });
        chaos.homeStates.forEach((st, buildingId) => {
          const coord = dropByBuilding.get(String(buildingId));
          if (coord) addAnchor(coord, st);
        });
        chaos.nodeStates.forEach((st, nodeId) => {
          const coord = chaosNodeCoordinates(nodeId);
          if (coord) addAnchor(coord, st);
        });
      }
      const mainFeatureState = (feature) => {
        const p = feature.properties || {};
        if (p.kind === 'street_dt_tap') {
          return chaos.nodeStates.get(String(p.assetId || p.dtId || '')) || null;
        }
        const coords = feature.geometry && feature.geometry.coordinates;
        if (!Array.isArray(coords) || !anchorCells.size) return null;
        let best = null;
        for (let i = 0; i < coords.length; i += 1) {
          const pt = coords[i];
          if (!Array.isArray(pt) || pt.length < 2) continue;
          const cx = Math.floor(pt[0] / CELL);
          const cy = Math.floor(pt[1] / CELL);
          for (let dx = -1; dx <= 1; dx += 1) {
            for (let dy = -1; dy <= 1; dy += 1) {
              const bucket = anchorCells.get(`${cx + dx}:${cy + dy}`);
              if (!bucket) continue;
              for (let k = 0; k < bucket.length; k += 1) {
                const st = bucket[k];
                if (!best || (CHAOS_MODE_RANK[st] || 0) > (CHAOS_MODE_RANK[best] || 0)) best = st;
              }
            }
          }
          if (best === 'blackout') break;
        }
        return best;
      };
      const restampSource = (id, stateFn) => {
        const source = map.getSource(id);
        if (!source || !source._data || !Array.isArray(source._data.features)) return;
        const features = source._data.features.map((feature) =>
          cloneFeatureWithState(feature, stateFn(feature))
        );
        try {
          source.setData({ type: 'FeatureCollection', features });
        } catch (error) {
          // Ignore transient source update failures.
        }
      };
      const homeState = (feature) => {
        const p = feature.properties || {};
        return (
          chaos.homeStates.get(String(p.buildingId || '')) ||
          chaos.nodeStates.get(String(p.streetDtId || p.dtId || '')) ||
          null
        );
      };
      restampSource('grid-building-drops', homeState);
      restampSource('grid-building-meters', homeState);
      restampSource('grid-street-415v-mains', mainFeatureState);
      restampSource('grid-street-dt-nodes', (feature) => {
        const p = feature.properties || {};
        return chaos.nodeStates.get(String(p.id || feature.id || '')) || null;
      });
      restampSource('grid-street-dt-3d', (feature) => {
        const p = feature.properties || {};
        return chaos.nodeStates.get(String(p.assetId || p.id || feature.id || '')) || null;
      });
      restampSource('grid-street-dt-spurs', (feature) => {
        const p = feature.properties || {};
        return (
          chaos.edgeStates.get(String(p.id || feature.id || '')) ||
          chaos.nodeStates.get(String(p.to || p.assetId || '')) ||
          null
        );
      });
      updateFlow11kvSource();
    } finally {
      chaos.restamping = false;
    }
  }

  function updateChaosBeaconsSource() {
    if (!map) return;
    const source = map.getSource('grid-fault-beacons');
    if (!source) return;
    const features = chaos.beacons
      .filter((b) => b && Array.isArray(b.coordinates) && b.coordinates.length >= 2)
      .map((b) => ({
        type: 'Feature',
        id: b.id,
        properties: {
          id: b.id,
          assetId: b.assetId || '',
          toolId: b.toolId || '',
          label: b.label || '',
          mode: b.mode || 'fault'
        },
        geometry: { type: 'Point', coordinates: [b.coordinates[0], b.coordinates[1]] }
      }));
    try {
      source.setData({ type: 'FeatureCollection', features });
    } catch (error) {
      // Ignore transient source update failures.
    }
    if (map && typeof map.triggerRepaint === 'function') {
      try {
        map.triggerRepaint();
      } catch (error) {
        // Ignore repaint failures during style transitions.
      }
    }
  }

  function updateChaosMitigationsSource() {
    if (!map) return;
    const markerSource = map.getSource('grid-mitigation-markers');
    const tieSource = map.getSource('grid-mitigation-ties');
    const list = Array.isArray(chaos.mitigations) ? chaos.mitigations : [];
    if (markerSource) {
      const labels = {
        flisr_tie_energizing: 'TIE ENERGIZED',
        flisr_restored: 'FLISR RESTORED',
        hif_isolated: 'HIF ISOLATED',
        harmonic_damped: 'HARMONIC DAMPED',
        ffr_stabilized: 'FFR ACTIVE',
        volt_var_boosted: 'VOLT-VAR BOOST',
        fdi_lockout: 'FLISR LOCKED · CYBER FDI',
        ntl_inspection: 'NTL INSPECTION',
        thermal_relief: 'THERMAL RELIEF',
        bess_relief: 'BESS RELIEF',
        m4_advisory: 'M4 ADVISORY'
      };
      const features = list
        .filter((item) => item && Array.isArray(item.coordinates) && item.coordinates.length >= 2)
        .map((item) => {
          const itemMode = String(item.mode || 'bess_relief');
          return {
            type: 'Feature',
            id: `MIT-${item.targetId || item.coordinates[0]}`,
            properties: {
              id: String(item.targetId || ''),
              assetId: String(item.targetId || ''),
              mode: itemMode,
              label: labels[itemMode] || 'MITIGATION ACTIVE',
              workOrderId: item.workOrderId ? String(item.workOrderId) : '',
              lockoutReason: item.lockoutReason ? String(item.lockoutReason) : '',
              reliefScale: Number.isFinite(Number(item.reliefScale)) ? Number(item.reliefScale) : 1
            },
            geometry: {
              type: 'Point',
              coordinates: [Number(item.coordinates[0]), Number(item.coordinates[1])]
            }
          };
        });
      try {
        markerSource.setData({ type: 'FeatureCollection', features });
      } catch (error) {
        // Ignore transient mitigation marker update failures.
      }
    }
    if (tieSource) {
      const tieIds = [];
      list.forEach((item) => {
        const tieId = item && item.tieId ? String(item.tieId) : '';
        if (tieId && !tieIds.includes(tieId)) tieIds.push(tieId);
      });
      const tieFeatures = [];
      if (tieIds.length && dist && dist.ties && Array.isArray(dist.ties.features)) {
        const edgeFeatures =
          dist.edges && Array.isArray(dist.edges.features) ? dist.edges.features : [];
        tieIds.forEach((tieId) => {
          const tieFeature = dist.ties.features.find((feature) => {
            const props = (feature && feature.properties) || {};
            return String(props.id || props.assetId || props.code || '') === tieId;
          });
          const tieProps = (tieFeature && tieFeature.properties) || {};
          const edgeId = String(tieProps.edgeId || `E-${tieId}`);
          const edgeFeature = edgeFeatures.find((feature) => {
            const props = (feature && feature.properties) || {};
            return String(props.id || '') === edgeId;
          });
          const geometry = edgeFeature && edgeFeature.geometry
            ? edgeFeature.geometry
            : { type: 'Point', coordinates: [tieProps.lng, tieProps.lat] };
          if (!geometry || !geometry.coordinates) return;
          tieFeatures.push({
            type: 'Feature',
            id: `MIT-TIE-${tieId}`,
            properties: {
              id: `MIT-TIE-${tieId}`,
              tieId,
              mode: 'flisr_restored'
            },
            geometry
          });
        });
      }
      try {
        tieSource.setData({ type: 'FeatureCollection', features: tieFeatures });
      } catch (error) {
        // Ignore transient mitigation tie update failures.
      }
    }
  }

  function updateChaosShockwaves(now) {
    if (!map) return;
    const source = map.getSource('grid-fault-shockwaves');
    if (!source) return;
    const alive = [];
    let maxProgress = 0;
    let centerLat = 13.07;
    chaos.shockwaves = chaos.shockwaves.filter((sw) => {
      const age = now - sw.start;
      if (age >= sw.duration) return false;
      alive.push(sw);
      const progress = Math.max(0, Math.min(1, age / sw.duration));
      if (progress > maxProgress) {
        maxProgress = progress;
        centerLat = sw.coordinates[1];
      }
      return true;
    });
    const sig = alive
      .map((sw) => `${sw.id}@${sw.coordinates[0]},${sw.coordinates[1]}`)
      .join('|');
    if (sig !== chaos.shockSig) {
      chaos.shockSig = sig;
      const features = alive.map((sw) => ({
        type: 'Feature',
        id: sw.id,
        properties: { id: sw.id, mode: sw.mode || 'blackout' },
        geometry: { type: 'Point', coordinates: [sw.coordinates[0], sw.coordinates[1]] }
      }));
      try {
        source.setData({ type: 'FeatureCollection', features });
      } catch (error) {
        // Ignore transient source update failures.
      }
    }
    const layer = map.getLayer('grid-fault-shockwaves');
    if (!alive.length) {
      if (layer) {
        try {
          map.setPaintProperty('grid-fault-shockwaves', 'circle-stroke-opacity', 0);
          map.setPaintProperty('grid-fault-shockwaves', 'circle-radius', 12);
        } catch (error) {
          // Ignore transient style errors.
        }
      }
      return;
    }
    const ease = 1 - Math.pow(1 - maxProgress, 2.2);
    const radiusM = 14 + 235 * ease;
    const zoom = map.getZoom();
    const metersPerPx =
      (156543.03392 * Math.max(0.2, Math.cos((centerLat * Math.PI) / 180))) / Math.pow(2, zoom);
    const px = Math.max(8, Math.min(240, radiusM / Math.max(0.01, metersPerPx)));
    const opacity = 0.9 * Math.pow(1 - maxProgress, 1.35);
    if (layer) {
      try {
        map.setPaintProperty('grid-fault-shockwaves', 'circle-radius', +px.toFixed(2));
        map.setPaintProperty('grid-fault-shockwaves', 'circle-stroke-opacity', +opacity.toFixed(3));
      } catch (error) {
        // Ignore transient style errors.
      }
    }
  }

  function chaosAnimTick(now) {
    chaos.animRaf = 0;
    if (!map || !state.mapReady) return;
    const pulse = 0.5 + 0.5 * Math.sin(now / 230);
    try {
      if (map.getLayer('grid-fault-beacons')) {
        map.setPaintProperty('grid-fault-beacons', 'circle-radius', +(6.4 + 2.6 * pulse).toFixed(2));
        map.setPaintProperty('grid-fault-beacons', 'circle-opacity', +(0.82 + 0.18 * pulse).toFixed(3));
      }
      if (map.getLayer('grid-fault-beacons-ring')) {
        map.setPaintProperty('grid-fault-beacons-ring', 'circle-radius', +(16 + 10 * pulse).toFixed(2));
        map.setPaintProperty(
          'grid-fault-beacons-ring',
          'circle-stroke-opacity',
          +(0.74 - 0.48 * pulse).toFixed(3)
        );
      }
      if (map.getLayer('grid-mitigation-ring')) {
        map.setPaintProperty(
          'grid-mitigation-ring',
          'circle-stroke-opacity',
          +(0.72 + 0.24 * pulse).toFixed(3)
        );
        map.setPaintProperty(
          'grid-mitigation-ring',
          'circle-stroke-width',
          +(2.1 + 1.1 * pulse).toFixed(2)
        );
      }
      if (map.getLayer('grid-mitigation-tie-glow')) {
        map.setPaintProperty(
          'grid-mitigation-tie-glow',
          'line-opacity',
          +(0.26 + 0.22 * pulse).toFixed(3)
        );
      }
    } catch (error) {
      // Ignore transient style transition errors.
    }
    updateChaosShockwaves(now);
    if (chaos.beacons.length || chaos.shockwaves.length || chaos.mitigations.length) {
      chaos.animRaf = window.requestAnimationFrame(chaosAnimTick);
    }
  }

  function startChaosAnim() {
    if (!map || !state.mapReady) return;
    if (!chaos.beacons.length && !chaos.shockwaves.length && !chaos.mitigations.length) return;
    if (chaos.animRaf) {
      window.cancelAnimationFrame(chaos.animRaf);
      chaos.animRaf = 0;
    }
    chaosAnimTick(performance.now());
  }

  function chaosStaticSignature() {
    const nodes = Array.from(chaos.nodeStates.entries())
      .sort((a, b) => String(a[0]).localeCompare(String(b[0])))
      .map((x) => `${x[0]}:${x[1]}`)
      .join('|');
    const edges = Array.from(chaos.edgeStates.entries())
      .sort((a, b) => String(a[0]).localeCompare(String(b[0])))
      .map((x) => `${x[0]}:${x[1]}`)
      .join('|');
    return `${chaos.active ? '1' : '0'}::${nodes}::${edges}`;
  }

  function applyChaosDamage(payload, options) {
    const opts = options || {};
    if (!payload || typeof payload !== 'object') return { active: false };
    chaos.lastPayload = payload;
    chaos.active = Boolean(payload.active);
    chaos.nodeStates = new Map(Object.entries(payload.nodes || {}));
    chaos.edgeStates = new Map(Object.entries(payload.edges || {}));
    chaos.homeStates = new Map(Object.entries(payload.homes || {}));
    chaos.beacons = Array.isArray(payload.beacons)
      ? payload.beacons.filter((b) => b && Array.isArray(b.coordinates))
      : [];
    chaos.mitigations = Array.isArray(payload.mitigations)
      ? payload.mitigations.filter((m) => m && typeof m === 'object')
      : [];
    if (!chaos.active) {
      chaos.beacons = [];
      chaos.shockwaves = [];
      chaos.mitigations = [];
    } else if (opts.clearShockwaves) {
      chaos.shockwaves = [];
    }
    if (!opts.restyleOnly && Array.isArray(payload.shockwaves)) {
      const now = performance.now();
      payload.shockwaves.forEach((sw, idx) => {
        if (!sw || !Array.isArray(sw.coordinates)) return;
        const lng = Number(sw.coordinates[0]);
        const lat = Number(sw.coordinates[1]);
        if (!Number.isFinite(lng) || !Number.isFinite(lat)) return;
        chaos.shockwaves.push({
          id: sw.id || `SHOCK-${now}-${idx}`,
          coordinates: [lng, lat],
          mode: sw.mode || 'blackout',
          start: now,
          duration: 1400
        });
      });
      if (chaos.shockwaves.length > 24) chaos.shockwaves = chaos.shockwaves.slice(-24);
    } else if (opts.restyleOnly) {
      chaos.shockwaves = [];
    }
    if (!chaos.active) chaos.shockwaves = [];

    if (opts.restyleOnly) chaos.staticSig = '';
    updateChaosBeaconsSource();
    updateChaosMitigationsSource();
    updateChaosShockwaves(performance.now());
    const sig = chaosStaticSignature();
    if (sig !== chaos.staticSig) {
      restampChaosStaticSources();
      chaos.staticSig = sig;
    }
    restampDynamicChaosSources();
    flowAnim.sparkSampleDirty = true;
    if (map && state.mapReady) {
      try {
        setPulseData(performance.now() / 1000);
        if (state.layers.flow && state.layers.drops415) {
          updateHomeFlowSparks(performance.now() / 1000);
        }
      } catch (error) {
        // Ignore transient flow updates.
      }
    }
    startChaosAnim();
    if (map && typeof map.triggerRepaint === 'function') {
      try {
        map.triggerRepaint();
      } catch (error) {
        // Ignore repaint failures during style transitions.
      }
    }
    return {
      active: chaos.active,
      nodeCount: chaos.nodeStates.size,
      edgeCount: chaos.edgeStates.size,
      homeCount: chaos.homeStates.size,
      beaconCount: chaos.beacons.length,
      mitigationCount: chaos.mitigations.length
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
      syncFlowAnimations();
      if (connector) connector.forceRefresh();
      return;
    }

    ensureMarkerImages();

    if (map.getLayer('building-3d')) {
      map.setLayoutProperty('building-3d', 'visibility', 'none');
    }
    applyBaseSkinTuning();
    const palette = currentPalette();
    const static11Flow = {
      type: 'FeatureCollection',
      features: (dist.edges.features || []).filter(
        (feature) => String((feature.properties || {}).voltage) === '11'
      )
    };

    ensureSource('grid-isolation', { type: 'geojson', data: data.isolation, tolerance: 0.5 });
    ensureSource('grid-edges', {
      type: 'geojson',
      data: dist.edges,
      promoteId: 'id',
      tolerance: 0.4
    });
    ensureSource('grid-flow-11kv', { type: 'geojson', data: static11Flow, tolerance: 0.4 });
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
    ensureSource('grid-trace-comets-src', { type: 'geojson', data: EMPTY_FC });
    ensureSource('grid-flow', { type: 'geojson', data: buildPulseCollection(STATIC_PULSE_TIME) });
    ensureSource('grid-selection', { type: 'geojson', data: EMPTY_FC });
    ensureSource('grid-building-drops', { type: 'geojson', data: EMPTY_FC, tolerance: 0.3 });
    ensureSource('grid-home-flow-sparks', { type: 'geojson', data: EMPTY_FC, tolerance: 0.2 });
    ensureSource('grid-building-meters', { type: 'geojson', data: EMPTY_FC, tolerance: 0.3 });
    ensureSource('grid-street-415v-mains', { type: 'geojson', data: EMPTY_FC, tolerance: 0.3 });
    ensureSource('grid-street-dt-nodes', { type: 'geojson', data: EMPTY_FC, tolerance: 0.3 });
    ensureSource('grid-street-dt-3d', { type: 'geojson', data: EMPTY_FC, tolerance: 0.4 });
    ensureSource('grid-street-dt-spurs', { type: 'geojson', data: EMPTY_FC, tolerance: 0.4 });
    ensureSource('grid-fault-shockwaves', { type: 'geojson', data: EMPTY_FC, tolerance: 0.2 });
    ensureSource('grid-fault-beacons', { type: 'geojson', data: EMPTY_FC, tolerance: 0.1 });
    ensureSource('grid-mitigation-markers', { type: 'geojson', data: EMPTY_FC, tolerance: 0.1 });
    ensureSource('grid-mitigation-ties', { type: 'geojson', data: EMPTY_FC, tolerance: 0.2 });

    function addTop(layer) {
      map.addLayer(layer);
    }

    // 1. 3D buildings above base layers
    addTop(buildRealBuildingsLayer(palette));
    // 2-4. 415 V street mains + animated current pulses, still BELOW the isolation mask
    addTop(buildStreetMainsLayer(palette, true));
    addTop(buildStreetMainsLayer(palette, false));
    addTop(buildStreetFlowLayer(palette));
    // 5. 100% opaque isolation mask (borderless Chennai cutout)
    addTop(buildMaskFillLayer(palette));
    // 7-11. Live 415 V street mains, home drops, flowing drops + pulsing meters
    addTop(buildStreetMains415Layer(palette));
    addTop(buildBuildingDropsLayer(palette));
    addTop(buildBuildingDropsFlowLayer(palette));
    addTop(buildHomeFlowSparksLayer(palette));
    addTop(buildBuildingMetersHaloLayer(palette));
    addTop(buildBuildingMetersLayer(palette));
    // 12-14. 11 kV street DT spurs + urban mesh + Ward DTs
    addTop(buildStreetDtSpursLayer(palette));
    addTop(
      buildGridEdgeLayer('grid-11kv-feeders', '11', palette, {
        colorKey: 'line11',
        minzoom: 12.6,
        width: widthExpression([12.6, 0.75, 14.0, 1.15, 16.0, 1.7]),
        opacity: 0.8
      })
    );
    addTop(buildDtNodesLayer(palette));
    // 15-16. 33 kV primary feeders + FLISR backup ties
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
    // 17-19. 110 / 230 / 400 kV hierarchy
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
    // 20-21. 3D power structures + 3D street-level transformers
    addTop(buildPowerStructuresLayer(palette));
    addTop(buildStreetDt3dLayer(palette));
    // 22-23. Upstream trace highlight + active trace super-flow comets
    addTop(buildTraceLayer(palette));
    addTop(buildTraceCometsLayer(palette));
    // 24-28. Moving trunk comets + animated current pulse overlays
    addTop(buildFlowLayer(palette));
    addTop(buildFlowCometsLayer(palette));
    addTop(
      buildPulseEdgeLayer(
        'grid-flow-eht-pulse',
        [
          'all',
          ['in', ['get', 'voltage'], ['literal', ['400', '230']]],
          ['!=', ['get', 'kind'], 'tie']
        ],
        palette,
        palette.flowEht,
        widthExpression([10.8, 1.8, 13, 2.4, 15, 3.0]),
        0.88,
        DASH_PHASES.eht
      )
    );
    addTop(
      buildPulseEdgeLayer(
        'grid-flow-sub-pulse',
        [
          'all',
          ['in', ['get', 'voltage'], ['literal', ['110', '33']]],
          ['!=', ['get', 'kind'], 'tie']
        ],
        palette,
        palette.flowSub,
        widthExpression([10.8, 1.2, 13, 1.6, 15, 2.2]),
        0.86,
        DASH_PHASES.sub
      )
    );
    addTop(
      buildPulseEdgeLayer(
        'grid-flow-11kv-pulse',
        ['==', ['get', 'voltage'], '11'],
        palette,
        palette.flow11,
        widthExpression([12.6, 0.9, 14, 1.2, 16, 1.6]),
        0.9,
        DASH_PHASES.k11,
        'grid-flow-11kv'
      )
    );
    // 29-30. Selection halo + ring
    addTop(buildSelectionGlowLayer(palette));
    addTop(buildSelectionRingLayer(palette));
    // 31-32. Asset markers & labels
    addTop(buildAssetMarkersLayer(palette));
    addTop(buildAssetLabelsLayer(palette));
    // 33-35. Street transformer dots / labels + compact badges (icons placed first)
    addTop(buildStreetDtDotsLayer(palette));
    addTop(buildStreetDtLabelsLayer(palette));
    addTop(buildStreetDtMarkersLayer(palette));
    // 35. FLISR tie badges
    addTop(buildTieLabelsLayer());
    // 36-38. Chaos fault shockwaves + pulsing fault beacons (strictly top-most)
    addTop(buildFaultShockwaveLayer());
    addTop(buildFaultBeaconRingLayer());
    addTop(buildFaultBeaconLayer());
    // 39-43. Operator-approved mitigation overlays (emerald FLISR / relief, amber NTL)
    addTop(buildMitigationTieGlowLayer());
    addTop(buildMitigationTieLayer());
    addTop(buildMitigationHaloLayer());
    addTop(buildMitigationRingLayer());
    addTop(buildMitigationLabelLayer());
    addTop(buildMitigationTieBadgeLayer());

    flowAnim.sparksPopulated = false;
    flowAnim.sparkSample = [];
    flowAnim.sparkSampleDirty = true;
    flowAnim.lastSpark = -Infinity;
    state.styleReady = true;
    applyLayerVisibility();
    restoreSelectionVisuals();
    applyFlowDashStep(0);
    syncFlowAnimations();
    if (chaos.lastPayload) {
      applyChaosDamage(chaos.lastPayload, { restyleOnly: true });
    }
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
    const flow = state.layers.flow;
    const drops = state.layers.drops415;
    if (flowChevrons.length) {
      const playState = flow ? 'running' : 'paused';
      flowChevrons.forEach((chevron) => {
        chevron.style.animationPlayState = playState;
      });
    }
    setVisibility('3d-city-buildings', state.layers.buildings);
    setVisibility('chennai-isolation-mask', state.layers.mask);
    setVisibility('grid-415v-street-mains', drops);
    setVisibility('grid-415v-street-mains-glow', drops && state.theme === 'night');
    setVisibility('grid-415v-flow-pulse', drops && flow);
    setVisibility('grid-street-415v-mains', drops);
    setVisibility('grid-building-drops', drops);
    setVisibility('grid-building-drops-flow', drops && flow);
    setVisibility('grid-home-flow-sparks', drops && flow);
    setVisibility('grid-building-meters-halo', drops && flow);
    setVisibility('grid-building-meters', drops);
    setVisibility('grid-street-dt-spurs', drops);
    setVisibility('grid-street-dt-3d', drops);
    setVisibility('grid-street-dt-dots', drops);
    setVisibility('grid-street-dt-markers', drops);
    setVisibility('grid-street-dt-labels', drops);
    setVisibility('grid-11kv-feeders', state.layers.mesh11);
    setVisibility('grid-dt-nodes', state.layers.mesh11);
    setVisibility('grid-33kv-feeders', state.layers.feeders33);
    setVisibility('grid-flisr-ties', state.layers.ties);
    setVisibility('grid-tie-labels', state.layers.ties);
    setVisibility('grid-110kv-ring', state.layers.ring110);
    setVisibility('grid-230kv-trunks', state.layers.eht);
    setVisibility('grid-400kv-backbone', state.layers.eht);
    setVisibility('grid-animated-flow', flow && flowLayersVisible());
    setVisibility('grid-flow-comets', flow && flowLayersVisible());
    setVisibility('grid-flow-eht-pulse', flow && state.layers.eht);
    setVisibility(
      'grid-flow-sub-pulse',
      flow && (state.layers.ring110 || state.layers.feeders33)
    );
    setVisibility('grid-flow-11kv-pulse', flow && state.layers.mesh11);
    setVisibility('grid-trace-highlight', true);
    setVisibility('grid-trace-comets', flow);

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
    if (connector) connector.setEnabled(drops);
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
    syncFlowAnimations();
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
      syncFlowAnimations();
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
    const asset = assetId ? assetById.get(assetId) || topology.getNode(assetId) : null;
    const coordinates =
      asset && Array.isArray(asset.coordinates)
        ? asset.coordinates
        : asset && Number.isFinite(asset.lng) && Number.isFinite(asset.lat)
          ? [asset.lng, asset.lat]
          : null;
    if (coordinates) setSelectionPoint(coordinates);
    else if (!state.selectedBuildingId) setSelectionPoint(null);
  }

  function restoreSelectionVisuals() {
    if (selectedContext) {
      if (Array.isArray(selectedContext.coordinates)) {
        setSelectionPoint(selectedContext.coordinates);
      }
      if (selectedContext.traceCollection) {
        setTraceSource(selectedContext.traceCollection, selectedContext.routeFeatures);
      }
      return;
    }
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

  function buildRouteFromFeatures(features) {
    const list = Array.isArray(features) ? features.slice() : [];
    const drops = [];
    const mains = [];
    const upstream = [];
    list.forEach((feature) => {
      const props = feature.properties || {};
      const geom = feature.geometry;
      if (!geom || geom.type !== 'LineString' || !Array.isArray(geom.coordinates)) return;
      const kind = String(props.kind || '');
      if (kind === 'building_drop') drops.push(feature);
      else if (kind === 'street_415v_main') mains.push(feature);
      else upstream.push(feature);
    });
    upstream.reverse();
    const ordered = [...upstream, ...mains, ...drops];
    const points = [];
    ordered.forEach((feature) => {
      feature.geometry.coordinates.forEach((pt) => {
        const last = points[points.length - 1];
        if (!last || Math.abs(last[0] - pt[0]) > 1e-8 || Math.abs(last[1] - pt[1]) > 1e-8) {
          points.push([pt[0], pt[1]]);
        }
      });
    });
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
    return { points, segmentLengths, totalMeters };
  }

  function updateTraceComets(timeSeconds) {
    const source = map && map.getSource('grid-trace-comets-src');
    if (!source) return;
    const route = state.traceRouteData;
    if (!route || route.totalMeters < 1) {
      if (state.traceCometsDrawn) {
        source.setData(EMPTY_FC);
        state.traceCometsDrawn = false;
      }
      return;
    }
    const count = Math.min(9, Math.max(3, Math.round(route.totalMeters / 900) + 3));
    const features = [];
    for (let i = 0; i < count; i += 1) {
      const phase = (((timeSeconds / 3.4 + i / count) % 1) + 1) % 1;
      const position = pointAtDistance(route, phase * route.totalMeters);
      features.push({
        type: 'Feature',
        properties: {
          id: `trace-comet-${i}`,
          index: i,
          voltage: 'trace'
        },
        geometry: {
          type: 'Point',
          coordinates: [Math.round(position[0] * 1e6) / 1e6, Math.round(position[1] * 1e6) / 1e6]
        }
      });
    }
    source.setData({ type: 'FeatureCollection', features });
    state.traceCometsDrawn = true;
  }

  function setTraceSource(featureCollection, routeFeatures) {
    const source = map && map.getSource('grid-trace');
    if (source) source.setData(featureCollection || EMPTY_FC);
    const routeList =
      routeFeatures || (featureCollection && featureCollection.features) || [];
    state.traceRouteData = buildRouteFromFeatures(routeList);
    updateTraceComets(performance.now() / 1000);
  }

  function clearTraceVisuals() {
    setTraceSource(EMPTY_FC, []);
    const cometSource = map && map.getSource('grid-trace-comets-src');
    if (cometSource) cometSource.setData(EMPTY_FC);
    state.traceCometsDrawn = false;
    state.traceRouteData = null;
    state.tracedNodeId = null;
    state.tracedBuildingId = null;
    state.lastTrace = null;
  }

  function traceUpstream(nodeId) {
    if (!nodeId) return null;
    const trace = topology.traceUpstream(nodeId);
    if (!trace) return null;
    setTraceSource(trace.segments, trace.segments.features);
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
      hopsDetail: trace.hops,
      traceType: trace.traceType || 'static',
      lengthM: trace.lengthM || 0
    };
    emit('trace', { ...result });
    return result;
  }

  function hasActiveSelection() {
    return Boolean(
      selectedContext ||
        state.selectedAssetId ||
        state.selectedBuildingId ||
        state.tracedNodeId ||
        state.tracedBuildingId ||
        state.lastTrace
    );
  }

  function closeTelemetryPanel() {
    const telemetry = window.GRIDMIND_TELEMETRY;
    if (telemetry && typeof telemetry.close === 'function') {
      try {
        telemetry.close();
      } catch (error) {
        console.warn('[GRIDMIND] telemetry close failed', error);
      }
    }
    const chaosApi = window.GRIDMIND_CHAOS;
    if (chaosApi && typeof chaosApi.closeDock === 'function') {
      try {
        chaosApi.closeDock();
      } catch (error) {
        console.warn('[GRIDMIND] destruction dock close failed', error);
      }
    }
  }

  function openTelemetryForSelection() {
    const selection = getSelectedAsset();
    if (window.innerWidth <= MOBILE_BREAKPOINT && !state.sidebarCollapsed) {
      setSidebarCollapsed(true, { manageFocus: false });
    }
    const telemetry = window.GRIDMIND_TELEMETRY;
    if (telemetry && typeof telemetry.open === 'function' && selection) {
      try {
        telemetry.open(selection);
      } catch (error) {
        console.warn('[GRIDMIND] telemetry open failed', error);
      }
    }
    const chaosApi = window.GRIDMIND_CHAOS;
    if (chaosApi && typeof chaosApi.openForSelection === 'function' && selection) {
      try {
        chaosApi.openForSelection(selection);
      } catch (error) {
        console.warn('[GRIDMIND] destruction dock open failed', error);
      }
    }
  }

  function clearTrace(options) {
    clearTraceVisuals();
    selectedContext = null;
    state.selectedAssetId = null;
    state.selectedBuildingId = null;
    applySelectionVisuals(null);
    setSelectionPoint(null);
    restoreDefaultMaxBounds();
    closeTelemetryPanel();
    if (options && options.closePopup) emit('popupclose', {});
    else emit('traceclear', {});
    return true;
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Production-to-Home 7-stage pipeline & inspector cards
  // ───────────────────────────────────────────────────────────────────────────
  function chainRoleLabel(node) {
    if (!node) return 'Grid Asset';
    switch (node.kind) {
      case 'ward_dt':
        return 'Ward Master Distribution Transformer';
      case 'street_dt':
        return 'Local Street Distribution Transformer';
      case 'distribution_33':
        return '33/11 kV Primary Yard';
      case 'substation_110':
        return '110 kV Sub-Transmission Hub';
      case 'substation_230':
        return '230 kV Bulk Metro Hub';
      case 'substation_400':
        return '400 kV EHT Backbone Substation';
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

  function stageForAsset(node) {
    if (!node) return 0;
    if (node.kind === 'power_plant' || node.kind === 'eht_gate') {
      if (node.id === 'GM-PL-03') return 4;
      if (node.id === 'GM-PL-04') return 3;
      return 1;
    }
    if (node.kind === 'substation_400') return 2;
    if (node.kind === 'substation_230') return 3;
    if (node.kind === 'substation_110') return 4;
    if (node.kind === 'distribution_33') return 5;
    if (node.kind === 'street_dt' || node.kind === 'ward_dt') return 6;
    return 0;
  }

  function buildJourneyModel(subject, trace) {
    const isBuilding = Boolean(
      subject && (subject.kind === 'building' || subject.classification || subject.buildingKey)
    );
    const chainNodes = trace && Array.isArray(trace.chainNodes) ? trace.chainNodes : [];
    function fromChain(predicate) {
      for (let i = 0; i < chainNodes.length; i += 1) {
        if (predicate(chainNodes[i])) return chainNodes[i];
      }
      return null;
    }
    function nodeById(id) {
      if (!id) return null;
      return topology.getNode(id);
    }
    const clickedNode = !isBuilding && subject ? topology.getNode(subject.id) || subject : null;
    const rootId = trace && trace.rootId ? trace.rootId : null;
    const plantNode =
      (rootId && nodeById(rootId)) ||
      fromChain((n) => n.kind === 'power_plant' || n.kind === 'eht_gate') ||
      (clickedNode && ['power_plant', 'eht_gate'].includes(clickedNode.kind) && clickedNode.id !== 'GM-PL-03' && clickedNode.id !== 'GM-PL-04' ? clickedNode : null);
    const node400 =
      fromChain((n) => n.kind === 'substation_400') ||
      (clickedNode && clickedNode.kind === 'substation_400' ? clickedNode : null);
    const node230 =
      fromChain((n) => n.kind === 'substation_230' || n.id === 'GM-PL-04') ||
      (clickedNode && (clickedNode.kind === 'substation_230' || clickedNode.id === 'GM-PL-04') ? clickedNode : null);
    const node110 =
      fromChain((n) => n.kind === 'substation_110' || n.id === 'GM-PL-03') ||
      (clickedNode && (clickedNode.kind === 'substation_110' || clickedNode.id === 'GM-PL-03') ? clickedNode : null);
    const node33 =
      fromChain((n) => n.kind === 'distribution_33') ||
      (clickedNode && clickedNode.kind === 'distribution_33' ? clickedNode : null);
    let streetDtNode = null;
    let wardMasterNode = null;
    if (isBuilding) {
      streetDtNode = nodeById(subject.streetDtId);
      wardMasterNode = nodeById(subject.wardMasterDtId);
    } else if (clickedNode && clickedNode.kind === 'street_dt') {
      streetDtNode = clickedNode;
      wardMasterNode = nodeById(clickedNode.parentId);
    } else if (clickedNode) {
      const streetDts = connector.getStreetDts();
      for (let i = 0; i < streetDts.length; i += 1) {
        const rec = streetDts[i];
        const recTrace = topology.traceUpstream(rec.id);
        if (recTrace && recTrace.chain.includes(clickedNode.id)) {
          streetDtNode = topology.getNode(rec.id);
          wardMasterNode = nodeById(rec.parentId);
          break;
        }
      }
    }
    const localTransformer = streetDtNode || wardMasterNode;
    const stages = [];
    const addStage = (index, label, stage) => {
      stages.push({
        index,
        label,
        name: stage.name || 'Downstream of this asset',
        meta: stage.meta || '',
        coordinates: stage.coordinates || null,
        zoom: stage.zoom || 15,
        clickable: Boolean(stage.coordinates),
        current: Boolean(stage.current),
        node: stage.node || null
      });
    };
    const plantZoom = 14.2;
    addStage(1, 'PRODUCED AT', {
      name: plantNode ? plantNode.name : 'Power Plant',
      meta: plantNode
        ? `${plantNode.kindLabel || plantNode.role || 'Generation'} · ${plantNode.capacity || ''}${plantNode.operator ? ' · ' + plantNode.operator : ''}`
        : '',
      coordinates: plantNode ? plantNode.coordinates : null,
      zoom: plantZoom,
      current: !isBuilding && stageForAsset(clickedNode) === 1,
      node: plantNode
    });
    const substationMeta = (node) =>
      node
        ? [node.voltage, node.capacity, node.zoneName].filter(Boolean).join(' · ')
        : '';
    addStage(2, '400 kV EHT BACKBONE', {
      name: node400 ? node400.name : 'Downstream 400 kV EHT backbone',
      meta: substationMeta(node400),
      coordinates: node400 ? node400.coordinates : null,
      zoom: 14.4,
      current: !isBuilding && stageForAsset(clickedNode) === 2,
      node: node400
    });
    addStage(3, '230 kV BULK RING', {
      name: node230 ? node230.name : 'Downstream 230 kV bulk ring',
      meta: substationMeta(node230),
      coordinates: node230 ? node230.coordinates : null,
      zoom: 14.4,
      current: !isBuilding && stageForAsset(clickedNode) === 3,
      node: node230
    });
    addStage(4, '110 kV SUB-TRANSMISSION', {
      name: node110 ? node110.name : 'Downstream 110 kV sub-transmission',
      meta: substationMeta(node110),
      coordinates: node110 ? node110.coordinates : null,
      zoom: 14.6,
      current: !isBuilding && stageForAsset(clickedNode) === 4,
      node: node110
    });
    addStage(5, '33/11 kV PRIMARY YARD', {
      name: node33 ? node33.name : 'Downstream 33/11 kV primary yard',
      meta: substationMeta(node33),
      coordinates: node33 ? node33.coordinates : null,
      zoom: 15.0,
      current: !isBuilding && stageForAsset(clickedNode) === 5,
      node: node33
    });
    let streetMeta = '';
    if (isBuilding) {
      if (streetDtNode) {
        streetMeta = `${streetDtNode.id} · ${streetDtNode.kva} kVA · Load ${streetDtNode.loadPct}% · ${subject.streetDtDistanceM !== null && subject.streetDtDistanceM !== undefined ? subject.streetDtDistanceM + ' m to home' : streetDtNode.spurLengthM + ' m spur'}`;
        if (subject.wardMasterDtId) {
          streetMeta += ` · fed via ${subject.wardMasterDtId}`;
        }
      } else if (wardMasterNode) {
        streetMeta = `${wardMasterNode.id} · Ward Master DT · ${wardMasterNode.capacity || ''}${subject.dtDistanceM ? ' · ' + subject.dtDistanceM + ' m to home' : ''}`;
      }
    } else if (localTransformer) {
      streetMeta = `${localTransformer.id} · ${localTransformer.kva || localTransformer.kva === 0 ? localTransformer.kva + ' kVA' : localTransformer.capacity || ''}${localTransformer.loadPct ? ' · Load ' + localTransformer.loadPct + '%' : ''}${localTransformer.connectedHomes ? ' · ' + localTransformer.connectedHomes + ' homes' : ''}`;
    }
    addStage(6, 'LOCAL STREET TRANSFORMER (11 kV → 415 V)', {
      name: localTransformer
        ? localTransformer.kind === 'street_dt'
          ? `${localTransformer.name} (${localTransformer.id})`
          : localTransformer.name
        : isBuilding
          ? 'Local Street DT'
          : 'Downstream street transformer',
      meta: streetMeta,
      coordinates: localTransformer ? localTransformer.coordinates : null,
      zoom: 16.4,
      current: !isBuilding && stageForAsset(clickedNode) === 6,
      node: localTransformer
    });
    if (isBuilding) {
      addStage(7, 'DESTINATION (415 V SERVICE)', {
        name: `${subject.id} · ${subject.classification}`,
        meta: `${subject.loadKw} kW · ${subject.meterStatus} · ${subject.connection || '415 V service'}`,
        coordinates: subject.coordinates,
        zoom: 16.4,
        current: true
      });
    } else if (clickedNode && (clickedNode.kind === 'street_dt' || clickedNode.kind === 'ward_dt')) {
      const homes = connector.getBuildingsForStreetDt(clickedNode.id);
      const sample = homes.length ? homes[0] : null;
      addStage(7, 'DESTINATION (415 V SERVICE)', {
        name: sample
          ? `${sample.id} · ${sample.classification}`
          : `${clickedNode.connectedHomes || homes.length} downstream homes`,
        meta: sample
          ? `${sample.loadKw} kW · ${sample.meterStatus} · served by ${clickedNode.id}`
          : `Load ${clickedNode.loadPct || '—'}% · ${homes.length} wired in view`,
        coordinates: sample ? sample.coordinates : clickedNode.coordinates,
        zoom: 16.4,
        current: false
      });
    } else {
      const streetDts = connector.getStreetDts();
      let homesCount = 0;
      let streetCount = 0;
      let sample = null;
      for (let i = 0; i < streetDts.length; i += 1) {
        const rec = streetDts[i];
        const t = topology.traceUpstream(rec.id);
        if (!t || !clickedNode || !t.chain.includes(clickedNode.id)) continue;
        streetCount += 1;
        const homes = connector.getBuildingsForStreetDt(rec.id);
        homesCount += homes.length;
        if (!sample && homes.length) sample = homes[0];
      }
      addStage(7, 'DESTINATION (415 V SERVICE)', {
        name: sample
          ? `${sample.id} · ${sample.classification}`
          : `${homesCount} downstream 415 V homes`,
        meta: `${streetCount} Street DTs in view · ${homesCount} wired homes · 415 V service`,
        coordinates: sample ? sample.coordinates : clickedNode ? clickedNode.coordinates : null,
        zoom: 16.4,
        current: !isBuilding && stageForAsset(clickedNode) === 7
      });
    }
    const destination = stages[6] || null;
    let homeTarget = null;
    if (isBuilding) {
      homeTarget = { coordinates: subject.coordinates, zoom: 16.4 };
    } else if (destination && destination.clickable && destination.coordinates) {
      homeTarget = { coordinates: destination.coordinates, zoom: 16.4 };
    }
    return { stages, trace: trace || null, homeTarget };
  }

  function expandJourneyMaxBounds(minLng, minLat, maxLng, maxLat) {
    if (!map) return;
    const marginLng = Math.max(0.5, (maxLng - minLng) * 2);
    const marginLat = Math.max(0.5, (maxLat - minLat) * 2);
    try {
      map.setMaxBounds([
        [minLng - marginLng, minLat - marginLat],
        [maxLng + marginLng, maxLat + marginLat]
      ]);
    } catch (error) {
      // Max-bounds relaxation is best-effort.
    }
  }

  function restoreDefaultMaxBounds() {
    if (!map) return;
    try {
      map.setMaxBounds(CAMERA.maxBounds);
    } catch (error) {
      // Max-bounds restore is best-effort.
    }
  }

  function closePopup() {
    return clearTrace({ closePopup: true });
  }

  function normaliseAsset(asset) {
    if (!asset) return null;
    const coords =
      asset.coordinates && asset.coordinates.length === 2
        ? asset.coordinates
        : [asset.lng, asset.lat];
    return {
      ...asset,
      id: String(asset.id || asset.assetId),
      coordinates: coords,
      lng: coords[0],
      lat: coords[1]
    };
  }

  function summariseTrace(trace, requestedId) {
    if (!trace) return null;
    return {
      nodeId: trace.nodeId || requestedId,
      requestedId,
      hops: trace.hopsCount !== undefined ? trace.hopsCount : Math.max(0, (trace.chain ? trace.chain.length : 1) - 1),
      segments: trace.segments && Array.isArray(trace.segments.features) ? trace.segments.features.length : 0,
      chain: Array.isArray(trace.chain) ? trace.chain.slice() : [],
      chainNodes: Array.isArray(trace.chainNodes) ? trace.chainNodes : [],
      rootId: trace.rootId || '',
      rootName: trace.rootName || '',
      reachesBulk400kV: Boolean(trace.reachesBulk400kV),
      hopsDetail: Array.isArray(trace.hops) ? trace.hops : [],
      traceType: trace.traceType || 'static',
      lengthM: trace.lengthM || 0
    };
  }

  function openAssetPopup(rawAsset) {
    if (!rawAsset || !map) return;
    const asset = normaliseAsset(rawAsset);
    closePopup();
    state.selectedAssetId = asset.id;
    applySelectionVisuals(asset.id);
    let traceResult = null;
    let rawTrace = null;
    let traceCollection = null;
    let routeFeatures = null;
    let traceFeatures = [];
    const node =
      topology.getNode(asset.id) ||
      (topology.streetDts && topology.streetDts.get(asset.id)) ||
      null;
    if (node && node.kind === 'street_dt') {
      const trace = topology.traceUpstream(asset.id);
      if (trace) {
        const feed = connector.getStreetDtFeed(asset.id);
        const lineFeatures = trace.segments.features.slice();
        const feedFeatures =
          feed && feed.features && Array.isArray(feed.features.features)
            ? feed.features.features
            : [];
        feedFeatures.forEach((feature) => {
          if (feature.geometry && feature.geometry.type === 'LineString') {
            lineFeatures.push(feature);
          }
        });
        traceCollection = {
          type: 'FeatureCollection',
          features: lineFeatures
        };
        routeFeatures = trace.segments.features;
        traceFeatures = routeFeatures.slice();
        setTraceSource(traceCollection, routeFeatures);
        state.tracedNodeId = trace.nodeId;
        state.tracedBuildingId = null;
        state.lastTrace = trace;
        rawTrace = trace;
        traceResult = {
          ...summariseTrace(trace, asset.id),
          servedHomes: feed && Array.isArray(feed.homes) ? feed.homes.length : 0
        };
        emit('trace', { ...traceResult });
      }
    } else if (topology.nodes.has(asset.id) || topology.ties.has(asset.id)) {
      traceResult = traceUpstream(asset.id);
      rawTrace = state.lastTrace;
      if (rawTrace) {
        traceCollection = rawTrace.segments;
        routeFeatures = rawTrace.segments.features;
        traceFeatures = routeFeatures.slice();
      }
    }
    const model = buildJourneyModel(asset, rawTrace);
    const traceWithStages = traceResult
      ? {
          ...traceResult,
          stages: model ? model.stages : [],
          journey: model,
          homeTarget: model ? model.homeTarget : null
        }
      : model
        ? {
            requestedId: asset.id,
            stages: model.stages,
            journey: model,
            homeTarget: model.homeTarget
          }
        : null;
    selectedContext = {
      type: 'asset',
      id: asset.id,
      asset,
      building: null,
      coordinates: asset.coordinates,
      trace: traceWithStages,
      journey: model,
      rawTrace,
      traceFeatures,
      traceCollection,
      routeFeatures
    };
    openTelemetryForSelection();
    emit('assetselect', { assetId: asset.id, asset, trace: traceWithStages });
  }

  function openBuildingPopup(info) {
    if (!info || !map) return;
    const enriched = info.trace ? info : connector.getBuildingInfoById(info.id) || info;
    closePopup();
    state.selectedBuildingId = enriched.id;
    state.tracedBuildingId = enriched.id;
    state.tracedNodeId = enriched.dtId || null;
    setSelectionPoint(enriched.coordinates);
    const traceFC = connector.getBuildingTrace(enriched);
    const routeFeatures = Array.isArray(traceFC.features) ? traceFC.features : [];
    setTraceSource(traceFC, routeFeatures);
    const rawTrace =
      enriched.trace ||
      (enriched.dtId ? topology.traceUpstream(enriched.dtId) : null);
    state.lastTrace = rawTrace;
    const model = buildJourneyModel(enriched, rawTrace);
    const baseTrace = summariseTrace(rawTrace, enriched.id) || {
      nodeId: enriched.dtId || enriched.id,
      requestedId: enriched.id
    };
    const traceWithStages = {
      ...baseTrace,
      stages: model ? model.stages : [],
      journey: model,
      homeTarget: model ? model.homeTarget : null
    };
    selectedContext = {
      type: 'building',
      id: enriched.id,
      asset: null,
      building: enriched,
      coordinates: enriched.coordinates,
      trace: traceWithStages,
      journey: model,
      rawTrace,
      traceFeatures: routeFeatures.slice(),
      traceCollection: traceFC,
      routeFeatures
    };
    openTelemetryForSelection();
    emit('buildingselect', {
      buildingId: enriched.id,
      building: enriched,
      trace: traceWithStages
    });
  }

  function getSelectedAsset() {
    if (!selectedContext) return null;
    const model = selectedContext.journey || null;
    const stages = model && Array.isArray(model.stages) ? model.stages.slice() : [];
    const traceBase = selectedContext.trace
      ? { ...selectedContext.trace }
      : {};
    const trace = {
      ...traceBase,
      stages,
      journey: model,
      homeTarget: model ? model.homeTarget : null
    };
    return {
      type: selectedContext.type,
      id: selectedContext.id,
      assetId: selectedContext.asset ? selectedContext.asset.id : null,
      buildingId: selectedContext.building ? selectedContext.building.id : null,
      nodeId: trace.nodeId || null,
      asset: selectedContext.asset || null,
      building: selectedContext.building || null,
      subject: selectedContext.building || selectedContext.asset || null,
      coordinates: Array.isArray(selectedContext.coordinates)
        ? selectedContext.coordinates.slice()
        : null,
      trace,
      traceResult: trace,
      journey: model,
      stages,
      homeTarget: model ? model.homeTarget : null,
      selectedAssetId: state.selectedAssetId,
      selectedBuildingId: state.selectedBuildingId
    };
  }

  function queryAssetAt(point) {
    if (!map) return null;
    const layers = [
      'grid-tie-labels',
      'grid-street-dt-dots',
      'grid-street-dt-markers',
      'grid-street-dt-labels',
      'grid-street-dt-3d',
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
      const asset = assetById.get(id) || topology.getNode(id);
      if (asset) return normaliseAsset(asset);
    }
    return null;
  }

  function queryNearbyStreetDtAt(point) {
    if (!map || !point) return null;
    const zoom = map.getZoom();
    if (zoom < 14.2) return null;
    const records = connector.getStreetDts();
    if (!records || !records.length) return null;
    const hitRadius = zoom >= 16 ? 10 : 6;
    let best = null;
    let bestDistance = hitRadius;
    for (let i = 0; i < records.length; i += 1) {
      const rec = records[i];
      const projected = map.project([rec.lng, rec.lat]);
      const distance = Math.hypot(projected.x - point.x, projected.y - point.y);
      if (distance <= bestDistance) {
        bestDistance = distance;
        best = rec;
      }
    }
    if (!best) return null;
    const node = topology.getNode(best.id) || best;
    return normaliseAsset(node);
  }

  function flyToPowerJourney(assetOrBuildingId) {
    if (!map) return null;
    const rawId = assetOrBuildingId || state.selectedBuildingId || state.selectedAssetId;
    if (!rawId) return null;
    const id = String(rawId);
    let buildingInfo = connector.getBuildingInfoById(id);
    if (!buildingInfo) {
      const listed = connector
        .getBuildings()
        .find((item) => item.id === id || item.buildingId === id);
      if (listed) {
        buildingInfo =
          connector.getBuildingInfoById(listed.id) ||
          connector.getBuildingInfoById(listed.buildingId) ||
          listed;
      }
    }
    if (
      !buildingInfo &&
      selectedContext &&
      selectedContext.building &&
      (selectedContext.building.id === id || selectedContext.building.buildingId === id)
    ) {
      buildingInfo = selectedContext.building;
    }
    let asset = null;
    let traceFeatures = [];
    let journeyTrace = null;
    if (buildingInfo) {
      if (state.selectedBuildingId !== buildingInfo.id || !selectedContext) {
        openBuildingPopup(buildingInfo);
      } else {
        const traceFC = connector.getBuildingTrace(buildingInfo);
        setTraceSource(traceFC, traceFC.features);
        if (selectedContext) {
          selectedContext.traceCollection = traceFC;
          selectedContext.routeFeatures = traceFC.features;
        }
      }
      traceFeatures = connector.getBuildingTrace(buildingInfo).features.slice();
      journeyTrace =
        buildingInfo.trace ||
        (buildingInfo.dtId ? topology.traceUpstream(buildingInfo.dtId) : null) ||
        (selectedContext && selectedContext.rawTrace) ||
        null;
    } else {
      asset =
        assetById.get(id) ||
        normaliseAsset(topology.getNode(id)) ||
        (selectedContext && selectedContext.asset && selectedContext.asset.id === id
          ? selectedContext.asset
          : null);
      if (!asset) return null;
      if (state.selectedAssetId !== id || !selectedContext) {
        openAssetPopup(asset);
      } else if (selectedContext.traceCollection) {
        setTraceSource(selectedContext.traceCollection, selectedContext.routeFeatures);
        traceFeatures = (selectedContext.routeFeatures || selectedContext.traceCollection.features || []).slice();
      }
      const trace = topology.traceUpstream(id) || (selectedContext && selectedContext.rawTrace) || null;
      if (trace) {
        if (!traceFeatures.length && trace.segments && Array.isArray(trace.segments.features)) {
          traceFeatures = trace.segments.features.slice();
        }
        journeyTrace = trace;
      }
    }
    let minLng = Infinity;
    let minLat = Infinity;
    let maxLng = -Infinity;
    let maxLat = -Infinity;
    const includePoint = (pt) => {
      if (!pt || !Number.isFinite(pt[0]) || !Number.isFinite(pt[1])) return;
      if (pt[0] < minLng) minLng = pt[0];
      if (pt[0] > maxLng) maxLng = pt[0];
      if (pt[1] < minLat) minLat = pt[1];
      if (pt[1] > maxLat) maxLat = pt[1];
    };
    const includeLine = (line) => {
      if (!Array.isArray(line)) return;
      line.forEach(includePoint);
    };
    traceFeatures.forEach((feature) => {
      const geom = feature && feature.geometry;
      if (!geom) return;
      if (geom.type === 'LineString') includeLine(geom.coordinates);
      else if (geom.type === 'MultiLineString') {
        (geom.coordinates || []).forEach(includeLine);
      } else if (geom.type === 'Point') includePoint(geom.coordinates);
    });
    const chainNodes =
      journeyTrace && Array.isArray(journeyTrace.chainNodes) ? journeyTrace.chainNodes : [];
    chainNodes.forEach((node) => {
      if (!node) return;
      if (Array.isArray(node.coordinates)) includePoint(node.coordinates);
      else if (Number.isFinite(node.lng) && Number.isFinite(node.lat)) {
        includePoint([node.lng, node.lat]);
      }
    });
    const rootId = journeyTrace && journeyTrace.rootId ? journeyTrace.rootId : null;
    if (rootId) {
      const rootNode = topology.getNode(rootId);
      if (rootNode) {
        includePoint(
          Array.isArray(rootNode.coordinates)
            ? rootNode.coordinates
            : [rootNode.lng, rootNode.lat]
        );
      }
    }
    const fallbackCoord = buildingInfo
      ? buildingInfo.coordinates
      : asset && asset.coordinates
        ? asset.coordinates
        : null;
    includePoint(fallbackCoord);
    if (!Number.isFinite(minLng)) return null;
    const narrow = window.innerWidth <= MOBILE_BREAKPOINT;
    const pad = liveMapPadding();
    expandJourneyMaxBounds(minLng, minLat, maxLng, maxLat);
    const span = Math.max(maxLng - minLng, maxLat - minLat);
    state.journeyFitting = true;
    if (typeof map.setPadding === 'function') map.setPadding(pad);
    if (span < 0.00012) {
      const camera = {
        center: [(minLng + maxLng) / 2, (minLat + maxLat) / 2],
        zoom: 14.4,
        pitch: 48,
        bearing: narrow ? 0 : -12,
        padding: pad,
        essential: true
      };
      if (reduceMotion.matches) map.jumpTo(camera);
      else map.flyTo({ ...camera, duration: 1500 });
    } else {
      const bounds = [
        [minLng, minLat],
        [maxLng, maxLat]
      ];
      try {
        map.fitBounds(bounds, {
          padding: { top: 0, right: 0, bottom: 0, left: 0 },
          maxZoom: 14.6,
          duration: 1800,
          pitch: 46,
          bearing: -12,
          essential: true
        });
      } catch (error) {
        map.fitBounds(bounds, {
          padding: { top: 0, right: 0, bottom: 0, left: 0 },
          maxZoom: 14.6,
          duration: 1600
        });
      }
    }
    state.journeyFitting = false;
    const result = {
      ok: true,
      id,
      buildingId: buildingInfo ? buildingInfo.id : null,
      assetId: asset ? asset.id : null,
      segments: traceFeatures.length,
      bounds: [
        [minLng, minLat],
        [maxLng, maxLat]
      ]
    };
    emit('journeyfly', result);
    return result;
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

  function telemetryPanelWidth() {
    const panel = document.getElementById('telemetryPanel');
    if (!panel) return Math.min(520, Math.max(420, window.innerWidth * 0.3));
    const rect = panel.getBoundingClientRect();
    if (rect && rect.width > 0) return rect.width;
    return Math.min(520, Math.max(420, panel.offsetWidth || window.innerWidth * 0.3));
  }

  function telemetryPanelOpen() {
    const telemetry = window.GRIDMIND_TELEMETRY;
    const bodyOpen = Boolean(document.body && document.body.classList.contains('telemetry-open'));
    const apiOpen = Boolean(
      telemetry && typeof telemetry.isOpen === 'function' && telemetry.isOpen()
    );
    return bodyOpen || apiOpen;
  }

  function desktopTelemetryOpen() {
    if (window.innerWidth <= MOBILE_BREAKPOINT) return false;
    return telemetryPanelOpen();
  }

  function liveMapPadding() {
    if (window.innerWidth <= MOBILE_BREAKPOINT) {
      return { top: 48, bottom: 48, left: 24, right: 24 };
    }
    const left = state.sidebarCollapsed ? 48 : 270;
    if (desktopTelemetryOpen()) {
      return { top: 64, right: telemetryPanelWidth() + 24, bottom: 132, left };
    }
    return { top: 64, right: 48, bottom: 48, left };
  }

  function syncTelemetryPadding(openOverride) {
    if (!map) return null;
    const narrow = window.innerWidth <= MOBILE_BREAKPOINT;
    const left = state.sidebarCollapsed ? 48 : 270;
    const open = typeof openOverride === 'boolean' ? openOverride : desktopTelemetryOpen();
    let padding;
    if (narrow) {
      padding = { top: 48, bottom: 48, left: 24, right: 24 };
    } else if (open) {
      padding = { top: 64, right: telemetryPanelWidth() + 24, bottom: 132, left };
    } else {
      padding = { top: 64, right: 48, bottom: 48, left };
    }
    if (reduceMotion.matches) map.jumpTo({ padding });
    else map.easeTo({ padding, duration: 420 });
    return padding;
  }

  function fitGreaterChennai(options) {
    if (!map) return false;
    const opts = options || {};
    if (!opts.keepPreset) {
      setActivePreset(null);
      if (!telemetryPanelOpen()) closePopup();
    }
    const narrow = window.innerWidth <= MOBILE_BREAKPOINT;
    const padding = liveMapPadding();
    const duration = opts.immediate ? 0 : 1350;
    const immediate = Boolean(opts.immediate) || reduceMotion.matches;
    if (typeof map.setPadding === 'function') {
      map.setPadding(padding);
    }
    const fitOptions = {
      padding: { top: 0, right: 0, bottom: 0, left: 0 },
      bearing: 0,
      pitch: narrow ? 42 : 45,
      maxZoom: 14,
      duration: immediate ? 0 : duration
    };
    try {
      map.fitBounds(OVERVIEW_BOUNDS, fitOptions);
    } catch (error) {
      const target = map.cameraForBounds(OVERVIEW_BOUNDS, { padding });
      const camera = {
        center: target && target.center ? target.center : CAMERA.center,
        zoom: target && typeof target.zoom === 'number' ? target.zoom : CAMERA.zoom,
        pitch: narrow ? 42 : 45,
        bearing: 0,
        essential: true
      };
      if (immediate) map.jumpTo(camera);
      else map.easeTo({ ...camera, duration });
    }
    return true;
  }

  function goToPreset(key) {
    const preset = PRESETS[key];
    if (!preset || !map) return false;
    if (window.innerWidth <= MOBILE_BREAKPOINT && !state.sidebarCollapsed) {
      setSidebarCollapsed(true, { manageFocus: false });
    }
    if (key === 'overview' || preset.fit) {
      setActivePreset('overview');
      if (!telemetryPanelOpen()) closePopup();
      fitGreaterChennai({ keepPreset: true });
      emit('camerapreset', { preset: key });
      return true;
    }
    setActivePreset(key);
    if (!telemetryPanelOpen()) closePopup();
    const padding = liveMapPadding();
    if (typeof map.setPadding === 'function') map.setPadding(padding);
    const camera = {
      center: preset.center,
      zoom: preset.zoom,
      pitch: preset.pitch,
      bearing: preset.bearing,
      padding,
      essential: true
    };
    if (reduceMotion.matches) map.jumpTo(camera);
    else map.easeTo({ ...camera, duration: preset.duration });
    emit('camerapreset', { preset: key });
    return true;
  }

  function flyToFlowStage(stageKey) {
    const cameraSpec = FLOW_STAGE_CAMERAS[stageKey];
    if (!cameraSpec || !map) return false;
    setActivePreset(null);
    if (!telemetryPanelOpen()) closePopup();
    flowStageButtons.forEach((button) => {
      button.classList.toggle('is-active', button.dataset.flowStage === stageKey);
    });
    const padding = liveMapPadding();
    if (typeof map.setPadding === 'function') map.setPadding(padding);
    const camera = { ...cameraSpec, padding, essential: true };
    if (reduceMotion.matches) map.jumpTo(camera);
    else map.flyTo({ ...camera, duration: 1550 });
    emit('flowstage', { stage: stageKey });
    return true;
  }

  function resolveFocusTarget(rawId) {
    const id = String(rawId || '').trim();
    if (!id) return null;
    let buildingInfo = null;
    if (connector && typeof connector.getBuildingInfoById === 'function') {
      try {
        buildingInfo = connector.getBuildingInfoById(id);
        if (!buildingInfo && typeof connector.getBuildings === 'function') {
          const listed = connector
            .getBuildings()
            .find(
              (item) =>
                item && (String(item.id) === id || String(item.buildingId) === id)
            );
          if (listed) {
            buildingInfo =
              connector.getBuildingInfoById(listed.id) ||
              connector.getBuildingInfoById(listed.buildingId) ||
              listed;
          }
        }
      } catch (error) {
        buildingInfo = null;
      }
    }
    if (buildingInfo) {
      const rawCoords = Array.isArray(buildingInfo.coordinates)
        ? buildingInfo.coordinates
        : [buildingInfo.lng, buildingInfo.lat];
      const lng = Number(rawCoords && rawCoords[0]);
      const lat = Number(rawCoords && rawCoords[1]);
      if (Number.isFinite(lng) && Number.isFinite(lat)) {
        return {
          id,
          kind: 'building',
          name: buildingInfo.name || buildingInfo.label || id,
          coordinates: [lng, lat],
          zoom: 16.2,
          building: buildingInfo,
          asset: null
        };
      }
    }
    let asset = assetById.get(id) || null;
    if (!asset && typeof topology.getNode === 'function') {
      const node = topology.getNode(id);
      if (node) asset = normaliseAsset(node);
    }
    if (!asset && topology.ties && typeof topology.ties.get === 'function') {
      const tie = topology.ties.get(id);
      if (tie) asset = normaliseAsset(tie);
    }
    if (asset) {
      const coords = Array.isArray(asset.coordinates)
        ? asset.coordinates
        : [asset.lng, asset.lat];
      const lng = Number(coords && coords[0]);
      const lat = Number(coords && coords[1]);
      if (Number.isFinite(lng) && Number.isFinite(lat)) {
        const kind = String(asset.kind || asset.category || asset.nodeType || 'asset');
        const isStreet = kind === 'street_dt' || asset.category === 'street_dt';
        const isWard =
          kind === 'ward_dt' ||
          kind === 'distribution_33' ||
          asset.category === 'distribution_xfm';
        const isSub110 =
          kind === 'substation_110' ||
          kind === 'der_solar' ||
          kind === 'der_wind' ||
          kind === 'der_bess' ||
          kind === 'der';
        const zoom = isStreet ? 16.2 : isWard ? 15.4 : isSub110 ? 14.8 : 14.4;
        return {
          id: String(asset.id || id),
          kind,
          name: asset.name || asset.label || id,
          coordinates: [lng, lat],
          zoom,
          building: null,
          asset
        };
      }
    }
    let edge = null;
    if (typeof topology.getEdge === 'function') {
      try {
        edge = topology.getEdge(id);
      } catch (error) {
        edge = null;
      }
    }
    if (!edge && dist && dist.edges && Array.isArray(dist.edges.features)) {
      const feature = dist.edges.features.find((item) => {
        const props = (item && item.properties) || {};
        return String(props.id || (item && item.id) || '') === id;
      });
      if (feature) {
        const props = feature.properties || {};
        const coords =
          feature.geometry && Array.isArray(feature.geometry.coordinates)
            ? feature.geometry.coordinates
            : [];
        edge = { ...props, id, coordinates: coords };
      }
    }
    if (edge) {
      const coords = Array.isArray(edge.coordinates) ? edge.coordinates : [];
      const mid = coords[Math.floor(coords.length / 2)] || coords[0];
      const midPoint = Array.isArray(mid) ? mid : null;
      const lng = midPoint ? Number(midPoint[0]) : NaN;
      const lat = midPoint ? Number(midPoint[1]) : NaN;
      if (Number.isFinite(lng) && Number.isFinite(lat)) {
        return {
          id,
          kind: String(edge.kind || 'feeder'),
          name: edge.name || edge.label || id,
          coordinates: [lng, lat],
          zoom: 14.9,
          building: null,
          asset: null
        };
      }
    }
    return null;
  }

  function focusAssetById(assetId, options) {
    const id = String(assetId || '').trim();
    const opts = options && typeof options === 'object' ? options : {};
    let target = null;
    try {
      target = resolveFocusTarget(id);
    } catch (error) {
      target = null;
    }
    if (!target) {
      return { ok: false, id, error: 'unknown asset' };
    }
    const zoomOverride = Number(opts.zoom);
    const targetZoom =
      Number.isFinite(zoomOverride) && zoomOverride > 0 ? zoomOverride : target.zoom;
    let selected = false;
    if (opts.select === true) {
      try {
        if (target.building) {
          openBuildingPopup(target.building);
          selected = true;
        } else if (target.asset) {
          selected = Boolean(selectAsset(target.id, { fly: false }));
        }
      } catch (error) {
        selected = false;
      }
    }
    if (map && state.mapReady) {
      const center = target.coordinates;
      const currentCenter = map.getCenter();
      const padding = liveMapPadding();
      if (typeof map.setPadding === 'function') map.setPadding(padding);
      const alreadyFocused =
        Math.hypot(currentCenter.lng - center[0], currentCenter.lat - center[1]) < 0.00004 &&
        Math.abs(map.getZoom() - targetZoom) < 0.15;
      const pitch = Math.max(
        42,
        Math.min(58, Number.isFinite(map.getPitch()) ? map.getPitch() : 48)
      );
      const bearing = map.getBearing();
      const durationRaw = Number(opts.duration);
      const duration = Number.isFinite(durationRaw)
        ? Math.max(0, durationRaw)
        : 700;
      const camera = {
        center: [center[0], center[1]],
        zoom: targetZoom,
        pitch,
        bearing,
        padding,
        essential: true
      };
      try {
        if (alreadyFocused || reduceMotion.matches || duration === 0) {
          map.jumpTo(camera);
        } else {
          map.easeTo({ ...camera, duration });
        }
      } catch (error) {
        // Camera movement is best-effort and never throws into the HUD.
      }
    }
    const result = {
      ok: true,
      id: target.id,
      name: target.name,
      kind: target.kind,
      center: target.coordinates,
      zoom: targetZoom,
      selected
    };
    emit('assetfocus', result);
    return result;
  }

  function selectAsset(assetId, options) {
    const streetNode =
      topology.streetDts && typeof topology.streetDts.get === 'function'
        ? topology.streetDts.get(String(assetId || ''))
        : null;
    const asset =
      assetById.get(assetId) ||
      normaliseAsset(topology.getNode(assetId) || streetNode);
    if (!asset || !map || !state.mapReady) return false;
    const opts = options || {};
    if (opts.fly) {
      const detailZoom =
        asset.category === 'street_dt' || asset.kind === 'street_dt'
          ? 16.4
          : ['ward_dt', 'distribution_xfm'].includes(asset.category)
            ? 15.6
            : 14.4;
      const padding = liveMapPadding();
      if (typeof map.setPadding === 'function') map.setPadding(padding);
      const camera = {
        center: asset.coordinates,
        zoom: Math.min(16.2, Math.max(map.getZoom(), detailZoom)),
        pitch: Math.max(map.getPitch(), 42),
        bearing: map.getBearing(),
        padding,
        essential: true
      };
      if (reduceMotion.matches) map.jumpTo(camera);
      else map.easeTo({ ...camera, duration: 850 });
    }
    if (opts.openPopup !== false) {
      openAssetPopup(asset);
    } else {
      applySelectionVisuals(asset.id);
      if (topology.getNode(asset.id)) traceUpstream(asset.id);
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
    const telemetry = window.GRIDMIND_TELEMETRY;
    if (telemetry && typeof telemetry.setTheme === 'function') {
      try {
        telemetry.setTheme(mode);
      } catch (error) {
        console.warn('[GRIDMIND] telemetry theme sync failed', error);
      }
    }
    const themeMeta = document.querySelector('meta[name="theme-color"]');
    if (themeMeta) themeMeta.setAttribute('content', THEME_META_COLORS[mode] || '#e9eff5');
    syncThemeButtons();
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
  function syncDockLeft() {
    const dockLeft = state.sidebarCollapsed ? '58px' : '270px';
    document.documentElement.style.setProperty('--dock-left', dockLeft);
    document.body.style.setProperty('--dock-left', dockLeft);
    if (sidebarEl) sidebarEl.dataset.open = String(!state.sidebarCollapsed);
    syncHudCenter();
  }

  function syncHudCenter() {
    if (typeof window === 'undefined' || typeof document === 'undefined') return;
    const mobile = window.innerWidth <= MOBILE_BREAKPOINT;
    const panel = document.getElementById('telemetryPanel');
    const panelOpen = Boolean(panel && document.body.classList.contains('telemetry-open'));
    const value = mobile || !panelOpen ? '50vw' : 'calc((100vw - 492px) / 2)';
    document.documentElement.style.setProperty('--gm-hud-center', value);
    document.body.style.setProperty('--gm-hud-center', value);
  }

  function installHudCenterSync() {
    syncHudCenter();
    if (typeof MutationObserver === 'function' && document.body) {
      const observer = new MutationObserver(() => syncHudCenter());
      observer.observe(document.body, { attributes: true, attributeFilter: ['class', 'data-theme'] });
    }
    window.addEventListener('resize', syncHudCenter);
  }

  function setSidebarCollapsed(collapsed, options) {
    const value = Boolean(collapsed);
    const opts = options || { manageFocus: true };
    if (!value && window.innerWidth <= MOBILE_BREAKPOINT) {
      const telemetry = window.GRIDMIND_TELEMETRY;
      if (telemetry && typeof telemetry.collapseMobileSheet === 'function') {
        try {
          telemetry.collapseMobileSheet();
        } catch (error) {
          console.warn('[GRIDMIND] mobile telemetry collapse failed', error);
        }
      }
    }
    state.sidebarCollapsed = value;
    document.body.classList.toggle('sidebar-collapsed', value);
    syncDockLeft();
    if (sidebarEl) {
      sidebarEl.inert = value;
      sidebarEl.setAttribute('aria-hidden', String(value));
      sidebarEl.dataset.open = String(!value);
      sidebarEl.classList.toggle('is-collapsed', value);
    }
    if (sidebarToggle) {
      sidebarToggle.setAttribute('aria-expanded', String(!value));
      sidebarToggle.setAttribute('aria-label', value ? 'Open map controls' : 'Collapse map controls');
      sidebarToggle.title = value ? 'Open map controls' : 'Collapse map controls';
    }
    if (sidebarReopen) {
      sidebarReopen.tabIndex = value ? 0 : -1;
      sidebarReopen.setAttribute('aria-hidden', String(!value));
      sidebarReopen.setAttribute('aria-expanded', String(!value));
      sidebarReopen.setAttribute('aria-label', value ? 'Open map controls' : 'Collapse map controls');
      sidebarReopen.title = value ? 'Open map controls' : 'Collapse map controls';
    }
    if (opts.manageFocus !== false) {
      if (value) {
        if (sidebarEl && sidebarEl.contains(document.activeElement) && sidebarReopen) {
          sidebarReopen.focus({ preventScroll: true });
        }
      } else if (document.activeElement === sidebarReopen && sidebarToggle) {
        sidebarToggle.focus({ preventScroll: true });
      }
    }
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Inventory card
  // ───────────────────────────────────────────────────────────────────────────
  function formatWithThousands(value) {
    return String(Math.round(value)).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  }

  function computePlantsMwTotal() {
    let total = 0;
    const seen = new Set();
    const include = (props) => {
      if (!props || props.kind !== 'power_plant') return;
      const id = String(props.id || props.assetId || '');
      if (id && seen.has(id)) return;
      const raw = String(props.capacityMW || props.capacity || '');
      const match = raw.match(/([\d,]+(?:\.\d+)?)\s*MW\b/i);
      if (!match) return;
      const mw = Number(match[1].replace(/,/g, ''));
      if (!Number.isFinite(mw) || mw <= 0) return;
      if (id) seen.add(id);
      total += mw;
    };
    if (topology && topology.nodes && typeof topology.nodes.forEach === 'function') {
      topology.nodes.forEach((node) => include(node));
    }
    if (!total && dist && dist.nodes && Array.isArray(dist.nodes.features)) {
      dist.nodes.features.forEach((feature) => include(feature.properties || {}));
    }
    return Math.round(total * 1000) / 1000;
  }

  function updateFlowStripPlants() {
    const total = computePlantsMwTotal();
    if (!total) return;
    const label = `⚡ Plants (${formatWithThousands(total)} MW)`;
    flowStageButtons.forEach((button) => {
      if (button.dataset.flowStage === 'plants') button.textContent = label;
    });
  }

  function updateInventoryCard() {
    const stats = (data && data.network6Tier) || dist.stats || {};
    if (inventoryCountsEl) {
      const feeders = Math.max(0, Number(stats.edges || 0) - Number(stats.ties || 0));
      inventoryCountsEl.textContent = `${stats.plants || 0} Plants · ${stats.substations || 0} Substations · ${stats.wardDts || 0} Ward DTs · ${feeders} Feeders`;
    }
    const live = connector.getStats();
    state.liveBuildingStats = live;
    if (inventoryWiredEl) {
      const wired = Number(live.viewportBuildingsWired || 0).toLocaleString();
      const dtCount = Number(live.streetDtsActive || 0);
      inventoryWiredEl.textContent = `Live Viewport: ${wired} Homes Wired · ${dtCount} Street DTs Active`;
    }
    const card = document.getElementById('inventoryCard');
    if (card) {
      card.dataset.buildingsWired = String(live.viewportBuildingsWired || 0);
      card.dataset.streetDts = String(live.streetDtsActive || 0);
      card.dataset.metered = String(live.meteredCount || 0);
      card.dataset.unmetered = String(live.unmeteredCount || 0);
      const quadrants = live.quadrantCounts || [0, 0, 0, 0];
      card.dataset.quadrants = quadrants.join(',');
    }
    if (data) data.liveBuildingDrops = live.viewportBuildingsWired || 0;
  }

  function updateFlow11kvSource() {
    const source = map && map.getSource('grid-flow-11kv');
    if (!source) return;
    const static11 = (dist.edges.features || [])
      .filter((feature) => String((feature.properties || {}).voltage) === '11')
      .map((feature) => {
        const p = feature.properties || {};
        const st = chaos.edgeStates.get(String(p.id || feature.id || ''));
        return st ? { ...feature, properties: { ...p, damage_state: st } } : feature;
      });
    const spurs =
      state.lastSpurs && Array.isArray(state.lastSpurs.features) ? state.lastSpurs.features : [];
    const stampedSpurs = spurs.map((feature) => {
      const p = feature.properties || {};
      const st =
        chaos.edgeStates.get(String(p.id || feature.id || '')) ||
        chaos.nodeStates.get(String(p.to || p.assetId || ''));
      return st ? { ...feature, properties: { ...p, damage_state: st } } : feature;
    });
    source.setData({ type: 'FeatureCollection', features: [...static11, ...stampedSpurs] });
  }

  function handleSpursUpdate(spurCollection) {
    state.lastSpurs = spurCollection || EMPTY_FC;
    updateFlow11kvSource();
  }

  function handleBuildingsUpdate(stats) {
    state.liveBuildingStats = stats;
    flowAnim.sparkSampleDirty = true;
    if (chaos.active && !chaos.restamping) {
      const chaosApi = window.GRIDMIND_CHAOS;
      if (chaosApi && typeof chaosApi.refreshImpact === 'function') {
        try {
          chaosApi.refreshImpact();
        } catch (error) {
          restampDynamicChaosSources();
        }
      } else {
        restampDynamicChaosSources();
      }
    }
    if (
      map &&
      state.mapReady &&
      state.layers.flow &&
      state.layers.drops415 &&
      !document.hidden &&
      !flowAnim.interacting
    ) {
      updateHomeFlowSparks(performance.now() / 1000);
    }
    updateInventoryCard();
    emit('buildingswired', stats);
  }

  function setFlowAnimation(enabled) {
    const next = Boolean(enabled);
    if (state.layers.flow === next) return state.layers.flow;
    state.layers.flow = next;
    applyLayerVisibility();
    syncLayerUI();
    syncFlowAnimations();
    emit('layerchange', { layer: 'flow', visible: next, layers: { ...state.layers } });
    return state.layers.flow;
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
    const streetNode = topology.getNode(assetId);
    if (!topology.nodes.has(assetId) && !topology.ties.has(assetId) && !streetNode) return false;
    const normalised = normaliseStatus(status);
    if (normalised === 'normal') state.assetStates.delete(assetId);
    else state.assetStates.set(assetId, normalised);
    const sources = [];
    if (topology.nodes.has(assetId) || topology.ties.has(assetId)) sources.push('grid-network-nodes');
    if (streetNode && streetNode.kind === 'street_dt') sources.push('grid-street-dt-nodes');
    sources.forEach((sourceId) => {
      if (!map || !map.getSource(sourceId)) return;
      try {
        map.setFeatureState(
          { source: sourceId, id: assetId },
          { status: normalised === 'normal' ? null : normalised }
        );
      } catch (error) {
        // Feature state is a best-effort Step-3 hook.
      }
    });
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
      streetDtsActive: live.streetDtsActive || 0,
      streetMains: live.streetMains || 0,
      quadrantCounts: live.quadrantCounts || [0, 0, 0, 0],
      flowAnimation: state.layers.flow,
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
    version: '6.2-step02.5',
    map: null,
    data,
    distribution: dist,
    topology,
    connector,
    assets: ASSET_LIST,
    getAsset: (id) =>
      assetById.get(id) ||
      normaliseAsset(
        topology.getNode(String(id || '')) ||
          (topology.streetDts && topology.streetDts.get(String(id || '')))
      ) ||
      null,
    selectAsset,
    focusAssetById,
    closePopup,
    openBuildingPopup,
    getSelectedAsset,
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
    fitOverview: () => fitGreaterChennai({ keepPreset: false }),
    syncTelemetryPadding: (openOverride) => syncTelemetryPadding(openOverride),
    getMapPadding: () => (map && typeof map.getPadding === 'function' ? map.getPadding() : null),
    getOverviewBounds: () => OVERVIEW_BOUNDS.map((point) => point.slice()),
    setSidebarCollapsed: (collapsed) => {
      setSidebarCollapsed(collapsed, { manageFocus: false });
      return state.sidebarCollapsed;
    },
    syncHudCenter,
    setAssetState,
    setEdgeState,
    applyChaosDamage,
    clearChaosDamage: () => {
      const chaosApi = window.GRIDMIND_CHAOS;
      if (chaosApi && typeof chaosApi.restoreAll === 'function') return chaosApi.restoreAll();
      chaos.active = false;
      chaos.lastPayload = null;
      chaos.nodeStates = new Map();
      chaos.edgeStates = new Map();
      chaos.homeStates = new Map();
      chaos.beacons = [];
      chaos.shockwaves = [];
      chaos.mitigations = [];
      chaos.staticSig = '';
      updateChaosMitigationsSource();
      restampChaosStaticSources();
      restampDynamicChaosSources();
      updateChaosBeaconsSource();
      updateChaosShockwaves(performance.now());
      return { ok: true };
    },
    getChaosState: () => ({
      active: chaos.active,
      nodeCount: chaos.nodeStates.size,
      edgeCount: chaos.edgeStates.size,
      homeCount: chaos.homeStates.size,
      beaconCount: chaos.beacons.length,
      shockwaveCount: chaos.shockwaves.length,
      mitigationCount: chaos.mitigations.length,
      mitigationMarkers: chaos.mitigations.map((m) => ({
        targetId: m.targetId || null,
        mode: m.mode || null,
        tieId: m.tieId || null,
        workOrderId: m.workOrderId || null
      })),
      beaconFeatures: (map && map.getSource('grid-fault-beacons') && map.getSource('grid-fault-beacons')._data
        ? map.getSource('grid-fault-beacons')._data.features || []
        : []
      ).length,
      shockwaveFeatures: (map && map.getSource('grid-fault-shockwaves') && map.getSource('grid-fault-shockwaves')._data
        ? map.getSource('grid-fault-shockwaves')._data.features || []
        : []
      ).length
    }),
    traceUpstream,
    clearTrace,
    setFlowAnimation,
    getFlowAnimation: () => state.layers.flow,
    flyToPowerJourney,
    flyToFlowStage,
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
      flowAnimation: state.layers.flow,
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
    flowStageButtons.forEach((button) => {
      button.addEventListener('click', () => flyToFlowStage(button.dataset.flowStage));
    });
    if (sidebarToggle) {
      sidebarToggle.addEventListener('click', () => setSidebarCollapsed(!state.sidebarCollapsed));
    }
    if (sidebarReopen) {
      sidebarReopen.addEventListener('click', () => setSidebarCollapsed(!state.sidebarCollapsed));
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
      if (event.key !== 'Escape') return;
      const telemetry = window.GRIDMIND_TELEMETRY;
      if (hasActiveSelection()) clearTrace();
      else if (telemetry && typeof telemetry.isOpen === 'function' && telemetry.isOpen()) closeTelemetryPanel();
    });
    syncLayerUI();
    syncThemeButtons();
    lastMobileLayout = window.innerWidth <= MOBILE_BREAKPOINT;
    setSidebarCollapsed(true, { manageFocus: false });
    window.addEventListener('resize', () => {
      const isMobile = window.innerWidth <= MOBILE_BREAKPOINT;
      if (isMobile !== lastMobileLayout) {
        lastMobileLayout = isMobile;
        syncDockLeft();
      }
    });
    updateInventoryCard();
    updateFlowStripPlants();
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
      fitGreaterChennai({ keepPreset: true, immediate: true });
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
      const streetDt = queryNearbyStreetDtAt(event.point);
      if (streetDt) {
        openAssetPopup(streetDt);
        return;
      }
      const asset = queryAssetAt(event.point);
      if (asset) {
        openAssetPopup(asset);
        return;
      }
      const building = connector.getBuildingAtPoint(event.point);
      if (building) {
        openBuildingPopup(building);
        return;
      }
      if (hasActiveSelection()) clearTrace();
      else closeTelemetryPanel();
    });

    map.on('mousemove', (event) => {
      hoverPoint = event.point;
      if (hoverRaf) return;
      hoverRaf = window.requestAnimationFrame(() => {
        hoverRaf = 0;
        if (!map || !hoverPoint) return;
        map.getCanvas().style.cursor = queryAssetAt(hoverPoint) || queryNearbyStreetDtAt(hoverPoint) ? 'pointer' : '';
      });
    });

    map.on('mouseout', () => {
      if (map) map.getCanvas().style.cursor = '';
    });

    if (typeof reduceMotion.addEventListener === 'function') {
      reduceMotion.addEventListener('change', syncFlowAnimations);
    }

    map.on('movestart', () => {
      flowAnim.interacting = true;
      if (flowAnim.raf) {
        window.cancelAnimationFrame(flowAnim.raf);
        flowAnim.raf = 0;
      }
    });
    map.on('moveend', () => {
      flowAnim.interacting = false;
      flowAnim.sparkSampleDirty = true;
      syncFlowAnimations();
    });
    map.on('idle', () => {
      flowAnim.interacting = false;
      syncFlowAnimations();
    });
    document.addEventListener('visibilitychange', () => {
      syncFlowAnimations();
    });

    connector.attach(map, {
      onUpdate: handleBuildingsUpdate,
      onSpurs: handleSpursUpdate
    });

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
  installHudCenterSync();
  if (initMap()) {
    updateReadout();
  }
})();
