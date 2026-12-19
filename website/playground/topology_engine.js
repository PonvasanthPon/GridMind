/*
 * GRIDMIND · Greater Chennai 6-Tier Topology Engine
 * Pure static JS: spatial index for Ward DTs, upstream path tracing and
 * network inventory stats over window.GRIDMIND_CHENNAI_DISTRIBUTION.
 */
(function () {
  'use strict';

  const dist = window.GRIDMIND_CHENNAI_DISTRIBUTION;
  const base = window.GRIDMIND_CHENNAI_DATA;
  if (!dist || !base) {
    console.error('[GRIDMIND] topology engine requires grid + distribution data');
    return;
  }

  const boundary = base.maskBoundary || [];
  const M_PER_DEG_LAT = 110700;
  const COS_LAT = Math.cos((13.07 * Math.PI) / 180);
  const M_PER_DEG_LNG = 111320 * COS_LAT;
  const DT_CELL = 0.01;

  let minLng = Infinity;
  let minLat = Infinity;
  let maxLng = -Infinity;
  let maxLat = -Infinity;
  for (let i = 0; i < boundary.length - 1; i += 1) {
    const pt = boundary[i];
    if (pt[0] < minLng) minLng = pt[0];
    if (pt[0] > maxLng) maxLng = pt[0];
    if (pt[1] < minLat) minLat = pt[1];
    if (pt[1] > maxLat) maxLat = pt[1];
  }

  const EDGE_BUCKETS = 32;
  const edgeBuckets = Array.from({ length: EDGE_BUCKETS }, () => []);
  for (let i = 0; i < boundary.length - 1; i += 1) {
    const yi = boundary[i][1];
    const yj = boundary[i + 1][1];
    const lo = Math.min(yi, yj);
    const hi = Math.max(yi, yj);
    const b0 = Math.max(0, Math.min(EDGE_BUCKETS - 1, Math.floor(((lo - minLat) / (maxLat - minLat)) * EDGE_BUCKETS)));
    const b1 = Math.max(0, Math.min(EDGE_BUCKETS - 1, Math.floor(((hi - minLat) / (maxLat - minLat)) * EDGE_BUCKETS)));
    for (let b = b0; b <= b1; b += 1) edgeBuckets[b].push(i);
  }

  function pointInBoundary(lng, lat) {
    if (lng < minLng || lng > maxLng || lat < minLat || lat > maxLat) return false;
    const bucketIndex = Math.max(
      0,
      Math.min(EDGE_BUCKETS - 1, Math.floor(((lat - minLat) / (maxLat - minLat)) * EDGE_BUCKETS))
    );
    const edges = edgeBuckets[bucketIndex];
    let inside = false;
    for (let e = 0; e < edges.length; e += 1) {
      const i = edges[e];
      const xi = boundary[i][0];
      const yi = boundary[i][1];
      const xj = boundary[i + 1][0];
      const yj = boundary[i + 1][1];
      if ((yi > lat) !== (yj > lat)) {
        const xCross = ((xj - xi) * (lat - yi)) / (yj - yi) + xi;
        if (lng < xCross) inside = !inside;
      }
    }
    return inside;
  }

  function haversineMeters(a, b) {
    const lat1 = (a[1] * Math.PI) / 180;
    const lat2 = (b[1] * Math.PI) / 180;
    const dLat = lat2 - lat1;
    const dLng = ((b[0] - a[0]) * Math.PI) / 180;
    const h =
      Math.sin(dLat / 2) ** 2 + Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLng / 2) ** 2;
    return 2 * 6371000 * Math.asin(Math.min(1, Math.sqrt(h)));
  }

  function localDistanceMeters(lng, lat, targetLng, targetLat) {
    const dx = (targetLng - lng) * M_PER_DEG_LNG;
    const dy = (targetLat - lat) * M_PER_DEG_LAT;
    return Math.hypot(dx, dy);
  }

  function featureToNode(feature) {
    const props = feature.properties || {};
    const coords = feature.geometry && feature.geometry.coordinates
      ? feature.geometry.coordinates
      : [props.lng, props.lat];
    const id = String(props.id || props.assetId || feature.id);
    const node = {
      ...props,
      id,
      assetId: props.assetId || id,
      lng: coords[0],
      lat: coords[1],
      coordinates: [coords[0], coords[1]],
      nodeType: 'asset',
      upstreamChain: Array.isArray(props.upstreamChain) ? props.upstreamChain : [id]
    };
    return node;
  }

  const nodes = new Map();
  const edges = new Map();
  const ties = new Map();
  const streetDts = new Map();
  const streetSpurs = new Map();
  const dtList = [];
  const dtGrid = new Map();

  function addNodeFeature(feature, isDt) {
    const node = featureToNode(feature);
    if (isDt) {
      node.nodeType = 'dt';
      node.zoneId = node.zoneId || 'Z00';
      node.zoneName = node.zoneName || 'Greater Chennai';
      dtList.push(node);
    }
    nodes.set(node.id, node);
  }

  (dist.nodes.features || []).forEach((feature) => addNodeFeature(feature, false));
  (dist.dts.features || []).forEach((feature) => addNodeFeature(feature, true));
  (dist.ties.features || []).forEach((feature) => {
    const props = feature.properties || {};
    const coords = feature.geometry.coordinates;
    const tie = {
      ...props,
      id: String(props.id || props.code),
      lng: coords[0],
      lat: coords[1],
      coordinates: [coords[0], coords[1]],
      nodeType: 'tie'
    };
    ties.set(tie.id, tie);
  });

  (dist.edges.features || []).forEach((feature) => {
    const props = feature.properties || {};
    const coords = feature.geometry && feature.geometry.coordinates
      ? feature.geometry.coordinates
      : props.coordinates || [];
    const edge = {
      ...props,
      id: String(props.id || feature.id),
      coordinates: coords
    };
    edges.set(edge.id, edge);
  });

  function cellKey(lng, lat) {
    return `${Math.floor(lng / DT_CELL)}:${Math.floor(lat / DT_CELL)}`;
  }

  dtList.forEach((dt, index) => {
    dt.dtIndex = index;
    const key = cellKey(dt.lng, dt.lat);
    if (!dtGrid.has(key)) dtGrid.set(key, []);
    dtGrid.get(key).push(dt);
  });

  function nearestDT(lng, lat) {
    if (!dtList.length) return null;
    const cx = Math.floor(lng / DT_CELL);
    const cy = Math.floor(lat / DT_CELL);
    let best = null;
    let bestDist = Infinity;
    for (let ring = 0; ring <= 4; ring += 1) {
      for (let dx = -ring; dx <= ring; dx += 1) {
        for (let dy = -ring; dy <= ring; dy += 1) {
          if (ring > 0 && Math.max(Math.abs(dx), Math.abs(dy)) !== ring) continue;
          const bucket = dtGrid.get(`${cx + dx}:${cy + dy}`);
          if (!bucket) continue;
          for (let i = 0; i < bucket.length; i += 1) {
            const dt = bucket[i];
            const d = localDistanceMeters(lng, lat, dt.lng, dt.lat);
            if (d < bestDist) {
              bestDist = d;
              best = dt;
            }
          }
        }
      }
      if (best && ring >= 1) break;
    }
    if (!best) {
      for (let i = 0; i < dtList.length; i += 1) {
        const dt = dtList[i];
        const d = localDistanceMeters(lng, lat, dt.lng, dt.lat);
        if (d < bestDist) {
          bestDist = d;
          best = dt;
        }
      }
    }
    return best ? { dt: best, distanceMeters: bestDist } : null;
  }

  function findEdgeBetween(aId, bId) {
    const candidates = [];
    const a = nodes.get(aId);
    const b = nodes.get(bId);
    edges.forEach((edge) => {
      const match =
        (edge.from === aId && edge.to === bId) || (edge.from === bId && edge.to === aId);
      if (match) candidates.push(edge);
    });
    if (!candidates.length) return null;
    const targetVoltage = a && a.parentId === bId ? a.tier : b && b.parentId === aId ? b.tier : 0;
    candidates.sort((x, y) => {
      const xt = Math.abs(Number(x.tier || 0) - Number(targetVoltage));
      const yt = Math.abs(Number(y.tier || 0) - Number(targetVoltage));
      return xt - yt;
    });
    return candidates[0];
  }

  function makeChainNode(n) {
    return {
      id: n.id,
      name: n.name,
      label: n.label,
      kind: n.kind,
      kindLabel: n.kindLabel || '',
      voltage: n.voltage,
      tier: n.graphTier || n.tier || 0,
      zoneId: n.zoneId || '',
      zoneName: n.zoneName || '',
      coordinates: n.coordinates,
      lng: n.lng,
      lat: n.lat,
      capacity: n.capacity || '',
      kva: n.kva || null,
      loadPct: n.loadPct || null,
      connectedHomes: n.connectedHomes || null,
      parentId: n.parentId || null,
      role: n.role || '',
      operator: n.operator || ''
    };
  }

  function traceStreetDt(id) {
    const sd = streetDts.get(id);
    if (!sd) return null;
    const parentTrace = traceUpstream(sd.parentId);
    const spur = streetSpurs.get(id);
    const features = [];
    const hops = [];
    if (spur) {
      features.push({
        type: 'Feature',
        id: `trace-${spur.id}`,
        properties: {
          ...spur.properties,
          edgeId: spur.properties.id,
          step: 0
        },
        geometry: spur.geometry
      });
      const parentNode = nodes.get(sd.parentId);
      hops.push({
        edgeId: spur.properties.id,
        childId: sd.id,
        parentId: sd.parentId,
        childName: sd.name,
        parentName: parentNode ? parentNode.name : sd.parentId,
        voltage: '11',
        tier: 5,
        kind: 'street_dt_spur',
        lengthM: spur.properties.lengthM || 0
      });
    }
    if (parentTrace) {
      parentTrace.segments.features.forEach((feature, idx) => {
        features.push({
          ...feature,
          properties: { ...feature.properties, step: features.length, substep: idx }
        });
      });
      parentTrace.hops.forEach((hop) => hops.push(hop));
    }
    const chain = [sd.id, ...(parentTrace ? parentTrace.chain : [sd.parentId])];
    const chainNodes = [makeChainNode(sd), ...(parentTrace ? parentTrace.chainNodes : [])];
    return {
      nodeId: sd.id,
      node: sd,
      chain,
      chainNodes,
      hops,
      segments: { type: 'FeatureCollection', features },
      hopsCount: features.length,
      rootId: parentTrace ? parentTrace.rootId : sd.parentId,
      rootName: parentTrace ? parentTrace.rootName : '',
      reachesBulk400kV: Boolean(parentTrace && parentTrace.reachesBulk400kV),
      traceType: 'street-dt',
      lengthM: hops.reduce((sum, hop) => sum + Number(hop.lengthM || 0), 0)
    };
  }

  function traceUpstream(nodeId) {
    if (streetDts.has(nodeId)) return traceStreetDt(nodeId);
    let node = nodes.get(nodeId);
    if (!node && ties.has(nodeId)) {
      const tie = ties.get(nodeId);
      node = nodes.get(tie.from) || null;
    }
    if (!node) return null;
    const chain = Array.isArray(node.upstreamChain) && node.upstreamChain.length
      ? node.upstreamChain.slice()
      : [node.id];
    const features = [];
    const hops = [];
    for (let i = 0; i < chain.length - 1; i += 1) {
      const childId = chain[i];
      const parentId = chain[i + 1];
      const child = nodes.get(childId);
      let edge = child && child.parentEdgeId ? edges.get(String(child.parentEdgeId)) : null;
      if (!edge) edge = findEdgeBetween(childId, parentId);
      if (!edge) continue;
      features.push({
        type: 'Feature',
        id: `trace-${edge.id}`,
        properties: {
          id: edge.id,
          edgeId: edge.id,
          name: edge.name || edge.id,
          voltage: String(edge.voltage || ''),
          tier: Number(edge.tier || 0),
          kind: edge.kind || 'feeder',
          from: edge.from,
          to: edge.to,
          childId,
          parentId,
          oriented: edge.oriented || 'upstream-downstream',
          step: i
        },
        geometry: {
          type: 'LineString',
          coordinates: edge.coordinates
        }
      });
      hops.push({
        edgeId: edge.id,
        childId,
        parentId,
        childName: child ? child.name : childId,
        parentName: nodes.get(parentId) ? nodes.get(parentId).name : parentId,
        voltage: String(edge.voltage || ''),
        tier: Number(edge.tier || 0),
        kind: edge.kind || 'feeder',
        lengthM: edge.lengthM || 0
      });
    }
    const chainNodes = chain
      .map((id) => nodes.get(id))
      .filter(Boolean)
      .map((n) => makeChainNode(n));
    const rootId = chain[chain.length - 1];
    const root = nodes.get(rootId);
    return {
      nodeId: node.id,
      node,
      chain,
      chainNodes,
      hops,
      segments: { type: 'FeatureCollection', features },
      hopsCount: features.length,
      rootId,
      rootName: root ? root.name : rootId,
      reachesBulk400kV: Boolean(root && (root.graphTier === 1 || root.voltage === '400 kV')),
      traceType: 'static',
      lengthM: hops.reduce((sum, hop) => sum + Number(hop.lengthM || 0), 0)
    };
  }

  function setStreetDts(records) {
    streetDts.clear();
    streetSpurs.clear();
    const list = Array.isArray(records) ? records : [];
    for (let i = 0; i < list.length; i += 1) {
      const rec = list[i];
      if (!rec || !rec.id || !nodes.has(rec.parentId)) continue;
      const parent = nodes.get(rec.parentId);
      const node = {
        ...rec,
        assetId: rec.id,
        kind: 'street_dt',
        category: 'street_dt',
        kindLabel: 'Street-Level Distribution Transformer (11 kV / 415 V)',
        group: 'street_dt',
        icon: 'gm-street-dt',
        voltage: '11/0.415 kV',
        capacity: `${rec.kva} kVA`,
        sensorStatus: rec.metered ? 'Metered — Ecrio iota-e' : 'Unmetered — M4 WLS',
        status: `Load ${rec.loadPct}% · ${rec.connectedHomes} homes`,
        operator: 'TANGEDCO',
        role: `11 kV / 415 V street transformer · fed from ${parent.name}`,
        coordinates: [rec.lng, rec.lat],
        graphTier: 5,
        parentId: rec.parentId,
        parentName: parent.name,
        parentEdgeId: `SPUR-${rec.id}`,
        upstreamChain: [rec.id, ...(parent.upstreamChain || [rec.parentId])],
        osm: false,
        source: 'derived-street-dt'
      };
      streetDts.set(rec.id, node);
      if (Array.isArray(rec.spurCoordinates) && rec.spurCoordinates.length >= 2) {
        streetSpurs.set(rec.id, {
          type: 'Feature',
          id: `SPUR-${rec.id}`,
          properties: {
            id: `SPUR-${rec.id}`,
            assetId: rec.id,
            name: `11 kV spur ${parent.label || parent.id} → ${rec.label || rec.id}`,
            voltage: '11',
            tier: 5,
            kind: 'street_dt_spur',
            from: rec.parentId,
            to: rec.id,
            lengthM: rec.spurLengthM || 0,
            oriented: 'upstream-downstream'
          },
          geometry: { type: 'LineString', coordinates: rec.spurCoordinates }
        });
      }
    }
  }

  function clearStreetDts() {
    streetDts.clear();
    streetSpurs.clear();
  }

  function countBy(list, key) {
    const out = {};
    list.forEach((item) => {
      const value = String(item[key] || 'unknown');
      out[value] = (out[value] || 0) + 1;
    });
    return out;
  }

  function getNetworkStats() {
    const stats = dist.stats || {};
    const nodeFeatures = Array.from(nodes.values());
    const edgeList = Array.from(edges.values());
    const dts = dtList.length;
    const electricalEdges = edgeList.filter((e) => e.kind !== 'tie');
    return {
      version: '6.2-step02',
      plants: stats.plants || 0,
      powerPlants: stats.powerPlants || 0,
      ehtGates: stats.ehtGates || 0,
      substations400: stats.substations400 || 0,
      substations230: stats.substations230 || 0,
      substations110: stats.substations110 || 0,
      distribution33: stats.distribution33 || 0,
      substations:
        (stats.substations400 || 0) +
        (stats.substations230 || 0) +
        (stats.substations110 || 0) +
        (stats.distribution33 || 0),
      wardDts: dts,
      derSites: stats.derSites || 0,
      derBreakdown: stats.derBreakdown || {},
      ties: ties.size,
      edges: edgeList.length,
      feeders: edgeList.filter((e) => e.kind !== 'tie').length,
      backboneEdges: electricalEdges.filter((e) => Number(e.tier) <= 3).length,
      flowEdges: edgeList.filter((e) => e.flow).length,
      structures: stats.structures || 0,
      zones: (dist.zones || []).length,
      totalNodes: nodeFeatures.length,
      dtsByZone: countBy(dtList, 'zoneId'),
      nodesByKind: countBy(nodeFeatures, 'kind'),
      edgesByTier: countBy(edgeList, 'tier'),
      edgesByVoltage: countBy(edgeList, 'voltage'),
      edgesByKind: countBy(edgeList, 'kind'),
      osmByTier: stats.osmByTier || {},
      liveStreetDts: streetDts.size,
      osm: (dist.meta && dist.meta.overpass && dist.meta.overpass.osm) || {},
      overpass: {
        status: dist.meta && dist.meta.overpass ? dist.meta.overpass.status : 'fallback',
        mirror: dist.meta && dist.meta.overpass ? dist.meta.overpass.mirror : null,
        rawElements: dist.meta && dist.meta.overpass ? dist.meta.overpass.rawElements : 0
      },
      boundaryVertices: Math.max(0, boundary.length - 1)
    };
  }

  function getNode(id) {
    return nodes.get(id) || streetDts.get(id) || null;
  }

  function getEdge(id) {
    return edges.get(id) || null;
  }

  function getEdgesForNode(id) {
    const out = [];
    edges.forEach((edge) => {
      if (edge.from === id || edge.to === id) out.push(edge);
    });
    return out;
  }

  function dijkstraSnapshot() {
    // Reserved for Step 3 FLISR switching simulations: lightweight adjacency view.
    const adjacency = new Map();
    nodes.forEach((_node, id) => adjacency.set(id, []));
    edges.forEach((edge) => {
      if (edge.kind === 'tie') return;
      if (adjacency.has(edge.from)) adjacency.get(edge.from).push(edge.id);
      if (adjacency.has(edge.to)) adjacency.get(edge.to).push(edge.id);
    });
    return adjacency;
  }

  function getDownstreamSubgraph(assetId) {
    const rootId = String(assetId || '');
    const nodeIds = new Set();
    const edgeIds = new Set();
    if (!rootId) return { nodeIds: [], edgeIds: [] };
    if (nodes.has(rootId) || streetDts.has(rootId)) nodeIds.add(rootId);
    const isDescendant = (node) => {
      if (!node) return false;
      if (node.id === rootId || node.parentId === rootId) return true;
      return Array.isArray(node.upstreamChain) && node.upstreamChain.includes(rootId);
    };
    nodes.forEach((node, id) => {
      if (id === rootId || isDescendant(node)) {
        nodeIds.add(id);
        if (node.parentEdgeId) edgeIds.add(String(node.parentEdgeId));
      }
    });
    streetDts.forEach((sd, id) => {
      if (id === rootId || isDescendant(sd)) {
        nodeIds.add(id);
        edgeIds.add(`SPUR-${id}`);
      }
    });
    streetSpurs.forEach((spur, id) => {
      const props = (spur && spur.properties) || {};
      if (props.to === rootId || props.from === rootId) edgeIds.add(String(props.id || id));
      else if (nodeIds.has(String(props.to || props.assetId || ''))) edgeIds.add(String(props.id || id));
    });
    edges.forEach((edge, id) => {
      if (edge.kind === 'tie') return;
      if (nodeIds.has(String(edge.from)) || nodeIds.has(String(edge.to))) edgeIds.add(id);
    });
    nodeIds.forEach((id) => {
      const n = nodes.get(id);
      if (n && n.parentEdgeId) edgeIds.add(String(n.parentEdgeId));
    });
    return { nodeIds: Array.from(nodeIds), edgeIds: Array.from(edgeIds) };
  }

  window.GRIDMIND_TOPOLOGY = {
    version: '6.2-step02',
    getDownstreamSubgraph,
    boundary,
    nodes,
    edges,
    ties,
    dtList,
    streetDts,
    streetSpurs,
    zones: dist.zones || [],
    pointInBoundary,
    isInside: pointInBoundary,
    haversineMeters,
    distanceMeters: haversineMeters,
    localDistanceMeters,
    nearestDT,
    traceUpstream,
    setStreetDts,
    clearStreetDts,
    getStreetDts: () => Array.from(streetDts.values()),
    getStreetDt: (id) => streetDts.get(id) || null,
    getStreetSpur: (id) => streetSpurs.get(id) || null,
    getNetworkStats,
    getNode,
    getEdge,
    getEdgesForNode,
    dijkstraSnapshot
  };
})();
