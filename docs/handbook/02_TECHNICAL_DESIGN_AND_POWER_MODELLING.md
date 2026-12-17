# GRIDMIND v3.0.0 — Technical Design and Power Modelling Handbook

**Scope:** end-to-end software architecture, physical models, edge-AI runtime, optimization and accounting equations implemented in the released `v3.0.0-ecrio-handover` source.

---

## 1. Unified Platform Architecture

```mermaid
flowchart TB
  subgraph A["Authoritative Physics — OpenDSS"]
    A1["IEEE 13-Node & IEEE 123-Node<br/>unmodified EPRI .dss feeders"]
    A2["IEEE Std C57.91-2011 Clause 7<br/>top-oil · hot-spot · Arrhenius aging"]
  end
  subgraph B["Virtual Sensing & Telemetry"]
    B1["VirtualSensorEmulator<br/>sparse observability · noise · packet delay/drop · fault & NTL injection"]
    B2["In-memory broker or MQTT<br/>TelemetryFrame contract"]
  end
  subgraph C["Five Coupled Modules"]
    C1["M1 Transformer Intelligence<br/>2 ONNX plugins + thermal shadow"]
    C2["M2 Fault & FLISR<br/>fault classifier + radiality/OpenDSS check"]
    C3["M3 Renewable Microgrid EMS<br/>2 forecast plugins + HiGHS sparse MILP"]
    C4["M4 Grid Monitoring & WLS<br/>3-phase WLS + sparse LU + 7th ONNX"]
    C5["M5 Energy Loss & NTL<br/>RDSS accounting + 2 ONNX plugins"]
  end
  subgraph D["Unified Pillar & Product Layer"]
    D1["DecisionFusionEngine<br/>closed-loop cross-module directives · health score"]
    D2["InteractiveSimulationController<br/>Digital Twin · 8 injectors · replay history"]
    D3["SQLite WAL store-and-forward<br/>alerts · directives · cases · outbox"]
    D4["Reporting & FastAPI / Streamlit<br/>38 paths / 39 operations · CSV/JSON/PDF/PNG"]
  end
  A1 --> B1
  A2 --> C1
  B1 --> B2 --> C4 --> C1 --> C2 --> C3 --> C5
  C1 --> D1
  C2 --> D1
  C3 --> D1
  C4 --> D1
  C5 --> D1
  D1 --> D3
  D1 --> D2 --> D4
  D3 --> D4
```

All contracts are frozen Pydantic v2 models (`GridMindModel`, `extra="forbid"`) under `src/gridmind/schemas/`. Cross-module communication flows through `TelemetryFrame` → canonical order **M4 → M1 → M2 → M3 → M5** → `DecisionFusionEngine` → SQLite WAL persistence → API/dashboard/reporting.

---

## 2. OpenDSS Feeder Modelling

- **Sole power-flow solver:** OpenDSS via `opendssdirect.py 0.9.4`. The official EPRI IEEE 13-Node and IEEE 123-Node `.dss` files under `data/feeders/` are compiled **unmodified**; every DER, BESS, tie switch and runtime wind unit is created in memory only.
- **Three-phase unbalanced physics:** `OpenDSSEngine` caches bus nodes, line/transformer indices, load base kW/kvar, regulators and switch states once after `Load()`. Every solve returns an immutable `PowerFlowSnapshot` containing substation P/Q, technical losses, per-bus per-phase complex-derived magnitudes/angles, branch currents/powers, transformer winding loading and phase unbalance, switch states and active fault currents.
- **Voltage limits:** ANSI Range A normal `0.95–1.05 p.u.`; Range B emergency `0.917–1.058 p.u.` configured in `configs/feeder_ieee13.yaml` / `configs/feeder_ieee123.yaml`.
- **Runtime controls (never touching `.dss` files):** `set_load_multiplier`, `set_pv_output`, `set_bess_power`, `add_runtime_wind_generator`, `set_wind_output`, `set_switch_state`, `inject_fault` / `clear_fault`, plus in-memory tie switches (`add_tie_switch`). The interactive controller adds a reversible disturbance overlay (load/PV/wind scaling and per-load phase scaling) inside `ScenarioRunner.set_runtime_disturbance`.
- **Deterministic virtual sensing:** `VirtualSensorEmulator` emits sparse, noisy, partly delayed telemetry with configurable observation sparsity (default `35%`), voltage/current/thermal/meter noise, sensor drift biasing and NTL meter bypass injection.

---

## 3. Module 1 — IEEE C57.91-2011 Thermal Model & Intelligence

The thermal bank (`TransformerThermalModel`) integrates the IEEE Std C57.91-2011 Clause 7 differential equations with RK4 time stepping:

- Ultimate top-oil rise: `Δθ_TO,U = Δθ_TO,R · ((K²R + 1)/(R + 1))^n`
- Ultimate hot-spot gradient: `Δθ_HS,U = Δθ_HS,R · K^(2m)`
- Top-oil and hot-spot ODEs:
  - `dθ_TO/dt = (Δθ_TO,U − (θ_TO − θ_A)) / (τ_TO · η_cool)`
  - `dθ_HS/dt = (Δθ_HS,U − Δθ_HS) / τ_w`
- Arrhenius aging acceleration factor `F_AA = exp(15000/383 − 15000/(θ_HS + 273))`; cumulative loss-of-life `%LoL` integrates `F_AA · Δt / normal_insulation_life_hours` (`180,000 h`).
- Cooling degradation is represented by `cooling_efficiency_factor` (`0.55` in the interactive injector; `0.70` in Scenario A), lengthening the top-oil time constant.

`TransformerIntelligenceMonitor` compares measured top-oil/hot-spot with a healthy C57.91 digital shadow (residuals in °C) and runs two verified ONNX plugins (`transformer_risk`, `transformer_fault_mode`) to produce risk levels (`NORMAL/ELEVATED/HIGH/CRITICAL`), fault modes (`NORMAL`, `COOLING_DEGRADATION`, `OVERLOAD_RAMP`, `PHASE_UNBALANCE_STRESS`, `SENSOR_FAULT_OR_DRIFT`), a 0–100 health index, cumulative `%LoL` and bisection-derived dynamic thermal headroom (target `110 °C` with derating). No multi-year RUL is claimed.

---

## 4. Module 2 — Fault Detection & FLISR

1. **Detection:** compares telemetry voltages/branch currents against the base-case snapshot. A fault is detected when any bus falls below `0.70 p.u.` or current ratio exceeds `2.2` with voltage depression below `0.90 p.u.`; the optional 5th ONNX `fault_classifier` extends classification to higher-impedance faults with explicit physics guardrails.
2. **Fault type:** deepest-sag phase count maps to `SLG`, `LL` or `THREE_PHASE`.
3. **Zone localization & candidate ranking:** switch-bounded zones and surged branches rank probable faulted line segments; customer census estimates affected/restored/isolated customers, critical loads and modeled SAIDI savings (transparent assumptions `manual 90 min vs FLISR 5 min`).
4. **Restoration planning:** candidate tie switches are isolated (open-before-close), checked for radiality, fault-zone isolation and re-solved in OpenDSS under emergency voltage/loading limits. Every emitted `FlisrPlanEvent` enforces `requires_operator_approval: Literal[True]`; no switching auto-executes.

---

## 5. Module 3 — Renewable Forecast, IEC Wind Physics & HiGHS MILP

- **Forecasting:** `pv_load_forecast.onnx` provides rolling PV and load forecasts; `microgrid_renewable_forecast.onnx` provides 16-step (4-hour) PV, wind and load forecasts when microgrid wind mode is enabled.
- **IEC wind power curve:** wind speed → turbine power uses cut-in `3.0 m/s`, rated `12.0 m/s`, cut-out `25.0 m/s`, rated `200 kW` at bus 67 (IEEE 123), with deterministic seeded wind profile and air-density ratio.
- **Sparse MILP (`RollingHorizonOptimizer`):** solved with SciPy `milp` (HiGHS) over cached sparse constraint templates. Decision variables per horizon step `t` and BESS `b`: charge `P_ch`, discharge `P_dis`, binary mode, stored energy `E[t]`, plus flexible-load schedules, import, export, curtailment, shed and peak import. Constraints include:
  - SoC bounds `soc_min_eff ≤ E[t]/energy ≤ soc_max_eff` (runtime battery constraints can tighten `soc_max` and derate inverter `max_kw`);
  - charge/discharge efficiency dynamics `E[t] = E[t−1] + η_c P_ch Δt − P_dis Δt / η_d`;
  - no simultaneous charge/discharge and inverter limits;
  - power balance `import − export + shed − curtailment = load − PV − wind − Σ BESS + Σ flexible`;
  - transformer thermal import cap derived from M1 headroom, plus soft overload slack;
  - high-voltage reverse-export tightening and near-term voltage-margin pricing;
  - flexible-load energy-delivery obligations and peak demand charge.
- **Cross-module steering:** `ThermalReliefDirective` suppresses step-0 BESS charging during M1 thermal stress; `VoltageGuardDirective` tightens high-voltage regime/export limit from M4; `FaultHoldDirective` clamps step-0 BESS to `0 kW` and holds flexible load at baseline during M2 active faults.

---

## 6. Module 4 — Three-Phase WLS State Estimation & Monitoring

- **Network model:** builds the three-phase node space from OpenDSS topology and a linear DistFlow voltage-drop prior scaled by substation loading ratio `α = P_sub/P_sub,base`.
- **Heterogeneous WLS:** measurements carry source-specific sigmas — `SUBSTATION_SCADA 0.003`, `TRANSFORMER_MONITOR 0.005`, `SMART_METER_AMI 0.010`, `PSEUDO_MEASUREMENT 0.045 p.u.` — plus Laplacian smoothness regularization. The normal equations are solved in sparse form.
- **Bad-data rejection:** iterative Largest Normalized Residual (LNR) test (`threshold 3.5σ`, max 5 iterations) isolates drifted/spoofed measurements, re-solves without them and reports flagged buses.
- **Covariance & observability:** sparse LU factorization of the gain matrix yields exact posterior variance diagonal `diag(G⁻¹)`, posterior sigma and a full-feeder observability map (`DIRECT_SENSOR` vs `PSEUDO_ESTIMATED`).
- **Constraint & topology audit:** NEMA VUF / Fortescue `V2/V1` phase unbalance hotspots, ANSI voltage violations, emerging branch/transformer loading constraints, reverse power-flow branches, deterministic switch-state topology mismatch checks, and 7th ONNX `grid_anomaly_detector` classification with physics guardrails (`NORMAL_STATE`, `SENSOR_BAD_DATA_OR_BIAS`, `TOPOLOGY_MISMATCH`, `VOLTAGE_OR_REVERSE_FLOW_STRESS`, `PHASE_UNBALANCE_OR_OVERLOAD`).

---

## 7. Module 5 — RDSS Energy Accounting, AT&C vs T&D vs NTL

Energy accounting separates physical losses, commercial gaps and suspected theft:

- `Energy Supplied E_sup` — interval energy delivered from substation telemetry;
- `Technical Loss E_tech` — OpenDSS physical losses reconciled over the window;
- `Energy Metered E_metered` — sum of consumer AMI interval readings;
- `Residual Unaccounted E_res = E_sup − E_tech − E_metered`;
- `Billing Efficiency = E_billed / E_sup`;
- `T&D Loss % = (E_sup − E_metered) / E_sup × 100 = E_tech% + residual%`;
- `AT&C Loss % = 1 − (Billing Efficiency × Collection Efficiency)` using default collection efficiency `96.5%`;
- `Suspected NTL % = attributed_suspected_ntl_kwh / E_sup × 100`.

Feature extraction builds scale-invariant meter features (rolling ratio, deficits, zero-read fraction, peer correlation) and 12 root-cause accounting features. `ntl_ranker.onnx` scores anomaly probability; `ntl_root_cause_classifier.onnx` outputs 4-way attribution (`NORMAL`, `METER_DRIFT` → Metering Lab, `COMMERCIAL_BILLING_DISCREPANCY` → Billing Audit, `SUSPECTED_NTL_THEFT` → Revenue Protection). Hierarchical feeder/DT-zone waterfalls reconcile DER PV/wind generation, BESS charge/discharge and flexible-load shifts via M3→M5 `DerAccountingSync`. M4 bad-data flags guard M5 so corrupted buses are rerouted to `TECHNICAL_LOSS_VARIANCE` with zero theft attribution. Every event/waterfall/case enforces `auto_disconnect: Literal[False]`.

---

## 8. Unified Pillar & Interactive Product Layer

- **Closed-loop fusion:** `DecisionFusionEngine` emits seven deterministic UUIDv5 `CrossModuleDirective` loop codes: `M1_TO_M3_THERMAL_RELIEF`, `M4_TO_M3_VOLTAGE_GUARD`, `M4_TO_M1_SENSOR_TRUST`, `M4_TO_M5_BAD_DATA_GUARD`, `M2_TO_M3_FAULT_HOLD`, `M2_TO_M1_BACKUP_HEADROOM_CHECK`, `M3_TO_M5_DER_ACCOUNTING_SYNC`.
- **Composite platform health:** weighted mean M1 `0.25`, M2 `0.20`, M3 `0.20`, M4 `0.20`, M5 `0.15`; status bands `OPTIMAL/ADVISORY/DEGRADED/CRITICAL_ATTENTION`; schema validator enforces `software_only=true`, `human_in_the_loop_flisr=true`, `audit_only_ntl=true`, `proprietary_sdk_used=false`.
- **Interactive controller:** `InteractiveSimulationController` resets deterministic `ScenarioRunner` + pipeline sessions, supports locked playback (`START/PAUSE/STEP/RESET/SET_SPEED`), full replay history, reversible eight-type disturbance injection and builds `DigitalTwinTopologySnapshot` via `topology_view.py` (NetworkX Kamada-Kawai backbone layout cached per feeder, deterministic attachment offsets, per-asset `inspector_details`).
- **Reporting architecture:** `reporting/exporter.py` assembles live unified/module payloads; `pdf_writer.py` emits valid multi-page PDF 1.4 with Helvetica fonts and byte-accurate xref; `png_charts.py` renders deterministic 1200x700 charts with Pillow; CSV is tidy long-format with explicit unit columns; JSON is sorted/pretty machine-readable with honest metadata.
- **Gateway & UI:** FastAPI exposes **38 paths / 39 operations** (including tag `Interactive Product & Reporting`); Streamlit console renders 8 tabs with HTTP/embedded `DashboardClient` parity.

---

## 9. Offline Resilience & Storage

All alerts, fused decisions, telemetry snapshots, cross-module directives, NTL inspection cases, microgrid advisories and MCPTT escalation transcripts are persisted transactionally in SQLite WAL (`PRAGMA journal_mode=WAL`, `synchronous=NORMAL`, `BEGIN IMMEDIATE`, deterministic idempotency keys). During WAN loss, new alerts and microgrid advisories queue in the FIFO outbox; reconnect drains in order with zero duplicates and zero drops. The interactive controller shares the adapter store and projects each live step into the same durable state.
