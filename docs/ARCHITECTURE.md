# GRIDMIND — Production-Grade Master Engineering Plan & Architectural Blueprint

**Project:** GRIDMIND — Edge AI-Powered Digital Twin for Intelligent Power Distribution & Renewable Energy Management  
**Author / Lead Engineer:** Ponvasanth  
**Target Stakeholder:** Director of Operations & Senior Engineering Evaluators, Ecrio Inc.  
**Delivery Model:** 100% Software-Only Industrial Prototype (Zero Physical Hardware)  
**Execution Workflow:** Staged, Test-Driven Build via OpenCode  

---

## 1. Executive Engineering Mandate & Critical Design Decisions

Before writing a single line of code, five architectural decisions lock in industrial credibility and prevent the traps that break typical academic prototypes under senior-engineer review.

### 1.1 Key Technical Findings from Pre-Build Research

| Engineering Area | Common Prototype Trap | GRIDMIND Production Decision |
| :--- | :--- | :--- |
| **Power-Flow Physics Engine** | Using a single-phase positive-sequence solver with an ideal zero-impedance slack bus for three-phase unbalanced feeders. | Use **OpenDSS** via `opendssdirect.py` / `dss-python` (DSS-Extensions) as the single authoritative **three-phase unbalanced** physics and short-circuit engine—cross-platform on Linux/macOS/Windows, with native NumPy arrays, integer `idx` indexing, and finite Thevenin source impedance ($Z_{sc} = V^2 / \text{MVA}_{sc3}$). |
| **Test Feeder Selection** | Building on a toy 4-bus circuit or attempting an unmanageable million-node grid. | Dual-feeder strategy: **Modified IEEE 13-Bus** for fast CI unit/integration tests (< 2 s), and **Modified IEEE 123-Node Test Feeder** (natively equipped with sectionalizing & normally-open tie switches, regulators, and unbalanced laterals) augmented with PV, BESS, and controllable loads for full production demos and FLISR. |
| **Transformer Thermal Physics** | Generating fake sine-wave temperatures or claiming multi-year Remaining Useful Life (RUL) without failure data. | Implement exact **IEEE Std C57.91-2011 Clause 7** coupled differential equations for top-oil rise, winding hot-spot gradient, and Arrhenius Aging Acceleration Factor ($F_{AA}$), scoped honestly to **thermal-risk estimation and abnormal-condition detection**. |
| **Edge AI Runtime & Ecrio Fit** | Running raw Jupyter/Python scripts and claiming "Edge AI." | Package every ML model as a versioned **ONNX** artifact executed via **ONNX Runtime** inside an isolated Edge Gateway service—matching Ecrio `iota-e`'s documented ONNX-based AI Model Plug-in architecture—behind a generic Ecrio-compatible API adapter with an offline store-and-forward buffer. |
| **FLISR & NTL Safety Guardrails** | Autonomous breaker tripping or automatic consumer disconnection. | Strictly **human-in-the-loop**: FLISR verifies radiality (`NetworkX`) and three-phase power-flow limits (`OpenDSS`) before outputting an operator-approved switching sequence; NTL explicitly separates physics-computed technical losses and meter drift from suspected theft without auto-disconnect. |

### 1.2 Ecrio Inc. Alignment Blueprint

Based on Ecrio's official product documentation ([ecrio.com/products](https://www.ecrio.com/products/)) and 2026 platform positioning ([ecrio.com](https://www.ecrio.com/)), GRIDMIND maps cleanly onto Ecrio's exact product interfaces without falsely claiming proprietary SDK execution:

| Ecrio Platform Component | Documented Capability | GRIDMIND Software Emulation / Adapter Contract |
| :--- | :--- | :--- |
| **`iota-e` Edge AI Framework** | Open, API-driven workload framework (Intel/Qualcomm/NVIDIA); ONNX model plug-ins; alert management; offline resilience. | `gridmind-edge` FastAPI + ONNX Runtime service with `/api/v1/plugins`, `/api/v1/infer/{plugin_name}`, `/health`, `/api/v1/alerts`, the five module APIs and unified overview/decision APIs and Interactive Product & Reporting APIs (38 OpenAPI paths / 39 operations), and SQLite WAL offline store-and-forward queue. |
| **`iota-dm` Mobile AI SDK** | Android HMI, voice/touch guided workflows, VoLTE/VoNR/VoIP/PTT alerts. | Standardized JSON mobile alert payload schema (`MobileAlertCard`) with severity, root-cause diagnostics, inspection checklist, and acknowledgment endpoint. |
| **`iota-dg` Smart Glasses SDK** | Hands-free visual overlays and step-by-step field instructions. | Concise HUD-ready JSON instruction schema (`GlassOverlaySteps`) tied to specific transformer/switch asset IDs. |
| **Device Comms / MCPTT Suite** | 3GPP MCPTT, IMS/SIP, SMS/RCS real-time escalation. | Event webhook & dispatch simulator emitting structured escalation transcripts (Control Room <-> Field Crew) with latency timestamps. |
| **Management Console** | Device onboarding, health monitoring, model updates across endpoints. | Edge Gateway heartbeat, ONNX model version registry, and live connectivity toggle (Online / Cloud-Disconnected / Syncing) in the dashboard. |

---

## 2. Rock-Solid System Architecture Foundation

### 2.1 High-Level Architectural Flow

```mermaid
flowchart TB
    subgraph SIM["1. Authoritative Physics Layer (Deterministic Time-Step Engine)"]
        FEEDER["Modified IEEE 123-Node Feeder\n(Substation, Regulators, Lines, Transformers,\nPV, BESS, Controllable Loads, Tie Switches)"]
        OPENDSS["OpenDSS Engine\n(opendssdirect.py / dss-python)"]
        THERMAL["IEEE C57.91-2011\nElectro-Thermal ODE Solver"]
        FEEDER --> OPENDSS
        OPENDSS --> THERMAL
    end

    subgraph SENSORS["2. Virtual Sensor & Telemetry Ingestion"]
        VS["Virtual Sensor Emulator\n(Noise, Drift, Sparsity, Latency, Outages)"]
        MQTT["MQTT Broker (Eclipse Mosquitto)\nFrame topic: gridmind/frames/{feeder_id}\nTransformer topic: gridmind/telemetry/{feeder_id}/transformer/{asset_id}"]
        VS --> MQTT
    end

    subgraph EDGE["3. Locally Emulated Edge AI Runtime (ONNX Runtime + FastAPI)"]
        M4["Mod 4: Grid Visibility\n3-Phase WLS State Estimation\n+ Bad-Data Detection"]
        M1["Mod 1: Transformer Intel\nThermal Residual + ONNX\nAnomaly & Risk Scorer"]
        M2["Mod 2: Fault Intel (FLISR)\nFault Detection/Location +\nNetworkX Radial Restoration"]
        M3["Mod 3: Renewable EMS\nONNX PV/Load Forecast +\nHiGHS Rolling-Horizon BESS"]
        M5["Mod 5: Energy Loss Intel\nEnergy Balance Closure +\nONNX NTL Anomaly Ranker"]

        M4 --> M1
        M4 --> M2
        M4 --> M3
        M4 --> M5
        M1 -. "Thermal Headroom" .-> M3
    end

    subgraph DECISION["4. Decision Support & Persistence"]
        FUSE["Cross-Module Decision Engine\n(Risk Fusion, Priority Scoring, Safety Checks)"]
        DB["Event & Telemetry Store\n(SQLite WAL)"]
        BUF["Offline Resilience Queue\n(Store-and-Forward on Cloud Drop)"]
        FUSE --> DB
        FUSE --> BUF
    end

    subgraph ECRIO["5. Ecrio iota-e Compatible API Adapter & UI"]
        ADAPTER["Generic Ecrio API Adapter\n(ONNX Plugin Registry, Alert Escalation,\niota-dm Mobile & iota-dg Glass Schemas)"]
        UI["Unified Operations Dashboard\n(Streamlit + Interactive Topology & Replay)"]
        ADAPTER --> UI
    end

    SIM --> VS
    MQTT --> EDGE
    EDGE --> FUSE
    BUF --> ADAPTER
    FUSE -. "Operator-Approved\nDispatch & Switching" .-> OPENDSS
```

### 2.2 Canonical Data Contracts (Pydantic v2 Schemas)

Every module communicates strictly through typed, versioned Pydantic v2 schemas—zero untyped dictionaries passed between services:

1. **`TelemetryFrame`**: `timestamp_utc`, `sim_step`, `feeder_id`, `bus_measurements` (per-bus three-phase voltage magnitude/angle, quality flag, `measurement_delay_ms`), `branch_currents_a`, `transformers` (load kVA, phase currents, ambient/top-oil/hot-spot temperatures, $F_{AA}$), `smart_meters`, `pv_outputs_kw`, `bess_soc_pct`, `bess_power_kw`, `switch_states`, `substation_p_kw`/`substation_q_kvar`, `technical_losses_kw`, `sensor_observability_pct`.
2. **`StateEstimateResult`** (Module 4 -> All Modules): `timestamp_utc`, `estimated_voltages_pu`, `voltage_rmse_pu`, `bad_data_flags`, `observability_pct`, `solve_time_ms`.
3. **`TransformerRiskEvent`** (Module 1 -> Decision + Module 3): `asset_id`, `load_factor_k`, `top_oil_c`, `hot_spot_c`, `aging_factor_faa`, `anomaly_score`, `risk_level` (`NORMAL` / `ELEVATED` / `HIGH` / `CRITICAL`), `recommended_headroom_kva`, `inspection_action`.
4. **`FlisrPlanEvent`** (Module 2 -> Decision): `fault_detected`, `fault_type`, `suspected_section`, `affected_buses`, `unserved_kw`, `switching_sequence` (ordered open/close list), `restored_kw`, `radiality_verified`, `powerflow_verified`, `requires_operator_approval: True`.
5. **`DispatchPlanEvent`** (Module 3 -> Decision -> OpenDSS): `horizon_steps`, `bess_setpoints_kw`, `flexible_load_shed_kw`, `predicted_pv_kw`, `predicted_load_kw`, `expected_curtailment_kwh`, `expected_peak_reduction_pct`.
6. **`NtlAuditEvent`** (Module 5 -> Decision): `window_start`, `window_end`, `energy_supplied_kwh`, `energy_metered_kwh`, `technical_loss_kwh`, `unexplained_residual_kwh`, `suspicious_accounts` (ranked list with confidence, drift-vs-theft classification, `auto_disconnect: False`).
7. **`EcrioAlertEnvelope`** (Decision -> Ecrio Adapter -> Dashboard): `alert_id`, `timestamp_utc`, `source_module`, `severity`, `asset_id`, `summary`, `mobile_card` (`iota-dm` schema), `glass_steps` (`iota-dg` schema), `sync_status` (`LOCAL_QUEUED` / `SYNCED` / `ACKNOWLEDGED` / `RESOLVED`), `operator_notes`.

### 2.3 Unified Pillar — Five-Pillar Upgrades, 8 ONNX Plugins & Closed-Loop Cross-Module Fusion (`v2.0.0` / `v3.0.0`)

The Unified Pillar turns five individually capable modules into one closed-loop distribution-grid system. Each pillar was upgraded before fusion:

| Pillar | Key upgrades |
| --- | --- |
| **M1 · Transformer Intelligence** | IEEE C57.91-2011 cumulative aging (`F_EQA`, `%LoL`), 2-hour thermal forecast, phase-unbalance workflow, 5-mode `transformer_fault_mode.onnx`, composite health index and sensor-fault guardrail |
| **M2 · Fault Intelligence & FLISR** | Top-3 probable segment ranking, customer census / modeled SAIDI benefit, full tie-switch candidate audit, protection safety pre-checks, `fault_classifier.onnx` fusion guardrails and SQLite incident lifecycle |
| **M3 · Renewable & Microgrid EMS** | Cubic wind turbine model, deterministic wind profile, typed flexible loads, sparse HiGHS MILP dispatch with ToU tariffs/degradation cost, cached CSC sparsity, `microgrid_renewable_forecast.onnx`, offline autonomy and WAL advisory sync |
| **M4 · Grid Monitoring & State Estimation** | Multi-source weighted WLS, exact sparse-LU posterior covariance / observability map, chi-square residual test, six-category constraint audit, topology consistency checker and `grid_anomaly_detector.onnx` with physics guardrails |
| **M5 · Energy Loss & NTL** | Hierarchical feeder/DT-lateral zone energy accounting, AT&C vs. suspected-NTL separation, four-way root-cause attribution, audit-only SQLite inspection cases and 8th ONNX `ntl_root_cause_classifier.onnx` |

**Eight SHA-256 verified ONNX plugins (`OnnxPluginHost`, `CPUExecutionProvider`):**

| # | Plugin | Owner | Role |
| ---: | --- | --- | --- |
| 1 | `transformer_risk` | M1 | Thermal anomaly / risk scoring |
| 2 | `transformer_fault_mode` | M1 | 5-mode physical degradation diagnosis |
| 3 | `pv_load_forecast` | M3 | 4-hour PV and feeder-load forecast |
| 4 | `ntl_ranker` | M5 | Per-account NTL anomaly probability |
| 5 | `fault_classifier` | M2 | Fault type classification fusion |
| 6 | `microgrid_renewable_forecast` | M3 | 16-step PV / wind / load forecast |
| 7 | `grid_anomaly_detector` | M4 | 5-class grid anomaly classification |
| 8 | `ntl_root_cause_classifier` | M5 | 4-class energy-accounting root cause |

**Five closed-loop cross-module feedback mechanisms in `DecisionFusionEngine` + `GridMindEdgePipeline`:**

1. **Loop A — M4 → M1 / M5 sensor trust & bad-data guard** (`M4_TO_M1_SENSOR_TRUST`, `M4_TO_M5_BAD_DATA_GUARD`): WLS bad-data flags (`max_lnr > 3.0` / `SENSOR_BAD_DATA_OR_BIAS`) pass flagged bus IDs into `CrossModuleContext`; M1 annotates/caps HIGH/CRITICAL thermal risk for flagged transformer sensors at `ELEVATED`; M5 routes flagged meter buses to `TECHNICAL_LOSS_VARIANCE` instead of `SUSPECTED_NTL_THEFT` (never auto-disconnect).
2. **Loop B — M1 → M3 thermal relief** (`M1_TO_M3_THERMAL_RELIEF`): elevated/critical transformer stress (`risk_level`, health `< 65`, or `estimated_minutes_to_120c <= 120`) sends a typed `ThermalReliefDirective` (`target_peak_reduction_kw`, `urgency`) to M3; M3 suppresses step-0 BESS charging during thermal stress and logs exact kW/kVA relief.
3. **Loop C — M4 → M3 voltage guard** (`M4_TO_M3_VOLTAGE_GUARD`): WLS over/under-voltage (`> 1.045` / `< 0.955 p.u.`), reverse flow `> 5.0 kW`, or `VOLTAGE_OR_REVERSE_FLOW_STRESS` sends a `VoltageGuardDirective` with WLS `v_max_pu` / `v_min_pu` / `reverse_flow_kw` into the M3 MILP voltage regime, tightening high-voltage export caps and renewable absorption.
4. **Loop D — M2 → M3 fault hold & M2 → M1 backup headroom check** (`M2_TO_M3_FAULT_HOLD`, `M2_TO_M1_BACKUP_HEADROOM_CHECK`): active faults place M3 in `FAULT_HOLD` (step-0 BESS charging and flexible-load ramp-up held at baseline), while M2 verifies backup/head transformer thermal headroom against restored load; both directives stay advisory (`requires_human_approval: true`) and all FLISR plans retain `requires_operator_approval: Literal[True]`.
5. **Loop E — M3 → M5 DER accounting sync** (`M3_TO_M5_DER_ACCOUNTING_SYNC`): M3 shares step-level PV/wind generation, BESS charge/discharge throughput, flexible-load shift and grid import/export with M5; the RDSS waterfall records DER net flows and `der_accounting_sync_applied` so legitimate battery charging/PV export is never misattributed as theft.

Every emitted `CrossModuleDirective` is deterministic UUIDv5, `auto_disconnect: Literal[False]`, persisted idempotently in SQLite WAL (`cross_module_directives`) and exposed through `GET /api/v1/unified/decisions`; `GET /api/v1/unified/overview` returns the schema-validated `UnifiedPlatformHealthSnapshot` (weighted M1 0.25 / M2 0.20 / M3 0.20 / M4 0.20 / M5 0.15 health score, status, five module summaries, active loops and enforced safety invariants). The Operations Console adds the top-level **Executive Overview — Unified Platform** tab with cross-module loop chart and filterable decision trace table.

### 2.4 Production Repository Structure (OpenCode-Ready)

```text
gridmind/
├── pyproject.toml                     # setuptools build, pinned dependencies & ruff/mypy/pytest config
├── docker-compose.yml                 # Mosquitto MQTT + Edge API + Streamlit UI
├── README.md                          # Architecture overview, quickstart, benchmark table
├── configs/
│   ├── feeder_ieee13.yaml             # Fast CI test feeder config
│   ├── feeder_ieee123.yaml            # Full production demo feeder config
│   ├── transformer_c5791.yaml         # IEEE C57.91 thermal nameplate constants
│   ├── sensors.yaml                   # Noise std, sparsity %, delay ms, fault injection
│   └── scenarios/
│       ├── scenario_a_overload.yaml   # Progressive transformer thermal overload
│       ├── scenario_b_flisr.yaml      # Primary feeder short-circuit + tie-switch FLISR
│       └── scenario_c_solar_ntl.yaml  # Midday PV surge + BESS + NTL injection
├── data/
│   ├── feeders/                       # IEEE 13-bus & IEEE 123-node .dss circuit files
│   ├── profiles/                      # .gitkeep only; seeded load/PV/ambient profiles generated deterministically in Python from scenario YAML configs
│   └── models/                        # Exported .onnx models + metadata manifests
├── src/gridmind/
│   ├── __init__.py
│   ├── schemas/                       # Pydantic v2 contracts (telemetry, events, alerts, unified fusion)
│   ├── simulation/
│   │   ├── opendss_engine.py          # Cross-platform OpenDSSDirect wrapper (idx-cached)
│   │   ├── thermal_model.py           # IEEE Std C57.91-2011 Clause 7 ODE solver
│   │   ├── virtual_sensors.py         # Noise, sparsity, latency, outage injector
│   │   └── scenario_runner.py         # Deterministic time-series orchestrator
│   ├── telemetry/
│   │   ├── mqtt_publisher.py          # MQTT telemetry publisher + MosquittoTransport
│   │   ├── mqtt_subscriber.py         # Edge gateway ingestion consumer
│   │   └── transport.py               # InMemoryTelemetryBroker fallback (CI / Docker-free runs)
│   ├── modules/
│   │   ├── state_estimation/          # Module 4: 3-phase WLS SE + bad-data detector
│   │   ├── transformer_intel/         # Module 1: Thermal residual + ONNX anomaly scorer
│   │   ├── fault_flisr/               # Module 2: Fault detector + NetworkX FLISR solver
│   │   ├── renewable_ems/             # Module 3: ONNX forecaster + HiGHS BESS optimizer
│   │   └── energy_loss/               # Module 5: Energy balance + ONNX NTL ranker
│   ├── edge_runtime/
│   │   ├── onnx_plugin_host.py        # Generic ONNX Runtime plugin loader & latency timer
│   │   ├── decision_engine.py         # Cross-module closed-loop fusion, directives & platform health
│   │   ├── offline_store.py           # SQLite WAL persistence + offline sync buffer
│   │   ├── ecrio_adapter.py           # Ecrio iota-e / iota-dm / iota-dg API adapter
│   │   └── api.py                     # FastAPI server exposing Edge AI endpoints
│   ├── benchmarks/
│   │   ├── baseline_controller.py     # Conventional scheduled/fixed baseline
│   │   └── evaluate.py                # Reproducible Baseline vs. GRIDMIND runner
│   └── dashboard/
│       └── app.py                     # Unified Streamlit operations & field console
└── tests/
    ├── unit/                          # Physics equations, schemas, radiality, thermal ODE
    ├── integration/                   # End-to-end MQTT -> Edge -> Decision -> DB flows
    └── benchmarks/                    # Regression tests asserting beats-baseline invariants
```

---

## 3. Core Mathematical & Engineering Specifications per Module

### Module 1 — Transformer Intelligence (IEEE Std C57.91-2011)
- **Physics:** Coupled first-order thermal ODEs integrated at each simulation step $\Delta t$:
  $$\tau_{\text{to}} \frac{d\theta_{\text{to}}}{dt} = -\theta_{\text{to}} + \theta_a + \Delta\theta_{\text{to},R}\!\left(\frac{K(t)^2 R + 1}{R + 1}\right)^n$$
  $$\tau_w \frac{d\Delta\theta_H}{dt} = \Delta\theta_{H,R} K(t)^{2m} - \Delta\theta_H, \qquad \theta_H(t) = \theta_{\text{to}}(t) + \Delta\theta_H(t)$$
- **Thermal Stress Indicator (Arrhenius $F_{AA}$, 65 °C rise / 110 °C reference):**
  $$F_{AA}(t) = \exp\!\left(\frac{15000}{383} - \frac{15000}{\theta_H(t) + 273}\right)$$
  Operating thresholds per IEEE C57.91: Normal ($\le 105\,^\circ\text{C}$ oil / $\le 120\,^\circ\text{C}$ hot-spot), Planned Overload ($110\,^\circ\text{C}$ / $130\,^\circ\text{C}$), Emergency ($110\,^\circ\text{C}$ / $140\,^\circ\text{C}$).
- **Edge AI Model (ONNX):** `StandardScaler + RandomForestClassifier` (80 trees, depth 8) exported via `skl2onnx` and executed by ONNX Runtime, trained on thermal residuals ($\theta_{\text{measured}} - \theta_{\text{C57.91}}$), phase current unbalance, and rate-of-rise ($d\theta_H/dt$) to detect cooling degradation, incipient overloads, and sensor faults ahead of threshold breach.

### Module 2 — Fault Intelligence & Self-Healing Restoration (FLISR)
- **Detection & Localization:** Monitors three-phase branch-current surges (> 2.2× base current with voltage depression) and bus voltage sags (< 0.70 p.u.) to classify fault type (SLG, LL, three-phase) by sagged-phase count, then localizes the faulted switch-bounded zone on the `NetworkX` feeder topology using the deepest branch-current surge path and voltage-sag evidence.
- **Restoration Optimization:** Two-stage solver:
  1. Isolate the faulted zone by opening upstream/downstream sectionalizing switches.
  2. Search normally-open tie switches to maximize priority-weighted restored load $\sum w_i s_i P_{L,i}$ while minimizing switching count, enforcing **strict tree radiality** (no loops) and validating the candidate topology with a real **OpenDSS three-phase power flow** (all restored buses within $0.95\text{--}1.05\text{ p.u.}$ normal / $0.90\text{--}1.10\text{ p.u.}$ emergency, zero line/transformer ampacity violations).
- **Safety Gate:** Outputs an ordered operator-approval switching plan; never trips switches autonomously without explicit approval flag.

### Module 3 — Renewable Energy & Microgrid Management (EMS)
- **Forecasting (ONNX):** `PolynomialFeatures(2) + StandardScaler + Ridge` (alpha = 10.0) exported via `skl2onnx` and executed by ONNX Runtime as a 4-hour-ahead (16 × 15-min steps) rooftop solar PV and feeder-load forecaster.
- **Rolling-Horizon Optimizer (`scipy.optimize.milp` / HiGHS):** Minimizes net grid import cost + PV curtailment penalty + transformer overload penalty (coupled directly to Module 1's `recommended_headroom_kva`) subject to BESS SoC bounds ($\text{SoC}_{\min} \le \text{SoC}_t \le \text{SoC}_{\max}$), charge/discharge efficiencies ($\eta_c, \eta_d$), inverter kVA rating, and Module 4 voltage margins.

### Module 4 — Grid Visibility (Three-Phase WLS State Estimation)
- **Physics:** Reconstructs full three-phase bus voltage magnitudes and angles $\hat{x}$ from sparse, noisy, delayed virtual measurements (substation SCADA + 20–40% AMI smart-meter coverage) via Gauss-Newton Weighted Least Squares:
  $$\hat{x}^{(k+1)} = \hat{x}^{(k)} + \bigl(H^{\top} W^{-1} H\bigr)^{-1} H^{\top} W^{-1}\bigl(z - h(\hat{x}^{(k)})\bigr)$$
- **Bad-Data Detection:** Computes largest normalized residual $r_i^N$; flags corrupted or spoofed virtual sensors before downstream modules consume them.

### Module 5 — Energy Loss Intelligence (Non-Technical Loss Detection)
- **Physics-Informed Energy Balance:** Over rolling windows (e.g., 24 h), reconciles substation/transformer head-end energy $E_{\text{sup}}$, aggregated downstream smart meters $\sum E_{\text{meter},j}$, and OpenDSS-computed technical line/transformer losses $\hat{E}_{\text{tech}}$:
  $$\Delta E_{\text{NTL}} = E_{\text{sup}} - \sum_{j=1}^{M} E_{\text{meter},j} - \hat{E}_{\text{tech}}$$
- **Attribution & Ranking (ONNX):** Combines feeder residual alerts with an ONNX anomaly scorer trained on consumer load-profile features (sudden drop vs. peer cluster, seasonal mismatch, zero-read streaks) to distinguish meter drift, billing error, and technical loss from suspected theft. Outputs a prioritized inspection queue (`auto_disconnect: False`).

---

## 4. Stage-by-Stage & Phase-by-Phase Execution Plan (OpenCode Roadmap)

Build **strictly in order**. Never start Stage $N+1$ until every Exit Gate in Stage $N$ passes automated `pytest` verification.

---

### STAGE 1: Foundation, Authoritative Physics & Virtual Sensor Pipeline

**Stage Goal:** Establish a clean, typed Python repository with a verified three-phase unbalanced IEEE test feeder running in OpenDSS, IEEE C57.91 thermal physics, and a realistic virtual sensor/MQTT telemetry stream.

| Phase | Concrete Goal | Deliverables / Files | Quantitative Exit Gate (Definition of Done) |
| :--- | :--- | :--- | :--- |
| **Phase 1.1: Repo & Contracts** | Lock down project scaffolding, tooling, and typed data contracts. | `pyproject.toml`, `src/gridmind/schemas/*.py`, `configs/*.yaml`, `tests/unit/test_schemas.py` | `pytest` passes; `ruff` & `mypy` report 0 errors; all 7 Pydantic v2 contracts serialize/deserialize cleanly to JSON. |
| **Phase 1.2: OpenDSS Physics Engine** | Wrap `opendssdirect.py` with fast `idx`-cached access for IEEE 13-Bus (CI) and IEEE 123-Node (demo) augmented with PV, BESS, and switches. | `src/gridmind/simulation/opendss_engine.py`, `data/feeders/*.dss`, `tests/unit/test_opendss.py` | Both feeders converge in < 50 ms/step; base-case bus voltages match IEEE published reference within 0.005 p.u.; switch open/close and fault injection work in-memory without circuit reload. |
| **Phase 1.3: IEEE C57.91 Thermal Solver** | Implement exact Clause 7 top-oil, hot-spot, and $F_{AA}$ ODE solver coupled to OpenDSS transformer kVA. | `src/gridmind/simulation/thermal_model.py`, `configs/transformer_c5791.yaml`, `tests/unit/test_thermal.py` | Unit tests reproduce IEEE C57.91 reference points ($F_{AA} = 1.00$ at 110 °C, $2.71$ at 120 °C, $6.98$ at 130 °C, $17.2$ at 140 °C within 1%). |
| **Phase 1.4: Virtual Sensors & MQTT Stream** | Build deterministic noise/sparsity/delay injector and MQTT pub/sub telemetry pipeline. | `src/gridmind/simulation/virtual_sensors.py`, `src/gridmind/telemetry/*.py`, `docker-compose.yml` (Mosquitto) | 24-hour (96-step, 15-min) simulation streams `TelemetryFrame` packets over the MQTT-compatible bus (live Eclipse Mosquitto or `InMemoryTelemetryBroker` fallback) with zero dropped messages under normal mode and deterministic replay from fixed RNG seed; the live broker round-trip test auto-skips when no broker is listening on `127.0.0.1:1883`. |

---

### STAGE 2: Grid Visibility (State Estimation) & Transformer Intelligence

**Stage Goal:** Deliver the first two core intelligence modules running over live virtual telemetry, establishing the shared grid state and ONNX Edge AI inference pattern.

| Phase | Concrete Goal | Deliverables / Files | Quantitative Exit Gate (Definition of Done) |
| :--- | :--- | :--- | :--- |
| **Phase 2.1: ONNX Edge Plugin Host** | Build reusable ONNX Runtime model loader, manifest validator, and inference latency profiler. | `src/gridmind/edge_runtime/onnx_plugin_host.py`, `tests/unit/test_onnx_host.py` | Loads any `.onnx` model + JSON schema manifest, logs p50/p95 inference latency (ms), and rejects schema mismatches gracefully. |
| **Phase 2.2: Module 4 (3-Phase WLS State Estimation)** | Reconstruct unmeasured bus voltages from sparse, noisy telemetry and detect bad sensor data. | `src/gridmind/modules/state_estimation/*.py`, `tests/unit/test_state_estimation.py` | Converges reliably at 30% meter sparsity with 1% Gaussian voltage noise; voltage RMSE < 0.01 p.u. vs. OpenDSS ground truth; flags injected 10% sensor bias via normalized residual test. |
| **Phase 2.3: Module 1 (Transformer Intelligence)** | Train and export ONNX thermal-anomaly/risk model combining IEEE C57.91 physics residuals with load/phase-unbalance features. | `src/gridmind/modules/transformer_intel/*.py`, `data/models/transformer_risk.onnx`, `tests/unit/test_transformer_intel.py` | Detects synthetic cooling-loss and ramp-overload events before hot-spot exceeds 120 °C; achieves measurable precision/recall on held-out test scenarios; emits valid `TransformerRiskEvent` with `recommended_headroom_kva`. |

---

### STAGE 3: Distribution Fault Intelligence & Self-Healing Simulation (FLISR)

**Stage Goal:** Build physically verified fault detection, localization, and radiality-checked service restoration on the IEEE 123-Node feeder.

| Phase | Concrete Goal | Deliverables / Files | Quantitative Exit Gate (Definition of Done) |
| :--- | :--- | :--- | :--- |
| **Phase 3.1: Fault Injection & Detection** | Create repeatable SLG, LL, and 3-phase fault scenarios in OpenDSS and implement current-surge / voltage-sag detector. | `src/gridmind/modules/fault_flisr/detector.py`, `configs/scenarios/scenario_b_flisr.yaml` | Achieves high detection accuracy across fault types and resistances; zero false triggers during normal peak-load or PV cloud-transient steps. |
| **Phase 3.2: Fault Localization & Isolation** | Map fault signatures onto the `NetworkX` feeder graph to identify the faulted section and bounding sectionalizing switches. | `src/gridmind/modules/fault_flisr/locator.py` | Correctly isolates the faulted zone on IEEE 123-Node test cases and computes exact affected bus list and unserved kW. |
| **Phase 3.3: FLISR Restoration Solver** | Optimize tie-switch reconfiguration maximizing restored priority load with strict radiality + OpenDSS power-flow verification. | `src/gridmind/modules/fault_flisr/restorer.py`, `tests/integration/test_flisr.py` | Every recommended switching plan passes both `NetworkX` radiality check and OpenDSS 3-phase power flow with 0 voltage/ampacity violations; `requires_operator_approval` is strictly `True`. |

---

### STAGE 4: Renewable Energy Management (EMS) & Non-Technical Loss (NTL) Detection

**Stage Goal:** Close the energy-management and revenue-protection loops, proving cross-module interaction with Modules 1 and 4.

| Phase | Concrete Goal | Deliverables / Files | Quantitative Exit Gate (Definition of Done) |
| :--- | :--- | :--- | :--- |
| **Phase 4.1: PV/Load Forecaster (ONNX)** | Train and export short-term (4-hour horizon) solar PV and feeder load forecasters to ONNX. | `src/gridmind/modules/renewable_ems/forecaster.py`, `data/models/pv_load_forecast.onnx` | Verified MAE/RMSE on held-out synthetic/public weather-load profiles; runs inside `onnx_plugin_host.py`. |
| **Phase 4.2: Module 3 (Rolling-Horizon BESS Optimizer)** | Implement HiGHS MILP/LP dispatcher minimizing net cost, PV curtailment, and transformer overload using Module 1 headroom & Module 4 voltages. | `src/gridmind/modules/renewable_ems/optimizer.py`, `tests/unit/test_ems.py` | Zero SoC or inverter bound violations across 7-day simulation; demonstrably reduces peak transformer loading and midday overvoltage vs. fixed-schedule baseline. |
| **Phase 4.3: Module 5 (Physics-Informed NTL Detection)** | Build OpenDSS technical-loss reconciliation + ONNX consumer anomaly ranker separating drift/technical loss from suspected theft. | `src/gridmind/modules/energy_loss/*.py`, `data/models/ntl_ranker.onnx`, `tests/unit/test_ntl.py` | Distinguishes injected meter bypass/tap theft (5–20% feeder NTL) from normal technical loss and 2% meter calibration drift; outputs ranked inspection list with `auto_disconnect: False`. |

---

### STAGE 5: Decision Fusion, Ecrio `iota-e` Adapter, Unified Dashboard & Benchmarks

**Stage Goal:** Unify all five modules into one resilient Edge AI platform with an Ecrio-compatible API layer, interactive demo console, and airtight Baseline-vs-GRIDMIND experimental proof.

| Phase | Concrete Goal | Deliverables / Files | Quantitative Exit Gate (Definition of Done) |
| :--- | :--- | :--- | :--- |
| **Phase 5.1: Decision Fusion & Offline Resilience** | Implement cross-module risk fusion, SQLite WAL persistence, and offline store-and-forward queue that survives simulated cloud disconnect. | `src/gridmind/edge_runtime/decision_engine.py`, `src/gridmind/edge_runtime/offline_store.py` | Integration test cuts simulated cloud link during Scenario A overload: edge continues inferring, generates local alert, buffers events, and synchronizes 100% cleanly on reconnect with zero duplicates. |
| **Phase 5.2: Ecrio `iota-e` Compatible API Adapter** | Expose FastAPI endpoints mirroring Ecrio's ONNX plugin lifecycle, alert escalation, `iota-dm` mobile cards, `iota-dg` glass overlays, and incident acknowledgment. | `src/gridmind/edge_runtime/ecrio_adapter.py`, `src/gridmind/edge_runtime/api.py`, OpenAPI docs (`/docs`) | All REST endpoints verified via `pytest` (`TestClient`); OpenAPI schema auto-generated and cleanly documented; zero claims of proprietary Ecrio SDK execution. |
| **Phase 5.3: Unified Operations & Field Dashboard** | Build interactive Streamlit dashboard with live feeder topology, 5-module views, Scenarios A/B/C playback, Online/Offline toggle, and field engineer acknowledgment workflow. | `src/gridmind/dashboard/app.py`, `docker-compose.yml` | Docker Compose packaging is structurally validated by the packaging tests alongside the native no-Docker launcher `scripts/run_local_stack.py` dry-run/headless AppTest verification; live Mosquitto round-trip auto-skips when no broker is listening on `127.0.0.1:1883`. |
| **Phase 5.4: Baseline vs. GRIDMIND Benchmarks** | Run identical 24-hour Scenarios A & C (96 steps each), 6-hour Scenario B (24 steps), and a 7-day (672-step) closed-loop EMS constraint verification, then export reproducible metrics tables + plots. | `src/gridmind/benchmarks/baseline_controller.py`, `src/gridmind/benchmarks/evaluate.py`, `reports/benchmark_results.json` | Automated benchmark script reproduces exact empirical metrics across all 5 modules plus offline resilience with zero fabricated numbers; ready to drop directly into the executive review deck for Ecrio Inc. |

**v3.0.0 verification scope:** End-to-end empirical benchmarks cover 24-hour Scenarios A and C (96 steps each) and 6-hour Scenario B (24 steps), a 7-day (672-step) closed-loop EMS constraint test, and Unified Pillar cross-module feedback replay metrics (453 directives, composite platform health nominal 99.52 vs. stressed minimum 70.76). Level 3 adds the `InteractiveSimulationController`, `DigitalTwinTopologySnapshot`, eight reversible scenario injectors, CSV/JSON/PDF/PNG report exporters (pure-Python PDF 1.4 writer + 1200x700 Pillow charts), 5 new REST routes (38 paths / 39 operations), an upgraded 8-tab Streamlit product console with HTTP/embedded `DashboardClient` parity, cross-platform `launcher/` scripts, 13 exported JSON Schemas, and the four-volume `docs/handbook/` suite. `docker-compose.yml` is structurally validated by the packaging tests alongside native launchers; live Mosquitto round-trip tests auto-skip when no broker is listening on `127.0.0.1:1883`.

---

## 5. Production Quality Standards (Non-Negotiable Rules for OpenCode)

1. **Deterministic Reproducibility:** Every simulation run, noise draw, fault injection, and train/test split uses an explicit seed from `configs/`. Anyone running `evaluate.py` gets identical numbers.
2. **Zero Silent Failures:** Every OpenDSS power-flow solve checks `dss.Solution.Converged()`; non-convergence raises a structured diagnostic error rather than silently propagating stale voltages.
3. **Strict Layer Separation:** Power-system physics (`simulation/`), AI inference (`modules/`), Edge runtime & persistence (`edge_runtime/`), and visualization (`dashboard/`) never import UI code into backend logic.
4. **Automated Verification Gate:** Every phase ships with `pytest` unit + integration tests, `ruff` lint/format checks, and `mypy` type checking.
5. **Honest Engineering Boundaries:** Never fabricate benchmark metrics, never claim proprietary Ecrio SDK execution without access, never claim multi-year RUL without failure history, and keep all switching/disconnection actions human-in-the-loop.

---

## 6. Reference Grounding

- **Ecrio Inc. Platform & Products (`iota-e`, `iota-dm`, `iota-dg`, Device Comms SDK):** [https://www.ecrio.com/products/](https://www.ecrio.com/products/) and [https://www.ecrio.com/](https://www.ecrio.com/)
- **DSS-Extensions Python APIs (`opendssdirect.py` / `dss-python`):** [https://dss-extensions.org/python_apis.html](https://dss-extensions.org/python_apis.html)
- **IEEE Std C57.91 Thermal & Aging Acceleration Guide Reference:** [https://amperis.com/en/resources/tools/transformer-loading-hot-spot-calculator/](https://amperis.com/en/resources/tools/transformer-loading-hot-spot-calculator/) and [https://grouper.ieee.org/groups/transformers/subcommittees/insulation_life/c57.91/LoadingGuideComparison-IEEE-IEC-R1.pdf](https://grouper.ieee.org/groups/transformers/subcommittees/insulation_life/c57.91/LoadingGuideComparison-IEEE-IEC-R1.pdf)
- **FLISR Two-Stage Restoration & IEEE 123-Node Switching Formulations:** [https://digital-library.theiet.org/doi/full/10.1049/stg2.12021](https://digital-library.theiet.org/doi/full/10.1049/stg2.12021) and [https://pmc.ncbi.nlm.nih.gov/articles/PMC11150389/](https://pmc.ncbi.nlm.nih.gov/articles/PMC11150389/)
