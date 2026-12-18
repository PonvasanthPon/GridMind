# GRIDMIND Master Feature Specification (MFS)

**Document ID:** GRIDMIND-MFS-001  
**Baseline:** GRIDMIND Desktop `v6.0.0-engineering-suite`  
**Product category:** Software-only distribution-grid digital twin, simulation, monitoring and decision-support workstation  
**Primary interface:** Native Qt 6 desktop application (`PySide6` + `PyQtGraph`)  
**Authoritative physics:** OpenDSS three-phase unbalanced power flow  
**Traceability rule:** Every feature below is classified `CORE`, `ADVANCED` or `FUTURE`, and every traceability status is strictly one of `IMPLEMENTED`, `PARTIAL` or `ROADMAP`. Unbuilt capabilities are never marked `IMPLEMENTED`.

## Honest Engineering Boundaries

| Boundary | Baseline behaviour |
|---|---|
| Telemetry | `REAL-TIME SIMULATED TELEMETRY` — synthetic measurements from software simulation; no physical hardware |
| FLISR | `requires_operator_approval=True` — `OPERATOR APPROVAL REQUIRED — DO NOT AUTO-EXECUTE` |
| Non-technical loss (NTL) | `auto_disconnect=False` — `Audit-Only: Auto-Disconnect Disabled`; referrals are never remote disconnection |
| Integration | `integration_mode: GENERIC_OPEN_API_EMULATION`; `proprietary_sdk_used: False`; no proprietary Ecrio SDK binary |
| Module 1 scope | IEEE Std C57.91-2011 thermal ODE monitoring; no multi-year RUL claims |
| DGA / theft language | DGA is dataset-dependent and unbuilt; energy discrepancies are not automatically labelled as theft |
| Hardware control | Zero physical breaker, relay or meter actuation; all switching/optimization exists only in simulation |

## Status Legend

- **IMPLEMENTED** — delivered, exercised by automated tests and reachable from the native desktop shell or documented API.
- **PARTIAL** — a useful subset exists and is tested, but part of the inventory or full UI workflow remains unfinished.
- **ROADMAP** — not built in the current baseline; retained as a future requirement.

## Status Mix Summary

Statuses are recorded row-by-row in the traceability matrices below; `IMPLEMENTED`, `PARTIAL` and `ROADMAP` are the only permitted values. Unbuilt capabilities are explicitly `ROADMAP`, and partially delivered workflows are explicitly `PARTIAL`.

---

## MFS-01 — Main Application and User Interface

**Priority inventory:** CORE — title bar, version, project name, simulation status/time, menu bar (`File`, `Edit`, `View`, `Simulation`, `Tools`, `Help`), ribbon, left Symbol Palette/Project Explorer, white CAD One-Line Diagram, right analysis pane, bottom Study Results, status bar, resizable panels, splash/unsaved guard. ADVANCED — multiple custom workspace layouts, full-screen mode, richer notifications. FUTURE — multi-window detached layouts and user profiles.

| Item | Priority | Status | Implementation (`src/gridmind/...`) | Desktop widget / dialog | REST endpoint | Automated tests |
|---|---|---|---|---|---|---|
| Native Qt 6 shell, brand logo/window icon, title/version/project/star-dirty state, system clock, internal-service connection & notification indicators, 15-item Workspace Navigator sidebar, full-screen/new-window support | CORE | IMPLEMENTED | `desktop/main_window.py`, `desktop/app.py`, `desktop/theme.py`, `desktop/icons.py`, `desktop/navigation.py` | `GridMindMainWindow`, ribbon, 3-tab Workspace Sidebar (`NavigationSidebar`), status bar | — | `tests/desktop/test_qt_desktop_workstation.py`, `tests/desktop/test_v6_engineering_suite.py` |
| Complete menu bar (File/Edit/View/Simulation/Tools/Reports/Help) with full action inventory | CORE | IMPLEMENTED | `desktop/main_window.py` | `_build_menus`, `QAction` shortcuts | — | both desktop test files |
| Four-zone CAD workspace + resizable splitters/docks | CORE | IMPLEMENTED | `desktop/main_window.py`, `desktop/theme.py`, `desktop/symbol_palette.py` | splitters, `left_dock`, `StudyResultsPanel` | — | both desktop test files |
| Saved workspace layouts, extra designer workspaces | ADVANCED | ROADMAP | — | — | — | — |
| Splash screen, loading indicator, user profile/session | FUTURE | ROADMAP | — | — | — | — |

## MFS-02 — Overall Operations Dashboard

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| 16 network KPI cards, 5-module status, loops, generation/consumption trend, severity distribution, top critical assets, events, safety strip | CORE | IMPLEMENTED | `desktop/screens/overview_screen.py`, `edge_runtime/pipeline.py`, `desktop/navigation.py` | `OverviewScreen` wired via Workspace Navigator View > Dashboard; full-width overview layout | `GET /api/v1/unified/overview` | `tests/desktop/test_v6_engineering_suite.py`, `tests/desktop/test_qt_desktop_workstation.py` |
| Alert/event tables and trends | CORE | PARTIAL | `desktop/study_results.py`, `desktop/screens/overview_screen.py` | `StudyResultsPanel` Alarm tab, `OverviewScreen.events_table` | `GET /api/v1/alerts` | `tests/desktop/test_v6_engineering_suite.py` |
| Geographic network map, rich health heatmaps, 15 dashboard trend charts | CORE | PARTIAL | `desktop/plotting.py`, `simulation/topology_view.py` | Load Flow/Thermal plots, SLD voltage contour | — | desktop tests |
| Custom KPI layout/comparison with previous interval | ADVANCED | ROADMAP | — | — | — | — |

## MFS-03 — Grid Digital Twin

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| IEEE 13/123 electrical assets: substations, transformers, buses, lines, switches, PV, wind, BESS, loads | CORE | IMPLEMENTED | `simulation/opendss_engine.py`, `simulation/topology_view.py`, `schemas/product.py` | `sld_view.py` (`BusNodeItem`, `TransformerItem`, `BreakerSwitchItem`, `DerUnitItem`, `LoadNodeItem`, `SubstationItem`), Project Explorer | `GET /api/v1/twin/topology` | `tests/desktop/test_qt_desktop_workstation.py`, `tests/unit/test_opendss_engine.py` |
| Interactive SLD selection, double-click inspector, status-filtered search, zoom/pan, highlight, isolation/layer toggles, context injectors, caution callouts, zero-overlap labels | CORE | IMPLEMENTED | `desktop/sld_view.py`, `desktop/search_dialog.py`, `desktop/main_window.py` | `SingleLineDiagramView`, `AssetSearchDialog` condition filter, context menus | `POST /api/v1/simulation/inject` | `tests/desktop/test_v6_engineering_suite.py`, `tests/desktop/test_qt_desktop_workstation.py` |
| Virtual current/voltage/temperature/meter sensors and quality flags | CORE | IMPLEMENTED | `simulation/virtual_sensors.py`, `schemas/telemetry.py`, `telemetry/mqtt_publisher.py` | Asset Inspector observability fields, State Est observability table | `GET /api/v1/grid/observability` | `tests/unit/test_virtual_sensors.py` |
| Advanced visualization modes (current/loading/health heatmaps, NTL zones, phase imbalance overlays) | ADVANCED | PARTIAL | `desktop/sld_view.py` (voltage contour, fault overlays, tie highlighting) | contour/labels/fault overlays; other heatmaps not built | — | `tests/desktop/test_qt_desktop_workstation.py` |
| Dedicated multi-window topology editor | FUTURE | ROADMAP | — | — | — | — |

## MFS-04 — Transformer Intelligence (M1)

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| C57.91 thermal monitoring, loading/temperature/health/fleet risk | CORE | IMPLEMENTED | `simulation/thermal_model.py`, `modules/transformer_intel/monitor.py`, `modules/transformer_intel/features.py` | `TransformerScreen`, Load Flow hotspot plot, `TransformerItem` | `GET /api/v1/transformers/fleet` | `tests/unit/test_thermal_model.py`, `tests/unit/test_transformer_intel.py`, `tests/unit/test_pillar1_transformer_diagnostics.py` |
| ONNX transformer risk + fault-mode models, anomaly/confidence | CORE | IMPLEMENTED | `modules/transformer_intel/monitor.py`, `edge_runtime/onnx_plugin_host.py`, `data/models/*` (untouched) | `AIModelManagerDialog`, Thermal fleet table | `POST /api/v1/infer/{plugin_name}`, `GET /api/v1/plugins` | `tests/unit/test_onnx_plugin_host.py`, `tests/desktop/test_v6_engineering_suite.py` |
| Health/thermal/anomaly/maintenance reports and trends | CORE | IMPLEMENTED | `reporting/exporter.py`, `desktop/plotting.py`, `desktop/screens/transformer_screen.py` | Reports pane, Thermal plot, Asset Inspector | `GET /api/v1/reports/export/{scope}/{fmt}` | `tests/desktop/test_qt_desktop_workstation.py` |
| DGA, moisture, oil-quality, cooling diagnostics | ADVANCED | ROADMAP | — | — | — | — |
| Remaining Useful Life research model | FUTURE | ROADMAP | — | — | — | — |

## MFS-05 — Distribution Fault Intelligence and FLISR (M2)

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| SLG/LL/3PH detection/classification and confidence | CORE | IMPLEMENTED | `modules/fault_flisr/detector.py`, `modules/fault_flisr/fault_classifier.py`, `simulation/opendss_engine.py` | `FaultScreen`, fault overlays, context Inject Fault at Bus | `GET /api/v1/flisr/incidents` | `tests/unit/test_fault_flisr.py`, `tests/unit/test_pillar2_fault_flisr.py` |
| Fault localization/isolation/restoration planning with radiality + OpenDSS verification | CORE | IMPLEMENTED | `modules/fault_flisr/locator.py`, `modules/fault_flisr/restorer.py` | `FaultScreen` segment/tie tables, switching transcript | `POST /api/v1/flisr/incidents/{id}/approve, /reject, /resolve` | `tests/integration/test_pillar2_flisr_lifecycle.py`, desktop tests |
| Human approval safety lock | CORE | IMPLEMENTED | `schemas/events.py` (`requires_operator_approval: Literal[True]`) | Safety banner, About, status bar | same FLISR endpoints | desktop tests, `tests/unit/test_schemas.py` |
| Double-line-to-ground/high-impedance/intermittent fault models | ADVANCED | ROADMAP | — | — | — | — |
| Automated multi-feeder switching optimization, restoration under comm loss | ADVANCED | ROADMAP | — | — | — | — |
| Fault waveform plots and multi-scenario comparison charts | CORE | PARTIAL | `desktop/screens/fault_screen.py` (tables/transcript), `desktop/plotting.py` | Fault workbench; no full waveform oscillography chart | — | desktop tests |

## MFS-06 — Renewable Energy and Microgrid Management (M3)

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| PV/BESS monitoring, SoC, capacity, curtailment and wind forecast helpers | CORE | PARTIAL | `modules/renewable_ems/coordinator.py`, `modules/renewable_ems/microgrid_physics.py`, `simulation/opendss_engine.py` | `RenewableScreen`, Generation & Storage table, DER symbols (wind symbol supported; default feeders configure PV/BESS) | `GET /api/v1/microgrid/status`, `/schedule` | `tests/unit/test_pillar3_microgrid_ems.py`, `tests/integration/test_pillar3_microgrid_api_and_dashboard.py` |
| PV/load forecast ONNX models | CORE | IMPLEMENTED | `modules/renewable_ems/forecaster.py`, `modules/renewable_ems/microgrid_forecaster.py` | `RenewableScreen` dispatch/SoC plots, AI Model Manager | `POST /api/v1/infer/pv_load_forecast`, `/microgrid_renewable_forecast` | `tests/unit/test_ems_forecaster.py`, `tests/unit/test_onnx_plugin_host.py` |
| HiGHS MILP BESS/flexible-load/peak-shaving dispatch with constraints | CORE | IMPLEMENTED | `modules/renewable_ems/optimizer.py`, `modules/renewable_ems/coordinator.py` | `RenewableScreen` comparison table, cost/peak metrics | `GET /api/v1/microgrid/schedule` | `tests/unit/test_ems_optimizer.py`, `tests/integration/test_pillar3_microgrid_api_and_dashboard.py` |
| Grid-connected/offline-autonomy mode and reserve SoC control | CORE | IMPLEMENTED | `modules/renewable_ems/coordinator.py`, `edge_runtime/ecrio_adapter.py` | `RenewableScreen` offline autonomy controls | `POST /api/v1/microgrid/mode` | `tests/desktop/test_qt_desktop_workstation.py` |
| Stochastic/weather-driven probabilistic forecasting and MPC | ADVANCED | ROADMAP | — | — | — | — |
| Islanded black-start simulation, multi-microgrid coordination | ADVANCED | ROADMAP | — | — | — | — |

## MFS-07 — Grid Visibility and State Estimation (M4)

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| Multi-source measurement ingestion, missing/delayed/noisy quality flags | CORE | IMPLEMENTED | `simulation/virtual_sensors.py`, `modules/state_estimation/grid_monitor.py`, `schemas/telemetry.py` | State Est observability table, Asset Inspector | `GET /api/v1/grid/state`, `/observability` | `tests/unit/test_pillar4_state_estimation.py`, `tests/unit/test_virtual_sensors.py` |
| Three-phase weighted least-squares voltage/P/Q estimation with covariance, chi-square, LNR | CORE | IMPLEMENTED | `modules/state_estimation/estimator.py`, `network_model.py`, `metrics.py`, `grid_audit.py` | `StateEstimationScreen` 3-phase voltage plot, observability table | `GET /api/v1/grid/state` | `tests/unit/test_state_estimation.py`, `tests/unit/test_pillar4_state_estimation.py` |
| Bad-data/topology-mismatch/sensor-bias read-only audits + ONNX anomaly detector | CORE | IMPLEMENTED | `modules/state_estimation/bad_data.py`, `grid_anomaly_detector.py`, `grid_audit.py` | State Est Live/Sensor Bias/Switch Mismatch audit buttons | `POST /api/v1/grid/topology/audit` | `tests/desktop/test_qt_desktop_workstation.py`, `tests/unit/test_pillar4_state_estimation.py` |
| Unknown-topology reconstruction and advanced phase identification | ADVANCED | ROADMAP | — | — | — | — |
| Full PMU/DER measurement integration beyond simulation | FUTURE | ROADMAP | — | — | — | — |

## MFS-08 — Energy Loss and Non-Technical Loss Intelligence (M5)

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| Hierarchical energy accounting, technical vs non-technical loss decomposition | CORE | IMPLEMENTED | `modules/energy_loss/accounting.py`, `energy_balance.py`, `feature_extractor.py` | `EnergyLossScreen` waterfall, Accounting fields in reports | `GET /api/v1/ntl/accounting` | `tests/unit/test_energy_balance.py`, `tests/unit/test_pillar5_ntl_accounting.py` |
| Suspicious consumption ranking + root-cause ONNX classifier (not automatic theft label) | CORE | IMPLEMENTED | `modules/energy_loss/ntl_ranker.py`, `root_cause_classifier.py`, `root_cause.py` | `EnergyLossScreen` priority case table | `POST /api/v1/infer/ntl_ranker`, `/ntl_root_cause_classifier` | `tests/unit/test_ntl_ranker.py`, `tests/unit/test_pillar5_ntl_accounting.py` |
| Field-inspection case dispatch/closure and audit-only lock | CORE | IMPLEMENTED | `modules/energy_loss/coordinator.py`, `schemas/energy_accounting.py` | `EnergyLossScreen` Dispatch/Close controls | `GET /api/v1/ntl/cases`, `POST /api/v1/ntl/cases/{id}/dispatch, /close` | `tests/integration/test_pillar5_ntl_api_and_dashboard.py`, desktop tests |
| Meter-event forensics, GIS loss mapping, automated report scheduling | ADVANCED | ROADMAP | — | — | — | — |
| Consumer smart-meter head-end integration | FUTURE | ROADMAP | — | — | — | — |

## MFS-09 — Scenario Laboratory

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| 8 bounded reversible disturbance injectors | CORE | IMPLEMENTED | `simulation/interactive_controller.py`, `schemas/product.py` | `ScenarioLabScreen`, SLD context Inject Overload/Fault | `POST /api/v1/simulation/inject` | `tests/desktop/test_qt_desktop_workstation.py`, `tests/desktop/test_v6_engineering_suite.py` |
| Predefined Scenario A/B/C runs and deterministic 96-step replay | CORE | IMPLEMENTED | `simulation/scenario_runner.py`, `configs/scenarios/*`, `simulation/interactive_controller.py` | Ribbon scenario combo, replay slider, status bar | `POST /api/v1/scenarios/run`, `GET /api/v1/scenarios/latest-trace` | `tests/integration/test_part_a_end_to_end.py`, desktop tests |
| Scenario CRUD/import/export/rename/tags UI and side-by-side comparison matrix | CORE | PARTIAL | `simulation/interactive_controller.py` (reset/step/inject); no scenario file browser UI | Scenario Lab cards + before/after summary | `GET /api/v1/scenarios/latest-trace` | desktop tests; missing scenario CRUD UI tests |
| Communication delay/loss/duplicate/out-of-order scenario injectors | ADVANCED | PARTIAL | `telemetry/transport.py`, `edge_runtime/offline_store.py`, `COMMUNICATION_INTERRUPTION` injector | Scenario Lab communication injector | `POST /api/v1/connectivity`, `/api/v1/simulation/inject` | `tests/integration/test_stage1_fusion_offline.py` |
| Probabilistic scenario generation and stress-test batches | FUTURE | ROADMAP | — | — | — | — |

## MFS-10 — AI and Machine Learning Management

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| 8-model ONNX inventory, SHA-256 registry, live host state | CORE | IMPLEMENTED | `edge_runtime/onnx_plugin_host.py`, `docs/handoff/model_registry.json` | `AIModelManagerDialog` model table | `GET /api/v1/plugins`, `/api/v1/plugins/{name}` | `tests/unit/test_onnx_plugin_host.py`, `tests/desktop/test_v6_engineering_suite.py` |
| Real ONNX smoke inference, latency, output shape/top value | CORE | IMPLEMENTED | `desktop/tools_dialogs.py` (`AIModelManagerDialog.run_all_smoke_tests`) | AI Model Manager results table | `POST /api/v1/infer/{plugin_name}` | `tests/desktop/test_v6_engineering_suite.py` |
| Inference metrics p50/p95, errors, latency windows | CORE | IMPLEMENTED | `edge_runtime/onnx_plugin_host.py`, `edge_runtime/pipeline.py` | AI Model Manager summary; metrics via REST | `GET /api/v1/plugins/{name}` | `tests/unit/test_onnx_plugin_host.py` |
| Training/retraining UI, dataset split, hyperparameter search, model export | ADVANCED | ROADMAP | `modules/*/trainer.py` offline training scripts exist; no desktop training UI | — | — | training utility tests only |
| SHAP/feature-attribution explainability UI and automated model comparison | ADVANCED | ROADMAP | — | — | — | — |

## MFS-11 — Visualization Library

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| Engineering time-series plots: C57.91 hot-spot forecast, 3-phase bus voltage/profile, M3 dispatch/SoC, M4 voltage, M5 waterfall | CORE | IMPLEMENTED | `desktop/plotting.py`, `desktop/screens/{load_flow,transformer,renewable,state_estimation,energy_loss}_screen.py` | `AIModelManagerDialog`, plot widgets in analysis pane | report PNG/JSON exports | `tests/desktop/test_qt_desktop_workstation.py` |
| Network diagrams: SLD with symbols, flow arrows, fault overlays, tie highlighting, contour | CORE | IMPLEMENTED | `desktop/sld_view.py`, `desktop/icons.py`, `simulation/topology_view.py` | White CAD SLD, Symbol Palette | `GET /api/v1/twin/topology` | desktop tests |
| KPI cards, status indicators, badges, caution/critical callouts | CORE | IMPLEMENTED | `desktop/widgets.py`, `desktop/sld_view.py`, `desktop/theme.py` | KPI-card component, ETAP overloading/caution labels | — | desktop tests |
| Remaining statistical/distribution charts (histograms, box plots, confusion matrices, Sankey, heatmaps) | CORE | PARTIAL | `dashboard/charts.py` (optional Streamlit charts), `desktop/plotting.py` subset | only engineering subset in desktop | report exports | `tests/unit/test_dashboard_charts.py` |
| Architecture/process diagrams embedded in desktop | FUTURE | ROADMAP | Markdown/Mermaid docs only | — | — | — |

## MFS-12 — Table and Data Grid Inventory

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| Bus Results, Branch/Transformer, Generation & Storage, Cross-Module Decisions, Alarms, Asset Inspector | CORE | IMPLEMENTED | `desktop/study_results.py`, `desktop/widgets.py` | `StudyResultsPanel` 6 tabs | — | desktop tests |
| Sorting, selection, copy cell/row TSV, CSV export, locate asset context menus | CORE | IMPLEMENTED | `desktop/study_results.py` | table context menus + alarms CSV | — | `tests/desktop/test_v6_engineering_suite.py` |
| Live table inventory: 30 asset/measurement/AI/event tables in Data Inspector plus 6 bottom study grids | CORE | PARTIAL | `desktop/workspace_dialogs.py` (`DATA_TABLES`, `build_data_table`), `desktop/study_results.py` | Tools > Data Inspector / Model Explorer, bottom Study Results | REST list endpoints | `tests/desktop/test_v6_engineering_suite.py`, desktop tests |
| Excel/JSON per-grid export, column reorder/visibility, multi-column filter | CORE | PARTIAL | CSV/TSV + JSON report export; grid column chooser not built | CSV export implemented | report JSON endpoint | v6 tests; Excel/column chooser absent |

## MFS-13 — Data Management and Virtual Telemetry

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| Deterministic virtual sensor engine (noise, missing, delay, bias, quality) | CORE | IMPLEMENTED | `simulation/virtual_sensors.py`, `configs/sensors.yaml`, `schemas/telemetry.py` | Asset Inspector quality fields | `GET /api/v1/grid/observability` | `tests/unit/test_virtual_sensors.py` |
| Data ingestion, validation, normalization, aggregation and feature generation | CORE | IMPLEMENTED | `modules/*/feature_extractor.py`, `simulation/virtual_sensors.py`, `modules/state_estimation/grid_monitor.py` | live pipeline updates | pipeline / grid endpoints | unit and integration tests |
| Dataset browser/import/export manager and preview UI (CSV/JSON/TXT/XLSX/SQLite/OpenDSS preview) | CORE | IMPLEMENTED | `desktop/workspace_dialogs.py` (`DatasetManagerDialog`, `read_dataset_file`) | Tools/File > Dataset Manager, import preview, topology/telemetry/dataset export | — | `tests/desktop/test_v6_engineering_suite.py` |
| MQTT transport (broker or in-memory fallback) | CORE | IMPLEMENTED | `telemetry/mqtt_publisher.py`, `telemetry/mqtt_subscriber.py`, `telemetry/transport.py` | background telemetry bus | — | `tests/unit/test_telemetry_bus.py` (skips without live broker) |
| Parquet/HDF5 import and external smart-meter dataset adapters | ADVANCED | ROADMAP | — | — | — | — |

## MFS-14 — Alert, Event and Notification Centre

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| Alert generation for M1–M5, safety flags, simulated MCPTT escalation | CORE | IMPLEMENTED | `edge_runtime/decision_engine.py`, `edge_runtime/ecrio_adapter.py`, `schemas/alerts.py` | alarm tab, `AlarmTickerBar` component, SLD callouts | `GET /api/v1/alerts`, `/api/v1/alerts/{id}` | unit/integration tests, `tests/integration/test_stage1_fusion_offline.py` |
| Alert list filters (severity/state/search), acknowledge/resolve/ack-all, locate on SLD, CSV export | CORE | IMPLEMENTED | `desktop/study_results.py`, `desktop/search_dialog.py` | `StudyResultsPanel` Alarms & Warnings tab | `POST /api/v1/alerts/{id}/acknowledge, /resolve` | `tests/desktop/test_v6_engineering_suite.py` |
| Alert comments/assignment/reopen and full mobile/HUD preview dialogs | CORE | PARTIAL | backend mobile-card/glass-overlay endpoints exist; Event Log history viewer added; desktop editing limited to ack/resolve | Alarms tab + Event Log dialog | `GET /api/v1/alerts/{id}/mobile-card`, `/glass-overlay` | `tests/desktop/test_v6_engineering_suite.py`, backend tests |
| Escalation policy editor and notification preferences UI | ADVANCED | ROADMAP | — | — | — | — |

## MFS-15 — Simulation Engine and Power-System Analysis

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| Three-phase unbalanced OpenDSS power flow, network loading/configuration, losses, voltage/current/P/Q/PF | CORE | IMPLEMENTED | `simulation/opendss_engine.py`, `simulation/topology_view.py`, `simulation/scenario_runner.py` | Load Flow/Thermal panes, SLD, status bar | `POST /api/v1/scenarios/run`, `GET /api/v1/scenarios/latest-trace` | `tests/unit/test_opendss_engine.py`, `tests/integration/test_part_a_end_to_end.py` |
| Playback controls, step/reset/speed, history replay slider, background `QThread` bridge | CORE | IMPLEMENTED | `simulation/interactive_controller.py`, `desktop/worker.py`, `desktop/main_window.py` | ribbon Run/Pause/Step/Reset/Speed, replay slider | `GET/POST /api/v1/simulation/*` | desktop tests, `tests/unit/test_pillar*` |
| Fault analysis / FLISR OpenDSS verification | CORE | IMPLEMENTED | `simulation/opendss_engine.py`, `modules/fault_flisr/restorer.py` | FaultScreen | FLISR endpoints | FLISR tests |
| Solver convergence, power/energy balance and reproducibility validation | CORE | IMPLEMENTED | `simulation/opendss_engine.py`, `reporting/exporter.py`, `desktop/tools_dialogs.py` | Diagnostics dialog solver check | report exports | unit/integration tests, v6 diagnostics test |
| Voltage stability, harmonic/transient EMT and quasi-static long-horizon studies | ADVANCED | ROADMAP | — | — | — | — |

## MFS-16 — Decision Support and Recommendation Engine

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| Unified cross-module fusion, 7 directive loops, platform health score, UUIDv5 trace persistence | CORE | IMPLEMENTED | `edge_runtime/decision_engine.py`, `schemas/unified.py`, `edge_runtime/offline_store.py` | Cross-Module Decisions table | `GET /api/v1/unified/decisions`, `/overview` | `tests/integration/test_unified_pillar_cross_module.py`, `tests/unit/test_decision_engine.py` |
| Module recommendations (thermal headroom, FLISR approval, EMS dispatch, bad-data, NTL referral) | CORE | IMPLEMENTED | `modules/*`, `edge_runtime/decision_engine.py`, `reporting/exporter.py` | Transformer recommendation label, Scenario Lab summary, reports | unified/reports endpoints | unit/integration tests |
| Multi-objective intervention planner / cross-asset risk optimization UI | ADVANCED | ROADMAP | — | — | — | — |

## MFS-17 — Report Generation and Export Centre

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| Unified + M1–M5 native CSV/JSON/PDF 1.4/PNG exports | CORE | IMPLEMENTED | `reporting/exporter.py`, `reporting/pdf_writer.py`, `reporting/png_charts.py`, `desktop/screens/reports_screen.py` | Reports study pane | `GET /api/v1/reports/export/{scope}/{fmt}` | desktop tests, `tests/unit/test_handoff_package.py` |
| 51 named report templates and custom report builder/scheduling | CORE | PARTIAL | 6 scope reports with comprehensive tables/metrics; named template gallery not separate | Reports pane preview/log | 6 scopes × 4 formats | desktop tests |
| Automated executive summary/scheduled distribution | ADVANCED | ROADMAP | — | — | — | — |

## MFS-18 — Project and Workspace Management

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| `.gmd` project save/open/new/save-as, recent list, dirty guard, properties, metadata | CORE | IMPLEMENTED | `desktop/project_store.py`, `desktop/main_window.py` | File menu, Open Recent, Project Properties dialog | — | `tests/desktop/test_v6_engineering_suite.py` |
| Project preferences persistence in QSettings and `.gmd` | CORE | IMPLEMENTED | `desktop/project_store.py`, `desktop/tools_dialogs.py` | Preferences dialog | — | v6 desktop tests |
| Workspace layout profiles, versioned project history, clone/delete project browser | ADVANCED | ROADMAP | recent list only | — | — | — |

## MFS-19 — Application Settings and Configuration

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| 5-tab Preferences: engineering units, general/date/autosave, simulation, visualization, AI & database settings | CORE | IMPLEMENTED | `desktop/project_store.py`, `desktop/tools_dialogs.py`, `desktop/study_results.py` | `PreferencesDialog`, Edit/System Configuration | — | `tests/desktop/test_v6_engineering_suite.py` |
| Simulation/sensor/solver YAML configuration | CORE | IMPLEMENTED | `configs/*.yaml`, `simulation/*`, `modules/*/config.py` | ribbon scenario/speed, Scenario Lab | `GET /api/v1/plugins` etc. | unit/integration tests |
| Theme/language/number-format pickers, AI threshold/retention/backup settings UI | CORE | PARTIAL | light CAD theme fixed (single authentic Classic ETAP Light CAD theme); language stored in QSettings without full localization | 5-tab Preferences dialog persists all controls | — | v6 preference tests |
| Multi-theme/dark theme and localization infrastructure | ADVANCED | ROADMAP | — | — | — | — |

## MFS-20 — Communication and Ecrio Integration

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| Local FastAPI Open-API compatibility adapter (39 operations) | CORE | IMPLEMENTED | `edge_runtime/api.py`, `edge_runtime/ecrio_adapter.py`, `docs/handoff/openapi*.json` | optional `Tools -> Start/Stop Optional Local Ecrio API Gateway` | `/health`, `/api/v1/*` | `tests/integration/test_stage2_ecrio_api.py`, `tests/unit/test_ecrio_adapter.py` |
| Offline-first store-and-forward with SQLite WAL outbox, sync/reconnect, dead-letter | CORE | IMPLEMENTED | `edge_runtime/offline_store.py`, `edge_runtime/pipeline.py` | Diagnostics SQLite WAL check | `GET/POST /api/v1/connectivity`, `POST /api/v1/connectivity/sync` | `tests/unit/test_offline_store.py`, `tests/integration/test_stage1_fusion_offline.py` |
| Simulated MCPTT transcript/escalation adapter, honest generic emulation flags | CORE | IMPLEMENTED | `edge_runtime/ecrio_adapter.py`, `schemas/alerts.py` | FLISR transcript, status bar, About | `GET /api/v1/escalations` | unit/integration tests |
| Actual proprietary Ecrio iota-e/iota-dm/iota-dg SDK integration | ADVANCED | ROADMAP | explicitly blocked pending vendor SDK/docs | — | — | — |
| Comm latency/loss metrics dashboard and recovery history UI | ADVANCED | PARTIAL | backend outbox/connectivity stats and heartbeat; no dedicated UI metrics panel | Diagnostics JSON export, status bar | `/health`, `/api/v1/connectivity` | backend tests |

## MFS-21 — System Monitoring and Diagnostics

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| Live environment/dependency/ONNX/feeder/OpenDSS/SQLite WAL/safety checks + JSON export | CORE | IMPLEMENTED | `desktop/tools_dialogs.py`, `desktop/worker.py` | `DiagnosticsDialog` (Tools menu) | `GET /health` | `tests/desktop/test_v6_engineering_suite.py` |
| Structured backend diagnostics, heartbeat, latency metrics, store stats | CORE | IMPLEMENTED | `edge_runtime/ecrio_adapter.py`, `offline_store.py`, `onnx_plugin_host.py` | status bar, AI Model Manager summary | `GET /health`, `/api/v1/plugins` | unit/integration tests |
| Log viewer, activity buffer filter/export, API inspector, diagnostics JSON | CORE | PARTIAL | `desktop/workspace_dialogs.py` (`LogViewerDialog`, `APIInspectorDialog`), `desktop/tools_dialogs.py` | Tools > Log Viewer / API Inspector, Validation & System Diagnostics | `GET /health`, OpenAPI catalogue | `tests/desktop/test_v6_engineering_suite.py` |
| Crash reporter / remote telemetry | FUTURE | ROADMAP | — | — | — | — |

## MFS-22 — User Experience and Productivity

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| Global Ctrl+F search across nodes/branches/alarms with categories and locate | CORE | IMPLEMENTED | `desktop/search_dialog.py`, `desktop/main_window.py` | `AssetSearchDialog` | — | v6 desktop tests |
| Keyboard shortcuts (Ctrl+N/O/S/Shift+S/F, F5, Ctrl++/-/0) | CORE | IMPLEMENTED | `desktop/main_window.py` | menu actions | — | v6 desktop tests |
| Engineering glossary, tooltips, parameter descriptions, validation messages | CORE | IMPLEMENTED | `desktop/tools_dialogs.py`, `desktop/study_results.py` | Help > Keyboard Shortcuts & Engineering Glossary, tooltips | — | v6 desktop tests |
| Bookmarks/favourites, recent searches, guided walkthroughs/sample projects | ADVANCED | ROADMAP | — | — | — | — |

## MFS-23 — Software Security and Data Integrity

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| Local-only storage, Pydantic validation, validated `.gmd` / API / manifest inputs | CORE | IMPLEMENTED | `desktop/project_store.py`, `schemas/*`, `edge_runtime/onnx_plugin_host.py` | project open/save error handling, diagnostics | FastAPI validation handlers | v6 tests, `tests/unit/test_schemas.py`, `tests/unit/test_onnx_plugin_host.py` |
| Content-addressed ONNX SHA-256 verification, immutable model artifacts, SQLite WAL integrity | CORE | IMPLEMENTED | `edge_runtime/onnx_plugin_host.py`, `edge_runtime/offline_store.py` | AI Model Manager VERIFIED/MISMATCH status | `/api/v1/plugins` | unit tests, v6 tests |
| Role-based permissions/admin/analyst/viewer and project ACLs | ADVANCED | ROADMAP | — | — | — | — |

## MFS-24 — Testing and Validation Centre

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| Unit/integration/desktop/regression test automation | CORE | IMPLEMENTED | `tests/**` (unit, integration, desktop, benchmarks) | headless Qt test harness | API tested with TestClient | full pytest suite |
| Engineering validation (power flow, C57.91, FLISR, EMS MILP, WLS, energy balance, benchmarks) | CORE | IMPLEMENTED | `benchmarks/evaluate.py`, `baseline_controller.py`, module tests | Diagnostics dialog | report exports | `tests/benchmarks/test_benchmark_invariants.py`, pillar tests |
| In-app test execution history/validation metric dashboards and benchmark comparison UI | CORE | PARTIAL | Diagnostics live checks and JSON; benchmarks in reports/files, not a full test-history UI | Diagnostics dialog | — | v6 diagnostics tests |
| Interactive scenario validation lab and model-retraining validation loop | ADVANCED | ROADMAP | — | — | — | — |

## MFS-25 — Installation and Distribution

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| Cross-platform native desktop launchers | CORE | IMPLEMENTED | `launcher/start_desktop.sh`, `launcher/start_desktop.bat`, `desktop/app.py` | native Qt app entry | — | `tests/desktop/test_qt_desktop_workstation.py` |
| Windows PyInstaller + Inno Setup packaging pipeline | CORE | PARTIAL | `packaging/windows/build_windows.ps1`, `packaging/windows/gridmind.iss`, `.github/workflows/build-windows-installer.yml` | Windows installer definition | — | static launcher/pipeline tests; Windows clean-install not executed on Linux host |
| First-launch wizard, database auto-init, bundled sample project | CORE | PARTIAL | startup auto-creates local SQLite engine store + IEEE 13 default workflow | pre-stepped startup | — | desktop tests |
| Signed MSI/MSIX enterprise deployment and auto-update | FUTURE | ROADMAP | — | — | — | — |

## MFS-26 — Documentation and Help System

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| Built-in Help: User Manual, Technical Docs, Formula Reference, Supported Formats, FAQ/Troubleshooting, Version History, shortcuts/glossary, About | CORE | IMPLEMENTED | `desktop/workspace_dialogs.py` (`DocumentationDialog`), `desktop/tools_dialogs.py`, `desktop/main_window.py` | Help menu documentation centre, `KeyboardShortcutsGlossaryDialog`, About | — | `tests/desktop/test_v6_engineering_suite.py` |
| Installation/user manual, architecture and technical docs, MFS | CORE | IMPLEMENTED | `README.md`, `docs/GRIDMIND_MASTER_FEATURE_SPECIFICATION.md`, `docs/handbook/*`, `docs/ARCHITECTURE.md` | — | `/docs` Swagger/OpenAPI | documentation presence checks |
| Offline searchable manual, FAQ browser, troubleshooting wizard | CORE | PARTIAL | shortcuts/glossary + markdown docs; no full HTML help viewer | Help dialog | `/docs` | v6 tests |
| Context-sensitive help walkthrough | ADVANCED | ROADMAP | — | — | — | — |

## MFS-27 — Electrical Calculation and Engineering Toolkit

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| Deterministic balanced 3-phase/single-phase power, energy/efficiency/loading/fault-current/reactive-compensation, per-unit impedance, NEMA VUF, ANSI C84.1, radial drop, bidirectional unit conversion | CORE | IMPLEMENTED | `desktop/engineering_calc.py` | `ElectricalCalcDialog` 4 tabs + Equation Calculator menu | — | `tests/desktop/test_v6_engineering_suite.py` |
| Live engineering calculations in SLD tables/plots | CORE | IMPLEMENTED | `simulation/opendss_engine.py`, `reporting/exporter.py`, `desktop/plotting.py` | Load Flow/Thermal/State Est/Energy Loss | report endpoints | unit/integration/desktop tests |
| Advanced short-circuit comparison, symmetrical components, reactive compensation, phasor/Sankey diagrams | ADVANCED | ROADMAP | — | — | — | — |

## MFS-28 — Application-Wide Information System

| Item | Priority | Status | Implementation | Desktop widget / dialog | REST endpoint | Tests |
|---|---|---|---|---|---|---|
| Asset Inspector panel with ID/type/status/voltage/loading and all inspector details | CORE | IMPLEMENTED | `desktop/sld_view.py`, `desktop/study_results.py` | Asset Inspector tab | `GET /api/v1/twin/topology` | desktop tests |
| Consistent status vocabulary/colors and global status bar (clock/step/solver/ONNX/FLISR/NTL) | CORE | IMPLEMENTED | `desktop/theme.py`, `desktop/main_window.py` | status bar, status labels/tints | — | desktop tests |
| Historical measurement drill-down / measurement-source panel per asset | CORE | PARTIAL | inspector shows current values/quality; replay slider shows step history | Asset Inspector + replay | history endpoint | desktop tests |
| Global command palette/workspace state indicator | ADVANCED | ROADMAP | — | — | — | — |

## MFS-29 — Non-Functional Product Requirements

| Requirement | Priority | Status | Evidence | Tests |
|---|---|---|---|---|
| Native Qt 6 interface, no browser/Electron | CORE | IMPLEMENTED | `desktop/*` only PySide6/PyQtGraph; theme purity tests | desktop tests, `pyproject.toml` |
| Offline operation, software-only hardware independence | CORE | IMPLEMENTED | local SQLite WAL, OpenDSS ONNX files, no network dependency | full offline test suite |
| Modularity/traceability/reproducibility | CORE | IMPLEMENTED | five modules + unified pillar + schemas + deterministic seeds | unit/integration tests |
| Responsive GUI (background QThread engine) | CORE | IMPLEMENTED | `desktop/worker.py` QThread/queued signals | `tests/desktop/test_qt_desktop_workstation.py` |
| Scalability beyond IEEE 123 / multi-year high-resolution runs | ADVANCED | ROADMAP | IEEE 13/123 validated | benchmark tests |
| Multi-language accessibility, high-contrast theme | FUTURE | ROADMAP | fixed Classic ETAP Light theme | — |

## MFS-30 — Final Application Delivery Inventory

| Deliverable | Priority | Status | Evidence |
|---|---|---|---|
| Native Qt 6 main application + dashboard + digital twin + 8 study modes | CORE | IMPLEMENTED | `src/gridmind/desktop/*` |
| Transformer / fault / renewable / visibility / energy-loss intelligence | CORE | IMPLEMENTED | `src/gridmind/modules/*` |
| Scenario lab, simulation engine, virtual sensors, worker bridge | CORE | IMPLEMENTED | `src/gridmind/simulation/*`, `desktop/worker.py` |
| AI model manager, engineering toolkit, diagnostics, preferences, search, alarms, `.gmd` projects | CORE | IMPLEMENTED | `desktop/{tools_dialogs,engineering_calc,search_dialog,project_store,study_results}.py` |
| Visualization engine, report centre, project manager, data manager | CORE | PARTIAL | `desktop/plotting.py`, `reporting/exporter.py`, project store; dataset manager UI incomplete |
| Optional Streamlit dashboard and generic Ecrio integration adapter | CORE | IMPLEMENTED | `dashboard/*`, `edge_runtime/api.py`, `ecrio_adapter.py` (`GENERIC_OPEN_API_EMULATION`, `proprietary_sdk_used=False`) |
| Windows installer package execution verification | CORE | PARTIAL | installer scripts committed; only static pipeline tests run on Linux host |
| Full standalone handbook set | CORE | IMPLEMENTED | `docs/handbook/*` |

## MFS-31 — Release Priority and Mandatory First-Version Acceptance

| Mandatory acceptance item | Priority | Status | Evidence / gap |
|---|---|---|---|
| 1. Native Qt 6 application launches independently | CORE | IMPLEMENTED | `desktop/app.py`, headless startup tests |
| 2. Distribution network loads successfully | CORE | IMPLEMENTED | IEEE 13 (39 nodes/22 edges) & IEEE 123 (237 nodes/146 edges) |
| 3. Interactive digital twin works | CORE | IMPLEMENTED | SLD selection, zoom, search, context menus, highlight, injectors |
| 4. Simulated measurements update continuously | CORE | IMPLEMENTED | virtual sensor engine + OpenDSS + worker bridge |
| 5. Transformer intelligence identifies abnormal conditions | CORE | IMPLEMENTED | C57.91 + ONNX risk/fault mode |
| 6. Fault intelligence detects/analyses faults | CORE | IMPLEMENTED | SLG/LL/3PH + FLISR (DLG roadmap) |
| 7. Restoration simulation works with approval lock | CORE | IMPLEMENTED | FLISR plan + approve/reject/resolve, `requires_operator_approval=True` |
| 8. Renewable energy optimization produces measurable results | CORE | IMPLEMENTED | HiGHS MILP, comparison metrics |
| 9. Distribution state estimation produces validated results | CORE | IMPLEMENTED | WLS, RMSE observability, audits, benchmarks |
| 10. Energy loss intelligence identifies discrepancies | CORE | IMPLEMENTED | energy accounting waterfall + NTL ranker/root cause (audit-only) |
| 11. All five modules exchange information | CORE | IMPLEMENTED | Unified Pillar 7 loops + directives store |
| 12. Scenario laboratory works | CORE | IMPLEMENTED | 8 injectors + deterministic replay; richer scenario CRUD partial |
| 13. Reports can be generated and exported | CORE | IMPLEMENTED | CSV/JSON/PDF/PNG × 6 scopes |
| 14. All data stored locally | CORE | IMPLEMENTED | `.gmd` JSON + SQLite WAL + model files, no cloud requirement |
| 15. Windows deployment package works on clean install | CORE | PARTIAL | installer definition present; clean Windows install not verified on this Linux host |

---

## Consolidated Traceability Matrix

| Part | Core implemented | Core partial | Advanced future/roadmap | Primary code | Primary tests |
|---|---|---|---|---|---|
| MFS-01 | Native shell, menus, 4-zone layout | — | custom layouts / multi-window | `desktop/main_window.py`, `theme.py` | desktop tests |
| MFS-02 | Safety/status strip | KPI/overview screen not default; chart subset | custom KPI builder | `screens/overview_screen.py` | desktop tests |
| MFS-03 | SLD, assets, sensors, contours, search/context | advanced heatmap modes | multi-window editor | `desktop/sld_view.py`, `simulation/topology_view.py` | desktop/virtual sensor tests |
| MFS-04 | C57.91, ONNX M1, reports | — | DGA, RUL | `modules/transformer_intel/*` | M1 tests |
| MFS-05 | SLG/LL/3PH FLISR + approval | waveform charts | DLG/HIF/multi-feeder automation | `modules/fault_flisr/*` | FLISR tests |
| MFS-06 | PV/BESS MILP/EMS/offline | — | stochastic/MPC/islanded | `modules/renewable_ems/*` | EMS tests |
| MFS-07 | WLS/observability/audits/ONNX | — | topology reconstruction | `modules/state_estimation/*` | M4 tests |
| MFS-08 | energy accounting/NTL ranker/cases | — | meter forensics/GIS | `modules/energy_loss/*` | M5 tests |
| MFS-09 | 8 injectors, replay, scenarios A-C | CRUD/compare UI, comm scenarios | probabilistic generation | `simulation/interactive_controller.py` | desktop/integration tests |
| MFS-10 | registry, SHA, live host, smoke inference | offline trainers only | training UI, SHAP | `edge_runtime/onnx_plugin_host.py`, `desktop/tools_dialogs.py` | ONNX + v6 tests |
| MFS-11 | engineering plots, SLD, callouts | full 100-chart library | embedded architecture diagrams | `desktop/plotting.py`, `sld_view.py` | desktop tests |
| MFS-12 | 6 study grids + CSV/TSV/copy | Excel/column chooser | full 57-table gallery | `desktop/study_results.py` | v6 tests |
| MFS-13 | virtual sensors, validation, MQTT | dataset manager UI | Parquet/HDF5 | `simulation/virtual_sensors.py`, `telemetry/*` | sensor/telemetry tests |
| MFS-14 | alerts, ack/resolve, filters, CSV, escalation | comments/reopen UI | policy editor | `edge_runtime/decision_engine.py`, `desktop/study_results.py` | v6/alerts tests |
| MFS-15 | OpenDSS, playback, worker thread, validation | — | stability/EMT | `simulation/*`, `desktop/worker.py` | simulation tests |
| MFS-16 | unified fusion, decisions, recommendations | — | multi-objective planner | `edge_runtime/decision_engine.py` | unified tests |
| MFS-17 | 6 scopes × 4 formats | named template gallery/custom builder | scheduled reports | `reporting/*`, `screens/reports_screen.py` | desktop/handoff tests |
| MFS-18 | `.gmd`, recent, properties, dirty guard | workspace profiles/history | project browser | `desktop/project_store.py` | v6 tests |
| MFS-19 | preferences units/precision/speed + YAML config | unified settings UI | dark/localization | `desktop/project_store.py`, `tools_dialogs.py` | v6 tests |
| MFS-20 | FastAPI 39 ops, WAL outbox, MCPTT emulation | comm metrics UI | proprietary Ecrio SDK | `edge_runtime/api.py`, `ecrio_adapter.py`, `offline_store.py` | API/offline tests |
| MFS-21 | diagnostics checks + JSON export | perf/log UI | crash reporter | `desktop/tools_dialogs.py`, `worker.py` | v6 tests |
| MFS-22 | Ctrl+F, shortcuts, glossary | — | bookmarks/guided tours | `desktop/search_dialog.py`, `main_window.py` | v6 tests |
| MFS-23 | local validation, SHA-256, WAL integrity | — | RBAC/ACL | `project_store.py`, `onnx_plugin_host.py` | v6/unit tests |
| MFS-24 | full test suite, benchmarks, diagnostics | history UI | interactive validation lab | `tests/*`, `benchmarks/*` | full pytest suite |
| MFS-25 | launchers, startup auto-init | Windows clean-install verification | signed enterprise deployment | `launcher/*`, `packaging/windows/*` | launcher/static tests |
| MFS-26 | built-in help/About/glossary + docs | offline manual browser | contextual tours | `tools_dialogs.py`, `docs/*` | v6 tests |
| MFS-27 | engineering calculator 4 tabs | advanced fault/phasor analysis | Sankey/sequence tools | `desktop/engineering_calc.py`, `tools_dialogs.py` | v6 numeric tests |
| MFS-28 | Asset Inspector, consistent statuses/status bar | historical per-asset drilldown | command palette | `desktop/study_results.py`, `sld_view.py` | desktop tests |
| MFS-29 | native/offline/modular/responsive | scalability beyond IEEE 123 | accessibility/localization | `desktop/worker.py`, `theme.py` | desktop/benchmark tests |
| MFS-30 | full software platform + installers | dataset manager UI, Windows execution | enterprise deployment | `src/gridmind/*`, `packaging/*` | full pytest suite |
| MFS-31 | 14/15 mandatory items fully verified | item 15 Windows clean-install verification | future expansion | all modules | full pytest suite |

**Traceability maintenance rule:** When a `PARTIAL` or `ROADMAP` row is implemented, add or update automated tests first, update its exact source/endpoint/test path and status in this file, and keep `proprietary_sdk_used=False`, `requires_operator_approval=True`, `auto_disconnect=False`, `GENERIC_OPEN_API_EMULATION`, and `REAL-TIME SIMULATED TELEMETRY` intact.
