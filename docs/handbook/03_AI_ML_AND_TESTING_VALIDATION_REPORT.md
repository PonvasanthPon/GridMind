# GRIDMIND v3.0.0 — AI/ML and Testing Validation Report

All metrics below are generated live by `gridmind.benchmarks.evaluate` (seed `20260401`, CPython `3.12.16`, `proprietary_sdk_used: false`) and committed in `reports/benchmark_results.json` and `docs/handoff/model_registry.json`. No metric is fabricated.

---

## 1. Eight SHA-256 Verified ONNX Edge Plugins

All models execute locally via `OnnxPluginHost` (`require_checksum=true`, `CPUExecutionProvider`), with manifest SHA-256 checked at load and inference latency measured per call. The 8 plugin checksums are unchanged from the prior release and remain byte-identical on disk.

| Plugin | Owner | Features / Task | ONNX I/O | Held-out validation | Live benchmark p50 / p95 |
| --- | --- | --- | --- | --- | --- |
| `transformer_risk` | M1 | Thermal risk probability from 8 features (`load_factor_k`, top-oil, hot-spot, residuals, rate-of-rise, unbalance, `log1p` aging) | float32 `[N,8]` → label int64, probabilities float32 `[N,2]` | sklearn parity verified; checksum verified | `0.0272 ms` / `0.1145 ms` |
| `transformer_fault_mode` | M1 | 5-class degradation diagnosis (`NORMAL`, `COOLING_DEGRADATION`, `OVERLOAD_RAMP`, `PHASE_UNBALANCE_STRESS`, `SENSOR_FAULT_OR_DRIFT`) | float32 `[N,10]` → label int64, probabilities `[N,5]` | sklearn parity verified; checksum verified | `0.0202 ms` / `0.0725 ms` |
| `fault_classifier` | M2 | 4-class fault classification (multi-resistance SLG/LL/3-phase/healthy) | float32 `[N,12]` → label int64, probabilities `[N,4]` | held-out fault suite; checksum verified | `0.0654 ms` / `0.1052 ms` |
| `pv_load_forecast` | M3 | 12-feature 4-hour PV and feeder-load forecast | float32 `[N,12]` → float32 `[N,32]` | rolling temporal split; checksum verified | `0.1535 ms` / `0.4473 ms` |
| `microgrid_renewable_forecast` | M3 | 16-feature 16-step PV / wind / load forecast | float32 `[N,16]` → float32 `[N,48]` | temporal split; checksum verified | `0.0242 ms` / `0.0797 ms` |
| `grid_anomaly_detector` | M4 | 5-class grid anomaly from 14 audit features with physics guardrails | float32 `[N,14]` → label int64, probabilities `[N,5]` | macro-F1 `1.0000`, min class recall `1.0000`, sklearn parity `1.63e-07` | `0.1351 ms` / `0.4275 ms` |
| `ntl_ranker` | M5 | 8-feature account anomaly / theft probability | float32 `[N,8]` → label int64, probabilities `[N,2]` | held-out account metrics; checksum verified | `0.1954 ms` (p95 not in benchmark JSON) |
| `ntl_root_cause_classifier` | M5 | 12-feature 4-way attribution (`NORMAL`, `METER_DRIFT`, `COMMERCIAL_BILLING_DISCREPANCY`, `SUSPECTED_NTL_THEFT`) | float32 `[N,12]` → label int64, probabilities `[N,4]` | held-out root-cause metrics; checksum verified | `0.0121 ms` / `0.0417 ms` |

Model files, manifests, tensor contracts and exact SHA-256 digests are exported in `docs/handoff/model_registry.json`; 8/8 plugins report `checksum_verified: true`, `onnx_total_errors: 0`.

---

## 2. Baseline vs. GRIDMIND Experimental Validation

### 2.1 Module 4 — Three-Phase WLS State Estimation

| Feeder | Nodes | Direct observability | Baseline RMSE | GRIDMIND RMSE | Improvement | Bias detection (baseline / GRIDMIND) | Post-rejection RMSE | Median solve |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: |
| IEEE 13 | 41 | 31.25% | `0.02347 p.u.` | `0.00724 p.u.` | **69.16% lower** | `False / True` | `0.00726 p.u.` | `1.02 ms` |
| IEEE 123 | 278 | 30.30% | `0.02350 p.u.` | `0.00581 p.u.` | **75.28% lower** | `False / True` | `0.00582 p.u.` | `3.35 ms` |

Averaged over five deterministic sensor draws (~30% observability, 1% voltage noise); `+0.10 p.u.` sensor bias is flagged and rejected on both feeders.

### 2.2 Scenario A — Transformer Thermal Early Warning & M1→M3 Coupling (IEEE 13, 96 steps)

| Metric | Baseline | GRIDMIND | Outcome |
| --- | --- | --- | --- |
| Early warning | Static `120 °C` alarm at step 56 | Model warning at step 52 | **+4 steps / +60 min lead** |
| Peak hot-spot | — | `158.34 °C` | `23` zero-headroom steps |
| Peak substation import | `5,225.73 kW` | `5,164.76 kW` | **1.17% reduction** |
| Peak transformer loading | `6,065.77 kVA` | `6,005.96 kVA` | Lower stress via coupled dispatch |
| Flexible load shed | `0 kWh` | `4,278.32 kWh` | Headroom-driven shedding |
| BESS discharge | `0 kWh` | `486.33 kWh` | Closed-loop support + thermal-relief charge guard |
| `transformer_risk.onnx` | — | p50 `0.0272 ms` / p95 `0.1145 ms` | Sub-millisecond edge inference |

### 2.3 Scenario B — Fault Intelligence & FLISR (IEEE 123, 24 steps, 2 fault events)

| Fault event | Baseline restored | GRIDMIND restored | Switching plan |
| --- | ---: | --- | --- |
| Zone-02 SLG bus 60 | `0 kW` of `1,975 kW` | `1,425 kW (72.15%)` | `OPEN Sw2 → OPEN Sw4 → OPEN Sw6 → CLOSE gridmind_tie_135_160` |
| Zone-04 3PH bus 67 | `0 kW` of `1,425 kW` | `320 kW (22.46%)` | `OPEN Sw4 → OPEN Sw5 → CLOSE gridmind_tie_151_300` |
| **Total** | **`0 / 3,400 kW` (0%)** | **`1,745 / 3,400 kW` (51.32%)** | Radiality `100%` · OpenDSS PF `100%` |

False positives: `0` on healthy steps and `0` on Scenarios A+C. All plans `requires_operator_approval: True`; median planning latency `20.78 ms`; `fault_classifier.onnx` p50/p95 `0.0654/0.1052 ms`. Fault steps fire `M2_TO_M3_FAULT_HOLD` and `M2_TO_M1_BACKUP_HEADROOM_CHECK` (`requires_human_approval: true`); healthy steps emit zero M2 fault directives.

### 2.4 Scenario C — Renewable EMS + Physics-Informed NTL (IEEE 123, 96 steps)

| Module | Metric | Baseline | GRIDMIND | Outcome |
| --- | --- | --- | --- | --- |
| M3 EMS | Peak substation import | `2,357.01 kW` | `2,243.82 kW` | **4.80% reduction** |
| M3 EMS | Peak transformer loading | `2,397.55 kVA` | `2,292.49 kVA` | **4.38% reduction** |
| M3 EMS | Midday max voltage | `1.0445 p.u.` | `1.0435 p.u.` | Lower over-voltage stress |
| M3 EMS | PV curtailment / SoC violations / inverter violations | — | `0.000 kWh` / `0` / `0` | Clean constrained dispatch |
| M3 EMS | HiGHS MILP median solve | — | `2.97 ms` | Under `25 ms` edge gate |
| M3 EMS | Flexible load shifted / cumulative EFC / ToU savings | — | `458.65 kWh` / `1.9062` / `$117.71` | Obligation met, self-consumption `100.0%` |
| M5 NTL | Feeder energy balance | Billing variance only | Supplied `53,485.48 kWh` · metered `49,928.77 kWh` · technical loss `723.98 kWh` · residual `2,832.73 kWh (5.296%)` | Physics-separated residual |
| M5 NTL | Theft accounts | `0` | `3` (`s47`, `s48`, `s49b`) | `SUSPECTED_NTL_THEFT` → Revenue Protection |
| M5 NTL | Drift separation / clean-control false flags | — | `s50c` → `METER_DRIFT` / `0` false theft flags | Four-way attribution separation |
| M5 NTL | RDSS accounting separation | — | Billing eff `93.35%` · collection eff `96.50%` · T&D loss `6.65%` · **AT&C `9.92%`** vs **suspected NTL `4.51%`** · drift `11.32 kWh` · NTL `2,410.26 kWh` | Revenue-at-risk `$337.44` |
| M5 NTL | ONNX latency | — | `ntl_ranker` p50 `0.1954 ms`; `ntl_root_cause_classifier` p50/p95 `0.0121/0.0417 ms` | `auto_disconnect: false` on all records |

### 2.5 Edge Offline Resilience (Scenario A WAN outage steps 40–79)

| Metric | Cloud-only baseline | GRIDMIND SQLite WAL |
| --- | --- | --- |
| Offline duration | 40 steps | 40 steps |
| Alerts during outage | `34` dropped, `0` recovered | `34` buffered offline, `34` synced on reconnect |
| Loss / duplication | `34` lost | `0` dropped, `0` duplicates |
| Pipeline latency | — | median `12.12 ms` (IEEE 13) / `28.00 ms` (IEEE 123) |
| ONNX runtime health | — | `8` plugins loaded, `0` inference errors |

### 2.6 Unified Pillar Closed-Loop Validation (Scenarios A/B/C + bad-data test)

| Metric | Verified value |
| --- | --- |
| Cross-module directives across Scenarios A/B/C | **`453`** (`241` / `95` / `117`) |
| `M1_TO_M3_THERMAL_RELIEF` | A `49`, B `16`, C `0` (total `65`) |
| `M4_TO_M3_VOLTAGE_GUARD` | A `96`, B `23`, C `21` (total `140`) |
| `M4_TO_M1_SENSOR_TRUST` / `M4_TO_M5_BAD_DATA_GUARD` | A `0/0`, B `8/8`, C `0/0` |
| `M2_TO_M3_FAULT_HOLD` / `M2_TO_M1_BACKUP_HEADROOM_CHECK` | A `0/0`, B `8/8`, C `0/0` |
| `M3_TO_M5_DER_ACCOUNTING_SYNC` | A `96`, B `24`, C `96` (total `216`) |
| Composite platform health | nominal `99.52` (`OPTIMAL`) vs stressed min `70.76` (`DEGRADED`) |
| Scenario health (min / mean) | A `76.89 / 92.33`; B `70.76 / 91.25`; C `97.98 / 99.43` (max `99.52`) |
| Bad-data guard test (`+0.10 p.u.` buses `150` & `47`, 4 steps) | `reg1a` annotated; `s47` guarded to `TECHNICAL_LOSS_VARIANCE`; `auto_disconnect: false` |
| Safety invariants | `software_only=true`, `human_in_the_loop_flisr=true`, `audit_only_ntl=true`, `proprietary_sdk_used=false` |

---

## 3. Level 3 Interactive Product Validation

- **Digital Twin topology:** deterministic IEEE 13 and IEEE 123 snapshots with finite coordinates, complete asset-type coverage (`SUBSTATION`, `TRANSFORMER`, `BUS`, `PV_DER`, `BESS`, `CONSUMER_LOAD`), non-empty `inspector_details` and consistent summary counters.
- **Interactive playback:** `START`, `PAUSE`, `STEP` (`+1/+4`), `SET_SPEED` (`1/2/5/10`), `RESET` and `replay_history()` report `telemetry_source: REAL_TIME_SIMULATED_TELEMETRY`; every disturbance is reversible on reset.
- **All 8 injectors verified:** each executes cleanly and returns `responding_modules`; FLISR plans preserve `requires_operator_approval: True`; NTL records preserve `auto_disconnect: False`; battery constraint drill verifies zero MILP constraint violations (`effective_soc_max_pct: 60`, `inverter_derate_factor: 0.5`); communication interruption triggers `AUTONOMOUS_OFFLINE_MODE`, bad-data flags and `M4_TO_M5_BAD_DATA_GUARD`.
- **Report exports verified:** CSV parses with non-empty header/rows; JSON round-trips with `proprietary_sdk_used: false`, `auto_disconnect: false`, `gridmind_version: "3.0.0"`, `telemetry_source: REAL_TIME_SIMULATED_TELEMETRY`; PDF begins `%PDF-1.4`, ends `%%EOF` and exceeds 1 KB; PNG begins `\x89PNG\r\n\x1a\n`, exceeds 1 KB and decodes to `1200x700` via Pillow. Invalid scope/format returns HTTP `422`.
- **API surface:** `38` OpenAPI paths / `39` operations; all 33 original paths retained; 5 new interactive product routes under tag `Interactive Product & Reporting`; all 8 ONNX plugin checksums unchanged.
- **Dashboard parity & UI:** `DashboardClient` HTTP and embedded modes return matching topology, simulation state, control, injection and report outputs; headless Streamlit `AppTest` renders the Home Digital Twin, Asset Inspector, Scenario Injector and Download Center with zero exceptions.
- **Launcher & docs integrity:** shell syntax (`bash -n`) and YAML parse pass; `requirements.txt` matches `pyproject.toml` pins verbatim; all four handbook volumes and README links resolve.

---

## 4. Automated Test-Suite Verification

- `.venv/bin/ruff check .` → exit `0` (`All checks passed!`)
- `.venv/bin/mypy src` → exit `0` (strict mode on `74` source files, zero `# type: ignore`)
- `.venv/bin/pytest -v` → `496` collected tests: `495 passed, 1 skipped` (skip is the live MQTT broker test when no broker listens on `127.0.0.1:1883`), including the 20-test `tests/integration/test_level3_product_experience.py` suite, the 14-test Unified Pillar suite, 475 baseline tests and headless Streamlit `AppTest` product UI checks.
- Official IEEE `.dss` feeders under `data/feeders/` remain immutable (`0`-line diff vs baseline); no tracked SQLite/DB artifacts; protected reference documents untouched.
