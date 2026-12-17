# GRIDMIND v3.0.0 — Limitations, Assumptions and Industrial Deployment Handbook

This handbook states plainly what Ecrio receives today as a runnable software product and what is required to integrate GRIDMIND into production utility operations.

---

## 1. Capability Matrix — What Ecrio Receives Today vs. Requires Industrial Integration

| Capability | Works today on a laptop | Requires utility / industrial integration |
| --- | --- | --- |
| **Power-system physics** | Real three-phase unbalanced OpenDSS simulation of unmodified IEEE 13-Node and IEEE 123-Node feeders; in-memory DER/BESS/switch/fault controls | Utility-specific feeder `.dss`/CYME/Synergi models, as-built conductor/impedance/transformer data, GIS topology, engineering validation per feeder |
| **Telemetry source** | **Real-Time Simulated Telemetry** via virtual sensors, broker and SQLite WAL persistence | Live SCADA/RTU/PMU/AMI ingestion, protocol adapters (DNP3, IEC 61850, Modbus, MQTT), historian/time-series database, cyber-security segmentation and authentication |
| **Transformer intelligence (M1)** | C57.91-2011 thermal ODE shadow, residual anomaly detection, verified ONNX risk/fault-mode plugins, dynamic headroom | Per-asset nameplate/thermal parameters, top-oil/hot-spot RTD wiring and calibration, cooling-system state, utility maintenance/loading policies; no multi-year RUL without audited failure history |
| **Fault & FLISR (M2)** | Fault detection/classification, probable segment ranking, customer/SAIDI census, candidate tie-switch plans with radiality and OpenDSS power-flow verification; operator approval required | Protection-relay coordination and settings study, SCADA switch telemetry, ADMS/DMS switching execution interface, utility switching orders and safety sign-off; certified protection relay behavior is NOT provided |
| **Microgrid EMS (M3)** | ONNX PV/wind/load forecast, IEC wind curve, HiGHS sparse MILP respecting SoC/inverter/thermal/voltage constraints, offline autonomy reserve | Real inverter/BESS/load-control gateways, market tariff feeds, utility dispatch authorization, real-time closed-loop control certification |
| **Grid monitoring / WLS (M4)** | Multi-source 3-phase WLS with posterior uncertainty, LNR bad-data rejection, constraint/topology audit, 7th ONNX anomaly detector | Live measurement quality engineering, metering/SCADA source calibration, utility topology model synchronization, state-estimator tuning per network |
| **Energy accounting / NTL (M5)** | Hierarchical feeder/DT-zone RDSS waterfall, AT&C vs T&D vs suspected NTL separation, four-way attribution, audit-only inspection case lifecycle | Billing-system integration, collection-efficiency feeds, AMI/consumer master data, revenue-protection field workflows, legal/privacy review; **no remote disconnect** by design (`auto_disconnect: false`) |
| **Ecrio compatibility** | Generic open-API adapter shaped like documented `iota-e` / `iota-dm` / `iota-dg` / MCPTT flows; `proprietary_sdk_used: false` | Actual Ecrio proprietary SDK binaries/entitlements, certified MCPTT/IMS/RCS core and talkgroup provisioning, device management, formal compatibility conformance testing |
| **Unified cross-module fusion** | Seven deterministic UUIDv5 closed-loop directive types, composite platform health score, SQLite WAL decision trace and safety invariants | Site-specific control-room SOP mapping, operator-role authorization, audit retention policy and regulatory record-keeping |
| **Interactive product & reporting** | Visual digital twin, asset inspector, playback/replay scrubber, 8 synthetic disturbance injectors, CSV/JSON/PDF/PNG downloads, Docker/native launchers, Swift/OpenAPI docs | SSO/role-based access control, HTTPS/TLS termination, API gateway rate limits, enterprise backup/DR, vulnerability scanning and signed container supply chain |
| **Deployment** | Single-node FastAPI + Streamlit + optional Mosquitto Docker Compose stack or native `.venv` launch | High-availability orchestration, monitoring/observability stack, secrets management, air-gapped installation packaging, support/SLA |

---

## 2. Explicit Limitations

1. **Software-only digital twin:** zero physical hardware, zero live utility SCADA/AMI connections. Every live feed is labeled `REAL_TIME_SIMULATED_TELEMETRY`.
2. **Decision support only:** GRIDMIND is not a certified protection relay, substation controller or physical breaker actuator. It never auto-executes switching (`requires_operator_approval` locked `True`) and never auto-disconnects consumers (`auto_disconnect` locked `False`).
3. **Generic Ecrio compatibility:** no proprietary Ecrio SDK binaries are executed (`proprietary_sdk_used: false`). MCPTT/IMS/RCS transcripts and cloud sync use simulated delivery sinks; MQTT transport is real local broker messaging.
4. **Transformer scope:** thermal/aging/risk/headroom calculations use IEEE C57.91-2011 equations and observed simulation windows. GRIDMIND does **not** claim multi-year remaining-useful-life prediction without audited multi-year failure history.
5. **Feeder scope:** validated on IEEE 13-Node and IEEE 123-Node test feeders. Applying to real utility feeders requires feeder-specific models, parameter validation and engineering acceptance tests.
6. **ONNX models:** eight local ONNX models with SHA-256 verification run on `CPUExecutionProvider`; model drift on real utility distributions must be monitored with site data and retraining governance (retraining would produce new checksum-verified artifacts).
7. **Model assumptions:** constant-power loads within OpenDSS, deterministic analytic scenario profiles, simplified critical-customer census, modeled SAIDI assumptions (`manual 90 min` vs `FLISR 5 min`), and simulated MCPTT latency (`18.5 ms`) are transparent simulation assumptions, not guarantees.
8. **PDF/PNG output:** PDF reports are generated by a self-contained PDF 1.4 writer (Helvetica text and tables), and PNG charts are deterministic `1200x700` rendered charts; both are intended for engineering review and executive handoff, not certified regulatory filings.

---

## 3. Assumptions Register

| Area | Assumption in current release |
| --- | --- |
| Observability | Default AMI/voltage observation sparsity `35%` (Scenarios B/C override to `100%` where needed); substation bus always observable |
| Measurement noise | Voltage `0.4%`, current `1%`, temperature `0.35 °C`, meter `0.5%` defaults in `configs/sensors.yaml` |
| BESS | SoC bounds `15–90%` standard, offline autonomy reserve `25%` (operator override `15–50%`); charge/discharge efficiency `94%`; degradation cost `$0.04/kWh` |
| Tariff / collection | Default tariff `$0.14/kWh`, collection efficiency `96.5%`, configurable via API parameters |
| Wind resource | IEC-style cut-in `3 m/s`, rated `12 m/s`, cut-out `25 m/s`; runtime wind bus 67 on IEEE 123 |
| Safety | Every FLISR plan and every NTL audit path enforces the Pydantic literal locks at model validation and SQLite check-constraint level |
| Storage | SQLite WAL with `BEGIN IMMEDIATE` transactions, idempotent deterministic keys, FIFO outbox; runtime files stay out of version control |

---

## 4. Recommended Industrial Integration Path

1. **Phase A — Digital-twin onboarding (2–4 weeks):** import utility feeder models and master data, validate power flow against known operating snapshots, calibrate transformer/feeder parameters, tune observation map.
2. **Phase B — Read-only telemetry shadow mode (4–8 weeks):** connect SCADA/AMI feeds through a secured edge gateway, run GRIDMIND advisory-only in parallel with existing DMS/protection; compare WLS estimates, fault detections and NTL attributions against field outcomes.
3. **Phase C — Operator workflow and Ecrio SDK integration:** integrate actual Ecrio SDKs and MCPTT/IMS/RCS infrastructure, map alerts to control-room SOPs, configure role-based approvals, audit retention and cybersecurity controls (TLS, SSO, secrets, signed images).
4. **Phase D — Certified operational deployment:** complete protection-coordination and switching studies, utility safety sign-off, site acceptance testing and change management. Keep human-in-the-loop approval and audit-only NTL locks until explicitly re-certified through governance.

---

## 5. Handover Summary

Ecrio receives a complete, independently runnable `v3.0.0-ecrio-handover` software product: documented launchers, container definitions, pinned requirements, 38-path/39-operation API with Swagger docs, 8 verified ONNX plugins, unified five-module dashboard with interactive digital twin and injectors, four-format report exports, automated regression/benchmark/product suites, and four partner-grade handbooks. All claims in this package are bounded, reproducible and backed by live code or committed benchmark artifacts.
