# GRIDMIND Part D Stage 1 - Baseline vs GRIDMIND Empirical Benchmark

## Provenance
- Generated at (UTC): `2026-12-17T09:44:27.472284+00:00`
- Git commit: `a8164c4`
- Python: `3.12.16`
- Seed: `20260401`
- proprietary_sdk_used: `False`

## Executive Comparison Table

| Module | Metric | Baseline | GRIDMIND | Improvement |
| --- | --- | --- | --- | --- |
| Module 4 - Grid Visibility (ieee13) | Voltage RMSE (p.u., sparse 30% sensing) | 0.02347 | 0.00832 | 64.5% lower RMSE |
| Module 4 - Grid Visibility (ieee123) | Voltage RMSE (p.u., sparse 30% sensing) | 0.02350 | 0.00930 | 60.4% lower RMSE |
| Module 4 - Bad-Data Detection | +0.10 p.u. sensor bias detection | NOT DETECTED (no estimator) | FLAGGED & REJECTED BY LNR (2/2) | 0/2 baseline vs 2/2 GRIDMIND |
| Module 1 - Transformer Intelligence | Scenario A thermal early-warning lead | 0 min (static 56 alarm) | 60 min lead | warning at step 52 |
| Module 1+3 - Scenario A Coupling | Peak substation import / transformer loading | 5225.7 kW / 6065.8 kVA | 5124.3 kW / 5966.4 kVA | 1.94% import reduction |
| Module 2 - Self-Healing FLISR | Restored load across 2 fault events | 0.0 kW restored (manual) | 1745.0 kW (51.3%) | +1745.0 kW restored; radiality/PF 100%/100% |
| Module 3 - Renewable EMS | Scenario C peak import / transformer loading | 2357.0 kW / 2397.6 kVA | 2242.5 kW / 2291.2 kVA | 4.86% import reduction |
| Module 5 - Energy Loss & NTL | Suspected theft accounts identified / drift separation | 0 identified | 3 identified (s48, s49b, s47) | s50c drift separated=True; clean control false flags=0 |
| Edge Resilience - Offline Store-and-Forward | Alerts during WAN outage | 35 dropped, 0 recovered | 35 buffered, 35 synced | 0 drops, 0 duplicates |

## Module 4 - State Estimation

| Feeder | Nodes | Obs % | Baseline RMSE | GRIDMIND RMSE | RMSE improvement | Bias detected baseline/GRIDMIND | Post-rejection RMSE | Median solve ms |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: |
| ieee13 | 41 | 31.25 | 0.02347 | 0.00832 | 64.53% | False/True | 0.00831 | 0.577 |
| ieee123 | 278 | 30.30 | 0.02350 | 0.00930 | 60.42% | False/True | 0.00933 | 1.593 |

## Scenario A - Thermal Overload & M1 -> M3 Coupling (IEEE 13)

- First baseline static alarm step: `56`
- First GRIDMIND M1 warning step: `52`
- Early-warning lead: `4` steps (`60` minutes)
- Peak substation hot-spot: `158.34 C`
- Zero-headroom M1 steps: `23`
- Baseline peak import: `5225.73 kW`
- GRIDMIND peak import: `5124.29 kW` (`1.94%` reduction)
- Baseline peak transformer: `6065.77 kVA`
- GRIDMIND peak transformer: `5966.36 kVA`
- GRIDMIND flexible load shed: `5334.47 kWh`
- GRIDMIND BESS discharge: `544.24 kWh`
- Transformer ONNX latency p50/p95: `0.0212/0.0568 ms`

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
- Median planning latency: `14.610 ms`

## Scenario C - Renewable EMS & NTL Detection (IEEE 123)

### Module 3 - EMS
- Peak import baseline/GRIDMIND: `2357.01 / 2242.48 kW` (`4.86%`)
- Peak transformer baseline/GRIDMIND: `2397.55 / 2291.20 kVA` (`4.44%`)
- Midday max voltage baseline/GRIDMIND: `1.0445 / 1.0435 p.u.`
- GRIDMIND PV curtailment: `0.000 kWh`
- SoC / inverter violations: `0 / 0`
- Median MILP solve time: `32.82 ms`
- Forecaster ONNX p50/p95: `0.0947/0.1220 ms`

### Module 5 - NTL Energy Balance
- Energy supplied: `53484.94 kWh`
- Energy metered: `49928.77 kWh`
- OpenDSS technical losses: `723.55 kWh`
- Unexplained NTL residual: `2832.62 kWh` (`5.296%`)
- Theft accounts baseline/GRIDMIND: `0 / 3` (s48, s49b, s47)
- 2% drift account separated as METER_DRIFT: `True`
- Clean 96-step control false theft flags: `0`
- All records auto_disconnect=False: `True`
- NTL ranker ONNX p50: `0.1507 ms`

## Edge Offline Resilience (Scenario A WAN Outage)

- Outage steps: `40` to `79` (`40` steps)
- Baseline cloud-only alerts dropped/recovered: `35 / 0`
- GRIDMIND alerts buffered/synced/dropped/duplicates: `35 / 35 / 0 / 0`
- Pipeline median latency IEEE 13 / IEEE 123: `22.08 / 50.44 ms`
- ONNX plugins loaded / total errors: `5 / 0`
