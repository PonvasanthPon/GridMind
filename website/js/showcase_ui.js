// GRIDMIND × Ecrio Executive Showcase — UI controller.
// Hydrates all audited data views, binds DOM controls bidirectionally to the shared
// Three.js stage manager, manages the accessible Sources drawer, scroll-spy nav,
// and the non-blocking live bridge health probe.

import {
  FOUR_LEVEL_ANALYSIS,
  GRIDMIND_MODULES,
  ENGINEERING_TRUST_BAR,
  COMPETITIVE_MATRIX,
  ECRIO_SYNERGY,
  RDGM_FRONTS,
  CEA_REGULATIONS,
  PRIMARY_SOURCES
} from './showcase_data.js';
import { initThreeStages } from './three_stage.js';

const state = {
  act1Mode: 'rdgm',
  act2Level: 'global',
  act3Module: 'M1',
  matrixFilter: 'all',
  act4Scenario: 'idle',
  act5Mode: 'normal',
  act5Exploded: false,
  sourcesOpen: false,
  renderer: 'initializing'
};

let stageManager = null;

function byId(id) {
  return document.getElementById(id);
}

function setActiveButton(buttons, isActive, activeClass = 'is-active') {
  buttons.forEach((button) => {
    const active = isActive(button);
    button.classList.remove('is-active', 'is-active-fault', 'is-active-ecrio');
    if (active) button.classList.add(activeClass);
    button.setAttribute('aria-pressed', active ? 'true' : 'false');
  });
}

// ---------- Hydration ----------
function hydrateFronts() {
  const grid = byId('rdgm-fronts-grid');
  if (!grid) return;
  grid.textContent = '';
  for (const front of RDGM_FRONTS) {
    const card = document.createElement('article');
    card.className = 'front-card';
    card.dataset.front = front.id;
    const label = document.createElement('div');
    label.className = 'front-label';
    label.textContent = front.title;
    const figure = document.createElement('div');
    figure.className = 'front-figure';
    figure.textContent = front.figure;
    const unit = document.createElement('span');
    unit.className = 'front-unit';
    unit.textContent = front.unit;
    const body = document.createElement('p');
    body.textContent = front.body;
    card.append(label, figure, unit, body);
    grid.appendChild(card);
  }
}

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
      row.label,
      row.rdgmLossInr,
      row.investmentInr,
      row.reductionRange,
      row.savingsInr
    ];
    cells.forEach((value, index) => {
      const td = document.createElement('td');
      if (index > 0) td.className = 'num';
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
}

function hydrateTrustBar() {
  const bar = byId('engineering-trust-bar');
  if (!bar) return;
  bar.textContent = '';
  for (const item of ENGINEERING_TRUST_BAR) {
    const card = document.createElement('div');
    card.className = 'trust-item';
    const value = document.createElement('span');
    value.className = 'trust-value';
    value.textContent = item.value;
    const label = document.createElement('span');
    label.className = 'trust-label';
    label.textContent = item.label;
    card.append(value, label);
    bar.appendChild(card);
  }
}

function capClass(value) {
  if (String(value).startsWith('YES')) return 'cap-badge cap-yes';
  if (String(value) === 'NO') return 'cap-badge cap-no';
  return 'cap-badge cap-partial';
}

function hydrateMatrix() {
  const tbody = byId('matrix-body');
  if (!tbody) return;
  tbody.textContent = '';
  for (const item of COMPETITIVE_MATRIX) {
    const tr = document.createElement('tr');
    tr.dataset.vendor = item.vendor;
    tr.dataset.tier = item.tier;
    if (item.tier === 'gridmind') tr.className = 'matrix-row-gridmind';
    const vendorTd = document.createElement('td');
    const vendorName = document.createElement('span');
    vendorName.textContent = item.vendor;
    const parent = document.createElement('span');
    parent.className = 'vendor-parent';
    parent.textContent = item.parent;
    vendorTd.append(vendorName, parent);
    tr.appendChild(vendorTd);
    for (const key of ['flisr', 'derms', 'pdm', 'voltage', 'ntl']) {
      const td = document.createElement('td');
      const badge = document.createElement('span');
      badge.className = capClass(item[key]);
      badge.textContent = item[key];
      td.appendChild(badge);
      tr.appendChild(td);
    }
    const edgeTd = document.createElement('td');
    edgeTd.className = 'matrix-edge';
    edgeTd.textContent = item.edgeAi;
    tr.appendChild(edgeTd);
    tbody.appendChild(tr);
  }
}

function hydrateReleaseList() {
  const ceaList = byId('cea-requirements');
  if (ceaList) {
    ceaList.textContent = '';
    for (const requirement of CEA_REGULATIONS.requirements) {
      const li = document.createElement('li');
      li.textContent = requirement;
      ceaList.appendChild(li);
    }
  }
  const stack = byId('ecrio-stack-list');
  if (stack) {
    stack.textContent = '';
    for (const item of ECRIO_SYNERGY.stack) {
      const row = document.createElement('div');
      row.className = 'stack-item';
      const name = document.createElement('span');
      name.className = 'stack-name';
      name.textContent = item.name;
      const role = document.createElement('p');
      role.textContent = item.role;
      row.append(name, role);
      stack.appendChild(row);
    }
  }
  const market = byId('ecrio-market-list');
  if (market) {
    market.textContent = '';
    for (const item of ECRIO_SYNERGY.marketDrivers) {
      const row = document.createElement('div');
      row.className = 'market-item';
      const metric = document.createElement('span');
      metric.className = 'market-metric';
      metric.textContent = item.metric;
      const label = document.createElement('span');
      label.className = 'market-label';
      label.textContent = item.label;
      row.append(metric, label);
      market.appendChild(row);
    }
  }
  const models = byId('ecrio-models-grid');
  if (models) {
    models.textContent = '';
    ECRIO_SYNERGY.commercialModels.forEach((model, index) => {
      const card = document.createElement('article');
      card.className = 'model-card';
      const tag = document.createElement('span');
      tag.className = 'model-tag';
      tag.textContent = `Model ${String.fromCharCode(65 + index)}`;
      const title = document.createElement('h3');
      title.textContent = model.title;
      const desc = document.createElement('p');
      desc.textContent = model.desc;
      card.append(tag, title, desc);
      models.appendChild(card);
    });
  }
  const sources = byId('sources-list');
  if (sources) {
    sources.textContent = '';
    for (const source of PRIMARY_SOURCES) {
      const li = document.createElement('li');
      const anchor = document.createElement('a');
      anchor.href = source.url;
      anchor.target = '_blank';
      anchor.rel = 'noopener noreferrer';
      const title = document.createElement('span');
      title.className = 'source-title';
      title.textContent = source.title;
      const url = document.createElement('span');
      url.className = 'source-url';
      url.textContent = source.url;
      anchor.append(title, url);
      li.appendChild(anchor);
      sources.appendChild(li);
    }
  }
}

// ---------- Act 1 ----------
const ACT1_COPY = {
  rdgm: {
    detection: 'Post-Outage Call',
    restoration: '45–120 min (Manual)',
    thermal: 'Asset Burnout',
    hud: '● RDGM · REACTIVE FAILURE',
    hudClass: 'is-fault'
  },
  gridmind: {
    detection: 'Warning: +60 min Pre-Fault',
    restoration: 'SAIDI Saved: 42.38 min/event',
    thermal: 'False Positives: 0 / 4,004',
    hud: '● GRIDMIND · AUTONOMOUS HEALING',
    hudClass: 'is-emerald'
  }
};

function setAct1Mode(mode) {
  const next = mode === 'gridmind' ? 'gridmind' : 'rdgm';
  state.act1Mode = next;
  const copy = ACT1_COPY[next];
  const strip = byId('act1-metrics');
  if (strip) {
    const fields = ['detection', 'restoration', 'thermal'];
    for (const field of fields) {
      const el = strip.querySelector(`[data-act1-metric="${field}"]`);
      if (el) el.textContent = copy[field];
    }
  }
  const buttons = Array.from(document.querySelectorAll('button[data-act1-mode]'));
  setActiveButton(
    buttons,
    (btn) => btn.dataset.act1Mode === next,
    next === 'gridmind' ? 'is-active' : 'is-active-fault'
  );
  const hud = byId('act1-hud-mode');
  if (hud) {
    hud.textContent = copy.hud;
    hud.classList.remove('is-fault', 'is-emerald');
    hud.classList.add(copy.hudClass);
  }
  if (stageManager) stageManager.setAct1Mode(next);
  return next;
}

function showAct1Inspector(payload) {
  const box = byId('act1-inspector');
  if (!box || !payload) return;
  const title = byId('act1-inspector-title');
  const body = byId('act1-inspector-body');
  if (title) title.textContent = payload.title || 'ASSET TELEMETRY';
  if (body) body.textContent = payload.body || '';
  box.hidden = false;
}

// ---------- Act 2 ----------
function setAct2Level(level) {
  const row = FOUR_LEVEL_ANALYSIS.find((item) => item.id === level) || FOUR_LEVEL_ANALYSIS[0];
  state.act2Level = row.id;
  const buttons = Array.from(document.querySelectorAll('button[data-act2-level]'));
  setActiveButton(buttons, (btn) => btn.dataset.act2Level === row.id);
  document.querySelectorAll('#act2-table-body tr[data-act2-row]').forEach((tr) => {
    const selected = tr.dataset.act2Row === row.id;
    tr.classList.toggle('is-selected', selected);
    tr.classList.toggle('is-active', selected);
    tr.setAttribute('aria-selected', selected ? 'true' : 'false');
  });
  const levelEl = byId('act2-hud-level');
  if (levelEl) levelEl.textContent = `${row.label} · ${row.rdgmLossInr}`;
  const lossEl = byId('act2-hud-loss');
  const investEl = byId('act2-hud-invest');
  const savingsEl = byId('act2-hud-savings');
  if (lossEl) lossEl.textContent = row.rdgmLossInr;
  if (investEl) investEl.textContent = row.investmentInr;
  if (savingsEl) savingsEl.textContent = row.savingsInr;
  const insightTitle = byId('act2-insight-title');
  if (insightTitle) insightTitle.textContent = `${row.label} · ${row.reductionRange} modeled reduction`;
  const insight = byId('act2-insight');
  if (insight) insight.textContent = row.rationale;
  const detailLoss = byId('act2-detail-loss');
  if (detailLoss) detailLoss.textContent = `Loss basis: ${row.rdgmLossDetail}`;
  const detailInvest = byId('act2-detail-invest');
  if (detailInvest) detailInvest.textContent = `Investment basis: ${row.investmentDetail}`;
  if (stageManager) stageManager.setAct2Level(row.id);
  return row.id;
}

// ---------- Act 3 ----------
function setAct3Module(id) {
  const mod = GRIDMIND_MODULES.find((item) => item.id === id) || GRIDMIND_MODULES[0];
  state.act3Module = mod.id;
  const buttons = Array.from(document.querySelectorAll('button[data-act3-module]'));
  setActiveButton(buttons, (btn) => btn.dataset.act3Module === mod.id);
  const detail = byId('act3-detail');
  if (detail) {
    detail.textContent = '';
    const topline = document.createElement('div');
    topline.className = 'module-topline';
    const badge = document.createElement('span');
    badge.className = 'module-id';
    badge.textContent = mod.id;
    const onnx = document.createElement('span');
    onnx.className = 'onnx-badge';
    onnx.textContent = mod.onnxVerified ? '● ONNX SHA-256 verified' : '';
    topline.append(badge, onnx);
    const heading = document.createElement('h3');
    heading.textContent = mod.name;
    const headline = document.createElement('p');
    headline.className = 'module-headline';
    headline.textContent = mod.headline;
    const metrics = document.createElement('ul');
    metrics.className = 'module-metrics';
    for (const metric of mod.metrics) {
      const li = document.createElement('li');
      li.textContent = metric;
      metrics.appendChild(li);
    }
    const copy = document.createElement('p');
    copy.className = 'module-copy';
    copy.textContent = mod.detail;
    detail.append(topline, heading, headline, metrics, copy);
  }
  const hud = byId('act3-hud-module');
  if (hud) hud.textContent = `● ${mod.id} · ${mod.name.toUpperCase()}`;
  if (stageManager) stageManager.setAct3Module(mod.id);
  return mod.id;
}

function setMatrixFilter(filter) {
  const valid = ['all', 'incumbent', 'challenger'].includes(filter) ? filter : 'all';
  state.matrixFilter = valid;
  const buttons = Array.from(document.querySelectorAll('button[data-matrix-filter]'));
  setActiveButton(buttons, (btn) => btn.dataset.matrixFilter === valid);
  let visible = 0;
  document.querySelectorAll('#matrix-body tr').forEach((tr) => {
    const show = valid === 'all' || tr.dataset.tier === valid || tr.dataset.tier === 'gridmind';
    tr.hidden = !show;
    if (show) visible += 1;
  });
  const count = byId('matrix-count');
  if (count) {
    const descriptor = valid === 'all'
      ? 'all 10 platforms'
      : valid === 'incumbent'
        ? '5 Tier-1 incumbents + pinned GRIDMIND'
        : '4 AI / Edge challengers + pinned GRIDMIND';
    count.textContent = `Showing ${visible} platforms (${descriptor}) · GRIDMIND pinned.`;
  }
  return valid;
}

// ---------- Act 4 ----------
const ACT4_COPY = {
  routine: {
    hud: '● ROUTINE FAULT · AUTONOMOUS FLISR (21 / 24)',
    hudClass: 'is-emerald',
    log: 'ROUTINE FAULT · Single-Phase Line Fault → OpenDSS AC check passes → 8/8 ONNX + 2.55 ms MILP → Governance Gate emerald → Autonomous FLISR reroute accepted (< 50 ms).',
    logState: 'routine',
    activeClass: 'is-active'
  },
  major: {
    hud: '● MAJOR CONTINGENCY · 422 OPERATOR_APPROVAL_REQUIRED (3 / 24)',
    hudClass: 'is-fault',
    log: 'MAJOR CONTINGENCY · 3PH Bolted Fault / Cascade / Cyclone → Governance Gate locked · 422 OPERATOR_APPROVAL_REQUIRED · queued to Human Operator Approval Queue (3 / 24).',
    logState: 'major',
    activeClass: 'is-active-fault'
  },
  fdi: {
    hud: '● FDI SPOOF REJECTED · 422 FDI_LOCKOUT_ACTIVE',
    hudClass: 'is-fault',
    log: 'FDI CYBER SPOOF · Rejected at M5 integrity shield before OpenDSS or breaker access · 422 FDI_LOCKOUT_ACTIVE · auto_disconnect: false · proprietary_sdk_used: false.',
    logState: 'fdi',
    activeClass: 'is-active-fault'
  }
};

function triggerAct4Scenario(type) {
  const next = ['routine', 'major', 'fdi'].includes(type) ? type : 'routine';
  state.act4Scenario = next;
  const copy = ACT4_COPY[next];
  const buttons = Array.from(document.querySelectorAll('button[data-act4-scenario]'));
  buttons.forEach((btn) => {
    const active = btn.dataset.act4Scenario === next;
    btn.classList.remove('is-active', 'is-active-fault', 'is-active-ecrio');
    if (active) btn.classList.add(copy.activeClass);
    btn.setAttribute('aria-pressed', active ? 'true' : 'false');
  });
  const hud = byId('act4-hud-mode');
  if (hud) {
    hud.textContent = copy.hud;
    hud.classList.remove('is-fault', 'is-emerald');
    hud.classList.add(copy.hudClass);
  }
  const log = byId('act4-status-log');
  if (log) {
    log.textContent = copy.log;
    log.dataset.state = copy.logState;
  }
  if (stageManager) stageManager.triggerAct4Scenario(next);
  return next;
}

// ---------- Act 5 ----------
const ACT5_COPY = {
  normal: {
    hud: '● NORMAL · EDGE + CLOUD SYNC',
    hudClass: 'is-cyan',
    log: 'Normal Mode · Edge + Cloud Sync · 2.55 ms local ONNX inference · iota-e Alert Engine armed · supervisory WAN link healthy.',
    logState: 'routine',
    activeClass: 'is-active'
  },
  wan_cut: {
    hud: '● WAN OFFLINE · LOCAL ONNX ACTIVE',
    hudClass: 'is-fault',
    log: 'WAN OFFLINE · Local ONNX Active · iota-e Connectivity Resilience keeps GRIDMIND running 100% locally at the substation with zero interruption.',
    logState: 'major',
    activeClass: 'is-active-fault'
  },
  mcptt_major: {
    hud: '● MAJOR FAULT · 3GPP MCPTT APPROVAL LOOP',
    hudClass: 'is-cyan',
    log: 'MAJOR FAULT (3 / 24) · 3GPP MCPTT approval loop active · iota-e Alert Engine → iota-dm / iota-dg 2-way operator confirmation → local emerald switching command with full audit log.',
    logState: 'ecrio',
    activeClass: 'is-active-ecrio'
  }
};

function setAct5Mode(mode) {
  const next = ['normal', 'wan_cut', 'mcptt_major'].includes(mode) ? mode : 'normal';
  state.act5Mode = next;
  const copy = ACT5_COPY[next];
  const buttons = Array.from(document.querySelectorAll('button[data-act5-mode]'));
  buttons.forEach((btn) => {
    const active = btn.dataset.act5Mode === next;
    btn.classList.remove('is-active', 'is-active-fault', 'is-active-ecrio');
    if (active) btn.classList.add(copy.activeClass);
    btn.setAttribute('aria-pressed', active ? 'true' : 'false');
  });
  const hud = byId('act5-hud-mode');
  if (hud) {
    hud.textContent = copy.hud;
    hud.classList.remove('is-fault', 'is-cyan', 'is-emerald');
    hud.classList.add(copy.hudClass);
  }
  const telemetry = byId('act5-telemetry');
  if (telemetry) {
    telemetry.textContent = copy.log;
    telemetry.dataset.state = copy.logState;
  }
  if (stageManager) stageManager.setAct5Mode(next);
  return next;
}

function toggleAct5Explode() {
  let exploded;
  if (stageManager) {
    exploded = stageManager.toggleAct5Explode();
  } else {
    exploded = !state.act5Exploded;
  }
  state.act5Exploded = Boolean(exploded);
  const button = byId('btn-act5-explode');
  if (button) {
    button.setAttribute('aria-pressed', state.act5Exploded ? 'true' : 'false');
    button.textContent = state.act5Exploded ? 'Assemble Edge Stack' : 'Explode / Assemble Edge Stack';
  }
  const stage = byId('stage-act5');
  if (stage) stage.classList.toggle('is-exploded', state.act5Exploded);
  return state.act5Exploded;
}

// ---------- Sources drawer ----------
function setSourcesOpen(open) {
  const drawer = byId('sources-drawer');
  if (!drawer) return;
  state.sourcesOpen = open;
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

// ---------- Live bridge probe (non-blocking, zero console errors) ----------
async function probeBridge() {
  const badge = byId('bridge-health-badge');
  if (!badge) return;
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), 4000);
  try {
    const response = await fetch('https://gridmind-uoi6.onrender.com/healthz', {
      mode: 'cors',
      cache: 'no-store',
      signal: controller.signal
    });
    if (response.ok) {
      badge.dataset.state = 'online';
      badge.textContent = '● ONNX Cloud Bridge Online';
    } else {
      badge.dataset.state = 'wake';
      badge.textContent = '● Cloud Bridge Ready (Wake on Demand)';
    }
  } catch (error) {
    badge.dataset.state = 'wake';
    badge.textContent = '● Cloud Bridge Ready (Wake on Demand)';
  } finally {
    window.clearTimeout(timer);
  }
}

// ---------- Scroll spy ----------
function setupScrollSpy() {
  const links = Array.from(document.querySelectorAll('#top-nav a[data-nav-link]'));
  const linkById = new Map(links.map((link) => [link.dataset.navLink, link]));
  const sections = Array.from(document.querySelectorAll('main > section[id]'));
  const activate = (id) => {
    linkById.forEach((link, key) => {
      const active = key === id;
      link.classList.toggle('is-active', active);
      if (active) link.setAttribute('aria-current', 'location');
      else link.removeAttribute('aria-current');
    });
  };
  if ('IntersectionObserver' in window) {
    const observer = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting) activate(entry.target.id);
      }
    }, { rootMargin: '-35% 0px -55% 0px', threshold: 0 });
    sections.forEach((section) => observer.observe(section));
  }
}

// ---------- Bind DOM controls ----------
function bindControls() {
  document.querySelectorAll('button[data-act1-mode]').forEach((button) => {
    button.addEventListener('click', () => setAct1Mode(button.dataset.act1Mode));
  });
  document.querySelectorAll('button[data-act2-level]').forEach((button) => {
    button.addEventListener('click', () => setAct2Level(button.dataset.act2Level));
  });
  document.querySelectorAll('button[data-act3-module]').forEach((button) => {
    button.addEventListener('click', () => setAct3Module(button.dataset.act3Module));
  });
  document.querySelectorAll('button[data-matrix-filter]').forEach((button) => {
    button.addEventListener('click', () => setMatrixFilter(button.dataset.matrixFilter));
  });
  document.querySelectorAll('button[data-act4-scenario]').forEach((button) => {
    button.addEventListener('click', () => triggerAct4Scenario(button.dataset.act4Scenario));
  });
  document.querySelectorAll('button[data-act5-mode]').forEach((button) => {
    button.addEventListener('click', () => setAct5Mode(button.dataset.act5Mode));
  });
  const explodeBtn = byId('btn-act5-explode');
  if (explodeBtn) explodeBtn.addEventListener('click', toggleAct5Explode);

  const closeInspector = byId('btn-close-act1-inspector');
  if (closeInspector) {
    closeInspector.addEventListener('click', () => {
      const box = byId('act1-inspector');
      if (box) box.hidden = true;
    });
  }

  document.querySelectorAll('[data-stage-control]').forEach((button) => {
    button.addEventListener('click', () => {
      if (!stageManager) return;
      stageManager.zoomStage(button.dataset.stage, button.dataset.stageControl);
    });
  });

  document.querySelectorAll('[data-open-sources]').forEach((button) => {
    button.addEventListener('click', () => setSourcesOpen(true));
  });
  const closeSources = byId('btn-close-sources');
  if (closeSources) closeSources.addEventListener('click', () => setSourcesOpen(false));
  document.querySelectorAll('[data-close-drawer]').forEach((el) => {
    el.addEventListener('click', () => setSourcesOpen(false));
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && state.sourcesOpen) setSourcesOpen(false);
  });
}

async function init() {
  hydrateFronts();
  hydrateAct2Table();
  hydrateTrustBar();
  hydrateMatrix();
  hydrateReleaseList();
  bindControls();
  setupScrollSpy();

  // Initial DOM state sync (before 3D manager is ready).
  setAct1Mode('rdgm');
  setAct2Level('global');
  setAct3Module('M1');
  setMatrixFilter('all');
  setAct5Mode('normal');

  probeBridge();

  try {
    stageManager = await initThreeStages({
      onAct1Inspect: showAct1Inspector,
      onAct3Pick: (id) => {
        if (id && id !== state.act3Module) setAct3Module(id);
      }
    });
    state.renderer = stageManager.rendererType || (stageManager.getStatus ? stageManager.getStatus().renderer : 'unknown');
    // Ensure scene controllers match the current UI state.
    stageManager.setAct1Mode(state.act1Mode);
    stageManager.setAct2Level(state.act2Level);
    stageManager.setAct3Module(state.act3Module);
    stageManager.setAct5Mode(state.act5Mode);
    if (state.act5Exploded) stageManager.toggleAct5Explode();
  } catch (error) {
    stageManager = null;
    state.renderer = 'unavailable';
  }

  window.__GRIDMIND_SHOWCASE__ = {
    getStageStatus: () => (stageManager && stageManager.getStatus
      ? stageManager.getStatus()
      : { renderer: state.renderer, initialized: false, allInitialized: false, sceneCount: 0, contexts: 0, scenes: {} }),
    getState: () => ({ ...state }),
    setAct1Mode,
    setAct2Level,
    setAct3Module,
    setMatrixFilter,
    triggerAct4Scenario,
    setAct5Mode,
    toggleAct5Explode
  };
}

init();
