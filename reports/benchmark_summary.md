# GRIDMIND Part D Stage 1 - Baseline vs GRIDMIND Empirical Benchmark

## Provenance
- Generated at (UTC): `2026-12-17T16:13:50.723140+00:00`
- Git commit: `6706d7e`
- Python: `3.12.16`
- Seed: `20260401`
- proprietary_sdk_used: `False`

## Executive Comparison Table

| Module | Metric | Baseline | GRIDMIND | Improvement |
| --- | --- | --- | --- | --- |
| Module 4 - Grid Visibility (ieee13) | Voltage RMSE (p.u., sparse 30% sensing) | 0.02347 | 0.00724 | 69.2% lower RMSE |
| Module 4 - Grid Visibility (ieee123) | Voltage RMSE (p.u., sparse 30% sensing) | 0.02350 | 0.00581 | 75.3% lower RMSE |
| Module 4 - Bad-Data Detection | +0.10 p.u. sensor bias detection | NOT DETECTED (no estimator) | FLAGGED & REJECTED BY LNR (2/2) | 0/2 baseline vs 2/2 GRIDMIND |
| Module 1 - Transformer Intelligence | Scenario A thermal early-warning lead | 0 min (static 56 alarm) | 60 min lead | warning at step 52 |
| Module 1+3 - Scenario A Coupling | Peak substation import / transformer loading | 5225.7 kW / 6065.8 kVA | 5164.8 kW / 6006.0 kVA | 1.17% import reduction |
| Module 2 - Self-Healing FLISR | Restored load across 2 fault events | 0.0 kW restored (manual) | 1745.0 kW (51.3%) | +1745.0 kW restored; radiality/PF 100%/100% |
| Module 3 - Renewable EMS | Scenario C peak import / transformer loading | 2357.0 kW / 2397.6 kVA | 2243.8 kW / 2292.5 kVA | 4.80% import reduction |
| Module 5 - Energy Loss & NTL | Suspected theft accounts identified / drift separation | 0 identified | 3 identified (s48, s49b, s47) | s50c drift separated=True; clean control false flags=0 |
| Edge Resilience - Offline Store-and-Forward | Alerts during WAN outage | 34 dropped, 0 recovered | 34 buffered, 34 synced | 0 drops, 0 duplicates |
| Unified Pillar - Cross-Module Closed-Loop Fusion | Composite platform health (nominal vs. stressed) | Independent module silos (no feedback directives) | nominal 99.52 / stressed min 70.76 | 453 cross-module directives fired across Scenarios A/B/C; 8 ONNX plugins |

## Module 4 - State Estimation

| Feeder | Nodes | Obs % | Baseline RMSE | GRIDMIND RMSE | RMSE improvement | Bias detected baseline/GRIDMIND | Post-rejection RMSE | Median solve ms |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: |
| ieee13 | 41 | 31.25 | 0.02347 | 0.00724 | 69.16% | False/True | 0.00726 | 1.022 |
| ieee123 | 278 | 30.30 | 0.02350 | 0.00581 | 75.28% | False/True | 0.00582 | 3.350 |

## Scenario A - Thermal Overload & M1 -> M3 Coupling (IEEE 13)

- First baseline static alarm step: `56`
- First GRIDMIND M1 warning step: `52`
- Early-warning lead: `4` steps (`60` minutes)
- Peak substation hot-spot: `158.34 C`
- Zero-headroom M1 steps: `23`
- Baseline peak import: `5225.73 kW`
- GRIDMIND peak import: `5164.76 kW` (`1.17%` reduction)
- Baseline peak transformer: `6065.77 kVA`
- GRIDMIND peak transformer: `6005.96 kVA`
- GRIDMIND flexible load shed: `4278.32 kWh`
- GRIDMIND BESS discharge: `486.33 kWh`
- Transformer ONNX latency p50/p95: `0.0272/0.1145 ms`

## Scenario B - Fault Intelligence & FLISR (IEEE 123)

- Fault events evaluated: `2`
- Zone-02 (SLG bus 60): unserved `1975.0 kW`, baseline restored `0.0 kW`, GRIDMIND restored `1425.0 kW` (`72.2%`)
- Zone-02 switching: `OPEN Sw2 -> OPEN Sw4 -> OPEN Sw6 -> CLOSE gridmind_tie_135_160`
- Zone-04 (3PH bus 67): unserved `1425.0 kW`, baseline restored `0.0 kW`, GRIDMIND restored `320.0 kW` (`22.5%`)
- Zone-04 switching: `OPEN Sw4 -> OPEN Sw5 -> CLOSE gridmind_tie_151_300`
- Total restored: `1745.0 / 3400.0 kW` (`51.3%`)
- Radiality / OpenDSS PF pass rate: `100.0% / 100.0%`
- False positives healthy steps / Scenario A+C: `0 / 0`
- All plans require operator approval: `True`
- Median planning latency: `20.782 ms`

## Scenario C - Renewable EMS & NTL Detection (IEEE 123)

### Module 3 - EMS
- Peak import baseline/GRIDMIND: `2357.01 / 2243.82 kW` (`4.80%`)
- Peak transformer baseline/GRIDMIND: `2397.55 / 2292.49 kVA` (`4.38%`)
- Midday max voltage baseline/GRIDMIND: `1.0445 / 1.0435 p.u.`
- GRIDMIND PV curtailment: `0.000 kWh`
- SoC / inverter violations: `0 / 0`
- Median MILP solve time: `2.97 ms`
- Forecaster ONNX p50/p95: `0.1535/0.4473 ms`
- 6th plugin microgrid_renewable_forecast ONNX p50/p95: `0.0242/0.0797 ms` (inferences: 96)
- Flexible-load energy shifted: `458.65 kWh` (obligation met: True)
- Cumulative BESS EFC: `1.9062`
- ToU cumulative cost/savings: `$8769.48 / $117.71`
- Renewable self-consumption: `100.00%`
- Final microgrid operating condition: `NORMAL_GRID_CONNECTED`

### Module 5 - NTL Energy Balance
- Energy supplied: `53485.48 kWh`
- Energy metered: `49928.77 kWh`
- OpenDSS technical losses: `723.98 kWh`
- Unexplained NTL residual: `2832.73 kWh` (`5.296%`)
- Theft accounts baseline/GRIDMIND: `0 / 3` (s48, s49b, s47)
- 2% drift account separated as METER_DRIFT: `True`
- Clean 96-step control false theft flags: `0`
- All records auto_disconnect=False: `True`
- NTL ranker ONNX p50: `0.1954 ms`
- 8th ONNX ntl_root_cause_classifier p50/p95: `0.0121/0.0417 ms`
- Energy accounting: commercial gap `0.00 kWh`, meter drift `11.32 kWh`, suspected NTL `2410.26 kWh`
- RDSS KPIs: billing eff `93.35%`, collection eff `96.50%`, T&D loss `6.65%`, AT&C loss `9.92%`, suspected NTL `4.51%`, revenue-at-risk `$337.44`

## Edge Offline Resilience (Scenario A WAN Outage)

- Outage steps: `40` to `79` (`40` steps)
- Baseline cloud-only alerts dropped/recovered: `34 / 0`
- GRIDMIND alerts buffered/synced/dropped/duplicates: `34 / 34 / 0 / 0`
- Pipeline median latency IEEE 13 / IEEE 123: `12.12 / 28.00 ms`
- ONNX plugins loaded / total errors: `8 / 0`
- 7th ONNX grid_anomaly_detector p50/p95: `0.1351/0.4275 ms`

## Unified Pillar - Cross-Module Closed-Loop Intelligence Fusion

- Nominal platform health score (Scenario C max): `99.52`
- Stressed platform health score (min across Scenarios A/B): `70.76`
- Scenario A health min/mean: `76.89 / 92.33`
- Scenario B health min/mean: `70.76 / 91.25`
- Scenario C health min/mean/max: `97.98 / 99.43 / 99.52`
- Scenario A active loops: `M1_TO_M3_THERMAL_RELIEF, M3_TO_M5_DER_ACCOUNTING_SYNC, M4_TO_M3_VOLTAGE_GUARD`
- Scenario B active loops: `M1_TO_M3_THERMAL_RELIEF, M2_TO_M1_BACKUP_HEADROOM_CHECK, M2_TO_M3_FAULT_HOLD, M3_TO_M5_DER_ACCOUNTING_SYNC, M4_TO_M1_SENSOR_TRUST, M4_TO_M3_VOLTAGE_GUARD, M4_TO_M5_BAD_DATA_GUARD`
- Scenario C active loops: `M3_TO_M5_DER_ACCOUNTING_SYNC, M4_TO_M3_VOLTAGE_GUARD`
- Scenario A loop counts: `{"M1_TO_M3_THERMAL_RELIEF": 49, "M2_TO_M1_BACKUP_HEADROOM_CHECK": 0, "M2_TO_M3_FAULT_HOLD": 0, "M3_TO_M5_DER_ACCOUNTING_SYNC": 96, "M4_TO_M1_SENSOR_TRUST": 0, "M4_TO_M3_VOLTAGE_GUARD": 96, "M4_TO_M5_BAD_DATA_GUARD": 0}`
- Scenario B loop counts: `{"M1_TO_M3_THERMAL_RELIEF": 16, "M2_TO_M1_BACKUP_HEADROOM_CHECK": 8, "M2_TO_M3_FAULT_HOLD": 8, "M3_TO_M5_DER_ACCOUNTING_SYNC": 24, "M4_TO_M1_SENSOR_TRUST": 8, "M4_TO_M3_VOLTAGE_GUARD": 23, "M4_TO_M5_BAD_DATA_GUARD": 8}`
- Scenario C loop counts: `{"M1_TO_M3_THERMAL_RELIEF": 0, "M2_TO_M1_BACKUP_HEADROOM_CHECK": 0, "M2_TO_M3_FAULT_HOLD": 0, "M3_TO_M5_DER_ACCOUNTING_SYNC": 96, "M4_TO_M1_SENSOR_TRUST": 0, "M4_TO_M3_VOLTAGE_GUARD": 21, "M4_TO_M5_BAD_DATA_GUARD": 0}`
- Registered ONNX plugins: `8`
- Safety invariants verified: `True`
