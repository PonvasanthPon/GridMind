// GRIDMIND × Ecrio Executive Showcase — unified single-context Three.js WebGL2 stage engine.
// One persistent <canvas id="gm-webgl-canvas"> renders five scissor-viewport scenes (Act 1..5)
// with OrbitControls, raycast inspection, camera tweens, reduced-motion handling, and
// a zero-crash Canvas2D schematic fallback if WebGL2 or the pinned Three.js CDN is unavailable.

import { FOUR_LEVEL_ANALYSIS, GRIDMIND_MODULES } from './showcase_data.js';

const STAGE_IDS = ['act1', 'act2', 'act3', 'act4', 'act5'];

function clamp(value, min, max) {
  return Math.max(min, Math.min(max, value));
}

function getContainers() {
  const map = {};
  for (const id of STAGE_IDS) {
    map[id] = document.getElementById(`stage-${id}`);
  }
  return map;
}

export async function initThreeStages(options = {}) {
  const params = new URLSearchParams(window.location.search);
  const forceFallback = params.get('renderer') === 'canvas2d';
  let THREE = null;
  let OrbitControls = null;

  if (!forceFallback) {
    try {
      THREE = await import('three');
      const orbitModule = await import('three/addons/controls/OrbitControls.js');
      OrbitControls = orbitModule.OrbitControls;
    } catch (error) {
      THREE = null;
      OrbitControls = null;
    }
  }

  if (THREE && OrbitControls) {
    try {
      const probe = document.createElement('canvas');
      const gl = probe.getContext('webgl2');
      if (!gl) throw new Error('WebGL2 unavailable');
      const lose = gl.getExtension('WEBGL_lose_context');
      if (lose) lose.loseContext();
      return createWebGLManager(THREE, OrbitControls, options);
    } catch (error) {
      // Graceful fallback below — never surface a console error.
    }
  }

  return createFallbackManager(options);
}

function createWebGLManager(THREE, OrbitControls, options) {
  const containers = getContainers();
  for (const id of STAGE_IDS) {
    if (!containers[id]) throw new Error(`Missing stage container for ${id}`);
  }

  const canvas = document.getElementById('gm-webgl-canvas');
  if (!canvas) throw new Error('Missing WebGL canvas');

  const renderer = new THREE.WebGLRenderer({
    canvas,
    antialias: true,
    alpha: true,
    powerPreference: 'high-performance'
  });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.15;
  renderer.setScissorTest(true);
  renderer.setClearColor(0x000000, 0);
  document.documentElement.dataset.renderer = 'webgl2';

  const reducedQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
  let reducedMotion = reducedQuery.matches;
  if (reducedQuery.addEventListener) {
    reducedQuery.addEventListener('change', (event) => {
      reducedMotion = event.matches;
    });
  }

  // ---------- Shared procedural material library ----------
  const shared = {
    chassis: new THREE.MeshStandardMaterial({ color: 0x252525, roughness: 0.42, metalness: 0.62 }),
    subsurface: new THREE.MeshStandardMaterial({ color: 0x16161A, roughness: 0.68, metalness: 0.25 }),
    glassNeutral: new THREE.MeshPhysicalMaterial({
      color: 0x94A3B8,
      transparent: true,
      opacity: 0.16,
      roughness: 0.15,
      metalness: 0.1,
      transmission: 0.0
    }),
    emeraldGlow: new THREE.MeshStandardMaterial({
      color: 0x10B981,
      emissive: 0x10B981,
      emissiveIntensity: 1.4,
      roughness: 0.25,
      metalness: 0.2
    }),
    faultRedGlow: new THREE.MeshStandardMaterial({
      color: 0xEF4444,
      emissive: 0xEF4444,
      emissiveIntensity: 1.8,
      roughness: 0.2,
      metalness: 0.2
    }),
    ecrioCyanGlow: new THREE.MeshStandardMaterial({
      color: 0x38BDF8,
      emissive: 0x38BDF8,
      emissiveIntensity: 1.5,
      roughness: 0.22,
      metalness: 0.25
    }),
    cityLit: new THREE.MeshStandardMaterial({
      color: 0x334155,
      emissive: 0x10B981,
      emissiveIntensity: 0.35,
      roughness: 0.5,
      metalness: 0.3
    }),
    cityBlackout: new THREE.MeshStandardMaterial({
      color: 0x18181B,
      emissive: 0x000000,
      emissiveIntensity: 0.0,
      roughness: 0.85,
      metalness: 0.1
    }),
    porcelain: new THREE.MeshStandardMaterial({ color: 0xE2E8F0, roughness: 0.4, metalness: 0.1 }),
    slateMetal: new THREE.MeshStandardMaterial({ color: 0x334155, roughness: 0.4, metalness: 0.55 }),
    darkMetal: new THREE.MeshStandardMaterial({ color: 0x1A1A1F, roughness: 0.5, metalness: 0.55 })
  };

  function addEdgeOutline(mesh, color = 0xFFFFFF, opacity = 0.18) {
    const edges = new THREE.EdgesGeometry(mesh.geometry, 25);
    const line = new THREE.LineSegments(
      edges,
      new THREE.LineBasicMaterial({ color, transparent: true, opacity })
    );
    mesh.add(line);
    return line;
  }

  function makeBox(w, h, d, material, x = 0, y = 0, z = 0, outline = true, outlineColor = 0xFFFFFF, outlineOpacity = 0.18) {
    const mesh = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), material);
    mesh.position.set(x, y, z);
    if (outline) addEdgeOutline(mesh, outlineColor, outlineOpacity);
    return mesh;
  }

  function makeCylinder(radiusTop, radiusBottom, height, segments, material, x = 0, y = 0, z = 0, outline = false) {
    const mesh = new THREE.Mesh(new THREE.CylinderGeometry(radiusTop, radiusBottom, height, segments), material);
    mesh.position.set(x, y, z);
    if (outline) addEdgeOutline(mesh, 0xFFFFFF, 0.16);
    return mesh;
  }

  function makeTorus(radius, tube, material, radialSegments = 8, tubularSegments = 32) {
    return new THREE.Mesh(new THREE.TorusGeometry(radius, tube, radialSegments, tubularSegments), material);
  }

  function connectSegment(a, b, radius, material) {
    const va = new THREE.Vector3(a[0], a[1], a[2]);
    const vb = new THREE.Vector3(b[0], b[1], b[2]);
    const dir = new THREE.Vector3().subVectors(vb, va);
    const length = dir.length();
    const mesh = new THREE.Mesh(new THREE.CylinderGeometry(radius, radius, length, 8), material);
    mesh.position.copy(va).add(vb).multiplyScalar(0.5);
    mesh.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), dir.normalize());
    return mesh;
  }

  function addLighting(scene, rimColor = 0x10B981) {
    const hemi = new THREE.HemisphereLight(0xE2E8F0, 0x0E0E10, 0.85);
    scene.add(hemi);
    const key = new THREE.DirectionalLight(0xFFFFFF, 1.35);
    key.position.set(8, 14, 10);
    scene.add(key);
    const rim = new THREE.DirectionalLight(rimColor, 0.65);
    rim.position.set(-10, 6, -8);
    scene.add(rim);
    const fill = new THREE.AmbientLight(0xFFFFFF, 0.12);
    scene.add(fill);
    const grid = new THREE.GridHelper(22, 22, 0x2A2A32, 0x1C1C22);
    grid.position.y = -0.02;
    grid.material.transparent = true;
    grid.material.opacity = 0.35;
    scene.add(grid);
    return { hemi, key, rim, fill, grid };
  }

  function makeTooltip(container) {
    let el = container.querySelector('.stage-tooltip');
    if (!el) {
      el = document.createElement('div');
      el.className = 'stage-tooltip';
      container.appendChild(el);
    }
    return el;
  }

  // ---------- Scene 1 · RDGM vs GRIDMIND feeder ----------
  function buildAct1Scene() {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 100);
    const defaultPos = new THREE.Vector3(7.8, 6.2, 8.6);
    const defaultTarget = new THREE.Vector3(0, 0.5, 0);
    camera.position.copy(defaultPos);
    camera.lookAt(defaultTarget);
    addLighting(scene);

    const clickTargets = [];
    const base = makeBox(14, 0.14, 9, shared.subsurface, 0, 0.02, 0);
    scene.add(base);

    // Primary 110/33 kV substation at x: -4.5, z: 0
    const substation = new THREE.Group();
    substation.position.set(-4.5, 0, 0);
    substation.add(makeBox(2.4, 0.25, 2.8, shared.subsurface, 0, 0.125, 0));
    for (const zOff of [-0.72, 0.72]) {
      const tx = makeBox(0.8, 1.1, 0.8, shared.chassis.clone(), -0.32, 0.86, zOff);
      substation.add(tx);
      for (let i = 0; i < 4; i += 1) {
        const fin = makeBox(0.07, 0.9, 0.2, shared.chassis, -0.1 + i * 0.11, 0.86, zOff + 0.48, false);
        substation.add(fin);
      }
      for (const bx of [-0.12, 0.12]) {
        const bushing = makeCylinder(0.055, 0.075, 0.42, 8, shared.porcelain, -0.32 + bx, 1.62, zOff);
        substation.add(bushing);
      }
    }
    const gantryMat = shared.chassis;
    substation.add(connectSegment([0.92, 0.25, -0.8], [0.92, 2.25, -0.8], 0.06, gantryMat));
    substation.add(connectSegment([0.92, 0.25, 0.8], [0.92, 2.25, 0.8], 0.06, gantryMat));
    substation.add(connectSegment([0.92, 2.25, -0.9], [0.92, 2.25, 0.9], 0.055, gantryMat));
    scene.add(substation);

    // 11 kV ring feeders
    const pNA = [-3.3, 0.6, -1.2];
    const pNB = [-0.5, 0.6, -2.0];
    const pNC = [2.8, 0.6, -1.6];
    const pND = [4.6, 0.6, 0.0];
    const pSA = [-3.3, 0.6, 1.2];
    const pSB = [-0.5, 0.6, 2.0];
    const pSC = [2.8, 0.6, 1.6];
    const pSD = pND;

    const northUpMat = new THREE.MeshStandardMaterial({
      color: 0x3b4b5f,
      emissive: 0x10B981,
      emissiveIntensity: 0.35,
      roughness: 0.4,
      metalness: 0.5
    });
    const northDownMat = new THREE.MeshStandardMaterial({
      color: 0x2a2a30,
      emissive: 0x000000,
      emissiveIntensity: 0,
      roughness: 0.5,
      metalness: 0.4
    });
    const southMat = new THREE.MeshStandardMaterial({
      color: 0x3b4b5f,
      emissive: 0x10B981,
      emissiveIntensity: 0.18,
      roughness: 0.4,
      metalness: 0.5
    });

    scene.add(connectSegment(pNA, pNB, 0.075, northUpMat));
    scene.add(connectSegment(pNB, pNC, 0.075, northDownMat));
    scene.add(connectSegment(pNC, pND, 0.075, northDownMat));
    scene.add(connectSegment(pSA, pSB, 0.075, southMat));
    scene.add(connectSegment(pSB, pSC, 0.075, southMat));
    scene.add(connectSegment(pSC, pSD, 0.075, southMat));

    for (const point of [pNB, pNC, pND]) {
      const node = new THREE.Mesh(new THREE.SphereGeometry(0.12, 12, 10), shared.slateMetal);
      node.position.set(point[0], point[1], point[2]);
      scene.add(node);
    }

    // 6 distribution transformers
    const dtrDefs = [
      { id: 'DTR-1', x: -2.55, z: -1.55, name: 'Anna Nagar Feeder 11 kV', loadPct: 62, tempC: 54, northDown: false, stress: false },
      { id: 'DTR-2', x: -0.5, z: -2.0, name: 'Velachery Feeder 11 kV', loadPct: 118, tempC: 118, northDown: false, stress: true },
      { id: 'DTR-3', x: 1.8, z: -1.72, name: 'Guindy Industrial Spur', loadPct: 71, tempC: 58, northDown: true, stress: false },
      { id: 'DTR-4', x: 3.55, z: -1.05, name: 'Taramani IT Corridor', loadPct: 68, tempC: 56, northDown: true, stress: false },
      { id: 'DTR-5', x: 1.0, z: 1.7, name: 'Adyar Residential Feeder', loadPct: 57, tempC: 52, northDown: false, stress: false },
      { id: 'DTR-6', x: 3.2, z: 1.35, name: 'Velachery South Ring', loadPct: 64, tempC: 53, northDown: false, stress: false }
    ];
    const dtrs = [];
    for (const def of dtrDefs) {
      const group = new THREE.Group();
      group.position.set(def.x, 0, def.z);
      group.add(makeBox(0.78, 0.12, 0.78, shared.subsurface, 0, 0.06, 0));
      const bodyMat = shared.chassis.clone();
      bodyMat.emissive = new THREE.Color(def.stress ? 0xEF4444 : 0x10B981);
      bodyMat.emissiveIntensity = def.stress ? 1.2 : 0.12;
      const body = makeBox(0.5, 0.66, 0.5, bodyMat, 0, 0.48, 0, true, 0xFFFFFF, 0.16);
      group.add(body);
      for (const sx of [-1, 1]) {
        for (let i = 0; i < 3; i += 1) {
          group.add(makeBox(0.055, 0.5, 0.12, shared.chassis, sx * 0.29, 0.48, -0.17 + i * 0.17, false));
        }
      }
      for (const bx of [-0.14, 0, 0.14]) {
        group.add(makeCylinder(0.032, 0.045, 0.22, 8, shared.porcelain, bx, 0.93, 0));
      }
      const ringMat = new THREE.MeshStandardMaterial({
        color: 0x10B981,
        emissive: def.stress ? 0xEF4444 : 0x10B981,
        emissiveIntensity: def.stress ? 1.6 : 0.55,
        roughness: 0.3,
        metalness: 0.3
      });
      const ring = makeTorus(0.47, 0.025, ringMat, 8, 28);
      ring.rotation.x = Math.PI / 2;
      ring.position.y = 0.14;
      group.add(ring);
      const userData = {
        kind: 'dtr',
        id: def.id,
        name: def.name,
        loadPct: def.loadPct,
        tempC: def.tempC,
        tooltip: `${def.id} · ${def.name} · ${def.tempC}°C`
      };
      body.userData = userData;
      clickTargets.push(body);
      scene.add(group);
      dtrs.push({ def, group, body, bodyMat, ring, ringMat, userData });
    }
    const stressDtr = dtrs.find((d) => d.def.stress);

    // Thermal stress shockwave and M1 early-warning sensor ring on DTR-2
    const stressRingMat = new THREE.MeshBasicMaterial({
      color: 0xEF4444,
      transparent: true,
      opacity: 0.55,
      side: THREE.DoubleSide,
      depthWrite: false
    });
    const stressRing = new THREE.Mesh(new THREE.RingGeometry(0.62, 0.78, 44), stressRingMat);
    stressRing.rotation.x = -Math.PI / 2;
    stressRing.position.set(-0.5, 0.16, -2.0);
    scene.add(stressRing);

    const sensorRingMat = new THREE.MeshStandardMaterial({
      color: 0x10B981,
      emissive: 0x10B981,
      emissiveIntensity: 1.4,
      roughness: 0.25,
      metalness: 0.2
    });
    const sensorRing = makeTorus(0.43, 0.035, sensorRingMat, 8, 32);
    sensorRing.rotation.x = Math.PI / 2;
    sensorRing.position.set(-0.5, 1.12, -2.0);
    sensorRing.visible = false;
    scene.add(sensorRing);

    // 3 motorized FLISR switches / tie reclosers
    const switchDefs = [
      { id: 'SW-N1', x: -1.58, y: 0.68, z: -1.77, name: 'North feeder upstream isolation recloser' },
      { id: 'SW-N2', x: 0.55, y: 0.68, z: -1.86, name: 'North feeder downstream isolation recloser' },
      { id: 'SW-TIE', x: 4.6, y: 0.68, z: 0.0, name: 'North–South tie-switch' }
    ];
    const switches = [];
    for (const def of switchDefs) {
      const group = new THREE.Group();
      group.position.set(def.x, def.y, def.z);
      const mat = new THREE.MeshStandardMaterial({
        color: 0x3b4250,
        emissive: 0x000000,
        emissiveIntensity: 0,
        roughness: 0.35,
        metalness: 0.55
      });
      const body = new THREE.Mesh(new THREE.OctahedronGeometry(0.23, 0), mat);
      body.userData = {
        kind: 'switch',
        id: def.id,
        name: def.name,
        tooltip: `${def.id} · ${def.name}`
      };
      clickTargets.push(body);
      group.add(body);
      const ringMat = new THREE.MeshStandardMaterial({
        color: 0x475569,
        emissive: 0x000000,
        emissiveIntensity: 0,
        roughness: 0.3,
        metalness: 0.4
      });
      const ring = makeTorus(0.3, 0.025, ringMat, 8, 24);
      ring.rotation.x = Math.PI / 2;
      ring.position.y = -0.2;
      group.add(ring);
      scene.add(group);
      switches.push({ def, group, body, mat, ringMat, ring });
    }
    const tieSwitch = switches.find((s) => s.def.id === 'SW-TIE');

    // 12 urban city load blocks — 6 north (blackout under RDGM) + 6 south
    const northBlockDefs = [
      [1.25, -2.42, 0.95, 0.55], [1.95, -2.62, 1.45, 0.6], [2.62, -2.34, 2.05, 0.55],
      [3.3, -2.32, 1.1, 0.64], [4.02, -1.92, 1.65, 0.58], [4.28, -1.38, 0.72, 0.5]
    ];
    const southBlockDefs = [
      [0.42, 2.35, 0.9, 0.56], [1.12, 2.58, 1.5, 0.62], [1.82, 2.22, 1.9, 0.56],
      [2.55, 2.45, 1.15, 0.64], [3.28, 2.16, 1.6, 0.58], [4.02, 2.48, 0.82, 0.52]
    ];
    const northBlocks = [];
    const southBlocks = [];
    for (const [x, z, height, width] of northBlockDefs) {
      const mesh = makeBox(width, height, width, shared.cityLit, x, 0.14 + height / 2, z, true, 0x94A3B8, 0.2);
      scene.add(mesh);
      northBlocks.push(mesh);
    }
    for (const [x, z, height, width] of southBlockDefs) {
      const mesh = makeBox(width, height, width, shared.cityLit, x, 0.14 + height / 2, z, true, 0x94A3B8, 0.2);
      scene.add(mesh);
      southBlocks.push(mesh);
    }

    // Animated power particles (18 stalled fault particles + 18 stream particles = 36)
    const curveNorthStall = new THREE.CatmullRomCurve3([
      new THREE.Vector3(pNA[0], pNA[1], pNA[2]),
      new THREE.Vector3(-2.0, 0.6, -1.6),
      new THREE.Vector3(-1.05, 0.6, -1.86),
      new THREE.Vector3(-0.7, 0.6, -1.94)
    ]);
    const curveSouth = new THREE.CatmullRomCurve3([
      new THREE.Vector3(pSA[0], pSA[1], pSA[2]),
      new THREE.Vector3(pSB[0], pSB[1], pSB[2]),
      new THREE.Vector3(pSC[0], pSC[1], pSC[2]),
      new THREE.Vector3(pND[0], pND[1], pND[2])
    ]);
    const curveReroute = new THREE.CatmullRomCurve3([
      new THREE.Vector3(pSA[0], pSA[1], pSA[2]),
      new THREE.Vector3(pSB[0], pSB[1], pSB[2]),
      new THREE.Vector3(pSC[0], pSC[1], pSC[2]),
      new THREE.Vector3(pND[0], pND[1], pND[2]),
      new THREE.Vector3(pNC[0], pNC[1], pNC[2]),
      new THREE.Vector3(1.7, 0.6, -1.65),
      new THREE.Vector3(0.75, 0.6, -1.15)
    ]);

    const particleGeo = new THREE.SphereGeometry(0.07, 8, 8);
    const faultParticleMat = new THREE.MeshBasicMaterial({ color: 0xEF4444 });
    const flowParticleMat = new THREE.MeshBasicMaterial({ color: 0x64748B });
    const faultParticles = new THREE.InstancedMesh(particleGeo, faultParticleMat, 18);
    const flowParticles = new THREE.InstancedMesh(particleGeo, flowParticleMat, 18);
    scene.add(faultParticles);
    scene.add(flowParticles);
    const dummy = new THREE.Object3D();
    const phases = Array.from({ length: 18 }, (_, i) => i / 18);

    const state = { mode: 'rdgm' };

    function applyMode(mode) {
      state.mode = mode;
      const healing = mode === 'gridmind';
      if (healing) {
        northUpMat.emissiveIntensity = 0.65;
        northDownMat.color.setHex(0x0f5f50);
        northDownMat.emissive.setHex(0x10B981);
        northDownMat.emissiveIntensity = 0.7;
        southMat.color.setHex(0x0f5f50);
        southMat.emissive.setHex(0x10B981);
        southMat.emissiveIntensity = 0.75;
        stressRing.visible = false;
        sensorRing.visible = true;
        flowParticleMat.color.setHex(0x10B981);
        faultParticles.visible = false;
      } else {
        northUpMat.emissiveIntensity = 0.32;
        northDownMat.color.setHex(0x2a2a30);
        northDownMat.emissive.setHex(0x000000);
        northDownMat.emissiveIntensity = 0;
        southMat.color.setHex(0x3b4b5f);
        southMat.emissive.setHex(0x10B981);
        southMat.emissiveIntensity = 0.16;
        stressRing.visible = true;
        sensorRing.visible = false;
        flowParticleMat.color.setHex(0x64748B);
        faultParticles.visible = true;
      }
      for (const mesh of northBlocks) {
        mesh.material = healing ? shared.cityLit : shared.cityBlackout;
      }
      for (const sw of switches) {
        const active = healing;
        sw.mat.color.setHex(active ? 0x0f5f50 : 0x3b4250);
        sw.mat.emissive.setHex(active ? 0x10B981 : 0x000000);
        sw.mat.emissiveIntensity = active ? 0.65 : 0;
        sw.ringMat.color.setHex(active ? 0x10B981 : 0x475569);
        sw.ringMat.emissive.setHex(active ? 0x10B981 : 0x000000);
        sw.ringMat.emissiveIntensity = active ? 1.2 : 0;
      }
      for (const d of dtrs) {
        if (d.def.stress) continue;
        const isNorthDown = d.def.northDown;
        if (d.def.northDown && !healing) {
          d.bodyMat.emissive.setHex(0x000000);
          d.bodyMat.emissiveIntensity = 0;
          d.ringMat.color.setHex(0x475569);
          d.ringMat.emissive.setHex(0x000000);
          d.ringMat.emissiveIntensity = 0;
        } else {
          d.bodyMat.emissive.setHex(0x10B981);
          d.bodyMat.emissiveIntensity = isNorthDown ? 0.35 : 0.12;
          d.ringMat.color.setHex(0x10B981);
          d.ringMat.emissive.setHex(0x10B981);
          d.ringMat.emissiveIntensity = 0.55;
        }
      }
    }

    function particleCurvePoint(curve, t, out) {
      curve.getPoint(clamp(t, 0, 1), out);
      return out;
    }

    const tempVec = new THREE.Vector3();

    function update(dt, elapsed) {
      const healing = state.mode === 'gridmind';
      const pulse = reducedMotion ? 0.5 : 0.5 + 0.5 * Math.sin(elapsed * 3.2);
      if (stressDtr) {
        if (healing) {
          stressDtr.bodyMat.emissive.setHex(0x10B981);
          stressDtr.bodyMat.emissiveIntensity = 0.6 + 0.5 * pulse;
          stressDtr.ringMat.color.setHex(0x10B981);
          stressDtr.ringMat.emissive.setHex(0x10B981);
          stressDtr.ringMat.emissiveIntensity = 1.1 + 0.6 * pulse;
        } else {
          stressDtr.bodyMat.emissive.setHex(0xEF4444);
          stressDtr.bodyMat.emissiveIntensity = 1.2 + 1.2 * pulse;
          stressDtr.ringMat.color.setHex(0xEF4444);
          stressDtr.ringMat.emissive.setHex(0xEF4444);
          stressDtr.ringMat.emissiveIntensity = 1.6 + 0.7 * pulse;
        }
      }

      if (stressRing.visible) {
        const scale = reducedMotion ? 1.08 : 1.0 + 0.28 * (0.5 + 0.5 * Math.sin(elapsed * 3.6));
        stressRing.scale.setScalar(scale);
        stressRingMat.opacity = reducedMotion ? 0.45 : 0.42 + 0.18 * pulse;
      }
      if (sensorRing.visible) {
        const scale = reducedMotion ? 1.03 : 1.0 + 0.07 * pulse;
        sensorRing.scale.setScalar(scale);
        sensorRingMat.emissive.setHex(pulse > 0.5 ? 0x10B981 : 0xF59E0B);
        sensorRingMat.emissiveIntensity = 1.1 + 0.9 * pulse;
      }
      if (tieSwitch && healing) {
        tieSwitch.ringMat.emissiveIntensity = 1.0 + 0.7 * pulse;
      }

      const flowCurve = healing ? curveReroute : curveSouth;
      for (let i = 0; i < 18; i += 1) {
        const phase = phases[i];
        if (faultParticles.visible) {
          let t = reducedMotion ? clamp(phase * 0.82, 0, 0.82) : (phase + elapsed * 0.12) % 1;
          if (t > 0.84) t = 0.84 - Math.abs(Math.sin((t - 0.84) * 18 + i)) * 0.08;
          particleCurvePoint(curveNorthStall, t, tempVec);
          if (t > 0.8) {
            tempVec.x += Math.sin(elapsed * 16 + i) * 0.02;
            tempVec.y += Math.cos(elapsed * 14 + i) * 0.015;
          }
          dummy.position.copy(tempVec);
          dummy.scale.setScalar(1);
          dummy.updateMatrix();
          faultParticles.setMatrixAt(i, dummy.matrix);
        }
        const tf = reducedMotion ? phase : (phase + elapsed * (healing ? 0.16 : 0.08)) % 1;
        particleCurvePoint(flowCurve, tf, tempVec);
        dummy.position.copy(tempVec);
        dummy.scale.setScalar(healing ? 1.08 : 0.72);
        dummy.updateMatrix();
        flowParticles.setMatrixAt(i, dummy.matrix);
      }
      faultParticles.instanceMatrix.needsUpdate = true;
      flowParticles.instanceMatrix.needsUpdate = true;
    }

    function onPick(userData) {
      if (!userData) return;
      if (userData.kind === 'dtr') {
        if (userData.id === 'DTR-2') {
          options.onAct1Inspect?.({
            title: 'DTR-2 · STRESS TARGET',
            body: 'DTR-2 · Velachery Feeder 11 kV · RDGM: 118°C Thermal Trip / Blackout vs GRIDMIND: +60 min M1 Warning · Rerouted via SW-TIE'
          });
        } else {
          const statusText = state.mode === 'rdgm' && userData.id.match(/DTR-[34]/)
            ? 'Blacked out downstream of DTR-2 (tie open)'
            : 'Energised · healthy';
          options.onAct1Inspect?.({
            title: `${userData.id} · DISTRIBUTION TRANSFORMER`,
            body: `${userData.id} · ${userData.name} · Load ${userData.loadPct}% · ${userData.tempC}°C · ${statusText}`
          });
        }
      } else if (userData.kind === 'switch') {
        const stateText = state.mode === 'gridmind'
          ? (userData.id === 'SW-TIE' ? 'Closed autonomously · power rerouted via south feeder' : 'Open autonomously · faulted zone isolated')
          : 'Manual switch untouched · waiting for crew';
        options.onAct1Inspect?.({
          title: `${userData.id} · FLISR RECLOSER`,
          body: `${userData.id} · ${userData.name} · ${stateText}`
        });
      }
    }

    applyMode('rdgm');

    return {
      scene,
      camera,
      defaultPos,
      defaultTarget,
      minPolar: 0.35,
      maxPolar: 1.32,
      clickTargets,
      update,
      onPick,
      setMode(mode) {
        applyMode(mode === 'gridmind' ? 'gridmind' : 'rdgm');
      },
      getState() {
        return { mode: state.mode };
      }
    };
  }

  // ---------- Scene 2 · 4-level scale & savings prisms ----------
  function buildAct2Scene() {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(36, 1, 0.1, 100);
    const defaultPos = new THREE.Vector3(6.2, 5.0, 7.6);
    const defaultTarget = new THREE.Vector3(0, 1.4, 0);
    camera.position.copy(defaultPos);
    camera.lookAt(defaultTarget);
    addLighting(scene);

    const clickTargets = [];
    const base = makeBox(9.0, 0.18, 5.2, shared.subsurface, 0, 0, 0);
    scene.add(base);

    const ringSpecs = [
      { id: 'global', radius: 4.0 },
      { id: 'india', radius: 3.0 },
      { id: 'tamilnadu', radius: 2.0 },
      { id: 'chennai', radius: 1.0 }
    ];
    const rings = {};
    for (const spec of ringSpecs) {
      const mat = new THREE.MeshBasicMaterial({
        color: 0x64748B,
        transparent: true,
        opacity: 0.16,
        side: THREE.DoubleSide,
        depthWrite: false
      });
      const ring = new THREE.Mesh(new THREE.RingGeometry(spec.radius - 0.07, spec.radius + 0.07, 64), mat);
      ring.rotation.x = -Math.PI / 2;
      ring.position.y = 0.11;
      ring.scale.y = 0.58;
      scene.add(ring);
      rings[spec.id] = { mesh: ring, mat };
    }

    const prismGeo = new THREE.BoxGeometry(1.35, 1, 1.35);
    prismGeo.translate(0, 0.5, 0);
    const rodGeo = new THREE.CylinderGeometry(0.065, 0.065, 1, 10);
    rodGeo.translate(0, 0.5, 0);
    const capGeo = new THREE.BoxGeometry(1.37, 0.07, 1.37);

    const lossGlass = new THREE.MeshPhysicalMaterial({
      color: 0xEF4444,
      emissive: 0xEF4444,
      emissiveIntensity: 0.35,
      transparent: true,
      opacity: 0.42,
      roughness: 0.2,
      metalness: 0.1,
      transmission: 0.0
    });
    const lossCapMat = new THREE.MeshStandardMaterial({ color: 0xEF4444, emissive: 0xEF4444, emissiveIntensity: 1.6, roughness: 0.2, metalness: 0.2 });
    const lossCoreMat = new THREE.MeshBasicMaterial({ color: 0xEF4444, transparent: true, opacity: 0.6 });
    const investGlass = new THREE.MeshStandardMaterial({
      color: 0x334155,
      emissive: 0x0E0E10,
      emissiveIntensity: 0.1,
      transparent: true,
      opacity: 0.78,
      roughness: 0.38,
      metalness: 0.62
    });
    const investCapMat = new THREE.MeshStandardMaterial({ color: 0x94A3B8, emissive: 0x94A3B8, emissiveIntensity: 0.5, roughness: 0.3, metalness: 0.5 });
    const investCoreMat = new THREE.MeshBasicMaterial({ color: 0x94A3B8, transparent: true, opacity: 0.32 });
    const savingsGlass = new THREE.MeshPhysicalMaterial({
      color: 0x10B981,
      emissive: 0x10B981,
      emissiveIntensity: 0.55,
      transparent: true,
      opacity: 0.45,
      roughness: 0.2,
      metalness: 0.1,
      transmission: 0.0
    });
    const savingsCapMat = new THREE.MeshStandardMaterial({ color: 0x10B981, emissive: 0x10B981, emissiveIntensity: 1.7, roughness: 0.2, metalness: 0.2 });
    const savingsCoreMat = new THREE.MeshBasicMaterial({ color: 0x10B981, transparent: true, opacity: 0.65 });

    const prismDefs = [
      { key: 'loss', x: -2.4, glass: lossGlass, capMat: lossCapMat, coreMat: lossCoreMat, label: 'Annual RDGM Losses', edgeColor: 0xEF4444 },
      { key: 'invest', x: 0.0, glass: investGlass, capMat: investCapMat, coreMat: investCoreMat, label: 'Current Investment to Solve', edgeColor: 0x94A3B8 },
      { key: 'savings', x: 2.4, glass: savingsGlass, capMat: savingsCapMat, coreMat: savingsCoreMat, label: 'Projected GRIDMIND Annual Savings', edgeColor: 0x10B981 }
    ];
    const prisms = {};
    for (const def of prismDefs) {
      const group = new THREE.Group();
      group.position.set(def.x, 0.1, 0);
      const prism = new THREE.Mesh(prismGeo, def.glass);
      addEdgeOutline(prism, def.edgeColor, 0.34);
      group.add(prism);
      const cap = new THREE.Mesh(capGeo, def.capMat);
      addEdgeOutline(cap, 0xFFFFFF, 0.22);
      group.add(cap);
      const rod = new THREE.Mesh(rodGeo, def.coreMat);
      group.add(rod);
      prism.userData = { kind: 'prism', tooltip: def.label };
      clickTargets.push(prism);
      scene.add(group);
      prisms[def.key] = { group, prism, cap, rod, def, currentHeight: 1.2, targetHeight: 1.2, userData: prism.userData };
    }

    // Rising savings particles
    const savingsParticles = [];
    const particleMat = new THREE.MeshBasicMaterial({ color: 0x34D399, transparent: true, opacity: 0.75 });
    for (let i = 0; i < 9; i += 1) {
      const mesh = new THREE.Mesh(new THREE.SphereGeometry(0.045, 6, 6), particleMat);
      scene.add(mesh);
      savingsParticles.push({ mesh, phase: i / 9, xOff: -0.5 + (i % 3) * 0.5, zOff: -0.4 + Math.floor(i / 3) * 0.4 });
    }

    const levelCameras = {
      global: { pos: new THREE.Vector3(6.2, 5.0, 7.6), target: new THREE.Vector3(0, 1.4, 0) },
      india: { pos: new THREE.Vector3(6.0, 4.8, 7.8), target: new THREE.Vector3(0, 1.35, 0) },
      tamilnadu: { pos: new THREE.Vector3(5.7, 4.6, 8.0), target: new THREE.Vector3(0, 1.3, 0) },
      chennai: { pos: new THREE.Vector3(5.3, 4.4, 8.2), target: new THREE.Vector3(0, 1.25, 0) }
    };

    function heightFor(norm) {
      return 0.72 + norm * 3.0;
    }

    const state = { level: 'global' };

    function applyLevel(id, immediate = false) {
      const level = FOUR_LEVEL_ANALYSIS.find((row) => row.id === id) || FOUR_LEVEL_ANALYSIS[0];
      state.level = level.id;
      for (const key of ['loss', 'invest', 'savings']) {
        const p = prisms[key];
        p.targetHeight = heightFor(level.barNormalized[key]);
        if (immediate) p.currentHeight = p.targetHeight;
        p.userData.tooltip = `${level.label} · ${p.def.label}: ${key === 'loss' ? level.rdgmLossInr : key === 'invest' ? level.investmentInr : level.savingsInr}`;
      }
      for (const spec of ringSpecs) {
        const ring = rings[spec.id];
        const active = spec.id === level.id;
        ring.mat.color.setHex(active ? 0x10B981 : 0x64748B);
        ring.mat.opacity = active ? 0.66 : 0.15;
      }
      return level;
    }

    const temp = new THREE.Vector3();
    function update(dt, elapsed) {
      const blend = reducedMotion ? 1 : Math.min(1, dt * 7.0);
      for (const key of ['loss', 'invest', 'savings']) {
        const p = prisms[key];
        p.currentHeight += (p.targetHeight - p.currentHeight) * blend;
        p.prism.scale.y = p.currentHeight;
        p.rod.scale.y = Math.max(0.2, p.currentHeight * 0.82);
        p.cap.position.y = p.currentHeight + 0.04;
      }
      const activeRing = rings[state.level];
      if (activeRing) {
        const pulse = reducedMotion ? 1 : 1 + 0.025 * Math.sin(elapsed * 2.4);
        activeRing.mesh.scale.set(pulse, 0.58 * pulse, 1);
      }
      const savingsPrism = prisms.savings;
      for (const p of savingsParticles) {
        const h = savingsPrism.currentHeight;
        const t = reducedMotion ? p.phase : (p.phase + elapsed * 0.18) % 1;
        temp.set(2.4 + p.xOff, 0.18 + h * (0.35 + 0.82 * t), p.zOff);
        p.mesh.position.copy(temp);
        p.mesh.scale.setScalar(0.7 + 0.5 * Math.sin(Math.PI * t));
        p.mesh.visible = t < 0.96;
      }
    }

    applyLevel('global', true);

    return {
      scene,
      camera,
      defaultPos,
      defaultTarget,
      minPolar: 0.45,
      maxPolar: 1.38,
      clickTargets,
      update,
      onPick() {},
      setLevel(id, immediate = false) {
        const level = applyLevel(id, immediate);
        return levelCameras[level.id] || levelCameras.global;
      },
      getState() {
        return { level: state.level };
      }
    };
  }

  // ---------- Scene 3 · Exploded 5-layer ONNX stack ----------
  function buildAct3Scene() {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 100);
    const defaultPos = new THREE.Vector3(6.8, 4.4, 7.4);
    const defaultTarget = new THREE.Vector3(0, 0.2, 0);
    camera.position.copy(defaultPos);
    camera.lookAt(defaultTarget);
    addLighting(scene);

    const clickTargets = [];
    const baseY = [2.0, 1.0, 0.0, -1.0, -2.0];
    const moduleIds = ['M1', 'M2', 'M3', 'M4', 'M5'];
    const layers = {};
    const traceMats = [];

    function makeTraceMat() {
      const mat = new THREE.MeshStandardMaterial({
        color: 0x10B981,
        emissive: 0x10B981,
        emissiveIntensity: 1.1,
        roughness: 0.3,
        metalness: 0.25
      });
      traceMats.push(mat);
      return mat;
    }

    for (let i = 0; i < moduleIds.length; i += 1) {
      const id = moduleIds[i];
      const mod = GRIDMIND_MODULES.find((m) => m.id === id);
      const group = new THREE.Group();
      group.position.set(0, baseY[i], 0);
      const planeMat = new THREE.MeshPhysicalMaterial({
        color: 0x94A3B8,
        transparent: true,
        opacity: 0.42,
        roughness: 0.15,
        metalness: 0.1,
        transmission: 0.0,
        emissive: 0x10B981,
        emissiveIntensity: 0.06
      });
      const slab = new THREE.Mesh(new THREE.BoxGeometry(3.8, 0.16, 2.8), planeMat);
      addEdgeOutline(slab, 0xFFFFFF, 0.22);
      slab.userData = {
        kind: 'module',
        id,
        tooltip: `${id} · ${mod ? mod.name : 'GRIDMIND module'} · ${mod ? mod.headline : ''}`
      };
      clickTargets.push(slab);
      group.add(slab);

      const traceMat = makeTraceMat();
      const trace = new THREE.Group();
      trace.position.y = 0.115;
      if (id === 'M1') {
        const ring = makeTorus(0.62, 0.045, traceMat, 8, 32);
        ring.rotation.x = Math.PI / 2;
        trace.add(ring);
        const ring2 = makeTorus(0.32, 0.035, traceMat, 8, 24);
        ring2.rotation.x = Math.PI / 2;
        trace.add(ring2);
        const center = new THREE.Mesh(new THREE.SphereGeometry(0.09, 10, 8), traceMat);
        trace.add(center);
      } else if (id === 'M2') {
        const pts = [[-0.85, 0, -0.45], [0.85, 0, -0.45], [0.85, 0, 0.45], [-0.85, 0, 0.45]];
        for (const pt of pts) {
          const node = makeBox(0.18, 0.08, 0.18, traceMat, pt[0], pt[1], pt[2], false);
          trace.add(node);
        }
        trace.add(connectSegment([-0.85, 0, -0.45], [0.85, 0, -0.45], 0.025, traceMat));
        trace.add(connectSegment([0.85, 0, -0.45], [0.85, 0, 0.45], 0.025, traceMat));
        trace.add(connectSegment([0.85, 0, 0.45], [-0.85, 0, 0.45], 0.025, traceMat));
        trace.add(connectSegment([-0.85, 0, 0.45], [-0.85, 0, -0.45], 0.025, traceMat));
      } else if (id === 'M3') {
        const heights = [[-0.55, 0.28], [0, 0.48], [0.55, 0.7]];
        for (const [x, h] of heights) {
          const pillar = makeBox(0.24, h, 0.24, traceMat, x, h / 2, 0, false);
          trace.add(pillar);
        }
      } else if (id === 'M4') {
        const wavePts = [
          new THREE.Vector3(-1.2, 0, 0), new THREE.Vector3(-0.8, 0, -0.3),
          new THREE.Vector3(-0.4, 0, 0.25), new THREE.Vector3(0, 0, -0.15),
          new THREE.Vector3(0.4, 0, 0.3), new THREE.Vector3(0.8, 0, -0.2),
          new THREE.Vector3(1.2, 0, 0)
        ];
        const lineGeo = new THREE.BufferGeometry().setFromPoints(wavePts);
        trace.add(new THREE.Line(lineGeo, new THREE.LineBasicMaterial({ color: 0x10B981, transparent: true, opacity: 0.9 })));
        for (const pt of wavePts.filter((_, idx) => idx % 2 === 1)) {
          const node = new THREE.Mesh(new THREE.SphereGeometry(0.055, 8, 8), traceMat);
          node.position.copy(pt);
          trace.add(node);
        }
      } else if (id === 'M5') {
        const hex = new THREE.Mesh(new THREE.CylinderGeometry(0.46, 0.46, 0.08, 6), traceMat);
        trace.add(hex);
        const inner = new THREE.Mesh(new THREE.CylinderGeometry(0.24, 0.24, 0.1, 6), new THREE.MeshStandardMaterial({ color: 0x0E0E10, roughness: 0.5, metalness: 0.3 }));
        inner.position.y = 0.02;
        trace.add(inner);
      }
      group.add(trace);
      scene.add(group);
      layers[id] = {
        id,
        group,
        slab,
        planeMat,
        traceMat,
        baseY: baseY[i],
        currentZ: 0,
        targetZ: 0
      };
    }

    // Four vertical guide pillars with animated tensor pulses
    const pillarMat = new THREE.MeshStandardMaterial({ color: 0x1A1A1F, roughness: 0.5, metalness: 0.55 });
    for (const x of [-1.7, 1.7]) {
      for (const z of [-1.2, 1.2]) {
        scene.add(makeCylinder(0.045, 0.045, 4.9, 8, pillarMat, x, 0, z));
      }
    }
    const pulseMat = new THREE.MeshBasicMaterial({ color: 0x10B981 });
    const pulsePositions = [];
    for (const x of [-1.7, 1.7]) {
      for (const z of [-1.2, 1.2]) {
        for (let k = 0; k < 3; k += 1) {
          pulsePositions.push({ x, z, phase: (k / 3) + (x > 0 ? 0.14 : 0) + (z > 0 ? 0.27 : 0) });
        }
      }
    }
    const pulses = new THREE.InstancedMesh(new THREE.SphereGeometry(0.065, 8, 8), pulseMat, pulsePositions.length);
    scene.add(pulses);
    const dummy = new THREE.Object3D();

    const state = { module: 'M1' };

    function applyModule(id, immediate = false) {
      const next = moduleIds.includes(id) ? id : 'M1';
      state.module = next;
      for (const key of moduleIds) {
        const layer = layers[key];
        const active = key === next;
        layer.targetZ = active ? 1.15 : 0;
        if (immediate) layer.currentZ = layer.targetZ;
        layer.planeMat.color.setHex(active ? 0x10B981 : 0x475569);
        layer.planeMat.emissive.setHex(active ? 0x10B981 : 0x64748B);
        layer.planeMat.opacity = active ? 0.58 : 0.28;
        layer.planeMat.emissiveIntensity = active ? 0.42 : 0.05;
        layer.traceMat.color.setHex(active ? 0x34D399 : 0x64748B);
        layer.traceMat.emissive.setHex(active ? 0x10B981 : 0x334155);
        layer.traceMat.emissiveIntensity = active ? 1.7 : 0.25;
        const edge = layer.slab.children.find((c) => c.isLineSegments);
        if (edge && edge.material) {
          edge.material.color.setHex(active ? 0x10B981 : 0xFFFFFF);
          edge.material.opacity = active ? 0.85 : 0.18;
        }
      }
      return next;
    }

    const temp = new THREE.Object3D();
    function update(dt, elapsed) {
      const blend = reducedMotion ? 1 : Math.min(1, dt * 7.5);
      for (const key of moduleIds) {
        const layer = layers[key];
        layer.currentZ += (layer.targetZ - layer.currentZ) * blend;
        layer.group.position.set(0, layer.baseY, layer.currentZ);
        if (key === state.module) {
          const glow = reducedMotion ? 0.35 : 0.32 + 0.16 * Math.sin(elapsed * 2.6);
          layer.traceMat.emissiveIntensity = 1.35 + glow;
        }
      }
      for (let i = 0; i < pulsePositions.length; i += 1) {
        const p = pulsePositions[i];
        const t = reducedMotion ? p.phase : (p.phase + elapsed * 0.16) % 1;
        temp.position.set(p.x, -2.35 + t * 4.7, p.z);
        temp.scale.setScalar(0.8 + 0.5 * Math.sin(Math.PI * t));
        temp.updateMatrix();
        pulses.setMatrixAt(i, temp.matrix);
      }
      pulses.instanceMatrix.needsUpdate = true;
    }

    function onPick(userData) {
      if (!userData || userData.kind !== 'module') return;
      options.onAct3Pick?.(userData.id);
    }

    applyModule('M1', true);

    return {
      scene,
      camera,
      defaultPos,
      defaultTarget,
      minPolar: 0.55,
      maxPolar: 1.55,
      clickTargets,
      update,
      onPick,
      setModule(id) {
        return applyModule(id);
      },
      getState() {
        return { module: state.module };
      }
    };
  }

  // ---------- Scene 4 · Governance & fault-routing pipeline ----------
  function buildAct4Scene() {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(36, 1, 0.1, 100);
    const defaultPos = new THREE.Vector3(0, 5.2, 10.2);
    const defaultTarget = new THREE.Vector3(0, 0.4, 0);
    camera.position.copy(defaultPos);
    camera.lookAt(defaultTarget);
    addLighting(scene);

    const clickTargets = [];
    const base = makeBox(12.4, 0.14, 4.6, shared.subsurface, 0, 0.0, 0);
    scene.add(base);

    // Node 1 — hexagonal passive OT intake manifold
    const node1 = new THREE.Group();
    node1.position.set(-4.2, 0.5, 0);
    const hexBody = new THREE.Mesh(new THREE.CylinderGeometry(0.75, 0.75, 0.7, 6), shared.chassis);
    addEdgeOutline(hexBody, 0xFFFFFF, 0.22);
    hexBody.userData = { kind: 'node', id: 'openapi', tooltip: 'Passive OT tap · GENERIC_OPEN_API_EMULATION · proprietary_sdk_used: false' };
    clickTargets.push(hexBody);
    node1.add(hexBody);
    for (const z of [-0.38, 0, 0.38]) {
      const port = makeCylinder(0.11, 0.11, 0.3, 8, shared.slateMetal, -0.86, 0.05, z);
      port.rotation.z = Math.PI / 2;
      node1.add(port);
    }
    node1.add(makeCylinder(0.95, 0.95, 0.08, 6, shared.subsurface, 0, -0.44, 0));
    scene.add(node1);

    // Node 2 — OpenDSS AC physics core
    const node2 = new THREE.Group();
    node2.position.set(-1.5, 0.78, 0);
    const coreMat = new THREE.MeshStandardMaterial({ color: 0x334155, emissive: 0x10B981, emissiveIntensity: 0.35, roughness: 0.35, metalness: 0.55 });
    const coreCube = makeBox(0.48, 0.48, 0.48, coreMat, 0, 0, 0);
    coreCube.rotation.set(0.35, 0.55, 0.25);
    coreCube.userData = { kind: 'node', id: 'opendss', tooltip: 'OpenDSS AC power-flow validation · Kirchhoff feasibility before switching' };
    clickTargets.push(coreCube);
    node2.add(coreCube);
    const torusMatA = new THREE.MeshStandardMaterial({ color: 0x94A3B8, emissive: 0x10B981, emissiveIntensity: 0.6, transparent: true, opacity: 0.7, roughness: 0.3, metalness: 0.3 });
    const torusA = makeTorus(0.62, 0.055, torusMatA, 10, 40);
    torusA.rotation.x = Math.PI / 2;
    node2.add(torusA);
    const torusB = makeTorus(0.62, 0.045, torusMatA.clone(), 10, 40);
    torusB.rotation.y = Math.PI / 2;
    node2.add(torusB);
    node2.add(makeCylinder(0.72, 0.72, 0.07, 20, shared.subsurface, 0, -0.72, 0));
    scene.add(node2);

    // Node 3 — 8/8 ONNX + MILP compute monolith
    const node3 = new THREE.Group();
    node3.position.set(1.3, 0, 0);
    const monolith = makeBox(1.1, 1.4, 0.9, shared.chassis, 0, 0.86, 0);
    monolith.userData = { kind: 'node', id: 'onnx', tooltip: '8/8 SHA-256 ONNX models + 2.55 ms MILP solve · runs locally on CPU/NPU' };
    clickTargets.push(monolith);
    node3.add(monolith);
    const bladeMat = new THREE.MeshStandardMaterial({ color: 0x10B981, emissive: 0x10B981, emissiveIntensity: 1.5, roughness: 0.3, metalness: 0.25 });
    for (let i = 0; i < 8; i += 1) {
      const col = i % 4;
      const row = Math.floor(i / 4);
      const blade = makeBox(0.17, 0.08, 0.05, bladeMat, -0.33 + col * 0.22, 0.56 + row * 0.32, 0.47, false);
      node3.add(blade);
    }
    node3.add(makeBox(1.25, 0.12, 1.05, shared.subsurface, 0, 0.1, 0));
    scene.add(node3);

    // Node 4 — Governance & Safety Gate
    const gate = new THREE.Group();
    gate.position.set(4.1, 0, 0);
    const gatePostMat = new THREE.MeshStandardMaterial({ color: 0x252525, emissive: 0x10B981, emissiveIntensity: 0.25, roughness: 0.42, metalness: 0.62 });
    const postL = makeBox(0.16, 1.8, 0.34, gatePostMat, -0.48, 1.02, 0);
    const postR = makeBox(0.16, 1.8, 0.34, gatePostMat, 0.48, 1.02, 0);
    gate.add(postL, postR);
    gate.add(makeBox(1.28, 0.16, 0.34, gatePostMat, 0, 1.98, 0));
    gate.add(makeBox(1.65, 0.16, 1.0, shared.subsurface, 0, 0.1, 0));
    const gateStatusMat = new THREE.MeshStandardMaterial({ color: 0x10B981, emissive: 0x10B981, emissiveIntensity: 1.3, roughness: 0.3, metalness: 0.2 });
    const gateStatus = makeTorus(0.28, 0.035, gateStatusMat, 8, 28);
    gate.add(gateStatus);
    gateStatus.position.set(0, 1.86, 0.3);
    const gateHit = makeBox(1.2, 1.6, 0.36, shared.subsurface, 0, 1.05, 0, false);
    gateHit.material = new THREE.MeshBasicMaterial({ transparent: true, opacity: 0, depthWrite: false });
    gateHit.userData = { kind: 'node', id: 'governance', tooltip: 'Governance Gate · 21/24 Autonomous · 3/24 Human approval (422 OPERATOR_APPROVAL_REQUIRED)' };
    clickTargets.push(gateHit);
    gate.add(gateHit);
    scene.add(gate);

    // Upper-right autonomous track
    const upperMat = new THREE.MeshStandardMaterial({ color: 0x10B981, emissive: 0x10B981, emissiveIntensity: 0.5, roughness: 0.3, metalness: 0.3 });
    scene.add(connectSegment([4.55, 1.82, 0], [5.62, 1.82, 0], 0.095, upperMat));
    const upperCapMat = new THREE.MeshBasicMaterial({ color: 0x34D399 });
    const upperCap = new THREE.Mesh(new THREE.SphereGeometry(0.15, 12, 10), upperCapMat);
    upperCap.position.set(5.66, 1.82, 0);
    scene.add(upperCap);

    // Lower-right human-approval portal
    const lowerMat = new THREE.MeshStandardMaterial({ color: 0xEF4444, emissive: 0xEF4444, emissiveIntensity: 0.35, roughness: 0.3, metalness: 0.3, transparent: true, opacity: 0.55 });
    scene.add(connectSegment([4.55, 0.25, 0], [4.95, 0.25, 0], 0.085, lowerMat));
    const lowerPortal = makeTorus(0.34, 0.06, lowerMat, 10, 30);
    lowerPortal.position.set(4.98, 0.3, 0);
    lowerPortal.userData = { kind: 'node', id: 'approval', tooltip: 'Human-in-the-loop approval portal · 3/24 major contingencies · 422 OPERATOR_APPROVAL_REQUIRED' };
    clickTargets.push(lowerPortal);
    scene.add(lowerPortal);
    const lowerLock = makeBox(0.06, 0.42, 0.06, lowerMat, 4.98, 0.3, 0.02, false);
    lowerLock.rotation.z = Math.PI / 4;
    scene.add(lowerLock);

    // M5 Integrity shield between Node 1 and Node 2
    const shieldMat = new THREE.MeshStandardMaterial({ color: 0xF59E0B, emissive: 0xF59E0B, emissiveIntensity: 0.3, transparent: true, opacity: 0.28, roughness: 0.3, metalness: 0.3 });
    const shield = makeTorus(0.45, 0.055, shieldMat, 6, 24);
    shield.position.set(-2.86, 0.7, 0);
    shield.userData = { kind: 'shield', id: 'fdi', tooltip: 'M5 integrity shield · rejects spoofed telemetry before OpenDSS or breakers (422 FDI_LOCKOUT_ACTIVE)' };
    clickTargets.push(shield);
    scene.add(shield);
    const shieldPlate = new THREE.Mesh(new THREE.CircleGeometry(0.4, 6), new THREE.MeshBasicMaterial({ color: 0xF59E0B, transparent: true, opacity: 0.08, side: THREE.DoubleSide }));
    shieldPlate.position.set(-2.86, 0.7, -0.01);
    scene.add(shieldPlate);

    // Connecting conduits
    const conduitMat = new THREE.MeshStandardMaterial({ color: 0x334155, emissive: 0x10B981, emissiveIntensity: 0.18, roughness: 0.45, metalness: 0.5 });
    scene.add(connectSegment([-3.45, 0.5, 0], [-2.25, 0.5, 0], 0.055, conduitMat));
    scene.add(connectSegment([-0.68, 0.5, 0], [0.72, 0.5, 0], 0.055, conduitMat));
    scene.add(connectSegment([1.88, 0.5, 0], [3.3, 0.5, 0], 0.055, conduitMat));

    // Data packets
    const packetMat = new THREE.MeshBasicMaterial({ color: 0x10B981 });
    const packets = [];
    for (let i = 0; i < 5; i += 1) {
      const mesh = new THREE.Mesh(new THREE.SphereGeometry(0.095, 10, 8), packetMat.clone());
      mesh.visible = true;
      scene.add(mesh);
      packets.push(mesh);
    }

    const paths = {
      idle: [[-4.2, 0.5, 0], [-1.5, 0.5, 0], [1.3, 0.5, 0], [4.1, 0.65, 0], [4.65, 1.82, 0], [5.5, 1.82, 0]],
      routine: [[-4.2, 0.5, 0], [-1.5, 0.5, 0], [1.3, 0.5, 0], [4.1, 0.65, 0], [4.65, 1.82, 0], [5.5, 1.82, 0]],
      major: [[-4.2, 0.5, 0], [-1.5, 0.5, 0], [1.3, 0.5, 0], [4.1, 0.65, 0], [4.55, 0.3, 0], [4.98, 0.3, 0]],
      fdi: [[-4.2, 0.5, 0], [-3.78, 0.78, 0], [-3.46, 0.42, 0], [-3.15, 0.76, 0], [-2.88, 0.7, 0]]
    };

    function samplePath(points, t) {
      const scaled = clamp(t, 0, 1) * (points.length - 1);
      const idx = Math.min(points.length - 2, Math.floor(scaled));
      const frac = scaled - idx;
      const a = points[idx];
      const b = points[idx + 1];
      return new THREE.Vector3(
        a[0] + (b[0] - a[0]) * frac,
        a[1] + (b[1] - a[1]) * frac,
        a[2] + (b[2] - a[2]) * frac
      );
    }
    const temp = new THREE.Vector3();
    const state = { scenario: 'idle' };

    function applyScenario(scenario) {
      const valid = ['routine', 'major', 'fdi'].includes(scenario) ? scenario : 'routine';
      state.scenario = valid;
      const packetColor = valid === 'major' ? 0xEF4444 : valid === 'fdi' ? 0xF59E0B : 0x10B981;
      for (const p of packets) p.material.color.setHex(packetColor);
      if (valid === 'routine') {
        gatePostMat.emissive.setHex(0x10B981);
        gatePostMat.emissiveIntensity = 0.55;
        gateStatusMat.color.setHex(0x10B981);
        gateStatusMat.emissive.setHex(0x10B981);
        gateStatusMat.emissiveIntensity = 1.7;
        upperMat.color.setHex(0x10B981);
        upperMat.emissive.setHex(0x10B981);
        upperMat.emissiveIntensity = 1.35;
        lowerMat.color.setHex(0xEF4444);
        lowerMat.emissive.setHex(0xEF4444);
        lowerMat.emissiveIntensity = 0.25;
        lowerMat.opacity = 0.45;
        shieldMat.opacity = 0.28;
        shieldMat.emissiveIntensity = 0.3;
      } else if (valid === 'major') {
        gatePostMat.emissive.setHex(0xEF4444);
        gatePostMat.emissiveIntensity = 0.75;
        gateStatusMat.color.setHex(0xEF4444);
        gateStatusMat.emissive.setHex(0xEF4444);
        gateStatusMat.emissiveIntensity = 2.0;
        upperMat.color.setHex(0x3b4250);
        upperMat.emissive.setHex(0x000000);
        upperMat.emissiveIntensity = 0.05;
        lowerMat.color.setHex(0xEF4444);
        lowerMat.emissive.setHex(0xEF4444);
        lowerMat.emissiveIntensity = 1.8;
        lowerMat.opacity = 0.95;
        shieldMat.opacity = 0.28;
        shieldMat.emissiveIntensity = 0.3;
      } else {
        gatePostMat.emissive.setHex(0x10B981);
        gatePostMat.emissiveIntensity = 0.25;
        gateStatusMat.color.setHex(0x10B981);
        gateStatusMat.emissive.setHex(0x10B981);
        gateStatusMat.emissiveIntensity = 1.2;
        upperMat.color.setHex(0x10B981);
        upperMat.emissive.setHex(0x10B981);
        upperMat.emissiveIntensity = 0.5;
        lowerMat.color.setHex(0xEF4444);
        lowerMat.emissive.setHex(0xEF4444);
        lowerMat.emissiveIntensity = 0.3;
        lowerMat.opacity = 0.5;
        shieldMat.color.setHex(0xF59E0B);
        shieldMat.emissive.setHex(0xF59E0B);
        shieldMat.opacity = 0.95;
        shieldMat.emissiveIntensity = 1.8;
      }
    }

    function update(dt, elapsed) {
      const scenario = state.scenario;
      const pulse = reducedMotion ? 0.6 : 0.5 + 0.5 * Math.sin(elapsed * 4.0);
      if (!reducedMotion) {
        node2.rotation.y += dt * 0.55;
        torusA.rotation.z += dt * 0.7;
        torusB.rotation.x += dt * 0.55;
      }
      for (let i = 0; i < packets.length; i += 1) {
        const packet = packets[i];
        if (scenario === 'idle') {
          const tt = reducedMotion ? (0.25 + i * 0.14) : ((i * 0.19 + elapsed * 0.22) % 1);
          packet.visible = true;
          packet.position.copy(samplePath(paths.routine, tt));
          packet.material.color.setHex(0x10B981);
          packet.scale.setScalar(0.8);
        } else if (scenario === 'routine') {
          const tt = reducedMotion ? (0.2 + i * 0.16) : ((i * 0.16 + elapsed * 0.45) % 1);
          packet.visible = true;
          packet.position.copy(samplePath(paths.routine, tt));
          packet.scale.setScalar(1);
        } else if (scenario === 'major') {
          const tt = reducedMotion ? (0.25 + i * 0.15) : ((i * 0.15 + elapsed * 0.38) % 1);
          packet.visible = true;
          packet.position.copy(samplePath(paths.major, tt));
          packet.scale.setScalar(1.15);
        } else {
          const phase = reducedMotion ? (0.35 + i * 0.08) : ((i * 0.12 + elapsed * 0.5) % 1);
          const tri = phase < 0.5 ? phase * 2 : (1 - phase) * 2;
          packet.visible = true;
          packet.position.copy(samplePath(paths.fdi, clamp(tri, 0, 1)));
          packet.scale.setScalar(1.05);
        }
      }
      if (scenario === 'major') {
        lowerMat.emissiveIntensity = 1.3 + 1.1 * pulse;
        gateStatusMat.emissiveIntensity = 1.4 + 1.0 * pulse;
        lowerPortal.scale.setScalar(1 + 0.07 * pulse);
      } else if (scenario === 'routine') {
        upperMat.emissiveIntensity = 0.9 + 0.7 * pulse;
        upperCap.scale.setScalar(1 + 0.16 * pulse);
        gateStatusMat.emissiveIntensity = 1.2 + 0.8 * pulse;
      } else if (scenario === 'fdi') {
        shieldMat.emissiveIntensity = 1.2 + 1.2 * pulse;
        shield.scale.setScalar(1 + 0.09 * pulse);
        shieldPlate.material.opacity = 0.1 + 0.14 * pulse;
      } else {
        upperMat.emissiveIntensity = 0.4 + 0.25 * pulse;
        gateStatusMat.emissiveIntensity = 1.0 + 0.4 * pulse;
        shield.scale.setScalar(1);
        shieldPlate.material.opacity = 0.08;
      }
    }

    function onPick() {}

    applyScenario('routine');
    state.scenario = 'idle';

    return {
      scene,
      camera,
      defaultPos,
      defaultTarget,
      minPolar: 0.5,
      maxPolar: 1.46,
      clickTargets,
      update,
      onPick,
      triggerScenario(scenario) {
        applyScenario(scenario);
        return state.scenario;
      },
      getState() {
        return { scenario: state.scenario };
      }
    };
  }

  // ---------- Scene 5 · Ecrio FlexEDGE / iota-e × GRIDMIND appliance ----------
  function buildAct5Scene() {
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(37, 1, 0.1, 100);
    const defaultPos = new THREE.Vector3(0.8, 4.8, 9.8);
    const defaultTarget = new THREE.Vector3(0, 0.6, 0);
    camera.position.copy(defaultPos);
    camera.lookAt(defaultTarget);
    addLighting(scene, 0x38BDF8);

    const clickTargets = [];
    const floor = makeBox(12.4, 0.14, 5.4, shared.subsurface, 0, 0.0, 0);
    scene.add(floor);

    // Center explodable appliance layers
    const layerDefs = [
      { id: 'hardware', assembledY: 0.24, tooltip: 'Layer 0 · Hardware OEM chassis · Edgecore QCS6490 / Lanner AI 100 / Intel Xeon / Dell XR8000 / ADTL NIB' },
      { id: 'os', assembledY: 0.62, tooltip: 'Layer 1 · Canonical Ubuntu / Kubernetes / OpenVINO runtime plane' },
      { id: 'iotae', assembledY: 0.92, tooltip: 'Layer 2 · Ecrio iota-e / FlexEDGE™ · FlexIMS 3GPP MCPTT · Alert Engine · Connectivity Resilience' },
      { id: 'gridmind', assembledY: 1.26, tooltip: 'Layer 3 · GRIDMIND ONNX workload blade · 8/8 models · 2.55 ms MILP solve' }
    ];
    const layers = [];
    const cyanMat = new THREE.MeshStandardMaterial({ color: 0x38BDF8, emissive: 0x38BDF8, emissiveIntensity: 1.5, roughness: 0.22, metalness: 0.25 });
    const emeraldMat = new THREE.MeshStandardMaterial({ color: 0x10B981, emissive: 0x10B981, emissiveIntensity: 1.5, roughness: 0.25, metalness: 0.2 });
    const layerMats = [];

    // Layer 0 — ruggedized chassis with heat-sink fins
    {
      const group = new THREE.Group();
      const chassis = makeBox(2.8, 0.45, 2.0, shared.chassis, 0, 0, 0);
      chassis.userData = { kind: 'layer', tooltip: layerDefs[0].tooltip };
      clickTargets.push(chassis);
      group.add(chassis);
      for (const sx of [-1, 1]) {
        for (let i = 0; i < 5; i += 1) {
          group.add(makeBox(0.06, 0.28, 0.22, shared.chassis, sx * 1.46, 0, -0.6 + i * 0.3, false));
        }
      }
      scene.add(group);
      layers.push({ id: 'hardware', group, assembledY: 0.24, currentY: 0.24 });
    }

    // Layer 1 — OS / container plane
    {
      const group = new THREE.Group();
      const osMat = new THREE.MeshStandardMaterial({ color: 0x1C1C20, roughness: 0.42, metalness: 0.55 });
      const slab = makeBox(2.6, 0.22, 1.8, osMat, 0, 0, 0);
      slab.userData = { kind: 'layer', tooltip: layerDefs[1].tooltip };
      clickTargets.push(slab);
      group.add(slab);
      group.add(makeBox(2.1, 0.06, 1.3, shared.slateMetal, 0, 0.14, 0, true, 0xFFFFFF, 0.24));
      scene.add(group);
      layers.push({ id: 'os', group, assembledY: 0.62, currentY: 0.62 });
    }

    // Layer 2 — Ecrio iota-e / FlexEDGE comms + alert bus + MIMO antennas
    {
      const group = new THREE.Group();
      const iotaMat = new THREE.MeshStandardMaterial({ color: 0x1b2a33, roughness: 0.36, metalness: 0.58 });
      const slab = makeBox(2.5, 0.28, 1.7, iotaMat, 0, 0, 0);
      slab.userData = { kind: 'layer', tooltip: layerDefs[2].tooltip };
      clickTargets.push(slab);
      group.add(slab);
      group.add(makeBox(2.34, 0.06, 0.14, cyanMat, 0, 0.16, 0.76, false));
      group.add(makeBox(2.34, 0.06, 0.14, cyanMat, 0, 0.16, -0.76, false));
      for (const sx of [-1.06, 1.06]) {
        const antenna = makeCylinder(0.035, 0.045, 1.25, 8, shared.chassis, sx, 0.62, -0.7);
        group.add(antenna);
        const tip = makeCylinder(0.05, 0.05, 0.16, 8, cyanMat, sx, 1.28, -0.7);
        group.add(tip);
      }
      scene.add(group);
      layers.push({ id: 'iotae', group, assembledY: 0.92, currentY: 0.92 });
    }

    // Layer 3 — GRIDMIND ONNX compute blade
    {
      const group = new THREE.Group();
      const bladeBody = makeBox(2.2, 0.3, 1.45, shared.chassis, 0, 0, 0, true, 0xFFFFFF, 0.18);
      bladeBody.userData = { kind: 'layer', tooltip: layerDefs[3].tooltip };
      clickTargets.push(bladeBody);
      group.add(bladeBody);
      group.add(makeBox(2.05, 0.05, 0.11, emeraldMat, 0, 0.18, 0.66, false));
      group.add(makeBox(2.05, 0.05, 0.11, emeraldMat, 0, 0.18, -0.66, false));
      const onnxCore = makeBox(0.72, 0.1, 0.5, emeraldMat, 0, 0.2, 0, false);
      group.add(onnxCore);
      scene.add(group);
      layers.push({ id: 'gridmind', group, assembledY: 1.26, currentY: 1.26 });
    }

    // Left node — Substation & DER Yard
    const substationAccentMat = new THREE.MeshStandardMaterial({
      color: 0x10B981,
      emissive: 0x10B981,
      emissiveIntensity: 1.4,
      roughness: 0.3,
      metalness: 0.25
    });
    const leftNode = new THREE.Group();
    leftNode.add(makeBox(2.0, 0.14, 1.8, shared.subsurface, 0, 0.06, 0));
    const miniTx = makeBox(0.62, 0.72, 0.6, shared.chassis, -0.5, 0.52, 0.2, true, 0xFFFFFF, 0.18);
    miniTx.userData = { kind: 'node', tooltip: 'Substation & DER Yard · passive wired OT tap (IEC 61850 / Modbus / smart meter)' };
    clickTargets.push(miniTx);
    leftNode.add(miniTx);
    for (const bx of [-0.68, -0.5, -0.32]) {
      leftNode.add(makeCylinder(0.03, 0.04, 0.2, 8, shared.porcelain, bx, 0.98, 0.2));
    }
    const txAccent = makeTorus(0.46, 0.028, substationAccentMat, 8, 28);
    txAccent.rotation.x = Math.PI / 2;
    txAccent.position.set(-0.5, 0.23, 0.2);
    leftNode.add(txAccent);
    const solar = makeBox(0.86, 0.055, 0.6, shared.slateMetal, 0.46, 0.62, -0.25);
    solar.rotation.x = -0.48;
    solar.rotation.z = 0.14;
    leftNode.add(solar);
    leftNode.add(makeCylinder(0.045, 0.045, 0.5, 8, shared.chassis, 0.46, 0.33, -0.25));
    const bess = makeBox(0.56, 0.72, 0.44, shared.chassis, 0.46, 0.52, 0.62, true, 0xFFFFFF, 0.18);
    leftNode.add(bess);
    for (let i = 0; i < 3; i += 1) {
      leftNode.add(makeBox(0.34, 0.07, 0.03, substationAccentMat, 0.46, 0.34 + i * 0.17, 0.855, false));
    }
    leftNode.position.set(-4.4, 0, 0.4);
    scene.add(leftNode);

    // Right node — Field Engineer / Control Room (iota-dm / iota-dg)
    const commMat = new THREE.MeshStandardMaterial({
      color: 0x38BDF8,
      emissive: 0x38BDF8,
      emissiveIntensity: 1.4,
      roughness: 0.3,
      metalness: 0.25
    });
    const rightNode = new THREE.Group();
    rightNode.add(makeBox(1.9, 0.14, 1.7, shared.subsurface, 0, 0.06, 0));
    rightNode.add(makeBox(1.0, 0.55, 0.72, shared.chassis, 0.05, 0.42, 0.2, true, 0xFFFFFF, 0.18));
    const screen = makeBox(0.62, 0.42, 0.055, shared.darkMetal, 0.05, 1.01, 0.02, true, 0xFFFFFF, 0.2);
    screen.rotation.x = -0.25;
    screen.userData = { kind: 'node', tooltip: 'Field Engineer / Control Room · iota-dm mobile & iota-dg smart glasses · 3GPP MCPTT 2-way approval' };
    clickTargets.push(screen);
    rightNode.add(screen);
    const screenFace = makeBox(0.5, 0.3, 0.02, new THREE.MeshBasicMaterial({ color: 0x38BDF8, transparent: true, opacity: 0.55 }), 0.05, 1.01, 0.056, false);
    screenFace.rotation.x = -0.25;
    rightNode.add(screenFace);
    const visor = makeBox(0.38, 0.15, 0.2, shared.chassis, -0.38, 1.33, 0.46, true, 0xFFFFFF, 0.18);
    rightNode.add(visor);
    rightNode.add(makeBox(0.32, 0.075, 0.03, commMat, -0.38, 1.34, 0.57, false));
    rightNode.add(makeCylinder(0.025, 0.03, 0.34, 6, shared.chassis, -0.55, 1.13, 0.46));
    rightNode.add(makeCylinder(0.025, 0.03, 0.34, 6, shared.chassis, -0.21, 1.13, 0.46));
    rightNode.add(makeBox(0.76, 0.06, 0.14, commMat, 0.05, 0.78, 0.02, false));
    rightNode.position.set(4.4, 0, 0.4);
    scene.add(rightNode);

    // Top node — Cloud / WAN supervisory link
    const cloudGroup = new THREE.Group();
    const cloudMat = new THREE.MeshStandardMaterial({ color: 0x334155, emissive: 0x38BDF8, emissiveIntensity: 0.35, transparent: true, opacity: 0.82, roughness: 0.45, metalness: 0.3 });
    const cloudParts = [[0, 0, 0, 0.42], [-0.38, -0.06, 0, 0.31], [0.38, -0.08, 0.02, 0.3], [0.08, 0.18, 0, 0.28]];
    for (const [cx, cy, cz, r] of cloudParts) {
      const part = new THREE.Mesh(new THREE.SphereGeometry(r, 14, 10), cloudMat);
      part.position.set(cx, cy, cz);
      part.userData = { kind: 'node', tooltip: 'Cloud / WAN supervisory link (optional) · GRIDMIND runs 100% locally if WAN is offline' };
      clickTargets.push(part);
      cloudGroup.add(part);
    }
    cloudGroup.position.set(0, 3.4, -1.4);
    scene.add(cloudGroup);

    // Vertical uplink beam (dashes) and red WAN-offline X
    const uplinkMat = new THREE.MeshBasicMaterial({ color: 0x38BDF8, transparent: true, opacity: 0.45 });
    const uplinkDashes = [];
    for (let i = 0; i < 5; i += 1) {
      const dash = makeBox(0.08, 0.22, 0.08, uplinkMat, 0, 0, 0, false);
      scene.add(dash);
      uplinkDashes.push(dash);
    }
    const wanXMat = new THREE.MeshBasicMaterial({ color: 0xEF4444, transparent: true, opacity: 0.95 });
    const wanXGroup = new THREE.Group();
    const xBarA = makeBox(0.72, 0.08, 0.08, wanXMat, 0, 0, 0, false);
    xBarA.rotation.z = Math.PI / 4;
    const xBarB = makeBox(0.72, 0.08, 0.08, wanXMat, 0, 0, 0, false);
    xBarB.rotation.z = -Math.PI / 4;
    wanXGroup.add(xBarA, xBarB);
    wanXGroup.position.set(0, 2.35, -0.75);
    wanXGroup.visible = false;
    scene.add(wanXGroup);
    const uplinkPulse = new THREE.Mesh(new THREE.SphereGeometry(0.08, 8, 8), new THREE.MeshBasicMaterial({ color: 0x38BDF8 }));
    scene.add(uplinkPulse);

    // Wired local OT cable from substation to appliance
    const otCurve = new THREE.CatmullRomCurve3([
      new THREE.Vector3(-3.35, 0.28, 0.4),
      new THREE.Vector3(-2.85, 0.14, 0.28),
      new THREE.Vector3(-2.05, 0.22, 0.15),
      new THREE.Vector3(-1.42, 0.42, 0.02)
    ]);
    const otTube = new THREE.Mesh(
      new THREE.TubeGeometry(otCurve, 40, 0.045, 8, false),
      new THREE.MeshStandardMaterial({ color: 0x252525, roughness: 0.45, metalness: 0.55 })
    );
    scene.add(otTube);
    const otPulses = [];
    for (let i = 0; i < 4; i += 1) {
      const mesh = new THREE.Mesh(new THREE.SphereGeometry(0.065, 8, 8), new THREE.MeshBasicMaterial({ color: 0x10B981 }));
      scene.add(mesh);
      otPulses.push(mesh);
    }
    const commandPulse = new THREE.Mesh(new THREE.SphereGeometry(0.095, 8, 8), new THREE.MeshBasicMaterial({ color: 0x10B981 }));
    commandPulse.visible = false;
    scene.add(commandPulse);

    // Arched cyan 3GPP Private 5G / MCPTT wireless arcs
    const arcCurve = new THREE.CatmullRomCurve3([
      new THREE.Vector3(1.55, 1.16, 0.0),
      new THREE.Vector3(2.25, 1.95, 0.12),
      new THREE.Vector3(3.0, 2.1, 0.26),
      new THREE.Vector3(3.7, 1.5, 0.38),
      new THREE.Vector3(3.92, 1.24, 0.4)
    ]);
    const arcs = [];
    for (let i = 0; i < 3; i += 1) {
      const mat = new THREE.MeshBasicMaterial({ color: 0x38BDF8, transparent: true, opacity: 0.28 });
      const arc = new THREE.Mesh(new THREE.TubeGeometry(arcCurve, 44, 0.022 + i * 0.008, 6, false), mat);
      scene.add(arc);
      arcs.push({ mesh: arc, mat });
    }
    const forwardPulse = new THREE.Mesh(new THREE.SphereGeometry(0.1, 10, 8), new THREE.MeshBasicMaterial({ color: 0x38BDF8 }));
    const reversePulse = new THREE.Mesh(new THREE.SphereGeometry(0.1, 10, 8), new THREE.MeshBasicMaterial({ color: 0x38BDF8 }));
    forwardPulse.visible = false;
    reversePulse.visible = false;
    scene.add(forwardPulse, reversePulse);

    // Base floating housing plate under the exploded appliance
    scene.add(makeBox(3.1, 0.07, 2.25, shared.subsurface, 0, 0.08, 0));

    const state = { mode: 'normal', exploded: false, scenarioTime: 0, alertPulse: 0 };
    const temp = new THREE.Vector3();

    function applyMode(mode) {
      const valid = ['normal', 'wan_cut', 'mcptt_major'].includes(mode) ? mode : 'normal';
      state.mode = valid;
      state.scenarioTime = 0;
      if (valid === 'normal') {
        cloudMat.color.setHex(0x334155);
        cloudMat.emissive.setHex(0x38BDF8);
        cloudMat.emissiveIntensity = 0.35;
        cloudMat.opacity = 0.82;
        wanXGroup.visible = false;
        uplinkMat.opacity = 0.45;
        forwardPulse.visible = false;
        reversePulse.visible = false;
        commandPulse.visible = false;
      } else if (valid === 'wan_cut') {
        cloudMat.color.setHex(0x26262b);
        cloudMat.emissive.setHex(0x000000);
        cloudMat.emissiveIntensity = 0;
        cloudMat.opacity = 0.42;
        wanXGroup.visible = true;
        uplinkMat.opacity = 0.0;
        forwardPulse.visible = false;
        reversePulse.visible = false;
        commandPulse.visible = false;
      } else {
        cloudMat.color.setHex(0x334155);
        cloudMat.emissive.setHex(0x38BDF8);
        cloudMat.emissiveIntensity = 0.35;
        cloudMat.opacity = 0.82;
        wanXGroup.visible = false;
        uplinkMat.opacity = 0.45;
      }
    }

    function toggleExplode() {
      state.exploded = !state.exploded;
      return state.exploded;
    }

    function update(dt, elapsed) {
      state.scenarioTime += reducedMotion ? 0 : dt;
      const blend = reducedMotion ? 1 : Math.min(1, dt * 6.0);
      for (let i = 0; i < layers.length; i += 1) {
        const layer = layers[i];
        const targetY = layer.assembledY + (state.exploded ? i * 0.75 : 0);
        layer.currentY += (targetY - layer.currentY) * blend;
        layer.group.position.set(0, layer.currentY, 0);
      }

      const mode = state.mode;
      const pulse = reducedMotion ? 0.55 : 0.5 + 0.5 * Math.sin(elapsed * 3.4);
      const t = state.scenarioTime % 3.6;

      // Wired OT local pulses — always alive in normal and WAN cut
      const otActive = mode === 'normal' || mode === 'wan_cut';
      for (let i = 0; i < otPulses.length; i += 1) {
        const mesh = otPulses[i];
        if (otActive) {
          mesh.visible = true;
          const tt = reducedMotion ? ((i + 0.5) / otPulses.length) : (((i / otPulses.length) + elapsed * 0.28) % 1);
          otCurve.getPoint(tt, temp);
          mesh.position.copy(temp);
          mesh.material.color.setHex(0x10B981);
          mesh.scale.setScalar(1);
        } else {
          mesh.visible = false;
        }
      }

      // WAN uplink beam and cloud behavior
      if (mode === 'wan_cut') {
        uplinkMat.opacity = 0;
        wanXGroup.visible = true;
        wanXMat.opacity = reducedMotion ? 0.95 : 0.55 + 0.42 * pulse;
        wanXGroup.scale.setScalar(1 + (reducedMotion ? 0 : 0.08 * pulse));
        uplinkPulse.visible = false;
        cloudMat.emissiveIntensity = 0;
      } else {
        wanXGroup.visible = false;
        uplinkMat.opacity = mode === 'normal' ? 0.36 + 0.18 * pulse : 0.16;
        for (let i = 0; i < uplinkDashes.length; i += 1) {
          const frac = (i + 0.5) / uplinkDashes.length;
          const y = 1.62 + frac * 1.35;
          const z = -0.1 - frac * 1.05;
          uplinkDashes[i].position.set(0, y, z);
          uplinkDashes[i].material = uplinkMat;
          uplinkDashes[i].rotation.x = -0.62;
        }
        if (mode === 'normal') {
          uplinkPulse.visible = true;
          const u = reducedMotion ? 0.55 : (elapsed * 0.32) % 1;
          uplinkPulse.position.set(0, 1.62 + u * 1.35, -0.1 - u * 1.05);
        } else {
          uplinkPulse.visible = false;
        }
      }

      // Ecrio comms arcs brightness
      let arcOpacity = 0.24;
      if (mode === 'normal') arcOpacity = 0.24 + 0.08 * pulse;
      else if (mode === 'wan_cut') arcOpacity = 0.2;
      else if (mode === 'mcptt_major') arcOpacity = 0.72 + 0.22 * pulse;
      for (const arc of arcs) arc.mat.opacity = arcOpacity;

      // Mode-specific substation accent + 3GPP MCPTT loop
      if (mode === 'mcptt_major') {
        const faultActive = t < 2.25;
        if (faultActive) {
          substationAccentMat.color.setHex(0xEF4444);
          substationAccentMat.emissive.setHex(0xEF4444);
          substationAccentMat.emissiveIntensity = 1.2 + 1.1 * pulse;
        } else {
          substationAccentMat.color.setHex(0x10B981);
          substationAccentMat.emissive.setHex(0x10B981);
          substationAccentMat.emissiveIntensity = 1.3 + 0.6 * pulse;
        }
        forwardPulse.visible = t >= 0.55 && t < 1.18;
        if (forwardPulse.visible) {
          const u = clamp((t - 0.55) / 0.63, 0, 1);
          arcCurve.getPoint(u, temp);
          forwardPulse.position.copy(temp);
        }
        reversePulse.visible = t >= 1.18 && t < 1.78;
        if (reversePulse.visible) {
          const u = clamp(1 - (t - 1.18) / 0.6, 0, 1);
          arcCurve.getPoint(u, temp);
          reversePulse.position.copy(temp);
        }
        commandPulse.visible = t >= 1.95 && t < 2.65;
        if (commandPulse.visible) {
          const u = clamp(1 - (t - 1.95) / 0.7, 0, 1);
          otCurve.getPoint(u, temp);
          commandPulse.position.copy(temp);
        }
      } else {
        substationAccentMat.color.setHex(0x10B981);
        substationAccentMat.emissive.setHex(0x10B981);
        substationAccentMat.emissiveIntensity = 1.35 + 0.35 * pulse;
        forwardPulse.visible = false;
        reversePulse.visible = false;
        commandPulse.visible = false;
      }

      // ONNX blade core gentle glow
      emeraldMat.emissiveIntensity = 1.35 + 0.35 * pulse;
      if (mode === 'mcptt_major' && state.scenarioTime % 3.6 >= 0.3) {
        cyanMat.emissiveIntensity = 1.5 + 0.9 * pulse;
      } else {
        cyanMat.emissiveIntensity = 1.3 + 0.35 * pulse;
      }
    }

    function onPick() {}

    applyMode('normal');

    return {
      scene,
      camera,
      defaultPos,
      defaultTarget,
      minPolar: 0.45,
      maxPolar: 1.42,
      clickTargets,
      update,
      onPick,
      setMode(mode) {
        applyMode(mode);
        return state.mode;
      },
      toggleExplode() {
        return toggleExplode();
      },
      getState() {
        return { mode: state.mode, exploded: state.exploded };
      }
    };
  }

  // ---------- Build scenes & slots ----------
  const builders = {
    act1: buildAct1Scene,
    act2: buildAct2Scene,
    act3: buildAct3Scene,
    act4: buildAct4Scene,
    act5: buildAct5Scene
  };

  const controllerState = {
    act1Mode: 'rdgm',
    act2Level: 'global',
    act3Module: 'M1',
    act4Scenario: 'idle',
    act5Mode: 'normal',
    act5Exploded: false
  };

  const slots = [];
  const slotsById = {};

  for (const id of STAGE_IDS) {
    const container = containers[id];
    const built = builders[id]();
    const controls = new OrbitControls(built.camera, container);
    controls.enableDamping = true;
    controls.dampingFactor = 0.06;
    controls.enablePan = false;
    controls.enableZoom = false;
    controls.rotateSpeed = 0.55;
    controls.minPolarAngle = built.minPolar;
    controls.maxPolarAngle = built.maxPolar;
    controls.target.copy(built.defaultTarget);
    controls.update();
    // OrbitControls defaults touchAction to 'none'; restore mobile pan-y contract.
    container.style.touchAction = 'pan-y';

    const tooltip = makeTooltip(container);
    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();
    const slot = {
      id,
      container,
      scene: built.scene,
      camera: built.camera,
      controls,
      defaultPos: built.defaultPos.clone(),
      defaultTarget: built.defaultTarget.clone(),
      clickTargets: built.clickTargets || [],
      update: built.update,
      onPick: built.onPick,
      tooltip,
      raycaster,
      pointer,
      lastW: 0,
      lastH: 0,
      tween: null
    };

    slot.built = built;
    slot.setCameraTween = function setCameraTween(pos, target, duration = 420) {
      if (
        pos.distanceToSquared(slot.camera.position) < 0.000001 &&
        target.distanceToSquared(slot.controls.target) < 0.000001
      ) {
        slot.controls.update();
        return;
      }
      if (reducedMotion || !duration) {
        slot.camera.position.copy(pos);
        slot.controls.target.copy(target);
        slot.camera.lookAt(target);
        slot.controls.update();
        return;
      }
      slot.tween = {
        fromPos: slot.camera.position.clone(),
        toPos: pos.clone(),
        fromTarget: slot.controls.target.clone(),
        toTarget: target.clone(),
        elapsed: 0,
        duration
      };
      slot.controls.enabled = false;
    };

    controls.addEventListener('start', () => {
      if (slot.tween) {
        slot.tween = null;
        slot.controls.enabled = true;
      }
      slot.tooltip.classList.remove('is-visible');
    });

    // HUD interactions must never start orbit rotation.
    container.querySelectorAll('.stage-hud-top, .stage-hud-bottom, .act1-inspector').forEach((hud) => {
      hud.addEventListener('pointerdown', (event) => event.stopPropagation());
    });

    let downInfo = null;
    function raycastAt(event) {
      const rect = container.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) return null;
      pointer.x = ((event.clientX - rect.left) / rect.width) * 2 - 1;
      pointer.y = -((event.clientY - rect.top) / rect.height) * 2 + 1;
      raycaster.setFromCamera(pointer, slot.camera);
      const hits = raycaster.intersectObjects(slot.clickTargets, false);
      return hits.length ? hits[0] : null;
    }

    container.addEventListener('pointermove', (event) => {
      if (event.pointerType === 'touch') return;
      const targetEl = event.target;
      if (targetEl && targetEl.closest && targetEl.closest('button, a, .stage-hud-pill, .act1-inspector')) {
        tooltip.classList.remove('is-visible');
        container.style.cursor = '';
        return;
      }
      const hit = raycastAt(event);
      if (hit && hit.object.userData) {
        const data = hit.object.userData;
        const text = data.tooltip || data.name || data.id || '';
        if (text) {
          tooltip.textContent = text;
          const rect = container.getBoundingClientRect();
          tooltip.style.left = `${clamp(event.clientX - rect.left + 12, 8, Math.max(8, rect.width - 220))}px`;
          tooltip.style.top = `${clamp(event.clientY - rect.top + 12, 8, Math.max(8, rect.height - 46))}px`;
          tooltip.classList.add('is-visible');
        }
        container.style.cursor = 'pointer';
      } else {
        tooltip.classList.remove('is-visible');
        container.style.cursor = '';
      }
    });

    container.addEventListener('pointerleave', () => {
      tooltip.classList.remove('is-visible');
      container.style.cursor = '';
    });

    container.addEventListener('pointerdown', (event) => {
      if (event.button !== 0 && event.pointerType === 'mouse') return;
      const targetEl = event.target;
      if (targetEl && targetEl.closest && targetEl.closest('button, a, .stage-hud-pill, .act1-inspector')) {
        downInfo = null;
        return;
      }
      downInfo = { x: event.clientX, y: event.clientY };
    });

    container.addEventListener('pointerup', (event) => {
      if (!downInfo) return;
      const moved = Math.hypot(event.clientX - downInfo.x, event.clientY - downInfo.y);
      downInfo = null;
      if (moved > 6) return;
      const targetEl = event.target;
      if (targetEl && targetEl.closest && targetEl.closest('button, a, .stage-hud-pill, .act1-inspector')) return;
      const hit = raycastAt(event);
      if (hit && hit.object.userData) {
        slot.onPick?.(hit.object.userData);
      }
    });

    slots.push(slot);
    slotsById[id] = slot;
  }

  // ---------- Resize + render loop ----------
  let lastFrame = performance.now();
  let elapsed = 0;
  let rafId = 0;

  function resizeRendererIfNeeded() {
    const w = window.innerWidth;
    const h = window.innerHeight;
    const pr = Math.min(window.devicePixelRatio || 1, 2);
    if (renderer.getPixelRatio() !== pr) renderer.setPixelRatio(pr);
    if (canvas.width !== Math.floor(w * pr) || canvas.height !== Math.floor(h * pr)) {
      renderer.setSize(w, h, false);
    }
  }

  function frame(now) {
    const dt = Math.min(0.05, Math.max(0.001, (now - lastFrame) / 1000));
    lastFrame = now;
    elapsed += dt;
    resizeRendererIfNeeded();

    renderer.setScissorTest(false);
    renderer.setViewport(0, 0, window.innerWidth, window.innerHeight);
    renderer.clear();
    renderer.setScissorTest(true);

    for (const slot of slots) {
      const rect = slot.container.getBoundingClientRect();
      if (
        rect.bottom < -40 ||
        rect.top > window.innerHeight + 40 ||
        rect.width <= 0 ||
        rect.height <= 0
      ) {
        continue;
      }
      const width = Math.max(1, Math.floor(rect.width));
      const height = Math.max(1, Math.floor(rect.height));
      const left = Math.floor(rect.left);
      const bottom = Math.floor(window.innerHeight - rect.bottom);

      renderer.setViewport(left, bottom, width, height);
      renderer.setScissor(left, bottom, width, height);

      if (slot.lastW !== width || slot.lastH !== height) {
        slot.camera.aspect = width / height;
        slot.camera.updateProjectionMatrix();
        slot.lastW = width;
        slot.lastH = height;
      }

      if (slot.tween) {
        slot.tween.elapsed += dt * 1000;
        const progress = clamp(slot.tween.elapsed / slot.tween.duration, 0, 1);
        const eased = 1 - Math.pow(1 - progress, 3);
        slot.camera.position.lerpVectors(slot.tween.fromPos, slot.tween.toPos, eased);
        slot.controls.target.lerpVectors(slot.tween.fromTarget, slot.tween.toTarget, eased);
        slot.camera.lookAt(slot.controls.target);
        if (progress >= 1) {
          slot.tween = null;
          slot.controls.enabled = true;
          slot.controls.update();
        }
      } else {
        slot.controls.update();
      }

      slot.update(dt, elapsed, reducedMotion);
      renderer.render(slot.scene, slot.camera);
    }

    rafId = window.requestAnimationFrame(frame);
  }

  rafId = window.requestAnimationFrame(frame);
  window.addEventListener('resize', resizeRendererIfNeeded, { passive: true });

  // ---------- Public manager API ----------
  const manager = {
    rendererType: 'webgl2',
    setAct1Mode(mode) {
      const next = mode === 'gridmind' ? 'gridmind' : 'rdgm';
      controllerState.act1Mode = next;
      return act1Api.setMode(next);
    },
    setAct2Level(level) {
      const valid = FOUR_LEVEL_ANALYSIS.some((row) => row.id === level) ? level : 'global';
      controllerState.act2Level = valid;
      const cam = act2Api.setLevel(valid);
      const slot = slotsById.act2;
      if (cam) {
        slot.setCameraTween(cam.pos, cam.target, 520);
      }
      return valid;
    },
    setAct3Module(id) {
      const valid = GRIDMIND_MODULES.some((m) => m.id === id) ? id : 'M1';
      controllerState.act3Module = valid;
      act3Api.setModule(valid);
      return valid;
    },
    triggerAct4Scenario(type) {
      const valid = ['routine', 'major', 'fdi'].includes(type) ? type : 'routine';
      controllerState.act4Scenario = valid;
      act4Api.triggerScenario(valid);
      return valid;
    },
    setAct5Mode(mode) {
      const valid = ['normal', 'wan_cut', 'mcptt_major'].includes(mode) ? mode : 'normal';
      controllerState.act5Mode = valid;
      act5Api.setMode(valid);
      return valid;
    },
    toggleAct5Explode() {
      controllerState.act5Exploded = act5Api.toggleExplode();
      return controllerState.act5Exploded;
    },
    zoomStage(stageId, action) {
      const slot = slotsById[stageId];
      if (!slot) return false;
      if (action === 'reset') {
        slot.setCameraTween(slot.defaultPos, slot.defaultTarget, 360);
        return true;
      }
      const target = slot.controls.target.clone();
      const offset = slot.camera.position.clone().sub(target);
      const dist = offset.length();
      const defaultDist = slot.defaultPos.distanceTo(slot.defaultTarget);
      const factor = action === 'zoom-in' ? 0.86 : 1.16;
      const nextDist = clamp(dist * factor, defaultDist * 0.55, defaultDist * 1.65);
      offset.setLength(nextDist);
      slot.setCameraTween(target.clone().add(offset), target, 220);
      return true;
    },
    getStatus() {
      const scenes = {};
      for (const id of STAGE_IDS) {
        const slot = slotsById[id];
        const rect = slot.container.getBoundingClientRect();
        scenes[id] = {
          initialized: true,
          id,
          width: Math.round(rect.width),
          height: Math.round(rect.height),
          state:
            id === 'act1' ? act1Api.getState()
              : id === 'act2' ? act2Api.getState()
                : id === 'act3' ? act3Api.getState()
                  : id === 'act4' ? act4Api.getState()
                    : act5Api.getState()
        };
      }
      scenes.act1.mode = controllerState.act1Mode;
      scenes.act2.level = controllerState.act2Level;
      scenes.act3.module = controllerState.act3Module;
      scenes.act4.scenario = controllerState.act4Scenario;
      scenes.act5.mode = controllerState.act5Mode;
      scenes.act5.exploded = controllerState.act5Exploded;
      return {
        renderer: 'webgl2',
        initialized: true,
        allInitialized: true,
        sceneCount: STAGE_IDS.length,
        contexts: 1,
        reducedMotion,
        scenes
      };
    },
    dispose() {
      window.cancelAnimationFrame(rafId);
      for (const slot of slots) {
        slot.controls.dispose();
      }
      renderer.dispose();
    }
  };

  // Keep a direct reference to each built controller API via slots' scenes.
  // We store scene APIs on each slot during build (see attach below).
  const act1Api = slotsById.act1.built;
  const act2Api = slotsById.act2.built;
  const act3Api = slotsById.act3.built;
  const act4Api = slotsById.act4.built;
  const act5Api = slotsById.act5.built;

  return manager;
}

// ---------- Graceful 2D Canvas fallback (zero-crash guarantee) ----------
function createFallbackManager(options = {}) {
  const containers = getContainers();
  const webglCanvas = document.getElementById('gm-webgl-canvas');
  if (webglCanvas) {
    webglCanvas.style.display = 'none';
    webglCanvas.setAttribute('aria-hidden', 'true');
  }
  document.documentElement.dataset.renderer = 'canvas2d-fallback';

  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const state = {
    act1Mode: 'rdgm',
    act2Level: 'global',
    act3Module: 'M1',
    act4Scenario: 'idle',
    act5Mode: 'normal',
    act5Exploded: false
  };
  const canvases = {};
  for (const id of STAGE_IDS) {
    const container = containers[id];
    if (!container) continue;
    const c = document.createElement('canvas');
    c.className = 'stage-fallback-canvas';
    c.setAttribute('aria-hidden', 'true');
    container.insertBefore(c, container.firstChild);
    canvases[id] = c;
  }
  const mono = "'JetBrains Mono', monospace";
  const sans = "'Poppins', sans-serif";

  function fitCanvas(id) {
    const c = canvases[id];
    const container = containers[id];
    if (!c || !container) return null;
    const w = Math.max(1, container.clientWidth);
    const h = Math.max(1, container.clientHeight);
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    if (c.width !== Math.floor(w * dpr) || c.height !== Math.floor(h * dpr)) {
      c.width = Math.floor(w * dpr);
      c.height = Math.floor(h * dpr);
    }
    const ctx = c.getContext('2d');
    if (!ctx) return null;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    return { ctx, w, h };
  }

  function roundRect(ctx, x, y, width, height, radius, fill, stroke, lineWidth = 1) {
    const r = Math.min(radius, width / 2, height / 2);
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.lineTo(x + width - r, y);
    ctx.quadraticCurveTo(x + width, y, x + width, y + r);
    ctx.lineTo(x + width, y + height - r);
    ctx.quadraticCurveTo(x + width, y + height, x + width - r, y + height);
    ctx.lineTo(x + r, y + height);
    ctx.quadraticCurveTo(x, y + height, x, y + height - r);
    ctx.lineTo(x, y + r);
    ctx.quadraticCurveTo(x, y, x + r, y);
    ctx.closePath();
    if (fill) {
      ctx.fillStyle = fill;
      ctx.fill();
    }
    if (stroke) {
      ctx.strokeStyle = stroke;
      ctx.lineWidth = lineWidth;
      ctx.stroke();
    }
  }

  function drawBackdrop(ctx, w, h) {
    const gradient = ctx.createLinearGradient(0, 0, 0, h);
    gradient.addColorStop(0, '#151518');
    gradient.addColorStop(1, '#0E0E10');
    ctx.fillStyle = gradient;
    ctx.fillRect(0, 0, w, h);
    ctx.save();
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.09)';
    ctx.lineWidth = 1;
    const step = Math.max(26, Math.round(Math.min(w, h) / 10));
    for (let x = 0; x <= w; x += step) {
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, h);
      ctx.stroke();
    }
    for (let y = 0; y <= h; y += step) {
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(w, y);
      ctx.stroke();
    }
    ctx.restore();
  }

  function drawAct1() {
    const data = fitCanvas('act1');
    if (!data) return;
    const { ctx, w, h } = data;
    drawBackdrop(ctx, w, h);
    const healing = state.act1Mode === 'gridmind';
    const accent = healing ? '#10B981' : '#EF4444';
    const top = 54;
    const bottom = h - 52;
    const midY = top + (bottom - top) * 0.5;

    roundRect(ctx, w * 0.05, midY - 30, w * 0.17, 60, 8, 'rgba(37, 37, 37, 0.96)', 'rgba(255, 255, 255, 0.24)', 1);
    ctx.fillStyle = '#F8FAFC';
    ctx.font = `600 12px ${mono}`;
    ctx.fillText('110/33 kV', w * 0.05 + 8, midY - 4);
    ctx.fillStyle = '#94A3B8';
    ctx.font = `500 12px ${sans}`;
    ctx.fillText('Substation', w * 0.05 + 8, midY + 14);

    const xStart = w * 0.22;
    const xEnd = w * 0.93;
    const northY = midY - 22;
    const southY = midY + 28;
    const xFault = w * 0.47;
    ctx.lineWidth = 4;
    ctx.strokeStyle = accent;
    ctx.beginPath();
    ctx.moveTo(xStart, northY);
    ctx.lineTo(xFault, northY);
    ctx.stroke();
    ctx.strokeStyle = healing ? '#10B981' : '#2A2A30';
    ctx.beginPath();
    ctx.moveTo(xFault, northY);
    ctx.lineTo(xEnd, northY);
    ctx.stroke();
    ctx.strokeStyle = healing ? '#34D399' : '#64748B';
    ctx.beginPath();
    ctx.moveTo(xStart, southY);
    ctx.lineTo(xEnd, southY);
    ctx.stroke();

    const dtrPositions = [
      { x: w * 0.34, y: northY, label: 'DTR-1' },
      { x: xFault, y: northY, label: 'DTR-2', stress: true },
      { x: w * 0.68, y: northY, label: 'DTR-3' },
      { x: w * 0.82, y: northY, label: 'DTR-4' },
      { x: w * 0.4, y: southY, label: 'DTR-5' },
      { x: w * 0.76, y: southY, label: 'DTR-6' }
    ];
    for (const d of dtrPositions) {
      const dead = !healing && (d.stress || d.label === 'DTR-3' || d.label === 'DTR-4');
      roundRect(ctx, d.x - 15, d.y - 11, 30, 22, 4, dead ? '#18181B' : '#252525', d.stress ? accent : 'rgba(16, 185, 129, 0.6)', d.stress ? 2 : 1);
      ctx.fillStyle = dead ? '#64748B' : '#E2E8F0';
      ctx.font = `500 12px ${mono}`;
      ctx.textAlign = 'center';
      ctx.fillText(d.label, d.x, d.y + (d.stress ? 4 : 4));
      if (d.stress) {
        ctx.strokeStyle = accent;
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.arc(d.x, d.y, 22, 0, Math.PI * 2);
        ctx.stroke();
      }
    }
    ctx.textAlign = 'left';

    // Switches
    const sws = [[w * 0.28, northY, 'N1'], [w * 0.56, northY, 'N2'], [xEnd, northY - 2, 'TIE']];
    for (const [sx, sy, label] of sws) {
      ctx.fillStyle = healing ? '#10B981' : '#64748B';
      ctx.beginPath();
      ctx.arc(sx, sy, 6, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = '#94A3B8';
      ctx.font = `500 12px ${mono}`;
      ctx.fillText(label, sx - 8, sy - 12);
    }

    // 12 urban blocks (6 north, 6 south)
    for (let i = 0; i < 6; i += 1) {
      const bx = w * 0.64 + i * (w * 0.045);
      const bhNorth = 14 + (i % 3) * 6;
      const blacked = !healing;
      roundRect(ctx, bx, northY + 22 - bhNorth, w * 0.034, bhNorth, 2, blacked ? '#18181B' : 'rgba(16, 185, 129, 0.35)', blacked ? 'rgba(148,163,184,0.25)' : 'rgba(16, 185, 129, 0.7)', 1);
      const bhSouth = 16 + ((i + 1) % 3) * 5;
      roundRect(ctx, bx, southY + 16 - bhSouth, w * 0.034, bhSouth, 2, 'rgba(16, 185, 129, 0.32)', 'rgba(16, 185, 129, 0.65)', 1);
    }

    ctx.fillStyle = accent;
    ctx.font = `600 12px ${mono}`;
    ctx.fillText(healing ? 'M1 EARLY WARNING · FLISR REROUTE VIA SW-TIE' : 'THERMAL RUNAWAY · DOWNSTREAM BLACKOUT', w * 0.05, h - 34);
    ctx.fillStyle = '#94A3B8';
    ctx.font = `500 12px ${mono}`;
    ctx.fillText(healing ? 'All 12 city blocks illuminated' : '6 northern blocks dark', w * 0.05, h - 18);
  }

  function drawAct2() {
    const data = fitCanvas('act2');
    if (!data) return;
    const { ctx, w, h } = data;
    drawBackdrop(ctx, w, h);
    const level = FOUR_LEVEL_ANALYSIS.find((row) => row.id === state.act2Level) || FOUR_LEVEL_ANALYSIS[0];
    const top = 76;
    const baseline = h - 72;
    const maxH = Math.max(50, baseline - top - 28);
    const centerX = w * 0.5;
    ctx.save();
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.22)';
    ctx.lineWidth = 1;
    for (let i = 0; i < 4; i += 1) {
      ctx.beginPath();
      ctx.ellipse(centerX, baseline + 14, w * (0.14 + i * 0.07), h * (0.035 + i * 0.018), 0, 0, Math.PI * 2);
      ctx.stroke();
    }
    ctx.restore();

    const bars = [
      { key: 'loss', x: w * 0.3, color: '#EF4444', fill: 'rgba(239, 68, 68, 0.38)', label: 'LOSS' },
      { key: 'invest', x: w * 0.5, color: '#94A3B8', fill: 'rgba(148, 163, 184, 0.34)', label: 'INVEST' },
      { key: 'savings', x: w * 0.7, color: '#10B981', fill: 'rgba(16, 185, 129, 0.40)', label: 'SAVINGS*' }
    ];
    const barW = Math.min(72, w * 0.14);
    for (const bar of bars) {
      const norm = level.barNormalized[bar.key];
      const barH = 26 + norm * maxH;
      roundRect(ctx, bar.x - barW / 2, baseline - barH, barW, barH, 6, bar.fill, bar.color, 1.5);
      roundRect(ctx, bar.x - barW / 2, baseline - barH, barW, 8, 3, bar.color, null, 0);
      ctx.fillStyle = '#F8FAFC';
      ctx.font = `600 12px ${mono}`;
      ctx.textAlign = 'center';
      ctx.fillText(bar.label, bar.x, baseline + 16);
      ctx.textAlign = 'left';
    }
    ctx.fillStyle = '#34D399';
    ctx.font = `600 12px ${mono}`;
    ctx.fillText(`${level.label} · ${level.reductionRange}`, 16, h - 34);
    ctx.fillStyle = '#94A3B8';
    ctx.font = `500 12px ${sans}`;
    ctx.fillText('3D scale sculpture fallback · bar heights normalized', 16, h - 18);
  }

  function drawAct3() {
    const data = fitCanvas('act3');
    if (!data) return;
    const { ctx, w, h } = data;
    drawBackdrop(ctx, w, h);
    const top = 58;
    const bottom = h - 58;
    const gap = (bottom - top) / 5;
    const slabH = Math.max(24, gap - 10);
    const ids = ['M1', 'M2', 'M3', 'M4', 'M5'];
    for (let i = 0; i < ids.length; i += 1) {
      const id = ids[i];
      const mod = GRIDMIND_MODULES.find((m) => m.id === id);
      const active = state.act3Module === id;
      const x = w * (active ? 0.2 : 0.16);
      const width = w * (active ? 0.68 : 0.64);
      const y = top + i * gap + (gap - slabH) / 2;
      roundRect(ctx, x, y, width, slabH, 8, active ? 'rgba(16, 185, 129, 0.2)' : 'rgba(148, 163, 184, 0.10)', active ? '#10B981' : 'rgba(148, 163, 184, 0.35)', active ? 2 : 1);
      ctx.fillStyle = active ? '#34D399' : '#CBD5E1';
      ctx.font = `600 12px ${mono}`;
      ctx.fillText(id, x + 10, y + slabH / 2 + 4);
      ctx.fillStyle = active ? '#F8FAFC' : '#94A3B8';
      ctx.font = `500 12px ${sans}`;
      ctx.fillText(mod ? mod.name : id, x + 38, y + slabH / 2 + 4);
    }
    ctx.fillStyle = '#34D399';
    ctx.font = `600 12px ${mono}`;
    ctx.fillText('ONNX + physical layer stack · selected plane forward', 16, h - 28);
  }

  function drawAct4() {
    const data = fitCanvas('act4');
    if (!data) return;
    const { ctx, w, h } = data;
    drawBackdrop(ctx, w, h);
    const top = 58;
    const bottom = h - 54;
    const midY = top + (bottom - top) * 0.48;
    const scenario = state.act4Scenario;
    const accent = scenario === 'major' ? '#EF4444' : scenario === 'fdi' ? '#F59E0B' : '#10B981';
    const nodeW = w * 0.17;
    const nodeH = 54;
    const nodes = [
      { x: w * 0.04, label: 'Passive OT', sub: 'OPEN API' },
      { x: w * 0.28, label: 'OpenDSS AC', sub: 'Physics' },
      { x: w * 0.52, label: '8/8 ONNX', sub: '2.55 ms MILP' },
      { x: w * 0.76, label: 'Governance', sub: '21 / 3 / 24' }
    ];
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.45)';
    ctx.lineWidth = 3;
    for (let i = 0; i < nodes.length - 1; i += 1) {
      ctx.beginPath();
      ctx.moveTo(nodes[i].x + nodeW, midY);
      ctx.lineTo(nodes[i + 1].x, midY);
      ctx.stroke();
    }
    for (const [idx, node] of nodes.entries()) {
      const active = idx === (scenario === 'fdi' ? 3 : 2);
      roundRect(ctx, node.x, midY - nodeH / 2, nodeW, nodeH, 8, active ? 'rgba(16, 185, 129, 0.18)' : 'rgba(37, 37, 37, 0.94)', active ? accent : 'rgba(255, 255, 255, 0.22)', 1.2);
      ctx.fillStyle = '#F8FAFC';
      ctx.font = `600 12px ${sans}`;
      ctx.fillText(node.label, node.x + 8, midY - 3);
      ctx.fillStyle = '#94A3B8';
      ctx.font = `500 12px ${mono}`;
      ctx.fillText(node.sub, node.x + 8, midY + 14);
    }
    // Gate outputs
    const gateX = nodes[3].x + nodeW;
    ctx.strokeStyle = scenario === 'major' ? '#64748B' : '#10B981';
    ctx.beginPath();
    ctx.moveTo(gateX, midY);
    ctx.lineTo(w * 0.94, midY);
    ctx.stroke();
    ctx.fillStyle = scenario === 'major' ? '#64748B' : '#10B981';
    ctx.font = `600 12px ${mono}`;
    ctx.fillText(scenario === 'major' ? 'LOCKED' : 'AUTO 21/24', Math.min(gateX + 6, w - 92), midY - 10);

    // FDI shield
    const shieldX = w * 0.245;
    ctx.strokeStyle = scenario === 'fdi' ? '#F59E0B' : 'rgba(245, 158, 11, 0.35)';
    ctx.lineWidth = scenario === 'fdi' ? 3 : 1.5;
    ctx.beginPath();
    ctx.arc(shieldX, midY, 16, 0, Math.PI * 2);
    ctx.stroke();

    // Packets
    const packetCount = 4;
    for (let i = 0; i < packetCount; i += 1) {
      let px = w * (0.12 + i * 0.2);
      let py = midY;
      if (scenario === 'fdi') {
        px = w * (0.12 + i * 0.035);
        py = midY - 22;
      } else if (scenario === 'major') {
        py = midY + 18;
      }
      ctx.fillStyle = accent;
      ctx.beginPath();
      ctx.arc(px, py, 5, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.fillStyle = accent;
    ctx.font = `600 12px ${mono}`;
    const label = scenario === 'major'
      ? '422 OPERATOR_APPROVAL_REQUIRED · 3 / 24 human queue'
      : scenario === 'fdi'
        ? '422 FDI_LOCKOUT_ACTIVE · rejected at M5 shield'
        : scenario === 'routine'
          ? 'AUTONOMOUS FLISR · gate emerald · 21 / 24'
          : 'IDLE · deterministic pipeline ready';
    ctx.fillText(label, 16, h - 30);
  }

  function drawAct5() {
    const data = fitCanvas('act5');
    if (!data) return;
    const { ctx, w, h } = data;
    drawBackdrop(ctx, w, h);
    const mode = state.act5Mode;
    const cx = w * 0.5;
    const cy = h * 0.56;
    const nodeY = cy;
    const leftX = w * 0.08;
    const rightX = w * 0.74;
    const boxW = w * 0.18;
    const boxH = 52;

    // Left substation / DER yard
    roundRect(ctx, leftX, nodeY - boxH / 2, boxW, boxH, 8, 'rgba(37, 37, 37, 0.95)', mode === 'mcptt_major' ? '#EF4444' : 'rgba(16, 185, 129, 0.65)', 1.5);
    ctx.fillStyle = '#F8FAFC';
    ctx.font = `600 12px ${sans}`;
    ctx.fillText('Substation', leftX + 8, nodeY - 2);
    ctx.fillStyle = '#94A3B8';
    ctx.font = `500 12px ${mono}`;
    ctx.fillText('DER Yard', leftX + 8, nodeY + 15);

    // Right control room / iota-dm
    roundRect(ctx, rightX, nodeY - boxH / 2, boxW, boxH, 8, 'rgba(37, 37, 37, 0.95)', 'rgba(56, 189, 248, 0.7)', 1.5);
    ctx.fillStyle = '#7DD3FC';
    ctx.font = `600 12px ${sans}`;
    ctx.fillText('Control Room', rightX + 8, nodeY - 2);
    ctx.fillStyle = '#94A3B8';
    ctx.font = `500 12px ${mono}`;
    ctx.fillText('iota-dm/dg', rightX + 8, nodeY + 15);

    // Center appliance layers
    const layerLabels = ['Hardware OEM', 'K8s / OpenVINO', 'iota-e / FlexEDGE', 'GRIDMIND ONNX'];
    const layerColors = ['rgba(37, 37, 37, 0.96)', 'rgba(28, 28, 32, 0.96)', 'rgba(56, 189, 248, 0.16)', 'rgba(16, 185, 129, 0.2)'];
    const layerBorders = ['rgba(255,255,255,0.22)', 'rgba(255,255,255,0.22)', '#38BDF8', '#10B981'];
    const appW = w * 0.24;
    const layerH = 20;
    const spacing = state.act5Exploded ? 32 : 22;
    const startY = cy - (spacing * 3 + layerH) / 2;
    for (let i = 0; i < 4; i += 1) {
      const lx = cx - appW / 2;
      const ly = startY + i * spacing;
      roundRect(ctx, lx, ly, appW, layerH, 5, layerColors[i], layerBorders[i], 1.2);
      ctx.fillStyle = i >= 2 ? '#F8FAFC' : '#CBD5E1';
      ctx.font = `500 12px ${mono}`;
      ctx.fillText(layerLabels[i], lx + 8, ly + 14);
    }

    // Top cloud / WAN
    const cloudX = cx;
    const cloudY = Math.max(58, cy - (h * 0.3));
    roundRect(ctx, cloudX - 44, cloudY - 16, 88, 32, 12, mode === 'wan_cut' ? 'rgba(38, 38, 43, 0.85)' : 'rgba(56, 189, 248, 0.16)', mode === 'wan_cut' ? 'rgba(148, 163, 184, 0.3)' : 'rgba(56, 189, 248, 0.65)', 1.2);
    ctx.fillStyle = mode === 'wan_cut' ? '#94A3B8' : '#7DD3FC';
    ctx.font = `600 12px ${mono}`;
    ctx.textAlign = 'center';
    ctx.fillText(mode === 'wan_cut' ? 'WAN OFFLINE' : 'Cloud / WAN', cloudX, cloudY + 4);
    ctx.textAlign = 'left';

    // Uplink line / red X
    ctx.strokeStyle = mode === 'wan_cut' ? 'rgba(239, 68, 68, 0.55)' : 'rgba(56, 189, 248, 0.55)';
    ctx.lineWidth = 2;
    ctx.setLineDash([5, 5]);
    ctx.beginPath();
    ctx.moveTo(cx, startY - 2);
    ctx.lineTo(cx, cloudY + 16);
    ctx.stroke();
    ctx.setLineDash([]);
    if (mode === 'wan_cut') {
      const xY = (startY + cloudY + 16) / 2;
      ctx.strokeStyle = '#EF4444';
      ctx.lineWidth = 4;
      ctx.beginPath();
      ctx.moveTo(cx - 14, xY - 14);
      ctx.lineTo(cx + 14, xY + 14);
      ctx.moveTo(cx + 14, xY - 14);
      ctx.lineTo(cx - 14, xY + 14);
      ctx.stroke();
    }

    // Wired OT cable (left to center) and 3GPP MCPTT arcs (center to right)
    ctx.strokeStyle = mode === 'mcptt_major' ? '#F59E0B' : '#10B981';
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.moveTo(leftX + boxW, nodeY);
    ctx.lineTo(cx - appW / 2, nodeY);
    ctx.stroke();

    ctx.strokeStyle = '#38BDF8';
    ctx.lineWidth = mode === 'mcptt_major' ? 3 : 1.5;
    for (let k = 0; k < 3; k += 1) {
      ctx.beginPath();
      ctx.moveTo(cx + appW / 2, nodeY - 4);
      ctx.quadraticCurveTo((cx + appW / 2 + rightX) / 2, nodeY - 44 - k * 9, rightX, nodeY);
      ctx.stroke();
    }
    if (mode === 'mcptt_major') {
      ctx.fillStyle = '#38BDF8';
      ctx.beginPath();
      ctx.arc((cx + appW / 2 + rightX) / 2, nodeY - 48, 6, 0, Math.PI * 2);
      ctx.fill();
    }

    ctx.fillStyle = mode === 'wan_cut' ? '#EF4444' : mode === 'mcptt_major' ? '#7DD3FC' : '#34D399';
    ctx.font = `600 12px ${mono}`;
    const caption = mode === 'wan_cut'
      ? 'WAN OFFLINE · Local ONNX Active · iota-e resilience'
      : mode === 'mcptt_major'
        ? '3GPP MCPTT approval loop · iota-e Alert Engine'
        : 'Normal · wired OT → local ONNX → cloud sync';
    ctx.fillText(caption, 16, h - 30);
  }

  const drawMap = { act1: drawAct1, act2: drawAct2, act3: drawAct3, act4: drawAct4, act5: drawAct5 };
  function redraw(id) {
    if (drawMap[id] && canvases[id]) drawMap[id]();
  }
  for (const id of STAGE_IDS) redraw(id);

  const observers = [];
  if (typeof ResizeObserver !== 'undefined') {
    for (const id of STAGE_IDS) {
      if (!containers[id] || !canvases[id]) continue;
      const observer = new ResizeObserver(() => redraw(id));
      observer.observe(containers[id]);
      observers.push(observer);
    }
  }
  const onResize = () => {
    for (const id of STAGE_IDS) redraw(id);
  };
  window.addEventListener('resize', onResize, { passive: true });

  const manager = {
    rendererType: 'canvas2d-fallback',
    setAct1Mode(mode) {
      state.act1Mode = mode === 'gridmind' ? 'gridmind' : 'rdgm';
      redraw('act1');
      return state.act1Mode;
    },
    setAct2Level(level) {
      state.act2Level = FOUR_LEVEL_ANALYSIS.some((row) => row.id === level) ? level : 'global';
      redraw('act2');
      return state.act2Level;
    },
    setAct3Module(id) {
      state.act3Module = GRIDMIND_MODULES.some((m) => m.id === id) ? id : 'M1';
      redraw('act3');
      return state.act3Module;
    },
    triggerAct4Scenario(type) {
      state.act4Scenario = ['routine', 'major', 'fdi'].includes(type) ? type : 'routine';
      redraw('act4');
      return state.act4Scenario;
    },
    setAct5Mode(mode) {
      state.act5Mode = ['normal', 'wan_cut', 'mcptt_major'].includes(mode) ? mode : 'normal';
      redraw('act5');
      return state.act5Mode;
    },
    toggleAct5Explode() {
      state.act5Exploded = !state.act5Exploded;
      redraw('act5');
      return state.act5Exploded;
    },
    zoomStage() {
      return false;
    },
    getStatus() {
      const scenes = {};
      for (const id of STAGE_IDS) {
        const container = containers[id];
        const rect = container ? container.getBoundingClientRect() : { width: 0, height: 0 };
        scenes[id] = {
          initialized: true,
          id,
          width: Math.round(rect.width),
          height: Math.round(rect.height),
          state: {}
        };
      }
      scenes.act1.mode = state.act1Mode;
      scenes.act1.state = { mode: state.act1Mode };
      scenes.act2.level = state.act2Level;
      scenes.act2.state = { level: state.act2Level };
      scenes.act3.module = state.act3Module;
      scenes.act3.state = { module: state.act3Module };
      scenes.act4.scenario = state.act4Scenario;
      scenes.act4.state = { scenario: state.act4Scenario };
      scenes.act5.mode = state.act5Mode;
      scenes.act5.exploded = state.act5Exploded;
      scenes.act5.state = { mode: state.act5Mode, exploded: state.act5Exploded };
      return {
        renderer: 'canvas2d-fallback',
        initialized: true,
        allInitialized: true,
        sceneCount: STAGE_IDS.length,
        contexts: 0,
        reducedMotion,
        scenes
      };
    },
    dispose() {
      for (const observer of observers) observer.disconnect();
      window.removeEventListener('resize', onResize);
    }
  };
  return manager;
}
