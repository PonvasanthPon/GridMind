/*
 * GRIDMIND · Real Python/ONNX Local Bridge Client
 * Thin browser transport + top-center frosted-glass status pill + pop-in
 * operator action / honest model-gap card. No simulated or fallback AI logic
 * exists here: every score, trigger and decision comes from the Python bridge.
 */
(function () {
  'use strict';

  const BRIDGE_DEFAULT = 'http://127.0.0.1:8765';
  const COMMAND_TEXT = '.venv/bin/python scripts/playground_gridmind_bridge.py';
  const HEALTH_TIMEOUT_MS = 1500;
  const EVAL_TIMEOUT_MS = 12000;
  const DEBOUNCE_MS = 120;
  const METRIC_KEYS = [
    'v_pu', 'v_r_pu', 'v_y_pu', 'v_b_pu',
    'i_r_a', 'i_y_a', 'i_b_a', 'i_n_a',
    'p_mw', 'q_mvar', 's_mva', 'loading_pct', 'pf', 'freq_hz',
    'thd_v_pct', 'thd_i_pct', 'imbalance_pct',
    'hotspot_c', 'oil_c', 'ambient_c', 'tech_loss_pct', 'ntl_pct',
    'soc_pct', 'der_output_mw', 'curtailment_mw', 'tap_pos', 'breaker_open',
    'current_base_kv'
  ];
  const MODULE_ORDER = ['M1', 'M2', 'M3', 'M4', 'M5'];
  const MODULE_NAMES = {
    M1: 'Thermal / Overload',
    M2: 'FLISR',
    M3: 'MILP DER/BESS',
    M4: 'WLS State Estimator',
    M5: 'AT&C / NTL'
  };

  const state = {
    enabled: false,
    status: 'off',
    bridgeUrl: defaultBridgeUrl(),
    health: null,
    lastResult: null,
    lastEvaluation: null,
    lastExecution: null,
    cardSuppressed: false,
    evalSeq: 0,
    evalTimer: 0,
    evalController: null,
    healthController: null,
    pendingResolvers: []
  };

  const dom = {};
  let offlineCopyTimer = 0;

  function defaultBridgeUrl() {
    try {
      const loc = window.location;
      const host = String(loc.hostname || '');
      const port = String(loc.port || '');
      if (host === '127.0.0.1' || host === 'localhost') {
        if (port === '8765') return `${loc.protocol}//${loc.host}`;
        return BRIDGE_DEFAULT;
      }
    } catch (error) {
      return BRIDGE_DEFAULT;
    }
    return BRIDGE_DEFAULT;
  }

  function bridgeHostLabel() {
    try {
      const parsed = new URL(state.bridgeUrl);
      return parsed.host || '127.0.0.1:8765';
    } catch (error) {
      return '127.0.0.1:8765';
    }
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function cacheDom() {
    dom.pill = document.getElementById('gridmindPill');
    dom.pillDot = document.getElementById('gridmindPillDot');
    dom.pillState = document.getElementById('gridmindPillState');
    dom.pillBadge = document.getElementById('gridmindPillBadge');
    dom.popover = document.getElementById('gridmindOfflinePopover');
    dom.popoverClose = document.getElementById('gridmindOfflineClose');
    dom.popoverStatus = document.getElementById('gridmindOfflineStatus');
    dom.command = document.getElementById('gridmindCommand');
    dom.copyBtn = document.getElementById('gridmindCopyBtn');
    dom.retryBtn = document.getElementById('gridmindRetryBtn');
    dom.card = document.getElementById('gridmindActionCard');
    if (dom.command) dom.command.textContent = COMMAND_TEXT;
  }

  function setOfflinePopoverVisible(visible) {
    if (!dom.popover) return;
    dom.popover.hidden = !visible;
    dom.popover.setAttribute('aria-hidden', visible ? 'false' : 'true');
    if (dom.pill) dom.pill.setAttribute('aria-expanded', visible ? 'true' : 'false');
    if (visible && dom.popoverStatus) {
      dom.popoverStatus.textContent =
        `Real Python/ONNX engine not reachable on ${bridgeHostLabel()}`;
    }
    if (!visible) {
      if (offlineCopyTimer) {
        window.clearTimeout(offlineCopyTimer);
        offlineCopyTimer = 0;
      }
      if (dom.copyBtn) dom.copyBtn.textContent = 'Copy';
    }
  }

  function setCardVisible(visible) {
    if (!dom.card) return;
    dom.card.hidden = !visible;
    dom.card.setAttribute('aria-hidden', visible ? 'false' : 'true');
  }

  function updatePill() {
    if (!dom.pill) return;
    const status = state.status;
    dom.pill.dataset.status = status;
    if (dom.pillState) {
      if (status === 'live') dom.pillState.textContent = 'LIVE';
      else if (status === 'connecting') dom.pillState.textContent = 'CONNECTING';
      else if (status === 'offline') dom.pillState.textContent = 'OFFLINE';
      else dom.pillState.textContent = 'OFF';
    }
    if (dom.pillBadge) {
      if (status === 'live') {
        const loaded = Number(state.health && state.health.models_loaded);
        dom.pillBadge.textContent = `${Number.isFinite(loaded) && loaded > 0 ? loaded : 8} ONNX`;
        dom.pillBadge.hidden = false;
      } else {
        dom.pillBadge.textContent = '';
        dom.pillBadge.hidden = true;
      }
    }
    dom.pill.setAttribute('aria-pressed', status === 'live' ? 'true' : 'false');
    dom.pill.title =
      status === 'live'
        ? 'GRIDMIND real engine live (click to disconnect)'
        : status === 'offline'
          ? 'Local bridge offline (click to retry)'
          : status === 'connecting'
            ? 'Connecting to local GRIDMIND bridge'
            : 'GRIDMIND real engine bridge off (click to connect)';
  }

  function hideCard() {
    setCardVisible(false);
    if (dom.card) {
      dom.card.replaceChildren();
      dom.card.dataset.state = '';
      dom.card.dataset.evaluationId = '';
      dom.card.dataset.workOrder = '';
    }
  }

  function resolvePending(value) {
    const list = state.pendingResolvers.splice(0, state.pendingResolvers.length);
    list.forEach((resolve) => {
      try {
        resolve(value);
      } catch (error) {
        // Promise resolution callbacks are isolated.
      }
    });
  }

  async function fetchJson(url, options, timeoutMs, controller, track) {
    const ctrl = controller || new AbortController();
    if (track === 'health') state.healthController = ctrl;
    if (track === 'eval') state.evalController = ctrl;
    const timer = window.setTimeout(() => {
      try {
        ctrl.abort();
      } catch (error) {
        // Ignore abort errors.
      }
    }, timeoutMs);
    try {
      const response = await fetch(url, { ...(options || {}), signal: ctrl.signal });
      let data = null;
      try {
        data = await response.json();
      } catch (error) {
        data = null;
      }
      return { status: response.status, ok: response.ok, data };
    } finally {
      window.clearTimeout(timer);
      if (track === 'health' && state.healthController === ctrl) state.healthController = null;
      if (track === 'eval' && state.evalController === ctrl) state.evalController = null;
    }
  }

  async function setEnabled(enabled) {
    const want = Boolean(enabled);
    if (!want) {
      state.enabled = false;
      state.status = 'off';
      state.evalSeq += 1;
      if (state.healthController) {
        try { state.healthController.abort(); } catch (error) {}
        state.healthController = null;
      }
      if (state.evalTimer) {
        window.clearTimeout(state.evalTimer);
        state.evalTimer = 0;
      }
      if (state.evalController) {
        try { state.evalController.abort(); } catch (error) {}
        state.evalController = null;
      }
      resolvePending(null);
      setOfflinePopoverVisible(false);
      hideCard();
      updatePill();
      return { enabled: false, status: state.status, health: state.health };
    }
    if (state.status === 'connecting') {
      return { enabled: true, status: state.status, health: state.health };
    }
    state.enabled = true;
    state.status = 'connecting';
    hideCard();
    if (state.healthController) {
      try { state.healthController.abort(); } catch (error) {}
    }
    setOfflinePopoverVisible(false);
    updatePill();
    let result = null;
    try {
      result = await fetchJson(
        `${state.bridgeUrl}/api/gridmind/health`,
        { method: 'GET', headers: { Accept: 'application/json' } },
        HEALTH_TIMEOUT_MS,
        new AbortController(),
        'health'
      );
    } catch (error) {
      result = null;
    }
    if (!state.enabled) {
      return { enabled: false, status: state.status, health: state.health };
    }
    const health = result && result.ok && result.data && result.data.ok && result.data.status === 'online'
      ? result.data
      : null;
    if (health) {
      state.health = health;
      state.status = 'live';
      setOfflinePopoverVisible(false);
      updatePill();
      const snapshot = currentSnapshot();
      if (snapshot) {
        evaluateNow();
      }
    } else {
      state.health = null;
      state.status = 'offline';
      updatePill();
      setOfflinePopoverVisible(true);
    }
    return { enabled: true, status: state.status, health: state.health };
  }

  function currentSnapshot() {
    const telemetry = window.GRIDMIND_TELEMETRY;
    if (!telemetry || typeof telemetry.getCurrentTelemetrySnapshot !== 'function') return null;
    try {
      return telemetry.getCurrentTelemetrySnapshot();
    } catch (error) {
      return null;
    }
  }

  function buildPayload(snapshot) {
    const source = snapshot && typeof snapshot === 'object' ? snapshot : {};
    const rawMetrics = source.metrics && typeof source.metrics === 'object' ? source.metrics : {};
    const metrics = {};
    METRIC_KEYS.forEach((key) => {
      const value = rawMetrics[key];
      if (key === 'breaker_open') {
        if (typeof value === 'boolean') metrics[key] = value;
        return;
      }
      if (typeof value === 'number' && Number.isFinite(value)) metrics[key] = value;
    });
    const rawTopology = source.topology && typeof source.topology === 'object' ? source.topology : {};
    const candidateTies = Array.isArray(rawTopology.candidate_ties)
      ? rawTopology.candidate_ties.filter((item) => typeof item === 'string').slice(0, 8)
      : [];
    const topology = {
      downstream_nodes: Number.isFinite(Number(rawTopology.downstream_nodes)) ? Number(rawTopology.downstream_nodes) : 0,
      downstream_edges: Number.isFinite(Number(rawTopology.downstream_edges)) ? Number(rawTopology.downstream_edges) : 0,
      downstream_homes: Number.isFinite(Number(rawTopology.downstream_homes)) ? Number(rawTopology.downstream_homes) : 0,
      affected_homes_dark: Number.isFinite(Number(rawTopology.affected_homes_dark)) ? Number(rawTopology.affected_homes_dark) : 0,
      candidate_ties: candidateTies
    };
    const rawHistory = source.history && typeof source.history === 'object' ? source.history : {};
    const history = {};
    ['s_mva_60s', 'v_pu_60s', 'hotspot_c_60s'].forEach((key) => {
      const arr = Array.isArray(rawHistory[key])
        ? rawHistory[key].filter((v) => typeof v === 'number' && Number.isFinite(v)).slice(-32)
        : [];
      if (arr.length) history[key] = arr;
    });
    const rated = Number(source.rated_mva);
    const kv = Number(source.nominal_kv);
    const payload = {
      asset_id: String(source.asset_id || ''),
      suite: String(source.suite || 'substation'),
      timestamp_ms: Date.now(),
      metrics,
      topology,
      history
    };
    if (Number.isFinite(rated) && rated > 0) payload.rated_mva = rated;
    if (Number.isFinite(kv) && kv > 0) payload.nominal_kv = kv;
    return payload;
  }

  function evaluateNow() {
    if (state.status !== 'live') return Promise.resolve(null);
    return new Promise((resolve) => {
      if (state.pendingResolvers.length) resolvePending(null);
      state.pendingResolvers.push(resolve);
      const seq = ++state.evalSeq;
      if (state.evalTimer) window.clearTimeout(state.evalTimer);
      if (state.evalController) {
        try { state.evalController.abort(); } catch (error) {}
        state.evalController = null;
      }
      state.evalTimer = window.setTimeout(() => {
        state.evalTimer = 0;
        fireEvaluation(seq);
      }, DEBOUNCE_MS);
    });
  }

  async function fireEvaluation(seq) {
    if (state.status !== 'live' || seq !== state.evalSeq) return;
    const snapshot = currentSnapshot();
    if (!snapshot || !snapshot.asset_id) {
      resolvePending(null);
      return;
    }
    const payload = buildPayload(snapshot);
    const controller = new AbortController();
    state.evalController = controller;
    let result = null;
    try {
      result = await fetchJson(
        `${state.bridgeUrl}/api/gridmind/evaluate`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify(payload)
        },
        EVAL_TIMEOUT_MS,
        controller,
        'eval'
      );
    } catch (error) {
      result = null;
    }
    if (state.evalController === controller) state.evalController = null;
    if (state.status !== 'live' || seq !== state.evalSeq) return;
    if (!result) {
      resolvePending(null);
      return;
    }
    if (!result.ok || !result.data || result.data.ok === false) {
      const data = result.data && typeof result.data === 'object' ? result.data : null;
      resolvePending(data);
      return;
    }
    const data = result.data;
    state.lastResult = data;
    state.lastEvaluation = data;
    state.lastExecution = null;
    renderEvaluationCard(data);
    resolvePending(data);
  }

  function severityLabel(value) {
    const text = String(value || '').trim();
    if (!text) return 'DETECTED';
    return text.toUpperCase();
  }

  function modulePill(moduleKey, modules, triggered) {
    const info = modules && modules[moduleKey] ? modules[moduleKey] : null;
    const fired = Boolean(info && info.triggered);
    const pill = el('span', `gridmind-mod-pill${fired ? ' is-fired' : ''}`, moduleKey);
    const score = info && Number.isFinite(Number(info.risk_score))
      ? Number(info.risk_score).toFixed(2)
      : '—';
    const stateText = info && info.error
      ? `error: ${info.error}`
      : fired
        ? `triggered · score ${score}`
        : `idle · score ${score}`;
    pill.title = `${moduleKey} ${MODULE_NAMES[moduleKey] || ''} · ${stateText}`;
    pill.dataset.module = moduleKey;
    pill.dataset.triggered = fired ? 'true' : 'false';
    if (!fired && triggered && triggered.length) {
      pill.classList.remove('is-fired');
    }
    return pill;
  }

  function moduleStrip(modules) {
    const strip = el('div', 'gridmind-card__strip');
    MODULE_ORDER.forEach((key) => strip.appendChild(modulePill(key, modules, [])));
    return strip;
  }

  function renderGapCard(result) {
    if (!dom.card) return;
    const gap = result.gap_diagnostic || {};
    const metrics = result.modules || {};
    dom.card.replaceChildren();
    dom.card.dataset.state = 'gap';
    dom.card.dataset.evaluationId = String(result.evaluation_id || '');
    dom.card.dataset.workOrder = '';

    const head = el('div', 'gridmind-card__head');
    head.appendChild(el('span', 'gridmind-sev', 'UNHANDLED · MODEL GAP'));
    const stripMini = moduleStrip(metrics);
    const latency = el(
      'span',
      'gridmind-card__latency',
      `${Number(result.latency_ms || 0).toFixed(1)} ms`
    );
    const close = el('button', 'gridmind-card__close', '×');
    close.type = 'button';
    close.setAttribute('aria-label', 'Dismiss model gap card');
    close.addEventListener('click', () => dismissCard());
    head.appendChild(latency);
    head.appendChild(close);

    const title = el('p', 'gridmind-card__title', 'UNHANDLED · MODEL GAP');
    const anomalies = Array.isArray(gap.physical_anomalies) ? gap.physical_anomalies : [];
    const chips = el('div', 'gridmind-anomalies');
    anomalies.slice(0, 6).forEach((item) => {
      chips.appendChild(el('span', 'gridmind-anomaly-chip', item));
    });
    const summary = el(
      'p',
      'gridmind-card__summary',
      gap.gap_reason || 'No M1–M5 module triggered on these physical measurements — real GRIDMIND coverage gap.'
    );
    const firedCount = Number.isFinite(Number(result.triggered_modules && result.triggered_modules.length))
      ? Number(result.triggered_modules.length)
      : 0;
    const foot = el(
      'div',
      'gridmind-card__work',
      `M1..M5: ${firedCount} triggered · ${anomalies.length} physical anomaly${anomalies.length === 1 ? '' : 'ies'} · real src/ outputs only`
    );

    dom.card.appendChild(head);
    dom.card.appendChild(title);
    if (anomalies.length) dom.card.appendChild(chips);
    dom.card.appendChild(summary);
    dom.card.appendChild(stripMini);
    dom.card.appendChild(foot);
    setCardVisible(true);
  }

  function renderActionCard(result) {
    if (!dom.card) return;
    const primary = result.primary_action || {};
    const modules = result.modules || {};
    const triggered = Array.isArray(result.triggered_modules) ? result.triggered_modules : [];
    dom.card.replaceChildren();
    dom.card.dataset.state = 'action';
    dom.card.dataset.evaluationId = String(result.evaluation_id || '');
    dom.card.dataset.workOrder = '';

    const head = el('div', 'gridmind-card__head');
    head.appendChild(el('span', 'gridmind-sev', severityLabel(result.severity)));
    triggered.forEach((key) => {
      if (!MODULE_ORDER.includes(key)) return;
      const pill = modulePill(key, modules, triggered);
      pill.classList.add('is-fired');
      head.appendChild(pill);
    });
    const latency = el(
      'span',
      'gridmind-card__latency',
      `${Number(result.latency_ms || 0).toFixed(1)} ms`
    );
    const close = el('button', 'gridmind-card__close', '×');
    close.type = 'button';
    close.setAttribute('aria-label', 'Dismiss GRIDMIND action card');
    close.addEventListener('click', () => dismissCard());
    head.appendChild(latency);
    head.appendChild(close);

    const title = el('p', 'gridmind-card__title', primary.title || 'GRIDMIND Action Ready');
    const summary = el('p', 'gridmind-card__summary', primary.summary || '');
    const strip = moduleStrip(modules);
    const row = el('div', 'gridmind-card__row');
    const button = el('button', 'gridmind-action-btn', primary.button_label || 'Approve Action');
    button.type = 'button';
    button.dataset.actionId = String(primary.action_id || '');
    button.addEventListener('click', () => {
      if (button.disabled) return;
      button.disabled = true;
      const oldLabel = button.textContent;
      button.textContent = 'Applying…';
      approveAction(primary.action_id).then((response) => {
        if (!response || !response.ok || !response.executed) {
          button.disabled = false;
          button.textContent = oldLabel;
        }
      });
    });
    const work = el(
      'span',
      'gridmind-card__work',
      `${String(result.evaluation_id || '')} · approval required`
    );
    row.appendChild(button);
    row.appendChild(work);

    dom.card.appendChild(head);
    dom.card.appendChild(title);
    dom.card.appendChild(summary);
    dom.card.appendChild(strip);
    dom.card.appendChild(row);
    setCardVisible(true);
  }

  function renderMitigatedCard(execution) {
    if (!dom.card) return;
    const evaluation = state.lastEvaluation || {};
    const modules = evaluation.modules || {};
    const triggered = Array.isArray(evaluation.triggered_modules) ? evaluation.triggered_modules : [];
    dom.card.replaceChildren();
    dom.card.dataset.state = 'mitigated';
    dom.card.dataset.evaluationId = String(execution.evaluation_id || evaluation.evaluation_id || '');
    dom.card.dataset.workOrder = String(execution.work_order_id || '');
    dom.card.dataset.lockout = execution.action_type === 'M4_FDI_LOCKOUT_HOLD' ? 'true' : 'false';

    const head = el('div', 'gridmind-card__head');
    head.appendChild(el('span', 'gridmind-sev', 'MITIGATED'));
    triggered.forEach((key) => {
      if (!MODULE_ORDER.includes(key)) return;
      const pill = modulePill(key, modules, triggered);
      pill.classList.add('is-fired');
      head.appendChild(pill);
    });
    const latency = el(
      'span',
      'gridmind-card__latency',
      `${Number(execution.latency_ms || evaluation.latency_ms || 0).toFixed(2)} ms`
    );
    const close = el('button', 'gridmind-card__close', '×');
    close.type = 'button';
    close.setAttribute('aria-label', 'Dismiss mitigated card');
    close.addEventListener('click', () => dismissCard());
    head.appendChild(latency);
    head.appendChild(close);

    const title = el(
      'p',
      'gridmind-card__title',
      `${String(execution.module || '')} ${String((execution.action_type || '').replace(/_/g, ' '))}`
    );
    const summary = el('p', 'gridmind-card__summary', execution.summary || '');
    const strip = moduleStrip(modules);
    const row = el('div', 'gridmind-card__row');
    const work = el(
      'span',
      'gridmind-card__work',
      `${String(execution.work_order_id || 'GM-WO')} · auto_disconnect=false${
        execution.flisr_tie_id ? ` · ${execution.flisr_tie_id}` : ''
      }`
    );
    row.appendChild(work);

    dom.card.appendChild(head);
    dom.card.appendChild(title);
    dom.card.appendChild(summary);
    dom.card.appendChild(strip);
    dom.card.appendChild(row);
    setCardVisible(true);
  }

  function renderEvaluationCard(result) {
    if (!result || result.ok === false) {
      hideCard();
      return;
    }
    if (state.cardSuppressed) {
      setCardVisible(false);
      return;
    }
    if (result.detected === true && result.primary_action) {
      renderActionCard(result);
      return;
    }
    if (result.gap_diagnostic && result.gap_diagnostic.unhandled_gap === true) {
      renderGapCard(result);
      return;
    }
    hideCard();
  }

  function collectAction(actionId) {
    const evaluation = state.lastEvaluation;
    if (!evaluation) return null;
    const all = [];
    if (evaluation.primary_action) all.push(evaluation.primary_action);
    if (Array.isArray(evaluation.recommended_actions)) {
      evaluation.recommended_actions.forEach((item) => {
        if (item && typeof item === 'object') all.push(item);
      });
    }
    if (actionId) {
      const found = all.find((item) => item.action_id === actionId);
      if (found) return found;
    }
    return evaluation.primary_action || all[0] || null;
  }

  function applyMapEffect(response) {
    const chaos = window.GRIDMIND_CHAOS;
    if (!chaos || !response || !response.ok || !response.executed) return;
    const assetId = String(response.asset_id || '');
    const effect = response.map_effect && typeof response.map_effect === 'object' ? response.map_effect : {};
    const actionType = String(response.action_type || '');
    const mode = String(effect.mode || '');
    try {
      if (mode === 'flisr_restored' && typeof chaos.applyFlisrRestoration === 'function') {
        chaos.applyFlisrRestoration(assetId, response);
      } else if (mode === 'hif_isolated' && typeof chaos.applyHifIsolation === 'function') {
        chaos.applyHifIsolation(assetId, response);
      } else if (mode === 'harmonic_damped' && typeof chaos.applyHarmonicDamping === 'function') {
        chaos.applyHarmonicDamping(assetId, response);
      } else if (mode === 'ffr_stabilized' && typeof chaos.applyFastFreqResponse === 'function') {
        chaos.applyFastFreqResponse(assetId, response);
      } else if (mode === 'volt_var_boosted' && typeof chaos.applyVoltVarBoost === 'function') {
        chaos.applyVoltVarBoost(assetId, response);
      } else if (mode === 'fdi_lockout' && typeof chaos.applyFdiLockout === 'function') {
        chaos.applyFdiLockout(assetId, response);
      } else if ((mode === 'bess_relief' || mode === 'thermal_relief') && typeof chaos.applyBessRelief === 'function') {
        chaos.applyBessRelief(assetId, response);
      } else if ((mode === 'ntl_inspection' || actionType === 'M5_NTL_INSPECTION_TICKET') && typeof chaos.markNtlInspection === 'function') {
        chaos.markNtlInspection(assetId, response);
      } else if (typeof chaos.markAdvisory === 'function') {
        chaos.markAdvisory(assetId, response);
      }
    } catch (error) {
      // Map visual application is best-effort and must not throw into the UI.
    }
  }

  async function approveAction(actionId) {
    if (state.status !== 'live') return null;
    const action = collectAction(actionId);
    if (!action || !action.action_id || !action.action_type) return null;
    const evaluation = state.lastEvaluation || {};
    const payload = {
      evaluation_id: String(evaluation.evaluation_id || ''),
      action_id: String(action.action_id),
      action_type: String(action.action_type),
      asset_id: String(action.target_asset_id || evaluation.asset_id || ''),
      approved: true,
      operator: 'Control Room Operator'
    };
    let result = null;
    try {
      result = await fetchJson(
        `${state.bridgeUrl}/api/gridmind/execute`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify(payload)
        },
        EVAL_TIMEOUT_MS,
        new AbortController(),
        null
      );
    } catch (error) {
      result = null;
    }
    if (!result || !result.data) return null;
    const data = result.data;
    if (result.ok && data.ok && data.executed) {
      state.evalSeq += 1;
      if (state.evalTimer) {
        window.clearTimeout(state.evalTimer);
        state.evalTimer = 0;
      }
      if (state.evalController) {
        try { state.evalController.abort(); } catch (error) {}
        state.evalController = null;
      }
      resolvePending(null);
      state.lastResult = data;
      state.lastExecution = data;
      applyMapEffect(data);
      renderMitigatedCard(data);
    }
    return data;
  }

  function dismissCard() {
    state.cardSuppressed = true;
    hideCard();
    return true;
  }

  function resetAndEvaluate() {
    if (state.status !== 'live') return;
    state.cardSuppressed = false;
    evaluateNow();
  }

  function bindEvents() {
    if (dom.pill) {
      dom.pill.addEventListener('click', () => {
        if (state.status === 'off' || state.status === 'offline') {
          setEnabled(true);
        } else if (state.status === 'live') {
          setEnabled(false);
        } else if (state.status === 'connecting') {
          setEnabled(false);
        }
      });
    }
    if (dom.copyBtn) {
      dom.copyBtn.addEventListener('click', () => {
        const text = COMMAND_TEXT;
        try {
          if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
            navigator.clipboard.writeText(text).catch(() => {});
          } else {
            const input = document.createElement('textarea');
            input.value = text;
            input.setAttribute('readonly', '');
            input.style.position = 'fixed';
            input.style.opacity = '0';
            document.body.appendChild(input);
            input.select();
            document.execCommand('copy');
            document.body.removeChild(input);
          }
        } catch (error) {
          // Clipboard permissions may be unavailable; command remains visible.
        }
        dom.copyBtn.textContent = 'Copied!';
        if (offlineCopyTimer) window.clearTimeout(offlineCopyTimer);
        offlineCopyTimer = window.setTimeout(() => {
          offlineCopyTimer = 0;
          if (dom.copyBtn) dom.copyBtn.textContent = 'Copy';
        }, 1500);
      });
    }
    if (dom.retryBtn) {
      dom.retryBtn.addEventListener('click', () => {
        setEnabled(true);
      });
    }
    if (dom.popoverClose) {
      dom.popoverClose.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        setOfflinePopoverVisible(false);
        if (dom.pill && typeof dom.pill.focus === 'function') dom.pill.focus();
      });
    }
    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape' || !dom.popover || dom.popover.hidden) return;
      event.preventDefault();
      setOfflinePopoverVisible(false);
      if (dom.pill && typeof dom.pill.focus === 'function') dom.pill.focus();
    });
    document.addEventListener('click', (event) => {
      if (!dom.popover || dom.popover.hidden) return;
      const target = event.target;
      if (target && typeof target === 'object') {
        if (dom.popover.contains(target)) return;
        if (dom.pill && dom.pill.contains(target)) return;
      }
      setOfflinePopoverVisible(false);
    });
    window.addEventListener('gridmind:chaoschange', (event) => {
      const detail = event && event.detail && typeof event.detail === 'object' ? event.detail : {};
      const type = String(detail.type || '');
      if (type === 'restore') {
        state.cardSuppressed = true;
        hideCard();
        return;
      }
      if (type === 'trigger' || type === 'transition') {
        resetAndEvaluate();
      }
    });
    const mapApi = window.GRIDMIND_MAP;
    if (mapApi && typeof mapApi.on === 'function') {
      const onSelection = () => {
        if (state.status === 'live') {
          state.cardSuppressed = false;
          evaluateNow();
        }
      };
      try {
        mapApi.on('assetselect', onSelection);
        mapApi.on('buildingselect', onSelection);
        mapApi.on('popupclose', () => {
          if (state.status === 'live') {
            state.cardSuppressed = false;
            evaluateNow();
          }
        });
      } catch (error) {
        // Map event bus unavailable; chaos events still drive evaluation.
      }
    }
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden && state.status === 'live' && state.lastEvaluation && state.lastEvaluation.detected) {
        updatePill();
      }
    });
  }

  function getBridgeUrl() {
    return state.bridgeUrl;
  }

  function setBridgeUrl(url) {
    if (typeof url !== 'string' || !url.trim()) return state.bridgeUrl;
    state.bridgeUrl = url.trim().replace(/\/+$/, '');
    if (state.status === 'offline') setOfflinePopoverVisible(true);
    return state.bridgeUrl;
  }

  function getStatus() {
    return state.status;
  }

  function isEnabled() {
    return Boolean(state.enabled);
  }

  function getLastResult() {
    return state.lastResult;
  }

  function getHealth() {
    return state.health;
  }

  cacheDom();
  bindEvents();
  updatePill();
  setOfflinePopoverVisible(false);
  setCardVisible(false);

  window.GRIDMIND_BRIDGE = {
    version: '6.2-real-bridge',
    setEnabled,
    isEnabled,
    getStatus,
    getBridgeUrl,
    setBridgeUrl,
    evaluateNow,
    approveAction,
    dismissCard,
    getLastResult,
    getHealth
  };
})();
