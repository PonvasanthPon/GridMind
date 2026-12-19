/*
 * GRIDMIND · Universal Citywide 415 V Wiring & Street-Level Transformer Engine
 * Works anywhere inside the 254-vertex Greater Chennai boundary:
 *  - Full-viewport building wiring up to 3,500 buildings with 6x6 quadrant
 *    stratification (no blank corners).
 *  - Deterministic ~220 m grid of Local Street Distribution Transformers
 *    (11 kV / 415 V) with 3D plinth/tank/bushing geometry and 11 kV spur taps.
 *  - Upstream -> downstream 415 V street mains, service drops and live meters.
 *  - Fast ~0.0015 degree spatial grid indexing for streets and Street DTs.
 */
(function () {
  'use strict';

  const topology = window.GRIDMIND_TOPOLOGY;
  if (!topology) {
    console.error('[GRIDMIND] building connector requires topology engine');
    return;
  }

  const MIN_STREET_ZOOM = 14.2;
  const MIN_BUILDING_ZOOM = 15.0;
  const MAX_BUILDINGS = 3500;
  const MAX_BUILDINGS_LOW_ZOOM = 2000;
  const MAX_BUILDINGS_HIGH_ZOOM = 3500;
  const HIGH_CAP_ZOOM = 15.7;
  const MAX_BUILDING_DROP_M = 35;
  const STREET_SEARCH_M = MAX_BUILDING_DROP_M;
  const STREET_DT_OFFSET_M = 7;
  const STREET_DT_TAP_MAX_M = 25;
  const STREET_DT_CELL_DEG = 0.0020;
  const STREET_DT_MIN_BUILDINGS = 4;
  const STREET_DT_MIN_STATIC_DIST_M = 90;
  const STREET_DT_CELL_SPACING_M = 220;
  const STREET_CELL_DEG = 0.0015;
  const MAX_STREET_SEGMENTS = 30000;
  const M_PER_DEG_LAT = 110700;
  const COS_LAT = Math.cos((13.07 * Math.PI) / 180);
  const M_PER_DEG_LNG = 111320 * COS_LAT;
  const EMPTY_FC = { type: 'FeatureCollection', features: [] };
  const DROP_FC_EMPTY = { type: 'FeatureCollection', features: [] };
  const ROAD_CLASSES = new Set(['minor', 'service', 'tertiary', 'secondary', 'primary', 'trunk']);
  const streetDtPlacementCache = new Map();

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
    lastBuildings: [],
    streetDts: [],
    streetDtById: new Map(),
    streetSegments: [],
    streetIndex: null,
    roadPathCache: new Map(),
    streetGraph: null
  };

  function emptyStats() {
    return {
      viewportBuildingsWired: 0,
      viewportMeters: 0,
      streetMains: 0,
      streetDtsActive: 0,
      meteredCount: 0,
      unmeteredCount: 0,
      meteredPercent: 0,
      streetConnected: 0,
      streetDtConnected: 0,
      dtFallback: 0,
      queriedBuildings: 0,
      uniqueBuildings: 0,
      quadrantCounts: [0, 0, 0, 0],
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

  function round8(value) {
    return Math.round(value * 1e8) / 1e8;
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

  function localMeters(lng, lat, targetLng, targetLat) {
    const dx = (targetLng - lng) * M_PER_DEG_LNG;
    const dy = (targetLat - lat) * M_PER_DEG_LAT;
    return Math.hypot(dx, dy);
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

  function polyInsideBoundary(coords) {
    for (let i = 0; i < coords.length - 1; i += 1) {
      for (const t of [0, 0.5, 1]) {
        const lng = coords[i][0] + (coords[i + 1][0] - coords[i][0]) * t;
        const lat = coords[i][1] + (coords[i + 1][1] - coords[i][1]) * t;
        if (!topology.pointInBoundary(lng, lat)) return false;
      }
    }
    return true;
  }

  function geometryHashKey(geom) {
    if (!geom || !Array.isArray(geom.coordinates)) return '';
    let hash = 2166136261 >>> 0;
    let pointCount = 0;
    const mix = (str) => {
      for (let i = 0; i < str.length; i += 1) {
        hash ^= str.charCodeAt(i);
        hash = Math.imul(hash, 16777619);
      }
    };
    const mixPoint = (pt) => {
      if (!pt) return;
      mix(`${round6(pt[0])},${round6(pt[1])};`);
      pointCount += 1;
    };
    if (geom.type === 'LineString') {
      geom.coordinates.forEach(mixPoint);
    } else if (geom.type === 'MultiLineString') {
      geom.coordinates.forEach((line) => {
        if (Array.isArray(line)) line.forEach(mixPoint);
      });
    } else {
      return '';
    }
    return `${geom.type}:${pointCount}:${(hash >>> 0).toString(16)}`;
  }

  function extractStreetNetwork() {
    const map = state.map;
    if (!map) return { segments: [], lines: [] };
    let features = [];
    try {
      if (map.getSource('openmaptiles')) {
        features = map.querySourceFeatures('openmaptiles', {
          sourceLayer: 'transportation'
        });
      }
    } catch (error) {
      features = [];
    }
    if (!features || !features.length) {
      try {
        features = map.queryRenderedFeatures({ layers: ['grid-415v-street-mains'] });
      } catch (error) {
        features = [];
      }
    }
    if (!features || !features.length) return { segments: [], lines: [] };
    let bounds = null;
    try {
      bounds = map.getBounds();
    } catch (error) {
      bounds = null;
    }
    const minLng = bounds ? bounds.getWest() - 0.0025 : -Infinity;
    const maxLng = bounds ? bounds.getEast() + 0.0025 : Infinity;
    const minLat = bounds ? bounds.getSouth() - 0.0025 : -Infinity;
    const maxLat = bounds ? bounds.getNorth() + 0.0025 : Infinity;
    const segments = [];
    const lines = [];
    const seenGeometries = new Set();
    const seenSegments = new Set();
    const seenLines = new Set();
    for (let f = 0; f < features.length; f += 1) {
      const feature = features[f];
      const geom = feature && feature.geometry;
      if (!geom || !geom.coordinates) continue;
      const props = feature.properties || {};
      const roadClass = String(props.class || '');
      if (!ROAD_CLASSES.has(roadClass)) continue;
      const geometryKey = geometryHashKey(geom);
      if (!geometryKey || seenGeometries.has(geometryKey)) continue;
      seenGeometries.add(geometryKey);
      const parts =
        geom.type === 'LineString'
          ? [geom.coordinates]
          : geom.type === 'MultiLineString'
            ? geom.coordinates
            : [];
      for (let l = 0; l < parts.length; l += 1) {
        const line = parts[l];
        if (!Array.isArray(line) || line.length < 2) continue;
        let lineInBounds = false;
        for (let i = 1; i < line.length; i += 1) {
          const a = line[i - 1];
          const b = line[i];
          if (Math.abs(a[0] - b[0]) + Math.abs(a[1] - b[1]) < 1e-7) continue;
          const segMinLng = Math.min(a[0], b[0]);
          const segMaxLng = Math.max(a[0], b[0]);
          const segMinLat = Math.min(a[1], b[1]);
          const segMaxLat = Math.max(a[1], b[1]);
          if (
            !(
              segMaxLng < minLng ||
              segMinLng > maxLng ||
              segMaxLat < minLat ||
              segMinLat > maxLat
            )
          ) {
            lineInBounds = true;
          }
          if (segments.length >= MAX_STREET_SEGMENTS) continue;
          const ka = `${round6(a[0])},${round6(a[1])}`;
          const kb = `${round6(b[0])},${round6(b[1])}`;
          const key = ka < kb ? `${ka}|${kb}` : `${kb}|${ka}`;
          if (seenSegments.has(key)) continue;
          seenSegments.add(key);
          segments.push([a, b]);
        }
        if (lineInBounds) {
          const mid = Math.floor(line.length / 2);
          const first = line[0];
          const last = line[line.length - 1];
          const middle = line[mid];
          const lineKey = `${roadClass}|${line.length}|${round6(first[0])},${round6(first[1])}|${round6(middle[0])},${round6(middle[1])}|${round6(last[0])},${round6(last[1])}`;
          if (!seenLines.has(lineKey)) {
            seenLines.add(lineKey);
            lines.push({
              coordinates: line.map((pt) => [round6(pt[0]), round6(pt[1])]),
              roadClass
            });
          }
        }
      }
    }
    return { segments, lines };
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

  function nearestStreetPoint(
    centroid,
    streetIndex,
    maxDist,
    requireSegmentInside,
    options
  ) {
    if (!streetIndex || !streetIndex.segments.length) return null;
    const requireInterior = Boolean(options && options.requireInterior);
    const px = centroid[0];
    const py = centroid[1];
    const cx = Math.floor(px / STREET_CELL_DEG);
    const cy = Math.floor(py / STREET_CELL_DEG);
    const cellRing = Math.max(1, Math.ceil(maxDist / (STREET_CELL_DEG * 105000)));
    const segments = streetIndex.segments;
    let best = null;
    let bestDist = maxDist;
    for (let dx = -cellRing; dx <= cellRing; dx += 1) {
      for (let dy = -cellRing; dy <= cellRing; dy += 1) {
        const bucket = streetIndex.index.get(`${cx + dx}:${cy + dy}`);
        if (!bucket) continue;
        for (let k = 0; k < bucket.length; k += 1) {
          const segmentIndex = bucket[k];
          const segment = segments[segmentIndex];
          const a = segment[0];
          const b = segment[1];
          const ax = (a[0] - px) * M_PER_DEG_LNG;
          const ay = (a[1] - py) * M_PER_DEG_LAT;
          const bx = (b[0] - px) * M_PER_DEG_LNG;
          const by = (b[1] - py) * M_PER_DEG_LAT;
          const ddx = bx - ax;
          const ddy = by - ay;
          const denom = ddx * ddx + ddy * ddy;
          if (denom === 0) continue;
          const rawT = -(ax * ddx + ay * ddy) / denom;
          if (requireInterior && (rawT <= 0.002 || rawT >= 0.998)) continue;
          const t = Math.max(0, Math.min(1, rawT));
          const qx = ax + t * ddx;
          const qy = ay + t * ddy;
          const dist = Math.hypot(qx, qy);
          if (dist >= bestDist) continue;
          const snap = [px + qx / M_PER_DEG_LNG, py + qy / M_PER_DEG_LAT];
          if (!topology.pointInBoundary(snap[0], snap[1])) continue;
          if (requireSegmentInside && !segmentInsideBoundary(centroid, snap)) continue;
          bestDist = dist;
          best = {
            snap,
            distanceMeters: dist,
            segmentIndex,
            segmentStart: a,
            segmentEnd: b,
            t,
            rawT,
            segmentLengthM: Math.sqrt(denom)
          };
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

  function rectRing(centerLng, centerLat, widthM, heightM) {
    const hw = widthM / 2 / M_PER_DEG_LNG;
    const hh = heightM / 2 / M_PER_DEG_LAT;
    const corners = [
      [centerLng - hw, centerLat - hh],
      [centerLng + hw, centerLat - hh],
      [centerLng + hw, centerLat + hh],
      [centerLng - hw, centerLat + hh],
      [centerLng - hw, centerLat - hh]
    ];
    return corners.map((pt) => [round8(pt[0]), round8(pt[1])]);
  }

  function buildStreetDtStructures(id, lng, lat) {
    const parts = [
      { part: 'plinth', tone: 'pad', width: 2.2, height: 1.6, top: 0.6, base: 0 },
      { part: 'tank', tone: 'transformer', width: 2.2, height: 1.6, top: 3.2, base: 0.6 },
      { part: 'bushing', tone: 'gantry', width: 0.5, height: 0.4, top: 4.0, base: 3.2 }
    ];
    const features = [];
    for (let i = 0; i < parts.length; i += 1) {
      const p = parts[i];
      const ring = rectRing(lng, lat, p.width, p.height);
      for (let k = 0; k < ring.length; k += 1) {
        if (!topology.pointInBoundary(ring[k][0], ring[k][1])) return null;
      }
      features.push({
        type: 'Feature',
        id: `STDT-${id}-${p.part}`,
        properties: {
          id: `STDT-${id}-${p.part}`,
          assetId: id,
          dtId: id,
          group: 'street_dt',
          part: p.part,
          tone: p.tone,
          height: p.top,
          base: p.base
        },
        geometry: { type: 'Polygon', coordinates: [ring] }
      });
    }
    return features;
  }

  function kvaForId(id) {
    const bucket = hash32(`${id}:kva`) % 3;
    if (bucket === 0) return 100;
    if (bucket === 1) return 250;
    return 500;
  }

  function offsetPerpendicular(point, segmentStart, segmentEnd, meters, side) {
    const dx = (segmentEnd[0] - segmentStart[0]) * M_PER_DEG_LNG;
    const dy = (segmentEnd[1] - segmentStart[1]) * M_PER_DEG_LAT;
    const len = Math.hypot(dx, dy);
    if (len < 0.01) return null;
    const nx = (-dy / len) * side;
    const ny = (dx / len) * side;
    return [
      round6(point[0] + (nx * meters) / M_PER_DEG_LNG),
      round6(point[1] + (ny * meters) / M_PER_DEG_LAT)
    ];
  }

  function buildStreetDts(candidates, streetIndex, zoom) {
    const counts = new Map();
    for (let i = 0; i < candidates.length; i += 1) {
      const c = candidates[i];
      const cx = Math.floor(c.centroid[0] / STREET_DT_CELL_DEG);
      const cy = Math.floor(c.centroid[1] / STREET_DT_CELL_DEG);
      const key = `${cx}:${cy}`;
      counts.set(key, (counts.get(key) || 0) + 1);
    }
    const records = [];
    const structures = [];
    const nodes = [];
    const spurs = [];
    const cellKeys = Array.from(counts.keys()).sort((a, b) => {
      const pa = a.split(':').map(Number);
      const pb = b.split(':').map(Number);
      return pa[1] - pb[1] || pa[0] - pb[0];
    });
    for (let k = 0; k < cellKeys.length; k += 1) {
      const cellKey = cellKeys[k];
      const count = counts.get(cellKey) || 0;
      let template = streetDtPlacementCache.get(cellKey) || null;
      if (!template) {
        if (count < STREET_DT_MIN_BUILDINGS) continue;
        const parts = cellKey.split(':').map(Number);
        const centerLng = (parts[0] + 0.5) * STREET_DT_CELL_DEG;
        const centerLat = (parts[1] + 0.5) * STREET_DT_CELL_DEG;
        if (!topology.pointInBoundary(centerLng, centerLat)) continue;
        const anchor = [centerLng, centerLat];
        const streetHit = streetIndex
          ? nearestStreetPoint(anchor, streetIndex, STREET_DT_CELL_SPACING_M, true)
          : null;
        if (!streetHit) continue;
        const snap = [round6(streetHit.snap[0]), round6(streetHit.snap[1])];
        if (!topology.pointInBoundary(snap[0], snap[1])) continue;
        const nearestWard = topology.nearestDT(snap[0], snap[1]);
        if (!nearestWard || !nearestWard.dt) continue;
        if (nearestWard.distanceMeters < STREET_DT_MIN_STATIC_DIST_M) continue;
        const parent = nearestWard.dt;
        const parentCoord = [round6(parent.lng), round6(parent.lat)];
        const id = `DT-ST-${Math.round(centerLat * 1000)}-${Math.round(centerLng * 1000)}`;
        let placement = null;
        const candidateOffsets = [STREET_DT_OFFSET_M, 4, 0];
        const sides = [1, -1];
        for (let si = 0; si < sides.length && !placement; si += 1) {
          for (let oi = 0; oi < candidateOffsets.length && !placement; oi += 1) {
            const offsetM = candidateOffsets[oi];
            const dtPoint =
              offsetM === 0
                ? [snap[0], snap[1]]
                : offsetPerpendicular(
                    snap,
                    streetHit.segmentStart,
                    streetHit.segmentEnd,
                    offsetM,
                    sides[si]
                  );
            if (!dtPoint || !topology.pointInBoundary(dtPoint[0], dtPoint[1])) continue;
            if (!segmentInsideBoundary(snap, dtPoint)) continue;
            const tapLengthM = localMeters(dtPoint[0], dtPoint[1], snap[0], snap[1]);
            if (tapLengthM > STREET_DT_TAP_MAX_M) continue;
            const structureFeatures = buildStreetDtStructures(id, dtPoint[0], dtPoint[1]);
            if (!structureFeatures) continue;
            placement = {
              point: dtPoint,
              tapCoordinates: [[dtPoint[0], dtPoint[1]], snap],
              tapLengthM,
              structures: structureFeatures
            };
          }
        }
        if (!placement) continue;
        if (
          records.some(
            (rec) =>
              localMeters(placement.point[0], placement.point[1], rec.lng, rec.lat) <
              STREET_DT_MIN_STATIC_DIST_M
          )
        ) {
          continue;
        }
        if (!segmentInsideBoundary(parentCoord, placement.point)) continue;
        const kva = kvaForId(id);
        const loadPct = 42 + (hash32(`${id}:load`) % 43);
        const zoneId = parent.zoneId || '';
        const zoneName = parent.zoneName || 'Greater Chennai';
        const name = `Street DT ${zoneName} ${id.slice(-5)}`;
        const label = `TX ${kva} kVA`;
        const badge = `${kva} kVA · 11kV/415V`;
        const dtPoint = placement.point;
        const spurLengthM = localMeters(parentCoord[0], parentCoord[1], dtPoint[0], dtPoint[1]);
        const metered = hash32(`${id}:meter`) % 100 < 35;
        template = {
          cellKey,
          id,
          lng: dtPoint[0],
          lat: dtPoint[1],
          coordinates: [dtPoint[0], dtPoint[1]],
          roadPoint: [snap[0], snap[1]],
          roadLng: snap[0],
          roadLat: snap[1],
          tapCoordinates: placement.tapCoordinates,
          tapLengthM: round1(placement.tapLengthM),
          name,
          label,
          badge,
          zoneId,
          zoneName,
          kva,
          loadPct,
          metered,
          parent,
          parentId: parent.id,
          parentName: parent.name,
          parentLabel: parent.label || parent.id,
          parentLng: parentCoord[0],
          parentLat: parentCoord[1],
          spurCoordinates: [parentCoord, dtPoint],
          spurLengthM: round1(spurLengthM),
          structures: placement.structures
        };
        streetDtPlacementCache.set(cellKey, template);
      }
      const rec = {
        id: template.id,
        lng: template.lng,
        lat: template.lat,
        coordinates: [template.lng, template.lat],
        roadLng: template.roadLng,
        roadLat: template.roadLat,
        roadPoint: [template.roadLng, template.roadLat],
        tapCoordinates: template.tapCoordinates,
        tapLengthM: template.tapLengthM,
        name: template.name,
        label: template.label,
        badge: template.badge,
        zoneId: template.zoneId,
        zoneName: template.zoneName,
        cellKey,
        kva: template.kva,
        loadPct: template.loadPct,
        connectedHomes: count,
        parentId: template.parentId,
        parentName: template.parentName,
        parentLabel: template.parentLabel,
        parentLng: template.parentLng,
        parentLat: template.parentLat,
        spurCoordinates: template.spurCoordinates,
        spurLengthM: template.spurLengthM,
        metered: template.metered,
        rank: 80
      };
      records.push(rec);
      for (let s = 0; s < template.structures.length; s += 1) {
        structures.push(template.structures[s]);
      }
      nodes.push({
        type: 'Feature',
        id: template.id,
        properties: {
          ...rec,
          assetId: template.id,
          kind: 'street_dt',
          category: 'street_dt',
          group: 'street_dt',
          kindLabel: 'Street-Level Distribution Transformer (11 kV / 415 V)',
          voltage: '11/0.415 kV',
          capacity: `${template.kva} kVA`,
          sensorStatus: template.metered
            ? 'Metered — Ecrio iota-e'
            : 'Unmetered — M4 WLS',
          status: `Load ${template.loadPct}% · ${count} homes`,
          operator: 'TANGEDCO',
          icon: 'gm-street-dt',
          role: `Local street transformer feeding ${count} visible buildings`,
          badge: template.badge
        },
        geometry: { type: 'Point', coordinates: [template.lng, template.lat] }
      });
      spurs.push({
        type: 'Feature',
        id: `SPUR-${template.id}`,
        properties: {
          id: `SPUR-${template.id}`,
          assetId: template.id,
          dtId: template.id,
          kind: 'street_dt_spur',
          voltage: '11',
          tier: 5,
          from: template.parentId,
          to: template.id,
          name: `11 kV spur ${template.parentLabel} → ${template.id}`,
          lengthM: template.spurLengthM,
          oriented: 'upstream-downstream'
        },
        geometry: {
          type: 'LineString',
          coordinates: template.spurCoordinates
        }
      });
      if (records.length >= 260) break;
    }
    return {
      records,
      nodes: { type: 'FeatureCollection', features: nodes },
      structures: { type: 'FeatureCollection', features: structures },
      spurs: { type: 'FeatureCollection', features: spurs },
      zoom
    };
  }

  function nearestStreetDtIndex(records) {
    const index = new Map();
    for (let i = 0; i < records.length; i += 1) {
      const key = `${Math.floor(records[i].lng / STREET_CELL_DEG)}:${Math.floor(
        records[i].lat / STREET_CELL_DEG
      )}`;
      let bucket = index.get(key);
      if (!bucket) {
        bucket = [];
        index.set(key, bucket);
      }
      bucket.push(records[i]);
    }
    return {
      find(lng, lat) {
        if (!records.length) return null;
        const cx = Math.floor(lng / STREET_CELL_DEG);
        const cy = Math.floor(lat / STREET_CELL_DEG);
        let best = null;
        let bestDist = Infinity;
        for (let dx = -2; dx <= 2; dx += 1) {
          for (let dy = -2; dy <= 2; dy += 1) {
            const bucket = index.get(`${cx + dx}:${cy + dy}`);
            if (!bucket) continue;
            for (let i = 0; i < bucket.length; i += 1) {
              const d = localMeters(lng, lat, bucket[i].lng, bucket[i].lat);
              if (d < bestDist) {
                bestDist = d;
                best = bucket[i];
              }
            }
          }
        }
        if (best) return { rec: best, distanceMeters: bestDist };
        for (let i = 0; i < records.length; i += 1) {
          const d = localMeters(lng, lat, records[i].lng, records[i].lat);
          if (d < bestDist) {
            bestDist = d;
            best = records[i];
          }
        }
        return best ? { rec: best, distanceMeters: bestDist } : null;
      }
    };
  }

  function makeCandidateInfo(centroid, areaM2, props, key, link, infill) {
    const isInfill = Boolean(infill);
    const height = buildingHeight(props);
    const cls = classifyBuilding(areaM2, height);
    const loadKw = estimateLoadKw(areaM2, height, cls.density);
    const status = buildMeterStatus(key);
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
      classification: isInfill ? 'Estimated Home / Shop (OSM gap infill)' : cls.label,
      loadKw,
      infill: isInfill,
      metered: status.metered,
      meterStatus: status.meterStatus,
      sensorStatus: status.sensorStatus,
      streetDtId: link.streetDtId || null,
      streetDtName: link.streetDtName || null,
      streetDtKva: link.streetDtKva || null,
      streetDtLoadPct: link.streetDtLoadPct || null,
      streetDtDistanceM: link.streetDtDistanceM === undefined ? null : link.streetDtDistanceM,
      wardMasterDtId: link.wardMasterDtId || null,
      wardMasterName: link.wardMasterName || null,
      dtId: link.dtId || null,
      dtName: link.dtName || 'No transformer',
      dtZone: link.dtZone || '',
      dtDistanceM: link.dtDistanceM === undefined ? 0 : round1(link.dtDistanceM),
      servingKind: link.servingKind || 'ward_dt',
      kva: link.kva || 250,
      loadPct: link.loadPct === undefined ? null : link.loadPct,
      connection: link.connection || null,
      streetSnapDistanceM:
        link.streetSnapDistanceM === undefined ? null : link.streetSnapDistanceM,
      streetMain: link.streetMain || null,
      drop: link.drop || null,
      source: isInfill
        ? 'Street-frontage infill home (OSM coverage gap)'
        : '3D City Building polygon',
      buildingProps: {
        render_height: props.render_height ?? null,
        height: props.height ?? null
      }
    };
  }

  function enrichInfo(info) {
    if (!info) return null;
    const trace = info.dtId ? topology.traceUpstream(info.dtId) : null;
    const dtNode = info.dtId ? topology.getNode(info.dtId) : null;
    const streetNode = info.streetDtId ? topology.getNode(info.streetDtId) : null;
    const wardNode = info.wardMasterDtId ? topology.getNode(info.wardMasterDtId) : null;
    return {
      ...info,
      dt: dtNode,
      streetDtNode: streetNode,
      wardMasterNode: wardNode,
      upstreamChain: dtNode && Array.isArray(dtNode.upstreamChain) ? dtNode.upstreamChain.slice() : [],
      trace
    };
  }

  function makeLineFeature(id, coords, props) {
    return {
      type: 'Feature',
      id,
      properties: { id, ...props },
      geometry: { type: 'LineString', coordinates: coords }
    };
  }

  function getStreetMainForInfo(info) {
    if (!info || !info.drop || !Array.isArray(info.drop) || !info.drop[0]) return null;
    if (state.roadPathCache.has(info.id)) return state.roadPathCache.get(info.id);
    let path = null;
    const dropPoint = info.drop[0];
    const rec = info.streetDtId ? state.streetDtById.get(info.streetDtId) : null;
    if (rec && rec.roadPoint) {
      const roadPath = findStreetPath(rec.roadPoint, dropPoint);
      if (roadPath && roadPath.length >= 2) {
        path = [[round6(rec.lng), round6(rec.lat)], ...roadPath];
      }
    } else if (info.dtId) {
      const node = topology.getNode(info.dtId);
      if (node && state.streetIndex) {
        const startHit = nearestStreetPoint([node.lng, node.lat], state.streetIndex, 220, false);
        if (startHit) {
          const roadPath = findStreetPath(startHit.snap, dropPoint);
          if (roadPath && roadPath.length >= 2) path = roadPath;
        }
      }
    }
    state.roadPathCache.set(info.id, path);
    return path;
  }

  function getBuildingTrace(info) {
    if (!info) return DROP_FC_EMPTY;
    const features = [];
    if (info.drop) {
      features.push(
        makeLineFeature(`DROP-${info.id}`, info.drop, {
          assetId: info.id,
          buildingId: info.id,
          kind: 'building_drop',
          voltage: '415',
          tier: 6,
          name: `415 V building drop ${info.id}`,
          oriented: 'upstream-downstream'
        })
      );
    }
    const streetMain = getStreetMainForInfo(info);
    if (streetMain) {
      features.push(
        makeLineFeature(`MAIN-${info.id}`, streetMain, {
          assetId: info.id,
          buildingId: info.id,
          streetDtId: info.streetDtId,
          dtId: info.dtId,
          servingKind: info.servingKind,
          kind: 'street_415v_main',
          voltage: '415',
          tier: 6,
          name: `415 V street main → ${info.id}`,
          oriented: 'upstream-downstream'
        })
      );
    }
    const trace = info.dtId ? topology.traceUpstream(info.dtId) : null;
    if (trace) {
      trace.segments.features.forEach((feature) => {
        features.push(feature);
      });
    }
    return { type: 'FeatureCollection', features };
  }

  function clearSources(map) {
    const ids = [
      'grid-building-drops',
      'grid-building-meters',
      'grid-street-415v-mains',
      'grid-street-dt-nodes',
      'grid-street-dt-3d',
      'grid-street-dt-spurs'
    ];
    ids.forEach((id) => {
      const src = map.getSource(id);
      if (src) src.setData(EMPTY_FC);
    });
  }

  function lineRunsInsideBoundary(coordinates) {
    if (!Array.isArray(coordinates) || coordinates.length < 2) return [];
    const runs = [];
    let current = [];
    for (let i = 0; i < coordinates.length; i += 1) {
      const point = coordinates[i];
      const inside = topology.pointInBoundary(point[0], point[1]);
      if (!inside) {
        if (current.length >= 2) runs.push(current);
        current = [];
        continue;
      }
      if (!current.length) {
        current.push(point);
        continue;
      }
      const prev = coordinates[i - 1];
      const midLng = (prev[0] + point[0]) / 2;
      const midLat = (prev[1] + point[1]) / 2;
      if (!topology.pointInBoundary(prev[0], prev[1]) || !topology.pointInBoundary(midLng, midLat)) {
        if (current.length >= 2) runs.push(current);
        current = [point];
        continue;
      }
      current.push(point);
    }
    if (current.length >= 2) runs.push(current);
    return runs;
  }

  function buildRoadMainFeatures(streetLines) {
    const features = [];
    let seq = 0;
    for (let i = 0; i < streetLines.length; i += 1) {
      const line = streetLines[i];
      const runs = lineRunsInsideBoundary(line.coordinates);
      for (let r = 0; r < runs.length; r += 1) {
        seq += 1;
        const coords = runs[r].map((pt) => [round6(pt[0]), round6(pt[1])]);
        if (coords.length < 2) continue;
        features.push(
          makeLineFeature(`MAIN-ROAD-${seq}`, coords, {
            kind: 'street_415v_main',
            voltage: '415',
            tier: 6,
            roadClass: line.roadClass || '',
            name: `415 V street main (${line.roadClass || 'street'})`,
            oriented: 'upstream-downstream'
          })
        );
      }
    }
    return features;
  }

  function buildStreetDtTapFeatures(streetDts) {
    const features = [];
    for (let i = 0; i < streetDts.length; i += 1) {
      const rec = streetDts[i];
      if (!Array.isArray(rec.tapCoordinates) || rec.tapCoordinates.length < 2) continue;
      features.push(
        makeLineFeature(`TAP-${rec.id}`, rec.tapCoordinates, {
          assetId: rec.id,
          dtId: rec.id,
          kind: 'street_dt_tap',
          voltage: '415',
          tier: 6,
          name: `415 V street tap ${rec.id}`,
          lengthM: rec.tapLengthM || 0,
          oriented: 'upstream-downstream'
        })
      );
    }
    return features;
  }

  function streetNodeKey(pt) {
    return `${round6(pt[0])},${round6(pt[1])}`;
  }

  function ensureStreetGraph() {
    if (
      state.streetGraph &&
      state.streetGraph.segmentCount === state.streetSegments.length &&
      state.streetGraph.source === state.streetSegments
    ) {
      return state.streetGraph;
    }
    const adj = new Map();
    const coords = new Map();
    const segments = state.streetSegments;
    function addEdge(aKey, bKey, weight) {
      let bucket = adj.get(aKey);
      if (!bucket) {
        bucket = [];
        adj.set(aKey, bucket);
      }
      bucket.push({ to: bKey, weight });
    }
    for (let i = 0; i < segments.length; i += 1) {
      const a = segments[i][0];
      const b = segments[i][1];
      if (!topology.pointInBoundary(a[0], a[1]) || !topology.pointInBoundary(b[0], b[1])) continue;
      const midLng = (a[0] + b[0]) / 2;
      const midLat = (a[1] + b[1]) / 2;
      if (!topology.pointInBoundary(midLng, midLat)) continue;
      const ka = streetNodeKey(a);
      const kb = streetNodeKey(b);
      if (ka === kb) continue;
      const weight = localMeters(a[0], a[1], b[0], b[1]);
      if (!coords.has(ka)) coords.set(ka, [a[0], a[1]]);
      if (!coords.has(kb)) coords.set(kb, [b[0], b[1]]);
      addEdge(ka, kb, weight);
      addEdge(kb, ka, weight);
    }
    state.streetGraph = { adj, coords, segmentCount: segments.length, source: segments };
    return state.streetGraph;
  }

  function findStreetPath(startCoord, endCoord) {
    if (
      !startCoord ||
      !endCoord ||
      !state.streetIndex ||
      !state.streetSegments.length ||
      !state.streetSegments.length
    ) {
      return null;
    }
    const startHit = nearestStreetPoint(startCoord, state.streetIndex, 6, false);
    const endHit = nearestStreetPoint(endCoord, state.streetIndex, 6, false);
    if (!startHit || !endHit) return null;
    const startSnap = [round6(startHit.snap[0]), round6(startHit.snap[1])];
    const endSnap = [round6(endHit.snap[0]), round6(endHit.snap[1])];
    if (localMeters(startSnap[0], startSnap[1], endSnap[0], endSnap[1]) < 0.5) {
      return [startSnap, endSnap];
    }
    if (startHit.segmentIndex === endHit.segmentIndex) {
      return [startSnap, endSnap];
    }
    const graph = ensureStreetGraph();
    const startKeys = [
      [streetNodeKey(startHit.segmentStart), startHit.segmentStart],
      [streetNodeKey(startHit.segmentEnd), startHit.segmentEnd]
    ];
    const endKeys = [
      [streetNodeKey(endHit.segmentStart), endHit.segmentStart],
      [streetNodeKey(endHit.segmentEnd), endHit.segmentEnd]
    ];
    const endSet = new Set(endKeys.filter((pair) => graph.adj.has(pair[0])).map((pair) => pair[0]));
    if (!endSet.size) return null;
    const gScore = new Map();
    const prev = new Map();
    const heap = [];
    function heapPush(item) {
      heap.push(item);
      let idx = heap.length - 1;
      while (idx > 0) {
        const parent = (idx - 1) >> 1;
        if (heap[parent].f <= item.f) break;
        heap[idx] = heap[parent];
        idx = parent;
      }
      heap[idx] = item;
    }
    function heapPop() {
      if (!heap.length) return null;
      const top = heap[0];
      const last = heap.pop();
      if (heap.length && last) {
        let idx = 0;
        while (true) {
          const left = idx * 2 + 1;
          const right = left + 1;
          let smallest = idx;
          if (left < heap.length && heap[left].f < heap[smallest].f) smallest = left;
          if (right < heap.length && heap[right].f < heap[smallest].f) smallest = right;
          if (smallest === idx) break;
          const swap = heap[idx];
          heap[idx] = heap[smallest];
          heap[smallest] = swap;
          idx = smallest;
        }
        heap[idx] = last;
      }
      return top;
    }
    for (let i = 0; i < startKeys.length; i += 1) {
      const key = startKeys[i][0];
      if (!graph.adj.has(key)) continue;
      const coord = startKeys[i][1];
      const cost = localMeters(startSnap[0], startSnap[1], coord[0], coord[1]);
      if (cost < (gScore.get(key) ?? Infinity)) {
        gScore.set(key, cost);
        prev.set(key, null);
        heapPush({
          key,
          g: cost,
          f: cost + localMeters(coord[0], coord[1], endSnap[0], endSnap[1])
        });
      }
    }
    if (!heap.length) return null;
    let goalKey = null;
    let goalCost = Infinity;
    let iterations = 0;
    while (heap.length && iterations < 60000) {
      iterations += 1;
      const current = heapPop();
      if (!current) break;
      if (current.g > (gScore.get(current.key) ?? Infinity) + 1e-6) continue;
      if (endSet.has(current.key)) {
        const coord = graph.coords.get(current.key);
        const totalCost =
          current.g +
          (coord ? localMeters(coord[0], coord[1], endSnap[0], endSnap[1]) : 0);
        if (totalCost < goalCost) {
          goalCost = totalCost;
          goalKey = current.key;
        }
        if (current.f >= goalCost) break;
      }
      if (goalKey && current.f >= goalCost) break;
      const edges = graph.adj.get(current.key) || [];
      for (let e = 0; e < edges.length; e += 1) {
        const edge = edges[e];
        const nextG = current.g + edge.weight;
        if (nextG >= (gScore.get(edge.to) ?? Infinity)) continue;
        const nextCoord = graph.coords.get(edge.to);
        if (!nextCoord) continue;
        gScore.set(edge.to, nextG);
        prev.set(edge.to, current.key);
        heapPush({
          key: edge.to,
          g: nextG,
          f: nextG + localMeters(nextCoord[0], nextCoord[1], endSnap[0], endSnap[1])
        });
      }
    }
    if (!goalKey) return null;
    const chainKeys = [];
    let cursor = goalKey;
    while (cursor) {
      chainKeys.push(cursor);
      cursor = prev.get(cursor) || null;
    }
    chainKeys.reverse();
    const path = [startSnap];
    for (let i = 0; i < chainKeys.length; i += 1) {
      const coord = graph.coords.get(chainKeys[i]);
      if (!coord) continue;
      const rounded = [round6(coord[0]), round6(coord[1])];
      const last = path[path.length - 1];
      if (!last || localMeters(last[0], last[1], rounded[0], rounded[1]) > 0.15) {
        path.push(rounded);
      }
    }
    const last = path[path.length - 1];
    if (!last || localMeters(last[0], last[1], endSnap[0], endSnap[1]) > 0.15) {
      path.push(endSnap);
    }
    return path;
  }

  function refresh(force) {
    const map = state.map;
    if (!map) return getStats();
    const dropsSource = map.getSource('grid-building-drops');
    const metersSource = map.getSource('grid-building-meters');
    const mainsSource = map.getSource('grid-street-415v-mains');
    const dtNodesSource = map.getSource('grid-street-dt-nodes');
    const dt3dSource = map.getSource('grid-street-dt-3d');
    const spurSource = map.getSource('grid-street-dt-spurs');
    if (
      !dropsSource ||
      !metersSource ||
      !mainsSource ||
      !dtNodesSource ||
      !dt3dSource ||
      !spurSource
    ) {
      return getStats();
    }
    const zoom = map.getZoom();
    const streetActive =
      state.enabled && zoom >= MIN_STREET_ZOOM && Boolean(map.getLayer('3d-city-buildings'));
    if (!streetActive) {
      clearSources(map);
      topology.setStreetDts([]);
      state.infoByKey = new Map();
      state.infoById = new Map();
      state.lastBuildings = [];
      state.streetDts = [];
      state.streetDtById = new Map();
      state.streetSegments = [];
      state.streetIndex = null;
      state.streetGraph = null;
      state.roadPathCache = new Map();
      state.stats = {
        ...emptyStats(),
        zoom: Math.round(zoom * 100) / 100,
        boundaryVertices: topology.boundary.length - 1
      };
      if (typeof state.options.onSpurs === 'function') state.options.onSpurs(EMPTY_FC);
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
    const canvas = map.getCanvas();
    const width = canvas.clientWidth || window.innerWidth;
    const height = canvas.clientHeight || window.innerHeight;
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
        const lng = metrics.centroid[0];
        const lat = metrics.centroid[1];
        const screen = map.project([lng, lat]);
        if (!topology.pointInBoundary(lng, lat)) continue;
        rawPartCount += 1;
        const key = quantKey(lng, lat);
        const distanceToCenter = localMeters(centerX, centerY, lng, lat);
        const candidate = {
          key,
          centroid: metrics.centroid,
          areaM2: metrics.areaM2,
          props,
          distanceToCenter,
          screenX: screen.x,
          screenY: screen.y,
          infill: Boolean(props.__infill)
        };
        const existing = unique.get(key);
        if (!existing || candidate.areaM2 > existing.areaM2) unique.set(key, candidate);
      }
    }
    const allBuildings = Array.from(unique.values()).sort(
      (a, b) => a.distanceToCenter - b.distanceToCenter
    );
    const isOnScreen = (b) =>
      b.screenX >= -14 && b.screenX <= width + 14 && b.screenY >= -14 && b.screenY <= height + 14;
    const visibleBuildings = allBuildings.filter(isOnScreen);
    const bufferBuildings = allBuildings.filter((b) => !isOnScreen(b));
    const streetNetwork = visibleBuildings.length
      ? extractStreetNetwork()
      : { segments: [], lines: [] };
    const streetSegments = streetNetwork.segments;
    const streetLines = streetNetwork.lines;
    const streetIndex = streetSegments.length ? buildStreetIndex(streetSegments) : null;
    state.streetSegments = streetSegments;
    state.streetIndex = streetIndex;
    state.streetGraph = null;
    state.roadPathCache = new Map();
    const streetBundle = buildStreetDts(visibleBuildings, streetIndex, zoom);
    const streetDts = streetBundle.records;
    state.streetDts = streetDts;
    state.streetDtById = new Map(streetDts.map((rec) => [rec.id, rec]));
    topology.setStreetDts(streetDts);
    dtNodesSource.setData(streetBundle.nodes);
    dt3dSource.setData(streetBundle.structures);
    spurSource.setData(streetBundle.spurs);
    if (typeof state.options.onSpurs === 'function') state.options.onSpurs(streetBundle.spurs);

    if (zoom < MIN_BUILDING_ZOOM || !visibleBuildings.length) {
      dropsSource.setData(EMPTY_FC);
      metersSource.setData(EMPTY_FC);
      mainsSource.setData(EMPTY_FC);
      state.infoByKey = new Map();
      state.infoById = new Map();
      state.lastBuildings = [];
      state.roadPathCache = new Map();
      state.stats = {
        ...emptyStats(),
        streetDtsActive: streetDts.length,
        uniqueBuildings: unique.size,
        queriedBuildings: rawPartCount,
        streetSegments: streetSegments.length,
        refreshMs: Math.round((performance.now() - started) * 10) / 10,
        zoom: Math.round(zoom * 100) / 100,
        boundaryVertices: topology.boundary.length - 1,
        lastRefreshAt: Date.now()
      };
      notify();
      return getStats();
    }
    const cap = zoom >= HIGH_CAP_ZOOM ? MAX_BUILDINGS_HIGH_ZOOM : MAX_BUILDINGS_LOW_ZOOM;
    let selected;
    if (visibleBuildings.length > cap) {
      const buckets = Array.from({ length: 36 }, () => []);
      for (let i = 0; i < visibleBuildings.length; i += 1) {
        const b = visibleBuildings[i];
        const col = Math.max(0, Math.min(5, Math.floor((b.screenX / width) * 6)));
        const row = Math.max(0, Math.min(5, Math.floor((b.screenY / height) * 6)));
        buckets[row * 6 + col].push(b);
      }
      const chosen = [];
      let layerIndex = 0;
      while (chosen.length < cap) {
        let added = false;
        for (let c = 0; c < 36 && chosen.length < cap; c += 1) {
          if (layerIndex < buckets[c].length) {
            chosen.push(buckets[c][layerIndex]);
            added = true;
          }
        }
        if (!added) break;
        layerIndex += 1;
      }
      selected = chosen.sort((a, b) => a.distanceToCenter - b.distanceToCenter);
    } else {
      selected = visibleBuildings.concat(
        bufferBuildings.slice(0, Math.max(0, cap - visibleBuildings.length))
      );
      selected.sort((a, b) => a.distanceToCenter - b.distanceToCenter);
    }
    const dtIndex = nearestStreetDtIndex(streetDts);
    const dropFeatures = [];
    const meterFeatures = [];
    const streetMainFeatures = buildRoadMainFeatures(streetLines).concat(
      buildStreetDtTapFeatures(streetDts)
    );
    const infoByKey = new Map();
    const infoById = new Map();
    const quadrants = [0, 0, 0, 0];
    let meteredCount = 0;
    let streetConnected = 0;
    let streetDtConnected = 0;
    let dtFallback = 0;
    for (let i = 0; i < selected.length; i += 1) {
      const cand = selected[i];
      const centroid = cand.centroid;
      const staticNearest = topology.nearestDT(centroid[0], centroid[1]);
      const streetNearest = dtIndex ? dtIndex.find(centroid[0], centroid[1]) : null;
      const useStreetDt =
        Boolean(streetNearest && streetNearest.rec) &&
        (!staticNearest || streetNearest.distanceMeters <= staticNearest.distanceMeters);
      const servingRec = useStreetDt ? streetNearest.rec : null;
      const staticDt = staticNearest ? staticNearest.dt : null;
      const servingId = useStreetDt
        ? servingRec.id
        : staticDt
          ? staticDt.id
          : null;
      if (!servingId) continue;
      if (!streetIndex) continue;
      const streetHit = nearestStreetPoint(
        centroid,
        streetIndex,
        MAX_BUILDING_DROP_M,
        true,
        { requireInterior: true }
      );
      if (!streetHit || streetHit.distanceMeters > MAX_BUILDING_DROP_M) continue;
      if (!segmentInsideBoundary(streetHit.snap, centroid)) continue;
      const drop = [
        [round6(streetHit.snap[0]), round6(streetHit.snap[1])],
        [round6(centroid[0]), round6(centroid[1])]
      ];
      const dropLengthM = localMeters(drop[0][0], drop[0][1], drop[1][0], drop[1][1]);
      if (dropLengthM > MAX_BUILDING_DROP_M) continue;
      const segDx = (streetHit.segmentEnd[0] - streetHit.segmentStart[0]) * M_PER_DEG_LNG;
      const segDy = (streetHit.segmentEnd[1] - streetHit.segmentStart[1]) * M_PER_DEG_LAT;
      const dropDx = (drop[1][0] - drop[0][0]) * M_PER_DEG_LNG;
      const dropDy = (drop[1][1] - drop[0][1]) * M_PER_DEG_LAT;
      const segLen = Math.hypot(segDx, segDy);
      if (segLen < 0.01 || dropLengthM < 0.25) continue;
      const perpendicularSin = Math.abs(segDx * dropDx + segDy * dropDy) / (segLen * dropLengthM);
      if (perpendicularSin > 0.02) continue;
      const connection = '415 V street main';
      const dropMeta = {
        streetDtId: servingRec ? servingRec.id : null,
        streetDtName: servingRec ? servingRec.name : null,
        streetDtKva: servingRec ? servingRec.kva : null,
        streetDtLoadPct: servingRec ? servingRec.loadPct : null,
        streetDtDistanceM: streetNearest ? round1(streetNearest.distanceMeters) : null,
        wardMasterDtId: servingRec ? servingRec.parentId : staticDt ? staticDt.id : null,
        wardMasterName: servingRec ? servingRec.parentName : staticDt ? staticDt.name : null,
        dtId: servingId,
        dtName: servingRec ? servingRec.name : staticDt ? staticDt.name : '',
        dtZone: servingRec ? servingRec.zoneName : staticDt ? staticDt.zoneName : '',
        dtDistanceM: useStreetDt
          ? streetNearest.distanceMeters
          : staticNearest
            ? staticNearest.distanceMeters
            : 0,
        servingKind: useStreetDt ? 'street_dt' : 'ward_dt',
        kva: useStreetDt ? servingRec.kva : 250,
        loadPct: useStreetDt ? servingRec.loadPct : null,
        connection,
        streetSnapDistanceM: round1(dropLengthM),
        streetMain: null,
        drop
      };
      const info = makeCandidateInfo(
        centroid,
        cand.areaM2,
        cand.props,
        cand.key,
        dropMeta,
        Boolean(cand.infill)
      );
      infoById.set(info.id, info);
      infoByKey.set(cand.key, info);
      dropFeatures.push(
        makeLineFeature(`DROP-${info.id}`, info.drop, {
          assetId: info.id,
          buildingId: info.id,
          buildingKey: info.key,
          kind: 'building_drop',
          voltage: '415 V',
          connection: info.connection,
          streetDtId: info.streetDtId,
          wardMasterDtId: info.wardMasterDtId,
          dtId: info.dtId,
          kva: info.kva,
          loadPct: info.loadPct,
          servingKind: info.servingKind,
          zoneName: info.dtZone,
          loadKw: info.loadKw,
          areaM2: info.areaM2,
          heightM: info.heightM,
          metered: info.metered,
          meterStatus: info.meterStatus,
          sensorStatus: info.sensorStatus,
          infill: Boolean(info.infill),
          oriented: 'upstream-downstream'
        })
      );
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
          streetDtId: info.streetDtId,
          wardMasterDtId: info.wardMasterDtId,
          dtId: info.dtId,
          kva: info.kva,
          loadPct: info.loadPct,
          servingKind: info.servingKind,
          zoneName: info.dtZone,
          infill: Boolean(info.infill)
        },
        geometry: { type: 'Point', coordinates: [round6(centroid[0]), round6(centroid[1])] }
      });
      if (info.metered) meteredCount += 1;
      streetConnected += 1;
      if (info.servingKind === 'street_dt') streetDtConnected += 1;
      else dtFallback += 1;
      if (isOnScreen(cand)) {
        const q = (cand.screenX >= width / 2 ? 1 : 0) + (cand.screenY >= height / 2 ? 2 : 0);
        quadrants[q] += 1;
      }
    }
    dropsSource.setData({ type: 'FeatureCollection', features: dropFeatures });
    metersSource.setData({ type: 'FeatureCollection', features: meterFeatures });
    mainsSource.setData({ type: 'FeatureCollection', features: streetMainFeatures });
    state.infoByKey = infoByKey;
    state.infoById = infoById;
    state.lastBuildings = Array.from(infoByKey.values()).sort(
      (a, b) =>
        localMeters(centerX, centerY, a.lng, a.lat) -
        localMeters(centerX, centerY, b.lng, b.lat)
    );
    const total = dropFeatures.length;
    state.stats = {
      viewportBuildingsWired: total,
      viewportMeters: meterFeatures.length,
      streetMains: streetMainFeatures.length,
      streetDtsActive: streetDts.length,
      meteredCount,
      unmeteredCount: total - meteredCount,
      meteredPercent: total ? Math.round((meteredCount / total) * 1000) / 10 : 0,
      streetConnected,
      streetDtConnected,
      dtFallback,
      queriedBuildings: rawPartCount,
      uniqueBuildings: unique.size,
      visibleBuildings: visibleBuildings.length,
      infillHomes: dropFeatures.filter((f) => f.properties.infill).length,
      quadrantCounts: quadrants,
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
      const staticNearest = topology.nearestDT(
        fallbackHit.metrics.centroid[0],
        fallbackHit.metrics.centroid[1]
      );
      const info = makeCandidateInfo(
        fallbackHit.metrics.centroid,
        fallbackHit.metrics.areaM2,
        fallbackHit.props,
        fallbackHit.key,
        {
          dtId: staticNearest && staticNearest.dt ? staticNearest.dt.id : null,
          dtName: staticNearest && staticNearest.dt ? staticNearest.dt.name : 'Ward Master DT',
          dtZone: staticNearest && staticNearest.dt ? staticNearest.dt.zoneName : '',
          dtDistanceM: staticNearest ? staticNearest.distanceMeters : 0,
          servingKind: 'ward_dt',
          kva: 250,
          connection: '415 V service drop',
          drop: null,
          streetMain: null
        }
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

  function getStats() {
    return { ...state.stats };
  }

  function getStreetDts() {
    return state.streetDts.slice();
  }

  function getStreetDt(id) {
    return state.streetDtById.get(id) || null;
  }

  function getBuildingsForStreetDt(streetDtId) {
    if (!streetDtId) return [];
    const out = [];
    state.infoByKey.forEach((info) => {
      if (info.streetDtId === streetDtId || info.dtId === streetDtId) out.push(enrichInfo(info));
    });
    return out;
  }

  function getStreetDtFeed(streetDtId) {
    const homes = getBuildingsForStreetDt(streetDtId);
    const features = [];
    homes.forEach((info) => {
      if (info.drop) {
        features.push(
          makeLineFeature(`DROP-${info.id}`, info.drop, {
            assetId: info.id,
            buildingId: info.id,
            streetDtId,
            kind: 'building_drop',
            voltage: '415',
            tier: 6
          })
        );
      }
    });
    const node = topology.getStreetDt(streetDtId);
    if (node && state.infoByKey.size) {
      homes.forEach((info) => {
        features.push({
          type: 'Feature',
          id: `MTR-TRACE-${info.id}`,
          properties: {
            assetId: info.id,
            buildingId: info.id,
            streetDtId,
            kind: 'served_home_meter',
            tier: 6
          },
          geometry: { type: 'Point', coordinates: [info.lng, info.lat] }
        });
      });
    }
    return {
      streetDtId,
      homes,
      features: { type: 'FeatureCollection', features }
    };
  }

  function reset() {
    if (state.map) {
      const map = state.map;
      const ids = [
        'grid-building-drops',
        'grid-building-meters',
        'grid-street-415v-mains',
        'grid-street-dt-nodes',
        'grid-street-dt-3d',
        'grid-street-dt-spurs'
      ];
      ids.forEach((id) => {
        const src = map.getSource(id);
        if (src) src.setData(EMPTY_FC);
      });
    }
    if (typeof state.options.onSpurs === 'function') state.options.onSpurs(EMPTY_FC);
    topology.setStreetDts([]);
    state.infoByKey = new Map();
    state.infoById = new Map();
    state.lastBuildings = [];
    state.streetDts = [];
    state.streetDtById = new Map();
    state.streetSegments = [];
    state.streetIndex = null;
    state.streetGraph = null;
    state.roadPathCache = new Map();
    state.stats = emptyStats();
    state.lastSig = '';
  }

  window.GRIDMIND_BUILDING_CONNECTOR = {
    version: '6.2-step02.5',
    MIN_STREET_ZOOM,
    MIN_BUILDING_ZOOM,
    MAX_BUILDINGS,
    MAX_BUILDINGS_LOW_ZOOM,
    MAX_BUILDINGS_HIGH_ZOOM,
    STREET_SEARCH_M,
    MAX_BUILDING_DROP_M,
    STREET_DT_OFFSET_M,
    STREET_DT_TAP_MAX_M,
    STREET_DT_CELL_DEG,
    STREET_DT_MIN_BUILDINGS,
    STREET_DT_MIN_STATIC_DIST_M,
    STREET_CELL_DEG,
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
    getStreetDts,
    getStreetDt,
    getBuildingsForStreetDt,
    getStreetDtFeed,
    reset,
    getBuildings: () => state.lastBuildings.slice(),
    getState: () => ({
      enabled: state.enabled,
      lastSig: state.lastSig,
      infoCount: state.infoByKey.size,
      streetDtCount: state.streetDts.length,
      stats: getStats()
    })
  };
})();
