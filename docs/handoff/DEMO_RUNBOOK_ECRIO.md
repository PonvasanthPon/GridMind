# GRIDMIND — 10-Minute Executive Live Demo Runbook

**Presenter:** Ponvasanth  
**Audience:** Rajesh Kumar (Director of Operations, Ecrio Inc.) and Ecrio senior engineering  
**Goal:** Demonstrate the complete GRIDMIND `v3.0.0-ecrio-handover` edge AI digital twin live in 10 minutes — Swagger/OpenAPI (38 paths / 39 operations), all five coupled modules, the Unified Operations Overview and closed-loop cross-module fusion, the interactive Digital Twin Command Center with 8 scenario injectors and CSV/JSON/PDF/PNG downloads, SQLite WAL outage recovery, and `iota-e` / `iota-dm` / `iota-dg` / MCPTT field workflows — using only measured results and honest boundaries.

## Presenter Ground Rules

- State plainly that this is a 100% software-only OpenDSS IEEE 13-Node / IEEE 123-Node digital twin with zero physical hardware.
- State plainly that the Ecrio integration is a **generic open-API compatibility adapter** (`proprietary_sdk_used: false`); no proprietary Ecrio SDK binaries are executed.
- Never claim multi-year transformer remaining-useful-life prediction, autonomous breaker tripping, autonomous consumer disconnection, or real MCPTT network delivery. FLISR plans require operator approval; NTL records are audit-only (`auto_disconnect: false`).

---

## 1. Pre-Flight Checklist (5 Minutes Before the Meeting)

### Launch the Complete Stack (No Docker Required)

From the repository root:

```bash
.venv/bin/python scripts/run_local_stack.py
```

Wait for both readiness lines:

```text
Edge API healthy: http://127.0.0.1:8000/docs
Dashboard ready: http://127.0.0.1:8501
```

Optional dry check of the resolved commands and URLs:

```bash
.venv/bin/python scripts/run_local_stack.py --dry-run
```

For a clean counter baseline, start from a fresh runtime database (runtime databases are untracked/generated locally): remove `data/runtime/gridmind_edge.sqlite*` before launching if a previous run exists.

### Health Check

In a second terminal or browser tab:

```bash
curl -s http://127.0.0.1:8000/health
```

Expected key fields:

- `"status": "HEALTHY"`
- `"loaded_plugins_count": 8` (plug-in names include `transformer_risk`, `transformer_fault_mode`, `fault_classifier`, `microgrid_renewable_forecast`, `grid_anomaly_detector`, `pv_load_forecast`, `ntl_ranker`, `ntl_root_cause_classifier`)
- `"sqlite_journal_mode": "wal"`
- `"connectivity_mode": "ONLINE"`
- `"compatibility_profile": {"mode": "GENERIC_OPEN_API_EMULATION", "proprietary_sdk_used": false, ...}` with disclaimer `"Generic open-API compatibility adapter modeled on Ecrio documented interfaces; no proprietary Ecrio SDK binaries are executed."`

`uptime_seconds` and `timestamp_utc` will vary by run; the status fields above must match.

### Browser Tabs to Stage

1. **Tab 1 — Swagger UI / OpenAPI 3.1:** `http://127.0.0.1:8000/docs`
2. **Tab 2 — Operations & Field Console:** `http://127.0.0.1:8501` (8 tabs; open **Home — Digital Twin Command Center** or **Executive Overview — Unified Platform** first)
3. **Tab 3 — Benchmark figures:** open the five interactive HTML files in `reports/figures/`:
   - `reports/figures/fig1_state_estimation_rmse.html`
   - `reports/figures/fig2_scenario_a_thermal_coupling.html`
   - `reports/figures/fig3_scenario_b_flisr_restoration.html`
   - `reports/figures/fig4_scenario_c_ems_ntl.html`
   - `reports/figures/fig5_edge_latency_resilience.html`
4. **Reference tab:** `reports/benchmark_summary.md` and `reports/benchmark_results.json`

---

## 2. Minute-by-Minute Live Script (00:00 – 10:00)

### 00:00–01:30 | Edge AI Gateway & Ecrio `iota-e` Alignment (Swagger `/docs`)

1. Open `http://127.0.0.1:8000/docs`. Point out:
   - Title **GRIDMIND Edge AI Gateway (Ecrio iota-e Compatible API)**, OpenAPI `3.1.0`, version `0.1.0`.
   - **38 paths / 39 operations** spanning health, `iota-e` ONNX plugins, alerts/field workflows, connectivity/offline sync, MCPTT escalations, FLISR incidents, microgrid EMS status/schedule/mode (`Module 3`), grid monitoring state/observability/topology audit (`Module 4`), energy accounting and NTL inspection cases (`Module 5`), unified platform overview and cross-module decision traces (`Unified Platform Intelligence`), interactive digital twin topology/simulation controls/scenario injectors/report exports (`Interactive Product & Reporting`), and scenario replay.
   - The OpenAPI description explicitly states `proprietary_sdk_used is False` and that it is a generic open-API compatibility adapter with **no proprietary Ecrio SDK binaries** executed.
2. Expand `GET /health` → **Try it out** → **Execute**. Highlight `HEALTHY`, `loaded_plugins_count: 8`, `sqlite_journal_mode: "wal"`, `compatibility_profile.proprietary_sdk_used: false`.
3. Expand `GET /api/v1/plugins` → **Execute**. Show each of the 8 registry entries has `checksum_verified: true`, `execution_providers: ["CPUExecutionProvider"]`, and SHA-256 prefixes:
   - `transformer_risk`: `62508bd889b8`
   - `transformer_fault_mode`: `aa68f68b7af0`
   - `fault_classifier`: `9d612bf9a0d4`
   - `microgrid_renewable_forecast`: `15fe9f4cf947`
   - `grid_anomaly_detector`: `b15167b04e0f`
   - `pv_load_forecast`: `bd140e9e5f30`
   - `ntl_ranker`: `5d95f242491d`
   - `ntl_root_cause_classifier`: `3e2434a60791`
4. Expand `POST /api/v1/infer/transformer_risk` → **Try it out**, paste this live inference payload, and **Execute**:

```json
{
  "inputs": {
    "features": [[1.0, 90.0, 100.0, 5.0, 3.0, 0.2, 1.0, 1.5]]
  }
}
```

   Feature order is `load_factor_k`, `top_oil_temp_c`, `hot_spot_temp_c`, `thermal_residual_c`, `oil_residual_c`, `rate_of_rise_c_per_min`, `phase_unbalance_pct`, `log1p_aging_faa` (float32 `[batch, 8]`).
5. Highlight the response: `checksum_verified: true`, `outputs.probabilities` is a 1×2 distribution summing to 1, and `latency_ms` is measured live per request. The committed model registry measures the ONNX core at p50 `0.0272 ms` / p95 `0.1145 ms`; the API `latency_ms` includes HTTP/serialization overhead. Reiterate the explicit `proprietary_sdk_used: false` attribution.

### Unified Operations Overview — Executive Command Center (60 seconds, Swagger + Streamlit)

- In Swagger, execute `GET /api/v1/unified/overview` → `platform_health_score` (`0–100`), `platform_status`, live `module_summaries` for `M1`–`M5`, `active_feedback_loops`, `total_cross_module_directives`, `registered_onnx_plugins: 8`, `offline_wal_pending`, `cloud_connected`, and enforced `safety_invariants` (`software_only: true`, `human_in_the_loop_flisr: true`, `audit_only_ntl: true`, `proprietary_sdk_used: false`).
- Execute `GET /api/v1/unified/decisions` → `total_count`, `loop_counts`, and typed `CrossModuleDirective` traces with `source_module`, `target_module`, `loop_code`, `trigger_signal`, `action_taken`, `quantified_impact`, `requires_human_approval`, `auto_disconnect: false`, and `ecrio_channel`; filter by `loop_code`, `source_module` (`ALL`/`M1`–`M5`), and `limit` (`1–200`; invalid values return HTTP 422).
- In Streamlit, open the first tab **Executive Overview — Unified Platform**: point to the **Platform Health Score**, `8/8` ONNX Plugins Verified badge, connectivity badge, safety guardrails banner (`Software-Only Digital Twin | Human-in-the-Loop FLISR | Audit-Only NTL | Generic Open-API Ecrio Emulation`), the 5-module status grid, the cross-module loop directive chart and the filterable decision trace table.
- Canonical benchmark scorecard: `453` cross-module directives fired across Scenarios A/B/C (`241/95/117`), composite platform health nominal `99.52` (`OPTIMAL`) vs. stressed minimum `70.76` (`DEGRADED`), Scenario A health min/mean `76.89/92.33`, Scenario B `70.76/91.25`, Scenario C `97.98/99.43/99.52`; safety invariants verified `True`.

### Module 4 Grid Monitoring Spotlight (Optional 60 seconds in Swagger)

- `GET /api/v1/grid/state` → three-phase WLS status, observability summary (`direct_sensor_buses` vs `pseudo_estimated_buses`, posterior sigma means), WLS/chi-square metrics, ANSI voltage violations (including blind-spot `unmetered_voltage_violations_caught`), phase unbalance hotspots, reverse power flow branches, emerging loading constraints, topology status and the 7th ONNX `grid_anomaly_detector` classification.
- `GET /api/v1/grid/observability` → per-bus `BusObservabilityEntry` with `DIRECT_SENSOR` / `PSEUDO_ESTIMATED` tier, sensor source, estimated per-phase voltages, posterior `sigma_pu`, ANSI status, NEMA VUF % and Fortescue `V2/V1` ratio; filter with `only_violations=true` or `tier=DIRECT_SENSOR`.
- `POST /api/v1/grid/topology/audit` → isolated read-only checks: `LIVE_CHECK` (clean `NORMAL_STATE`), `INJECT_SENSOR_BIAS` (LNR localizes biased bus, `topology_consistent: true`, `SENSOR_BAD_DATA_OR_BIAS`) and `INJECT_SWITCH_MISMATCH` (coherent switch-boundary/zone evidence, `topology_consistent: false`, `TOPOLOGY_MISMATCH`); out-of-range `bias_pu` returns HTTP 422.
- In the Streamlit console open **Grid Monitoring & State Estimation (M4)** to show the KPI strip, interactive three-phase voltage profile with `DIRECT_SENSOR` / `PSEUDO_ESTIMATED` markers and ANSI bands, hotspot/reverse-flow/constraint tables, bad-data flags and the read-only audit control panel. All responses keep `integration_mode: GENERIC_OPEN_API_EMULATION` and `proprietary_sdk_used: false`.

### 01:30–04:00 | Scenario A — Transformer Thermal Early Warning + M1→M3 Coupling + Live Cloud Outage

1. In the Streamlit console (`http://127.0.0.1:8501`), in the sidebar **Scenario Replay**:
   - Select **`scenario_a (IEEE 13 Thermal Overload)`**.
   - Check **Simulate Cloud WAN Outage During Scenario** and confirm `disconnect_step = 40`, `reconnect_step = 80`.
   - Click **Run Scenario**. The success banner confirms **96 steps** and **34 buffered offline**.
2. Point out the M1 early-warning result (benchmark scorecard): first GRIDMIND warning at step **52** versus the baseline static `120 °C` alarm at step **56** → **+4 steps / +60 minutes lead time**, peak hot-spot **158.34 °C**, **23 zero-headroom steps**, and `transformer_risk.onnx` p50/p95 `0.0272/0.1145 ms`.
3. Open **Transformer Health (M1)** and **Renewable EMS (M3)**:
   - Scrub the **sim_step** slider around steps 52–56 to show the thermal-risk curve and headroom before/at the static-alarm threshold.
   - Show the M1→M3 coupling in the benchmark: peak substation import **5,225.73 → 5,164.76 kW** (**1.17% reduction**), peak transformer loading **6,065.77 → 6,005.96 kVA**, flexible load shed **4,278.32 kWh**, BESS discharge **486.33 kWh**. The pipeline fires `49` `M1_TO_M3_THERMAL_RELIEF` directives plus `96` `M4_TO_M3_VOLTAGE_GUARD` and `96` `M3_TO_M5_DER_ACCOUNTING_SYNC` directives; the Executive Overview shows the updated composite health score and decision trace table.
4. Show the WAN outage recovery:
   - During steps `40..79`, alerts are persisted locally in SQLite WAL; at step `80` the FIFO outbox drains on reconnect.
   - Sidebar connectivity returns to `ONLINE` with `Pending Outbox: 0`; `GET http://127.0.0.1:8000/api/v1/connectivity` (or Swagger) shows `pending_outbox_count: 0`, `dead_letter_count: 0`, and all 43 scenario alerts (the 9 delivered online plus the 34 buffered offline) reflected in `synced_outbox_count: 43`.
   - Compare against the cloud-only baseline in `reports/figures/fig5_edge_latency_resilience.html`: baseline **34 dropped, 0 recovered**; GRIDMIND **34 buffered offline, 34 synced on reconnect, 0 drops, 0 duplicates**.
5. Open **Ecrio Field Console (iota-e/dm/dg)**:
   - Inspect the **iota-dm Mobile Alert Card** and **iota-dg Smart-Glass HUD Overlay** for a selected alert (both show `proprietary_sdk_used: False`; the glass overlay displays the safety lock notice).
   - Click **Acknowledge Alert**, then **Resolve Alert** (default operator `op-rajesh`); the alert sync status updates live and acknowledgment adds a Control Room → Field Crew transcript.
   - Point to **MCPTT Escalation Transcripts**: GRIDMIND edge escalations route CRITICAL alerts to `tg-control-room-primary` on `MCPTT_PTT`, HIGH alerts to `tg-field-ops-dispatch` on `IMS_SIP`, with simulated delivery latency `18.5 ms`; the transcript table shows the Control Room → Field Crew acknowledgment flow. No real MCPTT network or proprietary SDK is used.

### 04:00–06:30 | Scenario B — Self-Healing FLISR on IEEE 123-Node

1. In the sidebar, select **`scenario_b (IEEE 123 Short-Circuit & FLISR)`**, leave the outage checkbox unchecked, and click **Run Scenario**. The banner confirms **24 steps** and **8 alerts**.
2. Open **Fault & FLISR (M2)** and scrub the **sim_step** slider:
   - **Step 8** — SLG fault on bus 60 (`zone-02`): `Active fault detected: SLG`, unserved `1975.0 kW`, restored `1425.0 kW`, radiality verified `YES`, OpenDSS power-flow verified `YES`, switching table: `OPEN Sw2`, `OPEN Sw4`, `OPEN Sw6`, `CLOSE gridmind_tie_135_160`.
   - **Step 16** — 3-phase fault on bus 67 (`zone-04`): `Active fault detected: THREE_PHASE`, unserved `1425.0 kW`, restored `320.0 kW`, switching table: `OPEN Sw4`, `OPEN Sw5`, `CLOSE gridmind_tie_151_300`.
   - Both windows always display `OPERATOR APPROVAL REQUIRED — DO NOT AUTO-EXECUTE`; no switching is autonomously executed. On fault steps 8–11 and 16–19, open the Executive Overview decision trace: `M2_TO_M3_FAULT_HOLD` (8) and `M2_TO_M1_BACKUP_HEADROOM_CHECK` (8) fire with `requires_human_approval: true`, step-0 BESS is held at 0 kW, and healthy steps fire zero M2 fault directives.
3. Deliver the real power-systems proof point:
   - OpenDSS rejected the radial-yet-voltage-infeasible tie `97↔151`: backfeeding regulator `reg4` collapsed bus 160 to `0.856–0.872 p.u.`. GRIDMIND selected the forward-feeding `gridmind_tie_135_160`.
   - Zone-02 restored **1,425 / 1,975 kW (72.15%)**; zone-04 restored **320 / 1,425 kW (22.46%)**; total **1,745 / 3,400 kW (51.32%)** versus baseline `0 kW` manual restoration.
   - Verification scorecard: radiality `100%`, OpenDSS 3-phase power-flow `100%`, false positives `0` on healthy steps and `0` on Scenarios A+C, all plans `requires_operator_approval: True`, median planning latency `20.78 ms`.
   - Optional visual: open `reports/figures/fig3_scenario_b_flisr_restoration.html`.

### 06:30–08:30 | Scenario C — Midday PV Surge + HiGHS MILP EMS + Physics-Informed NTL

1. In the sidebar, select **`scenario_c (IEEE 123 Midday PV + BESS EMS + NTL)`**, leave the outage checkbox unchecked, and click **Run Scenario**. The banner confirms **96 steps**.
2. Open **Renewable EMS (M3)**:
   - Point out the 4-hour forecast preview and BESS dispatch chart, plus live KPIs: BESS Net kW, Mean SoC, Flex Load Shed, Curtailment (kWh), and `EMS Permitted: YES`.
   - Benchmark results: peak substation import **2,357.01 → 2,243.82 kW** (**4.80% reduction**), peak transformer loading **2,397.55 → 2,292.49 kVA** (**4.38% reduction**), midday maximum voltage `1.0445 → 1.0435 p.u.`, PV curtailment **0.000 kWh**, SoC/inverter violations **0 / 0**, HiGHS MILP median solve **2.97 ms**, forecaster ONNX p50/p95 **0.1535/0.4473 ms** (`microgrid_renewable_forecast` p50/p95 `0.0242/0.0797 ms`). The pipeline fires `21` `M4_TO_M3_VOLTAGE_GUARD` directives and `96` `M3_TO_M5_DER_ACCOUNTING_SYNC` directives; the Executive Overview shows `M3_TO_M5_DER_ACCOUNTING_SYNC`, `M4_TO_M3_VOLTAGE_GUARD` active with caught midday over-voltage absorption.
3. Open **Energy Loss & NTL (M5)**:
   - Read the persistent warning **`AUTO-DISCONNECT DISABLED (AUDIT ONLY)`**.
   - Show the RDSS energy-accounting waterfall and DT-zone residual chart. Live benchmark values: supplied **53,485.48 kWh**, metered **49,928.77 kWh**, OpenDSS technical loss **723.98 kWh**, residual **2,832.73 kWh (5.296%)**; billing efficiency **93.35%**, collection efficiency **96.50%**, T&D loss **6.65%**, **AT&C loss 9.92%** vs **suspected NTL 4.51%** (attributed **2,410.26 kWh**), meter drift **11.32 kWh**, estimated revenue-at-risk **$337.44**.
   - Show the prioritized investigation queue: **3/3** bypass accounts **`s48`, `s49b`, `s47`** classified `SUSPECTED_NTL_THEFT` and routed to `REVENUE_PROTECTION`, while **`s50c`** (2% calibration drift) is separated as **`METER_DRIFT`** and routed to `METERING_LAB`; stale/unbilled synthetic reads route to `BILLING_AUDIT` as `COMMERCIAL_BILLING_DISCREPANCY`. Dispatch a case from the M5 panel to show the MCPTT_PTT field-crew transcript with **AUDIT ONLY — NO REMOTE DISCONNECTION**; the clean 96-step negative control produced **0** false theft flags; all records/cases/SQLite rows keep `auto_disconnect: false`.
   - Show that the M5 RDSS waterfall records `der_accounting_sync_applied: true`, `der_pv_generation_kwh: 8,000.00`, and `flexible_load_shifted_kwh: 363.75` in the live pipeline, so legitimate PV/BESS DER flows are excluded from NTL theft attribution.
   - Note honestly if asked: the live console replay attaches FLISR tie switches to the full pipeline engine, so its displayed energy-balance kWh figures can differ slightly (roughly a few tenths of a percent on the residual) from the isolated benchmark harness; the committed `reports/benchmark_results.json` values above are the canonical scorecard, and account classifications are identical.

### 08:30–10:00 | Empirical Summary & Technical Q&A Defense Sheet

1. Open `reports/benchmark_summary.md` and the five figures in `reports/figures/` for a 30-second recap of Modules 4 → 1 → 2 → 3 → 5 → Edge Resilience → Unified Pillar (453 directives, nominal health 99.52 vs. stressed min 70.76). Every figure and number was generated live by `.venv/bin/python -m gridmind.benchmarks.evaluate --output-dir reports`.
2. Close with the defensive Q&A below; keep each answer to 2–3 sentences.

#### Q1. Why OpenDSS instead of a balanced single-phase solver?

OpenDSS solves the three-phase unbalanced IEEE 13-Node and IEEE 123-Node feeders with finite Thevenin source impedance and phase-specific loads, capacitors, regulators and transformer connections. That matches GRIDMIND's three-phase WLS estimator and FLISR voltage checks; a positive-sequence balanced solver would miss the unbalanced physics. OpenDSS is the sole authoritative power-flow engine.

#### Q2. How would Ecrio's real `iota-e` / `iota-dm` / `iota-dg` SDKs plug in?

The gateway is isolated behind `EcrioAdapterService`, the `OnnxPluginHost` plug-in registry/inference contract, and the `CloudSyncSink` protocol for outbound cloud delivery. `iota-e` maps to manifest-driven ONNX plugin load/infer, `iota-dm` to mobile card payloads, `iota-dg` to glass HUD overlay payloads, and MCPTT/IMS/RCS escalation records already carry structured talkgroup/role metadata. Swapping in real SDK transports or a production cloud sink does not change the five-module edge algorithms; the shipped adapter is explicitly `GENERIC_OPEN_API_EMULATION` with `proprietary_sdk_used: false`.

#### Q3. Why scope Module 1 to thermal risk instead of multi-year RUL?

There is no audited multi-year run-to-failure transformer dataset here, so a multi-year RUL number would be fabricated. IEEE Std C57.91-2011 Clause 7 thermal ODEs (top-oil, hot-spot, cooling state) plus Arrhenius `F_AA` aging are physically exact, auditable, and produce an operational early warning. In Scenario A the model warns 4 steps (60 minutes) before the static `120 °C` alarm, with peak hot-spot `158.34 °C` and sub-millisecond `transformer_risk.onnx` inference (`0.0272 ms` p50).

#### Q4. What happens if the WAN link drops mid-outage or the gateway restarts?

Alerts and fusion state are written transactionally to SQLite in WAL mode using explicit `BEGIN IMMEDIATE` transactions and a FIFO outbox keyed by deterministic UUIDv5 alert IDs. On reconnect (or restart), pending rows are replayed in order and idempotently acknowledged by the cloud sink, eliminating duplicates. Scenario A demonstrates this live: 34 alerts buffered offline over steps 40–79, 34 synced on reconnect, 0 dropped and 0 duplicates, versus 34 dropped for a cloud-only baseline.

#### Q5. How fast is edge inference and optimization on CPU-only hardware?

Everything runs on `CPUExecutionProvider` with no GPU. Measured medians from the committed report/registry: eight ONNX plug-ins `0.0121–0.1954 ms` p50 (`transformer_risk` 0.0272, `pv_load_forecast` 0.1535, `ntl_root_cause_classifier` 0.0121, `ntl_ranker` 0.1954), three-phase WLS state estimation `1.02–3.35 ms`, FLISR planning `20.78 ms`, HiGHS MILP EMS `2.97 ms`, and the unified five-module pipeline `12.12–28.00 ms` per frame. The MILP latency is measured with a single-threaded CPU pool profile to match typical edge-gateway execution.

#### Q6. How do you guarantee no regressions or fabricated numbers?

Every benchmark number is produced live by `gridmind.benchmarks.evaluate` from real OpenDSS, ONNX Runtime and HiGHS executions, then committed as JSON alongside the summary and Plotly figures. The release pytest suite runs `496` collected tests (`495 passed, 1 skipped` when no live MQTT broker is listening on `127.0.0.1:1883`), including the 20-test `tests/integration/test_level3_product_experience.py` product suite, the 14-test `tests/integration/test_unified_pillar_cross_module.py` suite, `tests/benchmarks/test_benchmark_invariants.py` beats-baseline gates and `tests/unit/test_handoff_package.py` contract checks, verifying safety locks, exported 38-path OpenAPI/13 JSON Schemas, SHA-256 model checksums and offline invariants. Strict `mypy` passes on all 74 source files with zero `# type: ignore`, and the official IEEE `.dss` feeders have a verified `0`-line diff.

---

## Backup Commands

If a browser tab needs recovery during the meeting:

```bash
# Confirm gateway is alive
curl -s http://127.0.0.1:8000/health

# Inspect offline sync counters after Scenario A
curl -s http://127.0.0.1:8000/api/v1/connectivity

# Regenerate the handoff contract bundle (38-path OpenAPI, 13 JSON Schemas, 8-plugin ONNX registry)
.venv/bin/python scripts/export_handoff_assets.py --output-dir docs/handoff

# Regenerate every benchmark report and figure live
.venv/bin/python -m gridmind.benchmarks.evaluate --output-dir reports
```

Exported contracts for offline review: `docs/handoff/openapi_ecrio_compatible.json`, `docs/handoff/schemas/`, and `docs/handoff/model_registry.json`.
