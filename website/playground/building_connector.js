/*
 * GRIDMIND · 415 V Street Mains & Live Building Service Drops
 * Splits OpenFreeMap's aggregated MultiPolygon building tiles into individual
 * Chennai buildings, projects each one to its nearest visible 415 V street
 * main (or Ward DT fallback), and renders live service-drop / smart-meter
 * sources for the Asset & Building Inspector Card at zoom >= 15.
 */
(function () {
  'use strict';

  const topology = window.GRIDMIND_TOPOLOGY;
  if (!topology) {
    console.error('[GRIDMIND] building connector requires topology engine');
    return;
  }

  const MIN_BUILDING_ZOOM = 15.0;
  const MAX_BUILDINGS = 800;
  const STREET_SEARCH_M = 120;
  const STREET_CELL_DEG = 0.0022;
  const MAX_STREET_SEGMENTS = 16000;
  const M_PER_DEG_LAT = 110700;
  const COS_LAT = Math.cos((13.07 * Math.PI) / 180);
  const M_PER_DEG_LNG = 111320 * COS_LAT;
  const EMPTY_FC = { type: 'FeatureCollection', features: [] };

  const state = {
    map: null,
    enabled: true,
    bound: false,
    options: {},
    timer: 0,
    lastSig: '',
    stats: emptyStats(),
    infoByKey: new Map(),
    infoById: new Map(),
    lastBuildings: []
  };

  function emptyStats() {
    return {
      viewportBuildingsWired: 0,
      viewportMeters: 0,
      meteredCount: 0,
      unmeteredCount: 0,
      meteredPercent: 0,
      streetConnected: 0,
      dtFallback: 0,
      queriedBuildings: 0,
      uniqueBuildings: 0,
      refreshMs: 0,
      zoom: 0,
      streetSegments: 0,
      boundaryVertices: topology ? Math.max(0, topology.boundary.length - 1) : 0,
      lastRefreshAt: 0
    };
  }

  function round1(value) {
    return Math.round(value * 10) / 10;
  }

  function round6(value) {
    return Math.round(value * 1e6) / 1e6;
  }

  function hash32(str) {
    let h = 2166136261 >>> 0;
    for (let i = 0; i < str.length; i += 1) {
      h ^= str.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return h >>> 0;
  }

  function quantKey(lng, lat) {
    const qLng = Math.round(lng / 0.000037);
    const qLat = Math.round(lat / 0.000036);
    return `${qLng}:${qLat}`;
  }

  function buildingIdFromKey(key) {
    return `BLD-${key.replace(':', '-')}`;
  }

  function pointInRing(lng, lat, ring) {
    if (!ring || ring.length < 4) return false;
    let inside = false;
    for (let i = 0; i < ring.length - 1; i += 1) {
      const xi = ring[i][0];
      const yi = ring[i][1];
      const xj = ring[i + 1][0];
      const yj = ring[i + 1][1];
      if ((yi > lat) !== (yj > lat)) {
        const xCross = ((xj - xi) * (lat - yi)) / (yj - yi) + xi;
        if (lng < xCross) inside = !inside;
      }
    }
    return inside;
  }

  function polygonOuterRings(geometry) {
    if (!geometry || !geometry.coordinates) return [];
    if (geometry.type === 'Polygon') {
      const outer = geometry.coordinates[0];
      return outer && outer.length >= 4 ? [outer] : [];
    }
    if (geometry.type === 'MultiPolygon') {
      const rings = [];
      for (let i = 0; i < geometry.coordinates.length; i += 1) {
        const polygon = geometry.coordinates[i];
        const outer = polygon && polygon[0];
        if (outer && outer.length >= 4) rings.push(outer);
      }
      return rings;
    }
    return [];
  }

  function polygonRingMetrics(ring) {
    if (!ring || ring.length < 4) return null;
    const lng0 = ring[0][0];
    const lat0 = ring[0][1];
    let twiceArea = 0;
    let cx = 0;
    let cy = 0;
    for (let i = 0; i < ring.length - 1; i += 1) {
      const xi = (ring[i][0] - lng0) * M_PER_DEG_LNG;
      const yi = (ring[i][1] - lat0) * M_PER_DEG_LAT;
      const xj = (ring[i + 1][0] - lng0) * M_PER_DEG_LNG;
      const yj = (ring[i + 1][1] - lat0) * M_PER_DEG_LAT;
      const cross = xi * yj - xj * yi;
      twiceArea += cross;
      cx += (xi + xj) * cross;
      cy += (yi + yj) * cross;
    }
    const area = Math.abs(twiceArea) / 2;
    if (area <= 0.01) return null;
    const factor = 1 / (3 * twiceArea);
    return {
      areaM2: area,
      centroid: [
        lng0 + (cx * factor) / M_PER_DEG_LNG,
        lat0 + (cy * factor) / M_PER_DEG_LAT
      ]
    };
  }

  function buildingHeight(props) {
    const raw =
      props.render_height ?? props.height ?? (props.levels ? Number(props.levels) * 3.2 : 0);
    const value = Number(raw);
    if (!Number.isFinite(value) || value <= 0) return 7;
    return Math.min(180, Math.max(3, value));
  }

  function classifyBuilding(areaM2, heightM) {
    if (areaM2 >= 3200 || (heightM >= 28 && areaM2 >= 450)) {
      return { label: 'Commercial / Institutional Tower', density: 0.036 };
    }
    if (heightM >= 15 || areaM2 >= 1300) {
      return { label: 'Apartment / Mixed-use Block', density: 0.024 };
    }
    if (heightM >= 9.5) {
      return { label: 'Mid-rise Residential / Offices', density: 0.02 };
    }
    if (areaM2 < 75) {
      return { label: 'Compact Home / Shop', density: 0.016 };
    }
    return { label: 'Residential / Low-rise', density: 0.018 };
  }

  function estimateLoadKw(areaM2, heightM, density) {
    const floors = Math.max(1, Math.round(heightM / 3.2));
    const load = areaM2 * floors * density;
    return Math.round(Math.min(4500, Math.max(1.2, load)) * 10) / 10;
  }

  function segmentInsideBoundary(a, b) {
    if (!topology.pointInBoundary(a[0], a[1])) return false;
    if (!topology.pointInBoundary(b[0], b[1])) return false;
    for (const t of [0.2, 0.4, 0.6, 0.8]) {
      const lng = a[0] + (b[0] - a[0]) * t;
      const lat = a[1] + (b[1] - a[1]) * t;
      if (!topology.pointInBoundary(lng, lat)) return false;
    }
    return true;
  }

  function extractStreetSegments() {
    const map = state.map;
    if (!map || !map.getLayer('grid-415v-street-mains')) return [];
    let features = [];
    try {
      features = map.queryRenderedFeatures({ layers: ['grid-415v-street-mains'] });
    } catch (error) {
      return [];
    }
    const segments = [];
    const seen = new Set();
    for (let f = 0; f < features.length && segments.length < MAX_STREET_SEGMENTS; f += 1) {
      const geom = features[f].geometry;
      if (!geom || !geom.coordinates) continue;
      const lines =
        geom.type === 'LineString'
          ? [geom.coordinates]
          : geom.type === 'MultiLineString'
            ? geom.coordinates
            : [];
      for (let l = 0; l < lines.length && segments.length < MAX_STREET_SEGMENTS; l += 1) {
        const line = lines[l];
        for (let i = 1; i < line.length && segments.length < MAX_STREET_SEGMENTS; i += 1) {
          const a = line[i - 1];
          const b = line[i];
          if (Math.abs(a[0] - b[0]) + Math.abs(a[1] - b[1]) < 1e-7) continue;
          const ka = `${round6(a[0])},${round6(a[1])}`;
          const kb = `${round6(b[0])},${round6(b[1])}`;
          const key = ka < kb ? `${ka}|${kb}` : `${kb}|${ka}`;
          if (seen.has(key)) continue;
          seen.add(key);
          segments.push([a, b]);
        }
      }
    }
    return segments;
  }

  function buildStreetIndex(segments) {
    const index = new Map();
    for (let i = 0; i < segments.length; i += 1) {
      const a = segments[i][0];
      const b = segments[i][1];
      const minX = Math.floor(Math.min(a[0], b[0]) / STREET_CELL_DEG);
      const maxX = Math.floor(Math.max(a[0], b[0]) / STREET_CELL_DEG);
      const minY = Math.floor(Math.min(a[1], b[1]) / STREET_CELL_DEG);
      const maxY = Math.floor(Math.max(a[1], b[1]) / STREET_CELL_DEG);
      if (maxX - minX > 20 || maxY - minY > 20) continue;
      for (let cx = minX; cx <= maxX; cx += 1) {
        for (let cy = minY; cy <= maxY; cy += 1) {
          const key = `${cx}:${cy}`;
          let bucket = index.get(key);
          if (!bucket) {
            bucket = [];
            index.set(key, bucket);
          }
          bucket.push(i);
        }
      }
    }
    return { index, segments };
  }

  function nearestStreetPoint(centroid, streetIndex) {
    if (!streetIndex || !streetIndex.segments.length) return null;
    const px = centroid[0];
    const py = centroid[1];
    const cx = Math.floor(px / STREET_CELL_DEG);
    const cy = Math.floor(py / STREET_CELL_DEG);
    const segments = streetIndex.segments;
    let best = null;
    let bestDist = STREET_SEARCH_M;
    for (let dx = -1; dx <= 1; dx += 1) {
      for (let dy = -1; dy <= 1; dy += 1) {
        const bucket = streetIndex.index.get(`${cx + dx}:${cy + dy}`);
        if (!bucket) continue;
        for (let k = 0; k < bucket.length; k += 1) {
          const segment = segments[bucket[k]];
          const a = segment[0];
          const b = segment[1];
          const ax = (a[0] - px) * M_PER_DEG_LNG;
          const ay = (a[1] - py) * M_PER_DEG_LAT;
          const bx = (b[0] - px) * M_PER_DEG_LNG;
          const by = (b[1] - py) * M_PER_DEG_LAT;
          const ddx = bx - ax;
          const ddy = by - ay;
          const denom = ddx * ddx + ddy * ddy;
          const t = denom === 0 ? 0 : Math.max(0, Math.min(1, -(ax * ddx + ay * ddy) / denom));
          const qx = ax + t * ddx;
          const qy = ay + t * ddy;
          const dist = Math.hypot(qx, qy);
          if (dist >= bestDist) continue;
          const snap = [px + qx / M_PER_DEG_LNG, py + qy / M_PER_DEG_LAT];
          if (!topology.pointInBoundary(snap[0], snap[1])) continue;
          if (!segmentInsideBoundary(centroid, snap)) continue;
          bestDist = dist;
          best = { snap, distanceMeters: dist };
        }
      }
    }
    return best;
  }

  function buildMeterStatus(key) {
    const metered = hash32(key) % 100 < 30;
    return {
      metered,
      meterStatus: metered
        ? 'Ecrio iota-e Smart Meter'
        : 'Unmetered — M4 WLS Reconstructed',
      sensorStatus: metered
        ? 'Metered — Ecrio iota-e'
        : 'Unmetered — M4 WLS'
    };
  }

  function makeCandidateInfo(centroid, areaM2, heightM, props, key, dropMeta) {
    const height = buildingHeight(props);
    const cls = classifyBuilding(areaM2, heightM || height);
    const loadKw = estimateLoadKw(areaM2, height, cls.density);
    const status = buildMeterStatus(key);
    const nearest = topology.nearestDT(centroid[0], centroid[1]);
    const dt = nearest ? nearest.dt : null;
    const dtDistance = nearest ? nearest.distanceMeters : 0;
    const id = buildingIdFromKey(key);
    return {
      kind: 'building',
      id,
      buildingId: id,
      buildingKey: key,
      key,
      coordinates: [round6(centroid[0]), round6(centroid[1])],
      lng: centroid[0],
      lat: centroid[1],
      areaM2: round1(areaM2),
      heightM: round1(height),
      floors: Math.max(1, Math.round(height / 3.2)),
      classification: cls.label,
      loadKw,
      metered: status.metered,
      meterStatus: status.meterStatus,
      sensorStatus: status.sensorStatus,
      dtId: dt ? dt.id : null,
      dtName: dt ? dt.name : 'No Ward DT',
      dtZone: dt ? dt.zoneName : '',
      dtDistanceM: round1(dtDistance),
      connection: dropMeta ? dropMeta.connection : null,
      streetSnapDistanceM: dropMeta ? dropMeta.streetSnapDistanceM : null,
      drop: dropMeta ? dropMeta.drop : null,
      source: '3D City Building polygon',
      buildingProps: {
        render_height: props.render_height ?? null,
        height: props.height ?? null
      }
    };
  }

  function enrichInfo(info) {
    if (!info) return null;
    const dt = info.dtId ? topology.getNode(info.dtId) : null;
    const trace = info.dtId ? topology.traceUpstream(info.dtId) : null;
    return {
      ...info,
      dt,
      upstreamChain: dt && Array.isArray(dt.upstreamChain) ? dt.upstreamChain.slice() : [],
      trace
    };
  }

  function getBuildingTrace(info) {
    if (!info) return EMPTY_FC;
    const features = [];
    if (info.drop) {
      features.push({
        type: 'Feature',
        id: `trace-${info.id}`,
        properties: {
          id: `trace-${info.id}`,
          edgeId: `DROP-${info.id}`,
          name: `415 V service drop ${info.id}`,
          voltage: '415',
          tier: 6,
          kind: 'building_drop',
          step: -1
        },
        geometry: {
          type: 'LineString',
          coordinates: info.drop
        }
      });
    }
    const trace = info.dtId ? topology.traceUpstream(info.dtId) : null;
    if (trace) {
      trace.segments.features.forEach((feature, index) => {
        features.push({
          type: 'Feature',
          id: feature.id,
          properties: { ...feature.properties, step: index },
          geometry: feature.geometry
        });
      });
    }
    return { type: 'FeatureCollection', features };
  }

  function refresh(force) {
    const map = state.map;
    if (!map) return getStats();
    const dropsSource = map.getSource('grid-building-drops');
    const metersSource = map.getSource('grid-building-meters');
    if (!dropsSource || !metersSource) return getStats();
    const zoom = map.getZoom();
    const active =
      state.enabled && zoom >= MIN_BUILDING_ZOOM && Boolean(map.getLayer('3d-city-buildings'));
    if (!active) {
      dropsSource.setData(EMPTY_FC);
      metersSource.setData(EMPTY_FC);
      state.infoByKey = new Map();
      state.infoById = new Map();
      state.lastBuildings = [];
      state.stats = {
        ...emptyStats(),
        zoom: Math.round(zoom * 100) / 100,
        boundaryVertices: topology.boundary.length - 1
      };
      notify();
      return getStats();
    }
    const started = performance.now();
    let rawBuildings = [];
    try {
      rawBuildings = map.queryRenderedFeatures({ layers: ['3d-city-buildings'] });
    } catch (error) {
      rawBuildings = [];
    }
    const center = map.getCenter();
    const centerX = center.lng;
    const centerY = center.lat;
    const unique = new Map();
    let rawPartCount = 0;
    for (let i = 0; i < rawBuildings.length; i += 1) {
      const feature = rawBuildings[i];
      const rings = polygonOuterRings(feature.geometry);
      const props = feature.properties || {};
      for (let p = 0; p < rings.length; p += 1) {
        const ring = rings[p];
        const metrics = polygonRingMetrics(ring);
        if (!metrics || metrics.areaM2 < 8) continue;
        rawPartCount += 1;
        const lng = metrics.centroid[0];
        const lat = metrics.centroid[1];
        if (!topology.pointInBoundary(lng, lat)) continue;
        const key = quantKey(lng, lat);
        const dx = (lng - centerX) * M_PER_DEG_LNG;
        const dy = (lat - centerY) * M_PER_DEG_LAT;
        const distanceToCenter = Math.hypot(dx, dy);
        const candidate = {
          key,
          centroid: metrics.centroid,
          areaM2: metrics.areaM2,
          props,
          distanceToCenter
        };
        const existing = unique.get(key);
        if (!existing || candidate.areaM2 > existing.areaM2) unique.set(key, candidate);
      }
    }
    const candidates = Array.from(unique.values())
      .sort((a, b) => a.distanceToCenter - b.distanceToCenter)
      .slice(0, MAX_BUILDINGS);
    const streetSegments = candidates.length ? extractStreetSegments() : [];
    const streetIndex = streetSegments.length ? buildStreetIndex(streetSegments) : null;
    const dropFeatures = [];
    const meterFeatures = [];
    const infoByKey = new Map();
    const infoById = new Map();
    let meteredCount = 0;
    let streetConnected = 0;
    let dtFallback = 0;
    for (let i = 0; i < candidates.length; i += 1) {
      const cand = candidates[i];
      const centroid = cand.centroid;
      const nearest = topology.nearestDT(centroid[0], centroid[1]);
      const dt = nearest ? nearest.dt : null;
      const streetHit = streetIndex ? nearestStreetPoint(centroid, streetIndex) : null;
      let connection = 'DT service drop';
      let from = dt ? [dt.lng, dt.lat] : null;
      let snapDistance = null;
      if (streetHit && segmentInsideBoundary(streetHit.snap, centroid)) {
        connection = '415 V street main';
        from = streetHit.snap;
        snapDistance = streetHit.distanceMeters;
        streetConnected += 1;
      } else if (from && segmentInsideBoundary(from, centroid)) {
        dtFallback += 1;
      } else {
        dtFallback += 1;
        if (!from) {
          connection = '415 V service terminal';
          from = centroid;
        }
      }
      if (!from) from = centroid;
      const dropCoords = [
        [round6(from[0]), round6(from[1])],
        [round6(centroid[0]), round6(centroid[1])]
      ];
      const info = makeCandidateInfo(cand.centroid, cand.areaM2, 0, cand.props, cand.key, {
        connection,
        streetSnapDistanceM: snapDistance === null ? null : round1(snapDistance),
        drop: dropCoords
      });
      infoById.set(info.id, info);
      infoByKey.set(cand.key, info);
      dropFeatures.push({
        type: 'Feature',
        id: `DROP-${info.id}`,
        properties: {
          id: `DROP-${info.id}`,
          assetId: info.id,
          buildingId: info.id,
          buildingKey: info.key,
          kind: 'building_drop',
          voltage: '415 V',
          connection,
          dtId: info.dtId,
          zoneName: info.dtZone,
          loadKw: info.loadKw,
          areaM2: info.areaM2,
          heightM: info.heightM,
          metered: info.metered,
          meterStatus: info.meterStatus,
          sensorStatus: info.sensorStatus,
          streetSnapDistanceM: info.streetSnapDistanceM
        },
        geometry: { type: 'LineString', coordinates: dropCoords }
      });
      meterFeatures.push({
        type: 'Feature',
        id: `MTR-${info.id}`,
        properties: {
          id: `MTR-${info.id}`,
          assetId: info.id,
          buildingId: info.id,
          buildingKey: info.key,
          kind: 'building_meter',
          voltage: '415 V',
          metered: info.metered,
          meterStatus: info.meterStatus,
          sensorStatus: info.sensorStatus,
          loadKw: info.loadKw,
          areaM2: info.areaM2,
          dtId: info.dtId,
          zoneName: info.dtZone
        },
        geometry: { type: 'Point', coordinates: [round6(centroid[0]), round6(centroid[1])] }
      });
      if (info.metered) meteredCount += 1;
    }
    dropsSource.setData({ type: 'FeatureCollection', features: dropFeatures });
    metersSource.setData({ type: 'FeatureCollection', features: meterFeatures });
    state.infoByKey = infoByKey;
    state.infoById = infoById;
    state.lastBuildings = Array.from(infoByKey.values());
    const total = dropFeatures.length;
    state.stats = {
      viewportBuildingsWired: total,
      viewportMeters: meterFeatures.length,
      meteredCount,
      unmeteredCount: total - meteredCount,
      meteredPercent: total ? Math.round((meteredCount / total) * 1000) / 10 : 0,
      streetConnected,
      dtFallback,
      queriedBuildings: rawPartCount,
      uniqueBuildings: unique.size,
      refreshMs: Math.round((performance.now() - started) * 10) / 10,
      zoom: Math.round(zoom * 100) / 100,
      streetSegments: streetSegments.length,
      boundaryVertices: topology.boundary.length - 1,
      lastRefreshAt: Date.now()
    };
    notify();
    return getStats();
  }

  function notify() {
    if (typeof state.options.onUpdate === 'function') {
      try {
        state.options.onUpdate(getStats());
      } catch (error) {
        console.error('[GRIDMIND] building connector onUpdate failed', error);
      }
    }
    try {
      window.dispatchEvent(new CustomEvent('gridmind:buildingswired', { detail: getStats() }));
    } catch (error) {
      // CustomEvent unavailable in very old browsers; ignore.
    }
  }

  function schedule() {
    if (state.timer) window.clearTimeout(state.timer);
    state.timer = window.setTimeout(() => {
      state.timer = 0;
      maybeRefresh(false);
    }, 110);
  }

  function maybeRefresh(force) {
    const map = state.map;
    if (!map) return;
    const center = map.getCenter();
    const tilesLoaded = map.areTilesLoaded();
    let tileFeatures = 0;
    try {
      tileFeatures = map.querySourceFeatures('openmaptiles', { sourceLayer: 'building' }).length;
    } catch (error) {
      tileFeatures = 0;
    }
    const sig = `${map.getZoom().toFixed(2)}|${center.lng.toFixed(5)},${center.lat.toFixed(5)}|${map.getBearing().toFixed(1)}|${map.getPitch().toFixed(1)}|${tilesLoaded}|${tileFeatures}`;
    if (!force && sig === state.lastSig) return;
    state.lastSig = sig;
    refresh(force);
  }

  function forceRefresh() {
    state.lastSig = '';
    if (state.timer) {
      window.clearTimeout(state.timer);
      state.timer = 0;
    }
    return refresh(true);
  }

  function attach(map, options) {
    state.map = map;
    state.options = options || {};
    if (!state.bound) {
      state.bound = true;
      map.on('moveend', schedule);
      map.on('zoomend', schedule);
      map.on('rotateend', schedule);
      map.on('pitchend', schedule);
      map.on('resize', schedule);
      map.on('idle', schedule);
      map.on('sourcedata', (event) => {
        if (event && event.sourceId === 'openmaptiles' && event.isSourceLoaded) {
          schedule();
        }
      });
    }
    schedule();
    return true;
  }

  function setEnabled(enabled) {
    const next = Boolean(enabled);
    if (state.enabled === next) return state.enabled;
    state.enabled = next;
    forceRefresh();
    return state.enabled;
  }

  function getBuildingInfoByKey(key) {
    if (!key) return null;
    const info = state.infoByKey.get(key);
    return info ? enrichInfo(info) : null;
  }

  function getBuildingInfoById(id) {
    if (!id) return null;
    const info = state.infoById.get(id);
    return info ? enrichInfo(info) : null;
  }

  function getBuildingAtPoint(point) {
    const map = state.map;
    if (!map || map.getZoom() < MIN_BUILDING_ZOOM) return null;
    if (!map.getLayer('3d-city-buildings')) return null;
    const lngLat = map.unproject(point);
    let hits = [];
    try {
      hits = map.queryRenderedFeatures(point, { layers: ['3d-city-buildings'] });
    } catch (error) {
      hits = [];
    }
    let fallbackHit = null;
    for (let i = 0; i < hits.length; i += 1) {
      const feature = hits[i];
      const rings = polygonOuterRings(feature.geometry);
      const props = feature.properties || {};
      for (let r = 0; r < rings.length; r += 1) {
        const ring = rings[r];
        if (!pointInRing(lngLat.lng, lngLat.lat, ring)) continue;
        const metrics = polygonRingMetrics(ring);
        if (!metrics || metrics.areaM2 < 8) continue;
        if (!topology.pointInBoundary(metrics.centroid[0], metrics.centroid[1])) continue;
        const key = quantKey(metrics.centroid[0], metrics.centroid[1]);
        const cached = state.infoByKey.get(key);
        if (cached) return enrichInfo(cached);
        if (!fallbackHit || metrics.areaM2 < fallbackHit.areaM2) {
          fallbackHit = { metrics, props, key };
        }
      }
    }
    if (fallbackHit) {
      const info = makeCandidateInfo(
        fallbackHit.metrics.centroid,
        fallbackHit.metrics.areaM2,
        0,
        fallbackHit.props,
        fallbackHit.key,
        null
      );
      return enrichInfo(info);
    }
    if (map.getLayer('grid-building-meters')) {
      let meterHits = [];
      try {
        meterHits = map.queryRenderedFeatures(
          [
            [point.x - 5, point.y - 5],
            [point.x + 5, point.y + 5]
          ],
          { layers: ['grid-building-meters'] }
        );
      } catch (error) {
        meterHits = [];
      }
      for (let i = 0; i < meterHits.length; i += 1) {
        const props = meterHits[i].properties || {};
        const info =
          (props.buildingId && state.infoById.get(props.buildingId)) ||
          (props.buildingKey && state.infoByKey.get(props.buildingKey)) ||
          null;
        if (info) return enrichInfo(info);
      }
    }
    return null;
  }

  function getStats() {
    return { ...state.stats };
  }

  function reset() {
    if (state.map) {
      const dropsSource = state.map.getSource('grid-building-drops');
      const metersSource = state.map.getSource('grid-building-meters');
      if (dropsSource) dropsSource.setData(EMPTY_FC);
      if (metersSource) metersSource.setData(EMPTY_FC);
    }
    state.infoByKey = new Map();
    state.infoById = new Map();
    state.lastBuildings = [];
    state.stats = emptyStats();
    state.lastSig = '';
  }

  window.GRIDMIND_BUILDING_CONNECTOR = {
    version: '6.2-step02',
    MIN_BUILDING_ZOOM,
    MAX_BUILDINGS,
    STREET_SEARCH_M,
    attach,
    schedule,
    forceRefresh,
    refresh,
    setEnabled,
    getStats,
    getBuildingAtPoint,
    getBuildingInfoByKey,
    getBuildingInfoById,
    getBuildingTrace,
    reset,
    getBuildings: () => state.lastBuildings.slice(),
    getState: () => ({
      enabled: state.enabled,
      lastSig: state.lastSig,
      infoCount: state.infoByKey.size,
      stats: getStats()
    })
  };
})();
