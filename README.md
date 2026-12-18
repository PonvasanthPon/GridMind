# GRIDMIND — Edge AI-Powered Digital Twin for Intelligent Power Distribution & Renewable Energy Management

**Author:** Ponvasanth · **Release:** `v6.0.0-engineering-suite` · **Review audience:** Rajesh Kumar (Director of Operations, Ecrio Inc.) and Ecrio senior engineering

GRIDMIND v6.0.0 delivers **GRIDMIND Desktop — Engineering Suite & Master Feature Specification Traceability**, the native Qt 6 (`PySide6` + `PyQtGraph`) Classic ETAP Light CAD workstation (4-zone layout, zero-overlap SLD labels, 2x HiDPI monochrome icons, C57.91 forecast and three-phase plots, 9-column Bus Results, HiDPI symbol palette) plus `.gmd` project lifecycle, `Ctrl+F` global asset/alarm search, SLD path highlighting and context injectors, AI Model Manager with real 8-model ONNX smoke inference, 4-tab electrical calculation/unit toolkit, live diagnostics JSON export, engineering preferences, and interactive alarm acknowledgement/resolution with CSV exports — zero browser, zero Electron, zero mandatory localhost server.

GRIDMIND is a 100% software-only industrial digital twin that unites authoritative three-phase unbalanced OpenDSS distribution physics and IEEE Std C57.91-2011 transformer thermal ODEs with five coupled edge-intelligence modules. It runs eight SHA-256 verified ONNX Runtime plug-ins, multi-source three-phase WLS state estimation with posterior uncertainty and topology auditing, radiality-verified FLISR restoration, HiGHS MILP renewable/BESS optimization, and physics-informed non-technical-loss detection behind a SQLite WAL offline-resilience store. The platform exposes an Ecrio `iota-e` / `iota-dm` / `iota-dg` / MCPTT-compatible FastAPI gateway with OpenAPI 3.1 docs (38 paths / 39 operations) and an upgraded standalone Streamlit + Plotly product console with 8 tabs. The Unified Pillar cross-module fusion layer closes five feedback loops between M1–M5, persists deterministic UUIDv5 `CrossModuleDirective` traces in SQLite WAL, computes a composite `platform_health_score`, and exposes unified executive overview and decision-log APIs. Level 3 adds an interactive visual Digital Twin, Asset Inspector, playback controls with replay scrubber, eight bounded scenario disturbance injectors, CSV/JSON/PDF/PNG engineering report downloads, cross-platform launchers and a four-volume industrial engineering handbook.

---

## v6.0.0 Engineering Suite (`v6.0.0-engineering-suite`)

| v6.0.0 capability | Verified implementation |
| --- | --- |
| **`.gmd` project lifecycle** | Pydantic `GridMindProjectFile` schema (`schema_version: "1.0"`), indented UTF-8 JSON, `New/Open/Open Recent/Save/Save As/Project Properties/Exit`, up to 8 recent paths in `QSettings("GRIDMIND", "Workstation")`, dirty `*` title indicator and Save/Discard/Cancel unsaved guard. |
| **Global search & SLD context actions** | `Ctrl+F` `AssetSearchDialog` filters all nodes, branches and active alerts by category and substring; Enter/double-click centers/zooms with `#1565C0` selection halo and populates Asset Inspector. Right-click asset menu: Inspect, Zoom, Highlight Connected Path, Clear Path Highlight, Inject Overload (+25%), Inject Fault at Bus, Copy Asset ID & Telemetry; empty-canvas menu: Fit, Clear Highlight, Toggle Grid Dots/Labels, Find. |
| **AI Model Manager** | Loads all 8 ONNX models from `docs/handoff/model_registry.json` and live `OnnxPluginHost`, shows model file/pillar/shapes/size/SHA-256 `VERIFIED`, and runs real `onnxruntime` smoke inference for selected model or **Run All 8 Smoke Tests** with measured latency, output tensor shape and top output. |
| **Electrical Calculation & Unit Toolkit** | 4 native tabs backed by pure deterministic `engineering_calc.py`: 3-phase power & Ohm's law, per-unit/base impedance, NEMA VUF % + ANSI C84.1 Range A + radial voltage drop, bidirectional kW/MW/hp, kVA/MVA, V/kV, °C/°F, Ω/km/Ω/mi conversion. |
| **Validation & System Diagnostics** | Live PASS/FAIL checks for Python/PySide6/PyQtGraph/OpenDSS/ONNX Runtime, 8/8 ONNX SHA-256, IEEE 13/123 `.dss` presence, OpenDSS convergence, SQLite WAL edge store and honest boundaries (`GENERIC_OPEN_API_EMULATION`, `requires_operator_approval=True`, `auto_disconnect=False`), with JSON export. |
| **Preferences, Alarms & Table exports** | Live voltage (`pu`/`kV`), temperature (`°C`/`°F`), decimal precision and default playback speed persisted in `QSettings`/`.gmd`; alarm severity/state/search filters, Acknowledge/Resolve/Acknowledge All/Locate/Export CSV, persisted alarm IDs; right-click context menus on all bottom Study Results tables for Copy Cell, Copy Row TSV, Export Table to CSV and Locate Asset on SLD. |
| **Master Feature Specification** | [`docs/GRIDMIND_MASTER_FEATURE_SPECIFICATION.md`](docs/GRIDMIND_MASTER_FEATURE_SPECIFICATION.md) documents all 31 parts (`MFS-01`–`MFS-31`) with truthful `IMPLEMENTED` / `PARTIAL` / `ROADMAP` traceability to source, desktop dialogs, REST endpoints and tests. |
| **Expanded workspace & inventory tools** | Left Workspace Sidebar Navigator with all 15 workspaces; wired full-width 16-KPI Overview dashboard with generation/consumption, severity charts and critical-asset table; complete File/Edit/View/Simulation/Tools/Reports/Help menus; Dataset Manager (CSV/JSON/TXT/XLSX/SQLite/OpenDSS import + topology/telemetry export); 30-table live Data Inspector; Event Log/Alert Centre history; API Inspector (38 paths/39 operations); Log Viewer; Simulation History/Configuration; 51-template Report Catalogue; 6-tab built-in documentation; 5-tab extended Preferences; SLD double-click inspector, isolation/layer toggles and status-filtered search; system clock/connection/notification status strip. |

---

## Honest Engineering Boundaries & Safety Invariants

GRIDMIND is built for audited executive and engineering review; claims are deliberately bounded and machine-checkable.

| Boundary | Verified behavior |
| --- | --- |
| **Physical scope** | Zero physical hardware. All telemetry and power flow come from 100% software-only IEEE 13-Node and IEEE 123-Node OpenDSS simulations. |
| **Ecrio compatibility** | Generic open-API compatibility adapter modeled on Ecrio's publicly documented interfaces. `proprietary_sdk_used: false` — no proprietary Ecrio SDK binaries or closed-source libraries are executed. |
| **Module 1 scope** | Measurable transformer thermal-risk and anomaly detection based on IEEE C57.91-2011 Clause 7 ODEs and Arrhenius aging (`F_AA`). No fabricated multi-year remaining-useful-life (RUL) claims. |
| **FLISR safety lock** | `requires_operator_approval: Literal[True]` in the `FlisrPlanEvent` Pydantic contract. Every switching plan is advisory and displays `OPERATOR APPROVAL REQUIRED — DO NOT AUTO-EXECUTE`. |
| **NTL safety lock** | `auto_disconnect: Literal[False]` on every `NtlAuditEvent`, waterfall, candidate, inspection case and SQLite row (`CHECK(auto_disconnect = 0)`). The console displays `AUTO-DISCONNECT: DISABLED (AUDIT ONLY)`; alerts are referral-only and no remote consumer disconnection exists. |
| **MCPTT / cloud delivery** | Escalation transcripts are simulated structured records (`simulated_delivery_latency_ms: 18.5`) and cloud sync targets a simulated sink over a real SQLite WAL outbox. |
| **Authoritative physics** | OpenDSS is the sole power-flow solver (three-phase unbalanced with finite Thevenin source impedance); no approximate single-phase or positive-sequence shortcut is used. |

---

## System Architecture

```mermaid
flowchart TB
  subgraph L1["1 · Authoritative Physics"]
    A1["OpenDSS 3-phase unbalanced feeders<br/>IEEE 13-Node · IEEE 123-Node"]
    A2["IEEE Std C57.91-2011 thermal ODEs<br/>top-oil · hot-spot · Arrhenius F_AA aging"]
  end
  subgraph L2["2 · Virtual Sensing & Telemetry"]
    B1["Virtual sensor emulator<br/>sparse observability · noise · faults · NTL injections"]
    B2["Dual-mode telemetry bus<br/>MQTT broker or in-memory broker"]
  end
  subgraph L3["3 · Edge AI Runtime"]
    C1["8 SHA-256 verified ONNX plug-ins<br/>risk · modes · faults · forecast · anomaly · NTL root-cause"]
    C2["Multi-source 3-phase WLS state estimation<br/>observability map · LNR · topology audit · 7th ONNX"]
    C3["FLISR radiality + OpenDSS PF check<br/>HiGHS MILP renewable & BESS EMS"]
  end
  subgraph L4["4 · Decision Fusion & Offline Resilience"]
    D1["Closed-loop cross-module fusion · 5 feedback loops<br/>UUIDv5 directives · composite platform health · safety guardrails"]
    D2["SQLite WAL store-and-forward<br/>FIFO outbox · retries · dead-letter"]
  end
  subgraph L5["5 · Interfaces & Operations"]
    E1["Ecrio-compatible FastAPI gateway<br/>38 OpenAPI paths / 39 operations · Swagger /docs"]
    E2["Streamlit + Plotly Product Console<br/>8 tabs · Digital Twin · scenario injector · report center"]
  end
  L1 --> L2 --> L3 --> L4 --> L5
  A1 --> E1
  A2 --> B1
```

The five coupled modules are:

| Module | Responsibility | Core technique |
| --- | --- | --- |
| **M1 · Transformer Intelligence** | Thermal early warning, risk scoring, headroom estimation | C57.91-2011 thermal model + ONNX `transformer_risk` plug-in |
| **M2 · Fault Intelligence & FLISR** | Fault classification, isolation and tie-switch restoration planning | Sequence thresholds + radiality/OpenDSS-verified search |
| **M3 · Renewable & Microgrid EMS** | 4-hour PV/load forecast, BESS and flexible-load dispatch | ONNX `pv_load_forecast` + HiGHS MILP with SoC/inverter limits |
| **M4 · Grid Monitoring & State Estimation** | Multi-source WLS observability, posterior uncertainty, constraint/topology audit and anomaly classification | Heterogeneous R^-1 WLS + sparse LU covariance + LNR + `grid_anomaly_detector.onnx` |
| **M5 · Energy Loss & NTL** | Hierarchical DT/feeder energy accounting, AT&C vs. suspected NTL decomposition, 4-way root-cause attribution and audit-only field-inspection cases | Energy-balance residual + 12-feature ONNX `ntl_root_cause_classifier` + `ntl_ranker` + SQLite WAL cases |
| **Unified Pillar** | Closed-loop M1–M5 feedback fusion, composite platform health score, typed cross-module decision traces and executive overview | `DecisionFusionEngine` cross-module directives + SQLite WAL directive store + `GET /api/v1/unified/overview` & `/api/v1/unified/decisions` |
| **Interactive Product Layer (v3.0.0)** | Visual digital twin topology, asset inspector, deterministic playback controls, 8 scenario injectors, 4-format report downloads and deployable launchers | `InteractiveSimulationController` + `DigitalTwinTopologySnapshot` + pure-Python PDF 1.4 / Pillow PNG exporters + `/api/v1/twin/topology`, `/api/v1/simulation/*`, `/api/v1/reports/export/*` |

---

## Verified Empirical Benchmarks (Baseline vs. GRIDMIND)

Every value below is measured live by `gridmind.benchmarks.evaluate` and committed in [`reports/benchmark_results.json`](reports/benchmark_results.json) and [`reports/benchmark_summary.md`](reports/benchmark_summary.md). No benchmark number is hardcoded in the platform.

### Module 4 — Three-Phase WLS State Estimation

| Feeder | Nodes | Observability | Baseline RMSE | GRIDMIND RMSE | Improvement | Bias detected (baseline / GRIDMIND) | Post-rejection RMSE | Median solve |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: |
| IEEE 13 | 41 | 31.25% | `0.02347 p.u.` | `0.00724 p.u.` | **69.16% lower** | `False / True` | `0.00726 p.u.` | `1.02 ms` |
| IEEE 123 | 278 | 30.30% | `0.02350 p.u.` | `0.00581 p.u.` | **75.28% lower** | `False / True` | `0.00582 p.u.` | `3.35 ms` |

Five deterministic sensor draws (`config.seed + draw`, ~30% observability, 1% voltage noise) are averaged per feeder; +0.10 p.u. sensor bias is flagged and rejected on both feeders. Pillar 4 adds multi-source weights (`SUBSTATION_SCADA` 0.003, `TRANSFORMER_MONITOR` 0.005, `SMART_METER_AMI` 0.010, `PSEUDO_MEASUREMENT` 0.045 p.u.), an exact sparse-LU posterior uncertainty / observability map, six-category constraint audit, deterministic topology-mismatch separation and the 7th ONNX `grid_anomaly_detector` (macro-F1 `1.0000`, min class recall `1.0000`, parity `1.63e-07`, benchmark p50/p95 `0.1351/0.4275 ms`).

### Scenario A — Transformer Thermal Early Warning + M1→M3 Coupling (IEEE 13, 96 steps)

| Metric | Baseline | GRIDMIND | Result |
| --- | --- | --- | --- |
| First warning / alarm | Static `120 °C` alarm at step `56` | Model-driven warning at step `52` | **+4 steps / +60 min early-warning lead** |
| Peak hot-spot temperature | — | `158.34 °C` | `23` zero-headroom steps identified |
| Peak substation import | `5,225.73 kW` | `5,164.76 kW` | **1.17% reduction** |
| Peak transformer loading | `6,065.77 kVA` | `6,005.96 kVA` | Lower loading via coupled M1→M3 dispatch |
| Flexible load shed | `0 kWh` | `4,278.32 kWh` | Headroom-driven shedding |
| BESS discharge | `0 kWh` | `486.33 kWh` | Closed-loop BESS support + thermal-relief charge guard |
| `transformer_risk.onnx` latency | — | p50 `0.0272 ms` / p95 `0.1145 ms` | Sub-millisecond edge inference |

### Scenario B — Fault Intelligence & FLISR (IEEE 123, 24 steps, 2 fault events)

| Fault event | Baseline restored | GRIDMIND restored | Switching plan |
| --- | ---: | --- | --- |
| Zone-02, SLG bus 60 | `0 kW` of `1,975 kW` | **`1,425 kW` (72.15%)** | `OPEN Sw2 → OPEN Sw4 → OPEN Sw6 → CLOSE gridmind_tie_135_160` |
| Zone-04, 3PH bus 67 | `0 kW` of `1,425 kW` | **`320 kW` (22.46%)** | `OPEN Sw4 → OPEN Sw5 → CLOSE gridmind_tie_151_300` |
| **Total** | **`0 / 3,400 kW` (0%)** | **`1,745 / 3,400 kW` (51.32%)** | Radiality `100%` · OpenDSS 3-phase PF `100%` |

False positives: `0` on healthy steps and `0` on Scenarios A+C. All plans carry `requires_operator_approval: True`; median planning latency `20.78 ms`; `fault_classifier.onnx` p50/p95 `0.0654/0.1052 ms`. Fault steps also fire `M2_TO_M3_FAULT_HOLD` and `M2_TO_M1_BACKUP_HEADROOM_CHECK` directives (both `requires_human_approval: True`).

### Scenario C — Renewable EMS + Physics-Informed NTL (IEEE 123, 96 steps)

| Module | Metric | Baseline | GRIDMIND | Result |
| --- | --- | --- | --- | --- |
| **M3 EMS** | Peak substation import | `2,357.01 kW` | `2,243.82 kW` | **4.80% reduction** |
| **M3 EMS** | Peak transformer loading | `2,397.55 kVA` | `2,292.49 kVA` | **4.38% reduction** |
| **M3 EMS** | Midday maximum voltage | `1.0445 p.u.` | `1.0435 p.u.` | Lower over-voltage stress |
| **M3 EMS** | PV curtailment / SoC violations / inverter violations | — | `0.000 kWh` / `0` / `0` | Clean constrained dispatch |
| **M3 EMS** | HiGHS MILP median solve | — | `2.97 ms` | Under `25 ms` edge gate |
| **M3 EMS** | Flexible load shifted / cumulative EFC / ToU savings | — | `458.65 kWh` / `1.9062` / `$117.71` | Obligation met, self-consumption `100.0%` |
| **M3 EMS** | `pv_load_forecast.onnx` / `microgrid_renewable_forecast.onnx` latency | — | p50 `0.1535` / `0.0242 ms` | Sub-millisecond |
| **M5 NTL** | Energy balance | Feeder billing variance only | Supplied `53,485.48 kWh` · metered `49,928.77 kWh` · OpenDSS technical loss `723.98 kWh` · residual `2,832.73 kWh` (`5.296%`) | Physics-separated residual |
| **M5 NTL** | Theft accounts identified | `0` | **`3` (`s48`, `s49b`, `s47`)** | `SUSPECTED_NTL_THEFT` → `REVENUE_PROTECTION` |
| **M5 NTL** | Drift separation / clean-control false flags | — | `s50c` separated as `METER_DRIFT` → `METERING_LAB` / `0` | No false theft classification |
| **M5 NTL** | `ntl_ranker.onnx` / 8th `ntl_root_cause_classifier.onnx` latency | — | p50 `0.1954` / `0.0121 ms` (p95 `0.0417 ms`) | `auto_disconnect: false` on all records |
| **M5 NTL** | RDSS accounting separation | — | Billing eff `93.35%` · collection eff `96.50%` · T&D loss `6.65%` · **AT&C loss `9.92%`** vs **suspected NTL `4.51%`** · drift `11.32 kWh` · NTL `2,410.26 kWh` | Estimated revenue-at-risk `$337.44` |

### Edge Offline Resilience — Scenario A WAN Outage (steps 40–79)

| Metric | Cloud-only baseline | GRIDMIND SQLite WAL |
| --- | --- | --- |
| Offline duration | `40` steps | `40` steps |
| Alerts during outage | `34` dropped, `0` recovered | `34` buffered offline, `34` synced on reconnect |
| Loss / duplication | `34` lost | `0` dropped, `0` duplicates |
| Unified 5-module pipeline latency | — | median `12.12 ms` (IEEE 13) / `28.00 ms` (IEEE 123) |
| ONNX runtime health | — | `8` plugins loaded, `0` inference errors · `grid_anomaly_detector` p50/p95 `0.1351/0.4275 ms` · `ntl_root_cause_classifier` p50/p95 `0.0121/0.0417 ms` |

### Unified Pillar — Cross-Module Closed-Loop Fusion & Platform Health (`v3.0.0`)

Every directive below is emitted live by `DecisionFusionEngine` during the benchmark pipeline replays and persisted idempotently in SQLite WAL (`cross_module_directives`). The composite `platform_health_score` is the weighted mean of M1 Fleet Health (0.25), M2 Fault/Restoration Readiness (0.20), M3 Microgrid Constraint & Autonomy (0.20), M4 WLS Observability & Chi-Square Integrity (0.20), and M5 Energy-Accounting Health (0.15).

| Loop code | Source → target | Scenario A | Scenario B | Scenario C | Total |
| --- | --- | ---: | ---: | ---: | ---: |
| `M1_TO_M3_THERMAL_RELIEF` | M1 → M3 | `49` | `16` | `0` | `65` |
| `M4_TO_M3_VOLTAGE_GUARD` | M4 → M3 | `96` | `23` | `21` | `140` |
| `M4_TO_M1_SENSOR_TRUST` | M4 → M1 | `0` | `8` | `0` | `8` |
| `M4_TO_M5_BAD_DATA_GUARD` | M4 → M5 | `0` | `8` | `0` | `8` |
| `M2_TO_M3_FAULT_HOLD` | M2 → M3 | `0` | `8` | `0` | `8` |
| `M2_TO_M1_BACKUP_HEADROOM_CHECK` | M2 → M1 | `0` | `8` | `0` | `8` |
| `M3_TO_M5_DER_ACCOUNTING_SYNC` | M3 → M5 | `96` | `24` | `96` | `216` |
| **All directives** | | **`241`** | **`95`** | **`117`** | **`453`** |

| Unified platform metric | Verified value |
| --- | --- |
| Composite health — nominal (Scenario C max) | `99.52` (`OPTIMAL`) |
| Composite health — stressed minimum (Scenario B fault/heavy-data window) | `70.76` (`DEGRADED`) |
| Scenario A health min / mean | `76.89 / 92.33` |
| Scenario B health min / mean | `70.76 / 91.25` |
| Scenario C health min / mean / max | `97.98 / 99.43 / 99.52` |
| Registered ONNX plugins / safety invariants | `8 / True` |
| Bad-data injection test (`+0.10 p.u.` on buses `150` & `47`) | `M4_TO_M1_SENSOR_TRUST` + `M4_TO_M5_BAD_DATA_GUARD` fire; `reg1a` annotated; `s47` guarded to `TECHNICAL_LOSS_VARIANCE` |
| Safety locks | Every directive `auto_disconnect: false`; M2 directives `requires_human_approval: true`; `safety_invariants` enforced by schema validator |

**Benchmark provenance:** Python `3.12.16`, seed `20260401`, IEEE 13-Node and IEEE 123-Node feeders, live report in `reports/benchmark_results.json`, `proprietary_sdk_used: false`. Interactive figures live in [`reports/figures/`](reports/figures/).

---

## ONNX Edge AI Plugin Registry

All eight plug-ins execute through the SHA-256 verifying `OnnxPluginHost` with `CPUExecutionProvider`. Full tensor specs, manifest links and full digests are exported in [`docs/handoff/model_registry.json`](docs/handoff/model_registry.json).

| Plug-in | Model file | Size | SHA-256 prefix | Input shape | Output shape(s) | Measured latency |
| --- | --- | ---: | --- | --- | --- | --- |
| `transformer_risk` | `data/models/transformer_risk.onnx` | `110,481 B` | `62508bd889b8` | `features` float32 `[batch, 8]` | `label` int64, `probabilities` float32 `[batch, 2]` | p50 `0.0272 ms` / p95 `0.1145 ms` |
| `transformer_fault_mode` | `data/models/transformer_fault_mode.onnx` | `152,177 B` | `aa68f68b7af0` | `features` float32 `[batch, 10]` | `label` int64, `probabilities` float32 `[batch, 5]` | p50 `0.0202 ms` / p95 `0.0725 ms` |
| `fault_classifier` | `data/models/fault_classifier.onnx` | `566,227 B` | `9d612bf9a0d4` | `features` float32 `[batch, 12]` | `label` int64, `probabilities` float32 `[batch, 4]` | p50 `0.0654 ms` / p95 `0.1052 ms` |
| `pv_load_forecast` | `data/models/pv_load_forecast.onnx` | `20,579 B` | `bd140e9e5f30` | `features` float32 `[batch, 12]` | `variable` float32 `[batch, 32]` | p50 `0.1535 ms` / p95 `0.4473 ms` |
| `microgrid_renewable_forecast` | `data/models/microgrid_renewable_forecast.onnx` | `4,591 B` | `15fe9f4cf947` | `features` float32 `[batch, 16]` | `variable` float32 `[batch, 48]` | p50 `0.0242 ms` / p95 `0.0797 ms` |
| `grid_anomaly_detector` | `data/models/grid_anomaly_detector.onnx` | `270,994 B` | `b15167b04e0f` | `features` float32 `[batch, 14]` | `label` int64, `probabilities` float32 `[batch, 5]` | p50 `0.1351 ms` / p95 `0.4275 ms` |
| `ntl_ranker` | `data/models/ntl_ranker.onnx` | `23,172 B` | `5d95f242491d` | `features` float32 `[batch, 8]` | `label` int64, `probabilities` float32 `[batch, 2]` | p50 `0.1954 ms` (`p95` not in benchmark JSON) |
| `ntl_root_cause_classifier` | `data/models/ntl_root_cause_classifier.onnx` | `235,467 B` | `3e2434a60791` | `features` float32 `[batch, 12]` | `label` int64, `probabilities` float32 `[batch, 4]` | p50 `0.0121 ms` / p95 `0.0417 ms` |

---

## Classic ETAP Light CAD Workstation (`v5.0.0-etap-workstation`)

| ETAP CAD capability | Verified implementation |
| --- | --- |
| **Authentic Light CAD Theme** | Complete replacement of the dark dashboard theme with crisp light silver-gray chrome (`#F3F5F8` / `#E9EDF2`), blue-gray MDI headers (`#DCE4F0`), white plotting backgrounds, white/slate spreadsheet tables, 1 px `#C5CEDB` borders and native DejaVu Sans / monospace typography. |
| **White Dotted CAD One-Line Diagram** | Pure white `#FFFFFF` drafting canvas with 24 px `#CBD5E1` grid dots, bold navy `#1565C0` busbars, crisp black IEEE symbols, red closed / green open breaker squares, orthogonal black Manhattan conductors, inline red `P` / blue `Q` load-flow annotations, dark-slate bus voltage labels, yellow ETAP overload/caution callout boxes, fault lightning + `TRIPPED` markers and a toggleable translucent green-yellow-red Voltage Contour `QImage` heatmap behind the vector symbols. |
| **4-Zone Workstation Layout** | Native menu bar + compact engineering ribbon toolbar (`Run`, `Pause`, `Step +1`, `Reset`, zoom/grid/contour/labels + 8 exclusive Study Mode buttons); left narrow **Symbol Palette** (10 custom `QPainter` IEEE symbol tiles with live counts and CAD filtering) + **Project Explorer** `QTreeWidget`; center white CAD SLD + right **Analysis & Plots — Real-Time Study** MDI pane; bottom 6-tab **Study Results** spreadsheet (`Bus Results`, `Branch / Transformer`, `Generation & Storage`, `Cross-Module Decisions`, `Alarms & Warnings (N)`, `Asset Inspector`) and slim status bar with inline replay slider. |
| **8 Study Modes** | `Load Flow` (default: Hot-Spot Temperature + Three-Phase Bus Voltage plots), `Thermal` (M1), `FLISR` (M2), `Microgrid` (M3), `State Est` (M4), `Energy Loss` (M5), `Scenario Lab` (all 8 injectors) and `Reports` (native CSV/JSON/PDF/PNG exports). |
| **Pre-Stepped Live Startup** | Startup executes `RESET → STEP 1 → PAUSE`, lands on the white CAD One-Line Diagram in `Load Flow` mode with `transformer:xfm1` selected, live Asset Inspector rows, populated Load Flow thermal/voltage plots and `Step: 1/96 (PAUSED)` status bar. |
| **Honest Boundaries** | Status bar always displays `REAL-TIME SIMULATED TELEMETRY`; FLISR always requires `requires_operator_approval=True` (`OPERATOR APPROVAL REQUIRED — DO NOT AUTO-EXECUTE`); NTL always shows `Audit-Only: Auto-Disconnect Disabled` (`auto_disconnect=False`); `GENERIC_OPEN_API_EMULATION` and `proprietary_sdk_used=False` remain unchanged. |

---

## Native Qt 6 Desktop Workstation (`v4.0.0-desktop-workstation`)

| Desktop capability | Verified implementation |
| --- | --- |
| **100% Native Qt 6 Shell** | PySide6 `6.12.1` + PyQtGraph `0.14.0` `QMainWindow` with 9 screens, dark ADMS/ETAP QSS theme, menu bar (`File`, `Simulation`, `View`, `Tools`, `Help`), top control toolbar, live alarm ticker and status bar. No browser, no `QWebEngineView`, no Electron, no Streamlit dependency inside `src/gridmind/desktop/`. |
| **QGraphicsScene Electrical SLD** | Pure vector `QPainter` symbols: substation busbar, IEEE dual-winding transformer with live loading/hot-spot callout, SCADA square breaker/tie switches, PV/wind/BESS DER units, ANSI-colored bus nodes, consumer load arrows, energization-colored feeder edges, reverse-power-flow chevrons, fault lightning overlays and a floating energization legend. IEEE 13 renders `39` nodes / `22` edges / `5` transformers; IEEE 123 renders `237` nodes / `146` edges / `8` transformers. |
| **9 Engineering Screens** | `Overview`, `Digital Twin`, `Transformer Analytics` (M1), `Fault Management` (M2), `Renewable Management` (M3), `Grid State Estimation` (M4), `Energy Intelligence` (M5), `Scenario Laboratory` and `Reports`. |
| **Background QThread Bridge** | `SimulationEngineBridge` wraps `EcrioAdapterService` + `InteractiveSimulationController`; OpenDSS, 8 ONNX Runtime plugins, HiGHS MILP and WLS state estimation run off the GUI thread via Qt Signals/Slots, with deterministic `sync_mode=True` for headless tests. |
| **Interactive Workflows** | Playback controls (`Start`, `Pause`, `Step +1`, `Step +4`, `Reset`, `1x/2x/5x/10x`), bottom replay scrubber, all 8 bounded scenario injectors, FLISR `Approve`/`Reject`/`Resolve` with MCPTT transcripts (`requires_operator_approval=True`), NTL field-crew `Dispatch`/`Close` (`auto_disconnect=False`), M3 offline autonomy (`LOCAL_EDGE_AUTONOMOUS`), M4 read-only sensor-bias/switch-mismatch audits and native OS CSV/JSON/PDF 1.4/PNG exports. |
| **Desktop Launchers & Installer** | `launcher/start_desktop.sh` (Linux/macOS, supports `--dry-run`), `launcher/start_desktop.bat` (Windows), `packaging/windows/build_windows.ps1` (PyInstaller + Inno Setup 6), `packaging/windows/gridmind.iss` and `.github/workflows/build-windows-installer.yml` (GitHub Actions `windows-latest` producing `GRIDMIND_Setup.exe`). |
| **Honest Boundaries** | Top bar always shows `REAL-TIME SIMULATED TELEMETRY — SOFTWARE-ONLY DIGITAL TWIN`; FLISR displays `OPERATOR APPROVAL REQUIRED — DO NOT AUTO-EXECUTE`; NTL displays `AUTO-DISCONNECT: DISABLED (AUDIT ONLY)`; `GENERIC_OPEN_API_EMULATION` and `proprietary_sdk_used: false` everywhere; no multi-year RUL claims. |

---

## Level 3 Interactive Product Experience (`v3.0.0-ecrio-handover`)

| Product capability | Verified implementation |
| --- | --- |
| **Visual Digital Twin** | `GET /api/v1/twin/topology` returns live `DigitalTwinTopologySnapshot` nodes (`SUBSTATION`, `TRANSFORMER`, `BUS`, `PV_DER`, `WIND_DER`, `BESS`, `CONSUMER_LOAD`) and edges (`FEEDER_LINE`, `TRANSFORMER_LINK`, `SECTIONALIZING_SWITCH`, `TIE_SWITCH`) laid out deterministically with NetworkX Kamada-Kawai and per-asset `inspector_details`. |
| **Interactive Simulation Controls** | `GET /api/v1/simulation/state` and `POST /api/v1/simulation/control` support `START`, `PAUSE`, `STEP`, `RESET` and `SET_SPEED` (`1x/2x/5x/10x`) with full `replay_history()` and `telemetry_source: REAL_TIME_SIMULATED_TELEMETRY`. |
| **8 Scenario Disturbance Injectors** | `POST /api/v1/simulation/inject` supports `TRANSFORMER_OVERLOAD`, `TRANSFORMER_DEGRADATION`, `FEEDER_FAULT` (`SLG`/`LL`/`THREE_PHASE`), `RENEWABLE_FLUCTUATION`, `BATTERY_CONSTRAINT`, `VOLTAGE_IMBALANCE`, `ENERGY_THEFT_DISCREPANCY` and `COMMUNICATION_INTERRUPTION`, reversible on reset with FLISR/NTL safety locks preserved. |
| **Multi-Format Report Exports** | `GET /api/v1/reports/export/{scope}/{fmt}` streams `CSV`, `JSON`, PDF 1.4 and `PNG` (1200x700) for `unified`, `m1_transformer`, `m2_fault_flisr`, `m3_microgrid`, `m4_state_estimation` and `m5_ntl_accounting` with honest metadata (`gridmind_version: "3.0.0"`, `proprietary_sdk_used: false`, `auto_disconnect: false`). |
| **Standalone Product UI** | Streamlit Home tab **Distribution Grid Digital Twin Command Center** renders 8 executive KPIs, live Plotly digital twin map, Asset Inspector, playback controls, replay scrubber, 8-scenario injector and a Download Center; each module tab also exposes per-module CSV/JSON/PDF/PNG downloads. |
| **Deployable Launchers** | `launcher/start.sh` / `launcher/stop.sh` (Linux/macOS) and `launcher/start.bat` / `launcher/stop.bat` (Windows) prefer Docker Compose and fall back to `.venv/bin/python scripts/run_local_stack.py`; `Dockerfile`, `docker-compose.yml` and pinned `requirements.txt` are synchronized to v3.0.0. |
| **Industrial Handbook** | Four partner-grade handbooks under [`docs/handbook/`](docs/handbook/): installation/user manual, technical design, AI/ML validation report, and limitations/deployment capability matrix. |

---

## Quickstart

### Quick Launch (`launcher/`)

#### Flagship — Native Qt 6 Desktop Workstation (`v4.0.0`)

Linux / macOS:

```bash
./launcher/start_desktop.sh            # launch the native Qt 6 workstation
./launcher/start_desktop.sh --dry-run  # print resolved command without launching
```

Windows:

```bat
launcher\start_desktop.bat
```

Windows installer (`GRIDMIND_Setup.exe`): run the **Build Windows Installer** GitHub Actions workflow (`.github/workflows/build-windows-installer.yml`) or on a Windows build host run `powershell -ExecutionPolicy Bypass -File packaging\windows\build_windows.ps1`. The installer places GRIDMIND in `{autopf}\GRIDMIND`, creates Desktop and Start Menu shortcuts, registers an uninstaller and bundles `LICENSE`.

#### Optional Ecrio Open-API Gateway + Streamlit Console / Docker Stack

Linux / macOS:

```bash
./launcher/start.sh            # Docker Compose if available, else native .venv launcher
./launcher/start.sh --local    # force native .venv launcher
./launcher/stop.sh
```

Windows (CMD / PowerShell):

```bat
launcher\start.bat
launcher\stop.bat
```

Both optional web-stack launchers print the browser URLs: Streamlit product console at <http://localhost:8501> and FastAPI Swagger UI at <http://localhost:8000/docs>.

### Option A — Native Local Launch (No Docker Required)

```bash
.venv/bin/python scripts/run_local_stack.py
```

Wait for `Edge API healthy` and `Dashboard ready`, then open:

- Swagger UI / OpenAPI 3.1: <http://127.0.0.1:8000/docs>
- Operations & Field Console (Streamlit + Plotly): <http://127.0.0.1:8501>

Use `.venv/bin/python scripts/run_local_stack.py --dry-run` to print resolved commands and URLs without spawning processes. The launcher uses the project virtual environment (CPython 3.12); the gateway defaults to SQLite WAL storage and streams live scenario traces to the dashboard over HTTP.

### Option B — Docker Compose Stack (Mosquitto + Edge API + Dashboard)

```bash
docker compose up --build
```

The compose stack starts Eclipse Mosquitto on `1883`, the FastAPI edge gateway on `http://127.0.0.1:8000/docs`, and the Streamlit console on `http://127.0.0.1:8501`, sharing a persistent runtime volume for SQLite WAL state. Configuration lives in `docker-compose.yml`, `Dockerfile`, and `configs/mosquitto/mosquitto.conf`.

### Reproduce Benchmarks & Verification Gates

```bash
.venv/bin/python -m gridmind.benchmarks.evaluate --output-dir reports
.venv/bin/python scripts/export_handoff_assets.py --output-dir docs/handoff
QT_QPA_PLATFORM=offscreen .venv/bin/pytest -v
.venv/bin/ruff check .
.venv/bin/mypy src
```

The benchmark command re-executes every OpenDSS simulation, ONNX inference, HiGHS MILP, FLISR plan and WAL outage live and rewrites the JSON, Markdown and five Plotly HTML figures. The full test suite covers units, multi-stage integrations, headless Streamlit AppTest, headless native Qt 6 desktop tests (`tests/desktop/test_qt_desktop_workstation.py`), Docker/desktop launcher validation and `tests/benchmarks/test_benchmark_invariants.py` beats-baseline assertions. The live MQTT broker test auto-skips only when no broker is listening on `127.0.0.1:1883`. Strict mypy covers every source file with zero `# type: ignore`; official IEEE `.dss` feeders under `data/feeders/` are immutable.

---

## Reusable Handoff Assets & Repository Map

| Handoff asset | Path |
| --- | --- |
| **Installation & User Manual (with 15-minute demo script)** | [`docs/handbook/01_INSTALLATION_AND_USER_MANUAL.md`](docs/handbook/01_INSTALLATION_AND_USER_MANUAL.md) |
| **Technical Design & Power Modelling Handbook** | [`docs/handbook/02_TECHNICAL_DESIGN_AND_POWER_MODELLING.md`](docs/handbook/02_TECHNICAL_DESIGN_AND_POWER_MODELLING.md) |
| **AI/ML & Testing Validation Report** | [`docs/handbook/03_AI_ML_AND_TESTING_VALIDATION_REPORT.md`](docs/handbook/03_AI_ML_AND_TESTING_VALIDATION_REPORT.md) |
| **Limitations, Assumptions & Industrial Deployment Capability Matrix** | [`docs/handbook/04_LIMITATIONS_ASSUMPTIONS_AND_INDUSTRIAL_DEPLOYMENT.md`](docs/handbook/04_LIMITATIONS_ASSUMPTIONS_AND_INDUSTRIAL_DEPLOYMENT.md) |
| **10-Minute Ecrio Executive Live Demo Runbook** | [`docs/handoff/DEMO_RUNBOOK_ECRIO.md`](docs/handoff/DEMO_RUNBOOK_ECRIO.md) |
| **OpenAPI 3.1 specification (38 paths / 39 operations)** | [`docs/handoff/openapi.json`](docs/handoff/openapi.json) and [`docs/handoff/openapi_ecrio_compatible.json`](docs/handoff/openapi_ecrio_compatible.json) |
| **13 JSON Schemas (Draft 2020-12: 7 module + 3 Unified Pillar + 3 Interactive Product contracts)** | [`docs/handoff/schemas/`](docs/handoff/schemas/) |
| **SHA-256 verified ONNX model registry** | [`docs/handoff/model_registry.json`](docs/handoff/model_registry.json) |
| **Machine-readable benchmark results** | [`reports/benchmark_results.json`](reports/benchmark_results.json) |
| **Executive benchmark summary** | [`reports/benchmark_summary.md`](reports/benchmark_summary.md) |
| **Interactive Plotly benchmark figures** | [`reports/figures/`](reports/figures/) |

The thirteen exported contracts under `docs/handoff/schemas/` are the seven module contracts (`telemetry_frame.schema.json`, `state_estimate_result.schema.json`, `transformer_risk_event.schema.json`, `flisr_plan_event.schema.json` — locks `requires_operator_approval` to `const: true`, `dispatch_plan_event.schema.json`, `ntl_audit_event.schema.json` — locks `auto_disconnect` to `const: false`, and `ecrio_alert_envelope.schema.json`), the three Unified Pillar contracts (`cross_module_directive.schema.json`, `unified_platform_health_snapshot.schema.json`, `unified_decision_log_response.schema.json`), and the three Interactive Product contracts (`digital_twin_topology_snapshot.schema.json`, `interactive_simulation_state_response.schema.json`, `scenario_injection_response.schema.json`). Module 4 exposes `GET /api/v1/grid/state`, `GET /api/v1/grid/observability` and `POST /api/v1/grid/topology/audit` for monitoring, observability queries and isolated read-only audit injection (`LIVE_CHECK`, `INJECT_SENSOR_BIAS`, `INJECT_SWITCH_MISMATCH`). Module 5 adds `GET /api/v1/ntl/accounting`, `GET /api/v1/ntl/cases`, `POST /api/v1/ntl/cases/{case_id}/dispatch` and `POST /api/v1/ntl/cases/{case_id}/close` for AT&C vs. suspected-NTL energy accounting, four-way root-cause attribution, and audit-only field-inspection case lifecycle with Ecrio `MCPTT_PTT` dispatch/closure transcripts. The Unified Pillar adds `GET /api/v1/unified/overview` and `GET /api/v1/unified/decisions` for the composite five-module platform health snapshot and filterable cross-module decision trace log. Level 3 adds `GET /api/v1/twin/topology`, `GET /api/v1/simulation/state`, `POST /api/v1/simulation/control`, `POST /api/v1/simulation/inject` and `GET /api/v1/reports/export/{scope}/{fmt}` under the `Interactive Product & Reporting` OpenAPI tag.

| Repository area | Contents |
| --- | --- |
| `src/gridmind/simulation/` | OpenDSS engine, C57.91-2011 thermal model, virtual sensors, scenario runner, interactive controller, digital twin topology builder |
| `src/gridmind/modules/` | M1 `transformer_intel`, M2 `fault_flisr`, M3 `renewable_ems`, M4 `state_estimation`, M5 `energy_loss` |
| `src/gridmind/edge_runtime/` | ONNX host, unified 5-module pipeline, decision fusion, SQLite WAL offline store, Ecrio adapter, FastAPI gateway |
| `src/gridmind/desktop/` | Native Qt 6 (PySide6 + PyQtGraph) Classic ETAP Light CAD workstation: 4-zone layout, white dotted CAD SLD + voltage contour, Symbol Palette/Project Explorer, 8 MDI study panes, 6-tab Study Results spreadsheet, `QThread` engine bridge and native report exports |
| `src/gridmind/dashboard/` | Typed dual-mode client, pure Plotly chart builders, optional Streamlit product console (8 tabs) |
| `src/gridmind/reporting/` | CSV/JSON exporter, zero-dependency PDF 1.4 writer and Pillow PNG chart renderer |
| `launcher/` | Native Qt 6 desktop launchers (`start_desktop.sh`, `start_desktop.bat`) plus optional web-stack launchers (`start.sh` / `stop.sh`, `start.bat` / `stop.bat`) |
| `packaging/windows/` | Turnkey Windows PyInstaller + Inno Setup 6 pipeline (`build_windows.ps1`, `gridmind.iss`) producing `GRIDMIND_Setup.exe` |
| `docs/handbook/` | Four-volume industrial engineering handbook suite |
| `src/gridmind/benchmarks/` | Conventional baseline controller, live evaluator, benchmark schemas |
| `scripts/` | `run_local_stack.py` native launcher, `export_handoff_assets.py` contract exporter, `verify_env.py` environment check |
| `configs/`, `data/models/`, `data/feeders/` | Versioned YAML configuration, SHA-256 verified ONNX plugins + manifests, immutable IEEE feeders |
| `tests/` | Unit, integration, packaging, dashboard AppTest, benchmark invariant and handoff contract suites |

## License

Copyright (c) 2026 Ponvasanth. All Rights Reserved. See [LICENSE](LICENSE).
