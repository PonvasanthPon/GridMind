/*
 * GRIDMIND · Real Python/ONNX Bridge Client + Morphing Dynamic Island
 * Thin browser transport over the real Python/ONNX bridge. Every score,
 * trigger, execution mode, work order and map effect originates in Python.
 * No simulated or fallback AI logic exists in this file.
 */
(function () {
  'use strict';

  const LOCAL_BRIDGE_URL = 'http://127.0.0.1:8765';
  const CLOUD_BRIDGE_URL = "https://gridmind-uoi6.onrender.com";
  const COMMAND_TEXT = '.venv/bin/python scripts/playground_gridmind_bridge.py';
  const LOCAL_HEALTH_TIMEOUT_MS = 900;
  const CLOUD_HEALTH_TIMEOUT_MS = 65000;
  const EVAL_TIMEOUT_MS = 12000;
  const DEBOUNCE_MS = 120;
  const QUERY_BRIDGE_STORAGE_KEY = 'gridmind.bridge.query';
  const CUSTOM_BRIDGE_STORAGE_KEY = 'gridmind.bridge.custom';
  const DEFAULT_CLOUD_PLACEHOLDER = 'https://your-space.hf.space';
  const ALERT_BEAT_MS = 450;
  const VIGNETTE_MS = 2400;
  const CITY_POLL_MS = 2200;
  const MAX_BATCH_ASSETS = 32;
  const TIMING_FLISR = [0, 700, 1400, 2050];
  const TIMING_M2_OTHER = [0, 700, 1400, 2050];
  const TIMING_AUTONOMOUS = [0, 450, 900, 1400];
  const FLISR_TELEMETRY_RAMP_MS = 500;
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
    bridgeUrl: LOCAL_BRIDGE_URL,
    cloudUrl: '',
    overrideUrl: '',
    health: null,
    lastResult: null,
    lastEvaluation: null,
    lastExecution: null,
    lastBatchResult: null,
    cardSuppressed: false,
    evalSeq: 0,
    connectSeq: 0,
    evalTimer: 0,
    evalController: null,
    healthController: null,
    execController: null,
    cityPollTimer: 0,
    pendingResolvers: [],
    muted: false,
    audioCtx: null,
    audioUnlocked: false,
    islandState: 'off',
    phase: 'IDLE',
    tone: 'neutral',
    islandExpanded: false,
    alert: null,
    activeStatus: null,
    detailsOpen: false,
    autoTimer: 0,
    timelineToken: 0,
    timelineTimers: [],
    timelineState: null,
    vignetteTimer: 0,
    autoQueue: [],
    autoActive: null,
    autoSweep: { active: false, total: 0, done: 0, healed: 0 },
    majorQueue: [],
    majorIndex: 0,
    heldAssetIds: new Set(),
    mitigatedAssets: new Map(),
    majorRenderSig: '',
    majorPendingAlarm: false,
    majorBatch: null
  };

  const dom = {};
  let offlineCopyTimer = 0;

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function normalizeBridgeUrl(raw) {
    if (typeof raw !== 'string') return '';
    const trimmed = raw.trim();
    if (!/^https?:\/\/[^\s]+$/i.test(trimmed)) return '';
    try {
      const parsed = new URL(trimmed);
      if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return '';
      if (!parsed.hostname) return '';
    } catch (error) {
      return '';
    }
    return trimmed.replace(/\/+$/, '');
  }

  function storageArea(kind) {
    try {
      return kind === 'session' ? window.sessionStorage : window.localStorage;
    } catch (error) {
      return null;
    }
  }

  function readStorageValue(area, key) {
    try {
      return area ? area.getItem(key) : null;
    } catch (error) {
      return null;
    }
  }

  function writeStorageValue(area, key, value) {
    try {
      if (area) area.setItem(key, value);
    } catch (error) {
      // Storage can be unavailable in privacy-restricted contexts.
    }
  }

  function captureQueryBridgeUrl() {
    let raw = '';
    try {
      const params = new URLSearchParams(window.location.search || '');
      raw = params.get('bridge') || '';
    } catch (error) {
      raw = '';
    }
    if (raw) {
      const normalized = normalizeBridgeUrl(raw);
      if (normalized) {
        writeStorageValue(storageArea('session'), QUERY_BRIDGE_STORAGE_KEY, normalized);
        return normalized;
      }
    }
    return normalizeBridgeUrl(
      readStorageValue(storageArea('session'), QUERY_BRIDGE_STORAGE_KEY) || ''
    );
  }

  function readCustomBridgeUrl() {
    return normalizeBridgeUrl(
      readStorageValue(storageArea('local'), CUSTOM_BRIDGE_STORAGE_KEY) || ''
    );
  }

  function resolveInitialBridgeUrl() {
    const queryUrl = captureQueryBridgeUrl();
    if (queryUrl) return queryUrl;
    const customUrl = readCustomBridgeUrl();
    if (customUrl) return customUrl;
    return LOCAL_BRIDGE_URL;
  }

  function isLocalBridgeUrl(url) {
    try {
      const parsed = new URL(url);
      return (
        parsed.hostname === '127.0.0.1' ||
        parsed.hostname === 'localhost' ||
        parsed.hostname === '::1' ||
        parsed.hostname === '[::1]'
      );
    } catch (error) {
      return false;
    }
  }

  function timeoutForBridgeUrl(url, forceCloud) {
    if (forceCloud) return CLOUD_HEALTH_TIMEOUT_MS;
    return isLocalBridgeUrl(url) ? LOCAL_HEALTH_TIMEOUT_MS : CLOUD_HEALTH_TIMEOUT_MS;
  }

  function bridgeHostLabel() {
    try {
      const parsed = new URL(state.bridgeUrl);
      return parsed.host || '127.0.0.1:8765';
    } catch (error) {
      return '127.0.0.1:8765';
    }
  }

  function cacheDom() {
    dom.island = document.getElementById('gridmindIsland');
    dom.islandBody = document.getElementById('gridmindIslandBody');
    dom.islandInner = document.getElementById('gridmindIslandInner');
    dom.pill = document.getElementById('gridmindPill');
    dom.pillDot = document.getElementById('gridmindPillDot');
    dom.pillBrand = document.getElementById('gridmindPillBrand');
    dom.pillState = document.getElementById('gridmindPillState');
    dom.pillBadge = document.getElementById('gridmindPillBadge');
    dom.pillActive = document.getElementById('gridmindPillActive');
    dom.audioBtn = document.getElementById('gridmindAudioBtn');
    dom.expandBtn = document.getElementById('gridmindIslandExpand');
    dom.popover = document.getElementById('gridmindOfflinePopover');
    dom.popoverClose = document.getElementById('gridmindOfflineClose');
    dom.popoverStatus = document.getElementById('gridmindOfflineStatus');
    dom.command = document.getElementById('gridmindCommand');
    dom.copyBtn = document.getElementById('gridmindCopyBtn');
    dom.retryBtn = document.getElementById('gridmindRetryBtn');
    dom.bridgeInput = document.getElementById('gridmindBridgeUrlInput');
    dom.connectBtn = document.getElementById('gridmindConnectBtn');
    dom.vignette = document.getElementById('gridmindAlertVignette');
    if (dom.command) dom.command.textContent = COMMAND_TEXT;
    if (dom.bridgeInput) {
      const savedCustom = readCustomBridgeUrl();
      if (savedCustom) dom.bridgeInput.value = savedCustom;
    }
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Web Audio · audible synthesized SCADA alert suite (no external files)
  // ───────────────────────────────────────────────────────────────────────────
  let audioGestureListenersInstalled = false;

  function audioConstructor() {
    return window.AudioContext || window.webkitAudioContext || null;
  }

  function ensureAudioContext() {
    const Ctor = audioConstructor();
    if (!Ctor) return null;
    if (!state.audioCtx) {
      try {
        state.audioCtx = new Ctor();
      } catch (error) {
        state.audioCtx = null;
        return null;
      }
    }
    const ctx = state.audioCtx;
    if (ctx && ctx.state === 'suspended' && typeof ctx.resume === 'function') {
      try {
        const resumed = ctx.resume();
        if (resumed && typeof resumed.catch === 'function') resumed.catch(() => {});
      } catch (error) {
        // Autoplay policy can keep the context suspended; stay silent.
      }
    }
    return ctx;
  }

  function unlockAudio() {
    state.audioUnlocked = true;
    return ensureAudioContext();
  }

  function installAudioGestureUnlock() {
    if (audioGestureListenersInstalled) return;
    audioGestureListenersInstalled = true;
    const unlockHandler = () => {
      unlockAudio();
    };
    try {
      document.addEventListener('pointerdown', unlockHandler, { capture: true, passive: true });
      document.addEventListener('keydown', unlockHandler, { capture: true, passive: true });
    } catch (error) {
      document.addEventListener('pointerdown', unlockHandler, true);
      document.addEventListener('keydown', unlockHandler, true);
    }
  }

  function scheduleTone(ctx, frequency, delaySeconds, durationSeconds, peak, type, options) {
    if (state.muted) return false;
    const opts = options && typeof options === 'object' ? options : {};
    try {
      const start = ctx.currentTime + Math.max(0, delaySeconds);
      const safePeak = Math.max(0.0001, Math.min(1, Number(peak) || 0));
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = type || 'sine';
      osc.frequency.setValueAtTime(Math.max(40, frequency), start);
      gain.gain.setValueAtTime(0.0001, start);
      gain.gain.exponentialRampToValueAtTime(safePeak, start + 0.015);
      gain.gain.exponentialRampToValueAtTime(0.0001, start + Math.max(0.03, durationSeconds));
      osc.connect(gain);
      if (opts.lowpass && typeof ctx.createBiquadFilter === 'function') {
        const filter = ctx.createBiquadFilter();
        filter.type = 'lowpass';
        filter.frequency.setValueAtTime(Math.max(200, Number(opts.lowpass) || 2400), start);
        if (filter.Q && typeof filter.Q.setValueAtTime === 'function') {
          filter.Q.setValueAtTime(Number(opts.q) || 0.7, start);
        }
        gain.connect(filter);
        filter.connect(ctx.destination);
      } else {
        gain.connect(ctx.destination);
      }
      osc.start(start);
      osc.stop(start + Math.max(0.05, durationSeconds) + 0.035);
      if (opts.harmonic) {
        const harmonic = ctx.createOscillator();
        const harmonicGain = ctx.createGain();
        harmonic.type = 'sine';
        harmonic.frequency.setValueAtTime(Math.max(40, frequency * 2), start);
        const harmonicPeak = Math.max(0.0001, safePeak * (Number(opts.harmonic) || 0.18));
        harmonicGain.gain.setValueAtTime(0.0001, start);
        harmonicGain.gain.exponentialRampToValueAtTime(harmonicPeak, start + 0.015);
        harmonicGain.gain.exponentialRampToValueAtTime(0.0001, start + Math.max(0.03, durationSeconds));
        harmonic.connect(harmonicGain);
        harmonicGain.connect(ctx.destination);
        harmonic.start(start);
        harmonic.stop(start + Math.max(0.05, durationSeconds) + 0.035);
      }
      return true;
    } catch (error) {
      // Audio is strictly best-effort; it must never break the control room UI.
      return false;
    }
  }

  function playTone(frequency, delaySeconds, durationSeconds, peak, type, options) {
    if (state.muted || !state.audioUnlocked) return Promise.resolve(false);
    const ctx = ensureAudioContext();
    if (!ctx) return Promise.resolve(false);
    const schedule = () => {
      if (state.muted || !state.audioUnlocked) return false;
      return scheduleTone(ctx, frequency, delaySeconds, durationSeconds, peak, type, options);
    };
    if (ctx.state === 'suspended' && typeof ctx.resume === 'function') {
      try {
        const resumed = ctx.resume();
        if (resumed && typeof resumed.then === 'function') {
          return resumed.then(() => schedule(), () => false).catch(() => false);
        }
      } catch (error) {
        return Promise.resolve(false);
      }
    }
    try {
      return Promise.resolve(schedule());
    } catch (error) {
      return Promise.resolve(false);
    }
  }

  function playCriticalAlert() {
    // Urgent 3-pulse SCADA alarm · triangle · peak 0.24.
    playTone(880, 0.0, 0.13, 0.24, 'triangle');
    playTone(660, 0.16, 0.13, 0.24, 'triangle');
    playTone(880, 0.32, 0.18, 0.24, 'triangle');
  }

  function playCyberFdiAlert() {
    // Sharp security double-chirp · filtered sawtooth · peak 0.22.
    playTone(1046, 0.0, 0.1, 0.22, 'sawtooth', { lowpass: 2800, q: 0.7 });
    playTone(784, 0.13, 0.1, 0.22, 'sawtooth', { lowpass: 2400, q: 0.7 });
    playTone(1046, 0.26, 0.14, 0.22, 'sawtooth', { lowpass: 2800, q: 0.7 });
  }

  function playWarningAlert() {
    // Crisp 2-tone warning · sine with soft harmonic · peak 0.20.
    playTone(740, 0.0, 0.12, 0.2, 'sine', { harmonic: 0.18 });
    playTone(587, 0.16, 0.16, 0.2, 'sine', { harmonic: 0.18 });
  }

  function playAlertSound(action) {
    if (state.muted || !state.audioUnlocked) return;
    const type = String(action && action.action_type ? action.action_type : '');
    if (type === 'M4_FDI_LOCKOUT_HOLD') {
      playCyberFdiAlert();
      return;
    }
    playCriticalAlert();
  }

  function playSuccessSound() {
    // Warm rising confirmation triad · peak 0.18.
    playTone(523.25, 0.0, 0.14, 0.18, 'sine');
    playTone(659.25, 0.15, 0.14, 0.18, 'sine');
    playTone(783.99, 0.3, 0.22, 0.18, 'sine');
  }

  function playUnmuteTick() {
    playTone(660, 0.0, 0.1, 0.16, 'sine');
  }

  function playTestChime() {
    playTone(660, 0.0, 0.1, 0.2, 'sine');
    playTone(880, 0.12, 0.12, 0.2, 'sine');
    playTone(1046, 0.26, 0.16, 0.2, 'sine');
  }

  function testAudio() {
    unlockAudio();
    if (!state.muted) playTestChime();
    return new Promise((resolve) => {
      window.setTimeout(() => {
        resolve({
          ok: Boolean(state.audioCtx) && !state.muted,
          muted: state.muted,
          state: state.audioCtx ? state.audioCtx.state : 'unavailable'
        });
      }, 140);
    });
  }

  function updateAudioButton() {
    if (!dom.audioBtn) return;
    dom.audioBtn.classList.toggle('is-muted', state.muted);
    dom.audioBtn.dataset.muted = state.muted ? 'true' : 'false';
    dom.audioBtn.setAttribute('aria-pressed', state.muted ? 'true' : 'false');
    dom.audioBtn.setAttribute('aria-label', state.muted ? 'Unmute GRIDMIND alert audio' : 'Mute GRIDMIND alert audio');
    dom.audioBtn.title = state.muted ? 'Unmute alert audio' : 'Mute alert audio';
  }

  function setMuted(muted) {
    state.muted = Boolean(muted);
    if (state.muted) {
      if (state.audioCtx && state.audioCtx.state === 'running' && typeof state.audioCtx.suspend === 'function') {
        try {
          const p = state.audioCtx.suspend();
          if (p && typeof p.catch === 'function') p.catch(() => {});
        } catch (error) {
          // Ignore suspend errors.
        }
      }
    } else {
      unlockAudio();
    }
    updateAudioButton();
    return state.muted;
  }

  function isMuted() {
    return state.muted;
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Offline popover
  // ───────────────────────────────────────────────────────────────────────────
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

  // ───────────────────────────────────────────────────────────────────────────
  // Island shell · header, states, tone, vignette
  // ───────────────────────────────────────────────────────────────────────────
  function updateIslandHeader() {
    if (dom.island) {
      dom.island.dataset.status = state.status;
      dom.island.dataset.state = state.islandState;
      dom.island.dataset.phase = state.phase;
      dom.island.dataset.tone = state.tone || 'neutral';
      dom.island.dataset.expanded = state.islandExpanded ? 'true' : 'false';
      const mode = (
        state.timelineState && state.timelineState.action && state.timelineState.action.execution_mode
      ) || (
        state.alert && state.alert.action && state.alert.action.execution_mode
      ) || (
        state.activeStatus && state.activeStatus.action && state.activeStatus.action.execution_mode
      ) || '';
      dom.island.dataset.mode = String(mode || '');
    }
    if (dom.pill) {
      dom.pill.dataset.status = state.status;
      const status = state.status;
      if (dom.pillState) {
        if (status === 'live') dom.pillState.textContent = 'LIVE';
        else if (status === 'connecting') dom.pillState.textContent = 'CONNECTING';
        else if (status === 'waking') dom.pillState.textContent = 'WAKING...';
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
      const enabled = Boolean(state.enabled);
      dom.pill.setAttribute('aria-pressed', enabled ? 'true' : 'false');
      dom.pill.setAttribute('aria-label', enabled ? 'Turn GRIDMIND off' : 'Turn GRIDMIND on');
      dom.pill.title = enabled
        ? 'Click to turn GRIDMIND OFF'
        : 'Click to turn GRIDMIND ON';
    }

    const activeMode = Boolean(state.activeStatus) && state.islandState === 'active_mitigation';
    if (activeMode && state.activeStatus) {
      if (dom.pillBrand) dom.pillBrand.hidden = false;
      if (dom.pillState) dom.pillState.hidden = false;
      if (dom.pillBadge) dom.pillBadge.hidden = state.status !== 'live';
      if (dom.pillActive) {
        dom.pillActive.hidden = false;
        dom.pillActive.textContent = state.activeStatus.label;
        dom.pillActive.title = 'Toggle work order details';
      }
      if (dom.expandBtn) {
        dom.expandBtn.hidden = false;
        dom.expandBtn.setAttribute('aria-expanded', state.islandExpanded ? 'true' : 'false');
        dom.expandBtn.dataset.expanded = state.islandExpanded ? 'true' : 'false';
      }
    } else {
      if (dom.pillBrand) dom.pillBrand.hidden = false;
      if (dom.pillState) dom.pillState.hidden = false;
      if (dom.pillBadge) dom.pillBadge.hidden = state.status !== 'live';
      if (dom.pillActive) {
        dom.pillActive.hidden = true;
        dom.pillActive.textContent = '';
        dom.pillActive.title = '';
      }
      if (dom.expandBtn) {
        dom.expandBtn.hidden = true;
        dom.expandBtn.setAttribute('aria-expanded', 'false');
        dom.expandBtn.dataset.expanded = 'false';
      }
    }
    updateAudioButton();
  }

  function clearBodyContent() {
    if (dom.islandInner) dom.islandInner.replaceChildren();
  }

  function setBodyContent(node) {
    if (!dom.islandInner) return;
    if (node) dom.islandInner.replaceChildren(node);
    else dom.islandInner.replaceChildren();
  }

  function flushIslandLayout() {
    if (!dom.island) return;
    // Start CSS transitions now (also keeps first layout measurement in
    // headless / background tabs from reading the pre-transition geometry).
    void dom.island.offsetHeight;
  }

  function setExpanded(expanded) {
    state.islandExpanded = Boolean(expanded);
    updateIslandHeader();
    flushIslandLayout();
  }

  function pulseVignette(tone) {
    if (!dom.vignette || state.status !== 'live') return;
    if (state.vignetteTimer) {
      window.clearTimeout(state.vignetteTimer);
      state.vignetteTimer = 0;
    }
    dom.vignette.classList.remove('is-active', 'is-critical', 'is-warning');
    // Force a style flush so the pulse restarts for every new destroyer event.
    void dom.vignette.offsetWidth;
    dom.vignette.classList.add('is-active', tone === 'warning' ? 'is-warning' : 'is-critical');
    state.vignetteTimer = window.setTimeout(() => {
      state.vignetteTimer = 0;
      if (!dom.vignette) return;
      dom.vignette.classList.remove('is-active', 'is-critical', 'is-warning');
    }, VIGNETTE_MS + 120);
  }

  function clearVignette() {
    if (state.vignetteTimer) {
      window.clearTimeout(state.vignetteTimer);
      state.vignetteTimer = 0;
    }
    if (dom.vignette) dom.vignette.classList.remove('is-active', 'is-critical', 'is-warning');
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Bridge health / connect logic
  // ───────────────────────────────────────────────────────────────────────────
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

  function bridgeHealthOk(result) {
    return Boolean(
      result &&
      result.ok &&
      result.data &&
      result.data.ok &&
      result.data.status === 'online'
    );
  }

  async function probeBridgeHealth(url, timeoutMs, seq) {
    if (state.healthController) {
      try { state.healthController.abort(); } catch (error) {}
      state.healthController = null;
    }
    let result = null;
    try {
      result = await fetchJson(
        `${url}/api/gridmind/health`,
        { method: 'GET', headers: { Accept: 'application/json' } },
        timeoutMs,
        new AbortController(),
        'health'
      );
    } catch (error) {
      result = null;
    }
    if (!state.enabled || seq !== state.connectSeq) {
      return { stale: true, health: null };
    }
    return {
      stale: false,
      health: bridgeHealthOk(result) ? result.data : null
    };
  }

  function startCityPolling() {
    stopCityPolling();
    state.cityPollTimer = window.setInterval(() => {
      if (state.status !== 'live' || document.hidden) return;
      evaluateNow();
    }, CITY_POLL_MS);
  }

  function stopCityPolling() {
    if (state.cityPollTimer) {
      window.clearInterval(state.cityPollTimer);
      state.cityPollTimer = 0;
    }
  }

  function markLive(url, health) {
    state.bridgeUrl = url;
    state.health = health;
    state.status = 'live';
    state.islandState = state.activeStatus ? 'active_mitigation' : 'idle';
    state.phase = state.activeStatus ? 'ACTIVE_MITIGATION_PILL' : 'IDLE';
    state.tone = state.activeStatus ? 'emerald' : 'neutral';
    setOfflinePopoverVisible(false);
    updateIslandHeader();
    startCityPolling();
    evaluateNow();
  }

  function clearTimelineTimers() {
    state.timelineTimers.forEach((id) => {
      window.clearTimeout(id);
    });
    state.timelineTimers = [];
  }

  function clearAutoTimer() {
    if (state.autoTimer) {
      window.clearTimeout(state.autoTimer);
      state.autoTimer = 0;
    }
  }

  function cancelActiveWork(options) {
    const opts = options || {};
    state.timelineToken += 1;
    clearAutoTimer();
    clearTimelineTimers();
    state.timelineState = null;
    state.alert = null;
    if (opts.clearActive) state.activeStatus = null;
    if (opts.collapse !== false) {
      state.islandExpanded = false;
      state.detailsOpen = false;
      clearBodyContent();
    }
  }

  function resetToCompactForStatus() {
    if (state.status === 'live') {
      if (state.activeStatus) {
        state.islandState = 'active_mitigation';
        state.phase = 'ACTIVE_MITIGATION_PILL';
        state.tone = 'emerald';
      } else {
        state.islandState = 'idle';
        state.phase = 'IDLE';
        state.tone = 'neutral';
      }
    } else if (state.status === 'waking') {
      state.islandState = 'waking';
      state.phase = 'WAKING';
      state.tone = 'neutral';
    } else if (state.status === 'connecting') {
      state.islandState = 'connecting';
      state.phase = 'CONNECTING';
      state.tone = 'neutral';
    } else if (state.status === 'offline') {
      state.islandState = 'offline';
      state.phase = 'OFFLINE';
      state.tone = 'neutral';
    } else {
      state.islandState = 'idle';
      state.phase = 'IDLE';
      state.tone = 'neutral';
    }
    state.islandExpanded = false;
    state.detailsOpen = false;
    clearBodyContent();
    updateIslandHeader();
    flushIslandLayout();
  }

  function abortInFlightController(controller) {
    if (!controller) return;
    try { controller.abort(); } catch (error) {}
  }

  async function setEnabled(enabled) {
    const want = Boolean(enabled);
    if (!want) {
      stopCityPolling();
      state.enabled = false;
      state.connectSeq += 1;
      state.evalSeq += 1;
      state.status = 'off';
      state.health = null;
      state.lastResult = null;
      state.lastEvaluation = null;
      state.lastExecution = null;
      state.lastBatchResult = null;
      state.cardSuppressed = false;
      state.majorQueue = [];
      state.majorIndex = 0;
      state.autoQueue = [];
      state.autoActive = null;
      state.autoSweep = { active: false, total: 0, done: 0, healed: 0 };
      state.heldAssetIds.clear();
      state.mitigatedAssets.clear();
      state.majorBatch = null;
      state.majorRenderSig = '';
      state.majorPendingAlarm = false;
      state.activeStatus = null;
      state.detailsOpen = false;
      state.islandExpanded = false;
      state.islandState = 'idle';
      state.phase = 'IDLE';
      state.tone = 'neutral';

      cancelActiveWork({ clearActive: true, collapse: true });
      clearAutoTimer();
      clearTimelineTimers();
      if (state.evalTimer) {
        window.clearTimeout(state.evalTimer);
        state.evalTimer = 0;
      }
      if (offlineCopyTimer) {
        window.clearTimeout(offlineCopyTimer);
        offlineCopyTimer = 0;
      }
      if (dom.copyBtn) dom.copyBtn.textContent = 'Copy';

      abortInFlightController(state.healthController);
      state.healthController = null;
      abortInFlightController(state.evalController);
      state.evalController = null;
      abortInFlightController(state.execController);
      state.execController = null;
      resolvePending(null);

      setOfflinePopoverVisible(false);
      clearVignette();
      clearBodyContent();
      updateIslandHeader();
      flushIslandLayout();
      return { enabled: false, status: state.status, health: state.health };
    }
    if (state.status === 'connecting' || state.status === 'waking') {
      return { enabled: true, status: state.status, health: state.health };
    }
    stopCityPolling();
    state.enabled = true;
    const seq = ++state.connectSeq;
    state.status = 'connecting';
    clearVignette();
    cancelActiveWork({ clearActive: true });
    resetToCompactForStatus();
    if (state.healthController) {
      try { state.healthController.abort(); } catch (error) {}
      state.healthController = null;
    }
    setOfflinePopoverVisible(false);

    const queryUrl = captureQueryBridgeUrl();
    const customUrl = readCustomBridgeUrl();
    let firstUrl = LOCAL_BRIDGE_URL;
    let allowCloudFallback = false;
    if (state.overrideUrl) {
      firstUrl = state.overrideUrl;
      allowCloudFallback = isLocalBridgeUrl(firstUrl) && Boolean(state.cloudUrl);
    } else if (queryUrl) {
      firstUrl = queryUrl;
    } else if (customUrl) {
      firstUrl = customUrl;
    } else {
      firstUrl = LOCAL_BRIDGE_URL;
      allowCloudFallback = Boolean(state.cloudUrl);
    }

    let probe = await probeBridgeHealth(
      firstUrl,
      timeoutForBridgeUrl(firstUrl, false),
      seq
    );
    if (probe.stale) {
      return { enabled: state.enabled, status: state.status, health: state.health };
    }
    let activeUrl = firstUrl;
    if (!probe.health && allowCloudFallback) {
      state.status = 'waking';
      state.islandState = 'waking';
      state.phase = 'WAKING';
      updateIslandHeader();
      activeUrl = state.cloudUrl;
      probe = await probeBridgeHealth(activeUrl, CLOUD_HEALTH_TIMEOUT_MS, seq);
      if (probe.stale) {
        return { enabled: state.enabled, status: state.status, health: state.health };
      }
    }
    if (probe.health) {
      markLive(activeUrl, probe.health);
    } else {
      state.bridgeUrl = activeUrl;
      state.enabled = false;
      state.health = null;
      state.status = 'offline';
      state.islandState = 'offline';
      state.phase = 'OFFLINE';
      state.tone = 'neutral';
      state.islandExpanded = false;
      updateIslandHeader();
      setOfflinePopoverVisible(true);
    }
    return { enabled: true, status: state.status, health: state.health };
  }

  async function connectCustomBridge(rawUrl) {
    const normalized = normalizeBridgeUrl(rawUrl);
    if (!normalized) {
      if (dom.bridgeInput) {
        dom.bridgeInput.setAttribute('aria-invalid', 'true');
        if (typeof dom.bridgeInput.focus === 'function') dom.bridgeInput.focus();
      }
      if (dom.popoverStatus) {
        dom.popoverStatus.textContent = 'Enter a valid http(s):// bridge URL';
      }
      return null;
    }
    if (dom.bridgeInput) dom.bridgeInput.removeAttribute('aria-invalid');
    writeStorageValue(storageArea('local'), CUSTOM_BRIDGE_STORAGE_KEY, normalized);
    state.overrideUrl = '';
    stopCityPolling();
    state.enabled = true;
    const seq = ++state.connectSeq;
    state.status = 'connecting';
    state.health = null;
    setOfflinePopoverVisible(false);
    clearVignette();
    cancelActiveWork({ clearActive: true });
    resetToCompactForStatus();
    if (dom.connectBtn) {
      dom.connectBtn.disabled = true;
      dom.connectBtn.textContent = 'Connecting…';
    }
    const probe = await probeBridgeHealth(
      normalized,
      timeoutForBridgeUrl(normalized, false),
      seq
    );
    if (dom.connectBtn) {
      dom.connectBtn.disabled = false;
      dom.connectBtn.textContent = 'Connect';
    }
    if (probe.stale) return null;
    if (probe.health) {
      if (dom.bridgeInput) dom.bridgeInput.value = normalized;
      markLive(normalized, probe.health);
      return probe.health;
    }
    state.bridgeUrl = normalized;
    state.enabled = false;
    state.health = null;
    state.status = 'offline';
    state.islandState = 'offline';
    state.phase = 'OFFLINE';
    updateIslandHeader();
    setOfflinePopoverVisible(true);
    if (dom.popoverStatus) {
      dom.popoverStatus.textContent = `Bridge not reachable on ${bridgeHostLabel()}`;
    }
    return null;
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Telemetry payload / evaluation
  // ───────────────────────────────────────────────────────────────────────────
  function currentSnapshot() {
    const telemetry = window.GRIDMIND_TELEMETRY;
    if (!telemetry || typeof telemetry.getCurrentTelemetrySnapshot !== 'function') return null;
    try {
      return telemetry.getCurrentTelemetrySnapshot();
    } catch (error) {
      return null;
    }
  }

  function assetMetaFromSnapshot(snapshot) {
    const source = snapshot && typeof snapshot === 'object' ? snapshot : {};
    const rawAsset = source.asset && typeof source.asset === 'object' ? source.asset : {};
    const id = String(source.asset_id || rawAsset.id || '');
    const suite = String(source.suite || rawAsset.suite || 'substation');
    const meta = {
      id,
      name: String(rawAsset.name || id || 'Grid Asset'),
      type: String(rawAsset.type || suite || 'asset'),
      tier: rawAsset.tier !== undefined && rawAsset.tier !== null ? String(rawAsset.tier) : ''
    };
    if (rawAsset.suite) meta.suite = String(rawAsset.suite);
    return meta;
  }

  function buildBatchItem(snapshot) {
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
      downstream_nodes: Number.isFinite(Number(rawTopology.downstream_nodes))
        ? Number(rawTopology.downstream_nodes)
        : 0,
      downstream_edges: Number.isFinite(Number(rawTopology.downstream_edges))
        ? Number(rawTopology.downstream_edges)
        : 0,
      downstream_homes: Number.isFinite(Number(rawTopology.downstream_homes))
        ? Number(rawTopology.downstream_homes)
        : 0,
      affected_nodes: Number.isFinite(Number(rawTopology.affected_nodes))
        ? Number(rawTopology.affected_nodes)
        : 0,
      affected_homes_dark: Number.isFinite(Number(rawTopology.affected_homes_dark))
        ? Number(rawTopology.affected_homes_dark)
        : 0,
      candidate_ties: candidateTies
    };
    const rawHistory = source.history && typeof source.history === 'object' ? source.history : {};
    const history = {};
    ['s_mva_60s', 'v_pu_60s', 'hotspot_c_60s'].forEach((key) => {
      const arr = Array.isArray(rawHistory[key])
        ? rawHistory[key].filter((value) => typeof value === 'number' && Number.isFinite(value)).slice(-32)
        : [];
      if (arr.length) history[key] = arr;
    });
    const asset = assetMetaFromSnapshot(source);
    const suite = String(source.suite || asset.type || 'substation');
    const item = {
      asset,
      suite,
      timestamp_ms: Date.now(),
      metrics,
      topology,
      history
    };
    const rated = Number(source.rated_mva);
    const kv = Number(source.nominal_kv);
    if (Number.isFinite(rated) && rated > 0) item.rated_mva = rated;
    if (Number.isFinite(kv) && kv > 0) item.nominal_kv = kv;
    return item;
  }

  function singlePayloadFromItem(item) {
    const source = item && typeof item === 'object' ? item : {};
    const asset = source.asset && typeof source.asset === 'object' ? source.asset : {};
    const payload = {
      asset_id: String(asset.id || ''),
      suite: String(source.suite || asset.suite || asset.type || 'substation'),
      timestamp_ms: Number.isFinite(Number(source.timestamp_ms)) ? Number(source.timestamp_ms) : Date.now(),
      metrics: source.metrics || {},
      topology: source.topology || {},
      history: source.history || {}
    };
    if (Number.isFinite(Number(source.rated_mva)) && Number(source.rated_mva) > 0) {
      payload.rated_mva = Number(source.rated_mva);
    }
    if (Number.isFinite(Number(source.nominal_kv)) && Number(source.nominal_kv) > 0) {
      payload.nominal_kv = Number(source.nominal_kv);
    }
    return payload;
  }

  function buildPayload(snapshot) {
    return singlePayloadFromItem(buildBatchItem(snapshot));
  }

  function chaosMitigationForAsset(assetId) {
    const id = String(assetId || '');
    if (!id) return null;
    const chaos = window.GRIDMIND_CHAOS;
    if (!chaos || typeof chaos.getMitigationState !== 'function') return null;
    try {
      const entries = chaos.getMitigationState();
      if (!Array.isArray(entries)) return null;
      for (let i = 0; i < entries.length; i += 1) {
        const entry = entries[i];
        if (entry && String(entry.targetId || '') === id) return entry;
      }
    } catch (error) {
      // Mitigation inspection is best-effort; treat failures as unmitigated.
    }
    return null;
  }

  function chaosFaultGeneration(assetId) {
    const id = String(assetId || '');
    if (!id) return 0;
    const chaos = window.GRIDMIND_CHAOS;
    if (chaos && typeof chaos.getFaultGeneration === 'function') {
      try {
        const raw = Number(chaos.getFaultGeneration(id));
        if (Number.isFinite(raw) && raw >= 0) return raw;
      } catch (error) {
        // Fall through to the generation recorded on the mitigation entry.
      }
    }
    const mitigation = chaosMitigationForAsset(id);
    const rawEntry = mitigation ? Number(mitigation.faultGen) : NaN;
    return Number.isFinite(rawEntry) ? rawEntry : 0;
  }

  function isAssetMitigatedForCurrentFault(assetId) {
    const id = String(assetId || '');
    if (!id) return false;
    const currentGen = chaosFaultGeneration(id);
    if (state.mitigatedAssets.has(id)) {
      const recordedGen = Number(state.mitigatedAssets.get(id));
      if (!Number.isFinite(recordedGen) || recordedGen !== currentGen) {
        state.mitigatedAssets.delete(id);
      }
    }
    const mitigation = chaosMitigationForAsset(id);
    if (!mitigation) return false;
    const rawMitGen = mitigation.faultGen !== undefined && mitigation.faultGen !== null
      ? Number(mitigation.faultGen)
      : NaN;
    if (Number.isFinite(rawMitGen) && rawMitGen !== currentGen) return false;
    if (!state.mitigatedAssets.has(id)) {
      state.mitigatedAssets.set(id, currentGen);
    }
    return Number(state.mitigatedAssets.get(id)) === currentGen;
  }

  function isAssetInFlight(assetId) {
    const id = String(assetId || '');
    if (!id) return false;
    if (activeTimelineAssetId() === id) return true;
    if (state.autoActive && state.autoActive.assetId === id) return true;
    if (state.autoQueue.some((item) => item && item.assetId === id)) return true;
    if (state.majorQueue.some((item) => item && item.assetId === id)) return true;
    if (state.majorBatch && Array.isArray(state.majorBatch.itemIds) && state.majorBatch.itemIds.includes(id)) {
      return true;
    }
    return false;
  }

  function executionTargetAssetId(action, evaluation, context, execution) {
    const ctx = context && typeof context === 'object' ? context : {};
    const exec = execution && typeof execution === 'object' ? execution : {};
    const ev = evaluation && typeof evaluation === 'object' ? evaluation : {};
    return String(
      (action && action.target_asset_id) ||
      exec.asset_id ||
      ev.asset_id ||
      (ctx.autoItem && ctx.autoItem.assetId) ||
      (ctx.majorItem && ctx.majorItem.assetId) ||
      ''
    );
  }

  function activeCitySnapshots() {
    const list = [];
    const seen = new Set();
    const chaos = window.GRIDMIND_CHAOS;
    if (chaos && typeof chaos.getActiveTelemetrySnapshots === 'function') {
      try {
        const items = chaos.getActiveTelemetrySnapshots();
        if (Array.isArray(items)) {
          items.forEach((item) => {
            if (!item || typeof item !== 'object') return;
            const id = String(item.asset_id || (item.asset && item.asset.id) || '');
            if (!id || seen.has(id)) return;
            seen.add(id);
            list.push(item);
          });
        }
      } catch (error) {
        // Chaos snapshot collection is best-effort; selected snapshot still evaluates.
      }
    }
    const selected = currentSnapshot();
    if (selected && selected.asset_id) {
      const id = String(selected.asset_id);
      if (!seen.has(id) && !isAssetMitigatedForCurrentFault(id)) {
        seen.add(id);
        list.push(selected);
      }
    }
    return list.slice(0, MAX_BATCH_ASSETS);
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

  async function fetchLegacySingles(items, controller, seq) {
    const resultItems = [];
    for (let i = 0; i < items.length; i += 1) {
      if (state.status !== 'live' || seq !== state.evalSeq) return null;
      const single = singlePayloadFromItem(items[i]);
      const response = await fetchJson(
        `${state.bridgeUrl}/api/gridmind/evaluate`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify(single)
        },
        EVAL_TIMEOUT_MS,
        controller,
        'eval'
      );
      if (!response || !response.ok || !response.data || response.data.ok === false) {
        return response;
      }
      const itemResult = response.data;
      itemResult.asset = items[i].asset;
      const rawHomes = Number(items[i].topology && items[i].topology.affected_homes_dark);
      itemResult.homes_dark = Number.isFinite(rawHomes) ? rawHomes : 0;
      resultItems.push(itemResult);
    }
    const detected = resultItems.filter((item) => item && item.detected === true);
    const majorCount = detected.filter((item) => {
      const action = item.primary_action || {};
      return normalizeExecutionMode(action) === 'approval_required';
    }).length;
    return {
      status: 200,
      ok: true,
      data: {
        ok: true,
        evaluated_count: resultItems.length,
        detected_count: detected.length,
        major_count: majorCount,
        autonomous_count: detected.length - majorCount,
        latency_ms: 0,
        results: resultItems
      }
    };
  }

  async function fireEvaluation(seq) {
    if (state.status !== 'live' || seq !== state.evalSeq) return;
    const snapshots = activeCitySnapshots();
    if (!snapshots.length) {
      if (state.timelineState) {
        resolvePending(null);
        return;
      }
      state.lastResult = null;
      state.lastEvaluation = null;
      state.lastBatchResult = null;
      handleEmptyCityBatch();
      resolvePending(null);
      return;
    }
    const items = snapshots.map(buildBatchItem).filter((item) => item && item.asset && item.asset.id);
    if (!items.length) {
      resolvePending(null);
      return;
    }
    const snapshotById = new Map();
    const activeFaultIds = new Set();
    const chaos = window.GRIDMIND_CHAOS;
    if (chaos && typeof chaos.getActiveTelemetrySnapshots === 'function') {
      try {
        const active = chaos.getActiveTelemetrySnapshots();
        if (Array.isArray(active)) {
          active.forEach((item) => {
            const id = String(item && (item.asset_id || (item.asset && item.asset.id)) || '');
            if (id) activeFaultIds.add(id);
          });
        }
      } catch (error) {
        // Fall back to snapshot list below.
      }
    }
    snapshots.forEach((snapshot) => {
      const id = String(snapshot.asset_id || (snapshot.asset && snapshot.asset.id) || '');
      if (!id) return;
      snapshotById.set(id, snapshot);
      if (snapshot.asset) activeFaultIds.add(id);
    });
    const controller = new AbortController();
    state.evalController = controller;
    let result = null;
    try {
      result = await fetchJson(
        `${state.bridgeUrl}/api/gridmind/evaluate-grid`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify({ assets: items })
        },
        EVAL_TIMEOUT_MS,
        controller,
        'eval'
      );
    } catch (error) {
      result = null;
    }
    if (result && result.status === 404) {
      try {
        result = await fetchLegacySingles(items, controller, seq);
      } catch (error) {
        result = null;
      }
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
    state.lastBatchResult = data;
    state.lastExecution = null;
    handleBatchEvaluation(data.results, snapshotById, activeFaultIds);
    resolvePending(data);
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Evaluation → Dynamic Island alert / gap / idle handling
  // ───────────────────────────────────────────────────────────────────────────
  function normalizeExecutionMode(action) {
    if (!action || typeof action !== 'object') return 'autonomous';
    if (action.execution_mode === 'approval_required' || action.execution_mode === 'autonomous') {
      return action.execution_mode;
    }
    return action.requires_operator_approval === true ? 'approval_required' : 'autonomous';
  }

  function actionSteps(action, result) {
    if (action && Array.isArray(action.execution_steps) && action.execution_steps.length >= 3) {
      return action.execution_steps.slice(0, 3).map((step) => String(step));
    }
    const type = String(action && action.action_type ? action.action_type : '');
    const raw = result && result.modules && typeof result.modules === 'object' ? result.modules : {};
    if (type === 'M2_FLISR_TRANSFER') {
      const tie = String(action.flisr_tie_id || 'TIE-11');
      return [
        'Isolating faulted bus section',
        `Closing backup tie ${tie}`,
        `Back-feeding downstream load via ${tie}`
      ];
    }
    if (type === 'M2_HIF_ARC_ISOLATION') {
      return [
        'Isolating high-impedance arc branch',
        'Clamping residual arc current below 0.5 A',
        'Restoring downstream load with THD < 3.2%'
      ];
    }
    if (type === 'M3_FAST_FREQ_RESPONSE') {
      const rawM3 = raw.M3 && raw.M3.raw_metrics ? raw.M3.raw_metrics : {};
      const freq = Number(rawM3.freq_hz);
      return [
        `${Number.isFinite(freq) && freq < 50 ? 'Under-frequency' : 'Frequency'} ${
          Number.isFinite(freq) ? `${freq.toFixed(2)} Hz` : 'excursion'
        } detected`,
        'Dispatching M3 BESS synthetic inertia',
        'Grid frequency stabilized near 49.96 Hz'
      ];
    }
    if (type === 'M3_HARMONIC_FILTER_DAMPING') {
      return [
        'IEEE 519 harmonic storm detected',
        'Engaging M3 active harmonic filter',
        'Damping THD-V and THD-I below 4%'
      ];
    }
    if (type === 'M3_VOLT_VAR_STABILIZATION') {
      return [
        'Coherent three-phase undervoltage detected',
        'Injecting IEEE 1547 Volt-VAR reactive support',
        'Restoring bus voltage toward 0.97 p.u.'
      ];
    }
    if (type === 'M1_PREEMPTIVE_RELIEF') {
      return [
        'Thermal hot-spot risk detected',
        'Dispatching M1 preemptive relief',
        'Reducing transformer loading toward safe margin'
      ];
    }
    if (type === 'M4_FDI_LOCKOUT_HOLD') {
      return [
        'WLS residual contradiction detected',
        'Locking out M2 FLISR breaker switching',
        'Telemetry quarantined for verification'
      ];
    }
    if (type === 'M5_NTL_INSPECTION_TICKET') {
      return [
        'AT&C NTL anomaly flagged (auto_disconnect: false)',
        'Logging field inspection work order',
        'Power continuity preserved (0 homes dark)'
      ];
    }
    if (type === 'M3_BESS_RELIEF') {
      return [
        'Peak loading and voltage stress detected',
        'Solving M3 MILP BESS relief dispatch',
        'Capping transformer peak with BESS discharge'
      ];
    }
    return [
      'Signal detected by GRIDMIND',
      'Running deterministic response',
      'Verifying post-action telemetry'
    ];
  }

  function alertTone(action) {
    const type = String(action && action.action_type ? action.action_type : '').trim();
    if (/^M[1-5]_/.test(type)) return 'critical';
    return 'warning';
  }

  function fmtNumber(value, digits) {
    const num = Number(value);
    if (!Number.isFinite(num)) return '—';
    return num.toLocaleString('en-US', {
      minimumFractionDigits: digits === undefined ? 0 : digits,
      maximumFractionDigits: digits === undefined ? 0 : digits
    });
  }

  function homesDarkNow(snapshot) {
    let homes = 0;
    const chaos = window.GRIDMIND_CHAOS;
    if (chaos && typeof chaos.getDamageState === 'function') {
      try {
        const ds = chaos.getDamageState();
        homes = Math.max(homes, Number(ds && ds.blackedOutHomeCount) || 0);
      } catch (error) {
        // Ignore.
      }
    }
    const topo = snapshot && snapshot.topology ? snapshot.topology : null;
    if (topo) {
      const affected = Number(topo.affected_homes_dark);
      if (Number.isFinite(affected)) homes = Math.max(homes, affected);
    }
    return homes;
  }

  function buildAlertBanner(result, action, snapshot) {
    const type = String(action && action.action_type ? action.action_type : '');
    const metrics = snapshot && snapshot.metrics ? snapshot.metrics : {};
    const raw = result && result.modules && typeof result.modules === 'object' ? result.modules : {};
    if (type === 'M2_FLISR_TRANSFER') {
      const vpu = Number(metrics.v_pu);
      const vpuText = Number.isFinite(vpu) ? vpu.toFixed(2) : '—';
      const amps = Math.max(
        Number(metrics.i_r_a) || 0,
        Number(metrics.i_y_a) || 0,
        Number(metrics.i_b_a) || 0
      );
      const ampsText = amps > 0 ? `${fmtNumber(Math.round(amps))} A` : '0 A';
      const homes = homesDarkNow(snapshot);
      const blackout = Boolean(metrics.breaker_open) || !Number.isFinite(vpu) || vpu <= 0.02;
      return `${blackout ? 'CRITICAL BLACKOUT' : 'CRITICAL FAULT'} · ${vpuText} p.u. · ${ampsText} · ${homes} HOMES DARK`;
    }
    if (type === 'M2_HIF_ARC_ISOLATION') {
      const m2 = raw.M2 && raw.M2.raw_metrics ? raw.M2.raw_metrics : {};
      const thdI = Number(m2.thd_i_pct !== undefined ? m2.thd_i_pct : metrics.thd_i_pct);
      const arc = Number(m2.estimated_arc_current_a);
      return `HIGH-Z ARC FAULT · THD-I ${Number.isFinite(thdI) ? thdI.toFixed(1) : '—'}% · ${
        Number.isFinite(arc) ? `${arc.toFixed(1)} A` : '—'
      }`;
    }
    if (type === 'M4_FDI_LOCKOUT_HOLD') {
      return 'CYBER FDI DETECTED · FLISR LOCKED';
    }
    if (type === 'M3_FAST_FREQ_RESPONSE') {
      const m3 = raw.M3 && raw.M3.raw_metrics ? raw.M3.raw_metrics : {};
      const freq = Number(m3.freq_hz !== undefined ? m3.freq_hz : metrics.freq_hz);
      if (Number.isFinite(freq)) {
        if (freq < 49.9) return `FREQ PLUNGE · ${freq.toFixed(2)} Hz`;
        if (freq > 50.1) return `FREQ SPIKE · ${freq.toFixed(2)} Hz`;
        return `FREQUENCY EXCURSION · ${freq.toFixed(2)} Hz`;
      }
      return 'FREQUENCY EXCURSION DETECTED';
    }
    if (type === 'M3_HARMONIC_FILTER_DAMPING') {
      const m3 = raw.M3 && raw.M3.raw_metrics ? raw.M3.raw_metrics : {};
      const thdV = Number(m3.thd_v_pct !== undefined ? m3.thd_v_pct : metrics.thd_v_pct);
      const thdI = Number(m3.thd_i_pct !== undefined ? m3.thd_i_pct : metrics.thd_i_pct);
      return `HARMONIC STORM · THD-V ${Number.isFinite(thdV) ? thdV.toFixed(1) : '—'}% · THD-I ${
        Number.isFinite(thdI) ? thdI.toFixed(1) : '—'
      }%`;
    }
    if (type === 'M3_VOLT_VAR_STABILIZATION') {
      const vpu = Number(metrics.v_pu);
      return `VOLTAGE COLLAPSE · ${Number.isFinite(vpu) ? vpu.toFixed(2) : '—'} p.u.`;
    }
    if (type === 'M3_BESS_RELIEF') {
      const loading = Number(metrics.loading_pct);
      return `PEAK OVERLOAD · ${Number.isFinite(loading) ? loading.toFixed(0) : '—'}% LOADING`;
    }
    if (type === 'M1_PREEMPTIVE_RELIEF') {
      const m1 = raw.M1 && raw.M1.raw_metrics ? raw.M1.raw_metrics : {};
      const hot = Number(m1.hotspot_c !== undefined ? m1.hotspot_c : metrics.hotspot_c);
      return `THERMAL OVERLOAD · HOTSPOT ${Number.isFinite(hot) ? hot.toFixed(1) : '—'}°C`;
    }
    if (type === 'M5_NTL_INSPECTION_TICKET') {
      const m5 = raw.M5 && raw.M5.raw_metrics ? raw.M5.raw_metrics : {};
      const ntl = Number(m5.ntl_pct !== undefined ? m5.ntl_pct : metrics.ntl_pct);
      return `AT&C NTL ANOMALY · ${Number.isFinite(ntl) ? ntl.toFixed(1) : '—'}% LOSS · MONITOR ONLY`;
    }
    return String(action && action.title ? action.title : 'GRIDMIND ALERT').toUpperCase();
  }

  function activeLabelFor(action, execution) {
    const type = String(action && action.action_type ? action.action_type : '');
    const tie = String(
      (execution && (execution.flisr_tie_id || (execution.map_effect && execution.map_effect.highlight_tie_id))) ||
      (action && action.flisr_tie_id) ||
      'TIE-11'
    );
    if (type === 'M2_FLISR_TRANSFER') {
      const executionMode = String(
        (execution && execution.execution_mode) || (action && action.execution_mode) || ''
      );
      const autonomous = executionMode === 'autonomous'
        || (execution && execution.requires_operator_approval === false)
        || (action && action.requires_operator_approval === false);
      return `${autonomous ? 'AUTO-REROUTED' : 'REROUTED'} · ${tie}`;
    }
    if (type === 'M2_HIF_ARC_ISOLATION') return 'HIF ARC ISOLATED';
    if (type === 'M3_FAST_FREQ_RESPONSE') {
      const rawTarget = execution && execution.map_effect ? execution.map_effect.freq_target_hz : 49.96;
      const target = Number(rawTarget);
      return `M3 FFR ACTIVE · ${Number.isFinite(target) ? target.toFixed(2) : '49.96'} Hz`;
    }
    if (type === 'M3_HARMONIC_FILTER_DAMPING') return 'M3 HARMONIC DAMPED';
    if (type === 'M3_VOLT_VAR_STABILIZATION') {
      const rawTarget = execution && execution.map_effect ? execution.map_effect.v_target_pu : 0.97;
      const target = Number(rawTarget);
      return `M3 VOLT-VAR ACTIVE · ${Number.isFinite(target) ? target.toFixed(2) : '0.97'} p.u.`;
    }
    if (type === 'M3_BESS_RELIEF') return 'M3 BESS RELIEF ACTIVE';
    if (type === 'M1_PREEMPTIVE_RELIEF') return 'M1 RELIEF ACTIVE';
    if (type === 'M4_FDI_LOCKOUT_HOLD') return 'FLISR LOCKED · CYBER FDI';
    if (type === 'M4_BAD_DATA_ISOLATE_ADVISORY') return 'M4 ADVISORY LOGGED';
    if (type === 'M5_NTL_INSPECTION_TICKET') {
      const work = String(execution && execution.work_order_id ? execution.work_order_id : 'GM-WO');
      return `M5 TICKET ${work}`;
    }
    return String(execution && execution.action_type ? execution.action_type.replace(/_/g, ' ') : 'MITIGATION ACTIVE');
  }

  function modulePill(moduleKey, modules) {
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
    return pill;
  }

  function stepDisplayText(text) {
    return String(text).replace(
      /^(Back-feeding downstream load via (TIE-\d+))$/i,
      '$1 · re-energizing homes'
    );
  }

  function updateTimelineNodes(nodes, statuses) {
    if (!Array.isArray(nodes)) return;
    nodes.forEach((node, index) => {
      const status = statuses[index] || 'pending';
      node.li.dataset.status = status;
      node.marker.textContent = status === 'done' ? '✓' : status === 'active' ? '...' : String(index + 1);
      node.status = status;
      node.li.setAttribute('aria-label', `Step ${index + 1}: ${node.text} — ${status}`);
    });
  }

  function buildTimeline(steps, statuses) {
    const list = el('ol', 'gm-timeline');
    list.setAttribute('aria-label', 'Engineering execution sequence');
    const nodes = [];
    steps.slice(0, 3).forEach((rawText, index) => {
      const text = stepDisplayText(rawText);
      const li = el('li', 'gm-step');
      li.dataset.index = String(index);
      const marker = el('span', 'gm-step__marker');
      marker.setAttribute('aria-hidden', 'true');
      const textEl = el('span', 'gm-step__text', text);
      li.appendChild(marker);
      li.appendChild(textEl);
      list.appendChild(li);
      nodes.push({ li, marker, textEl, text });
    });
    updateTimelineNodes(nodes, statuses);
    return { list, nodes };
  }

  function severityChip(result, tone) {
    const raw = String(result && result.severity ? result.severity : tone).toUpperCase();
    const label = tone === 'critical' ? raw : 'WARNING';
    return el('span', `gm-sev gm-sev--${tone === 'critical' ? 'critical' : 'warning'}`, label);
  }

  function renderExpandedAlert(opts) {
    const result = opts.result || {};
    const action = opts.action || {};
    const modules = result.modules || {};
    const triggered = Array.isArray(result.triggered_modules) ? result.triggered_modules : [];
    const tone = opts.tone || 'warning';
    const steps = opts.steps || actionSteps(action, result);
    const statuses = opts.statuses || ['pending', 'pending', 'pending'];
    const content = el('div', 'gm-island__content gm-alert');

    content.appendChild(el('p', 'gm-alert__banner', opts.banner || buildAlertBanner(result, action, opts.snapshot || currentSnapshot())));
    if (opts.progressText) {
      const progressEl = el('p', 'gm-auto-progress', opts.progressText);
      progressEl.id = 'gridmindAutoProgress';
      content.appendChild(progressEl);
    }

    const meta = el('div', 'gm-alert__meta');
    meta.appendChild(severityChip(result, tone));
    triggered.forEach((key) => {
      if (!MODULE_ORDER.includes(key)) return;
      const pill = modulePill(key, modules);
      pill.classList.add('is-fired');
      meta.appendChild(pill);
    });
    if (opts.queueControls && opts.queueControls.total >= 2) {
      const controls = el('span', 'gm-queue-controls');
      const prev = el('button', 'gm-queue-nav-btn gm-queue-prev', '‹');
      prev.type = 'button';
      prev.id = 'gridmindQueuePrev';
      prev.setAttribute('aria-label', 'Previous major alert');
      prev.title = 'Previous major alert';
      prev.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        if (typeof opts.queueControls.onPrev === 'function') opts.queueControls.onPrev();
      });
      const badge = el(
        'span',
        'gm-queue-badge',
        `${Number(opts.queueControls.index || 0) + 1} / ${Number(opts.queueControls.total || 0)} MAJOR`
      );
      badge.id = 'gridmindQueueBadge';
      const next = el('button', 'gm-queue-nav-btn gm-queue-next', '›');
      next.type = 'button';
      next.id = 'gridmindQueueNext';
      next.setAttribute('aria-label', 'Next major alert');
      next.title = 'Next major alert';
      next.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        if (typeof opts.queueControls.onNext === 'function') opts.queueControls.onNext();
      });
      controls.appendChild(prev);
      controls.appendChild(badge);
      controls.appendChild(next);
      meta.appendChild(controls);
    }
    meta.appendChild(el(
      'span',
      'gm-alert__latency',
      `${Number(result.latency_ms || 0).toFixed(1)} ms`
    ));
    content.appendChild(meta);

    if (opts.targetAsset && opts.targetAsset.id) {
      const targetRow = el('div', 'gm-major-target');
      const targetName = String(opts.targetAsset.name || opts.targetAsset.id);
      const targetId = String(opts.targetAsset.id);
      const labelText = targetName && targetName !== targetId
        ? `${targetName} · ${targetId}`
        : targetId;
      const targetText = el('span', 'gm-target-asset', labelText);
      targetText.id = 'gridmindTargetAsset';
      targetText.title = labelText;
      targetText.dataset.assetId = targetId;
      targetRow.appendChild(targetText);
      const locate = el('button', 'gm-locate-btn', 'Locate');
      locate.type = 'button';
      locate.id = 'gridmindLocateBtn';
      locate.dataset.assetId = targetId;
      locate.setAttribute('aria-label', `Locate ${labelText} on the map`);
      locate.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        if (typeof opts.onLocate === 'function') opts.onLocate();
      });
      targetRow.appendChild(locate);
      content.appendChild(targetRow);
    }

    if (action.title) content.appendChild(el('p', 'gm-alert__title', action.title));
    if (opts.execution && opts.execution.summary) {
      content.appendChild(el('p', 'gm-alert__summary', opts.execution.summary));
    } else if (action.summary) {
      content.appendChild(el('p', 'gm-alert__summary', action.summary));
    }

    const timeline = buildTimeline(steps, statuses);
    content.appendChild(timeline.list);

    if (opts.note) {
      const note = el('div', 'gm-auto-note');
      const dot = el('span', 'gm-auto-note__dot');
      dot.setAttribute('aria-hidden', 'true');
      const noteText = el('span', 'gm-auto-note__text', opts.note);
      note.appendChild(dot);
      note.appendChild(noteText);
      content.appendChild(note);
      if (state.timelineState) state.timelineState.noteEl = noteText;
    }

    if (opts.error) {
      content.appendChild(el('p', 'gm-exec-error', opts.error));
    }

    if (opts.showApprovalButtons) {
      const row = el('div', 'gm-actions');
      const execute = el('button', 'gridmind-action-btn gm-execute-btn', action.button_label || 'Execute Switching');
      execute.type = 'button';
      execute.id = 'gridmindExecuteBtn';
      execute.dataset.actionId = String(action.action_id || '');
      execute.addEventListener('click', (event) => {
        event.preventDefault();
        if (execute.disabled) return;
        unlockAudio();
        if (typeof opts.onExecute === 'function') {
          opts.onExecute({ execute, action, result });
          return;
        }
        execute.disabled = true;
        startExecutionTimeline(action, true, result);
      });
      row.appendChild(execute);
      if (opts.approveAllCount >= 2) {
        const approveAll = el('button', 'gm-approve-all-btn', `Approve All (${Number(opts.approveAllCount)})`);
        approveAll.type = 'button';
        approveAll.id = 'gridmindApproveAllBtn';
        approveAll.addEventListener('click', (event) => {
          event.preventDefault();
          if (approveAll.disabled) return;
          unlockAudio();
          if (typeof opts.onApproveAll === 'function') opts.onApproveAll();
        });
        row.appendChild(approveAll);
      }
      const hold = el('button', 'gm-hold-btn', 'Hold');
      hold.type = 'button';
      hold.id = 'gridmindHoldBtn';
      hold.addEventListener('click', (event) => {
        event.preventDefault();
        if (typeof opts.onHold === 'function') {
          opts.onHold();
          return;
        }
        holdAlert();
      });
      row.appendChild(hold);
      content.appendChild(row);
    } else if (opts.showErrorHold) {
      const row = el('div', 'gm-actions');
      const hold = el('button', 'gm-hold-btn', 'Dismiss');
      hold.type = 'button';
      hold.addEventListener('click', () => dismissCard());
      row.appendChild(hold);
      content.appendChild(row);
    }

    setBodyContent(content);
    if (state.timelineState) state.timelineState.nodes = timeline.nodes;
    flushIslandLayout();
  }

  function renderGapBody(result) {
    const gap = result.gap_diagnostic || {};
    const modules = result.modules || {};
    const anomalies = Array.isArray(gap.physical_anomalies) ? gap.physical_anomalies : [];
    const triggered = Array.isArray(result.triggered_modules) ? result.triggered_modules : [];
    const content = el('div', 'gm-island__content gm-alert');
    content.appendChild(el('p', 'gm-alert__banner', 'UNHANDLED · MODEL GAP'));
    const meta = el('div', 'gm-alert__meta');
    meta.appendChild(el('span', 'gm-sev gm-sev--warning', 'GAP'));
    triggered.forEach((key) => {
      if (!MODULE_ORDER.includes(key)) return;
      meta.appendChild(modulePill(key, modules));
    });
    meta.appendChild(el('span', 'gm-alert__latency', `${Number(result.latency_ms || 0).toFixed(1)} ms`));
    content.appendChild(meta);
    content.appendChild(el('p', 'gm-alert__summary', gap.gap_reason || 'No M1–M5 module triggered on these physical measurements — real GRIDMIND coverage gap.'));
    if (anomalies.length) {
      const chips = el('div', 'gm-anomalies');
      anomalies.slice(0, 6).forEach((item) => chips.appendChild(el('span', 'gridmind-anomaly-chip', item)));
      content.appendChild(chips);
    }
    const row = el('div', 'gm-actions');
    const close = el('button', 'gm-hold-btn', 'Dismiss');
    close.type = 'button';
    close.addEventListener('click', () => dismissCard());
    row.appendChild(close);
    content.appendChild(row);
    setBodyContent(content);
    flushIslandLayout();
  }

  function renderActiveDetailsBody() {
    if (!state.activeStatus) return;
    const active = state.activeStatus;
    const execution = active.execution || {};
    const action = active.action || {};
    const steps = actionSteps(action, active.result || state.lastEvaluation || {});
    const content = el('div', 'gm-island__content gm-details');
    const head = el('div', 'gm-details__head');
    head.appendChild(el('span', 'gm-sev gm-sev--emerald', 'MITIGATION ACTIVE'));
    head.appendChild(el('span', 'gm-details__work', String(execution.work_order_id || '')));
    content.appendChild(head);
    content.appendChild(el('p', 'gm-alert__title', active.label));
    if (execution.summary) content.appendChild(el('p', 'gm-alert__summary', execution.summary));
    const timeline = buildTimeline(steps, ['done', 'done', 'done']);
    content.appendChild(timeline.list);
    const foot = el('p', 'gm-details__meta');
    const bits = [];
    if (execution.work_order_id) bits.push(execution.work_order_id);
    bits.push('auto_disconnect=false');
    if (execution.execution_mode) bits.push(String(execution.execution_mode).replace(/_/g, ' '));
    foot.textContent = bits.join(' · ');
    content.appendChild(foot);
    setBodyContent(content);
    flushIslandLayout();
  }

  function collapseActiveDetails() {
    state.islandExpanded = false;
    state.detailsOpen = false;
    clearBodyContent();
    state.islandState = state.activeStatus ? 'active_mitigation' : (state.status === 'live' ? 'idle' : state.islandState);
    state.phase = state.activeStatus ? 'ACTIVE_MITIGATION_PILL' : state.phase;
    state.tone = state.activeStatus ? 'emerald' : 'neutral';
    updateIslandHeader();
    flushIslandLayout();
  }

  function toggleActiveDetails() {
    if (!state.activeStatus || state.islandState !== 'active_mitigation') return;
    if (state.islandExpanded) {
      collapseActiveDetails();
    } else {
      state.islandExpanded = true;
      state.detailsOpen = true;
      updateIslandHeader();
      renderActiveDetailsBody();
    }
  }

  function resolveAssetMetaForResult(result, snapshot, action) {
    const resultAsset = result && result.asset && typeof result.asset === 'object' ? result.asset : {};
    const snapshotAsset = snapshot && snapshot.asset && typeof snapshot.asset === 'object'
      ? snapshot.asset
      : {};
    const id = String(
      (result && result.asset_id) ||
      (action && action.target_asset_id) ||
      resultAsset.id ||
      snapshotAsset.id ||
      ''
    );
    const suite = String(
      (result && result.suite) ||
      (snapshot && snapshot.suite) ||
      resultAsset.suite ||
      snapshotAsset.suite ||
      'substation'
    );
    const rawTier =
      resultAsset.tier !== undefined && resultAsset.tier !== null
        ? resultAsset.tier
        : snapshotAsset.tier;
    return {
      id,
      name: String(resultAsset.name || snapshotAsset.name || id || 'Grid Asset'),
      type: String(resultAsset.type || snapshotAsset.type || suite || 'asset'),
      tier: rawTier !== undefined && rawTier !== null ? String(rawTier) : '',
      suite
    };
  }

  function activeTimelineAssetId() {
    const tl = state.timelineState;
    if (!tl) return '';
    const action = tl.action || {};
    const evaluation = tl.evaluation || {};
    const ctx = tl.ctx || {};
    return String(
      action.target_asset_id ||
      evaluation.asset_id ||
      (ctx.autoItem && ctx.autoItem.assetId) ||
      (ctx.majorItem && ctx.majorItem.assetId) ||
      ''
    );
  }

  function removeAutoForAsset(assetId) {
    const id = String(assetId || '');
    if (!id) return;
    state.autoQueue = state.autoQueue.filter((item) => item.assetId !== id);
    if (state.autoActive && state.autoActive.assetId === id && !state.timelineState) {
      clearAutoTimer();
      state.autoActive = null;
    }
  }

  function removeAssetFromCityQueues(assetId) {
    const id = String(assetId || '');
    if (!id) return;
    state.majorQueue = state.majorQueue.filter((item) => item.assetId !== id);
    if (state.majorIndex >= state.majorQueue.length) {
      state.majorIndex = Math.max(0, state.majorQueue.length - 1);
    }
    state.autoQueue = state.autoQueue.filter((item) => item.assetId !== id);
    if (state.majorBatch && Array.isArray(state.majorBatch.itemIds)) {
      if (state.majorBatch.itemIds.includes(id) && state.majorBatch.done < state.majorBatch.total) {
        // Skip restored entries in the remaining batch sequence.
        state.majorBatch.items = state.majorBatch.items.map((item) =>
          item && item.assetId === id ? null : item
        );
      }
    }
    const tlAsset = activeTimelineAssetId();
    if (tlAsset === id && state.timelineState) {
      cancelActiveWork({ clearActive: false, collapse: true });
      state.autoActive = null;
    }
    if (state.autoActive && state.autoActive.assetId === id && !state.timelineState) {
      clearAutoTimer();
      state.autoActive = null;
    }
    if (state.alert && (state.alert.majorAssetId === id || (state.alert.asset && state.alert.asset.id === id))) {
      state.alert = null;
      state.islandExpanded = false;
      state.detailsOpen = false;
      clearBodyContent();
    }
    state.majorRenderSig = '';
  }

  function handleRestoreAllCityState() {
    state.cardSuppressed = false;
    state.majorQueue = [];
    state.majorIndex = 0;
    state.heldAssetIds.clear();
    state.mitigatedAssets.clear();
    state.majorRenderSig = '';
    state.majorPendingAlarm = false;
    state.majorBatch = null;
    state.autoQueue = [];
    state.autoActive = null;
    state.autoSweep = { active: false, total: 0, done: 0, healed: 0 };
    state.lastResult = null;
    state.lastEvaluation = null;
    state.lastBatchResult = null;
    state.lastExecution = null;
    clearVignette();
    cancelActiveWork({ clearActive: true });
    resetToCompactForStatus();
    resetToHealthyIdle();
  }

  function handleEmptyCityBatch() {
    if (state.timelineState) return;
    state.majorQueue = [];
    state.majorIndex = 0;
    state.autoQueue = [];
    state.autoActive = null;
    state.majorRenderSig = '';
    state.majorPendingAlarm = false;
    state.majorBatch = null;
    state.heldAssetIds.clear();
    if (!state.timelineState) {
      state.autoSweep = { active: false, total: 0, done: 0, healed: 0 };
      clearVignette();
      resetToHealthyIdle();
    }
  }

  function majorQueueSignature() {
    return `${state.majorQueue.map((item) => item.assetId).join(',')}|${state.majorIndex}`;
  }

  function cycleMajor(delta) {
    if (!state.majorQueue.length || state.majorQueue.length < 2) return;
    const len = state.majorQueue.length;
    state.majorIndex = ((state.majorIndex + Number(delta || 0)) % len + len) % len;
    state.majorRenderSig = '';
    pumpCityQueues();
  }

  function autoProgressText(item) {
    if (!state.autoSweep.active || state.autoSweep.total <= 1) return '';
    const total = Math.max(
      state.autoSweep.total,
      state.autoSweep.done + 1 + state.autoQueue.length
    );
    const index = Math.min(total, state.autoSweep.done + 1);
    const name = String((item.asset && item.asset.name) || item.assetId || 'Asset');
    return `CITY-WIDE AUTO-HEAL · ${index}/${total} · ${name}`;
  }

  function showCityAutonomousAlert(item) {
    const result = item.result || {};
    const action = item.action || result.primary_action || {};
    const snapshot = item.snapshot || null;
    const key = `${String(result.evaluation_id || '')}:${String(action.action_id || '')}:${item.assetId}`;
    const tone = alertTone(action);
    const steps = actionSteps(action, result);
    clearAutoTimer();
    clearTimelineTimers();
    state.timelineToken += 1;
    state.timelineState = null;
    state.activeStatus = null;
    state.detailsOpen = false;
    state.majorRenderSig = '';
    const progressText = autoProgressText(item);
    state.alert = {
      result,
      action,
      key,
      mode: 'autonomous',
      tone,
      steps,
      snapshot,
      banner: buildAlertBanner(result, action, snapshot),
      asset: item.asset,
      autoItem: item,
      progressText
    };
    state.islandState = 'auto_executing';
    state.phase = 'AUTO_EXECUTING';
    state.tone = tone;
    state.islandExpanded = true;
    updateIslandHeader();
    renderExpandedAlert({
      result,
      action,
      tone,
      steps,
      statuses: ['pending', 'pending', 'pending'],
      snapshot,
      banner: state.alert.banner,
      progressText,
      note: 'AUTONOMOUS RESPONSE · NO OPERATOR APPROVAL REQUIRED',
      showApprovalButtons: false
    });
    pulseVignette(tone);
    playAlertSound(action);
    const scheduledKey = key;
    const scheduledItem = item;
    state.autoTimer = window.setTimeout(() => {
      state.autoTimer = 0;
      if (state.status !== 'live') return;
      if (!state.alert || state.alert.key !== scheduledKey) return;
      if (state.islandState !== 'auto_executing') return;
      if (!state.autoActive || state.autoActive !== scheduledItem) return;
      startExecutionTimeline(action, false, result, { autoItem: scheduledItem });
    }, ALERT_BEAT_MS);
  }

  function showMajorAlert(item, options) {
    if (!item) return;
    const opts = options && typeof options === 'object' ? options : {};
    const result = item.result || {};
    const action = item.action || result.primary_action || {};
    const snapshot = item.snapshot || null;
    const asset = item.asset || resolveAssetMetaForResult(result, snapshot, action);
    const tone = alertTone(action);
    const steps = actionSteps(action, result);
    const key = `${String(result.evaluation_id || '')}:${String(action.action_id || '')}:${item.assetId}`;
    clearAutoTimer();
    clearTimelineTimers();
    state.timelineToken += 1;
    state.timelineState = null;
    state.activeStatus = null;
    state.detailsOpen = false;
    state.alert = {
      result,
      action,
      key,
      mode: 'approval_required',
      tone,
      steps,
      snapshot,
      banner: buildAlertBanner(result, action, snapshot),
      asset,
      majorAssetId: item.assetId,
      majorItem: item
    };
    state.islandState = 'approval_required';
    state.phase = 'APPROVAL_REQUIRED';
    state.tone = tone;
    state.islandExpanded = true;
    state.majorRenderSig = majorQueueSignature();
    updateIslandHeader();
    const total = state.majorQueue.length;
    const index = Math.max(0, Math.min(state.majorIndex, Math.max(0, total - 1)));
    renderExpandedAlert({
      result,
      action,
      tone,
      steps,
      statuses: ['pending', 'pending', 'pending'],
      snapshot,
      banner: state.alert.banner,
      note: 'HIGH-VOLTAGE SWITCHING · OPERATOR APPROVAL REQUIRED',
      targetAsset: asset,
      queueControls: total >= 2
        ? {
            index,
            total,
            onPrev: () => cycleMajor(-1),
            onNext: () => cycleMajor(1)
          }
        : null,
      showApprovalButtons: true,
      approveAllCount: total >= 2 ? total : 0,
      onLocate: () => {
        const mapApi = window.GRIDMIND_MAP;
        if (mapApi && typeof mapApi.focusAssetById === 'function') {
          try {
            mapApi.focusAssetById(item.assetId, { select: false });
          } catch (error) {
            // Locate camera movement is best-effort.
          }
        }
      },
      onExecute: ({ execute }) => {
        if (execute.disabled) return;
        execute.disabled = true;
        const approveAllBtn = document.getElementById('gridmindApproveAllBtn');
        if (approveAllBtn) approveAllBtn.disabled = true;
        const holdBtn = document.getElementById('gridmindHoldBtn');
        if (holdBtn) holdBtn.disabled = true;
        startExecutionTimeline(action, true, result, {
          majorItem: item,
          batchApproveAll: false
        });
      },
      onApproveAll: () => startApproveAllMajor(),
      onHold: () => holdFocusedMajor(item.assetId)
    });
    pulseVignette(tone);
    if (opts.sound) playAlertSound(action);
  }

  function holdFocusedMajor(assetId) {
    const id = String(assetId || '');
    if (!id) return false;
    const index = state.majorQueue.findIndex((item) => item.assetId === id);
    if (index >= 0) state.majorQueue.splice(index, 1);
    state.heldAssetIds.add(id);
    if (state.majorIndex >= state.majorQueue.length) {
      state.majorIndex = Math.max(0, state.majorQueue.length - 1);
    }
    state.majorRenderSig = '';
    clearVignette();
    state.alert = null;
    state.islandExpanded = false;
    state.detailsOpen = false;
    clearBodyContent();
    if (state.islandState === 'approval_required') {
      state.islandState = 'idle';
      state.phase = 'IDLE';
      state.tone = 'neutral';
    }
    if (state.autoQueue.length > 0 || state.autoActive || state.majorQueue.length > 0) {
      pumpCityQueues();
    } else {
      resetToHealthyIdle();
    }
    return true;
  }

  function startApproveAllMajor() {
    if (state.status !== 'live' || state.timelineState) return;
    if (state.majorBatch && state.majorBatch.active) return;
    const items = state.majorQueue.slice();
    if (items.length < 2) return;
    state.majorBatch = {
      active: true,
      total: items.length,
      done: 0,
      itemIds: items.map((item) => item.assetId),
      items
    };
    state.majorPendingAlarm = false;
    state.majorRenderSig = '';
    startNextMajorBatchItem();
  }

  function startNextMajorBatchItem() {
    if (!state.majorBatch || !state.majorBatch.active) return;
    if (state.timelineState) return;
    const batch = state.majorBatch;
    if (batch.done >= batch.items.length) {
      finishMajorBatch();
      return;
    }
    let item = batch.items[batch.done];
    while (!item && batch.done < batch.items.length) {
      batch.done += 1;
      item = batch.items[batch.done];
    }
    if (!item) {
      finishMajorBatch();
      return;
    }
    state.activeStatus = null;
    startExecutionTimeline(item.action, true, item.result, {
      majorItem: item,
      batchApproveAll: true
    });
  }

  function finishMajorBatch() {
    if (!state.majorBatch) return;
    const batch = state.majorBatch;
    state.majorBatch = null;
    state.majorRenderSig = '';
    if (state.majorQueue.length > 0 || state.autoQueue.length > 0) {
      pumpCityQueues();
      return;
    }
    const restored = Number(batch.total || 0);
    state.activeStatus = {
      label: `CITY-WIDE · ${restored} RESTORED`,
      action: (state.alert && state.alert.action) || (state.activeStatus && state.activeStatus.action) || {},
      execution: state.lastExecution || {},
      result: state.lastEvaluation || null
    };
    state.alert = null;
    state.islandExpanded = false;
    state.detailsOpen = false;
    clearBodyContent();
    state.islandState = 'active_mitigation';
    state.phase = 'ACTIVE_MITIGATION_PILL';
    state.tone = 'emerald';
    updateIslandHeader();
    flushIslandLayout();
  }

  function pruneMitigatedCityQueues() {
    const majorBefore = state.majorQueue.length;
    state.majorQueue = state.majorQueue.filter(
      (item) => item && !isAssetMitigatedForCurrentFault(item.assetId)
    );
    if (state.majorQueue.length !== majorBefore) {
      if (state.majorIndex >= state.majorQueue.length) {
        state.majorIndex = Math.max(0, state.majorQueue.length - 1);
      }
      state.majorRenderSig = '';
    }
    state.autoQueue = state.autoQueue.filter(
      (item) => item && !isAssetMitigatedForCurrentFault(item.assetId)
    );
  }

  function pumpCityQueues() {
    if (state.status !== 'live') return;
    if (state.timelineState) return;
    if (state.majorBatch && state.majorBatch.active) return;
    if (state.autoActive) return;
    pruneMitigatedCityQueues();
    if (state.autoQueue.length > 0) {
      const item = state.autoQueue.shift();
      state.autoActive = item;
      state.majorRenderSig = '';
      showCityAutonomousAlert(item);
      return;
    }
    if (state.majorQueue.length > 0) {
      if (state.majorIndex < 0 || state.majorIndex >= state.majorQueue.length) {
        state.majorIndex = 0;
      }
      const item = state.majorQueue[state.majorIndex];
      const signature = majorQueueSignature();
      const sameShown = Boolean(
        state.islandState === 'approval_required' &&
        state.alert &&
        state.alert.majorAssetId === item.assetId &&
        state.majorRenderSig === signature
      );
      if (sameShown) return;
      const sound = state.majorPendingAlarm;
      state.majorPendingAlarm = false;
      showMajorAlert(item, { sound });
      return;
    }
    if (state.islandState === 'approval_required' || state.islandState === 'auto_executing') {
      state.alert = null;
      resetToHealthyIdle();
    }
  }

  function handleBatchEvaluation(results, snapshotById, activeFaultIds) {
    const list = Array.isArray(results)
      ? results.filter((item) => item && typeof item === 'object')
      : [];
    const activeIds = activeFaultIds instanceof Set ? activeFaultIds : new Set();
    const resultAssetIds = new Set();
    list.forEach((result) => {
      const id = String(result.asset_id || '');
      if (id) resultAssetIds.add(id);
    });
    const timelineAsset = activeTimelineAssetId();
    state.majorQueue = state.majorQueue.filter((item) => {
      if (!item || !item.assetId) return false;
      if (item.assetId === timelineAsset) return true;
      if (state.majorBatch && state.majorBatch.itemIds && state.majorBatch.itemIds.includes(item.assetId)) {
        return true;
      }
      return activeIds.has(item.assetId);
    });
    if (state.majorIndex >= state.majorQueue.length) {
      state.majorIndex = Math.max(0, state.majorQueue.length - 1);
    }
    if (
      state.alert &&
      state.alert.majorAssetId &&
      !state.majorQueue.some((item) => item.assetId === state.alert.majorAssetId) &&
      !state.timelineState
    ) {
      state.alert = null;
    }
    state.autoQueue = state.autoQueue.filter(
      (item) => item && (activeIds.has(item.assetId) || item.assetId === timelineAsset)
    );

    const newMajors = [];
    const newAutos = [];
    let gapResult = null;
    let onlyGapResults = list.length > 0;
    list.forEach((result) => {
      const assetId = String(result.asset_id || '');
      if (!assetId) return;
      if (isAssetMitigatedForCurrentFault(assetId)) return;
      const snapshot = snapshotById.get(assetId) || null;
      if (isAssetInFlight(assetId)) {
        const existing = state.majorQueue.find((item) => item && item.assetId === assetId);
        if (existing && snapshot) existing.snapshot = snapshot;
        return;
      }
      const detectedAction = result.detected === true && result.primary_action && typeof result.primary_action === 'object';
      if (detectedAction) onlyGapResults = false;
      if (result.gap_diagnostic && result.gap_diagnostic.unhandled_gap === true && !gapResult) {
        gapResult = result;
      }
      if (!detectedAction) return;
      const action = result.primary_action;
      const mode = normalizeExecutionMode(action);
      const requiresApproval = mode === 'approval_required' || action.requires_operator_approval === true;
      const asset = resolveAssetMetaForResult(result, snapshot, action);
      if (requiresApproval) {
        if (state.heldAssetIds.has(assetId)) return;
        if (state.autoActive && state.autoActive.assetId === assetId) return;
        if (state.autoQueue.some((item) => item && item.assetId === assetId)) return;
        if (state.majorBatch && state.majorBatch.itemIds && state.majorBatch.itemIds.includes(assetId)) {
          return;
        }
        const existing = state.majorQueue.find((item) => item.assetId === assetId);
        if (existing) {
          if (snapshot) existing.snapshot = snapshot;
          return;
        }
        if (timelineAsset === assetId) return;
        removeAutoForAsset(assetId);
        const item = {
          assetId,
          asset,
          result,
          action,
          snapshot,
          banner: buildAlertBanner(result, action, snapshot),
          queuedAt: Date.now()
        };
        state.majorQueue.push(item);
        newMajors.push(item);
        return;
      }
      if (state.heldAssetIds.has(assetId)) return;
      if (state.majorQueue.some((item) => item.assetId === assetId)) return;
      if (state.autoQueue.some((item) => item.assetId === assetId)) return;
      if (state.autoActive && state.autoActive.assetId === assetId) return;
      if (timelineAsset === assetId) return;
      if (state.majorBatch && state.majorBatch.itemIds && state.majorBatch.itemIds.includes(assetId)) {
        return;
      }
      newAutos.push({
        assetId,
        asset,
        result,
        action,
        snapshot,
        banner: buildAlertBanner(result, action, snapshot),
        queuedAt: Date.now()
      });
    });

    if (newAutos.length) {
      if (!state.autoSweep.active) {
        state.autoSweep = {
          active: true,
          total: newAutos.length,
          done: 0,
          healed: 0
        };
      } else {
        const existingProgress = Math.max(
          state.autoSweep.total,
          state.autoSweep.done + (state.autoActive ? 1 : 0) + state.autoQueue.length
        );
        state.autoSweep.total = existingProgress + newAutos.length;
      }
      newAutos.forEach((item) => state.autoQueue.push(item));
    }
    if (newMajors.length) {
      state.majorPendingAlarm = true;
      if (state.islandState === 'approval_required' && !state.timelineState && !state.autoActive) {
        state.majorRenderSig = '';
      }
    }

    if (!state.timelineState) {
      const hasQueues = state.autoQueue.length > 0 || Boolean(state.autoActive) || state.majorQueue.length > 0;
      if (!hasQueues) {
        if (gapResult && onlyGapResults) {
          showGapAlert(gapResult);
          return;
        }
        state.majorPendingAlarm = false;
        state.majorRenderSig = '';
        resetToHealthyIdle();
        return;
      }
      pumpCityQueues();
    }
  }

  function showGapAlert(result) {
    clearAutoTimer();
    clearTimelineTimers();
    state.timelineToken += 1;
    state.timelineState = null;
    state.alert = null;
    state.activeStatus = null;
    state.islandState = 'gap';
    state.phase = 'ALERT';
    state.tone = 'warning';
    state.islandExpanded = true;
    state.detailsOpen = false;
    updateIslandHeader();
    renderGapBody(result);
    pulseVignette('warning');
  }

  function resetToHealthyIdle() {
    if (state.islandState === 'step_timeline' || state.islandState === 'auto_executing') return;
    clearAutoTimer();
    clearTimelineTimers();
    state.timelineToken += 1;
    state.timelineState = null;
    state.alert = null;
    state.islandExpanded = false;
    state.detailsOpen = false;
    clearBodyContent();
    if (state.activeStatus) {
      state.islandState = 'active_mitigation';
      state.phase = 'ACTIVE_MITIGATION_PILL';
      state.tone = 'emerald';
    } else {
      state.islandState = 'idle';
      state.phase = 'IDLE';
      state.tone = 'neutral';
    }
    updateIslandHeader();
    flushIslandLayout();
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Execution choreography · 3-step timeline synced to island, map & SCADA
  // ───────────────────────────────────────────────────────────────────────────
  function queuedExecutionItems() {
    const items = [];
    state.majorQueue.forEach((item) => { if (item) items.push(item); });
    state.autoQueue.forEach((item) => { if (item) items.push(item); });
    if (state.autoActive) items.push(state.autoActive);
    if (state.majorBatch && Array.isArray(state.majorBatch.items)) {
      state.majorBatch.items.forEach((item) => { if (item) items.push(item); });
    }
    if (state.alert && state.alert.majorItem) items.push(state.alert.majorItem);
    if (state.alert && state.alert.autoItem) items.push(state.alert.autoItem);
    return items;
  }

  function collectAction(actionId) {
    if (actionId) {
      const foundItem = queuedExecutionItems().find(
        (item) => item.action && String(item.action.action_id || '') === String(actionId)
      );
      if (foundItem) return foundItem.action;
    }
    const evaluation = state.lastEvaluation;
    if (!evaluation) return null;
    const all = [];
    if (evaluation.primary_action) all.push(evaluation.primary_action);
    if (Array.isArray(evaluation.results)) {
      evaluation.results.forEach((item) => {
        if (item && item.primary_action) all.push(item.primary_action);
      });
    }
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

  async function requestExecute(action, approved, evaluation) {
    const payload = {
      evaluation_id: String(evaluation && evaluation.evaluation_id ? evaluation.evaluation_id : ''),
      action_id: String(action.action_id),
      action_type: String(action.action_type),
      asset_id: String(action.target_asset_id || (evaluation && evaluation.asset_id) || ''),
      approved: Boolean(approved),
      operator: approved ? 'Control Room Operator' : 'GRIDMIND Autonomous Controller',
      execution_mode: normalizeExecutionMode(action)
    };
    const controller = new AbortController();
    state.execController = controller;
    try {
      return await fetchJson(
        `${state.bridgeUrl}/api/gridmind/execute`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify(payload)
        },
        EVAL_TIMEOUT_MS,
        controller,
        null
      );
    } catch (error) {
      return null;
    } finally {
      if (state.execController === controller) state.execController = null;
    }
  }

  function updateTimelineStage(activeIndex, noteText) {
    const tl = state.timelineState;
    if (!tl) return;
    const statuses = [0, 1, 2].map((index) => (
      activeIndex >= 3 || index < activeIndex
        ? 'done'
        : index === activeIndex
          ? 'active'
          : 'pending'
    ));
    tl.statuses = statuses;
    updateTimelineNodes(tl.nodes, statuses);
    if (tl.noteEl && noteText) tl.noteEl.textContent = noteText;
  }

  function scheduleTimeline(targetMs, startedAt, token, fn) {
    const elapsed = performance.now() - startedAt;
    const delay = Math.max(0, targetMs - elapsed);
    const id = window.setTimeout(() => {
      if (token !== state.timelineToken) return;
      fn();
    }, delay);
    state.timelineTimers.push(id);
    return id;
  }

  function startFlisrTelemetryRamp(token, assetId, execution) {
    const telemetry = window.GRIDMIND_TELEMETRY;
    if (!telemetry || typeof telemetry.applyMitigation !== 'function') return;
    const tieId = String(
      execution.flisr_tie_id ||
      (execution.map_effect && execution.map_effect.highlight_tie_id) ||
      'TIE-11'
    );
    const start = performance.now();
    let finished = false;
    const finish = () => {
      if (finished) return;
      finished = true;
      if (token !== state.timelineToken) return;
      try {
        telemetry.applyMitigation(assetId, {
          mode: 'flisr_restored',
          relief_scale: 1,
          highlight_tie_id: tieId
        });
      } catch (error) {
        // Ignore telemetry ramp completion errors.
      }
      if (state.timelineState) state.timelineState.telemetryRamped = true;
    };
    const step = () => {
      if (finished || token !== state.timelineToken) return;
      const progress = Math.min(1, Math.max(0, (performance.now() - start) / FLISR_TELEMETRY_RAMP_MS));
      if (progress > 0.001) {
        const eased = 1 - Math.pow(1 - progress, 2.2);
        try {
          telemetry.applyMitigation(assetId, {
            mode: 'flisr_restoring',
            relief_scale: eased,
            highlight_tie_id: tieId,
            ramp_ms: FLISR_TELEMETRY_RAMP_MS
          });
        } catch (error) {
          // Ignore transient refresh errors.
        }
      }
      if (progress >= 1) {
        finish();
        return;
      }
      const id = window.setTimeout(step, 250);
      state.timelineTimers.push(id);
    };
    step();
    if (state.timelineState) state.timelineState.finishTelemetryRamp = finish;
  }

  function finishExecutionTimeline() {
    const tl = state.timelineState;
    if (!tl) return;
    const execution = tl.execution || {};
    const action = tl.action || {};
    const ctx = tl.ctx && typeof tl.ctx === 'object' ? tl.ctx : {};
    const mitigatedAssetId = executionTargetAssetId(action, tl.evaluation || state.lastEvaluation, ctx, execution);
    if (mitigatedAssetId) {
      state.mitigatedAssets.set(mitigatedAssetId, chaosFaultGeneration(mitigatedAssetId));
    }
    state.lastExecution = execution;
    let activeLabel = activeLabelFor(action, execution);
    let batchShouldContinue = false;
    let batchFinished = false;

    if (ctx.autoItem) {
      const item = ctx.autoItem;
      if (state.autoSweep.active) {
        state.autoSweep.done += 1;
        state.autoSweep.healed += 1;
      }
      if (state.autoActive && state.autoActive.assetId === item.assetId) {
        state.autoActive = null;
      }
      if (state.autoSweep.healed >= 2) {
        activeLabel = `CITY-WIDE · ${state.autoSweep.healed} HEALED`;
      }
    }

    if (ctx.majorItem) {
      const item = ctx.majorItem;
      const idx = state.majorQueue.findIndex((entry) => entry.assetId === item.assetId);
      if (idx >= 0) state.majorQueue.splice(idx, 1);
      if (state.majorIndex >= state.majorQueue.length) {
        state.majorIndex = Math.max(0, state.majorQueue.length - 1);
      }
      state.majorRenderSig = '';
    }

    if (ctx.batchApproveAll && state.majorBatch) {
      state.majorBatch.done += 1;
      if (state.majorBatch.done >= state.majorBatch.total) {
        batchFinished = true;
        activeLabel = `CITY-WIDE · ${state.majorBatch.total} RESTORED`;
      }
      batchShouldContinue = !batchFinished;
    }

    state.activeStatus = {
      label: activeLabel,
      action,
      execution,
      result: tl.evaluation || state.lastEvaluation || null
    };
    state.alert = null;
    state.timelineState = null;
    state.islandState = 'active_mitigation';
    state.phase = 'ACTIVE_MITIGATION_PILL';
    state.tone = 'emerald';
    state.islandExpanded = false;
    state.detailsOpen = false;
    clearBodyContent();
    updateIslandHeader();
    flushIslandLayout();
    playSuccessSound();

    if (ctx.autoItem) {
      if (state.autoQueue.length > 0) {
        pumpCityQueues();
        return;
      }
      state.autoSweep.active = false;
      if (state.majorQueue.length > 0) {
        pumpCityQueues();
        return;
      }
      return;
    }

    if (ctx.batchApproveAll && state.majorBatch) {
      if (batchShouldContinue) {
        startNextMajorBatchItem();
        return;
      }
      if (batchFinished) {
        finishMajorBatch();
        return;
      }
    }

    if (ctx.majorItem && !ctx.batchApproveAll) {
      if (state.majorQueue.length > 0) {
        pumpCityQueues();
        return;
      }
      if (state.autoQueue.length > 0 || state.autoActive) {
        pumpCityQueues();
      }
    }
  }

  function showExecutionError(token, action, result, responseData, ctx) {
    if (token !== state.timelineToken) return;
    const context = ctx && typeof ctx === 'object' ? ctx : {};
    const mode = normalizeExecutionMode(action);
    const errorText = responseData && responseData.error
      ? String(responseData.error)
      : 'Execution request failed — bridge unreachable or rejected.';
    const snapshot = (context.autoItem && context.autoItem.snapshot) ||
      (context.majorItem && context.majorItem.snapshot) ||
      currentSnapshot();
    state.timelineState = null;
    if (context.autoItem) {
      if (state.autoActive && state.autoActive.assetId === context.autoItem.assetId) {
        state.autoActive = null;
      }
      state.autoSweep.active = false;
      state.heldAssetIds.add(context.autoItem.assetId);
    }
    if (context.batchApproveAll) {
      state.majorBatch = null;
      state.majorRenderSig = '';
    }
    state.islandState = mode === 'approval_required' ? 'approval_required' : 'alert';
    state.phase = 'ALERT';
    state.tone = alertTone(action);
    state.islandExpanded = true;
    updateIslandHeader();
    if (mode === 'approval_required') {
      const majorItem = context.majorItem || (state.alert && state.alert.majorItem) || null;
      renderExpandedAlert({
        result,
        action,
        tone: state.tone,
        steps: actionSteps(action, result),
        statuses: ['pending', 'pending', 'pending'],
        snapshot,
        banner: buildAlertBanner(result, action, snapshot),
        note: 'EXECUTION BLOCKED',
        error: errorText,
        targetAsset: majorItem ? majorItem.asset : null,
        showApprovalButtons: true,
        onExecute: ({ execute }) => {
          if (execute.disabled) return;
          execute.disabled = true;
          startExecutionTimeline(action, true, result, {
            majorItem,
            batchApproveAll: false
          });
        },
        onHold: () => holdFocusedMajor(majorItem ? majorItem.assetId : '')
      });
      return;
    }
    renderExpandedAlert({
      result,
      action,
      tone: state.tone,
      steps: actionSteps(action, result),
      statuses: ['pending', 'pending', 'pending'],
      snapshot,
      banner: buildAlertBanner(result, action, snapshot),
      note: 'EXECUTION BLOCKED',
      error: errorText,
      showApprovalButtons: false,
      showErrorHold: true
    });
  }

  async function startExecutionTimeline(action, approved, evaluationArg, contextArg) {
    if (state.status !== 'live' || !action) return null;
    const context = contextArg && typeof contextArg === 'object' ? contextArg : {};
    const evaluation = evaluationArg && typeof evaluationArg === 'object'
      ? evaluationArg
      : (state.lastEvaluation || {});
    const targetAssetId = executionTargetAssetId(action, evaluation, context);
    if (targetAssetId && isAssetMitigatedForCurrentFault(targetAssetId)) {
      // Already mitigated for this fault generation — never re-execute.
      return null;
    }
    const mode = normalizeExecutionMode(action);
    const steps = actionSteps(action, evaluation);
    const tone = alertTone(action);
    const snapshot =
      (context.autoItem && context.autoItem.snapshot) ||
      (context.majorItem && context.majorItem.snapshot) ||
      (state.alert && state.alert.snapshot) ||
      currentSnapshot();
    const sameAlert = Boolean(
      state.alert &&
      state.alert.action === action &&
      ((!context.autoItem) || state.alert.autoItem === context.autoItem) &&
      ((!context.majorItem) || state.alert.majorItem === context.majorItem)
    );
    clearAutoTimer();
    clearTimelineTimers();
    const token = ++state.timelineToken;
    const startedAt = performance.now();
    const progressText = context.autoItem ? autoProgressText(context.autoItem) : '';

    if (!sameAlert) {
      state.alert = {
        result: evaluation,
        action,
        key: `${String(evaluation.evaluation_id || '')}:${String(action.action_id || '')}`,
        mode,
        tone,
        steps,
        snapshot,
        banner: buildAlertBanner(evaluation, action, snapshot),
        asset: context.autoItem ? context.autoItem.asset : context.majorItem ? context.majorItem.asset : null,
        majorAssetId: context.majorItem ? context.majorItem.assetId : null,
        majorItem: context.majorItem || null,
        autoItem: context.autoItem || null,
        progressText
      };
    } else if (progressText) {
      state.alert.progressText = progressText;
    }
    state.timelineState = {
      token,
      action,
      evaluation,
      execution: null,
      steps,
      nodes: null,
      noteEl: null,
      statuses: ['active', 'pending', 'pending'],
      telemetryRamped: false,
      finishTelemetryRamp: null,
      ctx: context
    };
    state.islandState = 'step_timeline';
    state.phase = 'STEP_TIMELINE';
    state.tone = tone;
    state.islandExpanded = true;
    state.detailsOpen = false;
    updateIslandHeader();
    renderExpandedAlert({
      result: evaluation,
      action,
      tone,
      steps,
      statuses: ['active', 'pending', 'pending'],
      snapshot,
      banner: state.alert.banner,
      progressText: state.alert.progressText || '',
      note: 'EXECUTING · STEP 1 OF 3'
    });

    const response = await requestExecute(action, approved, evaluation);
    if (token !== state.timelineToken) return response && response.data ? response.data : null;
    if (!response || !response.ok || !response.data || response.data.ok !== true || response.data.executed !== true) {
      showExecutionError(token, action, evaluation, response && response.data, context);
      return response && response.data ? response.data : null;
    }
    const execution = response.data;
    const tl = state.timelineState;
    if (!tl) return execution;
    tl.execution = execution;
    state.lastExecution = execution;
    state.lastResult = execution;
    const mapMode = String(execution.map_effect && execution.map_effect.mode ? execution.map_effect.mode : '');
    const assetId = String(execution.asset_id || action.target_asset_id || evaluation.asset_id || '');
    const timings = mapMode === 'flisr_restored'
      ? TIMING_FLISR
      : mode === 'approval_required'
        ? TIMING_M2_OTHER
        : TIMING_AUTONOMOUS;

    // Keep the stage note in sync with whichever stage is currently visible.
    if (timings[1] <= performance.now() - startedAt) {
      updateTimelineStage(1, 'EXECUTING · STEP 2 OF 3');
    }

    scheduleTimeline(timings[1], startedAt, token, () => {
      updateTimelineStage(1, 'EXECUTING · STEP 2 OF 3');
      if (mapMode === 'flisr_restored') {
        const chaos = window.GRIDMIND_CHAOS;
        if (chaos && typeof chaos.energizeFlisrTie === 'function') {
          try {
            chaos.energizeFlisrTie(assetId, execution);
          } catch (error) {
            // Best-effort map tie glow.
          }
        }
      }
    });

    scheduleTimeline(timings[2], startedAt, token, () => {
      updateTimelineStage(2, 'EXECUTING · STEP 3 OF 3');
      if (mapMode === 'flisr_restored') {
        const chaos = window.GRIDMIND_CHAOS;
        if (chaos && typeof chaos.applyFlisrRestoration === 'function') {
          try {
            chaos.applyFlisrRestoration(assetId, execution, { deferTelemetry: true });
          } catch (error) {
            // Best-effort map restoration.
          }
        }
        startFlisrTelemetryRamp(token, assetId, execution);
      } else {
        applyMapEffect(execution);
        if (state.timelineState) state.timelineState.applied = true;
      }
    });

    scheduleTimeline(timings[3], startedAt, token, () => {
      const activeTimeline = state.timelineState;
      if (!activeTimeline) return;
      if (mapMode === 'flisr_restored' && typeof activeTimeline.finishTelemetryRamp === 'function' && !activeTimeline.telemetryRamped) {
        activeTimeline.finishTelemetryRamp();
      }
      updateTimelineStage(3, 'MITIGATION COMPLETE');
      const collapseId = window.setTimeout(() => {
        if (token !== state.timelineToken) return;
        finishExecutionTimeline();
      }, 60);
      state.timelineTimers.push(collapseId);
    });

    return execution;
  }

  function holdAlert() {
    if (state.alert && state.alert.majorAssetId) {
      return holdFocusedMajor(state.alert.majorAssetId);
    }
    if (!state.alert) return false;
    state.cardSuppressed = true;
    clearVignette();
    cancelActiveWork({ clearActive: false, collapse: true });
    resetToCompactForStatus();
    return true;
  }

  function dismissCard() {
    if (state.islandState === 'active_mitigation' && state.islandExpanded) {
      collapseActiveDetails();
      return true;
    }
    if (state.islandState === 'gap') {
      state.alert = null;
      state.islandExpanded = false;
      state.detailsOpen = false;
      clearBodyContent();
      resetToHealthyIdle();
      pumpCityQueues();
      return true;
    }
    if (state.alert || state.islandState === 'approval_required' || state.islandState === 'auto_executing' || state.islandState === 'step_timeline') {
      return holdAlert();
    }
    if (state.activeStatus) return true;
    return true;
  }

  async function approveAction(actionId) {
    if (state.status !== 'live') return null;
    const item = queuedExecutionItems().find(
      (entry) => entry.action && String(entry.action.action_id || '') === String(actionId || '')
    );
    if (item && item.action && item.action.action_id && item.action.action_type) {
      const mode = normalizeExecutionMode(item.action);
      return startExecutionTimeline(item.action, mode === 'approval_required', item.result, {
        majorItem: mode === 'approval_required' ? item : null,
        autoItem: mode === 'autonomous' ? item : null,
        batchApproveAll: false
      });
    }
    const results = state.lastBatchResult && Array.isArray(state.lastBatchResult.results)
      ? state.lastBatchResult.results
      : [];
    const found = results.find(
      (entry) =>
        entry &&
        entry.primary_action &&
        String(entry.primary_action.action_id || '') === String(actionId || '')
    );
    if (found) {
      const mode = normalizeExecutionMode(found.primary_action);
      return startExecutionTimeline(found.primary_action, mode === 'approval_required', found);
    }
    const action = collectAction(actionId);
    if (!action || !action.action_id || !action.action_type) return null;
    const evaluation = state.lastEvaluation || {};
    const mode = normalizeExecutionMode(action);
    return startExecutionTimeline(action, mode === 'approval_required', evaluation);
  }

  function resetAndEvaluate() {
    if (state.status !== 'live') return;
    state.cardSuppressed = false;
    evaluateNow();
  }

  // ───────────────────────────────────────────────────────────────────────────
  // Events
  // ───────────────────────────────────────────────────────────────────────────
  function updateHudCenter() {
    if (typeof window === 'undefined' || typeof document === 'undefined') return;
    if (window.innerWidth <= 768) {
      document.documentElement.style.setProperty('--gm-hud-center', '50vw');
      document.body.style.setProperty('--gm-hud-center', '50vw');
    }
  }

  function bindEvents() {
    installAudioGestureUnlock();
    updateHudCenter();
    window.addEventListener('resize', updateHudCenter);
    if (dom.pill) {
      dom.pill.addEventListener('click', (event) => {
        if (event) event.preventDefault();
        unlockAudio();
        if (state.enabled) {
          setEnabled(false);
        } else {
          setEnabled(true);
        }
      });
    }
    if (dom.pillActive) {
      dom.pillActive.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        unlockAudio();
        toggleActiveDetails();
      });
    }
    if (dom.audioBtn) {
      dom.audioBtn.addEventListener('click', (event) => {
        event.preventDefault();
        if (state.muted) {
          setMuted(false);
          playUnmuteTick();
        } else {
          unlockAudio();
          setMuted(true);
        }
      });
    }
    if (dom.expandBtn) {
      dom.expandBtn.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        toggleActiveDetails();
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
        unlockAudio();
        setEnabled(true);
      });
    }
    if (dom.connectBtn) {
      dom.connectBtn.addEventListener('click', () => {
        unlockAudio();
        connectCustomBridge(dom.bridgeInput ? dom.bridgeInput.value : '');
      });
    }
    if (dom.bridgeInput) {
      dom.bridgeInput.addEventListener('keydown', (event) => {
        if (event.key !== 'Enter') return;
        event.preventDefault();
        unlockAudio();
        connectCustomBridge(dom.bridgeInput.value);
      });
      dom.bridgeInput.addEventListener('input', () => {
        dom.bridgeInput.removeAttribute('aria-invalid');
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
      if (event.key !== 'Escape') return;
      if (dom.popover && !dom.popover.hidden) {
        event.preventDefault();
        setOfflinePopoverVisible(false);
        if (dom.pill && typeof dom.pill.focus === 'function') dom.pill.focus();
        return;
      }
      if (state.activeStatus && state.islandExpanded) {
        event.preventDefault();
        collapseActiveDetails();
      }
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
    window.addEventListener('gridmind:fault-changed', (event) => {
      const detail = event && event.detail && typeof event.detail === 'object' ? event.detail : {};
      const type = String(detail.type || '');
      const assetId = detail.assetId ? String(detail.assetId) : '';
      if (type === 'restore-all') {
        handleRestoreAllCityState();
        return;
      }
      if (type === 'restore') {
        if (assetId) {
          state.mitigatedAssets.delete(assetId);
          removeAssetFromCityQueues(assetId);
          state.heldAssetIds.delete(assetId);
        } else {
          state.mitigatedAssets.clear();
        }
        state.cardSuppressed = false;
        if (state.status === 'live') evaluateNow();
        return;
      }
      if (type === 'trigger') {
        if (assetId) {
          state.mitigatedAssets.delete(assetId);
          state.heldAssetIds.delete(assetId);
          removeAssetFromCityQueues(assetId);
        }
        state.cardSuppressed = false;
        if (state.status === 'live') {
          if (state.islandState === 'gap') {
            state.alert = null;
            state.islandExpanded = false;
            state.detailsOpen = false;
            clearBodyContent();
            state.islandState = 'idle';
            state.phase = 'IDLE';
            state.tone = 'neutral';
            updateIslandHeader();
          }
          evaluateNow();
        }
        return;
      }
    });
    window.addEventListener('gridmind:chaoschange', (event) => {
      const detail = event && event.detail && typeof event.detail === 'object' ? event.detail : {};
      const type = String(detail.type || '');
      if (type === 'mitigation') {
        // Internal map/telemetry synchronization; keep timeline/active pill intact.
        return;
      }
      if (type === 'restore' || type === 'trigger') {
        // Dedicated fault-changed events drive city-wide queue synchronization.
        return;
      }
      if (type === 'transition') {
        if (state.islandState === 'step_timeline' || state.islandState === 'auto_executing') return;
        if (state.islandState === 'approval_required') return;
        if (state.cardSuppressed) return;
        resetAndEvaluate();
      }
    });
    const mapApi = window.GRIDMIND_MAP;
    if (mapApi && typeof mapApi.on === 'function') {
      const onSelection = (event) => {
        if (state.status !== 'live') return;
        const detail = event && typeof event === 'object' ? event : {};
        const asset = detail.asset && typeof detail.asset === 'object' ? detail.asset : null;
        const building = detail.building && typeof detail.building === 'object' ? detail.building : null;
        const selectedId = String(
          detail.assetId ||
          detail.buildingId ||
          (asset && asset.id) ||
          (building && building.id) ||
          ''
        );
        if (selectedId) state.heldAssetIds.delete(selectedId);
        state.cardSuppressed = false;
        evaluateNow();
      };
      const onPopupClose = () => {
        if (state.status !== 'live') return;
        state.cardSuppressed = false;
        evaluateNow();
      };
      try {
        mapApi.on('assetselect', onSelection);
        mapApi.on('buildingselect', onSelection);
        mapApi.on('popupclose', onPopupClose);
      } catch (error) {
        // Map event bus unavailable; chaos events still drive evaluation.
      }
    }
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden && state.status === 'live') {
        updateIslandHeader();
        evaluateNow();
      }
    });
  }

  function getBridgeUrl() {
    return state.bridgeUrl;
  }

  function setBridgeUrl(url) {
    const normalized = normalizeBridgeUrl(url);
    if (!normalized) return state.bridgeUrl;
    state.overrideUrl = normalized;
    state.bridgeUrl = normalized;
    if (state.status === 'offline') setOfflinePopoverVisible(true);
    return state.bridgeUrl;
  }

  function setCloudUrl(url) {
    const normalized = normalizeBridgeUrl(url);
    state.cloudUrl = normalized;
    if (dom.bridgeInput) {
      dom.bridgeInput.placeholder = normalized || DEFAULT_CLOUD_PLACEHOLDER;
    }
    return state.cloudUrl;
  }

  function getCloudUrl() {
    return state.cloudUrl;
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

  state.cloudUrl = normalizeBridgeUrl(CLOUD_BRIDGE_URL);
  state.bridgeUrl = resolveInitialBridgeUrl();
  cacheDom();
  bindEvents();
  updateIslandHeader();
  setOfflinePopoverVisible(false);
  resetToCompactForStatus();

  window.GRIDMIND_BRIDGE = {
    version: '6.2-real-bridge',
    setEnabled,
    isEnabled,
    getStatus,
    getBridgeUrl,
    setBridgeUrl,
    setCloudUrl,
    getCloudUrl,
    evaluateNow,
    approveAction,
    dismissCard,
    getLastResult,
    getHealth,
    setMuted,
    isMuted,
    testAudio
  };
})();
