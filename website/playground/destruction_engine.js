/*
 * GRIDMIND · Step 3B Destruction & Edge-Case Arsenal
 * Pure raw fault injection, 6-tier downstream blackout propagation and
 * physically authentic transient SCADA overrides. No AI defense, alert strip
 * or FLISR approval controls are implemented in this module.
 */
(function () {
  'use strict';

  const TOPO = () => window.GRIDMIND_TOPOLOGY || null;
  const CONNECTOR = () => window.GRIDMIND_BUILDING_CONNECTOR || null;
  const TELEM = () => window.GRIDMIND_TELEMETRY || null;
  const MAP = () => window.GRIDMIND_MAP || null;

  const FILTERS = [
    { id: 'all', label: 'All' },
    { id: 'short', label: 'Short-Circuit' },
    { id: 'thermal', label: 'Thermal/Load' },
    { id: 'weather', label: 'Weather' },
    { id: 'powercyber', label: 'Power/Cyber' }
  ];

  const TOOLS = [
    {
      id: 'fault_3ph',
      label: '3PH Bolted Fault',
      filter: 'short',
      mode: 'blackout',
      physics: '3ph',
      base: {
        vR: 0.08,
        vY: 0.08,
        vB: 0.08,
        voltagePu: 0.08,
        currentScale: 9.5,
        thdI: 8.5,
        thdV: 2.6,
        imbalancePct: 2.5,
        powerScale: 0.72,
        hotSpotC: 62
      },
      timeline: [
        {
          at: 2000,
          phase: 'trip',
          tripped: true,
          patch: {
            outage: true,
            breakerOpen: true,
            blackout: true,
            powerScale: 0,
            voltagePu: 0,
            vR: 0,
            vY: 0,
            vB: 0,
            currentScale: 0,
            thdI: 0,
            thdV: 0
          }
        }
      ]
    },
    {
      id: 'fault_slg',
      label: 'SLG Fault (R-G)',
      filter: 'short',
      mode: 'blackout',
      physics: 'slg',
      base: {
        vR: 0.16,
        vY: 1.22,
        vB: 1.22,
        voltagePu: 0.867,
        currentScale: 6.5,
        phaseCurrentScale: { r: 1, y: 0.16, b: 0.14, n: 1.9 },
        imbalancePct: 42,
        thdI: 9.5,
        thdV: 4.2,
        powerScale: 0.78,
        hotSpotC: 60
      },
      timeline: [
        {
          at: 1600,
          phase: 'trip',
          tripped: true,
          patch: {
            outage: true,
            breakerOpen: true,
            blackout: true,
            powerScale: 0,
            voltagePu: 0,
            vR: 0,
            vY: 0,
            vB: 0,
            currentScale: 0,
            thdI: 0,
            thdV: 0
          }
        }
      ]
    },
    {
      id: 'fault_ll',
      label: 'L-L Fault (R-Y)',
      filter: 'short',
      mode: 'blackout',
      physics: 'll',
      base: {
        vR: 0.45,
        vY: 0.45,
        vB: 1.0,
        voltagePu: 0.633,
        currentScale: 7.5,
        phaseCurrentScale: { r: 1, y: 1, b: 0.16, n: 0.55 },
        imbalancePct: 36,
        thdI: 8.2,
        thdV: 3.8,
        powerScale: 0.7,
        hotSpotC: 60
      },
      timeline: [
        {
          at: 1600,
          phase: 'trip',
          tripped: true,
          patch: {
            outage: true,
            breakerOpen: true,
            blackout: true,
            powerScale: 0,
            voltagePu: 0,
            vR: 0,
            vY: 0,
            vB: 0,
            currentScale: 0,
            thdI: 0,
            thdV: 0
          }
        }
      ]
    },
    {
      id: 'fault_hif',
      label: 'High-Z Arc Fault',
      filter: 'short',
      mode: 'fault',
      physics: 'hif',
      base: {
        vR: 0.96,
        vY: 0.96,
        vB: 0.96,
        voltagePu: 0.96,
        arcCurrentA: 25,
        currentScale: 0.12,
        thdI: 22,
        thdV: 7.5,
        imbalancePct: 8,
        powerScale: 0.9,
        hotSpotC: 48
      }
    },
    {
      id: 'breaker_trip',
      label: 'Breaker Trip',
      filter: 'short',
      mode: 'blackout',
      physics: 'breaker',
      initialPhase: 'trip',
      initialTripped: true,
      base: {
        outage: true,
        breakerOpen: true,
        blackout: true,
        powerScale: 0,
        voltagePu: 0,
        vR: 0,
        vY: 0,
        vB: 0,
        currentScale: 0,
        thdI: 0,
        thdV: 0,
        imbalancePct: 0
      }
    },
    {
      id: 'open_neutral',
      label: 'Open Neutral',
      filter: 'short',
      mode: 'fault',
      physics: 'neutral',
      base: {
        vR: 1.226,
        vY: 0.985,
        vB: 0.704,
        voltagePu: 0.972,
        imbalancePct: 38.5,
        phaseCurrentScale: { r: 1.38, y: 0.83, b: 0.46, n: 6.5 },
        currentScale: 1.2,
        thdI: 6.4,
        thdV: 2.4,
        powerScale: 1.02,
        hotSpotC: 58
      }
    },
    {
      id: 'thermal_meltdown',
      label: 'Thermal Meltdown',
      filter: 'thermal',
      mode: 'blackout',
      physics: 'thermal',
      base: {
        powerScale: 1.65,
        currentScale: 1.7,
        hotSpotC: 132,
        oilC: 108,
        thdI: 7.5,
        thdV: 4.5,
        vR: 0.935,
        vY: 0.93,
        vB: 0.925,
        voltagePu: 0.93,
        imbalancePct: 5
      },
      timeline: [
        {
          at: 4000,
          phase: 'trip',
          tripped: true,
          patch: {
            outage: true,
            breakerOpen: true,
            blackout: true,
            powerScale: 0,
            voltagePu: 0,
            vR: 0,
            vY: 0,
            vB: 0,
            currentScale: 0,
            thdI: 0,
            thdV: 0
          }
        }
      ]
    },
    {
      id: 'surge_200',
      label: '200% Peak Surge',
      filter: 'thermal',
      mode: 'brownout',
      physics: 'surge',
      base: {
        powerScale: 2.0,
        currentScale: 2.0,
        vR: 0.84,
        vY: 0.84,
        vB: 0.84,
        voltagePu: 0.84,
        hotSpotC: 99,
        oilC: 82,
        thdI: 8.5,
        thdV: 5.2,
        imbalancePct: 6.5
      }
    },
    {
      id: 'insulation_fail',
      label: 'Insulation Failure',
      filter: 'thermal',
      mode: 'blackout',
      physics: 'insulation',
      base: {
        powerScale: 1.28,
        currentScale: 2.4,
        thdI: 14.5,
        thdV: 7.2,
        hotSpotC: 106,
        oilC: 88,
        vR: 0.94,
        vY: 0.94,
        vB: 0.94,
        voltagePu: 0.94,
        imbalancePct: 9
      },
      timeline: [
        {
          at: 2200,
          phase: 'trip',
          tripped: true,
          patch: {
            outage: true,
            breakerOpen: true,
            blackout: true,
            powerScale: 0,
            voltagePu: 0,
            vR: 0,
            vY: 0,
            vB: 0,
            currentScale: 0
          }
        }
      ]
    },
    {
      id: 'cascade_blackout',
      label: 'Cascade Blackout',
      filter: 'thermal',
      mode: 'blackout',
      physics: 'cascade',
      cascade: true,
      initialPhase: 'trip',
      initialTripped: true,
      base: {
        outage: true,
        breakerOpen: true,
        blackout: true,
        powerScale: 0,
        voltagePu: 0,
        vR: 0,
        vY: 0,
        vB: 0,
        currentScale: 0,
        thdI: 0,
        thdV: 0,
        hotSpotC: 88,
        oilC: 66
      }
    },
    {
      id: 'cyclone_strike',
      label: 'Cyclone Strike',
      filter: 'weather',
      mode: 'blackout',
      physics: 'cyclone',
      initialPhase: 'flicker',
      base: {
        powerScale: 0.72,
        voltagePu: 0.87,
        vR: 0.87,
        vY: 0.87,
        vB: 0.87,
        currentScale: 3.2,
        thdI: 12,
        thdV: 8.5,
        imbalancePct: 14,
        hotSpotC: 52
      },
      timeline: [
        {
          at: 450,
          phase: 'off',
          tripped: true,
          patch: {
            outage: true,
            breakerOpen: true,
            blackout: true,
            powerScale: 0,
            voltagePu: 0.03,
            vR: 0.03,
            vY: 0.03,
            vB: 0.03,
            currentScale: 0,
            thdI: 1,
            thdV: 1
          }
        },
        {
          at: 900,
          phase: 'reclose',
          tripped: false,
          patch: {
            outage: false,
            breakerOpen: false,
            blackout: false,
            powerScale: 0.6,
            voltagePu: 0.93,
            vR: 0.93,
            vY: 0.93,
            vB: 0.93,
            currentScale: 2.2,
            thdI: 9,
            thdV: 6
          }
        },
        {
          at: 1350,
          phase: 'trip',
          tripped: true,
          patch: {
            outage: true,
            breakerOpen: true,
            blackout: true,
            powerScale: 0,
            voltagePu: 0,
            vR: 0,
            vY: 0,
            vB: 0,
            currentScale: 0,
            thdI: 0,
            thdV: 0
          }
        }
      ]
    },
    {
      id: 'monsoon_flood',
      label: 'Monsoon Flood',
      filter: 'weather',
      mode: 'blackout',
      physics: 'flood',
      base: {
        powerScale: 0.78,
        voltagePu: 0.72,
        vR: 0.72,
        vY: 0.72,
        vB: 0.72,
        currentScale: 1.35,
        thdI: 11,
        thdV: 6.5,
        imbalancePct: 8,
        hotSpotC: 64,
        oilC: 52
      },
      timeline: [
        {
          at: 2000,
          phase: 'trip',
          tripped: true,
          patch: {
            outage: true,
            breakerOpen: true,
            blackout: true,
            powerScale: 0,
            voltagePu: 0,
            vR: 0,
            vY: 0,
            vB: 0,
            currentScale: 0
          }
        }
      ]
    },
    {
      id: 'lightning_strike',
      label: 'Lightning Impulse',
      filter: 'weather',
      mode: 'blackout',
      physics: 'lightning',
      base: {
        powerScale: 1.15,
        voltagePu: 1.48,
        vR: 1.48,
        vY: 1.48,
        vB: 1.48,
        currentScale: 6.5,
        thdI: 28,
        thdV: 28,
        imbalancePct: 5,
        hotSpotC: 72
      },
      timeline: [
        {
          at: 900,
          phase: 'trip',
          tripped: true,
          patch: {
            outage: true,
            breakerOpen: true,
            blackout: true,
            powerScale: 0,
            voltagePu: 0,
            vR: 0,
            vY: 0,
            vB: 0,
            currentScale: 0,
            thdI: 0,
            thdV: 0
          }
        }
      ]
    },
    {
      id: 'voltage_collapse',
      label: 'Voltage Collapse',
      filter: 'powercyber',
      mode: 'brownout',
      physics: 'collapse',
      base: {
        powerScale: 0.82,
        voltagePu: 0.78,
        vR: 0.78,
        vY: 0.78,
        vB: 0.78,
        currentScale: 1.12,
        pf: 0.78,
        thdI: 5.5,
        thdV: 3.5,
        imbalancePct: 6,
        hotSpotC: 58,
        oilC: 46
      }
    },
    {
      id: 'freq_plunge',
      label: 'Freq Plunge (48.7 Hz)',
      filter: 'powercyber',
      mode: 'brownout',
      physics: 'freq',
      base: {
        frequencyHz: 48.65,
        voltagePu: 0.968,
        vR: 0.968,
        vY: 0.968,
        vB: 0.968,
        powerScale: 0.94,
        currentScale: 1.05,
        thdI: 5.2,
        thdV: 3.1,
        imbalancePct: 4.5,
        hotSpotC: 56,
        oilC: 44
      }
    },
    {
      id: 'harmonic_storm',
      label: 'Harmonic Storm',
      filter: 'powercyber',
      mode: 'fault',
      physics: 'harmonic',
      base: {
        voltagePu: 0.96,
        vR: 0.97,
        vY: 0.95,
        vB: 0.96,
        powerScale: 1.08,
        currentScale: 1.18,
        thdI: 24,
        thdV: 24,
        imbalancePct: 11,
        hotSpotC: 61,
        oilC: 48
      }
    },
    {
      id: 'ntl_theft',
      label: 'NTL Bypass / Theft',
      filter: 'powercyber',
      mode: 'brownout',
      physics: 'ntl',
      base: {
        powerScale: 1.65,
        currentScale: 1.68,
        voltagePu: 0.955,
        vR: 0.96,
        vY: 0.95,
        vB: 0.955,
        imbalancePct: 14.5,
        ntlRisk: 48,
        ntlPct: 48,
        ntlLoss: 13.8,
        thdI: 9.2,
        thdV: 4.4,
        hotSpotC: 66,
        oilC: 52
      }
    },
    {
      id: 'cyber_fdi',
      label: 'Cyber FDI / Comms Cut',
      derLabel: 'Cloud Crash / BESS Runaway',
      filter: 'powercyber',
      mode: 'fault',
      physics: 'cyber',
      base: {
        voltagePu: 1.0,
        vR: 1.0,
        vY: 1.0,
        vB: 1.0,
        powerScale: 1.35,
        currentScale: 1.6,
        thdI: 19.5,
        thdV: 11.5,
        imbalancePct: 17,
        frequencyHz: 49.4,
        hotSpotC: 58,
        oilC: 46
      },
      derBase: {
        powerScale: 2.4,
        socPct: 6,
        efficiency: 61.5,
        envPct: 96,
        voltagePu: 1.06,
        vR: 1.07,
        vY: 1.05,
        vB: 1.06,
        currentScale: 2.2,
        thdI: 21,
        thdV: 13,
        frequencyHz: 48.9,
        imbalancePct: 21,
        hotSpotC: 74,
        oilC: 58
      }
    },
    {
      id: 'single_phasing',
      label: 'Single-Phasing (Blown HV Fuse)',
      filter: 'short',
      mode: 'brownout',
      physics: 'single_phase',
      base: {
        vR: 0,
        vY: 0.95,
        vB: 0.93,
        voltagePu: 0.6266667,
        powerScale: 1.1,
        currentScale: 1.72,
        phaseCurrentScale: { r: 0, y: 1, b: 0.98, n: 0.65 },
        imbalancePct: 45,
        hotSpotC: 112,
        oilC: 84,
        thdI: 6.8,
        thdV: 3.4,
        pf: 0.9
      }
    },
    {
      id: 'ferroresonance',
      label: 'Ferroresonance Surge',
      filter: 'short',
      mode: 'brownout',
      physics: 'ferro',
      base: {
        vR: 1.86,
        vY: 1.52,
        vB: 0.68,
        voltagePu: 1.3533333,
        powerScale: 1.04,
        currentScale: 1.28,
        imbalancePct: 46,
        thdI: 21.5,
        thdV: 25.5,
        hotSpotC: 106,
        oilC: 78,
        pf: 0.86
      }
    },
    {
      id: 'sympathetic_trip',
      label: 'Sympathetic Relay Trip',
      filter: 'short',
      mode: 'blackout',
      physics: 'sympathetic',
      initialPhase: 'trip',
      initialTripped: true,
      base: {
        outage: true,
        breakerOpen: true,
        blackout: true,
        powerScale: 0,
        voltagePu: 0,
        vR: 0,
        vY: 0,
        vB: 0,
        currentScale: 0,
        thdI: 0,
        thdV: 0,
        imbalancePct: 0,
        hotSpotC: 54,
        oilC: 42
      }
    },
    {
      id: 'ev_stampede',
      label: 'EV Charger Stampede',
      filter: 'thermal',
      mode: 'brownout',
      physics: 'ev_stampede',
      base: {
        powerScale: 1.75,
        currentScale: 1.8,
        vR: 0.875,
        vY: 0.87,
        vB: 0.865,
        voltagePu: 0.87,
        hotSpotC: 122,
        oilC: 99,
        thdI: 19.5,
        thdV: 7.2,
        imbalancePct: 7.5,
        pf: 0.9
      },
      timeline: [
        {
          at: 5000,
          mode: 'blackout',
          phase: 'trip',
          tripped: true,
          patch: {
            outage: true,
            breakerOpen: true,
            blackout: true,
            powerScale: 0,
            voltagePu: 0,
            vR: 0,
            vY: 0,
            vB: 0,
            currentScale: 0,
            thdI: 0,
            thdV: 0
          }
        }
      ]
    },
    {
      id: 'der_backfeed',
      label: 'DER Backfeed / Islanding',
      filter: 'powercyber',
      mode: 'brownout',
      physics: 'backfeed',
      base: {
        reversePower: true,
        powerScale: 0.55,
        vR: 1.16,
        vY: 1.15,
        vB: 1.17,
        voltagePu: 1.16,
        frequencyHz: 50.85,
        thdI: 11.5,
        thdV: 9.5,
        imbalancePct: 5.5,
        pf: 0.9,
        hotSpotC: 58,
        oilC: 46,
        currentScale: 1.15
      }
    },
    {
      id: 'pv_overvoltage',
      label: 'Reverse Power / PV Overvoltage',
      filter: 'powercyber',
      mode: 'brownout',
      physics: 'pv_overvoltage',
      base: {
        reversePower: true,
        powerScale: 0.62,
        vR: 1.165,
        vY: 1.155,
        vB: 1.16,
        voltagePu: 1.16,
        frequencyHz: 50.12,
        thdI: 12.5,
        thdV: 8.6,
        imbalancePct: 4.2,
        pf: 0.92,
        hotSpotC: 56,
        oilC: 44,
        currentScale: 1.1
      }
    }
  ];

  const TOOL_BY_ID = new Map(TOOLS.map((tool) => [tool.id, tool]));
  const MODE_RANK = { flisr_restored: 0.5, brownout: 1, fault: 2, blackout: 3 };

  const state = {
    dockOpen: false,
    filter: 'all',
    selected: null,
    activeFaults: new Map(),
    mitigations: new Map(),
    faultGenerations: new Map(),
    lastSummary: {
      activeFaults: 0,
      blackedOutNodeCount: 0,
      blackedOutEdgeCount: 0,
      blackedOutHomeCount: 0,
      affectedNodeCount: 0,
      affectedEdgeCount: 0,
      affectedHomeCount: 0,
      faults: []
    },
    refreshGuard: false
  };

  let dockEl = null;
  let pillsEl = null;
  let damageEl = null;
  let restoreSelectedBtn = null;
  let restoreAllBtn = null;
  let graphsBtn = null;
  let dockCloseBtn = null;
  let filterEls = [];

  function cloneBase(raw) {
    const out = { ...(raw || {}) };
    if (out.phaseCurrentScale && typeof out.phaseCurrentScale === 'object') {
      out.phaseCurrentScale = { ...out.phaseCurrentScale };
    }
    return out;
  }

  function toolLabel(tool, suite) {
    if (tool.id === 'cyber_fdi' && suite === 'der') return tool.derLabel || tool.label;
    return tool.label;
  }

  function toolBase(tool, suite) {
    let base = cloneBase(typeof tool.base === 'function' ? tool.base(suite) : tool.base);
    if (tool.derBase && suite === 'der') {
      base = { ...base, ...cloneBase(typeof tool.derBase === 'function' ? tool.derBase(suite) : tool.derBase) };
    }
    return base;
  }

  function suiteForInfo(info) {
    if (!info) return 'building';
    if (info.suite) return info.suite;
    if (info.type === 'building') return 'building';
    const subject = info.subject || info;
    if (subject && (subject.classification || subject.loadKw !== undefined || subject.metered !== undefined && subject.streetDtId !== undefined && !subject.kind)) {
      return 'building';
    }
    const kind = String(subject.kind || info.kind || info.category || '');
    if (kind === 'power_plant' || kind === 'eht_gate') return 'plant';
    if (kind === 'substation_400' || kind === 'substation_230' || kind === 'substation_110' || kind === 'distribution_33') return 'substation';
    if (kind === 'street_dt' || kind === 'ward_dt') return 'dt';
    if (kind === 'der_solar' || kind === 'der_wind' || kind === 'der_bess' || kind === 'der') return 'der';
    if (kind === 'building') return 'building';
    return 'substation';
  }

  function coordsOf(info) {
    if (!info) return null;
    const subject = info.subject || info;
    const raw = info.coordinates || subject.coordinates;
    if (Array.isArray(raw) && raw.length >= 2 && Number.isFinite(Number(raw[0])) && Number.isFinite(Number(raw[1]))) {
      return [Number(raw[0]), Number(raw[1])];
    }
    const lng = Number(info.lng !== undefined ? info.lng : subject.lng);
    const lat = Number(info.lat !== undefined ? info.lat : subject.lat);
    if (Number.isFinite(lng) && Number.isFinite(lat)) return [lng, lat];
    return null;
  }

  function normaliseSelection(selection) {
    if (!selection) return null;
    const subject = selection.subject || selection.building || selection.asset || selection;
    const id = String(selection.id || subject.id || selection.assetId || selection.buildingId || '');
    if (!id) return null;
    const suite = suiteForInfo(selection);
    const name = subject.name || selection.name || subject.label || id;
    return {
      id,
      suite,
      name,
      type: selection.type || (suite === 'building' ? 'building' : 'asset'),
      coordinates: coordsOf(selection),
      subject
    };
  }

  function resolveTargetById(id) {
    const rawId = String(id || '');
    if (!rawId) return null;
    const connector = CONNECTOR();
    if (connector && typeof connector.getBuildingInfoById === 'function') {
      const info = connector.getBuildingInfoById(rawId);
      if (info) {
        return {
          id: rawId,
          suite: 'building',
          name: info.name || `${rawId} ${info.classification || 'Building'}`,
          type: 'building',
          coordinates: coordsOf(info),
          subject: info
        };
      }
    }
    const mapApi = MAP();
    if (mapApi && typeof mapApi.getAsset === 'function') {
      const asset = mapApi.getAsset(rawId);
      if (asset) {
        const norm = normaliseSelection({ id: rawId, type: 'asset', asset, subject: asset, coordinates: asset.coordinates });
        if (norm) return norm;
      }
    }
    const topo = TOPO();
    if (topo) {
      const node = topo.getNode(rawId) || (topo.streetDts && topo.streetDts.get(rawId));
      if (node) {
        const norm = normaliseSelection({ id: rawId, type: 'asset', asset: node, subject: node, coordinates: node.coordinates });
        if (norm) return norm;
      }
    }
    return null;
  }

  function currentSelected() {
    if (state.selected && state.selected.id) return state.selected;
    const mapApi = MAP();
    if (mapApi && typeof mapApi.getSelectedAsset === 'function') {
      const sel = mapApi.getSelectedAsset();
      if (sel && sel.id) {
        const norm = normaliseSelection(sel);
        if (norm) return norm;
      }
    }
    const telem = TELEM();
    if (telem && typeof telem.getActiveAsset === 'function') {
      const active = telem.getActiveAsset();
      if (active && active.id) {
        return {
          id: String(active.id),
          suite: active.suite || 'asset',
          name: active.name || String(active.id),
          type: active.suite === 'building' ? 'building' : 'asset',
          coordinates: null,
          subject: active
        };
      }
    }
    return null;
  }

  function nodeCoordinates(id) {
    if (!id) return null;
    const topo = TOPO();
    if (topo) {
      const node = topo.getNode(id) || (topo.streetDts && topo.streetDts.get(id));
      if (node) {
        const c = coordsOf({ coordinates: node.coordinates, lng: node.lng, lat: node.lat });
        if (c) return c;
      }
    }
    const mapApi = MAP();
    if (mapApi && typeof mapApi.getAsset === 'function') {
      const asset = mapApi.getAsset(id);
      if (asset) {
        const c = coordsOf({ coordinates: asset.coordinates });
        if (c) return c;
      }
    }
    return null;
  }

  function collectCascadePeers(targetId, roots) {
    const topo = TOPO();
    if (!topo) return;
    const node = topo.getNode(targetId) || (topo.streetDts && topo.streetDts.get(targetId));
    const zoneId = node && node.zoneId ? String(node.zoneId) : null;
    const tier = node ? Number(node.graphTier || node.tier || 5) : 5;
    const kinds = [
      'substation_110',
      'distribution_33',
      'substation_230',
      'substation_400',
      'power_plant',
      'eht_gate',
      'der_solar',
      'der_wind',
      'der_bess',
      'ward_dt'
    ];
    if (topo.nodes && typeof topo.nodes.forEach === 'function') {
      topo.nodes.forEach((n, id) => {
        if (!n || id === targetId) return;
        if (zoneId && String(n.zoneId || '') !== zoneId) return;
        const kind = String(n.kind || '');
        if (!kinds.includes(kind)) return;
        const nt = Number(n.graphTier || n.tier || 0);
        if (nt >= tier) roots.add(id);
      });
    }
    if (topo.streetDts && typeof topo.streetDts.forEach === 'function') {
      topo.streetDts.forEach((sd, id) => {
        if (!sd) return;
        if (!zoneId || String(sd.zoneId || '') === zoneId) roots.add(id);
      });
    }
  }

  function computeImpactForRecord(record) {
    const topo = TOPO();
    const connector = CONNECTOR();
    const nodeIds = new Set();
    const edgeIds = new Set();
    const homeIds = new Set();
    const roots = new Set();
    const targetId = record.targetId;
    const mode = record.mode;
    const buildingInfo =
      connector && typeof connector.getBuildingInfoById === 'function'
        ? connector.getBuildingInfoById(targetId)
        : null;
    const isBuildingTarget =
      record.suite === 'building' ||
      Boolean(buildingInfo && !(topo && (topo.getNode(targetId) || (topo.streetDts && topo.streetDts.get(targetId)))));

    if (isBuildingTarget) {
      homeIds.add(targetId);
      edgeIds.add(`DROP-${targetId}`);
      if (record.cascade && buildingInfo) {
        const dtRoot = buildingInfo.streetDtId || buildingInfo.dtId || buildingInfo.wardMasterDtId;
        if (dtRoot) {
          roots.add(String(dtRoot));
          collectCascadePeers(String(dtRoot), roots);
        }
      }
    } else {
      roots.add(targetId);
      if (record.cascade) collectCascadePeers(targetId, roots);
    }

    roots.forEach((root) => {
      if (topo && typeof topo.getDownstreamSubgraph === 'function') {
        const sub = topo.getDownstreamSubgraph(root);
        if (sub) {
          (sub.nodeIds || []).forEach((id) => nodeIds.add(String(id)));
          (sub.edgeIds || []).forEach((id) => edgeIds.add(String(id)));
        }
      }
      nodeIds.add(String(root));
      if (topo && topo.streetDts && topo.streetDts.has(root)) edgeIds.add(`SPUR-${root}`);
    });

    if (isBuildingTarget) {
      nodeIds.delete(targetId);
    } else {
      nodeIds.add(targetId);
      if (topo && topo.streetDts && topo.streetDts.has(targetId)) edgeIds.add(`SPUR-${targetId}`);
    }

    // Keep live viewport street DTs and wired homes consistent with the topology.
    if (topo && topo.streetDts && typeof topo.streetDts.forEach === 'function') {
      const rootList = Array.from(roots);
      topo.streetDts.forEach((sd, sdId) => {
        if (!sd) return;
        if (nodeIds.has(sdId) || nodeIds.has(String(sd.parentId || ''))) {
          nodeIds.add(sdId);
          edgeIds.add(`SPUR-${sdId}`);
          return;
        }
        const chain = Array.isArray(sd.upstreamChain) ? sd.upstreamChain : [];
        if (chain.some((id) => roots.has(String(id))) || rootList.some((r) => chain.includes(r))) {
          nodeIds.add(sdId);
          edgeIds.add(`SPUR-${sdId}`);
        }
      });
    }
    if (topo && topo.edges && typeof topo.edges.forEach === 'function') {
      topo.edges.forEach((edge, edgeId) => {
        if (edge.kind === 'tie') return;
        if (nodeIds.has(String(edge.from)) || nodeIds.has(String(edge.to))) edgeIds.add(String(edgeId));
      });
    }

    const buildings =
      connector && typeof connector.getBuildings === 'function' ? connector.getBuildings() : [];
    for (let i = 0; i < buildings.length; i += 1) {
      const info = buildings[i];
      if (!info || !info.id) continue;
      if (isBuildingTarget && info.id === targetId) {
        homeIds.add(info.id);
        continue;
      }
      const parentHit =
        nodeIds.has(String(info.streetDtId || '')) ||
        nodeIds.has(String(info.dtId || '')) ||
        nodeIds.has(String(info.wardMasterDtId || ''));
      if (parentHit) homeIds.add(info.id);
    }

    return {
      nodeIds,
      edgeIds,
      homeIds,
      roots: Array.from(roots),
      mode,
      isBuildingTarget
    };
  }

  function bumpState(map, id, mode) {
    if (!id || !mode) return;
    const prev = map.get(id);
    if (!prev || (MODE_RANK[mode] || 0) > (MODE_RANK[prev] || 0)) map.set(id, mode);
  }

  function faultGenerationFor(targetId) {
    const id = String(targetId || '');
    if (!id) return 0;
    const raw = Number(state.faultGenerations.get(id));
    return Number.isFinite(raw) && raw > 0 ? raw : 0;
  }

  function bumpFaultGeneration(targetId) {
    const id = String(targetId || '');
    if (!id) return 0;
    const next = faultGenerationFor(id) + 1;
    state.faultGenerations.set(id, next);
    return next;
  }

  function emitChaosEvent(type, targetId) {
    try {
      window.dispatchEvent(
        new CustomEvent('gridmind:chaoschange', {
          detail: { type: String(type || ''), assetId: targetId ? String(targetId) : null }
        })
      );
    } catch (error) {
      // Event emission is best-effort and must never break the map.
    }
  }

  function emitFaultChanged(type, targetId) {
    try {
      window.dispatchEvent(
        new CustomEvent('gridmind:fault-changed', {
          detail: {
            type: String(type || ''),
            assetId: targetId ? String(targetId) : null,
            faultGen: targetId ? faultGenerationFor(targetId) : 0
          }
        })
      );
    } catch (error) {
      // Event emission is best-effort and must never break the map.
    }
  }

  function mitigationFor(record) {
    if (!record) return null;
    return state.mitigations.get(String(record.targetId)) || record.mitigation || null;
  }

  const FULLY_MITIGATED_MODES = new Set([
    'flisr_restored',
    'hif_isolated',
    'bess_relief',
    'thermal_relief',
    'harmonic_damped',
    'ffr_stabilized',
    'volt_var_boosted',
    'fdi_lockout',
    'ntl_inspection',
    'm4_advisory'
  ]);

  function isRecordFullyMitigated(record) {
    const mit = mitigationFor(record);
    const mode = mit ? String(mit.mode || '') : '';
    return FULLY_MITIGATED_MODES.has(mode);
  }

  function assetMetaForRecord(record) {
    const target = resolveTargetById(record.targetId);
    const subject = target && target.subject ? target.subject : {};
    const rawTier = subject.graphTier !== undefined ? subject.graphTier : subject.tier;
    const tier = rawTier !== undefined && rawTier !== null ? String(rawTier) : '';
    return {
      id: String(record.targetId),
      name: String((target && target.name) || record.label || record.targetId),
      type: String(subject.kind || (target && target.type) || record.suite || 'asset'),
      tier,
      suite: String(record.suite || (target && target.suite) || 'substation')
    };
  }

  function buildAggregate(newShockwaves) {
    const nodeStates = new Map();
    const edgeStates = new Map();
    const homeStates = new Map();
    const beacons = [];
    const faults = [];
    const mitigationMarkers = [];

    state.activeFaults.forEach((record) => {
      const impact = computeImpactForRecord(record);
      record.impact = impact;
      const mit = mitigationFor(record);
      const mitMode = mit ? String(mit.mode || '') : '';
      const restored = mitMode === 'flisr_restored' || mitMode === 'hif_isolated';
      const relieved =
        mitMode === 'bess_relief' ||
        mitMode === 'thermal_relief' ||
        mitMode === 'harmonic_damped' ||
        mitMode === 'ffr_stabilized' ||
        mitMode === 'volt_var_boosted' ||
        mitMode === 'fdi_lockout' ||
        mitMode === 'ntl_inspection' ||
        mitMode === 'm4_advisory';
      const appliedState = restored ? 'flisr_restored' : record.mode;
      if (!relieved) {
        impact.nodeIds.forEach((id) => bumpState(nodeStates, id, appliedState));
        impact.edgeIds.forEach((id) => bumpState(edgeStates, id, appliedState));
        impact.homeIds.forEach((id) => bumpState(homeStates, id, appliedState));
      } else {
        // Relief transitions previously faulted downstream load back to healthy
        // energized state; load telemetry is overlaid in telemetry_panel.js.
        impact.nodeIds.forEach((id) => {
          if (nodeStates.get(id) === 'brownout' || nodeStates.get(id) === 'fault') {
            nodeStates.delete(id);
          }
        });
        impact.edgeIds.forEach((id) => {
          if (edgeStates.get(id) === 'brownout' || edgeStates.get(id) === 'fault') {
            edgeStates.delete(id);
          }
        });
        impact.homeIds.forEach((id) => {
          if (homeStates.get(id) === 'brownout' || homeStates.get(id) === 'fault') {
            homeStates.delete(id);
          }
        });
      }
      const coords = record.coordinates || nodeCoordinates(record.targetId);
      if (coords && !(restored || relieved)) {
        beacons.push({
          id: `BEACON-${record.targetId}`,
          assetId: record.targetId,
          toolId: record.toolId,
          label: record.label,
          mode: record.mode,
          coordinates: [coords[0], coords[1]]
        });
      }
      if (mit && coords) {
        mitigationMarkers.push({
          targetId: record.targetId,
          mode: mitMode,
          tieId: mit.highlight_tie_id || mit.tie_id || mit.flisr_tie_id || null,
          workOrderId: mit.work_order_id || null,
          lockoutReason: mit.lockout_reason || null,
          reliefScale: Number.isFinite(Number(mit.relief_scale)) ? Number(mit.relief_scale) : 1,
          coordinates: [coords[0], coords[1]]
        });
      }
      faults.push({
        targetId: record.targetId,
        toolId: record.toolId,
        label: record.label,
        mode: restored ? 'flisr_restored' : record.mode,
        mitigation: mitMode || null,
        phase: record.phase,
        tripped: record.tripped,
        affectedNodes: impact.nodeIds.size,
        affectedEdges: impact.edgeIds.size,
        affectedHomes: impact.homeIds.size
      });
    });

    state.mitigations.forEach((mit, targetId) => {
      if (!mit || typeof mit !== 'object') return;
      if (mitigationMarkers.some((item) => item.targetId === targetId)) return;
      const record = state.activeFaults.get(targetId);
      const coords = (record && record.coordinates) || nodeCoordinates(targetId);
      mitigationMarkers.push({
        targetId,
        mode: String(mit.mode || ''),
        tieId: mit.highlight_tie_id || mit.tie_id || mit.flisr_tie_id || null,
        workOrderId: mit.work_order_id || null,
        lockoutReason: mit.lockout_reason || null,
        reliefScale: Number.isFinite(Number(mit.relief_scale)) ? Number(mit.relief_scale) : 1,
        coordinates: coords ? [coords[0], coords[1]] : null
      });
    });

    let blackedOutNodeCount = 0;
    nodeStates.forEach((s) => {
      if (s === 'blackout') blackedOutNodeCount += 1;
    });
    let blackedOutEdgeCount = 0;
    edgeStates.forEach((s) => {
      if (s === 'blackout') blackedOutEdgeCount += 1;
    });
    let blackedOutHomeCount = 0;
    homeStates.forEach((s) => {
      if (s === 'blackout') blackedOutHomeCount += 1;
    });

    const summary = {
      activeFaults: state.activeFaults.size,
      blackedOutNodeCount,
      blackedOutEdgeCount,
      blackedOutHomeCount,
      affectedNodeCount: nodeStates.size,
      affectedEdgeCount: edgeStates.size,
      affectedHomeCount: homeStates.size,
      faults
    };

    let shockwaves = [];
    if (Array.isArray(newShockwaves)) {
      shockwaves = newShockwaves;
    } else if (newShockwaves === 'trigger') {
      // Filled by caller through options.
    }

    const payload = {
      active: state.activeFaults.size > 0,
      nodes: Object.fromEntries(nodeStates),
      edges: Object.fromEntries(edgeStates),
      homes: Object.fromEntries(homeStates),
      beacons,
      shockwaves,
      mitigations: mitigationMarkers.filter((item) => item && (item.coordinates || item.tieId)),
      clearShockwaves: false,
      summary
    };
    return { payload, summary };
  }

  function pushToMap(options) {
    const opts = options || {};
    const mapApi = MAP();
    if (!mapApi || typeof mapApi.applyChaosDamage !== 'function') return null;
    const aggregate = buildAggregate();
    const payload = aggregate.payload;
    if (Array.isArray(opts.shockwaves)) payload.shockwaves = opts.shockwaves;
    if (opts.clearShockwaves) payload.clearShockwaves = true;
    try {
      mapApi.applyChaosDamage(payload, {
        restyleOnly: Boolean(opts.restyleOnly),
        clearShockwaves: Boolean(opts.clearShockwaves)
      });
    } catch (error) {
      console.warn('[GRIDMIND] chaos damage map apply failed', error);
    }
    state.lastSummary = aggregate.summary;
    updateDockUI();
    return aggregate.summary;
  }

  function shockwavesForRecord(record) {
    const out = [];
    const coords = record.coordinates || nodeCoordinates(record.targetId);
    if (coords) {
      out.push({
        id: `SHOCK-${record.targetId}-${Date.now()}`,
        coordinates: [coords[0], coords[1]],
        mode: record.mode
      });
    }
    if (record.cascade && record.impact && Array.isArray(record.impact.roots)) {
      const topo = TOPO();
      const peers = record.impact.roots.filter((id) => id !== record.targetId).slice(0, 8);
      peers.forEach((id) => {
        const node = topo && (topo.getNode(id) || (topo.streetDts && topo.streetDts.get(id)));
        if (!node) return;
        const c = coordsOf({ coordinates: node.coordinates, lng: node.lng, lat: node.lat });
        if (!c) return;
        out.push({
          id: `SHOCK-${id}-${Date.now()}`,
          coordinates: [c[0], c[1]],
          mode: record.mode
        });
      });
    }
    return out;
  }

  function refreshImpact() {
    if (state.refreshGuard) return state.lastSummary;
    if (!state.activeFaults.size) return state.lastSummary;
    state.refreshGuard = true;
    try {
      return pushToMap({});
    } finally {
      state.refreshGuard = false;
    }
  }

  function clearRecordTimers(record) {
    if (!record || !Array.isArray(record.timers)) return;
    record.timers.forEach((timer) => window.clearTimeout(timer));
    record.timers = [];
  }

  function runTimelineStep(record, step) {
    if (state.activeFaults.get(record.targetId) !== record) return;
    const telem = TELEM();
    const nextMode = step.mode || record.mode || record.tool.mode;
    const modeChanged = nextMode !== record.mode;
    const faultPatch = {
      id: record.toolId,
      label: record.label,
      mode: nextMode,
      physics: record.tool.physics,
      phase: step.phase || record.phase,
      tripped: step.tripped !== undefined ? Boolean(step.tripped) : record.tripped,
      active: true
    };
    record.phase = faultPatch.phase;
    record.tripped = faultPatch.tripped;
    if (modeChanged) record.mode = nextMode;
    const patch = { ...(step.patch || {}), fault: faultPatch };
    record.overrides = { ...record.overrides, ...patch, fault: { ...(record.overrides.fault || {}), ...faultPatch } };
    if (telem && typeof telem.setOverride === 'function') {
      telem.setOverride(record.targetId, patch);
    }
    if (modeChanged) {
      try {
        pushToMap({});
      } catch (error) {
        console.warn('[GRIDMIND] cascade map transition failed', error);
      }
    }
    emitChaosEvent('transition', record.targetId);
  }

  function trigger(toolId, targetAssetId) {
    const tool = TOOL_BY_ID.get(String(toolId || ''));
    if (!tool) return { ok: false, error: 'unknown tool', toolId: String(toolId || '') };
    let target = null;
    if (targetAssetId) target = resolveTargetById(targetAssetId);
    if (!target) {
      const sel = currentSelected();
      if (sel && (!targetAssetId || String(sel.id) === String(targetAssetId))) target = sel;
    }
    if (!target || !target.id) return { ok: false, error: 'no target asset selected' };
    const suite = suiteForInfo(target);
    const label = toolLabel(tool, suite);
    const targetId = String(target.id);
    const faultGen = bumpFaultGeneration(targetId);

    const previous = state.activeFaults.get(targetId);
    if (previous) {
      clearRecordTimers(previous);
      state.activeFaults.delete(targetId);
    }

    const telem = TELEM();
    state.mitigations.delete(targetId);
    if (telem && typeof telem.clearMitigation === 'function') {
      try {
        telem.clearMitigation(targetId);
      } catch (error) {
        // Best-effort mitigation reset before applying the new fault.
      }
    }
    if (telem && typeof telem.clearOverrides === 'function') {
      try {
        telem.clearOverrides(targetId);
      } catch (error) {
        // Best-effort reset before applying the new fault.
      }
    }

    const initialPhase = tool.initialPhase || (tool.initialTripped ? 'trip' : 'fault');
    const initialTripped = Boolean(tool.initialTripped || (tool.base && tool.base.outage));
    const fault = {
      id: tool.id,
      label,
      mode: tool.mode,
      physics: tool.physics,
      phase: initialPhase,
      tripped: initialTripped,
      active: true
    };
    const base = toolBase(tool, suite);
    if (tool.id === 'cyber_fdi' && suite === 'der') base.runaway = true;
    const overrides = { ...base, fault };
    const coords = coordsOf(target) || nodeCoordinates(targetId);
    const record = {
      id: `${targetId}:${tool.id}:${Date.now()}`,
      targetId,
      toolId: tool.id,
      label,
      tool,
      suite,
      mode: tool.mode,
      cascade: Boolean(tool.cascade),
      phase: initialPhase,
      tripped: initialTripped,
      faultGen,
      coordinates: coords,
      overrides,
      timers: [],
      impact: null
    };
    state.activeFaults.set(targetId, record);

    if (telem && typeof telem.setOverride === 'function') {
      telem.setOverride(targetId, overrides);
    }
    if (Array.isArray(tool.timeline)) {
      tool.timeline.forEach((step) => {
        const timer = window.setTimeout(() => runTimelineStep(record, step), Math.max(0, Number(step.at) || 0));
        record.timers.push(timer);
      });
    }

    // Compute aggregate impact first so cascade shockwaves cover the roots.
    const preAggregate = buildAggregate();
    state.lastSummary = preAggregate.summary;
    const shockwaves = shockwavesForRecord(record);
    const summary = pushToMap({ shockwaves });
    emitChaosEvent('trigger', targetId);
    emitFaultChanged('trigger', targetId);

    return {
      ok: true,
      toolId: tool.id,
      targetId,
      mode: tool.mode,
      label,
      suite,
      phase: record.phase,
      faultGen,
      blackedOutNodes: summary.blackedOutNodeCount,
      blackedOutEdges: summary.blackedOutEdgeCount,
      blackedOutHomes: summary.blackedOutHomeCount,
      affectedNodes: summary.affectedNodeCount,
      affectedEdges: summary.affectedEdgeCount,
      affectedHomes: summary.affectedHomeCount
    };
  }

  function restoreSelected() {
    const targetId = (() => {
      const mapApi = MAP();
      if (mapApi && typeof mapApi.getSelectedAsset === 'function') {
        const sel = mapApi.getSelectedAsset();
        if (sel && sel.id) return String(sel.id);
      }
      const selected = currentSelected();
      if (selected && selected.id) return String(selected.id);
      const telem = TELEM();
      if (telem && typeof telem.getActiveAsset === 'function') {
        const active = telem.getActiveAsset();
        if (active && active.id) return String(active.id);
      }
      return null;
    })();
    const telem = TELEM();
    let restored = false;
    if (targetId) {
      const record = state.activeFaults.get(targetId);
      if (record) {
        clearRecordTimers(record);
        state.activeFaults.delete(targetId);
        restored = true;
      }
      state.mitigations.delete(targetId);
      if (telem && typeof telem.clearMitigation === 'function') {
        telem.clearMitigation(targetId);
      }
      if (telem && typeof telem.clearOverrides === 'function') {
        telem.clearOverrides(targetId);
      }
      bumpFaultGeneration(targetId);
    }
    const summary = pushToMap({ clearShockwaves: false });
    emitChaosEvent('restore', targetId || null);
    emitFaultChanged('restore', targetId || null);
    return {
      ok: true,
      restored,
      targetId,
      faultGen: targetId ? faultGenerationFor(targetId) : 0,
      activeFaults: summary.activeFaults,
      blackedOutNodes: summary.blackedOutNodeCount,
      blackedOutEdges: summary.blackedOutEdgeCount,
      blackedOutHomes: summary.blackedOutHomeCount
    };
  }

  function restoreAll() {
    const generationIds = new Set([
      ...state.activeFaults.keys(),
      ...state.mitigations.keys(),
      ...state.faultGenerations.keys()
    ]);
    state.activeFaults.forEach((record) => clearRecordTimers(record));
    state.activeFaults.clear();
    state.mitigations.clear();
    generationIds.forEach((id) => bumpFaultGeneration(id));
    const telem = TELEM();
    if (telem && typeof telem.clearMitigation === 'function') {
      try {
        telem.clearMitigation();
      } catch (error) {
        // Best-effort mitigation reset.
      }
    }
    if (telem && typeof telem.clearOverrides === 'function') {
      try {
        telem.clearOverrides();
      } catch (error) {
        // Best-effort restore.
      }
    }
    const summary = pushToMap({ clearShockwaves: true });
    emitChaosEvent('restore', null);
    emitFaultChanged('restore-all', null);
    return {
      ok: true,
      restored: true,
      activeFaults: summary.activeFaults,
      blackedOutNodes: summary.blackedOutNodeCount,
      blackedOutEdges: summary.blackedOutEdgeCount,
      blackedOutHomes: summary.blackedOutHomeCount
    };
  }

  function energizeFlisrTie(targetId, effect) {
    const id = String(targetId || '');
    const eff = effect && typeof effect === 'object' ? effect : {};
    const mapEffect = eff.map_effect && typeof eff.map_effect === 'object' ? eff.map_effect : eff;
    if (!id) return { ok: false, error: 'no target asset' };
    const tieId = String(
      mapEffect.highlight_tie_id || mapEffect.tie_id || eff.flisr_tie_id || 'TIE-11'
    );
    const record = state.activeFaults.get(id);
    if (record) {
      clearRecordTimers(record);
      record.phase = 'tie_energizing';
    }
    const mitigation = {
      mode: 'flisr_tie_energizing',
      highlight_tie_id: tieId,
      tie_id: tieId,
      relief_scale: 0,
      work_order_id: eff.work_order_id || null,
      faultGen: faultGenerationFor(id)
    };
    state.mitigations.set(id, mitigation);
    if (record) record.mitigation = mitigation;
    const summary = pushToMap({});
    emitChaosEvent('mitigation', id);
    return { ok: true, mode: 'flisr_tie_energizing', targetId: id, tieId, summary };
  }

  function applyFlisrRestoration(targetId, effect, options) {
    const id = String(targetId || '');
    const eff = effect && typeof effect === 'object' ? effect : {};
    const mapEffect = eff.map_effect && typeof eff.map_effect === 'object' ? eff.map_effect : eff;
    const opts = options && typeof options === 'object' ? options : {};
    if (!id) return { ok: false, error: 'no target asset' };
    const tieId = String(
      mapEffect.highlight_tie_id || mapEffect.tie_id || eff.flisr_tie_id || 'TIE-11'
    );
    const record = state.activeFaults.get(id);
    if (record) {
      clearRecordTimers(record);
      record.phase = 'restored';
      record.tripped = false;
      record.mode = 'flisr_restored';
    }
    const mitigation = {
      mode: 'flisr_restored',
      highlight_tie_id: tieId,
      tie_id: tieId,
      relief_scale: 1,
      work_order_id: eff.work_order_id || null,
      faultGen: faultGenerationFor(id)
    };
    state.mitigations.set(id, mitigation);
    if (record) record.mitigation = mitigation;
    const telem = TELEM();
    if (!opts.deferTelemetry && telem && typeof telem.applyMitigation === 'function') {
      try {
        telem.applyMitigation(id, { mode: 'flisr_restored', relief_scale: 1, highlight_tie_id: tieId });
      } catch (error) {
        console.warn('[GRIDMIND] FLISR telemetry overlay failed', error);
      }
    }
    const summary = pushToMap({});
    emitChaosEvent('mitigation', id);
    return { ok: true, mode: 'flisr_restored', targetId: id, tieId, summary };
  }

  function applyBessRelief(targetId, effect) {
    const id = String(targetId || '');
    const eff = effect && typeof effect === 'object' ? effect : {};
    const mapEffect = eff.map_effect && typeof eff.map_effect === 'object' ? eff.map_effect : eff;
    if (!id) return { ok: false, error: 'no target asset' };
    const mode = String(mapEffect.mode || (eff.action_type === 'M1_PREEMPTIVE_RELIEF' ? 'thermal_relief' : 'bess_relief'));
    const rawScale = Number(mapEffect.relief_scale);
    const reliefScale = Number.isFinite(rawScale)
      ? clampNum(rawScale, 0, 1)
      : (mode === 'thermal_relief' ? 0.78 : 0.72);
    const record = state.activeFaults.get(id);
    if (record) {
      clearRecordTimers(record);
      record.phase = 'relief';
      record.tripped = false;
    }
    const mitigation = {
      mode,
      relief_scale: reliefScale,
      work_order_id: eff.work_order_id || null,
      faultGen: faultGenerationFor(id)
    };
    state.mitigations.set(id, mitigation);
    if (record) record.mitigation = mitigation;
    const telem = TELEM();
    if (telem && typeof telem.applyMitigation === 'function') {
      try {
        telem.applyMitigation(id, { mode, relief_scale: reliefScale });
      } catch (error) {
        console.warn('[GRIDMIND] relief telemetry overlay failed', error);
      }
    }
    const summary = pushToMap({});
    emitChaosEvent('mitigation', id);
    return { ok: true, mode, targetId: id, reliefScale, summary };
  }

  function markNtlInspection(targetId, effect) {
    const id = String(targetId || '');
    const eff = effect && typeof effect === 'object' ? effect : {};
    const mapEffect = eff.map_effect && typeof eff.map_effect === 'object' ? eff.map_effect : eff;
    if (!id) return { ok: false, error: 'no target asset' };
    const mitigation = {
      mode: 'ntl_inspection',
      inspection_flag: true,
      work_order_id: eff.work_order_id || null,
      faultGen: faultGenerationFor(id)
    };
    state.mitigations.set(id, mitigation);
    const record = state.activeFaults.get(id);
    if (record) record.mitigation = mitigation;
    const telem = TELEM();
    if (telem && typeof telem.applyMitigation === 'function') {
      try {
        telem.applyMitigation(id, { mode: 'ntl_inspection', inspection_flag: true, work_order_id: mitigation.work_order_id });
      } catch (error) {
        console.warn('[GRIDMIND] NTL inspection overlay failed', error);
      }
    }
    const summary = pushToMap({});
    emitChaosEvent('mitigation', id);
    return { ok: true, mode: 'ntl_inspection', targetId: id, workOrderId: mitigation.work_order_id, summary };
  }

  function markAdvisory(targetId, effect) {
    const id = String(targetId || '');
    const eff = effect && typeof effect === 'object' ? effect : {};
    if (!id) return { ok: false, error: 'no target asset' };
    const mitigation = {
      mode: 'm4_advisory',
      inspection_flag: false,
      work_order_id: eff.work_order_id || null,
      faultGen: faultGenerationFor(id)
    };
    state.mitigations.set(id, mitigation);
    const record = state.activeFaults.get(id);
    if (record) record.mitigation = mitigation;
    const telem = TELEM();
    if (telem && typeof telem.applyMitigation === 'function') {
      try {
        telem.applyMitigation(id, {
          mode: 'm4_advisory',
          inspection_flag: false,
          work_order_id: mitigation.work_order_id
        });
      } catch (error) {
        console.warn('[GRIDMIND] M4 advisory overlay failed', error);
      }
    }
    const summary = pushToMap({});
    emitChaosEvent('mitigation', id);
    return { ok: true, mode: 'm4_advisory', targetId: id, summary };
  }

  function applyProtectionMitigation(targetId, effect, mode, extra) {
    const id = String(targetId || '');
    const eff = effect && typeof effect === 'object' ? effect : {};
    const mapEffect = eff.map_effect && typeof eff.map_effect === 'object' ? eff.map_effect : eff;
    if (!id) return { ok: false, error: 'no target asset' };
    const record = state.activeFaults.get(id);
    if (record) {
      clearRecordTimers(record);
      record.tripped = false;
      record.phase =
        mode === 'hif_isolated' ? 'isolated' :
          mode === 'harmonic_damped' ? 'damped' :
            mode === 'ffr_stabilized' ? 'stabilized' :
              mode === 'volt_var_boosted' ? 'boosted' : 'fdi_lockout';
    }
    const reliefRaw = Number(mapEffect.relief_scale);
    const reliefScale = Number.isFinite(reliefRaw) ? clampNum(reliefRaw, 0, 1) : 1;
    const mitigation = {
      mode,
      restore_downstream: Boolean(mapEffect.restore_downstream),
      relief_scale: reliefScale,
      work_order_id: eff.work_order_id || null,
      faultGen: faultGenerationFor(id),
      ...(extra || {})
    };
    if (mode === 'fdi_lockout') {
      mitigation.switching_blocked = true;
      mitigation.lockout_reason = mapEffect.lockout_reason || 'M4_CYBER_FDI_INTERLOCK';
    }
    state.mitigations.set(id, mitigation);
    if (record) record.mitigation = mitigation;
    const telem = TELEM();
    if (telem && typeof telem.applyMitigation === 'function') {
      try {
        telem.applyMitigation(id, { ...mitigation, mode });
      } catch (error) {
        console.warn('[GRIDMIND] protection telemetry overlay failed', error);
      }
    }
    const summary = pushToMap({});
    emitChaosEvent('mitigation', id);
    return { ok: true, mode, targetId: id, summary };
  }

  function applyHifIsolation(targetId, effect) {
    const eff = effect && typeof effect === 'object' ? effect : {};
    const mapEffect = eff.map_effect && typeof eff.map_effect === 'object' ? eff.map_effect : eff;
    const target = Number(mapEffect.thd_target_pct);
    return applyProtectionMitigation(targetId, effect, 'hif_isolated', {
      thd_target_pct: Number.isFinite(target) ? clampNum(target, 0.5, 3.9) : 3.2,
      inspection_flag: false
    });
  }

  function applyHarmonicDamping(targetId, effect) {
    const eff = effect && typeof effect === 'object' ? effect : {};
    const mapEffect = eff.map_effect && typeof eff.map_effect === 'object' ? eff.map_effect : eff;
    const target = Number(mapEffect.thd_target_pct);
    return applyProtectionMitigation(targetId, effect, 'harmonic_damped', {
      thd_target_pct: Number.isFinite(target) ? clampNum(target, 0.5, 3.9) : 3.2,
      inspection_flag: false
    });
  }

  function applyFastFreqResponse(targetId, effect) {
    const eff = effect && typeof effect === 'object' ? effect : {};
    const mapEffect = eff.map_effect && typeof eff.map_effect === 'object' ? eff.map_effect : eff;
    const target = Number(mapEffect.freq_target_hz);
    return applyProtectionMitigation(targetId, effect, 'ffr_stabilized', {
      freq_target_hz: Number.isFinite(target) ? target : 49.96,
      inspection_flag: false
    });
  }

  function applyVoltVarBoost(targetId, effect) {
    const eff = effect && typeof effect === 'object' ? effect : {};
    const mapEffect = eff.map_effect && typeof eff.map_effect === 'object' ? eff.map_effect : eff;
    const target = Number(mapEffect.v_target_pu);
    return applyProtectionMitigation(targetId, effect, 'volt_var_boosted', {
      v_target_pu: Number.isFinite(target) ? clampNum(target, 0.9, 1.02) : 0.97,
      inspection_flag: false
    });
  }

  function applyFdiLockout(targetId, effect) {
    const eff = effect && typeof effect === 'object' ? effect : {};
    const mapEffect = eff.map_effect && typeof eff.map_effect === 'object' ? eff.map_effect : eff;
    return applyProtectionMitigation(targetId, effect, 'fdi_lockout', {
      switching_blocked: true,
      lockout_reason: mapEffect.lockout_reason || 'M4_CYBER_FDI_INTERLOCK',
      inspection_flag: true
    });
  }

  function clampNum(value, lo, hi) {
    return Math.max(lo, Math.min(hi, value));
  }

  function getCitySummary() {
    let mitigatedCount = 0;
    let unmitigatedCount = 0;
    state.activeFaults.forEach((record) => {
      if (isRecordFullyMitigated(record)) mitigatedCount += 1;
      else unmitigatedCount += 1;
    });
    const summary = state.lastSummary || {};
    return {
      activeFaultCount: state.activeFaults.size,
      unmitigatedCount,
      mitigatedCount,
      totalHomesDark: Number(summary.blackedOutHomeCount || 0),
      faultedAssetIds: Array.from(state.activeFaults.keys()).map((id) => String(id))
    };
  }

  function getActiveTelemetrySnapshots() {
    const snapshots = [];
    const targetIds = Array.from(state.activeFaults.keys()).sort();
    const telemetry = TELEM();
    targetIds.forEach((targetId) => {
      const record = state.activeFaults.get(targetId);
      if (!record || isRecordFullyMitigated(record)) return;
      if (!telemetry || typeof telemetry.getSnapshotForAssetId !== 'function') return;
      let snapshot = null;
      try {
        snapshot = telemetry.getSnapshotForAssetId(targetId);
      } catch (error) {
        snapshot = null;
      }
      if (!snapshot || typeof snapshot !== 'object') return;
      const recordImpact = record.impact || computeImpactForRecord(record);
      record.impact = recordImpact;
      const blackoutMode = String(record.mode || '') === 'blackout';
      const nodeIds = recordImpact && recordImpact.nodeIds ? recordImpact.nodeIds : null;
      const homeIds = recordImpact && recordImpact.homeIds ? recordImpact.homeIds : null;
      const affectedNodes = blackoutMode && nodeIds && typeof nodeIds.size === 'number'
        ? nodeIds.size
        : 0;
      const affectedHomes = blackoutMode && homeIds && typeof homeIds.size === 'number'
        ? homeIds.size
        : 0;
      const rawTopology = snapshot.topology && typeof snapshot.topology === 'object'
        ? snapshot.topology
        : {};
      const rawMetrics = snapshot.metrics && typeof snapshot.metrics === 'object'
        ? snapshot.metrics
        : {};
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
        affected_nodes: affectedNodes,
        affected_homes_dark: affectedHomes,
        candidate_ties: candidateTies
      };
      const rawHistory = snapshot.history && typeof snapshot.history === 'object'
        ? snapshot.history
        : {};
      const item = {
        asset_id: String(snapshot.asset_id || targetId),
        suite: String(snapshot.suite || record.suite || 'substation'),
        timestamp_ms: Number.isFinite(Number(snapshot.timestamp_ms))
          ? Number(snapshot.timestamp_ms)
          : Date.now(),
        metrics: { ...rawMetrics },
        topology,
        history: { ...rawHistory },
        asset: assetMetaForRecord(record)
      };
      const rated = Number(snapshot.rated_mva);
      const kv = Number(snapshot.nominal_kv);
      const ratedCurrent = Number(
        snapshot.rated_current_a !== undefined
          ? snapshot.rated_current_a
          : rawMetrics.rated_current_a
      );
      if (Number.isFinite(rated) && rated > 0) item.rated_mva = rated;
      if (Number.isFinite(kv) && kv > 0) item.nominal_kv = kv;
      if (Number.isFinite(ratedCurrent) && ratedCurrent > 0) {
        item.rated_current_a = ratedCurrent;
      }
      snapshots.push(item);
    });
    return snapshots;
  }

  function getDamageState() {
    const summary = state.lastSummary || {};
    return {
      activeFaults: state.activeFaults.size,
      blackedOutNodeCount: summary.blackedOutNodeCount || 0,
      blackedOutEdgeCount: summary.blackedOutEdgeCount || 0,
      blackedOutHomeCount: summary.blackedOutHomeCount || 0,
      affectedNodeCount: summary.affectedNodeCount || 0,
      affectedEdgeCount: summary.affectedEdgeCount || 0,
      affectedHomeCount: summary.affectedHomeCount || 0,
      dockOpen: state.dockOpen,
      open: state.dockOpen,
      selectedAssetId: state.selected ? state.selected.id : null,
      activeToolIds: Array.from(state.activeFaults.values()).map((r) => r.toolId),
      activeFaultTargets: Array.from(state.activeFaults.values()).map((r) => ({
        targetId: r.targetId,
        toolId: r.toolId,
        label: r.label,
        mode: r.mode,
        phase: r.phase,
        tripped: r.tripped
      })),
      faults: summary.faults || [],
      mitigations: Array.from(state.mitigations.entries()).map(([targetId, mit]) => ({
        targetId,
        mode: mit && mit.mode ? mit.mode : null,
        tieId: mit && (mit.highlight_tie_id || mit.tie_id) ? (mit.highlight_tie_id || mit.tie_id) : null,
        workOrderId: mit && mit.work_order_id ? mit.work_order_id : null,
        lockoutReason: mit && mit.lockout_reason ? mit.lockout_reason : null
      }))
    };
  }

  function getTools(assetSuite) {
    const suite = assetSuite || (state.selected && state.selected.suite) || 'building';
    return TOOLS.map((tool) => ({
      id: tool.id,
      label: toolLabel(tool, suite),
      baseLabel: tool.label,
      filter: tool.filter,
      group: tool.filter,
      mode: tool.mode,
      physics: tool.physics,
      cascade: Boolean(tool.cascade),
      destructive: tool.mode === 'blackout',
      blackout: tool.mode === 'blackout',
      derAdapted: tool.id === 'cyber_fdi' && suite === 'der'
    }));
  }

  function updatePillLabels() {
    if (!pillsEl) return;
    const suite = state.selected ? state.selected.suite : null;
    const buttons = pillsEl.querySelectorAll('.dd-pill');
    buttons.forEach((button) => {
      const tool = TOOL_BY_ID.get(button.dataset.tool);
      if (!tool) return;
      const label = toolLabel(tool, suite);
      button.textContent = label;
      button.dataset.label = label;
      button.title = label;
    });
  }

  function updatePillsFade() {
    if (!pillsEl) return;
    const maxScroll = Math.max(0, pillsEl.scrollWidth - pillsEl.clientWidth);
    const hasRight = maxScroll > 1 && pillsEl.scrollLeft < maxScroll - 1;
    pillsEl.dataset.fadeRight = hasRight ? 'true' : 'false';
  }

  function bindPillsScroll() {
    if (!pillsEl) return;
    pillsEl.addEventListener(
      'wheel',
      (event) => {
        if (!pillsEl || pillsEl.scrollWidth <= pillsEl.clientWidth) return;
        const raw = Math.abs(event.deltaY) >= Math.abs(event.deltaX) ? event.deltaY : event.deltaX;
        if (!Number.isFinite(raw) || raw === 0) return;
        const step = event.deltaMode === 1 ? 18 : event.deltaMode === 2 ? pillsEl.clientWidth : 1;
        const maxScroll = Math.max(0, pillsEl.scrollWidth - pillsEl.clientWidth);
        const next = Math.max(0, Math.min(maxScroll, pillsEl.scrollLeft + raw * step));
        pillsEl.scrollLeft = next;
        event.preventDefault();
        updatePillsFade();
      },
      { passive: false }
    );
    pillsEl.addEventListener('scroll', updatePillsFade, { passive: true });
    window.addEventListener('resize', updatePillsFade);
    window.requestAnimationFrame(updatePillsFade);
  }

  function renderPills() {
    if (!pillsEl) return;
    pillsEl.innerHTML = TOOLS.map(
      (tool) =>
        `<button type="button" class="dd-pill" data-tool="${tool.id}" data-filter="${tool.filter}" data-mode="${tool.mode}" aria-pressed="false">${tool.label}</button>`
    ).join('');
    pillsEl.querySelectorAll('.dd-pill').forEach((button) => {
      button.addEventListener('click', () => {
        const toolId = button.dataset.tool;
        trigger(toolId);
      });
    });
    window.requestAnimationFrame(updatePillsFade);
  }

  function applyFilter() {
    filterEls.forEach((el) => {
      const active = el.dataset.filter === state.filter;
      el.classList.toggle('is-active', active);
      el.setAttribute('aria-pressed', String(active));
    });
    if (!pillsEl) return;
    pillsEl.querySelectorAll('.dd-pill').forEach((button) => {
      const show = state.filter === 'all' || button.dataset.filter === state.filter;
      button.hidden = !show;
    });
    window.requestAnimationFrame(updatePillsFade);
  }

  function updateDockUI() {
    if (!damageEl) return;
    const summary = state.lastSummary || {};
    const activeCount = state.activeFaults.size;
    const homes = Number(summary.blackedOutHomeCount || 0);
    const hasDamage = activeCount > 0 || homes > 0 || Number(summary.affectedNodeCount || 0) > 0 || Number(summary.affectedEdgeCount || 0) > 0 || Number(summary.affectedHomeCount || 0) > 0;
    const faultWord = activeCount === 1 ? 'Fault' : 'Faults';
    const homeWord = homes === 1 ? 'Home' : 'Homes';
    if (hasDamage) {
      damageEl.hidden = false;
      damageEl.textContent = `${activeCount} ${faultWord} · ${homes} ${homeWord} Dark`;
    } else {
      damageEl.hidden = true;
      damageEl.textContent = '';
    }
    const selectedId = state.selected ? state.selected.id : null;
    const selectedFault = selectedId ? state.activeFaults.get(selectedId) : null;
    if (pillsEl) {
      pillsEl.querySelectorAll('.dd-pill').forEach((button) => {
        const isActive = Boolean(selectedFault && selectedFault.toolId === button.dataset.tool);
        const tool = TOOL_BY_ID.get(button.dataset.tool);
        button.dataset.mode = isActive && selectedFault ? selectedFault.mode : tool ? tool.mode : button.dataset.mode;
        button.classList.toggle('is-active', isActive);
        button.setAttribute('aria-pressed', String(isActive));
      });
    }
    if (restoreSelectedBtn) restoreSelectedBtn.disabled = !selectedFault;
    if (restoreAllBtn) restoreAllBtn.disabled = activeCount === 0;
  }

  function syncMobileDockMetrics() {
    if (!dockEl) return;
    const rect = typeof dockEl.getBoundingClientRect === 'function' ? dockEl.getBoundingClientRect() : null;
    const height = Math.ceil((rect && rect.height) || dockEl.offsetHeight || 88);
    if (!Number.isFinite(height) || height <= 0) return;
    document.documentElement.style.setProperty('--mobile-dock-h', `${height}px`);
    if (document.body) document.body.style.setProperty('--mobile-dock-h', `${height}px`);
  }

  function syncDockBodyClasses() {
    const open = Boolean(state.dockOpen);
    if (!document.body) return;
    document.body.classList.toggle('mobile-dock-open', open);
    document.body.classList.toggle('destruction-dock-open', open);
    if (open) syncMobileDockMetrics();
  }

  function syncGraphsButton() {
    if (!graphsBtn) return;
    const telemetry = window.GRIDMIND_TELEMETRY;
    const expanded = Boolean(
      telemetry &&
        typeof telemetry.isMobileExpanded === 'function' &&
        telemetry.isMobileExpanded()
    );
    graphsBtn.setAttribute('aria-expanded', String(expanded));
    graphsBtn.classList.toggle('is-active', expanded);
  }

  function openForSelection(selection) {
    const norm = normaliseSelection(selection);
    if (norm) state.selected = norm;
    updatePillLabels();
    if (dockEl) {
      dockEl.classList.add('is-open');
      dockEl.setAttribute('aria-hidden', 'false');
      dockEl.dataset.open = 'true';
    }
    state.dockOpen = true;
    syncDockBodyClasses();
    syncGraphsButton();
    updateDockUI();
    window.requestAnimationFrame(() => {
      updatePillsFade();
      syncMobileDockMetrics();
      syncGraphsButton();
    });
    if (state.activeFaults.size > 0) {
      // Refresh street-level impact if building wiring changed while closed.
      pushToMap({});
    }
    return true;
  }

  function closeDock() {
    if (dockEl) {
      dockEl.classList.remove('is-open');
      dockEl.setAttribute('aria-hidden', 'true');
      dockEl.dataset.open = 'false';
    }
    state.dockOpen = false;
    state.selected = null;
    syncDockBodyClasses();
    syncGraphsButton();
    updateDockUI();
    return true;
  }

  function initDock() {
    dockEl = document.getElementById('destructionDock');
    if (!dockEl) return;
    dockEl.innerHTML = `
      <div class="destruction-dock__top">
        <div class="destruction-dock__filters" role="group" aria-label="Fault categories">
          ${FILTERS.map(
            (f) =>
              `<button type="button" class="dd-chip${f.id === 'all' ? ' is-active' : ''}" data-filter="${f.id}" aria-pressed="${f.id === 'all'}">${f.label}</button>`
          ).join('')}
        </div>
        <span class="dd-damage" id="ddDamage" hidden></span>
        <div class="destruction-dock__actions">
          <button type="button" class="dd-action dd-action--restore-selected" id="ddRestoreSelected">Restore Selected</button>
          <button type="button" class="dd-action dd-action--restore-all" id="ddRestoreAll">Restore All</button>
          <button type="button" class="dd-action dd-action--graphs" id="ddGraphsBtn" aria-expanded="false" aria-controls="telemetryPanel" title="Toggle 4-graph telemetry sheet">
            <svg class="dd-graphs__icon" viewBox="0 0 16 16" aria-hidden="true"><path d="M2.5 13V10.2M5.5 13V7.6M8.5 13V9.2"></path><path class="dd-graphs__chev" d="m10.6 5 2 2 2-2"></path></svg>
            <span>Graphs</span>
          </button>
          <button type="button" class="dd-action dd-action--close" id="ddCloseBtn" aria-label="Close asset selection and dock" title="Close selection">×</button>
        </div>
      </div>
      <div class="destruction-dock__pills" id="ddPills" role="group" aria-label="Destruction and edge-case tools"></div>`;
    pillsEl = document.getElementById('ddPills');
    damageEl = document.getElementById('ddDamage');
    restoreSelectedBtn = document.getElementById('ddRestoreSelected');
    restoreAllBtn = document.getElementById('ddRestoreAll');
    graphsBtn = document.getElementById('ddGraphsBtn');
    dockCloseBtn = document.getElementById('ddCloseBtn');
    filterEls = Array.from(dockEl.querySelectorAll('.dd-chip'));
    renderPills();
    bindPillsScroll();
    applyFilter();
    filterEls.forEach((el) => {
      el.addEventListener('click', () => {
        state.filter = el.dataset.filter || 'all';
        applyFilter();
      });
    });
    if (restoreSelectedBtn) restoreSelectedBtn.addEventListener('click', () => restoreSelected());
    if (restoreAllBtn) restoreAllBtn.addEventListener('click', () => restoreAll());
    if (graphsBtn) {
      graphsBtn.addEventListener('click', () => {
        const telemetry = window.GRIDMIND_TELEMETRY;
        if (!telemetry) return;
        if (typeof telemetry.toggleMobileSheet === 'function') telemetry.toggleMobileSheet();
        else if (typeof telemetry.setMobileExpanded === 'function') {
          const expanded = typeof telemetry.isMobileExpanded === 'function' && telemetry.isMobileExpanded();
          telemetry.setMobileExpanded(!expanded);
        }
        syncGraphsButton();
      });
    }
    if (dockCloseBtn) {
      dockCloseBtn.addEventListener('click', () => {
        const mapApi = window.GRIDMIND_MAP;
        if (mapApi && typeof mapApi.clearTrace === 'function') {
          mapApi.clearTrace();
          return;
        }
        const telemetry = window.GRIDMIND_TELEMETRY;
        if (telemetry && typeof telemetry.close === 'function') telemetry.close();
        else closeDock();
      });
    }
    window.addEventListener('resize', () => {
      if (state.dockOpen) syncMobileDockMetrics();
      syncGraphsButton();
    });
    updateDockUI();
    dockEl.dataset.open = 'false';
    dockEl.dataset.toolCount = String(TOOLS.length);
  }

  window.GRIDMIND_CHAOS = {
    version: '6.2-step3b',
    tools: TOOLS.map((t) => t.id),
    getTools,
    trigger,
    restoreSelected,
    restoreAll,
    getDamageState,
    getCitySummary,
    getActiveTelemetrySnapshots,
    openForSelection,
    closeDock,
    refreshImpact,
    applyFlisrRestoration,
    energizeFlisrTie,
    applyBessRelief,
    markNtlInspection,
    markAdvisory,
    applyHifIsolation,
    applyHarmonicDamping,
    applyFastFreqResponse,
    applyVoltVarBoost,
    applyFdiLockout,
    getMitigationState: () =>
      Array.from(state.mitigations.entries()).map(([targetId, mit]) => ({
        targetId,
        mode: mit && mit.mode ? mit.mode : null,
        tieId: mit && (mit.highlight_tie_id || mit.tie_id) ? (mit.highlight_tie_id || mit.tie_id) : null,
        workOrderId: mit && mit.work_order_id ? mit.work_order_id : null,
        lockoutReason: mit && mit.lockout_reason ? mit.lockout_reason : null,
        faultGen:
          mit && mit.faultGen !== undefined && mit.faultGen !== null && Number.isFinite(Number(mit.faultGen))
            ? Number(mit.faultGen)
            : faultGenerationFor(targetId)
      })),
    getFaultGeneration: (assetId) => faultGenerationFor(assetId),
    isDockOpen: () => state.dockOpen
  };

  initDock();
})();
