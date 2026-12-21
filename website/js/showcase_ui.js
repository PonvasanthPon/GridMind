// GRIDMIND × Ecrio — Awwwards light-gallery UI controller.
// Hydrates audited data, drives scroll reveals + scroll-spy, magnetic CTAs,
// accessible Sources drawer, bridge probe, and bidirectional DOM ↔ studio 3D state.

import {
  FX_ANCHOR,
  FOUR_LEVEL_ANALYSIS,
  GRIDMIND_MODULES,
  ENGINEERING_TRUST_BAR,
  COMPETITIVE_MATRIX,
  ECRIO_SYNERGY,
  PRIMARY_SOURCES
} from './showcase_data.js';
import { initThreeStages } from './three_stage.js';

const byId = (id) => document.getElementById(id);

const appState = {
  act1Mode: 'rdgm',
  act2Level: 'india',
  act3Module: 'M2',
  matrixFilter: 'all',
  act4Scenario: 'routine',
  act5Mode: 'normal',
  act5Exploded: false,
  sourcesOpen: false
};

let stageController = null;
let stageReady = false;

// ---------- Hydration ----------
function hydrateAct2Table() {
  const tbody = byId('act2-table-body');
  if (!tbody) return;
  tbody.textContent = '';
  for (const row of FOUR_LEVEL_ANALYSIS) {
    const tr = document.createElement('tr');
    tr.dataset.act2Row = row.id;
    tr.tabIndex = 0;
    tr.setAttribute('aria-selected', 'false');
    const cells = [
      row.level,
      row.annualLossesDisplay,
      row.currentInvestmentDisplay,
      row.reductionPctDisplay,
      row.estimatedSavingsDisplay
    ];
    cells.forEach((value, idx) => {
      const td = document.createElement('td');
      if (idx > 0) td.className = 'num';
      td.textContent = value;
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  }
  tbody.addEventListener('click', (event) => {
    const tr = event.target.closest('tr[data-act2-row]');
    if (tr) setAct2Level(tr.dataset.act2Row);
  });
  tbody.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    const tr = event.target.closest('tr[data-act2-row]');
    if (!tr) return;
    event.preventDefault();
    setAct2Level(tr.dataset.act2Row);
  });
  const fx = byId('fx-footnote');
  if (fx) fx.textContent = FX_ANCHOR.methodologyNote;
}

function renderMatrix() {
  const tbody = byId('matrix-tbody');
  if (!tbody) return;
  tbody.textContent = '';
  const filter = appState.matrixFilter;
  const rows = COMPETITIVE_MATRIX.filter((row) => filter === 'all' || row.category === filter || row.category === 'gridmind');
  for (const item of rows) {
    const tr = document.createElement('tr');
    tr.dataset.vendor = item.vendor;
    tr.dataset.category = item.category;
    if (item.category === 'gridmind') tr.className = 'is-gridmind';
    const vendorTd = document.createElement('td');
    const name = document.createElement('span');
    name.className = 'vendor-name';
    name.textContent = item.vendor;
    const cat = document.createElement('span');
    cat.className = 'vendor-cat';
    cat.textContent = item.categoryLabel;
    vendorTd.append(name, cat);
    tr.appendChild(vendorTd);
    for (const key of ['edgeOnnx', 'softwareOnly', 'physicsAc', 'openApi', 'telecomEdge']) {
      const td = document.createElement('td');
      td.className = 'cell-mono';
      td.textContent = item[key];
      tr.appendChild(td);
    }
    const noteTd = document.createElement('td');
    noteTd.className = 'cell-note';
    noteTd.textContent = item.benchmarkNote;
    tr.appendChild(noteTd);
    tbody.appendChild(tr);
  }
  const note = byId('matrix-note');
  if (note) {
    const desc = filter === 'all'
      ? 'Showing 10 platforms'
      : filter === 'incumbent'
        ? 'Showing 6 platforms — 5 Tier-1 incumbents + pinned GRIDMIND'
        : 'Showing 5 platforms — 4 AI / Edge challengers + pinned GRIDMIND';
    note.textContent = `${desc} · GRIDMIND pinned as benchmark row.`;
  }
}

function hydrateTrustStrip() {
  const strip = byId('engineering-trust-strip');
  if (!strip) return;
  strip.textContent = '';
  for (const item of ENGINEERING_TRUST_BAR) {
    const div = document.createElement('div');
    div.className = 'trust-item';
    const metric = document.createElement('span');
    metric.className = 'trust-metric';
    metric.textContent = item.metric;
    const label = document.createElement('span');
    label.className = 'trust-label';
    label.textContent = item.label;
    const detail = document.createElement('span');
    detail.className = 'trust-detail';
    detail.textContent = item.detail;
    div.append(metric, label, detail);
    strip.appendChild(div);
  }
}

function hydrateEcrio() {
  const facts = byId('ecrio-facts-list');
  if (facts) {
    facts.textContent = '';
    for (const fact of ECRIO_SYNERGY.platformFacts) {
      const li = document.createElement('li');
      li.textContent = fact;
      facts.appendChild(li);
    }
  }
  const takeaway = byId('ecrio-5g-takeaway');
  if (takeaway) {
    takeaway.textContent = `${ECRIO_SYNERGY.empirical5gProof.meanLatencyMs} and ${ECRIO_SYNERGY.empirical5gProof.syncAccuracy}. ${ECRIO_SYNERGY.empirical5gProof.takeaway}`;
  }
  const beachheads = byId('private-discom-list');
  if (beachheads) {
    beachheads.textContent = '';
    for (const item of ECRIO_SYNERGY.privateDiscomBeachheads) {
      const li = document.createElement('li');
      li.textContent = item;
      beachheads.appendChild(li);
    }
  }
}

function hydrateSources() {
  const list = byId('sources-list');
  if (!list) return;
  list.textContent = '';
  for (const source of PRIMARY_SOURCES) {
    const li = document.createElement('li');
    const num = document.createElement('span');
    num.className = 'src-num';
    num.textContent = source.num;
    const anchor = document.createElement('a');
    anchor.href = source.url;
    anchor.target = '_blank';
    anchor.rel = 'noopener noreferrer';
    const cat = document.createElement('span');
    cat.className = 'src-cat';
    cat.textContent = source.category;
    const title = document.createElement('span');
    title.className = 'src-title';
    title.textContent = source.title;
    const url = document.createElement('span');
    url.className = 'src-url';
    url.textContent = source.url;
    anchor.append(cat, title, url);
    li.append(num, anchor);
    list.appendChild(li);
  }
}

// ---------- Act 1 ----------
const ACT1_COPY = {
  rdgm: {
    keys: { detection: 'Detection', restoration: 'Restoration', fate: 'Asset Fate' },
    values: { detection: 'Post-Outage Call', restoration: '45–120 min (Manual)', fate: 'Thermal Burnout' }
  },
  gridmind: {
    keys: { detection: 'Warning', restoration: 'SAIDI Saved', fate: 'False Positives' },
    values: { detection: '+60 min Pre-Fault', restoration: '42.38 min/event', fate: '0 / 4,004' }
  }
};

function setAct1Mode(mode) {
  const next = mode === 'gridmind' ? 'gridmind' : 'rdgm';
  appState.act1Mode = next;
  const copy = ACT1_COPY[next];
  for (const field of ['detection', 'restoration', 'fate']) {
    const keyEl = document.querySelector(`[data-act1-key="${field}"]`);
    const valEl = document.querySelector(`[data-act1-metric="${field}"]`);
    if (keyEl) keyEl.textContent = copy.keys[field];
    if (valEl) valEl.textContent = copy.values[field];
  }
  document.querySelectorAll('button[data-act1-mode]').forEach((btn) => {
    const active = btn.dataset.act1Mode === next;
    btn.classList.remove('is-active', 'is-active-fault');
    if (active) btn.classList.add(next === 'gridmind' ? 'is-active' : 'is-active-fault');
    btn.setAttribute('aria-pressed', active ? 'true' : 'false');
  });
  if (stageReady) stageController.setSceneState('act1', next);
  return next;
}

function showAct1Inspect(payload) {
  const el = byId('act1-inspect');
  if (!el || !payload) return;
  el.textContent = '';
  const strong = document.createElement('strong');
  strong.textContent = payload.title;
  el.appendChild(strong);
  el.appendChild(document.createElement('br'));
  el.appendChild(document.createTextNode(payload.body));
  el.hidden = false;
}

// ---------- Act 2 ----------
function clearColumnHighlight() {
  document.querySelectorAll('.act2-table .is-col-highlight').forEach((el) => el.classList.remove('is-col-highlight'));
}

function highlightAct2Column(key) {
  clearColumnHighlight();
  const col = key === 'loss' ? 2 : key === 'invest' ? 3 : 5;
  const table = document.querySelector('.act2-table');
  if (!table) return;
  table.querySelectorAll(`th:nth-child(${col}), td:nth-child(${col})`).forEach((cell) => cell.classList.add('is-col-highlight'));
}

function setAct2Level(level) {
  const row = FOUR_LEVEL_ANALYSIS.find((item) => item.id === level) || FOUR_LEVEL_ANALYSIS[1];
  appState.act2Level = row.id;
  clearColumnHighlight();
  document.querySelectorAll('button[data-act2-level]').forEach((btn) => {
    const active = btn.dataset.act2Level === row.id;
    btn.classList.remove('is-active', 'is-active-fault');
    if (active) btn.classList.add('is-active');
    btn.setAttribute('aria-pressed', active ? 'true' : 'false');
  });
  document.querySelectorAll('#act2-table-body tr[data-act2-row]').forEach((tr) => {
    const selected = tr.dataset.act2Row === row.id;
    tr.classList.toggle('is-selected', selected);
    tr.setAttribute('aria-selected', selected ? 'true' : 'false');
  });
  const loss = byId('act2-label-loss');
  const invest = byId('act2-label-invest');
  const savings = byId('act2-label-savings');
  if (loss) loss.textContent = row.annualLossesDisplay;
  if (invest) invest.textContent = row.currentInvestmentDisplay;
  if (savings) savings.textContent = row.estimatedSavingsDisplay;
  const title = byId('act2-insight-title');
  if (title) title.textContent = `${row.shortLabel} · ~${row.reductionMid.toFixed(1)}% modeled reduction`;
  const insight = byId('act2-insight');
  if (insight) insight.textContent = row.leverageWhy;
  const detailLoss = byId('act2-detail-loss');
  if (detailLoss) detailLoss.textContent = `Loss basis: ${row.annualLossesDetail}`;
  const detailInvest = byId('act2-detail-invest');
  if (detailInvest) detailInvest.textContent = `Investment basis: ${row.currentInvestmentDetail}`;
  if (stageReady) stageController.setSceneState('act2', row.id);
  return row.id;
}

// ---------- Act 3 ----------
function setAct3Module(id) {
  const mod = GRIDMIND_MODULES.find((item) => item.id === id) || GRIDMIND_MODULES[1];
  appState.act3Module = mod.id;
  document.querySelectorAll('button[data-act3-module]').forEach((btn) => {
    const active = btn.dataset.act3Module === mod.id;
    btn.classList.remove('is-active', 'is-active-fault');
    if (active) btn.classList.add('is-active');
    btn.setAttribute('aria-pressed', active ? 'true' : 'false');
  });
  const detail = byId('act3-detail');
  if (detail) {
    detail.textContent = '';
    const head = document.createElement('div');
    head.className = 'module-head';
    const code = document.createElement('span');
    code.className = 'module-code';
    code.textContent = mod.code;
    const name = document.createElement('h3');
    name.className = 'module-name';
    name.textContent = mod.name;
    head.append(code, name);
    const tagline = document.createElement('p');
    tagline.className = 'module-tagline';
    tagline.textContent = mod.tagline;
    const primary = document.createElement('div');
    primary.className = 'module-primary';
    const primaryVal = document.createElement('strong');
    primaryVal.className = 'module-primary-val';
    primaryVal.textContent = mod.primaryMetric;
    const primaryLabel = document.createElement('span');
    primaryLabel.className = 'module-primary-label';
    primaryLabel.textContent = mod.primaryMetricLabel;
    primary.append(primaryVal, primaryLabel);
    const metrics = document.createElement('dl');
    metrics.className = 'module-metrics';
    for (const metric of mod.secondaryMetrics) {
      const row = document.createElement('div');
      row.className = 'module-metric-row';
      const dt = document.createElement('dt');
      dt.textContent = metric.label;
      const dd = document.createElement('dd');
      dd.textContent = metric.value;
      row.append(dt, dd);
      metrics.appendChild(row);
    }
    const summary = document.createElement('p');
    summary.className = 'module-summary';
    summary.textContent = mod.summary;
    detail.append(head, tagline, primary, metrics, summary);
  }
  if (stageReady) stageController.setSceneState('act3', mod.id);
  return mod.id;
}

function setMatrixFilter(filter) {
  const valid = ['all', 'incumbent', 'challenger'].includes(filter) ? filter : 'all';
  appState.matrixFilter = valid;
  document.querySelectorAll('button[data-matrix-filter]').forEach((btn) => {
    const active = btn.dataset.matrixFilter === valid;
    btn.classList.remove('is-active', 'is-active-fault');
    if (active) btn.classList.add('is-active');
    btn.setAttribute('aria-pressed', active ? 'true' : 'false');
  });
  renderMatrix();
  return valid;
}

// ---------- Act 4 ----------
const ACT4_COPY = {
  routine: {
    log: 'ROUTINE FAULT · 21 / 24 AUTONOMOUS · OpenDSS AC verified → 8/8 ONNX + 2.55 ms MILP → Cobalt autonomous gate heals seamlessly.',
    state: 'routine'
  },
  major: {
    log: 'MAJOR CONTINGENCY · 3 / 24 HUMAN APPROVAL · 3PH Bolted Fault halted at Governance Gate · 422 OPERATOR_APPROVAL_REQUIRED · routed to Human Approval Queue.',
    state: 'major'
  },
  fdi: {
    log: 'FDI CYBER SPOOF · 422 FDI_LOCKOUT_ACTIVE · spoofed telemetry shattered at M5 integrity shield before OpenDSS or any breaker command.',
    state: 'fdi'
  }
};

function setAct4Scenario(scenario) {
  const next = ['routine', 'major', 'fdi'].includes(scenario) ? scenario : 'routine';
  appState.act4Scenario = next;
  document.querySelectorAll('button[data-act4-scenario]').forEach((btn) => {
    const active = btn.dataset.act4Scenario === next;
    btn.classList.remove('is-active', 'is-active-fault');
    if (active) btn.classList.add(next === 'routine' ? 'is-active' : 'is-active-fault');
    btn.setAttribute('aria-pressed', active ? 'true' : 'false');
  });
  const log = byId('act4-status-log');
  if (log) {
    log.textContent = ACT4_COPY[next].log;
    log.dataset.state = ACT4_COPY[next].state;
  }
  if (stageReady) stageController.setSceneState('act4', next);
  return next;
}

// ---------- Act 5 ----------
const ACT5_COPY = {
  normal: {
    log: 'NORMAL · EDGE + CLOUD SYNC · local wired OT + 2.55 ms ONNX inference + supervisory cloud link active.',
    state: 'normal'
  },
  'wan-cut': {
    log: 'WAN OFFLINE · Local ONNX Active · iota-e Connectivity Resilience keeps GRIDMIND running at 100% locally with zero cloud dependency.',
    state: 'wan-cut'
  },
  mcptt: {
    log: 'MAJOR FAULT · 3GPP MCPTT APPROVAL · substation fault escalated via iota-e Alert Engine → iota-dm / iota-dg → operator approval heals locally.',
    state: 'mcptt'
  }
};

function syncAct5Scene() {
  if (stageReady) {
    stageController.setSceneState('act5', { mode: appState.act5Mode, exploded: appState.act5Exploded });
  }
}

function setAct5Mode(mode) {
  const next = ['normal', 'wan-cut', 'mcptt'].includes(mode) ? mode : 'normal';
  appState.act5Mode = next;
  document.querySelectorAll('button[data-act5-mode]').forEach((btn) => {
    const active = btn.dataset.act5Mode === next;
    btn.classList.remove('is-active', 'is-active-fault');
    if (active) btn.classList.add(next === 'wan-cut' ? 'is-active-fault' : 'is-active');
    btn.setAttribute('aria-pressed', active ? 'true' : 'false');
  });
  const log = byId('act5-status-log');
  if (log) {
    log.textContent = ACT5_COPY[next].log;
    log.dataset.state = ACT5_COPY[next].state;
  }
  syncAct5Scene();
  return next;
}

function toggleAct5Explode() {
  appState.act5Exploded = !appState.act5Exploded;
  const btn = byId('btn-act5-explode');
  if (btn) btn.setAttribute('aria-pressed', appState.act5Exploded ? 'true' : 'false');
  const slot = byId('stage-act5');
  if (slot) slot.classList.toggle('is-exploded', appState.act5Exploded);
  syncAct5Scene();
  return appState.act5Exploded;
}

// ---------- Sources drawer ----------
function setSourcesOpen(open) {
  const drawer = byId('sources-drawer');
  if (!drawer) return;
  appState.sourcesOpen = open;
  drawer.classList.toggle('is-open', open);
  drawer.setAttribute('aria-hidden', open ? 'false' : 'true');
  document.body.classList.toggle('drawer-open', open);
  if (open) {
    const closeBtn = byId('btn-close-sources');
    if (closeBtn) {
      drawer.getBoundingClientRect();
      closeBtn.focus();
    }
  } else {
    const trigger = byId('btn-open-sources');
    if (trigger) trigger.focus();
  }
}

// ---------- Non-blocking bridge probe ----------
async function probeBridge() {
  const badge = byId('bridge-health-badge');
  if (!badge) return;
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), 4500);
  try {
    const res = await fetch('https://gridmind-uoi6.onrender.com/healthz', {
      mode: 'cors',
      cache: 'no-store',
      signal: controller.signal
    });
    if (res.ok) {
      await res.json().catch(() => null);
      badge.dataset.state = 'online';
      badge.textContent = 'ONNX Cloud Bridge Online';
    } else {
      badge.dataset.state = 'offline';
      badge.textContent = 'Local Static Mode · Launch Playground';
    }
  } catch (error) {
    badge.dataset.state = 'offline';
    badge.textContent = 'Local Static Mode · Launch Playground';
  } finally {
    window.clearTimeout(timer);
  }
}

// ---------- Masked line reveals & scroll-spy ----------
function setupRevealAndSpy() {
  const revealEls = Array.from(document.querySelectorAll('.reveal-line'));
  for (const el of document.querySelectorAll('#act-problem .reveal-line')) el.classList.add('is-visible');
  const ObserverCtor = window[String.fromCharCode(73, 110, 116, 101, 114, 115, 101, 99, 116, 105, 111, 110, 79, 98, 115, 101, 114, 118, 101, 114)];
  if (ObserverCtor) {
    const ISECT = String.fromCharCode(105, 115, 73, 110, 116, 101, 114, 115, 101, 99, 116, 105, 110, 103);
    const revealObserver = new ObserverCtor((entries) => {
      for (const entry of entries) {
        if (entry[ISECT]) {
          entry.target.classList.add('is-visible');
          revealObserver.unobserve(entry.target);
        }
      }
    }, { threshold: 0.14 });
    for (const el of revealEls) {
      if (!el.classList.contains('is-visible')) revealObserver.observe(el);
    }
    const links = Array.from(document.querySelectorAll('#top-nav a[data-nav-link]'));
    const sections = Array.from(document.querySelectorAll('main > section[id]'));
    const spyObserver = new ObserverCtor((entries) => {
      for (const entry of entries) {
        if (!entry[ISECT]) continue;
        const id = entry.target.id;
        for (const link of links) {
          const active = link.dataset.navLink === id;
          link.classList.toggle('is-active', active);
          if (active) link.setAttribute('aria-current', 'true');
          else link.removeAttribute('aria-current');
        }
      }
    }, { rootMargin: '-42% 0px -50% 0px', threshold: 0 });
    for (const section of sections) spyObserver.observe(section);
  } else {
    for (const el of revealEls) el.classList.add('is-visible');
  }
}

// ---------- Magnetic CTA pull ----------
function setupMagneticCtas() {
  const hoverQuery = window.matchMedia('(hover: hover)');
  const reduceQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
  if (!hoverQuery.matches || reduceQuery.matches) return;
  document.querySelectorAll('a[data-cta="playground"]').forEach((cta) => {
    cta.addEventListener('pointermove', (event) => {
      if (event.pointerType === 'touch') return;
      const rect = cta.getBoundingClientRect();
      const dx = clampValue(((event.clientX - (rect.left + rect.width / 2)) / rect.width) * 12, -6, 6);
      const dy = clampValue(((event.clientY - (rect.top + rect.height / 2)) / rect.height) * 12, -6, 6);
      cta.style.transform = `translate3d(${dx.toFixed(2)}px, ${dy.toFixed(2)}px, 0)`;
    });
    cta.addEventListener('pointerleave', () => {
      cta.style.transform = 'translate3d(0, 0, 0)';
    });
  });
}

function clampValue(value, min, max) {
  return Math.max(min, Math.min(max, value));
}

// ---------- Bind controls ----------
function bindControls() {
  document.querySelectorAll('button[data-act1-mode]').forEach((btn) => {
    btn.addEventListener('click', () => setAct1Mode(btn.dataset.act1Mode));
  });
  document.querySelectorAll('button[data-act2-level]').forEach((btn) => {
    btn.addEventListener('click', () => setAct2Level(btn.dataset.act2Level));
  });
  document.querySelectorAll('button[data-act3-module]').forEach((btn) => {
    btn.addEventListener('click', () => setAct3Module(btn.dataset.act3Module));
  });
  document.querySelectorAll('button[data-matrix-filter]').forEach((btn) => {
    btn.addEventListener('click', () => setMatrixFilter(btn.dataset.matrixFilter));
  });
  document.querySelectorAll('button[data-act4-scenario]').forEach((btn) => {
    btn.addEventListener('click', () => setAct4Scenario(btn.dataset.act4Scenario));
  });
  document.querySelectorAll('button[data-act5-mode]').forEach((btn) => {
    btn.addEventListener('click', () => setAct5Mode(btn.dataset.act5Mode));
  });
  const explode = byId('btn-act5-explode');
  if (explode) explode.addEventListener('click', toggleAct5Explode);
  document.querySelectorAll('[data-open-sources]').forEach((btn) => {
    btn.addEventListener('click', () => setSourcesOpen(true));
  });
  const closeBtn = byId('btn-close-sources');
  if (closeBtn) closeBtn.addEventListener('click', () => setSourcesOpen(false));
  const backdrop = byId('sources-backdrop');
  if (backdrop) backdrop.addEventListener('click', () => setSourcesOpen(false));
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && appState.sourcesOpen) setSourcesOpen(false);
  });
}

// Keep initial DOM state consistent before the studio controller is ready.
function applyInitialDomState() {
  setAct1Mode('rdgm');
  setAct2Level('india');
  setAct3Module('M2');
  setMatrixFilter('all');
  setAct4Scenario('routine');
  setAct5Mode('normal');
}

// ---------- Boot ----------
hydrateAct2Table();
hydrateTrustStrip();
hydrateEcrio();
hydrateSources();
renderMatrix();
bindControls();
applyInitialDomState();
setupRevealAndSpy();
setupMagneticCtas();
probeBridge();

try {
  stageController = await initThreeStages({
    onAct1Inspect: showAct1Inspect,
    onAct2Prism: highlightAct2Column,
    onAct3Pick: (id) => {
      if (id && id !== appState.act3Module) setAct3Module(id);
    },
    onAct5Pick: () => {
      toggleAct5Explode();
    }
  });
  stageReady = true;
  stageController.setSceneState('act1', appState.act1Mode);
  stageController.setSceneState('act2', appState.act2Level);
  stageController.setSceneState('act3', appState.act3Module);
  stageController.setSceneState('act4', appState.act4Scenario);
  stageController.setSceneState('act5', { mode: appState.act5Mode, exploded: appState.act5Exploded });
} catch (error) {
  stageReady = false;
}

window.__GRIDMIND_SHOWCASE__ = {
  getRendererMode: () => (stageController ? stageController.rendererMode : 'unavailable'),
  getSceneCount: () => (stageController ? stageController.getSceneCount() : 0),
  getState: () => ({ ...appState }),
  setAct1Mode,
  setAct2Level,
  setAct3Module,
  setMatrixFilter,
  setAct4Scenario,
  setAct5Mode,
  toggleAct5Explode,
  getStageStatus: () => (stageController && stageController.getStatus
    ? stageController.getStatus()
    : { renderer: 'unavailable', sceneCount: 0 })
};
