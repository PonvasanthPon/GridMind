// GRIDMIND × Ecrio — studio-lit single-context Three.js gallery engine.
// One transparent WebGL2 canvas renders five scissor-viewport sculptures on bright gallery paper,
// plus a light-gallery Canvas2D fallback when WebGL2 or CDN modules are unavailable.

import { FOUR_LEVEL_ANALYSIS, GRIDMIND_MODULES } from './showcase_data.js';

const STAGE_IDS = ['act1', 'act2', 'act3', 'act4', 'act5'];

function clamp(value, min, max) {
  return Math.max(min, Math.min(max, value));
}

function getContainers() {
  const map = {};
  for (const id of STAGE_IDS) map[id] = document.getElementById(`stage-${id}`);
  return map;
}

export async function initThreeStages(options = {}) {
  const params = new URLSearchParams(window.location.search);
  const force2d = params.get('renderer') === 'canvas2d';
  let THREE = null;
  let OrbitControls = null;
  let RoomEnvironment = null;

  if (!force2d) {
    try {
      THREE = await import('three');
      const orbitModule = await import('three/addons/controls/OrbitControls.js');
      const roomModule = await import('three/addons/environments/RoomEnvironment.js');
      OrbitControls = orbitModule.OrbitControls;
      RoomEnvironment = roomModule.RoomEnvironment;
    } catch (error) {
      THREE = null;
      OrbitControls = null;
      RoomEnvironment = null;
    }
  }

  if (THREE && OrbitControls && RoomEnvironment) {
    try {
      const probe = document.createElement('canvas');
      const gl = probe.getContext('webgl2');
      if (!gl) throw new Error('WebGL2 unavailable');
      const lose = gl.getExtension('WEBGL_lose_context');
      if (lose) lose.loseContext();
      return createWebGLController(THREE, OrbitControls, RoomEnvironment, options);
    } catch (error) {
      // Light-gallery fallback below, never surface a console error.
    }
  }

  return createFallbackController(options);
}

function createWebGLController(THREE, OrbitControls, RoomEnvironment, options) {
  const containers = getContainers();
  for (const id of STAGE_IDS) {
    if (!containers[id]) throw new Error(`Missing stage slot ${id}`);
  }
  const canvas = document.getElementById('gm-webgl-canvas');
  if (!canvas) throw new Error('Missing studio WebGL canvas');

  const renderer = new THREE.WebGLRenderer({
    canvas,
    antialias: true,
    alpha: true,
    powerPreference: 'high-performance'
  });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setClearColor(0x000000, 0);
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.05;
  renderer.setScissorTest(true);
  document.documentElement.dataset.renderer = 'webgl2';

  const pmrem = new THREE.PMREMGenerator(renderer);
  const envScene = new RoomEnvironment();
  const studioEnv = pmrem.fromScene(envScene, 0.04).texture;
  if (envScene.dispose) envScene.dispose();

  const reducedQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
  let reducedMotion = reducedQuery.matches;
  if (reducedQuery.addEventListener) {
    reducedQuery.addEventListener('change', (event) => {
      reducedMotion = event.matches;
    });
  }

  // ---------- Dieter Rams / Swiss precision studio material library ----------
  const matPorcelain = new THREE.MeshPhysicalMaterial({
    color: 0xF7F7F4,
    roughness: 0.38,
    metalness: 0.02,
    clearcoat: 0.25
  });
  const matAluminum = new THREE.MeshStandardMaterial({
    color: 0xD6D6D2,
    roughness: 0.26,
    metalness: 0.78
  });
  const matGraphite = new THREE.MeshStandardMaterial({
    color: 0x252525,
    roughness: 0.42,
    metalness: 0.45
  });
  const matGlass = new THREE.MeshPhysicalMaterial({
    color: 0xFFFFFF,
    roughness: 0.12,
    metalness: 0.05,
    transparent: true,
    opacity: 0.42,
    clearcoat: 0.8
  });
  const matCobalt = new THREE.MeshPhysicalMaterial({
    color: 0x0052FF,
    emissive: 0x0052FF,
    emissiveIntensity: 0.28,
    roughness: 0.22,
    metalness: 0.15,
    clearcoat: 0.6
  });
  const matFault = new THREE.MeshPhysicalMaterial({
    color: 0xD92D20,
    emissive: 0xD92D20,
    emissiveIntensity: 0.38,
    roughness: 0.28,
    metalness: 0.12
  });
  const matBlackout = new THREE.MeshStandardMaterial({
    color: 0x3A3A38,
    roughness: 0.85,
    metalness: 0.12
  });
  const matShadowFloor = new THREE.ShadowMaterial({ opacity: 0.13 });

  function addEdges(mesh, opacity = 0.16) {
    const edges = new THREE.LineSegments(
      new THREE.EdgesGeometry(mesh.geometry, 25),
      new THREE.LineBasicMaterial({ color: 0x141414, transparent: true, opacity })
    );
    mesh.add(edges);
    return edges;
  }

  function setShadows(mesh, cast = true, receive = true) {
    mesh.castShadow = cast;
    mesh.receiveShadow = receive;
    return mesh;
  }

  function box(w, h, d, material, x = 0, y = 0, z = 0, outline = true, opacity = 0.16) {
    const mesh = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), material);
    mesh.position.set(x, y, z);
    setShadows(mesh);
    if (outline) addEdges(mesh, opacity);
    return mesh;
  }

  function cylinder(rt, rb, h, segments, material, x = 0, y = 0, z = 0, outline = false) {
    const mesh = new THREE.Mesh(new THREE.CylinderGeometry(rt, rb, h, segments), material);
    mesh.position.set(x, y, z);
    setShadows(mesh);
    if (outline) addEdges(mesh, 0.18);
    return mesh;
  }

  function torus(radius, tube, radialSegments, tubularSegments, material, arc = Math.PI * 2) {
    return new THREE.Mesh(new THREE.TorusGeometry(radius, tube, radialSegments, tubularSegments, arc), material);
  }

  function tube(curve, radius, material, tubularSegments = 64, radialSegments = 8) {
    const mesh = new THREE.Mesh(new THREE.TubeGeometry(curve, tubularSegments, radius, radialSegments, false), material);
    setShadows(mesh);
    return mesh;
  }

  function edgeTube(curve, radius, material, tubularSegments = 64) {
    const mesh = new THREE.Mesh(new THREE.TubeGeometry(curve, tubularSegments, radius, 6, false), material);
    mesh.castShadow = false;
    mesh.receiveShadow = false;
    return mesh;
  }

  function v3(x, y, z) {
    return new THREE.Vector3(x, y, z);
  }

  function curve(points) {
    return new THREE.CatmullRomCurve3(points.map((p) => v3(p[0], p[1], p[2])));
  }

  function makeShadowFloor(scene) {
    const floor = new THREE.Mesh(new THREE.PlaneGeometry(36, 36), matShadowFloor);
    floor.rotation.x = -Math.PI / 2;
    floor.position.y = 0;
    floor.receiveShadow = true;
    scene.add(floor);
    return floor;
  }

  function addStudio(scene) {
    scene.environment = studioEnv;
    scene.background = null;
    const hemi = new THREE.HemisphereLight(0xF8FAFC, 0xE2E2DC, 0.95);
    scene.add(hemi);
    const key = new THREE.DirectionalLight(0xFFFFFF, 1.95);
    key.position.set(7, 13, 8);
    key.castShadow = true;
    key.shadow.mapSize.set(1024, 1024);
    key.shadow.bias = -0.0004;
    key.shadow.radius = 3.5;
    key.shadow.camera.near = 0.5;
    key.shadow.camera.far = 42;
    key.shadow.camera.left = -12;
    key.shadow.camera.right = 12;
    key.shadow.camera.top = 12;
    key.shadow.camera.bottom = -12;
    key.shadow.camera.updateProjectionMatrix();
    key.target.position.set(0, 0.6, 0);
    scene.add(key);
    scene.add(key.target);
    const rim = new THREE.DirectionalLight(0xD6E4FF, 0.45);
    rim.position.set(-8, 6, -7);
    scene.add(rim);
    makeShadowFloor(scene);
  }

  // ---------- Scene 1 · architectural substation & ring feeder ----------
  function buildAct1() {
    const scene = new THREE.Scene();
    addStudio(scene);
    const camera = new THREE.PerspectiveCamera(36, 1, 0.1, 100);
    const defaultPos = v3(0, 7.2, 11.4);
    const defaultTarget = v3(0, 0.6, 0);
    camera.position.copy(defaultPos);
    camera.lookAt(defaultTarget);

    const clickTargets = [];
    const state = { mode: 'rdgm' };

    // Primary 110/33 kV substation
    const substation = new THREE.Group();
    substation.position.set(-3.6, 0, 0);
    substation.add(box(2.6, 0.35, 2.0, matPorcelain, 0, 0.175, 0));
    for (const [bx, bz] of [[-0.55, -0.35], [0.55, 0.35]]) {
      const bay = box(0.75, 1.1, 0.75, matAluminum, bx, 0.9, bz);
      substation.add(bay);
      for (let i = 0; i < 4; i += 1) {
        substation.add(box(0.055, 0.86, 0.15, matAluminum, bx - 0.46, 0.9, bz - 0.22 + i * 0.15, false));
        substation.add(box(0.055, 0.86, 0.15, matAluminum, bx + 0.46, 0.9, bz - 0.22 + i * 0.15, false));
      }
      for (const off of [-0.17, 0.17]) {
        substation.add(cylinder(0.055, 0.07, 0.42, 12, matGraphite, bx + off, 1.67, bz));
      }
    }
    scene.add(substation);

    // Ring feeder splines
    const northUpCurve = curve([[-2.35, 0.42, -0.7], [-2.1, 0.42, -1.35], [-0.4, 0.42, -1.85]]);
    const northDownCurve = curve([[-0.4, 0.42, -1.85], [1.5, 0.42, -1.55], [2.95, 0.42, -0.95], [3.4, 0.42, 0]]);
    const southCurve = curve([[-2.35, 0.42, 0.7], [-1.4, 0.42, 1.45], [0.8, 0.42, 1.55], [2.7, 0.42, 1.25], [3.4, 0.42, 0]]);
    const northDownMat = new THREE.MeshStandardMaterial({ color: 0x4A4A48, roughness: 0.55, metalness: 0.35 });
    const southMat = new THREE.MeshStandardMaterial({ color: 0xD6D6D2, roughness: 0.3, metalness: 0.7 });
    scene.add(tube(northUpCurve, 0.065, matAluminum, 48));
    scene.add(tube(northDownCurve, 0.065, northDownMat, 60));
    scene.add(tube(southCurve, 0.065, southMat, 72));

    const dtrDefs = [
      { id: 'DTR-1', x: -2.1, z: -1.35, name: 'DTR-1 · T. Nagar North', loadPct: 62, tempC: 54 },
      { id: 'DTR-2', x: -0.4, z: -1.85, name: 'DTR-2 · Velachery Feeder 11 kV', loadPct: 118, tempC: 118, stress: true },
      { id: 'DTR-3', x: 1.5, z: -1.55, name: 'DTR-3 · Guindy Industrial', loadPct: 71, tempC: 58, north: true },
      { id: 'DTR-4', x: 2.95, z: -0.95, name: 'DTR-4 · Taramani Corridor', loadPct: 68, tempC: 56, north: true },
      { id: 'DTR-5', x: 0.8, z: 1.55, name: 'DTR-5 · Adyar Residential', loadPct: 57, tempC: 52 },
      { id: 'DTR-6', x: 2.7, z: 1.25, name: 'DTR-6 · Velachery South', loadPct: 64, tempC: 53 }
    ];
    const dtrs = [];
    for (const def of dtrDefs) {
      const group = new THREE.Group();
      group.position.set(def.x, 0, def.z);
      group.add(box(0.78, 0.12, 0.78, matPorcelain, 0, 0.06, 0));
      const bodyMat = def.stress
        ? new THREE.MeshPhysicalMaterial({ color: 0xF7F7F4, roughness: 0.32, metalness: 0.04, clearcoat: 0.35, emissive: 0x000000, emissiveIntensity: 0 })
        : matPorcelain;
      const body = box(0.5, 0.55, 0.5, bodyMat, 0, 0.42, 0);
      body.userData = {
        kind: 'dtr',
        id: def.id,
        name: def.name,
        loadPct: def.loadPct,
        tempC: def.tempC,
        north: Boolean(def.north)
      };
      clickTargets.push(body);
      group.add(body);
      for (const sx of [-1, 1]) {
        for (let i = 0; i < 3; i += 1) {
          group.add(box(0.052, 0.42, 0.11, matAluminum, sx * 0.29, 0.42, -0.16 + i * 0.16, false));
        }
      }
      for (const bx of [-0.14, 0, 0.14]) {
        group.add(cylinder(0.03, 0.042, 0.22, 10, matGraphite, bx, 0.81, 0));
      }
      scene.add(group);
      dtrs.push({ def, group, body, bodyMat });
    }
    const stressDtr = dtrs.find((d) => d.def.stress);

    const switchDefs = [
      { id: 'SW-N1', x: -1.45, z: -1.54, name: 'SW-N1 · North upstream FLISR switch' },
      { id: 'SW-N2', x: 0.65, z: -1.72, name: 'SW-N2 · North downstream FLISR switch' },
      { id: 'SW-TIE', x: 3.4, z: 0, name: 'SW-TIE · North–South tie-switch' }
    ];
    const switches = [];
    for (const def of switchDefs) {
      const group = new THREE.Group();
      group.position.set(def.x, 0.45, def.z);
      const mat = matGraphite.clone();
      const body = box(0.34, 0.3, 0.34, mat, 0, 0, 0, true, 0.24);
      body.userData = { kind: 'switch', id: def.id, name: def.name };
      clickTargets.push(body);
      group.add(body);
      const cap = box(0.24, 0.06, 0.24, matAluminum, 0, 0.18, 0, false);
      group.add(cap);
      scene.add(group);
      switches.push({ def, group, body, mat });
    }
    const tieSwitch = switches.find((s) => s.def.id === 'SW-TIE');

    // 12 white-plaster urban blocks — 6 north and 6 south
    const northDefs = [
      [0.95, -2.3, 0.42, 1.15, 0.42], [1.2, -1.08, 0.36, 0.9, 0.36], [2.05, -2.35, 0.45, 1.5, 0.45],
      [2.35, -1.08, 0.38, 1.2, 0.38], [3.15, -1.72, 0.42, 1.35, 0.42], [3.25, -0.35, 0.36, 0.85, 0.36]
    ];
    const southDefs = [
      [0.15, 2.35, 0.42, 1.0, 0.42], [1.35, 2.38, 0.44, 1.45, 0.44], [1.85, 1.08, 0.36, 0.9, 0.36],
      [3.05, 1.85, 0.42, 1.25, 0.42], [3.35, 0.92, 0.38, 1.05, 0.38], [2.45, 2.45, 0.36, 0.8, 0.36]
    ];
    const northBlocks = [];
    const southBlocks = [];
    for (const [x, z, w, h, d] of northDefs) {
      const mesh = box(w, h, d, matPorcelain, x, h / 2, z, true, 0.18);
      const edges = mesh.children[0];
      if (edges && edges.material) edges.material.opacity = 0.26;
      scene.add(mesh);
      northBlocks.push(mesh);
    }
    for (const [x, z, w, h, d] of southDefs) {
      const mesh = box(w, h, d, matPorcelain, x, h / 2, z, true, 0.18);
      const edges = mesh.children[0];
      if (edges && edges.material) edges.material.opacity = 0.26;
      scene.add(mesh);
      southBlocks.push(mesh);
    }

    // DTR-2 floor halos
    const ringMat = new THREE.MeshBasicMaterial({ color: 0xD92D20, transparent: true, opacity: 0.62, side: THREE.DoubleSide, depthWrite: false });
    const ringA = new THREE.Mesh(new THREE.RingGeometry(0.72, 0.8, 56), ringMat);
    ringA.rotation.x = -Math.PI / 2;
    ringA.position.set(-0.4, 0.022, -1.85);
    const ringB = ringA.clone();
    ringB.material = ringMat;
    scene.add(ringA, ringB);
    const haloMat = matCobalt.clone();
    const halo = torus(0.44, 0.032, 10, 36, haloMat);
    halo.rotation.x = Math.PI / 2;
    halo.position.set(-0.4, 0.82, -1.85);
    halo.visible = false;
    scene.add(halo);

    // 14 animated energy packets
    const stallCurve = curve([[-2.35, 0.42, -0.7], [-1.9, 0.44, -1.18], [-1.15, 0.44, -1.62], [-0.68, 0.44, -1.82]]);
    const rerouteCurve = curve([[-2.35, 0.42, 0.7], [-1.4, 0.42, 1.45], [0.8, 0.42, 1.55], [2.7, 0.42, 1.25], [3.4, 0.42, 0], [2.95, 0.42, -0.95], [1.5, 0.42, -1.55]]);
    const packetMat = new THREE.MeshStandardMaterial({ color: 0xD92D20, emissive: 0xD92D20, emissiveIntensity: 0.5, roughness: 0.25, metalness: 0.15 });
    const packetInst = new THREE.InstancedMesh(new THREE.SphereGeometry(0.11, 12, 10), packetMat, 14);
    packetInst.castShadow = false;
    scene.add(packetInst);
    const dummy = new THREE.Object3D();
    const packetPhases = Array.from({ length: 14 }, (_, i) => i / 14);
    const temp = new THREE.Vector3();

    function applyMode(mode) {
      state.mode = mode;
      const healing = mode === 'gridmind';
      packetMat.color.setHex(healing ? 0x0052FF : 0xD92D20);
      packetMat.emissive.setHex(healing ? 0x0052FF : 0xD92D20);
      ringMat.color.setHex(healing ? 0x0052FF : 0xD92D20);
      halo.visible = healing;
      haloMat.color.setHex(0x0052FF);
      haloMat.emissive.setHex(0x0052FF);
      northDownMat.color.setHex(healing ? 0x0052FF : 0x4A4A48);
      northDownMat.emissive.setHex(healing ? 0x0052FF : 0x000000);
      northDownMat.emissiveIntensity = healing ? 0.25 : 0;
      southMat.color.setHex(healing ? 0x0052FF : 0xD6D6D2);
      southMat.emissive.setHex(healing ? 0x0052FF : 0x000000);
      southMat.emissiveIntensity = healing ? 0.2 : 0;
      for (const sw of switches) {
        sw.mat.color.setHex(healing ? 0x0052FF : 0x252525);
        sw.mat.emissive.setHex(healing ? 0x0052FF : 0x000000);
        sw.mat.emissiveIntensity = healing ? 0.5 : 0;
        sw.mat.roughness = 0.42;
        sw.mat.metalness = 0.45;
      }
      for (const mesh of northBlocks) mesh.material = healing ? matPorcelain : matBlackout;
      if (stressDtr) {
        stressDtr.bodyMat.emissive.setHex(healing ? 0x0052FF : 0xD92D20);
        stressDtr.bodyMat.emissiveIntensity = healing ? 0.18 : 0.42;
      }
    }

    function update(dt, elapsed) {
      const healing = state.mode === 'gridmind';
      const pulse = reducedMotion ? 0.5 : 0.5 + 0.5 * Math.sin(elapsed * 3.2);
      if (stressDtr) {
        stressDtr.bodyMat.emissiveIntensity = healing ? 0.14 + 0.16 * pulse : 0.34 + 0.42 * pulse;
      }
      const ringPulse = reducedMotion ? 1.05 : 1 + 0.2 * pulse;
      ringA.scale.setScalar(ringPulse);
      ringB.scale.setScalar(reducedMotion ? 1.25 : 1.25 + 0.2 * (1 - pulse));
      ringMat.opacity = reducedMotion ? 0.5 : 0.4 + 0.28 * pulse;
      if (halo.visible) {
        halo.scale.setScalar(reducedMotion ? 1.04 : 1 + 0.06 * pulse);
        haloMat.emissiveIntensity = 0.42 + 0.34 * pulse;
      }
      if (tieSwitch) {
        tieSwitch.mat.emissiveIntensity = healing ? 0.38 + 0.3 * pulse : 0;
      }
      for (let i = 0; i < 14; i += 1) {
        const phase = packetPhases[i];
        if (healing) {
          const t = reducedMotion ? phase : (phase + elapsed * 0.15) % 1;
          rerouteCurve.getPoint(t, temp);
          dummy.scale.setScalar(1);
        } else {
          let t = reducedMotion ? phase * 0.9 : (phase + elapsed * 0.1) % 1;
          if (t > 0.88) t = 0.88 - Math.abs(Math.sin((t - 0.88) * 17 + i)) * 0.07;
          stallCurve.getPoint(clamp(t, 0, 0.9), temp);
          if (t > 0.82) {
            temp.x += Math.sin((reducedMotion ? 0 : elapsed) * 15 + i) * 0.025;
            temp.y += Math.cos((reducedMotion ? 0 : elapsed) * 13 + i) * 0.018;
          }
          dummy.scale.setScalar(0.88);
        }
        dummy.position.copy(temp);
        dummy.updateMatrix();
        packetInst.setMatrixAt(i, dummy.matrix);
      }
      packetInst.instanceMatrix.needsUpdate = true;
    }

    function onPick(userData) {
      if (!userData) return;
      const healing = state.mode === 'gridmind';
      if (userData.kind === 'dtr') {
        if (userData.id === 'DTR-2') {
          options.onAct1Inspect?.({
            title: 'DTR-2 · Velachery Feeder 11 kV',
            body: healing
              ? '+60 min pre-fault warning · cobalt containment halo · FLISR reroutes via SW-TIE · downstream blocks stay porcelain-lit'
              : '118°C thermal runaway · post-outage call · downstream north feeder graphite · 6 northern blocks blacked out'
          });
        } else {
          const dark = !healing && userData.north;
          options.onAct1Inspect?.({
            title: userData.id,
            body: `${userData.name} · load ${userData.loadPct}% · ${userData.tempC}°C · ${dark ? 'blacked out downstream of DTR-2' : 'energised and monitored'}`
          });
        }
      } else if (userData.kind === 'switch') {
        options.onAct1Inspect?.({
          title: userData.id,
          body: healing
            ? `${userData.name} · Electric Cobalt · FLISR switching active`
            : `${userData.name} · manual switch untouched · reactive crew dispatch pending`
        });
      }
    }

    applyMode('rdgm');

    return {
      scene,
      camera,
      defaultPos,
      defaultTarget,
      baseFov: 36,
      minPolar: 0.35,
      maxPolar: Math.PI / 2 - 0.08,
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

  // ---------- Scene 2 · architectural scale & savings monoliths ----------
  function buildAct2() {
    const scene = new THREE.Scene();
    addStudio(scene);
    const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 100);
    const defaultPos = v3(0, 4.8, 9.6);
    const defaultTarget = v3(0, 2.0, 0);
    camera.position.copy(defaultPos);
    camera.lookAt(defaultTarget);

    const clickTargets = [];
    const turntable = new THREE.Group();
    scene.add(turntable);
    const plinth = cylinder(3.4, 3.55, 0.18, 64, matAluminum, 0, 0.09, 0);
    plinth.castShadow = true;
    plinth.receiveShadow = true;
    turntable.add(plinth);
    const hub = cylinder(0.35, 0.42, 0.08, 32, matGraphite, 0, 0.2, 0);
    turntable.add(hub);

    const ringSpecs = [
      { id: 'global', radius: 3.05 },
      { id: 'india', radius: 2.3 },
      { id: 'tamilnadu', radius: 1.55 },
      { id: 'chennai', radius: 0.8 }
    ];
    const rings = {};
    for (const spec of ringSpecs) {
      const mat = new THREE.MeshBasicMaterial({ color: 0x141414, transparent: true, opacity: 0.22, side: THREE.DoubleSide, depthWrite: false });
      const ring = new THREE.Mesh(new THREE.RingGeometry(spec.radius - 0.022, spec.radius + 0.022, 96), mat);
      ring.rotation.x = -Math.PI / 2;
      ring.position.y = 0.19;
      turntable.add(ring);
      rings[spec.id] = { mesh: ring, mat };
    }
    // Engraved radial index on rotating plinth
    turntable.add(box(0.06, 0.012, 0.55, matGraphite, 0, 0.196, 2.85, false));

    const prismGeo = new THREE.CylinderGeometry(0.74, 0.74, 1, 8);
    prismGeo.rotateY(Math.PI / 8);
    prismGeo.translate(0, 0.5, 0);
    const lossMat = new THREE.MeshPhysicalMaterial({ color: 0xD92D20, emissive: 0xD92D20, emissiveIntensity: 0.16, roughness: 0.25, metalness: 0.08, clearcoat: 0.5, transparent: true, opacity: 0.86 });
    const investMat = new THREE.MeshPhysicalMaterial({ color: 0xD6D6D2, roughness: 0.24, metalness: 0.78, clearcoat: 0.18 });
    const savingsMat = new THREE.MeshPhysicalMaterial({ color: 0x0052FF, emissive: 0x0052FF, emissiveIntensity: 0.22, roughness: 0.18, metalness: 0.12, clearcoat: 0.75 });
    const prismDefs = [
      { key: 'loss', x: -1.65, mat: lossMat, label: 'Annual RDGM losses' },
      { key: 'invest', x: 0, mat: investMat, label: 'Current investment to solve' },
      { key: 'savings', x: 1.65, mat: savingsMat, label: 'Projected GRIDMIND savings' }
    ];
    const prisms = {};
    for (const def of prismDefs) {
      const group = new THREE.Group();
      group.position.set(def.x, 0.18, 0);
      const mesh = new THREE.Mesh(prismGeo, def.mat);
      setShadows(mesh);
      addEdges(mesh, 0.26);
      mesh.userData = { kind: 'prism', key: def.key, label: def.label };
      clickTargets.push(mesh);
      group.add(mesh);
      // slim machined collar at the crown
      const collar = cylinder(0.78, 0.78, 0.06, 8, matAluminum, 0, 1.02, 0);
      collar.rotation.y = Math.PI / 8;
      mesh.add(collar);
      scene.add(group);
      prisms[def.key] = { mesh, group, current: 2, target: 2 };
    }

    const order = ['global', 'india', 'tamilnadu', 'chennai'];
    const state = { level: 'india', turntableTarget: Math.PI / 2 };

    function applyLevel(id, immediate = false) {
      const level = FOUR_LEVEL_ANALYSIS.find((row) => row.id === id) || FOUR_LEVEL_ANALYSIS[1];
      state.level = level.id;
      const idx = Math.max(0, order.indexOf(level.id));
      state.turntableTarget = idx * (Math.PI / 2);
      for (const key of ['loss', 'invest', 'savings']) {
        const p = prisms[key];
        p.target = level.scaleHeights[key];
        if (immediate) p.current = p.target;
        p.mesh.scale.y = p.current;
      }
      for (const spec of ringSpecs) {
        const r = rings[spec.id];
        const active = spec.id === level.id;
        r.mat.color.setHex(active ? 0x0052FF : 0x141414);
        r.mat.opacity = active ? 0.78 : 0.22;
      }
      if (immediate) turntable.rotation.y = state.turntableTarget;
    }

    function update(dt, elapsed) {
      const f = reducedMotion ? 1 : 1 - Math.pow(0.89, Math.min(60, dt * 60));
      for (const key of ['loss', 'invest', 'savings']) {
        const p = prisms[key];
        p.current += (p.target - p.current) * f;
        p.mesh.scale.y = p.current;
      }
      turntable.rotation.y += (state.turntableTarget - turntable.rotation.y) * f;
      const activeRing = rings[state.level];
      if (activeRing) {
        const pulse = reducedMotion ? 1 : 1 + 0.018 * Math.sin(elapsed * 2.4);
        activeRing.mesh.scale.set(pulse, pulse, 1);
        activeRing.mat.opacity = reducedMotion ? 0.74 : 0.68 + 0.14 * (0.5 + 0.5 * Math.sin(elapsed * 2.4));
      }
      lossMat.emissiveIntensity = reducedMotion ? 0.16 : 0.14 + 0.08 * (0.5 + 0.5 * Math.sin(elapsed * 2.1));
      savingsMat.emissiveIntensity = reducedMotion ? 0.22 : 0.2 + 0.16 * (0.5 + 0.5 * Math.sin(elapsed * 2.6 + 1));
    }

    applyLevel('india', true);

    return {
      scene,
      camera,
      defaultPos,
      defaultTarget,
      baseFov: 38,
      minPolar: 0.35,
      maxPolar: Math.PI / 2 - 0.08,
      clickTargets,
      update,
      onPick(userData) {
        if (userData && userData.kind === 'prism') options.onAct2Prism?.(userData.key);
      },
      setLevel(id) {
        applyLevel(id, false);
      },
      getState() {
        return { level: state.level };
      }
    };
  }

  // ---------- Scene 3 · exploded 5-layer ONNX stack ----------
  function buildAct3() {
    const scene = new THREE.Scene();
    addStudio(scene);
    const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 100);
    const defaultPos = v3(4.8, 4.2, 7.6);
    const defaultTarget = v3(0, 2.1, 0);
    camera.position.copy(defaultPos);
    camera.lookAt(defaultTarget);

    const clickTargets = [];
    const ids = ['M1', 'M2', 'M3', 'M4', 'M5'];
    const plates = {};
    const plateYs = [0.7, 1.4, 2.1, 2.8, 3.5];

    // Four slender vertical graphite alignment rods
    for (const x of [-1.9, 1.9]) {
      for (const z of [-1.3, 1.3]) {
        scene.add(cylinder(0.026, 0.026, 4.05, 10, matGraphite, x, 2.02, z));
      }
    }
    // Two cobalt tensor bus rods
    const busMat = matCobalt.clone();
    for (const x of [-1.05, 1.05]) {
      const bus = cylinder(0.022, 0.022, 3.4, 10, busMat, x, 2.1, 0.52);
      scene.add(bus);
    }

    function makeTrace(id, mat) {
      const trace = new THREE.Group();
      trace.position.y = 0.09;
      if (id === 'M1') {
        const r1 = torus(0.48, 0.035, 8, 40, mat);
        r1.rotation.x = -Math.PI / 2;
        trace.add(r1);
        const r2 = torus(0.24, 0.028, 8, 28, mat);
        r2.rotation.x = -Math.PI / 2;
        trace.add(r2);
        const core = new THREE.Mesh(new THREE.SphereGeometry(0.075, 12, 10), mat);
        trace.add(core);
      } else if (id === 'M2') {
        for (const [x, z] of [[-0.8, -0.42], [0.8, -0.42], [0.8, 0.42], [-0.8, 0.42]]) {
          trace.add(box(0.17, 0.055, 0.17, mat, x, 0.02, z, false));
        }
        trace.add(box(1.6, 0.04, 0.055, mat, 0, 0.02, -0.42, false));
        trace.add(box(1.6, 0.04, 0.055, mat, 0, 0.02, 0.42, false));
        trace.add(box(0.055, 0.04, 0.84, mat, -0.8, 0.02, 0, false));
        trace.add(box(0.055, 0.04, 0.84, mat, 0.8, 0.02, 0, false));
      } else if (id === 'M3') {
        const bars = [[-0.45, 0.18], [0, 0.32], [0.45, 0.46]];
        for (const [x, h] of bars) {
          trace.add(box(0.22, h, 0.22, mat, x, h / 2 + 0.02, 0, false));
        }
        trace.add(box(1.3, 0.035, 0.32, mat, 0, 0.02, 0, false));
      } else if (id === 'M4') {
        const pts = [
          v3(-1.2, 0.03, 0), v3(-0.8, 0.03, -0.28), v3(-0.4, 0.03, 0.22), v3(0, 0.03, -0.16),
          v3(0.4, 0.03, 0.28), v3(0.8, 0.03, -0.18), v3(1.2, 0.03, 0)
        ];
        const line = new THREE.Line(
          new THREE.BufferGeometry().setFromPoints(pts),
          new THREE.LineBasicMaterial({ color: mat.color.getHex(), transparent: true, opacity: 0.9 })
        );
        trace.add(line);
        for (const idx of [1, 3, 5]) {
          const node = new THREE.Mesh(new THREE.SphereGeometry(0.055, 10, 8), mat);
          node.position.copy(pts[idx]);
          trace.add(node);
        }
      } else {
        const hex = new THREE.Mesh(new THREE.CylinderGeometry(0.42, 0.42, 0.055, 6), mat);
        hex.position.y = 0.03;
        trace.add(hex);
        const inner = new THREE.Mesh(new THREE.CylinderGeometry(0.22, 0.22, 0.065, 6), matGraphite);
        inner.position.y = 0.04;
        trace.add(inner);
      }
      return trace;
    }

    for (let i = 0; i < ids.length; i += 1) {
      const id = ids[i];
      const mod = GRIDMIND_MODULES.find((m) => m.id === id);
      const group = new THREE.Group();
      group.position.set(0, plateYs[i], 0);
      const glass = new THREE.Mesh(new THREE.BoxGeometry(3.5, 0.14, 2.3), matGlass);
      glass.receiveShadow = true;
      addEdges(glass, 0.22);
      group.add(glass);
      const bezelMat = matPorcelain.clone();
      const bezelFront = box(3.7, 0.18, 0.12, bezelMat, 0, 0, 1.19);
      const bezelBack = box(3.7, 0.18, 0.12, bezelMat, 0, 0, -1.19);
      const bezelLeft = box(0.12, 0.18, 2.36, bezelMat, -1.79, 0, 0);
      const bezelRight = box(0.12, 0.18, 2.36, bezelMat, 1.79, 0, 0);
      group.add(bezelFront, bezelBack, bezelLeft, bezelRight);
      const traceMat = new THREE.MeshStandardMaterial({ color: 0x6F6F6A, roughness: 0.4, metalness: 0.3, emissive: 0x000000, emissiveIntensity: 0 });
      const traceGroup = makeTrace(id, traceMat);
      group.add(traceGroup);
      const hit = new THREE.Mesh(
        new THREE.BoxGeometry(3.78, 0.26, 2.5),
        new THREE.MeshBasicMaterial({ transparent: true, opacity: 0, depthWrite: false })
      );
      hit.userData = { kind: 'module', id, name: mod ? mod.name : id };
      clickTargets.push(hit);
      group.add(hit);
      scene.add(group);
      plates[id] = { id, group, glass, bezelMat, traceMat, currentZ: 0, targetZ: 0, y: plateYs[i] };
    }

    // Cobalt data beads along vertical tensor buses
    const beadMat = matCobalt.clone();
    const beads = [];
    for (let i = 0; i < 12; i += 1) {
      const bead = new THREE.Mesh(new THREE.SphereGeometry(0.058, 10, 8), beadMat);
      bead.castShadow = false;
      scene.add(bead);
      beads.push({ mesh: bead, beamX: i % 2 === 0 ? -1.05 : 1.05, phase: (i % 6) / 6 });
    }

    const state = { module: 'M2' };

    function applyModule(id, immediate = false) {
      const next = ids.includes(id) ? id : 'M2';
      state.module = next;
      for (const key of ids) {
        const p = plates[key];
        const active = key === next;
        p.targetZ = active ? 1.15 : 0;
        if (immediate) {
          p.currentZ = p.targetZ;
          p.group.position.z = p.currentZ;
        }
        p.bezelMat.color.setHex(active ? 0x0052FF : 0xF7F7F4);
        p.bezelMat.emissive.setHex(active ? 0x0052FF : 0x000000);
        p.bezelMat.emissiveIntensity = active ? 0.32 : 0;
        p.traceMat.color.setHex(active ? 0x0052FF : 0x6F6F6A);
        p.traceMat.emissive.setHex(active ? 0x0052FF : 0x000000);
        p.traceMat.emissiveIntensity = active ? 0.75 : 0;
      }
      // Update M4 line trace color (LineBasicMaterial is separate)
      const m4 = plates.M4;
      if (m4 && m4.group) {
        m4.group.traverse((obj) => {
          if (obj.isLine && obj.material && obj.material.isLineBasicMaterial) {
            obj.material.color.setHex(next === 'M4' ? 0x0052FF : 0x6F6F6A);
          }
        });
      }
    }

    function update(dt, elapsed) {
      const f = reducedMotion ? 1 : 1 - Math.pow(0.89, Math.min(60, dt * 60));
      for (const id of ids) {
        const p = plates[id];
        p.currentZ += (p.targetZ - p.currentZ) * f;
        p.group.position.z = p.currentZ;
        if (id === state.module) {
          const pulse = reducedMotion ? 0.5 : 0.5 + 0.5 * Math.sin(elapsed * 2.8);
          p.bezelMat.emissiveIntensity = 0.26 + 0.14 * pulse;
          p.traceMat.emissiveIntensity = 0.65 + 0.32 * pulse;
        }
      }
      const selectedIndex = Math.max(0, ids.indexOf(state.module));
      const focusY = plateYs[selectedIndex];
      for (const bead of beads) {
        const rise = reducedMotion ? (bead.phase - 0.5) : (((bead.phase + elapsed * 0.18) % 1) - 0.5);
        bead.mesh.position.set(bead.beamX, clamp(focusY + rise * 1.15, 0.55, 3.7), 0.52);
        bead.mesh.scale.setScalar(0.85 + 0.25 * Math.sin((bead.phase + (reducedMotion ? 0 : elapsed * 0.4)) * Math.PI * 2));
      }
      busMat.emissiveIntensity = reducedMotion ? 0.3 : 0.26 + 0.14 * (0.5 + 0.5 * Math.sin(elapsed * 3.0));
    }

    applyModule('M2', true);

    return {
      scene,
      camera,
      defaultPos,
      defaultTarget,
      baseFov: 38,
      minPolar: 0.35,
      maxPolar: Math.PI / 2 - 0.08,
      clickTargets,
      update,
      onPick(userData) {
        if (userData && userData.kind === 'module') options.onAct3Pick?.(userData.id);
      },
      setModule(id) {
        applyModule(id, false);
      },
      getState() {
        return { module: state.module };
      }
    };
  }

  // ---------- Scene 4 · deterministic physics & governance pipeline ----------
  function buildAct4() {
    const scene = new THREE.Scene();
    addStudio(scene);
    const camera = new THREE.PerspectiveCamera(36, 1, 0.1, 100);
    const defaultPos = v3(0, 4.4, 10.8);
    const defaultTarget = v3(0, 1.3, 0);
    camera.position.copy(defaultPos);
    camera.lookAt(defaultTarget);

    const clickTargets = [];
    scene.add(box(11.6, 0.08, 3.4, matPorcelain, 0, 0.04, 0, true, 0.1));

    // Station 1 — Open API passive OT tap
    const s1 = new THREE.Group();
    s1.position.set(-4.2, 0, 0);
    s1.add(box(1.55, 0.2, 1.55, matPorcelain, 0, 0.1, 0));
    const housing = box(1.15, 0.95, 1.15, matPorcelain, 0, 0.68, 0);
    housing.userData = { kind: 'station', id: 'openapi', name: 'Open API passive OT tap' };
    clickTargets.push(housing);
    s1.add(housing);
    for (const y of [0.48, 0.68, 0.88]) {
      const inlet = cylinder(0.075, 0.075, 0.36, 12, matAluminum, 0.2, y, 0.68);
      inlet.rotation.x = Math.PI / 2;
      s1.add(inlet);
    }
    s1.add(box(1.2, 0.06, 1.2, matAluminum, 0, 1.19, 0));
    scene.add(s1);

    // Station 2 — OpenDSS AC power-flow gyroscope
    const s2 = new THREE.Group();
    s2.position.set(-1.4, 0, 0);
    s2.add(cylinder(0.82, 0.88, 0.14, 48, matPorcelain, 0, 0.07, 0));
    const gyro = new THREE.Group();
    gyro.position.set(0, 1.02, 0);
    const outerRing = torus(0.72, 0.075, 12, 48, matAluminum);
    outerRing.rotation.x = 0.5;
    const innerRing = torus(0.5, 0.055, 12, 40, matCobalt);
    innerRing.rotation.y = 0.8;
    const gyroCore = box(0.34, 0.34, 0.34, matPorcelain, 0, 0, 0);
    gyro.add(outerRing, innerRing, gyroCore);
    s2.add(gyro);
    scene.add(s2);

    // Station 3 — 8/8 ONNX + 2.55 ms MILP monolith
    const s3 = new THREE.Group();
    s3.position.set(1.4, 0, 0);
    s3.add(box(1.85, 0.2, 1.65, matPorcelain, 0, 0.1, 0));
    const monolith = box(1.6, 1.5, 1.3, matGraphite, 0, 0.95, 0, true, 0.3);
    monolith.userData = { kind: 'station', id: 'onnx', name: '8/8 ONNX and 2.55 ms MILP engine' };
    clickTargets.push(monolith);
    s3.add(monolith);
    s3.add(box(1.66, 0.08, 1.36, matAluminum, 0, 0.24, 0));
    const bladeMat = matCobalt.clone();
    for (let i = 0; i < 8; i += 1) {
      const col = i % 4;
      const row = Math.floor(i / 4);
      const blade = box(0.13, 0.42, 0.07, bladeMat, -0.45 + col * 0.3, 0.74 + row * 0.5, 0.66, false);
      s3.add(blade);
    }
    scene.add(s3);

    // Station 4 — Governance & Safety Gate
    const s4 = new THREE.Group();
    s4.position.set(4.2, 0, 0);
    s4.add(box(1.75, 0.2, 1.75, matPorcelain, 0, 0.1, 0));
    const postL = box(0.22, 2.1, 0.42, matGraphite, -0.46, 1.25, 0, true, 0.24);
    const postR = box(0.22, 2.1, 0.42, matGraphite, 0.46, 1.25, 0, true, 0.24);
    s4.add(postL, postR);
    s4.add(box(1.14, 0.22, 0.42, matGraphite, 0, 2.25, 0, true, 0.24));
    s4.add(box(0.8, 0.14, 0.5, matAluminum, 0, 2.05, 0));
    const gateStatusMat = new THREE.MeshStandardMaterial({ color: 0x0052FF, emissive: 0x0052FF, emissiveIntensity: 0.65, roughness: 0.25, metalness: 0.2 });
    const gateStatus = torus(0.28, 0.042, 8, 30, gateStatusMat);
    gateStatus.position.set(0, 1.55, 0.28);
    s4.add(gateStatus);

    // Upper cobalt autonomous track
    const upperMat = new THREE.MeshStandardMaterial({ color: 0x0052FF, emissive: 0x0052FF, emissiveIntensity: 0.5, roughness: 0.25, metalness: 0.2 });
    const upperTrack = cylinder(0.07, 0.07, 1.15, 16, upperMat, 1.07, 1.95, 0);
    upperTrack.rotation.z = Math.PI / 2;
    s4.add(upperTrack);
    const upperPortal = torus(0.29, 0.06, 10, 28, upperMat);
    upperPortal.position.set(1.66, 1.95, 0);
    s4.add(upperPortal);

    // Lower crimson human-approval lock gate
    const lowerMat = new THREE.MeshStandardMaterial({ color: 0xD92D20, emissive: 0xD92D20, emissiveIntensity: 0.16, roughness: 0.28, metalness: 0.15, transparent: true, opacity: 0.42 });
    const lowerTrack = cylinder(0.06, 0.06, 0.85, 16, lowerMat, 0.92, 0.62, 0);
    lowerTrack.rotation.z = Math.PI / 2;
    s4.add(lowerTrack);
    const lowerPortal = torus(0.3, 0.07, 10, 28, lowerMat);
    lowerPortal.position.set(1.38, 0.62, 0.12);
    s4.add(lowerPortal);
    const barrier = box(0.16, 0.95, 0.16, matGraphite, 1.38, 2.25, 0.18, true, 0.35);
    s4.add(barrier);
    scene.add(s4);

    // M5 integrity shield between station 2 and station 3
    const shieldGroup = new THREE.Group();
    shieldGroup.position.set(0.15, 1.28, 0.55);
    const shieldMat = new THREE.MeshPhysicalMaterial({ color: 0x0052FF, emissive: 0x0052FF, emissiveIntensity: 0.35, roughness: 0.22, metalness: 0.18, transparent: true, opacity: 0.72, clearcoat: 0.5 });
    const shieldRing = torus(0.55, 0.055, 6, 28, shieldMat);
    const shieldPlate = new THREE.Mesh(new THREE.CircleGeometry(0.5, 6), new THREE.MeshBasicMaterial({ color: 0x0052FF, transparent: true, opacity: 0.1, side: THREE.DoubleSide }));
    shieldGroup.add(shieldPlate, shieldRing);
    shieldGroup.visible = false;
    scene.add(shieldGroup);

    // Main packet
    const packetMat = new THREE.MeshStandardMaterial({ color: 0x0052FF, emissive: 0x0052FF, emissiveIntensity: 0.55, roughness: 0.22, metalness: 0.2 });
    const packet = new THREE.Mesh(new THREE.SphereGeometry(0.12, 14, 12), packetMat);
    packet.castShadow = true;
    scene.add(packet);

    // 12 shatter particles for FDI collision
    const shatterMat = new THREE.MeshStandardMaterial({ color: 0xD92D20, emissive: 0xD92D20, emissiveIntensity: 0.45, roughness: 0.3, metalness: 0.1 });
    const shatterInst = new THREE.InstancedMesh(new THREE.BoxGeometry(0.075, 0.075, 0.075), shatterMat, 12);
    shatterInst.visible = false;
    shatterInst.castShadow = false;
    scene.add(shatterInst);
    const shatterDirs = Array.from({ length: 12 }, (_, i) => {
      const a = (i / 12) * Math.PI * 2;
      return v3(Math.cos(a) * (0.7 + (i % 3) * 0.25), Math.sin(a) * (0.5 + (i % 2) * 0.3) + 0.35, 0.25 + (i % 4) * 0.12);
    });

    const pathRoutine = [
      [-4.2, 0.85, 0], [-1.4, 1.02, 0], [1.4, 1.15, 0.7], [4.2, 1.35, 0.3],
      [4.75, 1.95, 0], [5.85, 1.95, 0]
    ];
    const pathMajor = [
      [-4.2, 0.85, 0], [-1.4, 1.02, 0], [1.4, 1.15, 0.7], [4.2, 1.05, 0.3],
      [4.75, 0.62, 0.16], [5.55, 0.62, 0.12]
    ];
    const pathFdi = [
      [-4.2, 0.85, 0], [-2.7, 0.92, 0.18], [-1.4, 1.05, 0.32], [-0.55, 1.18, 0.48], [0.15, 1.28, 0.55]
    ];

    function samplePath(points, t, out) {
      const scaled = clamp(t, 0, 1) * (points.length - 1);
      const i = Math.min(points.length - 2, Math.floor(scaled));
      const f = scaled - i;
      const a = points[i];
      const b = points[i + 1];
      out.set(a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f);
      return out;
    }

    const temp = new THREE.Vector3();
    const dummy = new THREE.Object3D();
    const state = { scenario: 'routine', time: 0 };

    function applyScenario(scenario, immediate = false) {
      const next = ['routine', 'major', 'fdi'].includes(scenario) ? scenario : 'routine';
      state.scenario = next;
      state.time = 0;
      if (next === 'routine') {
        packetMat.color.setHex(0x0052FF);
        packetMat.emissive.setHex(0x0052FF);
        upperMat.color.setHex(0x0052FF);
        upperMat.emissive.setHex(0x0052FF);
        upperMat.emissiveIntensity = 1.0;
        lowerMat.color.setHex(0xD92D20);
        lowerMat.emissive.setHex(0xD92D20);
        lowerMat.emissiveIntensity = 0.12;
        lowerMat.opacity = 0.36;
        gateStatusMat.color.setHex(0x0052FF);
        gateStatusMat.emissive.setHex(0x0052FF);
        gateStatusMat.emissiveIntensity = 0.9;
        shieldGroup.visible = false;
        shatterInst.visible = false;
        barrier.visible = false;
        barrier.position.y = immediate ? 2.25 : barrier.position.y;
      } else if (next === 'major') {
        packetMat.color.setHex(0xD92D20);
        packetMat.emissive.setHex(0xD92D20);
        upperMat.color.setHex(0x8A8A86);
        upperMat.emissive.setHex(0x000000);
        upperMat.emissiveIntensity = 0.08;
        lowerMat.color.setHex(0xD92D20);
        lowerMat.emissive.setHex(0xD92D20);
        lowerMat.emissiveIntensity = 1.1;
        lowerMat.opacity = 0.95;
        gateStatusMat.color.setHex(0xD92D20);
        gateStatusMat.emissive.setHex(0xD92D20);
        gateStatusMat.emissiveIntensity = 1.1;
        shieldGroup.visible = false;
        shatterInst.visible = false;
        barrier.visible = true;
        if (immediate) barrier.position.y = 0.8;
      } else {
        packetMat.color.setHex(0xD92D20);
        packetMat.emissive.setHex(0xD92D20);
        upperMat.color.setHex(0x0052FF);
        upperMat.emissive.setHex(0x0052FF);
        upperMat.emissiveIntensity = 0.55;
        lowerMat.color.setHex(0xD92D20);
        lowerMat.emissive.setHex(0xD92D20);
        lowerMat.emissiveIntensity = 0.12;
        lowerMat.opacity = 0.34;
        gateStatusMat.color.setHex(0x0052FF);
        gateStatusMat.emissive.setHex(0x0052FF);
        gateStatusMat.emissiveIntensity = 0.8;
        shieldGroup.visible = true;
        shatterInst.visible = false;
        barrier.visible = false;
        barrier.position.y = immediate ? 2.25 : barrier.position.y;
      }
    }

    function update(dt, elapsed) {
      if (!reducedMotion) state.time += dt;
      const scenario = state.scenario;
      const pulse = reducedMotion ? 0.55 : 0.5 + 0.5 * Math.sin(elapsed * 3.4);
      const f = reducedMotion ? 1 : Math.min(1, dt * 7);
      if (!reducedMotion) {
        gyro.rotation.y += dt * 0.55;
        outerRing.rotation.z += dt * 0.65;
        innerRing.rotation.x -= dt * 0.75;
      } else {
        gyro.rotation.y = 0.4;
        outerRing.rotation.z = 0.3;
        innerRing.rotation.x = 0.3;
      }
      bladeMat.emissiveIntensity = 0.3 + 0.3 * pulse;

      if (scenario === 'routine') {
        packet.visible = true;
        const t = reducedMotion ? 0.58 : (state.time * 0.42) % 1;
        samplePath(pathRoutine, t, temp);
        packet.position.copy(temp);
        packet.scale.setScalar(1);
        upperMat.emissiveIntensity = 0.8 + 0.5 * pulse;
        upperPortal.scale.setScalar(1 + 0.05 * pulse);
        gateStatusMat.emissiveIntensity = 0.75 + 0.4 * pulse;
        barrier.position.y += (2.25 - barrier.position.y) * f;
        lowerMat.emissiveIntensity = 0.1 + 0.05 * pulse;
      } else if (scenario === 'major') {
        packet.visible = true;
        const t = reducedMotion ? 1 : Math.min(1, state.time / 1.15);
        samplePath(pathMajor, t * 0.86, temp);
        packet.position.copy(temp);
        packet.scale.setScalar(1 + 0.08 * pulse);
        barrier.position.y += (0.8 - barrier.position.y) * f;
        lowerMat.emissiveIntensity = 1.0 + 0.9 * pulse;
        lowerPortal.scale.setScalar(1 + 0.07 * pulse);
        gateStatusMat.emissiveIntensity = 0.95 + 0.8 * pulse;
        upperMat.emissiveIntensity = 0.08;
      } else {
        shieldGroup.visible = true;
        const cycle = reducedMotion ? 0.72 : state.time % 2.4;
        shieldGroup.rotation.z = reducedMotion ? 0 : state.time * 0.55;
        const shieldScale = 1 + 0.1 * pulse;
        shieldGroup.scale.setScalar(shieldScale);
        shieldMat.opacity = 0.62 + 0.22 * pulse;
        shieldMat.emissiveIntensity = 0.45 + 0.45 * pulse;
        if (cycle < 0.55) {
          packet.visible = true;
          const t = cycle / 0.55;
          samplePath(pathFdi, t, temp);
          packet.position.copy(temp);
          packet.scale.setScalar(1);
          shatterInst.visible = false;
        } else if (cycle < 1.65) {
          packet.visible = false;
          const age = cycle - 0.55;
          shatterInst.visible = true;
          const origin = v3(0.15, 1.28, 0.55);
          for (let i = 0; i < 12; i += 1) {
            const damp = (1 - Math.exp(-3.1 * age)) / 3.1;
            dummy.position.set(
              origin.x + shatterDirs[i].x * damp * 2.2,
              origin.y + shatterDirs[i].y * damp * 2.2 - age * age * 0.35,
              origin.z + shatterDirs[i].z * damp * 2.2
            );
            const scale = Math.max(0.05, 1 - age / 1.2);
            dummy.scale.setScalar(scale);
            dummy.rotation.set(age * 4 + i, age * 3, age * 2 + i);
            dummy.updateMatrix();
            shatterInst.setMatrixAt(i, dummy.matrix);
          }
          shatterInst.instanceMatrix.needsUpdate = true;
        } else {
          packet.visible = false;
          shatterInst.visible = false;
        }
        barrier.position.y += (2.25 - barrier.position.y) * f;
        upperMat.emissiveIntensity = 0.45 + 0.3 * pulse;
        gateStatusMat.emissiveIntensity = 0.65 + 0.35 * pulse;
        lowerMat.emissiveIntensity = 0.12;
      }
    }

    applyScenario('routine', true);

    return {
      scene,
      camera,
      defaultPos,
      defaultTarget,
      baseFov: 36,
      minPolar: 0.35,
      maxPolar: Math.PI / 2 - 0.08,
      clickTargets,
      update,
      onPick() {},
      setScenario(scenario) {
        applyScenario(scenario, false);
      },
      getState() {
        return { scenario: state.scenario };
      }
    };
  }

  // ---------- Scene 5 · Ecrio FlexEDGE / iota-e appliance & 3GPP MCPTT loop ----------
  function buildAct5() {
    const scene = new THREE.Scene();
    addStudio(scene);
    const camera = new THREE.PerspectiveCamera(37, 1, 0.1, 100);
    const defaultPos = v3(0.6, 4.8, 10.6);
    const defaultTarget = v3(0, 1.5, 0);
    camera.position.copy(defaultPos);
    camera.lookAt(defaultTarget);

    const clickTargets = [];
    const layers = [];
    const layerDefs = [
      { id: 'hardware', baseY: 0.35, offsetY: 0 },
      { id: 'os', baseY: 0.82, offsetY: 0.42 },
      { id: 'iotae', baseY: 1.24, offsetY: 0.92 },
      { id: 'gridmind', baseY: 1.72, offsetY: 1.48 }
    ];

    // Layer 0 — finned aluminum and graphite chassis
    {
      const group = new THREE.Group();
      const chassis = box(2.5, 0.52, 1.85, matAluminum, 0, 0, 0);
      chassis.userData = { kind: 'layer', id: 'hardware' };
      clickTargets.push(chassis);
      group.add(chassis);
      group.add(box(2.56, 0.12, 1.9, matGraphite, 0, -0.22, 0));
      for (const sx of [-1, 1]) {
        for (let i = 0; i < 5; i += 1) {
          group.add(box(0.07, 0.32, 0.18, matGraphite, sx * 1.31, 0, -0.64 + i * 0.32, false));
        }
      }
      for (const cx of [-1.05, 1.05]) {
        for (const cz of [-0.72, 0.72]) {
          group.add(cylinder(0.07, 0.085, 0.08, 10, matGraphite, cx, -0.29, cz));
        }
      }
      scene.add(group);
      layers.push({ id: 'hardware', group, currentY: 0.35, baseY: 0.35, offsetY: 0 });
    }

    // Layer 1 — frosted optical glass OS / container slab
    {
      const group = new THREE.Group();
      const glass = new THREE.Mesh(new THREE.BoxGeometry(2.35, 0.24, 1.72), matGlass);
      glass.castShadow = true;
      glass.receiveShadow = true;
      addEdges(glass, 0.26);
      glass.userData = { kind: 'layer', id: 'os' };
      clickTargets.push(glass);
      group.add(glass);
      group.add(box(2.26, 0.04, 0.06, matAluminum, 0, 0.14, 0.82, false));
      group.add(box(2.26, 0.04, 0.06, matAluminum, 0, 0.14, -0.82, false));
      group.add(box(0.9, 0.03, 0.5, matAluminum, 0, 0.14, 0, false));
      scene.add(group);
      layers.push({ id: 'os', group, currentY: 0.82, baseY: 0.82, offsetY: 0.42 });
    }

    // Layer 2 — Ecrio FlexEDGE / iota-e comms bus + MIMO antennas
    {
      const group = new THREE.Group();
      const body = box(2.35, 0.34, 1.72, matPorcelain, 0, 0, 0);
      body.userData = { kind: 'layer', id: 'iotae' };
      clickTargets.push(body);
      group.add(body);
      group.add(box(2.26, 0.045, 0.09, matCobalt, 0, 0.19, 0.79, false));
      group.add(box(2.26, 0.045, 0.09, matCobalt, 0, 0.19, -0.79, false));
      group.add(box(0.09, 0.16, 1.22, matCobalt, 1.16, 0, 0, false));
      for (const sx of [-1.02, 1.02]) {
        const mast = cylinder(0.042, 0.052, 1.05, 10, matGraphite, sx, 0.7, -0.7);
        group.add(mast);
        group.add(box(0.15, 0.16, 0.18, matCobalt, sx, 1.27, -0.7, false));
        group.add(box(0.05, 0.5, 0.24, matAluminum, sx, 0.62, -0.7, false));
      }
      for (const px of [-0.55, 0.55]) {
        group.add(box(0.36, 0.1, 0.05, matAluminum, px, -0.02, 0.88));
      }
      scene.add(group);
      layers.push({ id: 'iotae', group, currentY: 1.24, baseY: 1.24, offsetY: 0.92 });
    }

    // Layer 3 — GRIDMIND ONNX workload blade seated in the iota-e plug-in bay
    {
      const group = new THREE.Group();
      const blade = box(1.85, 0.26, 1.32, matPorcelain, 0, 0, 0);
      blade.userData = { kind: 'layer', id: 'gridmind' };
      clickTargets.push(blade);
      group.add(blade);
      group.add(box(1.85, 0.05, 0.08, matCobalt, 0, 0.15, 0.66, false));
      group.add(box(1.85, 0.05, 0.08, matCobalt, 0, 0.15, -0.66, false));
      group.add(box(0.08, 0.05, 1.32, matCobalt, -0.925, 0.15, 0, false));
      group.add(box(0.08, 0.05, 1.32, matCobalt, 0.925, 0.15, 0, false));
      const core = box(0.86, 0.06, 0.44, matCobalt, 0, 0.165, 0, false);
      group.add(core);
      group.add(box(0.3, 0.05, 0.2, matAluminum, 0.62, 0.16, 0.36, false));
      scene.add(group);
      layers.push({ id: 'gridmind', group, currentY: 1.72, baseY: 1.72, offsetY: 1.48 });
    }

    // Left node — substation + DER yard
    const leftBodyMat = matPorcelain.clone();
    const leftAccentMat = matCobalt.clone();
    const leftNode = new THREE.Group();
    leftNode.position.set(-4.2, 0, 0.2);
    leftNode.add(box(1.55, 0.16, 1.5, matPorcelain, 0, 0.08, 0));
    const leftSub = box(0.58, 0.62, 0.58, leftBodyMat, -0.34, 0.47, 0.1);
    leftSub.userData = { kind: 'substation', id: 'substation', name: 'Substation and DER yard' };
    clickTargets.push(leftSub);
    leftNode.add(leftSub);
    for (const sx of [-1, 1]) {
      for (let i = 0; i < 3; i += 1) {
        leftNode.add(box(0.05, 0.44, 0.1, matAluminum, -0.34 + sx * 0.33, 0.47, -0.12 + i * 0.18, false));
      }
    }
    for (const bx of [-0.14, 0.02]) {
      leftNode.add(cylinder(0.032, 0.045, 0.22, 10, matGraphite, -0.34 + bx, 0.89, 0.1));
    }
    const subRing = torus(0.43, 0.026, 8, 30, leftAccentMat);
    subRing.rotation.x = Math.PI / 2;
    subRing.position.set(-0.34, 0.21, 0.1);
    leftNode.add(subRing);
    const solarMat = new THREE.MeshPhysicalMaterial({ color: 0x0052FF, emissive: 0x0052FF, emissiveIntensity: 0.16, roughness: 0.25, metalness: 0.28, clearcoat: 0.5 });
    const solar = box(0.86, 0.055, 0.58, solarMat, 0.36, 0.72, -0.34);
    solar.rotation.x = -0.48;
    solar.rotation.z = 0.12;
    leftNode.add(solar);
    leftNode.add(cylinder(0.04, 0.045, 0.52, 8, matGraphite, 0.36, 0.41, -0.34));
    const bess = box(0.48, 0.56, 0.42, matAluminum, 0.36, 0.44, 0.45);
    leftNode.add(bess);
    for (let i = 0; i < 3; i += 1) {
      leftNode.add(box(0.3, 0.055, 0.03, matCobalt, 0.36, 0.27 + i * 0.15, 0.67, false));
    }
    scene.add(leftNode);

    // Right node — field engineer console / iota-dm and iota-dg smart glasses
    const rightNode = new THREE.Group();
    rightNode.position.set(4.2, 0, 0.2);
    rightNode.add(box(1.55, 0.16, 1.5, matPorcelain, 0, 0.08, 0));
    rightNode.add(box(0.58, 0.55, 0.52, matGraphite, 0.12, 0.44, 0.28));
    const tablet = new THREE.Group();
    tablet.position.set(0.02, 0.98, 0.16);
    tablet.rotation.set(-0.18, -0.34, 0);
    tablet.add(box(0.88, 0.6, 0.07, matGraphite, 0, 0, 0, true, 0.28));
    tablet.add(box(0.76, 0.48, 0.02, matCobalt, 0, 0, 0.045, false));
    rightNode.add(tablet);
    const glasses = new THREE.Group();
    glasses.position.set(-0.12, 1.43, 0.42);
    glasses.add(box(0.2, 0.11, 0.03, matCobalt, -0.17, 0, 0.04, false));
    glasses.add(box(0.2, 0.11, 0.03, matCobalt, 0.17, 0, 0.04, false));
    glasses.add(box(0.14, 0.035, 0.035, matGraphite, 0, 0.04, 0.04, false));
    glasses.add(box(0.04, 0.035, 0.44, matGraphite, -0.29, 0.05, -0.16, false));
    glasses.add(box(0.04, 0.035, 0.44, matGraphite, 0.29, 0.05, -0.16, false));
    rightNode.add(glasses);
    scene.add(rightNode);

    // Top node — translucent frosted glass cloud / WAN ring
    const cloudMat = new THREE.MeshPhysicalMaterial({ color: 0xFFFFFF, roughness: 0.14, metalness: 0.08, transparent: true, opacity: 0.58, clearcoat: 0.85, emissive: 0x0052FF, emissiveIntensity: 0.05 });
    const cloudGroup = new THREE.Group();
    cloudGroup.position.set(0, 4.1, -0.35);
    const cloudRing = torus(0.68, 0.045, 10, 48, matAluminum);
    cloudRing.rotation.x = Math.PI / 2;
    cloudGroup.add(cloudRing);
    const cloudBlobs = [[-0.28, 0.02, 0, 0.34], [0.16, 0.08, 0.02, 0.38], [0.45, -0.04, 0, 0.26], [0, -0.08, 0.04, 0.3]];
    for (const [cx, cy, cz, r] of cloudBlobs) {
      const blob = new THREE.Mesh(new THREE.SphereGeometry(r, 16, 12), cloudMat);
      blob.position.set(cx, cy, cz);
      blob.castShadow = false;
      blob.receiveShadow = false;
      blob.userData = { kind: 'cloud', id: 'wan', name: 'Cloud / WAN supervisory ring' };
      clickTargets.push(blob);
      cloudGroup.add(blob);
      const edge = new THREE.LineSegments(
        new THREE.EdgesGeometry(blob.geometry, 18),
        new THREE.LineBasicMaterial({ color: 0x141414, transparent: true, opacity: 0.18 })
      );
      blob.add(edge);
    }
    scene.add(cloudGroup);

    // Vertical dashed supervisory beam
    const beamMat = new THREE.MeshStandardMaterial({ color: 0x0052FF, emissive: 0x0052FF, emissiveIntensity: 0.5, roughness: 0.25, metalness: 0.2 });
    const beamDashes = [];
    for (let i = 0; i < 6; i += 1) {
      const dash = box(0.06, 0.16, 0.06, beamMat, 0, 2.25 + i * 0.27, -0.08 - i * 0.045, false);
      dash.castShadow = false;
      scene.add(dash);
      beamDashes.push(dash);
    }
    const uplinkPulse = new THREE.Mesh(new THREE.SphereGeometry(0.085, 10, 8), new THREE.MeshStandardMaterial({ color: 0x0052FF, emissive: 0x0052FF, emissiveIntensity: 0.65, roughness: 0.22, metalness: 0.2 }));
    uplinkPulse.castShadow = false;
    scene.add(uplinkPulse);

    // Wired local OT conduit — graphite sheath + cobalt core
    const cable = cylinder(0.065, 0.065, 2.1, 16, matGraphite, -2.35, 0.36, 0.02);
    cable.rotation.z = Math.PI / 2;
    scene.add(cable);
    const cableCore = cylinder(0.026, 0.026, 2.1, 12, matCobalt, -2.35, 0.43, 0.02);
    cableCore.rotation.z = Math.PI / 2;
    scene.add(cableCore);
    const otPulses = [];
    for (let i = 0; i < 4; i += 1) {
      const p = new THREE.Mesh(new THREE.SphereGeometry(0.07, 10, 8), new THREE.MeshStandardMaterial({ color: 0x0052FF, emissive: 0x0052FF, emissiveIntensity: 0.6, roughness: 0.22, metalness: 0.2 }));
      p.castShadow = false;
      scene.add(p);
      otPulses.push({ mesh: p, phase: i / 4 });
    }

    // Arched 3GPP Private 5G / MCPTT wireless signal rings
    const arcPointsA = [[1.22, 1.46, 0.1], [1.9, 2.02, 0.16], [2.85, 2.22, 0.26], [3.62, 1.72, 0.34], [3.86, 1.22, 0.38]];
    const arcPointsB = [[1.3, 1.42, 0.1], [2.0, 2.15, 0.16], [2.92, 2.34, 0.26], [3.68, 1.8, 0.34], [3.9, 1.26, 0.38]];
    const arcPointsC = [[1.15, 1.5, 0.08], [1.82, 1.9, 0.14], [2.82, 2.08, 0.24], [3.52, 1.62, 0.32], [3.76, 1.18, 0.36]];
    const arcCurve = curve(arcPointsB);
    const arcMat = new THREE.MeshPhysicalMaterial({ color: 0x0052FF, emissive: 0x0052FF, emissiveIntensity: 0.42, transparent: true, opacity: 0.42, roughness: 0.24, metalness: 0.15 });
    scene.add(edgeTube(curve(arcPointsA), 0.024, arcMat, 48));
    scene.add(edgeTube(arcCurve, 0.026, arcMat, 56));
    scene.add(edgeTube(curve(arcPointsC), 0.022, arcMat, 48));
    const forwardPulse = new THREE.Mesh(new THREE.SphereGeometry(0.1, 12, 10), new THREE.MeshStandardMaterial({ color: 0x0052FF, emissive: 0x0052FF, emissiveIntensity: 0.7, roughness: 0.2, metalness: 0.2 }));
    const reversePulse = forwardPulse.clone();
    forwardPulse.material = forwardPulse.material.clone();
    reversePulse.material = reversePulse.material.clone();
    forwardPulse.visible = false;
    reversePulse.visible = false;
    forwardPulse.castShadow = false;
    reversePulse.castShadow = false;
    scene.add(forwardPulse, reversePulse);

    // Compact shadow plinth under the appliance
    scene.add(box(3.05, 0.06, 2.25, matPorcelain, 0, 0.03, 0, true, 0.18));

    const state = { mode: 'normal', exploded: false, time: 0 };
    const temp = new THREE.Vector3();
    const order = ['normal', 'wan-cut', 'mcptt'];

    function applyMode(mode) {
      const next = ['normal', 'wan-cut', 'mcptt'].includes(mode) ? mode : 'normal';
      if (next !== state.mode) state.time = 0;
      state.mode = next;
      if (next === 'normal') {
        beamMat.color.setHex(0x0052FF);
        beamMat.emissive.setHex(0x0052FF);
        cloudMat.opacity = 0.58;
        cloudMat.emissiveIntensity = 0.05;
        leftBodyMat.emissive.setHex(0x000000);
        leftBodyMat.emissiveIntensity = 0;
        leftBodyMat.color.setHex(0xF7F7F4);
        leftAccentMat.color.setHex(0x0052FF);
        leftAccentMat.emissive.setHex(0x0052FF);
        arcMat.opacity = 0.38;
        forwardPulse.visible = false;
        reversePulse.visible = false;
      } else if (next === 'wan-cut') {
        beamMat.color.setHex(0xD92D20);
        beamMat.emissive.setHex(0xD92D20);
        cloudMat.opacity = 0.26;
        cloudMat.emissiveIntensity = 0;
        leftBodyMat.emissive.setHex(0x000000);
        leftBodyMat.emissiveIntensity = 0;
        leftBodyMat.color.setHex(0xF7F7F4);
        leftAccentMat.color.setHex(0x0052FF);
        leftAccentMat.emissive.setHex(0x0052FF);
        arcMat.opacity = 0.26;
        forwardPulse.visible = false;
        reversePulse.visible = false;
      } else {
        beamMat.color.setHex(0x0052FF);
        beamMat.emissive.setHex(0x0052FF);
        cloudMat.opacity = 0.58;
        cloudMat.emissiveIntensity = 0.05;
        arcMat.opacity = 0.72;
      }
    }

    function setExploded(exploded) {
      state.exploded = Boolean(exploded);
    }

    function update(dt, elapsed) {
      if (!reducedMotion) state.time += dt;
      const f = reducedMotion ? 1 : Math.min(1, dt * 7);
      for (const layer of layers) {
        const targetY = layer.baseY + (state.exploded ? layer.offsetY : 0);
        layer.currentY += (targetY - layer.currentY) * f;
        layer.group.position.y = layer.currentY;
      }
      const pulse = reducedMotion ? 0.55 : 0.5 + 0.5 * Math.sin(elapsed * 3.3);
      const mode = state.mode;
      matCobalt.emissiveIntensity = 0.26 + 0.16 * pulse;
      beamMat.emissiveIntensity = 0.42 + 0.25 * pulse;

      if (mode === 'normal') {
        for (let i = 0; i < beamDashes.length; i += 1) beamDashes[i].visible = true;
        uplinkPulse.visible = true;
        const u = reducedMotion ? 0.55 : (elapsed * 0.26) % 1;
        uplinkPulse.position.set(0, 2.25 + u * 1.55, -0.08 - u * 0.25);
        for (const p of otPulses) {
          p.mesh.visible = true;
          const t = reducedMotion ? p.phase : (p.phase + elapsed * 0.24) % 1;
          p.mesh.position.set(-3.34 + t * 2.0, 0.45, 0.02);
        }
        forwardPulse.visible = false;
        reversePulse.visible = false;
        leftBodyMat.color.setHex(0xF7F7F4);
        leftBodyMat.emissive.setHex(0x000000);
        leftBodyMat.emissiveIntensity = 0;
        leftAccentMat.color.setHex(0x0052FF);
        leftAccentMat.emissive.setHex(0x0052FF);
        leftAccentMat.emissiveIntensity = 0.28 + 0.2 * pulse;
        arcMat.opacity = 0.3 + 0.12 * pulse;
      } else if (mode === 'wan-cut') {
        for (let i = 0; i < beamDashes.length; i += 1) {
          beamDashes[i].visible = i !== 2 && i !== 3;
          beamDashes[i].material = beamMat;
        }
        uplinkPulse.visible = false;
        for (const p of otPulses) {
          p.mesh.visible = true;
          const t = reducedMotion ? p.phase : (p.phase + elapsed * 0.24) % 1;
          p.mesh.position.set(-3.34 + t * 2.0, 0.45, 0.02);
        }
        forwardPulse.visible = false;
        reversePulse.visible = false;
        leftBodyMat.color.setHex(0xF7F7F4);
        leftBodyMat.emissive.setHex(0x000000);
        leftBodyMat.emissiveIntensity = 0;
        leftAccentMat.color.setHex(0x0052FF);
        leftAccentMat.emissive.setHex(0x0052FF);
        leftAccentMat.emissiveIntensity = 0.32 + 0.2 * pulse;
        arcMat.opacity = 0.22;
        beamMat.emissiveIntensity = 0.55 + 0.4 * pulse;
      } else {
        for (let i = 0; i < beamDashes.length; i += 1) {
          beamDashes[i].visible = true;
          beamDashes[i].material = beamMat;
        }
        uplinkPulse.visible = true;
        const u = reducedMotion ? 0.55 : (elapsed * 0.26) % 1;
        uplinkPulse.position.set(0, 2.25 + u * 1.55, -0.08 - u * 0.25);
        for (const p of otPulses) p.mesh.visible = false;
        const t = reducedMotion ? 0.82 : state.time % 4.2;
        const faultActive = t < 2.55;
        leftBodyMat.color.setHex(faultActive ? 0xF1DDD9 : 0xF7F7F4);
        leftBodyMat.emissive.setHex(faultActive ? 0xD92D20 : 0x000000);
        leftBodyMat.emissiveIntensity = faultActive ? 0.32 + 0.28 * pulse : 0;
        leftAccentMat.color.setHex(faultActive ? 0xD92D20 : 0x0052FF);
        leftAccentMat.emissive.setHex(faultActive ? 0xD92D20 : 0x0052FF);
        leftAccentMat.emissiveIntensity = faultActive ? 0.6 + 0.5 * pulse : 0.4 + 0.3 * pulse;
        arcMat.opacity = 0.66 + 0.22 * pulse;
        arcMat.emissiveIntensity = 0.55 + 0.35 * pulse;
        forwardPulse.visible = t >= 0.25 && t < 1.25;
        if (forwardPulse.visible) {
          const tt = clamp((t - 0.25) / 1.0, 0, 1);
          arcCurve.getPoint(tt, temp);
          forwardPulse.position.copy(temp);
          forwardPulse.scale.setScalar(1 + 0.15 * Math.sin(tt * Math.PI));
        }
        reversePulse.visible = t >= 1.35 && t < 2.45;
        if (reversePulse.visible) {
          const tt = clamp(1 - (t - 1.35) / 1.1, 0, 1);
          arcCurve.getPoint(tt, temp);
          reversePulse.position.copy(temp);
          reversePulse.scale.setScalar(1 + 0.15 * Math.sin((1 - tt) * Math.PI));
        }
      }
    }

    applyMode('normal');

    return {
      scene,
      camera,
      defaultPos,
      defaultTarget,
      baseFov: 37,
      minPolar: 0.35,
      maxPolar: Math.PI / 2 - 0.08,
      clickTargets,
      update,
      onPick(userData) {
        if (userData && userData.kind === 'layer') options.onAct5Pick?.(userData.id);
      },
      setMode(payload) {
        if (typeof payload === 'string') {
          applyMode(payload);
          return;
        }
        if (payload && typeof payload === 'object') {
          if (payload.mode) applyMode(payload.mode);
          if (typeof payload.exploded === 'boolean') setExploded(payload.exploded);
        }
      },
      getState() {
        return { mode: state.mode, exploded: state.exploded };
      }
    };
  }

  // ---------- Build scenes & slots ----------
  const builders = { act1: buildAct1, act2: buildAct2, act3: buildAct3, act4: buildAct4, act5: buildAct5 };
  const slots = [];
  const slotsById = {};
  const state = {
    act1Mode: 'rdgm',
    act2Level: 'india',
    act3Module: 'M2',
    act4Scenario: 'routine',
    act5Mode: 'normal',
    act5Exploded: false
  };

  for (let idx = 0; idx < STAGE_IDS.length; idx += 1) {
    const id = STAGE_IDS[idx];
    const container = containers[id];
    const built = builders[id]();
    const controls = new OrbitControls(built.camera, container);
    controls.enableZoom = false;
    controls.enablePan = false;
    controls.enableDamping = true;
    controls.dampingFactor = 0.06;
    controls.minPolarAngle = 0.35;
    controls.maxPolarAngle = Math.PI / 2 - 0.08;
    controls.rotateSpeed = 0.55;
    controls.target.copy(built.defaultTarget);
    controls.update();
    container.style.touchAction = 'pan-y';

    const slot = {
      id,
      container,
      built,
      scene: built.scene,
      camera: built.camera,
      controls,
      defaultPos: built.defaultPos.clone(),
      defaultTarget: built.defaultTarget.clone(),
      baseFov: built.baseFov || 36,
      clickTargets: built.clickTargets || [],
      update: built.update,
      onPick: built.onPick,
      raycaster: new THREE.Raycaster(),
      pointer: new THREE.Vector2(),
      lastW: 0,
      lastH: 0,
      dragging: false,
      appliedTheta: 0,
      appliedPhi: 0,
      seed: idx * 1.37
    };

    controls.addEventListener('start', () => {
      slot.dragging = true;
      slot.container.style.cursor = 'grabbing';
    });
    controls.addEventListener('end', () => {
      slot.dragging = false;
      slot.container.style.cursor = 'grab';
    });

    let downInfo = null;
    function raycastAt(event) {
      const rect = container.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) return null;
      slot.pointer.x = ((event.clientX - rect.left) / rect.width) * 2 - 1;
      slot.pointer.y = -((event.clientY - rect.top) / rect.height) * 2 + 1;
      slot.raycaster.setFromCamera(slot.pointer, slot.camera);
      const hits = slot.raycaster.intersectObjects(slot.clickTargets, false);
      return hits.length ? hits[0] : null;
    }

    container.addEventListener('pointermove', (event) => {
      if (event.pointerType === 'touch' || event.buttons !== 0) return;
      const hit = raycastAt(event);
      container.style.cursor = hit ? 'pointer' : 'grab';
    });
    container.addEventListener('pointerleave', () => {
      if (!slot.dragging) container.style.cursor = 'grab';
    });
    container.addEventListener('pointerdown', (event) => {
      if (event.button !== 0 && event.pointerType === 'mouse') return;
      downInfo = { x: event.clientX, y: event.clientY };
    });
    container.addEventListener('pointerup', (event) => {
      if (!downInfo) return;
      const moved = Math.hypot(event.clientX - downInfo.x, event.clientY - downInfo.y);
      downInfo = null;
      if (moved > 6) return;
      const hit = raycastAt(event);
      if (hit && hit.object.userData) slot.onPick?.(hit.object.userData);
    });

    slots.push(slot);
    slotsById[id] = slot;
  }

  // ---------- Scissor render loop ----------
  let rafId = 0;
  let lastFrame = performance.now();
  let elapsed = 0;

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
      if (rect.bottom < 0 || rect.top > window.innerHeight || rect.width < 10 || rect.height < 10) continue;
      const width = Math.floor(rect.width);
      const height = Math.floor(rect.height);
      const left = Math.floor(rect.left);
      const bottom = Math.floor(window.innerHeight - rect.bottom);
      renderer.setViewport(left, bottom, width, height);
      renderer.setScissor(left, bottom, width, height);

      if (slot.lastW !== width || slot.lastH !== height) {
        const aspect = width / height;
        slot.camera.aspect = aspect;
        slot.camera.fov = aspect < 1.35 ? Math.min(58, slot.baseFov + (1.35 - aspect) * 26) : slot.baseFov;
        slot.camera.updateProjectionMatrix();
        slot.lastW = width;
        slot.lastH = height;
      }

      slot.controls.update();

      if (!reducedMotion && !slot.dragging) {
        const center = rect.top + rect.height / 2;
        const progress = clamp((window.innerHeight / 2 - center) / (window.innerHeight * 0.65), -1, 1);
        const desiredTheta = progress * 0.14 + Math.sin(elapsed * 0.22 + slot.seed) * 0.025;
        const desiredPhi = progress * 0.025 + Math.sin(elapsed * 0.17 + slot.seed) * 0.008;
        const dTheta = desiredTheta - slot.appliedTheta;
        const dPhi = desiredPhi - slot.appliedPhi;
        if (Math.abs(dTheta) > 0.0001 || Math.abs(dPhi) > 0.0001) {
          const offset = slot.camera.position.clone().sub(slot.controls.target);
          const spherical = new THREE.Spherical().setFromVector3(offset);
          spherical.theta += dTheta;
          spherical.phi = clamp(spherical.phi + dPhi, 0.35, Math.PI / 2 - 0.08);
          offset.setFromSpherical(spherical);
          slot.camera.position.copy(slot.controls.target).add(offset);
          slot.camera.lookAt(slot.controls.target);
          slot.appliedTheta = desiredTheta;
          slot.appliedPhi = desiredPhi;
        }
      }

      slot.update(dt, elapsed, reducedMotion);
      renderer.render(slot.scene, slot.camera);
    }

    rafId = window.requestAnimationFrame(frame);
  }

  rafId = window.requestAnimationFrame(frame);
  window.addEventListener('resize', resizeRendererIfNeeded, { passive: true });

  const controller = {
    rendererMode: 'webgl2',
    getSceneCount() {
      return STAGE_IDS.length;
    },
    setSceneState(stageId, payload) {
      if (stageId === 'act1') {
        const next = payload === 'gridmind' ? 'gridmind' : 'rdgm';
        state.act1Mode = next;
        slotsById.act1.built.setMode(next);
      } else if (stageId === 'act2') {
        const valid = FOUR_LEVEL_ANALYSIS.some((row) => row.id === payload) ? payload : 'india';
        state.act2Level = valid;
        slotsById.act2.built.setLevel(valid);
      } else if (stageId === 'act3') {
        const valid = GRIDMIND_MODULES.some((m) => m.id === payload) ? payload : 'M2';
        state.act3Module = valid;
        slotsById.act3.built.setModule(valid);
      } else if (stageId === 'act4') {
        const valid = ['routine', 'major', 'fdi'].includes(payload) ? payload : 'routine';
        state.act4Scenario = valid;
        slotsById.act4.built.setScenario(valid);
      } else if (stageId === 'act5') {
        const payloadObj = payload || {};
        const valid = ['normal', 'wan-cut', 'mcptt'].includes(payloadObj.mode) ? payloadObj.mode : state.act5Mode;
        state.act5Mode = valid;
        if (typeof payloadObj.exploded === 'boolean') state.act5Exploded = payloadObj.exploded;
        slotsById.act5.built.setMode({ mode: valid, exploded: state.act5Exploded });
      }
      return true;
    },
    getState() {
      return {
        act1Mode: state.act1Mode,
        act2Level: state.act2Level,
        act3Module: state.act3Module,
        act4Scenario: state.act4Scenario,
        act5Mode: state.act5Mode,
        act5Exploded: state.act5Exploded
      };
    },
    getStatus() {
      const scenes = {};
      for (const id of STAGE_IDS) {
        const slot = slotsById[id];
        const rect = slot.container.getBoundingClientRect();
        scenes[id] = {
          initialized: true,
          width: Math.round(rect.width),
          height: Math.round(rect.height),
          state: slot.built.getState ? slot.built.getState() : {}
        };
      }
      return {
        renderer: 'webgl2',
        initialized: true,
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
      pmrem.dispose();
    }
  };

  return controller;
}

// ================= Light-gallery Canvas2D fallback =================
function createFallbackController(options = {}) {
  const containers = getContainers();
  const webglCanvas = document.getElementById('gm-webgl-canvas');
  if (webglCanvas) {
    webglCanvas.style.display = 'none';
    webglCanvas.setAttribute('aria-hidden', 'true');
  }
  document.documentElement.dataset.renderer = 'canvas2d';

  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const state = {
    act1Mode: 'rdgm',
    act2Level: 'india',
    act3Module: 'M2',
    act4Scenario: 'routine',
    act5Mode: 'normal',
    act5Exploded: false
  };
  const canvases = {};
  for (const id of STAGE_IDS) {
    const container = containers[id];
    if (!container) continue;
    const c = document.createElement('canvas');
    c.className = 'fallback-2d-canvas';
    c.setAttribute('aria-hidden', 'true');
    container.insertBefore(c, container.firstChild);
    canvases[id] = c;
  }
  const mono = "'JetBrains Mono', monospace";
  const sans = "'Poppins', sans-serif";

  function fit(id) {
    const c = canvases[id];
    const el = containers[id];
    if (!c || !el) return null;
    const w = Math.max(1, el.clientWidth);
    const h = Math.max(1, el.clientHeight);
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

  function softShadow(ctx, cx, cy, rx, ry, alpha = 0.15) {
    ctx.save();
    ctx.translate(cx, cy);
    ctx.scale(1, ry / rx);
    const g = ctx.createRadialGradient(0, 0, rx * 0.08, 0, 0, rx);
    g.addColorStop(0, `rgba(20, 20, 20, ${alpha})`);
    g.addColorStop(0.6, `rgba(20, 20, 20, ${alpha * 0.45})`);
    g.addColorStop(1, 'rgba(20, 20, 20, 0)');
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.arc(0, 0, rx, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  function linearFill(ctx, x0, y0, x1, y1, c0, c1) {
    const g = ctx.createLinearGradient(x0, y0, x1, y1);
    g.addColorStop(0, c0);
    g.addColorStop(1, c1);
    return g;
  }

  function isoBox(ctx, x, y, w, h, d, front, side, top, stroke = 'rgba(20,20,20,0.28)', lineWidth = 1) {
    const ox = d * 0.52;
    const oy = -d * 0.34;
    // side face
    ctx.beginPath();
    ctx.moveTo(x + w, y - h);
    ctx.lineTo(x + w + ox, y - h + oy);
    ctx.lineTo(x + w + ox, y + oy);
    ctx.lineTo(x + w, y);
    ctx.closePath();
    ctx.fillStyle = side;
    ctx.fill();
    ctx.strokeStyle = stroke;
    ctx.lineWidth = lineWidth;
    ctx.stroke();
    // front face
    ctx.beginPath();
    ctx.rect(x, y - h, w, h);
    ctx.fillStyle = front;
    ctx.fill();
    ctx.stroke();
    // top face
    ctx.beginPath();
    ctx.moveTo(x, y - h);
    ctx.lineTo(x + w, y - h);
    ctx.lineTo(x + w + ox, y - h + oy);
    ctx.lineTo(x + ox, y - h + oy);
    ctx.closePath();
    ctx.fillStyle = top;
    ctx.fill();
    ctx.stroke();
  }

  function drawGrid(ctx, w, h) {
    ctx.save();
    ctx.strokeStyle = 'rgba(20, 20, 20, 0.055)';
    ctx.lineWidth = 1;
    const step = Math.max(42, Math.round(Math.min(w, h) / 8));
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

  function label(ctx, text, x, y, color = '#141414', size = 12, weight = 500, align = 'left') {
    ctx.save();
    ctx.fillStyle = color;
    ctx.font = `${weight} ${size}px ${mono}`;
    ctx.textAlign = align;
    ctx.fillText(text, x, y);
    ctx.restore();
  }

  function drawAct1(ctx, w, h, t) {
    drawGrid(ctx, w, h);
    const healing = state.act1Mode === 'gridmind';
    const accent = healing ? '#0052FF' : '#D92D20';
    const accentDeep = healing ? '#0039B3' : '#B42318';
    const baseY = h * 0.7;
    const scale = Math.min(w / 720, h / 500);
    softShadow(ctx, w * 0.48, baseY + 34 * scale, w * 0.36, 30 * scale, 0.13);

    // substation
    const sx = w * 0.07;
    const sy = baseY - 2 * scale;
    isoBox(ctx, sx, sy, 112 * scale, 62 * scale, 46 * scale,
      linearFill(ctx, sx, sy - 62 * scale, sx + 112 * scale, sy, '#F7F7F4', '#E6E6E1'),
      linearFill(ctx, sx + 112 * scale, sy - 62 * scale, sx + 170 * scale, sy - 12 * scale, '#D6D6D2', '#BDBDB8'),
      linearFill(ctx, sx, sy - 78 * scale, sx + 112 * scale, sy - 62 * scale, '#FFFFFF', '#EFEFEB'));
    isoBox(ctx, sx + 24 * scale, sy - 60 * scale, 32 * scale, 40 * scale, 16 * scale, '#D6D6D2', '#B9B9B4', '#EDEDEA');
    isoBox(ctx, sx + 68 * scale, sy - 58 * scale, 30 * scale, 38 * scale, 16 * scale, '#D6D6D2', '#B9B9B4', '#EDEDEA');
    label(ctx, '110/33 kV', sx + 4, sy - 84 * scale, '#5C5C58');
    label(ctx, healing ? 'GRIDMIND · COBALT REROUTE' : 'RDGM · REACTIVE FAILURE', w - 18, 30, accentDeep, 12, 600, 'right');

    const x0 = sx + 150 * scale;
    const x1 = w * 0.93;
    const northY = baseY - 42 * scale;
    const southY = baseY + 28 * scale;
    const dtr2x = x0 + (x1 - x0) * 0.38;

    ctx.save();
    ctx.lineCap = 'round';
    ctx.lineWidth = 4 * scale;
    ctx.strokeStyle = '#C9C9C4';
    ctx.beginPath();
    ctx.moveTo(x0, northY);
    ctx.lineTo(dtr2x, northY);
    ctx.stroke();
    ctx.strokeStyle = healing ? '#0052FF' : '#4A4A48';
    ctx.beginPath();
    ctx.moveTo(dtr2x, northY);
    ctx.lineTo(x1, northY);
    ctx.stroke();
    ctx.strokeStyle = healing ? '#0052FF' : '#C9C9C4';
    ctx.beginPath();
    ctx.moveTo(x0, southY);
    ctx.quadraticCurveTo((x0 + x1) / 2, southY + 44 * scale, x1, northY);
    ctx.stroke();
    ctx.restore();

    // sonic rings around DTR-2
    const ringPulse = reducedMotion ? 1 : 1 + 0.18 * Math.sin(t * 3.2);
    ctx.save();
    ctx.strokeStyle = accent;
    ctx.globalAlpha = 0.66;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.ellipse(dtr2x, northY + 12 * scale, 34 * scale * ringPulse, 13 * scale * ringPulse, 0, 0, Math.PI * 2);
    ctx.stroke();
    ctx.globalAlpha = 0.38;
    ctx.beginPath();
    ctx.ellipse(dtr2x, northY + 12 * scale, 48 * scale * ringPulse, 18 * scale * ringPulse, 0, 0, Math.PI * 2);
    ctx.stroke();
    ctx.restore();

    const dtrXs = [0.16, 0.38, 0.62, 0.8, 0.28, 0.7];
    const dtrYs = [-42, -42, -42, -42, 38, 38];
    const dtrLabels = ['DTR-1', 'DTR-2', 'DTR-3', 'DTR-4', 'DTR-5', 'DTR-6'];
    for (let i = 0; i < 6; i += 1) {
      const dx = x0 + (x1 - x0) * dtrXs[i];
      const dy = baseY + dtrYs[i] * scale;
      const stress = i === 1;
      const dark = !healing && (stress || i === 2 || i === 3);
      const bodyFill = stress ? (healing ? '#E9EFFF' : '#F5DDDA') : dark ? '#4A4A48' : '#F7F7F4';
      isoBox(ctx, dx - 15 * scale, dy + 8 * scale, 30 * scale, 25 * scale, 14 * scale,
        bodyFill,
        stress ? accentDeep : dark ? '#3A3A38' : '#D6D6D2',
        stress ? accent : dark ? '#555552' : '#FFFFFF');
      label(ctx, dtrLabels[i], dx - 3 * scale, dy - 22 * scale, stress ? accentDeep : '#5C5C58');
    }

    // switches
    const sws = [[0.07, -42, 'N1'], [0.5, -42, 'N2'], [0.94, -24, 'TIE']];
    for (const [u, vy, txt] of sws) {
      const px = x0 + (x1 - x0) * u;
      const py = baseY + vy * scale;
      ctx.save();
      ctx.fillStyle = healing ? '#0052FF' : '#252525';
      ctx.strokeStyle = 'rgba(20,20,20,0.3)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.rect(px - 7 * scale, py - 6 * scale, 14 * scale, 12 * scale);
      ctx.fill();
      ctx.stroke();
      ctx.restore();
      label(ctx, txt, px - 5 * scale, py - 12 * scale, '#5C5C58');
    }

    // 12 urban blocks
    for (let i = 0; i < 6; i += 1) {
      const bx = w * 0.54 + i * (w * 0.06);
      const bh = (30 + (i % 3) * 14) * scale;
      const dark = !healing;
      isoBox(ctx, bx, northY + 48 * scale, 20 * scale, bh, 12 * scale,
        dark ? '#3A3A38' : linearFill(ctx, bx, northY, bx + 20 * scale, northY + 48 * scale, '#FFFFFF', '#EBEBE6'),
        dark ? '#2C2C2A' : '#D6D6D2',
        dark ? '#4A4A48' : '#FFFFFF');
      isoBox(ctx, bx + 2 * scale, southY + 54 * scale, 20 * scale, bh * 0.9, 12 * scale,
        linearFill(ctx, bx, southY, bx + 20 * scale, southY + 48 * scale, '#FFFFFF', '#EBEBE6'),
        '#D6D6D2', '#FFFFFF');
    }

    // packets
    ctx.save();
    ctx.fillStyle = accent;
    ctx.shadowColor = accent;
    ctx.shadowBlur = 8;
    for (let i = 0; i < 14; i += 1) {
      const phase = i / 14;
      if (healing) {
        const p = (phase + t * 0.16) % 1;
        const px = x0 + (x1 - x0) * (0.08 + 0.82 * p);
        const py = p < 0.55 ? southY + Math.sin(p * Math.PI) * 34 * scale : northY + (0.55 - p) * 60 * scale;
        ctx.beginPath();
        ctx.arc(px, py, 3.2 * scale, 0, Math.PI * 2);
        ctx.fill();
      } else {
        const p = (phase + t * 0.11) % 1;
        const px = x0 + (dtr2x - x0) * Math.min(0.92, p);
        ctx.beginPath();
        ctx.arc(px, northY + Math.sin(i) * 2, 3.0 * scale, 0, Math.PI * 2);
        ctx.fill();
      }
    }
    ctx.restore();
    label(ctx, healing ? 'All 12 blocks porcelain-lit · cobalt FLISR reroute via SW-TIE' : '6 northern blocks blacked out · packets stall at DTR-2', 18, h - 18, '#5C5C58');
  }

  function drawAct2(ctx, w, h, t) {
    drawGrid(ctx, w, h);
    const level = FOUR_LEVEL_ANALYSIS.find((row) => row.id === state.act2Level) || FOUR_LEVEL_ANALYSIS[1];
    const cx = w * 0.5;
    const baseY = h * 0.78;
    const scale = Math.min(w / 620, h / 500);

    softShadow(ctx, cx, baseY + 14 * scale, w * 0.4, 42 * scale, 0.17);
    ctx.save();
    const plinthGrad = ctx.createLinearGradient(0, baseY - 50 * scale, 0, baseY + 40 * scale);
    plinthGrad.addColorStop(0, '#F2F2EE');
    plinthGrad.addColorStop(0.45, '#D6D6D2');
    plinthGrad.addColorStop(1, '#B9B9B4');
    ctx.fillStyle = plinthGrad;
    ctx.strokeStyle = 'rgba(20,20,20,0.24)';
    ctx.lineWidth = 1.2;
    ctx.beginPath();
    ctx.ellipse(cx, baseY, w * 0.42, 58 * scale, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
    ctx.restore();

    const ringSpecs = [
      { id: 'global', rx: 0.36 },
      { id: 'india', rx: 0.27 },
      { id: 'tamilnadu', rx: 0.18 },
      { id: 'chennai', rx: 0.09 }
    ];
    for (const spec of ringSpecs) {
      const active = spec.id === level.id;
      ctx.save();
      ctx.strokeStyle = active ? '#0052FF' : 'rgba(20,20,20,0.28)';
      ctx.lineWidth = active ? 2.2 : 1;
      if (active) {
        ctx.shadowColor = 'rgba(0,82,255,0.45)';
        ctx.shadowBlur = 8;
      }
      ctx.beginPath();
      ctx.ellipse(cx, baseY, w * spec.rx, w * spec.rx * 0.19, 0, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }

    const heights = level.scaleHeights;
    const maxPx = h * 0.56;
    const bars = [
      { key: 'loss', x: cx - w * 0.2, h: heights.loss, fill0: '#E4554B', fill1: '#B42318', side: '#8E1B12', top: '#F28A83', label: 'LOSS' },
      { key: 'invest', x: cx, h: heights.invest, fill0: '#E7E7E3', fill1: '#BDBDB8', side: '#9A9A95', top: '#FFFFFF', label: 'INVEST' },
      { key: 'savings', x: cx + w * 0.2, h: heights.savings, fill0: '#2E72FF', fill1: '#0039B3', side: '#002A86', top: '#76A4FF', label: 'SAVINGS*' }
    ];
    const barW = 68 * scale;
    for (const bar of bars) {
      const bh = (bar.h / 5.4) * maxPx;
      const x = bar.x - barW / 2;
      const y = baseY + 16 * scale;
      isoBox(ctx, x, y, barW, bh, 38 * scale,
        linearFill(ctx, x, y - bh, x + barW, y, bar.fill0, bar.fill1),
        bar.side,
        bar.top);
      label(ctx, bar.label, bar.x, baseY + 76 * scale, '#141414', 12, 600, 'center');
    }
    label(ctx, `${level.shortLabel} · ${level.reductionMid.toFixed(1)}% modeled reduction`, 18, 32, '#0039B3', 12, 600);
    label(ctx, `${level.annualLossesDisplay} loss · ${level.currentInvestmentDisplay} invest · ${level.estimatedSavingsDisplay} savings`, 18, h - 18, '#5C5C58');
  }

  function drawAct3(ctx, w, h, t) {
    drawGrid(ctx, w, h);
    const cx = w * 0.52;
    const scale = Math.min(w / 620, h / 500);
    softShadow(ctx, cx, h * 0.84, w * 0.3, 26 * scale, 0.13);
    const rodsX = [cx - 150 * scale, cx + 150 * scale];
    ctx.save();
    ctx.strokeStyle = 'rgba(20,20,20,0.34)';
    ctx.lineWidth = 2;
    for (const rx of rodsX) {
      ctx.beginPath();
      ctx.moveTo(rx, h * 0.12);
      ctx.lineTo(rx, h * 0.84);
      ctx.stroke();
    }
    ctx.restore();

    const ids = ['M1', 'M2', 'M3', 'M4', 'M5'];
    const plateW = 220 * scale;
    const plateD = 62 * scale;
    const baseYs = [0.72, 0.62, 0.52, 0.42, 0.32].map((v) => h * v);
    for (let i = 0; i < 5; i += 1) {
      const id = ids[i];
      const active = state.act3Module === id;
      const offX = active ? 24 * scale : 0;
      const x = cx - plateW / 2 + offX;
      const y = baseYs[4 - i] + 30 * scale;
      const front = active
        ? linearFill(ctx, x, y - 30 * scale, x + plateW, y, 'rgba(0,82,255,0.58)', 'rgba(0,57,179,0.72)')
        : linearFill(ctx, x, y - 30 * scale, x + plateW, y, 'rgba(255,255,255,0.88)', 'rgba(226,226,221,0.9)');
      isoBox(ctx, x, y, plateW, 22 * scale, plateD, front,
        active ? '#0039B3' : '#C9C9C4',
        active ? 'rgba(117,162,255,0.92)' : '#F7F7F4',
        active ? 'rgba(0,82,255,0.75)' : 'rgba(20,20,20,0.3)', active ? 2 : 1);
      // circuit trace motif
      ctx.save();
      ctx.strokeStyle = active ? '#FFFFFF' : '#6F6F6A';
      ctx.fillStyle = active ? '#FFFFFF' : '#6F6F6A';
      ctx.lineWidth = active ? 2 : 1.4;
      if (i === 0) {
        ctx.beginPath(); ctx.ellipse(x + plateW * 0.5, y - 14 * scale, 26 * scale, 12 * scale, 0, 0, Math.PI * 2); ctx.stroke();
      } else if (i === 1) {
        ctx.beginPath(); ctx.rect(x + plateW * 0.35, y - 22 * scale, 56 * scale, 18 * scale); ctx.stroke();
      } else if (i === 2) {
        ctx.fillRect(x + plateW * 0.3, y - 20 * scale, 10 * scale, 12 * scale);
        ctx.fillRect(x + plateW * 0.42, y - 25 * scale, 10 * scale, 17 * scale);
        ctx.fillRect(x + plateW * 0.54, y - 30 * scale, 10 * scale, 22 * scale);
      } else if (i === 3) {
        ctx.beginPath();
        ctx.moveTo(x + plateW * 0.28, y - 14 * scale);
        ctx.lineTo(x + plateW * 0.38, y - 22 * scale);
        ctx.lineTo(x + plateW * 0.48, y - 10 * scale);
        ctx.lineTo(x + plateW * 0.58, y - 20 * scale);
        ctx.lineTo(x + plateW * 0.7, y - 14 * scale);
        ctx.stroke();
      } else {
        ctx.beginPath();
        for (let k = 0; k < 6; k += 1) {
          const a = (k / 6) * Math.PI * 2 - Math.PI / 2;
          const px = x + plateW * 0.5 + Math.cos(a) * 13 * scale;
          const py = y - 15 * scale + Math.sin(a) * 8 * scale;
          if (k === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
        }
        ctx.closePath(); ctx.stroke();
      }
      ctx.restore();
      label(ctx, id, x - 28 * scale, y - 6 * scale, active ? '#0039B3' : '#5C5C58', 12, 600);
    }

    const busX = [cx - 86 * scale, cx + 86 * scale];
    for (let b = 0; b < busX.length; b += 1) {
      ctx.save();
      ctx.strokeStyle = 'rgba(0,82,255,0.45)';
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(busX[b], h * 0.16);
      ctx.lineTo(busX[b], h * 0.8);
      ctx.stroke();
      ctx.fillStyle = '#0052FF';
      for (let k = 0; k < 3; k += 1) {
        const p = reducedMotion ? (k + 0.5) / 3 : ((k / 3 + t * 0.22 + b * 0.3) % 1);
        ctx.beginPath();
        ctx.arc(busX[b], h * (0.2 + p * 0.52), 4 * scale, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();
    }
    const mod = GRIDMIND_MODULES.find((m) => m.id === state.act3Module);
    label(ctx, `${state.act3Module} · ${mod ? mod.primaryMetric : ''} · ${mod ? mod.primaryMetricLabel : ''}`, 18, 30, '#0039B3', 12, 600);
    label(ctx, '5 porcelain & frosted-glass ONNX layers · cobalt tensor bus', 18, h - 18, '#5C5C58');
  }

  function drawAct4(ctx, w, h, t) {
    drawGrid(ctx, w, h);
    const scenario = state.act4Scenario;
    const scale = Math.min(w / 1200, h / 500);
    const baseY = h * 0.68;
    const xs = [w * 0.1, w * 0.34, w * 0.58, w * 0.82];
    softShadow(ctx, w * 0.5, baseY + 24 * scale, w * 0.42, 30 * scale, 0.13);

    ctx.save();
    ctx.strokeStyle = 'rgba(20,20,20,0.28)';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(xs[0] + 80 * scale, baseY - 36 * scale);
    ctx.lineTo(xs[3] - 70 * scale, baseY - 36 * scale);
    ctx.stroke();
    ctx.restore();

    // Station 1 — Open API passive tap
    isoBox(ctx, xs[0] - 54 * scale, baseY, 108 * scale, 62 * scale, 38 * scale,
      linearFill(ctx, xs[0] - 54 * scale, baseY - 62 * scale, xs[0] + 54 * scale, baseY, '#FFFFFF', '#ECECE7'),
      '#D6D6D2', '#FFFFFF');
    for (let i = 0; i < 3; i += 1) {
      ctx.fillStyle = '#D6D6D2';
      ctx.strokeStyle = 'rgba(20,20,20,0.3)';
      ctx.beginPath();
      ctx.arc(xs[0] - 32 * scale + i * 32 * scale, baseY - 40 * scale, 7 * scale, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    }
    label(ctx, 'OPEN API', xs[0], baseY + 28 * scale, '#5C5C58', 12, 600, 'center');

    // Station 2 — OpenDSS gyroscope
    ctx.save();
    const cx2 = xs[1];
    const cy2 = baseY - 72 * scale;
    ctx.fillStyle = 'rgba(233,233,227,0.9)';
    ctx.strokeStyle = 'rgba(20,20,20,0.25)';
    ctx.beginPath();
    ctx.ellipse(cx2, baseY, 66 * scale, 17 * scale, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
    ctx.strokeStyle = '#B9B9B4';
    ctx.lineWidth = 7 * scale;
    ctx.beginPath();
    ctx.ellipse(cx2, cy2, 56 * scale, 34 * scale, reducedMotion ? 0.4 : t * 0.6, 0, Math.PI * 2);
    ctx.stroke();
    ctx.strokeStyle = '#0052FF';
    ctx.lineWidth = 5 * scale;
    ctx.beginPath();
    ctx.ellipse(cx2, cy2, 36 * scale, 24 * scale, reducedMotion ? -0.5 : -t * 0.8, 0, Math.PI * 2);
    ctx.stroke();
    ctx.fillStyle = '#F7F7F4';
    ctx.strokeStyle = 'rgba(20,20,20,0.3)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.rect(cx2 - 12 * scale, cy2 - 12 * scale, 24 * scale, 24 * scale);
    ctx.fill();
    ctx.stroke();
    ctx.restore();
    label(ctx, 'OPENDSS AC', cx2, baseY + 28 * scale, '#5C5C58', 12, 600, 'center');

    // Station 3 — ONNX monolith
    const x3 = xs[2] - 64 * scale;
    isoBox(ctx, x3, baseY, 128 * scale, 116 * scale, 44 * scale,
      linearFill(ctx, x3, baseY - 116 * scale, x3 + 128 * scale, baseY, '#2B2B2B', '#181818'),
      '#111111', '#3B3B3B', 'rgba(255,255,255,0.18)', 1);
    for (let i = 0; i < 8; i += 1) {
      const col = i % 4;
      const row = Math.floor(i / 4);
      ctx.fillStyle = '#0052FF';
      ctx.shadowColor = 'rgba(0,82,255,0.6)';
      ctx.shadowBlur = 7;
      ctx.fillRect(x3 + (20 + col * 24) * scale, baseY - (92 - row * 38) * scale, 14 * scale, 30 * scale);
    }
    ctx.shadowBlur = 0;
    label(ctx, '8/8 ONNX · 2.55 ms', xs[2], baseY + 28 * scale, '#5C5C58', 12, 600, 'center');

    // Station 4 — Governance gate
    const gx = xs[3];
    isoBox(ctx, gx - 54 * scale, baseY, 108 * scale, 16 * scale, 36 * scale, '#F7F7F4', '#D6D6D2', '#FFFFFF');
    ctx.fillStyle = '#252525';
    ctx.fillRect(gx - 46 * scale, baseY - 150 * scale, 12 * scale, 150 * scale);
    ctx.fillRect(gx + 34 * scale, baseY - 150 * scale, 12 * scale, 150 * scale);
    ctx.fillRect(gx - 52 * scale, baseY - 158 * scale, 104 * scale, 12 * scale);
    ctx.strokeStyle = scenario === 'major' ? '#D92D20' : '#0052FF';
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.arc(gx, baseY - 104 * scale, 17 * scale, 0, Math.PI * 2);
    ctx.stroke();
    // upper track
    ctx.strokeStyle = scenario === 'major' ? '#9A9A95' : '#0052FF';
    ctx.lineWidth = 5;
    ctx.beginPath();
    ctx.moveTo(gx + 46 * scale, baseY - 122 * scale);
    ctx.lineTo(gx + 104 * scale, baseY - 122 * scale);
    ctx.stroke();
    // lower crimson portal
    ctx.strokeStyle = '#D92D20';
    ctx.lineWidth = scenario === 'major' ? 6 : 2;
    ctx.beginPath();
    ctx.arc(gx + 76 * scale, baseY - 34 * scale, 15 * scale, 0, Math.PI * 2);
    ctx.stroke();
    if (scenario === 'major') {
      ctx.fillStyle = '#252525';
      ctx.fillRect(gx + 70 * scale, baseY - 103 * scale, 12 * scale, 66 * scale);
    }
    label(ctx, 'GOVERNANCE', gx, baseY + 28 * scale, '#5C5C58', 12, 600, 'center');

    // M5 shield in fdi / cobalt accent
    const shieldX = w * 0.455;
    const shieldOn = scenario === 'fdi';
    ctx.save();
    ctx.strokeStyle = '#0052FF';
    ctx.lineWidth = shieldOn ? 2.4 : 1.2;
    ctx.globalAlpha = shieldOn ? 0.9 : 0.24;
    ctx.beginPath();
    for (let k = 0; k < 6; k += 1) {
      const a = (k / 6) * Math.PI * 2;
      const px = shieldX + Math.cos(a) * 24 * scale;
      const py = baseY - 66 * scale + Math.sin(a) * 24 * scale;
      if (k === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
    }
    ctx.closePath();
    ctx.stroke();
    ctx.restore();

    // Packet and shatter particles
    if (scenario === 'routine') {
      const p = reducedMotion ? 0.55 : (t * 0.42) % 1;
      const px = xs[0] + (gx + 90 * scale - xs[0]) * p;
      const py = baseY - (60 + 72 * Math.sin(p * Math.PI)) * scale;
      ctx.save();
      ctx.fillStyle = '#0052FF';
      ctx.shadowColor = '#0052FF';
      ctx.shadowBlur = 10;
      ctx.beginPath();
      ctx.arc(px, py, 6 * scale, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    } else if (scenario === 'major') {
      const p = reducedMotion ? 1 : Math.min(1, t * 0.85);
      const px = xs[0] + (gx + 76 * scale - xs[0]) * (p * 0.76);
      const py = baseY - (60 + 20 * Math.sin(p * Math.PI)) * scale;
      ctx.save();
      ctx.fillStyle = '#D92D20';
      ctx.shadowColor = '#D92D20';
      ctx.shadowBlur = 10;
      ctx.beginPath();
      ctx.arc(px, py, 7 * scale, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    } else {
      const cycle = reducedMotion ? 0.8 : t % 2.4;
      if (cycle < 0.55) {
        const p = cycle / 0.55;
        const px = xs[0] + (shieldX - xs[0]) * p;
        const py = baseY - 62 * scale - 8 * Math.sin(p * Math.PI);
        ctx.fillStyle = '#D92D20';
        ctx.beginPath();
        ctx.arc(px, py, 6 * scale, 0, Math.PI * 2);
        ctx.fill();
      } else {
        const age = cycle - 0.55;
        for (let i = 0; i < 12; i += 1) {
          const a = (i / 12) * Math.PI * 2;
          const dist = (1 - Math.exp(-3 * age)) * 38 * scale;
          ctx.fillStyle = `rgba(217, 45, 32, ${Math.max(0, 1 - age / 1.2)})`;
          ctx.beginPath();
          ctx.rect(shieldX + Math.cos(a) * dist, baseY - 66 * scale + Math.sin(a) * dist, 5 * scale, 5 * scale);
          ctx.fill();
        }
      }
    }

    const caption = scenario === 'major' ? '422 OPERATOR_APPROVAL_REQUIRED · lower crimson lock gate'
      : scenario === 'fdi' ? '422 FDI_LOCKOUT_ACTIVE · M5 integrity shield'
        : '21 / 24 AUTONOMOUS · cobalt upper track';
    label(ctx, caption, 18, 30, scenario === 'routine' ? '#0039B3' : '#B42318', 12, 600);
  }

  function drawAct5(ctx, w, h, t) {
    drawGrid(ctx, w, h);
    const mode = state.act5Mode;
    const exploded = state.act5Exploded;
    const scale = Math.min(w / 780, h / 520);
    const cx = w * 0.5;
    const baseY = h * 0.75;
    softShadow(ctx, cx, baseY + 12 * scale, w * 0.32, 24 * scale, 0.16);
    softShadow(ctx, w * 0.12, baseY + 4 * scale, w * 0.1, 16 * scale, 0.12);
    softShadow(ctx, w * 0.88, baseY + 4 * scale, w * 0.1, 16 * scale, 0.12);

    const accent = '#0052FF';
    const accentDeep = '#0039B3';

    // top cloud / WAN ring
    const cloudY = h * 0.14;
    ctx.save();
    ctx.strokeStyle = mode === 'wan-cut' ? 'rgba(20,20,20,0.22)' : '#B9B9B4';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.ellipse(cx, cloudY, 46 * scale, 22 * scale, 0, 0, Math.PI * 2);
    ctx.stroke();
    ctx.fillStyle = mode === 'wan-cut' ? 'rgba(200,200,196,0.35)' : 'rgba(255,255,255,0.72)';
    ctx.strokeStyle = mode === 'wan-cut' ? 'rgba(20,20,20,0.25)' : 'rgba(0,82,255,0.45)';
    ctx.lineWidth = 1.3;
    ctx.beginPath();
    ctx.arc(cx - 14 * scale, cloudY - 2 * scale, 16 * scale, 0, Math.PI * 2);
    ctx.arc(cx + 12 * scale, cloudY - 6 * scale, 19 * scale, 0, Math.PI * 2);
    ctx.arc(cx + 2 * scale, cloudY + 6 * scale, 15 * scale, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
    ctx.restore();
    label(ctx, mode === 'wan-cut' ? 'WAN OFFLINE' : 'CLOUD / WAN', cx, cloudY - 31 * scale, mode === 'wan-cut' ? '#B42318' : '#5C5C58', 12, 600, 'center');

    // dashed vertical beam
    for (let i = 0; i < 6; i += 1) {
      if (mode === 'wan-cut' && (i === 2 || i === 3)) continue;
      ctx.fillStyle = mode === 'wan-cut' ? '#D92D20' : accent;
      ctx.fillRect(cx - 2 * scale, cloudY + 26 * scale + i * 15 * scale, 4 * scale, 8 * scale);
    }

    // left substation / DER yard
    const lx = w * 0.05;
    const tRaw = reducedMotion ? 0.82 : t % 4.2;
    const faultActive = mode === 'mcptt' && tRaw < 2.55;
    isoBox(ctx, lx, baseY, 90 * scale, 44 * scale, 28 * scale,
      faultActive ? '#F2DBD7' : linearFill(ctx, lx, baseY - 44 * scale, lx + 90 * scale, baseY, '#FFFFFF', '#ECECE7'),
      faultActive ? '#E4A59D' : '#D6D6D2',
      faultActive ? '#F8ECE9' : '#FFFFFF');
    ctx.fillStyle = faultActive ? '#D92D20' : accent;
    ctx.fillRect(lx + 18 * scale, baseY - 36 * scale, 26 * scale, 4 * scale);
    // solar
    ctx.fillStyle = '#0052FF';
    ctx.beginPath();
    ctx.moveTo(lx + 58 * scale, baseY - 54 * scale);
    ctx.lineTo(lx + 88 * scale, baseY - 40 * scale);
    ctx.lineTo(lx + 64 * scale, baseY - 30 * scale);
    ctx.lineTo(lx + 42 * scale, baseY - 44 * scale);
    ctx.closePath();
    ctx.fill();
    // BESS
    isoBox(ctx, lx + 66 * scale, baseY, 20 * scale, 22 * scale, 10 * scale, '#E7E7E3', '#C9C9C4', '#FFFFFF');
    label(ctx, 'SUBSTATION + DER', lx, baseY + 24 * scale, faultActive ? '#B42318' : '#5C5C58', 12, 600);

    // right field engineer tablet / glasses
    const rx = w * 0.83;
    isoBox(ctx, rx, baseY, 86 * scale, 38 * scale, 24 * scale,
      linearFill(ctx, rx, baseY - 38 * scale, rx + 86 * scale, baseY, '#FFFFFF', '#ECECE7'), '#D6D6D2', '#FFFFFF');
    ctx.save();
    ctx.translate(rx + 40 * scale, baseY - 50 * scale);
    ctx.transform(1, -0.12, -0.3, 0.9, 0, 0);
    ctx.fillStyle = '#252525';
    ctx.fillRect(-22 * scale, -18 * scale, 44 * scale, 32 * scale);
    ctx.fillStyle = accent;
    ctx.fillRect(-17 * scale, -13 * scale, 34 * scale, 22 * scale);
    ctx.restore();
    ctx.fillStyle = accent;
    ctx.shadowColor = 'rgba(0,82,255,0.5)';
    ctx.shadowBlur = 7;
    ctx.beginPath();
    ctx.arc(rx + 18 * scale, baseY - 78 * scale, 7 * scale, 0, Math.PI * 2);
    ctx.arc(rx + 38 * scale, baseY - 78 * scale, 7 * scale, 0, Math.PI * 2);
    ctx.fill();
    ctx.shadowBlur = 0;
    label(ctx, 'iota-dm / iota-dg', rx, baseY + 24 * scale, '#5C5C58', 12, 600);

    // OT cable and pulses
    ctx.save();
    ctx.strokeStyle = '#252525';
    ctx.lineWidth = 5;
    ctx.beginPath();
    ctx.moveTo(lx + 90 * scale, baseY - 26 * scale);
    ctx.lineTo(cx - 64 * scale, baseY - 50 * scale);
    ctx.stroke();
    ctx.strokeStyle = accent;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(lx + 90 * scale, baseY - 30 * scale);
    ctx.lineTo(cx - 64 * scale, baseY - 54 * scale);
    ctx.stroke();
    if (mode !== 'mcptt') {
      ctx.fillStyle = accent;
      for (let i = 0; i < 4; i += 1) {
        const p = reducedMotion ? (i + 0.5) / 4 : ((i / 4 + t * 0.28) % 1);
        const px = lx + 90 * scale + (cx - 64 * scale - (lx + 90 * scale)) * p;
        const py = baseY - 26 * scale - p * 24 * scale;
        ctx.beginPath();
        ctx.arc(px, py, 4 * scale, 0, Math.PI * 2);
        ctx.fill();
      }
    }
    ctx.restore();

    // 4 explodable center layers
    const layerHs = 26 * scale;
    const layerWs = [170, 158, 158, 126];
    const labels = ['L0 · OEM CHASSIS', 'L1 · K8s / OpenVINO', 'L2 · iota-e / FlexEDGE', 'L3 · GRIDMIND ONNX'];
    const ys = exploded
      ? [baseY - 12 * scale, baseY - 66 * scale, baseY - 134 * scale, baseY - 224 * scale]
      : [baseY - 14 * scale, baseY - 46 * scale, baseY - 78 * scale, baseY - 110 * scale];
    for (let i = 0; i < 4; i += 1) {
      const lw = layerWs[i] * scale;
      const lx0 = cx - lw / 2;
      const y0 = ys[i];
      let front;
      let side;
      let top;
      if (i === 0) {
        front = linearFill(ctx, lx0, y0 - layerHs, lx0 + lw, y0, '#E4E4E0', '#BDBDB8');
        side = '#A9A9A4';
        top = '#F4F4F0';
      } else if (i === 1) {
        front = 'rgba(255,255,255,0.72)';
        side = 'rgba(214,214,210,0.75)';
        top = 'rgba(245,245,242,0.9)';
      } else if (i === 2) {
        front = linearFill(ctx, lx0, y0 - layerHs, lx0 + lw, y0, '#FFFFFF', '#ECECE7');
        side = '#D6D6D2';
        top = '#FFFFFF';
      } else {
        front = linearFill(ctx, lx0, y0 - layerHs, lx0 + lw, y0, '#2E72FF', '#0039B3');
        side = '#002A86';
        top = '#76A4FF';
      }
      isoBox(ctx, lx0, y0, lw, layerHs, 22 * scale, front, side, top);
      if (i === 2) {
        ctx.fillStyle = accent;
        ctx.fillRect(lx0 + 8 * scale, y0 - layerHs + 5 * scale, lw - 16 * scale, 3 * scale);
        ctx.fillRect(lx0 - 5 * scale, y0 - layerHs - 38 * scale, 4 * scale, 40 * scale);
        ctx.fillRect(lx0 + lw + 1 * scale, y0 - layerHs - 38 * scale, 4 * scale, 40 * scale);
      }
      if (i === 3) {
        ctx.fillStyle = '#FFFFFF';
        ctx.fillRect(lx0 + lw * 0.2, y0 - layerHs + 4 * scale, lw * 0.28, 3 * scale);
      }
      if (exploded) {
        label(ctx, labels[i], cx + lw / 2 + 14 * scale, y0 - layerHs * 0.4, '#5C5C58', 12, 500);
      }
    }

    // wireless arched 3GPP MCPTT waves
    const arcAlpha = mode === 'mcptt' ? 0.9 : mode === 'wan-cut' ? 0.32 : 0.52;
    ctx.save();
    ctx.strokeStyle = accent;
    ctx.globalAlpha = arcAlpha;
    ctx.lineWidth = 2.2;
    for (let k = 0; k < 3; k += 1) {
      ctx.beginPath();
      ctx.moveTo(cx + 78 * scale, baseY - 100 * scale);
      ctx.bezierCurveTo(
        cx + 150 * scale, baseY - (180 + k * 14) * scale,
        rx - 140 * scale, baseY - (180 + k * 14) * scale,
        rx + 4 * scale, baseY - 58 * scale
      );
      ctx.stroke();
    }
    ctx.restore();

    if (mode === 'mcptt') {
      const arcPath = (p) => {
        const sx0 = cx + 78 * scale;
        const sy0 = baseY - 100 * scale;
        const ex = rx + 4 * scale;
        const ey = baseY - 58 * scale;
        const cpY = baseY - 204 * scale;
        const mt = 1 - p;
        return {
          x: mt * mt * sx0 + 2 * mt * p * ((sx0 + ex) / 2) + p * p * ex,
          y: mt * mt * sy0 + 2 * mt * p * cpY + p * p * ey
        };
      };
      if (tRaw >= 0.25 && tRaw < 1.25) {
        const p = clamp((tRaw - 0.25) / 1.0, 0, 1);
        const pt = arcPath(p);
        ctx.save();
        ctx.fillStyle = accent;
        ctx.shadowColor = accent;
        ctx.shadowBlur = 10;
        ctx.beginPath();
        ctx.arc(pt.x, pt.y, 6 * scale, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
      if (tRaw >= 1.35 && tRaw < 2.45) {
        const p = clamp(1 - (tRaw - 1.35) / 1.1, 0, 1);
        const pt = arcPath(p);
        ctx.save();
        ctx.fillStyle = accent;
        ctx.shadowColor = accent;
        ctx.shadowBlur = 10;
        ctx.beginPath();
        ctx.arc(pt.x, pt.y, 6 * scale, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
    }

    // right/left labels
    label(ctx, 'WIRED OT', w * 0.25, baseY + 8 * scale, '#5C5C58');
    label(ctx, '3GPP MCPTT', w * 0.72, baseY - 160 * scale, mode === 'mcptt' ? accentDeep : '#5C5C58', 12, 600);
    const status = mode === 'wan-cut' ? 'WAN OFFLINE · Local ONNX Active' : mode === 'mcptt' ? 'MAJOR FAULT · 3GPP MCPTT loop' : 'Normal · Edge + Cloud Sync';
    label(ctx, status, 18, h - 18, mode === 'wan-cut' ? '#B42318' : accentDeep);
  }

  function drawAll() {
    for (const id of STAGE_IDS) {
      const el = containers[id];
      const c = canvases[id];
      if (!el || !c) continue;
      const rect = el.getBoundingClientRect();
      if (rect.bottom < 0 || rect.top > window.innerHeight || rect.width < 10 || rect.height < 10) continue;
      const data = fit(id);
      if (!data) continue;
      const t = reducedMotion ? 0 : performance.now() / 1000;
      if (id === 'act1') drawAct1(data.ctx, data.w, data.h, t);
      else if (id === 'act2') drawAct2(data.ctx, data.w, data.h, t);
      else if (id === 'act3') drawAct3(data.ctx, data.w, data.h, t);
      else if (id === 'act4') drawAct4(data.ctx, data.w, data.h, t);
      else if (id === 'act5') drawAct5(data.ctx, data.w, data.h, t);
    }
  }

  let rafId = 0;
  let lastDraw = 0;
  function loop(now) {
    if (now - lastDraw > 32) {
      lastDraw = now;
      drawAll();
    }
    rafId = window.requestAnimationFrame(loop);
  }
  rafId = window.requestAnimationFrame(loop);

  const observers = [];
  if (typeof ResizeObserver !== 'undefined') {
    for (const id of STAGE_IDS) {
      if (!containers[id] || !canvases[id]) continue;
      const obs = new ResizeObserver(() => drawAll());
      obs.observe(containers[id]);
      observers.push(obs);
    }
  }
  const onResize = () => drawAll();
  window.addEventListener('resize', onResize, { passive: true });

  const controller = {
    rendererMode: 'canvas2d',
    getSceneCount() {
      return STAGE_IDS.length;
    },
    setSceneState(stageId, payload) {
      if (stageId === 'act1') {
        state.act1Mode = payload === 'gridmind' ? 'gridmind' : 'rdgm';
      } else if (stageId === 'act2') {
        state.act2Level = FOUR_LEVEL_ANALYSIS.some((row) => row.id === payload) ? payload : 'india';
      } else if (stageId === 'act3') {
        state.act3Module = GRIDMIND_MODULES.some((m) => m.id === payload) ? payload : 'M2';
      } else if (stageId === 'act4') {
        state.act4Scenario = ['routine', 'major', 'fdi'].includes(payload) ? payload : 'routine';
      } else if (stageId === 'act5') {
        const obj = payload || {};
        if (['normal', 'wan-cut', 'mcptt'].includes(obj.mode)) state.act5Mode = obj.mode;
        if (typeof obj.exploded === 'boolean') state.act5Exploded = obj.exploded;
      }
      drawAll();
      return true;
    },
    getState() {
      return {
        act1Mode: state.act1Mode,
        act2Level: state.act2Level,
        act3Module: state.act3Module,
        act4Scenario: state.act4Scenario,
        act5Mode: state.act5Mode,
        act5Exploded: state.act5Exploded
      };
    },
    getStatus() {
      const scenes = {};
      for (const id of STAGE_IDS) {
        const el = containers[id];
        const rect = el ? el.getBoundingClientRect() : { width: 0, height: 0 };
        scenes[id] = { initialized: true, width: Math.round(rect.width), height: Math.round(rect.height) };
      }
      return {
        renderer: 'canvas2d',
        initialized: true,
        sceneCount: STAGE_IDS.length,
        contexts: 0,
        reducedMotion,
        scenes
      };
    },
    dispose() {
      window.cancelAnimationFrame(rafId);
      for (const obs of observers) obs.disconnect();
      window.removeEventListener('resize', onResize);
    }
  };
  return controller;
}
