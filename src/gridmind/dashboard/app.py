"""GRIDMIND Unified Operations & Field Console (Streamlit + Plotly).

All displayed metrics come from :class:`~gridmind.dashboard.client.DashboardClient`
(HTTP gateway or embedded in-process adapter); the dashboard never imports
OpenDSS directly.  The console exposes all five coupled distribution modules,
honest generic Ecrio-compatible attribution, safety locks and field workflows.
"""

from __future__ import annotations

import os
from typing import Literal, cast

import streamlit as st

from gridmind.dashboard.charts import (
    build_digital_twin_topology_figure,
    build_ems_dispatch_figure,
    build_feeder_topology_figure,
    build_grid_bus_voltage_figure,
    build_microgrid_dispatch_figure,
    build_microgrid_forecast_figure,
    build_microgrid_soc_figure,
    build_ntl_accounting_waterfall_figure,
    build_ntl_dt_zone_residual_figure,
    build_ntl_energy_balance_figure,
    build_ntl_suspicious_accounts_figure,
    build_transformer_thermal_figure,
    build_unified_cross_module_loop_figure,
)
from gridmind.dashboard.client import DashboardClient
from gridmind.edge_runtime.ecrio_adapter import (
    ConnectivityStatusResponse,
    McpttEscalationTranscript,
    PluginRegistryEntry,
    ScenarioStepTrace,
    ScenarioTracePayload,
    TopologyAuditResponse,
)
from gridmind.edge_runtime.offline_store import ConnectivityMode
from gridmind.reporting.exporter import REPORT_SCOPE_LABELS
from gridmind.schemas import (
    CROSS_MODULE_LOOP_CODES,
    INJECTION_TYPES,
    REPORT_FORMATS,
    REPORT_SCOPES,
    DigitalTwinNode,
    EcrioAlertEnvelope,
    FlisrIncidentRecord,
    InjectionType,
    ReportFormat,
    ReportScope,
    TransformerFleetSummary,
)

SCENARIO_OPTIONS: tuple[str, ...] = ("scenario_a", "scenario_b", "scenario_c")
SCENARIO_LABELS: dict[str, str] = {
    "scenario_a": "scenario_a (IEEE 13 Thermal Overload)",
    "scenario_b": "scenario_b (IEEE 123 Short-Circuit & FLISR)",
    "scenario_c": "scenario_c (IEEE 123 Midday PV + BESS EMS + NTL)",
}
FLISR_APPROVAL_NOTICE = "OPERATOR APPROVAL REQUIRED \u2014 DO NOT AUTO-EXECUTE"
NTL_AUDIT_NOTICE = "AUTO-DISCONNECT DISABLED (AUDIT ONLY)"
SAFETY_APPROVAL_LOCK = "OPERATOR APPROVAL REQUIRED"
PRODUCT_HOME_BANNER = (
    "Real-Time Simulated Telemetry \u2014 100% Software-Only Digital Twin | "
    "Decision Support Only"
)
INJECTION_LABELS: dict[str, str] = {
    "TRANSFORMER_OVERLOAD": "Transformer Overload (load surge)",
    "TRANSFORMER_DEGRADATION": "Transformer Cooling Degradation",
    "FEEDER_FAULT": "Feeder Short-Circuit Fault (SLG / LL / 3-PH)",
    "RENEWABLE_FLUCTUATION": "Renewable Fluctuation (PV cloud drop / surge)",
    "BATTERY_CONSTRAINT": "Battery Constraint (SoC ceiling / inverter derate)",
    "VOLTAGE_IMBALANCE": "Voltage Imbalance (phase-load asymmetry)",
    "ENERGY_THEFT_DISCREPANCY": "Energy Theft / Metering Discrepancy",
    "COMMUNICATION_INTERRUPTION": "Communication Interruption (WAN + sensor bias)",
}
_REPORT_MIME: dict[ReportFormat, str] = {
    "csv": "text/csv",
    "json": "application/json",
    "pdf": "application/pdf",
    "png": "image/png",
}


@st.cache_resource
def _get_embedded_client(db_path: str) -> DashboardClient:
    from gridmind.edge_runtime.ecrio_adapter import EcrioAdapterService

    adapter = EcrioAdapterService.from_config(db_path=db_path)
    return DashboardClient.from_adapter(adapter)


def _summary_float(
    summary: dict[str, object], key: str, default: float = 0.0
) -> float:
    value = summary.get(key, default)
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value)
    return default


def _summary_int(summary: dict[str, object], key: str, default: int = 0) -> int:
    value = summary.get(key, default)
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    return default


def _summary_bool(summary: dict[str, object], key: str, default: bool = False) -> bool:
    value = summary.get(key, default)
    return value if isinstance(value, bool) else default


def _summary_text(summary: dict[str, object], key: str, default: str = "n/a") -> str:
    value = summary.get(key, default)
    if value is None:
        return default
    return str(value)


def _cached_report_bytes(
    client: DashboardClient,
    scope: ReportScope,
    fmt: ReportFormat,
    token: str,
) -> bytes | None:
    if st.session_state.get("_report_cache_token") != token:
        st.session_state["_report_cache_token"] = token
        st.session_state["_report_cache"] = {}
    cache = st.session_state.get("_report_cache")
    if not isinstance(cache, dict):
        cache = {}
        st.session_state["_report_cache"] = cache
    cache_key = f"{scope}|{fmt}"
    cached = cache.get(cache_key)
    if isinstance(cached, bytes):
        return cached
    try:
        content = client.export_report(scope, fmt)
    except Exception as exc:
        st.error(f"Failed to generate {scope} {fmt.upper()} report: {exc}")
        return None
    cache[cache_key] = content
    return content


def _render_report_download_center(
    client: DashboardClient,
    *,
    key_prefix: str,
    token: str,
    scope: ReportScope | None = None,
) -> None:
    if scope is None:
        selected_scope: ReportScope = st.selectbox(
            "Report Scope",
            options=list(REPORT_SCOPES),
            format_func=lambda item: REPORT_SCOPE_LABELS[item],
            key=f"{key_prefix}_scope",
        )
    else:
        selected_scope = scope
        st.caption(f"Analytical report scope: {REPORT_SCOPE_LABELS[scope]}")
    columns = st.columns(4)
    for column, fmt in zip(columns, REPORT_FORMATS, strict=True):
        with column:
            content = _cached_report_bytes(client, selected_scope, fmt, token)
            if content is not None:
                st.download_button(
                    label=f"Download {fmt.upper()}",
                    data=content,
                    file_name=f"gridmind_{selected_scope}.{fmt}",
                    mime=_REPORT_MIME[fmt],
                    key=f"{key_prefix}_{selected_scope}_{fmt}",
                )


def _render_home_command_center_tab(
    client: DashboardClient, report_token: str
) -> None:
    """Standalone product Home: digital twin map, injector and report center."""
    st.subheader("Distribution Grid Digital Twin Command Center")
    st.warning(PRODUCT_HOME_BANNER)
    try:
        topology = client.get_twin_topology()
        simulation_state = client.get_simulation_state()
    except Exception as exc:
        st.error(f"Failed to fetch digital twin state: {exc}")
        return
    accounting = None
    try:
        accounting = client.get_ntl_accounting()
    except Exception:
        accounting = None
    summary = topology.summary
    st.caption(
        f"Feeder {topology.feeder_id or 'n/a'} | step {topology.step} | "
        f"telemetry_source={topology.telemetry_source} | "
        f"integration_mode={topology.integration_mode} | "
        f"proprietary_sdk_used: {topology.proprietary_sdk_used}"
    )

    st.markdown("#### Executive Home KPIs")
    row_one = st.columns(4)
    with row_one[0]:
        st.metric(
            "Overall Grid Health (0-100)",
            f"{summary.platform_health_score:.1f}",
            simulation_state.latest_platform_status,
        )
    with row_one[1]:
        st.metric(
            "Monitored Transformers",
            str(summary.monitored_transformers),
            "IEEE C57.91 thermal fleet",
        )
    with row_one[2]:
        st.metric(
            "Active Anomalies",
            str(summary.active_anomalies),
            "M4 WLS + grid audit",
        )
    with row_one[3]:
        st.metric(
            "Current Network Loading (%)",
            f"{summary.current_network_loading_pct:.1f}%",
            "max branch / transformer",
        )
    row_two = st.columns(4)
    with row_two[0]:
        st.metric(
            "Renewable Generation (kW)",
            f"{summary.renewable_generation_kw:.1f}",
            "PV + wind simulated telemetry",
        )
    bess_nodes = [
        node for node in topology.nodes if node.asset_type == "BESS"
    ]
    bess_modes = sorted(
        {
            str(node.inspector_details.get("mode", "IDLE"))
            for node in bess_nodes
        }
    )
    with row_two[1]:
        st.metric(
            "Battery SoC & Status",
            f"{summary.bess_soc_pct:.1f}%",
            ", ".join(bess_modes) if bess_modes else "BESS fleet",
        )
    with row_two[2]:
        st.metric(
            "Active Faults",
            str(summary.active_faults),
            "FLISR operator-approval locked",
        )
    waterfall = accounting.waterfall if accounting is not None else None
    atc_loss = waterfall.atc_loss_pct if waterfall is not None else summary.atc_loss_pct
    ntl_pct = (
        waterfall.suspected_ntl_pct
        if waterfall is not None
        else summary.suspected_ntl_pct
    )
    with row_two[3]:
        st.metric(
            "Estimated Distribution Losses (AT&C % / NTL %)",
            f"{atc_loss:.2f}%",
            f"NTL {ntl_pct:.2f}% · audit-only",
        )

    st.markdown("#### Interactive Visual Distribution Grid Digital Twin Map")
    st.caption(
        "OpenDSS three-phase network graph color-coded by live asset status "
        "(green=NORMAL, amber=WARNING, red=CRITICAL/FAULTED). "
        "Real-Time Simulated Telemetry (Software-Only Digital Twin)."
    )
    st.plotly_chart(
        build_digital_twin_topology_figure(topology),
        width="stretch",
        key="digital_twin_topology_figure",
    )

    st.markdown("#### Asset Inspector")
    node_by_id: dict[str, DigitalTwinNode] = {
        node.node_id: node for node in topology.nodes
    }
    if node_by_id:
        selected_node_id = str(
            st.selectbox(
                "Select Digital Twin Asset",
                options=list(node_by_id),
                format_func=lambda node_id: (
                    f"{node_by_id[node_id].label or node_id} | "
                    f"{node_by_id[node_id].asset_type} | "
                    f"{node_by_id[node_id].status}"
                ),
                key="asset_inspector_select",
            )
        )
        selected_node = node_by_id[selected_node_id]
        inspector_cols = st.columns(5)
        with inspector_cols[0]:
            st.metric("Asset Type", selected_node.asset_type)
        with inspector_cols[1]:
            st.metric("Voltage (p.u.)", f"{selected_node.voltage_pu:.4f}")
        with inspector_cols[2]:
            st.metric("Loading (%)", f"{selected_node.loading_pct:.1f}%")
        with inspector_cols[3]:
            st.metric("Status", selected_node.status)
        with inspector_cols[4]:
            st.metric("Observability", selected_node.observability_tier)
        st.dataframe(
            [
                {"field": key, "value": str(value)}
                for key, value in sorted(selected_node.inspector_details.items())
            ],
            width="stretch",
            hide_index=True,
            key="asset_inspector_details_table",
        )
    else:
        st.info("No digital twin assets available for inspection.")

    st.markdown("#### Interactive Simulation & Scenario Injection Control Panel")
    st.caption(
        "Playback controls run the deterministic in-memory OpenDSS + ONNX + "
        "MILP digital twin. Every disturbance is reversible on Reset."
    )
    panel_cols = st.columns(5)
    with panel_cols[0]:
        st.metric("Simulation Status", simulation_state.status)
    with panel_cols[1]:
        st.metric(
            "Step Progress",
            f"{simulation_state.current_step} / {simulation_state.total_steps}",
        )
    with panel_cols[2]:
        st.metric("Playback Speed", f"{simulation_state.speed_multiplier:g}x")
    with panel_cols[3]:
        st.metric(
            "Telemetry Source",
            "SIMULATED",
            "REAL_TIME_SIMULATED_TELEMETRY",
        )
    with panel_cols[4]:
        st.metric(
            "Active Injections",
            str(len(simulation_state.active_injections)),
        )
    scenario_options = ["scenario_a", "scenario_b", "scenario_c"]
    default_scenario = (
        simulation_state.scenario_id
        if simulation_state.scenario_id in scenario_options
        else "scenario_a"
    )
    default_feeder = (
        simulation_state.feeder_id
        if simulation_state.feeder_id in ("ieee13", "ieee123")
        else "ieee13"
    )
    select_cols = st.columns(4)
    with select_cols[0]:
        selected_scenario = str(
            st.selectbox(
                "Simulation Scenario",
                options=scenario_options,
                index=scenario_options.index(default_scenario),
                key="home_sim_scenario",
            )
        )
    with select_cols[1]:
        feeder_options = ["ieee13", "ieee123"]
        selected_feeder = str(
            st.selectbox(
                "Simulation Feeder",
                options=feeder_options,
                index=feeder_options.index(default_feeder),
                key="home_sim_feeder",
            )
        )
    speed_options = [1.0, 2.0, 5.0, 10.0]
    with select_cols[2]:
        selected_speed = float(
            st.selectbox(
                "Speed (1x / 2x / 5x / 10x)",
                options=speed_options,
                key="home_sim_speed",
            )
        )
    with select_cols[3]:
        st.caption(
            f"Cloud link: {'ONLINE' if simulation_state.cloud_connected else 'OFFLINE'}"
            f" | last step {simulation_state.last_step_latency_ms:.1f} ms"
        )
    control_cols = st.columns(6)
    control_actions: tuple[tuple[str, str, dict[str, object]], ...] = (
        ("Start", "START", {}),
        ("Pause", "PAUSE", {}),
        ("Step +1", "STEP", {"steps": 1}),
        ("Step +4", "STEP", {"steps": 4}),
        (
            "Reset",
            "RESET",
            {"feeder_id": selected_feeder, "scenario_id": selected_scenario},
        ),
        ("Apply Speed", "SET_SPEED", {"speed_multiplier": selected_speed}),
    )
    for column, (label, action, extras) in zip(
        control_cols, control_actions, strict=True
    ):
        with column:
            button_key = f"home_sim_{label.lower().replace(' ', '_').replace('+', '')}"
            if st.button(label, key=button_key):
                try:
                    if action == "RESET":
                        client.control_simulation(
                            "RESET",
                            feeder_id=str(extras["feeder_id"]),
                            scenario_id=str(extras["scenario_id"]),
                        )
                    elif action == "STEP":
                        client.control_simulation(
                            "STEP", steps=int(str(extras["steps"]))
                        )
                    elif action == "SET_SPEED":
                        client.control_simulation(
                            "SET_SPEED",
                            speed_multiplier=float(str(extras["speed_multiplier"])),
                        )
                    else:
                        client.control_simulation(
                            "START" if action == "START" else "PAUSE"
                        )
                    st.rerun()
                except Exception as exc:
                    st.error(f"Simulation control failed: {exc}")

    timeline = simulation_state.recent_timeline
    if timeline:
        scrubber_max = max(len(timeline) - 1, 1)
        selected_index = int(
            st.slider(
                "Replay Scrubber — Simulated Steps",
                min_value=0,
                max_value=scrubber_max,
                value=min(len(timeline) - 1, scrubber_max),
                step=1,
                key="home_replay_scrubber",
            )
        )
        selected_index = min(selected_index, len(timeline) - 1)
        replay_entry = timeline[selected_index]
        replay_cols = st.columns(6)
        with replay_cols[0]:
            st.metric("Replay Step", str(replay_entry.sim_step))
        with replay_cols[1]:
            st.metric(
                "Substation Import (kW)",
                f"{replay_entry.substation_import_kw:.1f}",
            )
        with replay_cols[2]:
            st.metric(
                "Renewable Gen (kW)",
                f"{replay_entry.pv_generation_kw + replay_entry.wind_generation_kw:.1f}",
            )
        with replay_cols[3]:
            st.metric(
                "Transformer Hot-Spot (C)",
                f"{replay_entry.transformer_hot_spot_c:.1f}",
            )
        with replay_cols[4]:
            st.metric(
                "Health Score",
                f"{replay_entry.platform_health_score:.1f}",
            )
        with replay_cols[5]:
            st.metric(
                "Alerts / Directives",
                f"{replay_entry.alerts_count} / {replay_entry.directives_count}",
            )
        st.caption(
            f"Replay state at step {replay_entry.sim_step}: anomaly="
            f"{replay_entry.grid_anomaly_mode} | condition="
            f"{replay_entry.operating_condition} | active injections="
            f"{', '.join(replay_entry.active_injections) or 'none'}"
        )
    else:
        st.info(
            "Replay scrubber: no simulated steps recorded yet — press Step +1 / "
            "Step +4 or Inject Scenario to populate the timeline."
        )

    st.markdown("##### 8-Scenario Disturbance Injector")
    injection_cols = st.columns(4)
    with injection_cols[0]:
        injection_type = cast(
            InjectionType,
            str(
                st.selectbox(
                    "Disturbance Scenario Injector",
                    options=list(INJECTION_TYPES),
                    format_func=lambda item: INJECTION_LABELS.get(item, item),
                    key="home_injection_type",
                )
            ),
        )
    with injection_cols[1]:
        injection_target = str(
            st.text_input(
                "Target Asset (optional)",
                value="",
                key="home_injection_target",
            )
        )
    with injection_cols[2]:
        injection_severity = float(
            st.number_input(
                "Severity (0.1 - 3.0)",
                min_value=0.1,
                max_value=3.0,
                value=1.0,
                step=0.1,
                key="home_injection_severity",
            )
        )
    with injection_cols[3]:
        injection_notes = str(
            st.text_input(
                "Injection Notes",
                value="",
                key="home_injection_notes",
            )
        )
    inject_option_cols = st.columns(2)
    fault_choice: Literal["SLG", "LL", "THREE_PHASE"] = "SLG"
    renewable_choice: Literal["CLOUD_DROP", "SURGE"] = "CLOUD_DROP"
    if injection_type == "FEEDER_FAULT":
        with inject_option_cols[0]:
            fault_choice = cast(
                Literal["SLG", "LL", "THREE_PHASE"],
                str(
                    st.selectbox(
                        "Short-Circuit Fault Type",
                        options=["SLG", "LL", "THREE_PHASE"],
                        key="home_injection_fault_type",
                    )
                ),
            )
    elif injection_type == "RENEWABLE_FLUCTUATION":
        with inject_option_cols[0]:
            renewable_choice = cast(
                Literal["CLOUD_DROP", "SURGE"],
                str(
                    st.selectbox(
                        "Renewable Fluctuation Mode",
                        options=["CLOUD_DROP", "SURGE"],
                        key="home_injection_renewable_mode",
                    )
                ),
            )
    with inject_option_cols[1]:
        if st.button(
            "Inject Scenario",
            key="home_inject_button",
            type="primary",
        ):
            try:
                response = client.inject_scenario_disturbance(
                    injection_type=injection_type,
                    target_asset=injection_target.strip() or None,
                    severity=injection_severity,
                    notes=injection_notes,
                    fault_type=fault_choice,
                    renewable_mode=renewable_choice,
                )
                st.session_state["last_injection_response"] = response.model_dump(
                    mode="json"
                )
                st.rerun()
            except Exception as exc:
                st.error(f"Scenario injection failed: {exc}")
    last_injection = st.session_state.get("last_injection_response")
    if isinstance(last_injection, dict):
        modules = ", ".join(
            str(item) for item in last_injection.get("responding_modules", [])
        )
        st.success(
            f"Injection {last_injection.get('injection_type')} executed at step "
            f"{last_injection.get('step')} — responding modules: {modules or 'none'}"
        )
        resp_cols = st.columns(4)
        with resp_cols[0]:
            st.metric(
                "Updated Health Score",
                f"{float(last_injection.get('updated_health_score', 0.0)):.1f}",
            )
        with resp_cols[1]:
            st.metric(
                "New Alerts",
                str(last_injection.get("new_alert_count", 0)),
            )
        with resp_cols[2]:
            st.metric(
                "Telemetry Source",
                str(last_injection.get("telemetry_source", "")),
            )
        with resp_cols[3]:
            st.metric(
                "Safety Locks",
                "HITL / Audit-Only",
                "auto_disconnect=False",
            )
        directive_list = last_injection.get("responding_directives", [])
        if directive_list:
            st.caption(
                "Cross-module directives fired: "
                + ", ".join(str(item) for item in directive_list)
            )
        details = last_injection.get("details")
        if isinstance(details, dict) and details:
            st.dataframe(
                [
                    {"field": key, "value": str(value)}
                    for key, value in sorted(details.items())
                ],
                width="stretch",
                hide_index=True,
                key="home_injection_response_details",
            )
    if simulation_state.active_injections:
        st.markdown("##### Active Disturbance Injections")
        st.dataframe(
            [
                {
                    "injection_type": item.injection_type,
                    "target_asset": item.target_asset or "",
                    "severity": item.severity,
                    "started_step": item.started_step,
                    "responding_modules": ", ".join(item.responding_modules),
                    "reversible": item.reversible,
                    "requires_operator_approval": item.requires_operator_approval,
                    "auto_disconnect": item.auto_disconnect,
                }
                for item in simulation_state.active_injections
            ],
            width="stretch",
            hide_index=True,
            key="home_active_injections_table",
        )

    st.markdown("#### Analytical Report Download Center (Unified + M1-M5)")
    st.caption(
        "One-click browser downloads of live simulated engineering reports in "
        "CSV, JSON, PDF 1.4 and PNG chart formats."
    )
    _render_report_download_center(
        client,
        key_prefix="home_report",
        token=report_token,
        scope=None,
    )


def _render_unified_overview_tab(client: DashboardClient) -> None:
    """Executive Unified Operations Overview: composite health + closed-loop trace."""
    try:
        overview = client.get_unified_overview()
        decisions = client.get_unified_decisions(limit=200)
    except Exception as exc:
        st.error(f"Failed to fetch unified platform overview: {exc}")
        return

    st.subheader("Unified Operations Overview — Cross-Module Closed-Loop Intelligence")
    st.caption(
        f"Feeder {overview.feeder_id or 'n/a'} | scenario "
        f"{overview.scenario_id or 'n/a'} | step {overview.step} | "
        f"integration_mode={overview.integration_mode} | "
        f"proprietary_sdk_used: {overview.proprietary_sdk_used}"
    )
    st.markdown(
        "**Executive Safety Guardrails:** Software-Only Digital Twin | "
        "Human-in-the-Loop FLISR | Audit-Only NTL | Generic Open-API Ecrio Emulation"
    )

    kpi_columns = st.columns(5)
    with kpi_columns[0]:
        st.metric(
            "Platform Health Score (0-100)",
            f"{overview.platform_health_score:.1f}",
            overview.platform_status,
        )
    with kpi_columns[1]:
        st.metric(
            "ONNX Plugins Verified",
            f"{overview.registered_onnx_plugins}/8",
            "SHA-256 verified",
        )
    with kpi_columns[2]:
        st.metric(
            "Edge Connectivity",
            "ONLINE" if overview.cloud_connected else "OFFLINE",
            f"{overview.offline_wal_pending} WAL pending",
        )
    with kpi_columns[3]:
        st.metric(
            "Cross-Module Directives",
            str(overview.total_cross_module_directives),
            f"{len(overview.active_feedback_loops)} active loops",
        )
    with kpi_columns[4]:
        invariants_ok = all(
            overview.safety_invariants.get(key, False) is expected
            for key, expected in (
                ("software_only", True),
                ("human_in_the_loop_flisr", True),
                ("audit_only_ntl", True),
                ("proprietary_sdk_used", False),
            )
        )
        st.metric(
            "Safety Invariants",
            "ENFORCED" if invariants_ok else "REVIEW",
            "software-only · HITL · audit-only",
        )

    summaries = overview.module_summaries
    m1 = summaries.get("M1", {})
    m2 = summaries.get("M2", {})
    m3 = summaries.get("M3", {})
    m4 = summaries.get("M4", {})
    m5 = summaries.get("M5", {})
    st.markdown("#### 5-Module Unified Status Grid")
    module_columns = st.columns(5)
    with module_columns[0]:
        st.metric(
            "M1 Fleet Health Index",
            f"{_summary_float(m1, 'fleet_mean_health_index', 100.0):.1f} / 100",
            f"min {_summary_float(m1, 'fleet_min_health_index', 100.0):.1f} · "
            f"LoL {_summary_float(m1, 'max_cumulative_lol_pct'):.3f}% · "
            f"at-risk {_summary_int(m1, 'assets_at_risk_count')}",
        )
        st.caption(
            f"Worst risk {_summary_text(m1, 'worst_risk_level', 'NORMAL')} | "
            f"hot-spot {_summary_float(m1, 'worst_hot_spot_c'):.1f} C"
        )
    with module_columns[1]:
        st.metric(
            "M2 FLISR Incidents",
            str(_summary_int(m2, "flisr_incidents_total")),
            f"SAIDI saved {_summary_float(m2, 'saidi_minutes_saved'):.1f} min",
        )
        st.caption(
            f"Fault: {_summary_text(m2, 'fault_type', 'NONE')} | restored "
            f"{_summary_float(m2, 'restored_kw'):.1f}/"
            f"{_summary_float(m2, 'unserved_kw'):.1f} kW | "
            f"requires_operator_approval="
            f"{str(_summary_bool(m2, 'requires_operator_approval', True)).lower()}"
        )
    with module_columns[2]:
        st.metric(
            "M3 ToU Savings",
            f"${_summary_float(m3, 'cumulative_savings_usd'):.2f}",
            f"EFC {_summary_float(m3, 'bess_efc_cumulative'):.3f} · "
            f"autonomy {'OFFLINE' if _summary_bool(m3, 'offline_autonomy_active') else 'ONLINE'}",
        )
        st.caption(
            f"Condition {_summary_text(m3, 'operating_condition')} | "
            f"obligation_met={str(_summary_bool(m3, 'energy_obligation_met', True)).lower()} | "
            f"MILP {_summary_float(m3, 'milp_solve_ms'):.2f} ms"
        )
    with module_columns[3]:
        rmse_value = m4.get("voltage_rmse_pu")
        rmse_text = (
            f"{float(rmse_value):.5f}"
            if isinstance(rmse_value, (int, float))
            and not isinstance(rmse_value, bool)
            else "N/A"
        )
        st.metric(
            "M4 WLS Observability",
            f"{_summary_float(m4, 'direct_observability_pct'):.1f}%",
            f"RMSE {rmse_text} p.u.",
        )
        st.caption(
            f"Anomaly {_summary_text(m4, 'anomaly_mode', 'NORMAL_STATE')} | "
            f"chi2_passed={str(_summary_bool(m4, 'chi_square_passed', True)).lower()} | "
            f"max_lnr {_summary_float(m4, 'max_lnr'):.2f} | topology_consistent="
            f"{str(_summary_bool(m4, 'topology_consistent', True)).lower()}"
        )
    with module_columns[4]:
        st.metric(
            "M5 AT&C vs Suspected NTL",
            f"{_summary_float(m5, 'atc_loss_pct'):.2f}%",
            f"NTL {_summary_float(m5, 'suspected_ntl_pct'):.2f}% · "
            f"open cases {_summary_int(m5, 'open_audit_cases')}",
        )
        st.caption(
            f"Billing eff {_summary_float(m5, 'billing_efficiency_pct'):.2f}% | "
            f"residual {_summary_float(m5, 'residual_unaccounted_kwh'):.1f} kWh | "
            f"auto_disconnect={str(_summary_bool(m5, 'auto_disconnect', False)).lower()}"
        )

    st.markdown("#### Cross-Module Intelligence Fusion Panel")
    st.caption(
        f"Active feedback loops: "
        f"{', '.join(overview.active_feedback_loops) or 'none yet'} | "
        f"integration_mode=GENERIC_OPEN_API_EMULATION | proprietary_sdk_used: False"
    )
    st.plotly_chart(
        build_unified_cross_module_loop_figure(decisions.loop_counts),
        width="stretch",
        key="unified_cross_module_loop_figure",
    )
    filter_columns = st.columns(2)
    loop_options = ["ALL", *CROSS_MODULE_LOOP_CODES]
    with filter_columns[0]:
        selected_loop = str(
            st.selectbox(
                "Filter loop_code",
                options=loop_options,
                key="unified_loop_filter",
            )
        )
    with filter_columns[1]:
        selected_source = str(
            st.selectbox(
                "Filter source_module",
                options=["ALL", "M1", "M2", "M3", "M4", "M5"],
                key="unified_source_filter",
            )
        )
    try:
        filtered = client.get_unified_decisions(
            loop_code=None if selected_loop == "ALL" else selected_loop,
            source_module=selected_source,
            limit=200,
        )
    except Exception as exc:
        st.error(f"Failed to filter unified decision traces: {exc}")
        filtered = decisions
    trace_rows = [
        {
            "source -> target": f"{item.source_module} -> {item.target_module}",
            "loop_code": item.loop_code,
            "trigger_signal": item.trigger_signal,
            "action_taken": item.action_taken,
            "quantified_impact": item.quantified_impact,
            "ecrio_channel": item.ecrio_channel,
            "requires_human_approval": item.requires_human_approval,
            "auto_disconnect": item.auto_disconnect,
            "step": item.step,
        }
        for item in filtered.decisions
    ]
    if trace_rows:
        st.dataframe(trace_rows, width="stretch", hide_index=True)
    else:
        st.info(
            "No cross-module decisions match the current filter; run a scenario "
            "to populate the closed-loop trace."
        )


def _render_topology_tab(
    client: DashboardClient,
    trace: ScenarioTracePayload | None,
    selected_step: int,
    selected_trace: ScenarioStepTrace | None,
    report_token: str = "",
) -> None:
    """Upgraded Module 4 grid monitoring, observability and audit tab."""
    try:
        grid_state = client.get_grid_state()
        observability = client.get_grid_observability()
    except Exception as exc:
        st.error(f"Failed to fetch grid monitoring state: {exc}")
        return

    st.subheader("Intelligent Distribution Grid Monitoring & Three-Phase State Estimation (M4)")
    st.caption(
        f"Feeder {grid_state.feeder_id or 'n/a'} | step {grid_state.step} | "
        "integration_mode=GENERIC_OPEN_API_EMULATION | "
        f"proprietary_sdk_used: {grid_state.proprietary_sdk_used}"
    )
    kpi_columns = st.columns(6)
    with kpi_columns[0]:
        st.metric(
            "Direct Observability (%)",
            f"{grid_state.observability_summary.direct_observability_pct:.1f}",
            f"{grid_state.observability_summary.direct_sensor_buses} direct / "
            f"{grid_state.observability_summary.pseudo_estimated_buses} pseudo",
        )
    with kpi_columns[1]:
        rmse_text = (
            f"{grid_state.wls_metrics.rmse_pu:.5f}"
            if grid_state.wls_metrics.rmse_pu is not None
            else "N/A"
        )
        st.metric(
            "WLS Solve Time & RMSE (p.u.)",
            f"{grid_state.wls_metrics.solve_time_ms:.2f} ms",
            f"RMSE {rmse_text}",
        )
    with kpi_columns[2]:
        st.metric(
            "Voltage Violations (Total / Unmetered Caught)",
            f"{grid_state.voltage_summary.total_voltage_violations} / "
            f"{grid_state.voltage_summary.unmetered_voltage_violations_caught}",
            f"V {grid_state.voltage_summary.v_min_pu:.4f}-"
            f"{grid_state.voltage_summary.v_max_pu:.4f} p.u.",
        )
    with kpi_columns[3]:
        max_vuf = (
            grid_state.top_unbalanced_buses[0].vuf_pct
            if grid_state.top_unbalanced_buses
            else 0.0
        )
        st.metric(
            "Max Phase Unbalance (VUF %)",
            f"{max_vuf:.2f}%",
            f"chi2 J {grid_state.wls_metrics.chi_square_j:.2f}",
        )
    with kpi_columns[4]:
        st.metric(
            "Reverse Power Flow Branches",
            str(len(grid_state.reverse_power_flow_branches)),
            "threshold > 5.0 kW",
        )
    with kpi_columns[5]:
        st.metric(
            "7th ONNX Anomaly Status",
            grid_state.anomaly_classification.mode,
            f"{grid_state.anomaly_classification.confidence * 100.0:.1f}% "
            f"({grid_state.anomaly_classification.plugin_id})",
        )
    st.caption(
        f"WLS converged={grid_state.wls_metrics.converged} | "
        f"chi_square_passed={grid_state.wls_metrics.chi_square_passed} | "
        f"max_lnr={grid_state.wls_metrics.max_lnr:.2f} | "
        f"topology_consistent={grid_state.topology_consistent}"
    )

    st.plotly_chart(
        build_grid_bus_voltage_figure(observability),
        width="stretch",
        key="grid_bus_voltage_figure",
    )
    if trace is not None and selected_trace is not None:
        highlighted = tuple(
            step.split(" ", 1)[-1]
            for step in selected_trace.flisr_switching_steps
        )
        st.plotly_chart(
            build_feeder_topology_figure(
                trace.topology_edges,
                selected_trace.bus_voltages_pu,
                highlighted_switches=highlighted,
            ),
            width="stretch",
            key="topology_figure",
        )
    else:
        st.info(
            "Run a scenario to populate the live topology map; observability "
            "and audit diagnostics remain available."
        )

    st.subheader("Constraint & Hotspot Tables")
    hotspot_col, reverse_col = st.columns(2)
    with hotspot_col:
        st.markdown("#### Phase Unbalance Hotspots (Top 3-Phase Buses)")
        if grid_state.top_unbalanced_buses:
            st.dataframe(
                [
                    {
                        "rank": item.rank,
                        "bus_id": item.bus_id,
                        "vuf_pct": round(item.vuf_pct, 3),
                        "v2_v1_ratio": round(item.v2_v1_ratio, 5),
                        "severity": item.severity,
                        "exceeds_warning": item.exceeds_warning,
                        "exceeds_critical": item.exceeds_critical,
                    }
                    for item in grid_state.top_unbalanced_buses
                ],
                width="stretch",
                hide_index=True,
                key="grid_unbalance_table",
            )
        else:
            st.info("No three-phase bus unbalance ranking available yet.")
    with reverse_col:
        st.markdown("#### Reverse Power Flow Branches")
        if grid_state.reverse_power_flow_branches:
            st.dataframe(
                [
                    {
                        "branch_name": item.branch_name,
                        "from_bus": item.from_bus,
                        "to_bus": item.to_bus,
                        "p_reverse_kw": round(item.p_reverse_kw, 2),
                        "local_voltage_rise_pu": round(
                            item.local_voltage_rise_pu, 4
                        ),
                    }
                    for item in grid_state.reverse_power_flow_branches
                ],
                width="stretch",
                hide_index=True,
                key="grid_reverse_flow_table",
            )
        else:
            st.info("No reverse active power flow branches above 5 kW.")
    st.markdown("#### Emerging Thermal / Loading Constraints")
    if grid_state.emerging_constraints:
        st.dataframe(
            [
                {
                    "element_id": item.element_id,
                    "element_type": item.element_type,
                    "loading_pct": round(item.loading_pct, 2),
                    "status": item.status,
                    "rated_value": round(item.rated_value, 2),
                    "measured_value": round(item.measured_value, 2),
                    "phase": item.phase,
                }
                for item in grid_state.emerging_constraints
            ],
            width="stretch",
            hide_index=True,
            key="grid_constraint_table",
        )
    else:
        st.info("No emerging thermal or loading constraints flagged.")

    st.subheader("Bad-Data Localization & Switch Topology Consistency")
    if grid_state.bad_data_candidates:
        st.dataframe(
            [
                {
                    "bus_id": item.bus_id,
                    "phase": item.phase,
                    "sensor_source": item.sensor_source,
                    "measured_pu": round(item.measured_pu, 5),
                    "estimated_pu": round(item.estimated_pu, 5),
                    "normalized_residual": round(item.normalized_residual, 3),
                    "is_bad_data": item.is_bad_data,
                }
                for item in grid_state.bad_data_candidates[:10]
            ],
            width="stretch",
            hide_index=True,
            key="grid_bad_data_table",
        )
    else:
        st.info("No bad-data residual candidates recorded.")
    if grid_state.topology_consistent:
        st.success(
            "Topology consistent: True — no unreported switch-state mismatch."
        )
    else:
        st.warning("Topology consistent: False — mismatch candidates detected.")
        st.dataframe(
            [
                {
                    "switch_id": item.switch_id,
                    "from_bus": item.from_bus,
                    "to_bus": item.to_bus,
                    "assumed_state": item.assumed_state,
                    "inferred_state": item.inferred_state,
                    "delta_v_pu": round(item.delta_v_pu, 4),
                    "confidence": round(item.confidence, 3),
                    "evidence": item.evidence,
                }
                for item in grid_state.topology_candidates
            ],
            width="stretch",
            hide_index=True,
            key="grid_topology_candidates_table",
        )
    if grid_state.ecrio_alerts:
        st.markdown("#### Ecrio Monitoring Alerts (iota-e / iota-dm)")
        for alert in grid_state.ecrio_alerts:
            st.warning(
                f"[{alert.interface_tag} | {alert.severity.value}] "
                f"{alert.condition}: {alert.summary} — {alert.recommended_action}"
            )

    st.subheader("Interactive Topology & Bad-Data Audit (Read-Only)")
    st.caption(
        "Each audit runs WLS + LNR + TopologyConsistencyChecker + the 7th ONNX "
        "grid_anomaly_detector on an isolated snapshot; no .dss files or live "
        "pipeline state are modified."
    )
    control_cols = st.columns(4)
    with control_cols[0]:
        audit_mode = str(
            st.selectbox(
                "Audit Mode",
                options=[
                    "LIVE_CHECK",
                    "INJECT_SENSOR_BIAS",
                    "INJECT_SWITCH_MISMATCH",
                ],
                key="grid_audit_mode",
            )
        )
    with control_cols[1]:
        audit_target_bus = str(
            st.text_input(
                "Target Bus (optional)", value="", key="grid_audit_target_bus"
            )
        )
    with control_cols[2]:
        audit_target_switch = str(
            st.text_input(
                "Target Switch (optional)",
                value="",
                key="grid_audit_target_switch",
            )
        )
    with control_cols[3]:
        audit_bias = float(
            st.number_input(
                "Bias (p.u.)",
                min_value=-0.25,
                max_value=0.25,
                value=0.10,
                step=0.01,
                key="grid_audit_bias_pu",
            )
        )
    audit_result: TopologyAuditResponse | None = None
    if st.button("Run Topology Audit", key="run_grid_topology_audit"):
        try:
            audit_result = client.run_topology_audit(
                mode=audit_mode,
                target_bus=audit_target_bus.strip() or None,
                bias_pu=audit_bias,
                target_switch=audit_target_switch.strip() or None,
            )
            st.success(
                f"Audit {audit_result.audit_mode} completed: "
                f"anomaly={audit_result.anomaly_mode} "
                f"({audit_result.anomaly_confidence * 100.0:.1f}%)"
            )
        except Exception as exc:
            st.error(f"Topology audit failed: {exc}")
    if audit_result is not None:
        result_cols = st.columns(4)
        with result_cols[0]:
            st.metric(
                "Anomaly Mode",
                audit_result.anomaly_mode,
                f"{audit_result.anomaly_confidence * 100.0:.1f}% confidence",
            )
        with result_cols[1]:
            st.metric(
                "Chi-Square Passed",
                str(audit_result.chi_square_passed),
                f"J={audit_result.chi_square_j:.2f}",
            )
        with result_cols[2]:
            st.metric("Max LNR", f"{audit_result.max_lnr:.2f}")
        with result_cols[3]:
            st.metric(
                "Topology Consistent", str(audit_result.topology_consistent)
            )
        st.info(f"Recommended action: {audit_result.recommended_action}")
        st.caption(
            f"Ecrio alert payload: tag={audit_result.ecrio_alert_payload.interface_tag} "
            f"severity={audit_result.ecrio_alert_payload.severity.value} "
            f"condition={audit_result.ecrio_alert_payload.condition} "
            f"proprietary_sdk_used={audit_result.ecrio_alert_payload.proprietary_sdk_used}"
        )
        if audit_result.bad_data_candidates:
            st.dataframe(
                [
                    {
                        "bus_id": item.bus_id,
                        "phase": item.phase,
                        "sensor_source": item.sensor_source,
                        "normalized_residual": round(item.normalized_residual, 3),
                        "is_bad_data": item.is_bad_data,
                    }
                    for item in audit_result.bad_data_candidates[:10]
                ],
                width="stretch",
                hide_index=True,
                key="grid_audit_bad_data_table",
            )
        if audit_result.topology_candidates:
            st.dataframe(
                [
                    {
                        "switch_id": item.switch_id,
                        "assumed_state": item.assumed_state,
                        "inferred_state": item.inferred_state,
                        "delta_v_pu": round(item.delta_v_pu, 4),
                        "confidence": round(item.confidence, 3),
                        "evidence": item.evidence,
                    }
                    for item in audit_result.topology_candidates
                ],
                width="stretch",
                hide_index=True,
                key="grid_audit_topology_table",
            )


    _render_report_download_center(
        client,
        key_prefix="module_m4_report",
        token=report_token,
        scope="m4_state_estimation",
    )



def _format_minutes(value: float | None) -> str:
    if value is None:
        return "N/A (>120 min)"
    if value <= 0.0:
        return "0 min"
    return f"{value:.0f} min"


def _render_transformer_tab(
    client: DashboardClient,
    trace: ScenarioTracePayload | None,
    selected_step: int,
    selected_trace: ScenarioStepTrace | None,
    fleet: TransformerFleetSummary | None = None,
    report_token: str = "",
) -> None:
    if trace is None or selected_trace is None:
        st.info("Run a scenario to populate IEEE C57.91 transformer thermal traces.")
        _render_report_download_center(
            client,
            key_prefix="module_m1_report",
            token=report_token,
            scope="m1_transformer",
        )
        return
    st.plotly_chart(
        build_transformer_thermal_figure(trace.steps, selected_step),
        width="stretch",
        key="transformer_thermal_figure",
    )
    pillar1_cols = st.columns(5)
    pillar1_metrics = (
        ("Health Index (0-100)", f"{selected_trace.transformer_health_index:.1f}"),
        ("Fault Mode", selected_trace.transformer_fault_mode),
        ("Cumulative % LoL", f"{selected_trace.transformer_lol_pct:.5f}%"),
        ("3-Phase Unbalance %", f"{selected_trace.transformer_unbalance_pct:.1f}%"),
        (
            "Est. Time to 120 C",
            _format_minutes(selected_trace.transformer_minutes_to_120c),
        ),
    )
    for column, (label, value) in zip(pillar1_cols, pillar1_metrics, strict=True):
        with column:
            st.metric(label, value)
    cols = st.columns(5)
    metrics = (
        ("Top-Oil (C)", f"{selected_trace.transformer_top_oil_c:.1f}"),
        ("Hot-Spot (C)", f"{selected_trace.transformer_hot_spot_c:.1f}"),
        ("F_AA Aging Factor", f"{selected_trace.transformer_aging_faa:.3f}"),
        ("Risk Level", selected_trace.transformer_risk_level),
        ("Headroom (kVA)", f"{selected_trace.transformer_headroom_kva:.1f}"),
    )
    for column, (label, value) in zip(cols, metrics, strict=True):
        with column:
            st.metric(label, value)

    st.subheader("Transformer Fleet Health Matrix")
    if fleet is not None and fleet.assets:
        st.caption(
            f"Feeder {fleet.feeder_id or 'n/a'} | {fleet.total_assets} assets | "
            f"Min HI {fleet.fleet_min_health_index:.1f} | "
            f"Mean HI {fleet.fleet_mean_health_index:.1f} | "
            f"At risk {fleet.assets_at_risk_count} | ranked worst-first"
        )
        fleet_rows = [
            {
                "Rank": rank,
                "Asset": asset.asset_id,
                "Health Index": round(asset.health_index, 1),
                "Band": asset.health_band,
                "Fault Mode": asset.fault_mode.value,
                "F_EQA": round(asset.equivalent_aging_feqa, 3),
                "% LoL": round(asset.cumulative_lol_pct, 5),
                "Unbalance %": round(asset.phase_unbalance_pct, 2),
                "Time to 120C (min)": (
                    round(asset.estimated_minutes_to_120c, 1)
                    if asset.estimated_minutes_to_120c is not None
                    else "N/A"
                ),
                "Headroom (kVA)": round(asset.recommended_headroom_kva, 1),
            }
            for rank, asset in enumerate(
                sorted(fleet.assets, key=lambda item: (item.health_index, item.asset_id)),
                start=1,
            )
        ]
        st.dataframe(fleet_rows, width="stretch", hide_index=True)
    else:
        st.info("Run a scenario to populate the ranked transformer fleet health matrix.")


    _render_report_download_center(
        client,
        key_prefix="module_m1_report",
        token=report_token,
        scope="m1_transformer",
    )



def _render_flisr_tab(
    client: DashboardClient,
    selected_trace: ScenarioStepTrace | None,
    selected_step: int,
    incidents: list[FlisrIncidentRecord],
    report_token: str = "",
) -> None:
    del selected_step
    st.warning(FLISR_APPROVAL_NOTICE)
    if selected_trace is None and not incidents:
        st.info("Run a scenario to populate Module 2 fault detection and FLISR plans.")
        _render_report_download_center(
            client,
            key_prefix="module_m2_report",
            token=report_token,
            scope="m2_fault_flisr",
        )
        return
    if selected_trace is not None:
        if selected_trace.flisr_fault_detected:
            st.error(
                f"Active fault detected: {selected_trace.flisr_fault_type or 'UNKNOWN'} "
                f"on {selected_trace.flisr_suspected_section or 'unknown section'}"
            )
        else:
            st.info("No active fault detected at the selected step.")
        cols = st.columns(4)
        with cols[0]:
            st.metric("Unserved (kW)", f"{selected_trace.flisr_unserved_kw:.1f}")
        with cols[1]:
            st.metric("Restored (kW)", f"{selected_trace.flisr_restored_kw:.1f}")
        with cols[2]:
            st.metric(
                "Radiality Verified",
                "YES" if selected_trace.flisr_radiality_verified else "NO",
            )
        with cols[3]:
            st.metric(
                "OpenDSS Power-Flow Verified",
                "YES" if selected_trace.flisr_powerflow_verified else "NO",
            )
        if selected_trace.flisr_switching_steps:
            switching_rows = [
                {"order": order, "switching_action": action}
                for order, action in enumerate(
                    selected_trace.flisr_switching_steps, start=1
                )
            ]
            st.dataframe(switching_rows, width="stretch", hide_index=True)
        else:
            st.info("No switching sequence required at the selected step.")

    if not incidents:
        st.info("No persisted FLISR incidents available yet.")
        st.caption("Safety lock: " + FLISR_APPROVAL_NOTICE)
        _render_report_download_center(
            client,
            key_prefix="module_m2_report",
            token=report_token,
            scope="m2_fault_flisr",
        )
        return

    options = [incident.incident_id for incident in incidents]
    by_id = {incident.incident_id: incident for incident in incidents}
    matching_id: str | None = None
    if selected_trace is not None and selected_trace.flisr_fault_detected:
        matching = next(
            (
                incident
                for incident in incidents
                if incident.plan.suspected_section
                == selected_trace.flisr_suspected_section
                and incident.plan.fault_type.value
                == selected_trace.flisr_fault_type
            ),
            None,
        )
        if matching is not None:
            matching_id = matching.incident_id
    if st.session_state.get("flisr_incident_select") not in options:
        st.session_state["flisr_incident_select"] = matching_id or options[0]
    selected_incident_id = str(
        st.selectbox(
            "FLISR Incident",
            options=options,
            format_func=lambda incident_id: (
                f"{by_id[incident_id].plan.fault_type.value} | "
                f"{by_id[incident_id].plan.suspected_section or 'n/a'} | "
                f"{by_id[incident_id].status.value} | "
                f"step {by_id[incident_id].detected_step}"
            ),
            key="flisr_incident_select",
        )
    )
    incident = by_id[selected_incident_id]
    plan = incident.plan
    incident_cols = st.columns(5)
    with incident_cols[0]:
        st.metric("Incident ID", selected_incident_id[:12])
    with incident_cols[1]:
        st.metric("Incident Status", incident.status.value)
    with incident_cols[2]:
        st.metric(
            "Switching Authorized",
            "YES" if incident.switching_authorized else "NO",
        )
    with incident_cols[3]:
        st.metric("Detected Step", str(incident.detected_step))
    with incident_cols[4]:
        st.metric("Operator", incident.operator_id or "unassigned")

    st.subheader("Probable Faulted Line Segments (Top 3)")
    if plan.candidate_fault_locations:
        st.dataframe(
            [
                {
                    "Rank": rank,
                    "Line Segment": location.line_name,
                    "From Bus": location.from_bus,
                    "To Bus": location.to_bus,
                    "Zone": location.zone_id,
                    "Confidence": round(location.confidence, 3),
                    "Surge Ratio": round(location.surge_ratio, 2),
                    "Evidence": location.evidence,
                }
                for rank, location in enumerate(
                    plan.candidate_fault_locations, start=1
                )
            ],
            width="stretch",
            hide_index=True,
        )
    else:
        st.info("No probable faulted line segments recorded for this incident.")

    st.subheader("Customer & Critical-Load Impact")
    customer = plan.customer_impact
    if customer is not None:
        customer_cols = st.columns(6)
        customer_metrics = (
            ("Affected Customers", str(customer.affected_customers)),
            ("Restored Customers", str(customer.restored_customers)),
            ("Isolated Customers", str(customer.isolated_customers)),
            (
                "Critical Loads Restored",
                f"{customer.critical_loads_restored}/"
                f"{customer.critical_loads_affected}",
            ),
            (
                "Modeled SAIDI Saved (min)",
                f"{customer.estimated_saidi_minutes_saved:.2f}",
            ),
            (
                "Manual vs FLISR Assumption (min)",
                f"{customer.manual_restoration_assumed_min:.0f} vs "
                f"{customer.flisr_switching_assumed_min:.0f}",
            ),
        )
        for column, (label, value) in zip(
            customer_cols, customer_metrics, strict=True
        ):
            with column:
                st.metric(label, value)
        st.caption(
            "Modeled utility-standard SAIDI estimate: restored_customers * "
            "(manual_restoration_assumed_min - flisr_switching_assumed_min) / "
            "total_feeder_customers; transparent simulation assumption, not a "
            "guaranteed field SAIDI reduction."
        )
    else:
        st.info("No customer impact census recorded for this incident.")

    st.subheader("Candidate Tie-Switch Comparison Table")
    if plan.candidate_plans_evaluated:
        st.dataframe(
            [
                {
                    "Tie Switch": item.tie_switch_name,
                    "From Bus": item.from_bus,
                    "To Bus": item.to_bus,
                    "Isolation Passed": item.isolation_passed,
                    "Radiality Passed": item.radiality_passed,
                    "OpenDSS PF Passed": item.powerflow_passed,
                    "Vmin (p.u.)": (
                        round(item.min_voltage_pu, 4)
                        if item.min_voltage_pu is not None
                        else None
                    ),
                    "Vmax (p.u.)": (
                        round(item.max_voltage_pu, 4)
                        if item.max_voltage_pu is not None
                        else None
                    ),
                    "Max Loading %": (
                        round(item.max_loading_pct, 2)
                        if item.max_loading_pct is not None
                        else None
                    ),
                    "Restored kW": round(item.restored_kw, 1),
                    "Switching Steps": item.switching_steps_count,
                    "Selected": item.selected,
                    "Rejection Reason": item.rejection_reason or "",
                }
                for item in plan.candidate_plans_evaluated
            ],
            width="stretch",
            hide_index=True,
        )
    else:
        st.info("No candidate tie-switch evaluations recorded for this incident.")

    st.subheader("Protection-System Safety Pre-Check")
    protection = plan.protection_safety
    if protection is not None:
        passed = int(
            sum(
                (
                    protection.fault_zone_fully_isolated,
                    protection.open_before_close_ordered,
                    protection.radiality_tree_verified,
                    protection.opendss_limits_verified,
                )
            )
        )
        protection_cols = st.columns(4)
        checks = (
            (
                "Fault Zone Fully Isolated",
                protection.fault_zone_fully_isolated,
            ),
            (
                "OPEN-before-CLOSE Ordered",
                protection.open_before_close_ordered,
            ),
            (
                "Radiality Tree Verified",
                protection.radiality_tree_verified,
            ),
            (
                "OpenDSS Limits Verified",
                protection.opendss_limits_verified,
            ),
        )
        for column, (label, passed_check) in zip(
            protection_cols, checks, strict=True
        ):
            with column:
                st.metric(label, "PASS" if passed_check else "FAIL")
        if protection.all_checks_passed:
            st.success(f"Protection safety pre-check {passed}/4 PASSED")
        else:
            st.error(f"Protection safety pre-check {passed}/4 PASSED")
        if protection.notes:
            st.caption(" | ".join(protection.notes))
    else:
        st.info("No protection safety pre-check recorded for this incident.")

    st.subheader("FLISR Incident Approval Panel")
    st.warning(FLISR_APPROVAL_NOTICE)
    st.caption(
        "Explicit operator approval records authorization for simulated switching "
        "and an MCPTT CONTROL_ROOM -> FIELD_CREW transcript; the platform never "
        "auto-executes breaker or tie operations."
    )
    operator_id = str(
        st.text_input("Operator ID", value="op-rajesh", key="flisr_operator_id")
    )
    operator_notes = str(
        st.text_input("Operator Notes", value="", key="flisr_operator_notes")
    )
    approve_col, reject_col, resolve_col = st.columns(3)
    with approve_col:
        if st.button(
            "Approve Switching Plan", key="flisr_approve_button", type="primary"
        ):
            try:
                updated = client.approve_flisr_incident(
                    selected_incident_id, operator_id, operator_notes
                )
                st.success(
                    f"Incident {updated.incident_id[:12]} approved "
                    f"({updated.status.value}); switching_authorized="
                    f"{updated.switching_authorized}"
                )
            except Exception as exc:
                st.error(f"Approve failed: {exc}")
    with reject_col:
        if st.button("Reject (Manual Hold)", key="flisr_reject_button"):
            try:
                updated = client.reject_flisr_incident(
                    selected_incident_id, operator_id, operator_notes
                )
                st.success(
                    f"Incident {updated.incident_id[:12]} rejected "
                    f"({updated.status.value}); manual hold active"
                )
            except Exception as exc:
                st.error(f"Reject failed: {exc}")
    with resolve_col:
        if st.button("Mark Resolved", key="flisr_resolve_button"):
            try:
                updated = client.resolve_flisr_incident(
                    selected_incident_id, operator_id, operator_notes
                )
                st.success(
                    f"Incident {updated.incident_id[:12]} resolved "
                    f"({updated.status.value})"
                )
            except Exception as exc:
                st.error(f"Resolve failed: {exc}")
    st.caption("Safety lock: " + FLISR_APPROVAL_NOTICE)


    _render_report_download_center(
        client,
        key_prefix="module_m2_report",
        token=report_token,
        scope="m2_fault_flisr",
    )



def _render_ems_tab(
    client: DashboardClient,
    trace: ScenarioTracePayload | None,
    selected_step: int,
    selected_trace: ScenarioStepTrace | None,
    report_token: str = "",
) -> None:
    """Upgraded Module 3 renewable microgrid EMS, autonomy and schedule tab."""
    try:
        status = client.get_microgrid_status()
        schedule = client.get_microgrid_schedule()
    except Exception as exc:
        st.error(f"Failed to fetch microgrid EMS state: {exc}")
        return

    st.subheader("Renewable Microgrid EMS & Local Edge Autonomy")
    st.caption(
        f"Feeder {status.feeder_id or 'n/a'} | step {status.sim_step} | "
        f"condition {status.operating_condition} | "
        f"forecast plugin {status.forecast_plugin_id} | "
        f"proprietary_sdk_used: {status.proprietary_sdk_used}"
    )

    kpi_columns = st.columns(6)
    with kpi_columns[0]:
        st.metric(
            "Solar + Wind Output (kW)",
            f"{status.pv_dispatched_kw + status.wind_dispatched_kw:.1f}",
            f"available {status.pv_available_kw + status.wind_available_kw:.1f}",
        )
    with kpi_columns[1]:
        st.metric(
            "BESS SoC & Cumulative EFC",
            f"{status.bess_soc_pct:.1f}%",
            f"{status.bess_efc_cumulative:.4f} EFC",
        )
    with kpi_columns[2]:
        st.metric(
            "Flexible Load Shifted (kW)",
            f"{status.flexible_load_shifted_kw:.1f}",
            f"scheduled {status.flexible_load_kw:.1f} kW",
        )
    with kpi_columns[3]:
        st.metric(
            "ToU Cost Savings ($)",
            f"{status.cumulative_savings_usd:.2f}",
            f"net cost ${status.cumulative_cost_usd:.2f}",
        )
    with kpi_columns[4]:
        st.metric(
            "Renewable Self-Consumption (%)",
            f"{status.renewable_self_consumption_pct:.1f}",
            f"curtailment {status.total_curtailment_kwh:.2f} kWh",
        )
    with kpi_columns[5]:
        st.metric(
            "Edge Mode",
            "CLOUD_SYNCED" if status.cloud_connected else "LOCAL_EDGE_AUTONOMOUS",
            f"SoC floor {status.bess_soc_min_effective_pct:.1f}%",
        )

    st.plotly_chart(
        build_microgrid_dispatch_figure(schedule, status),
        width="stretch",
        key="microgrid_dispatch_figure",
    )
    st.plotly_chart(
        build_microgrid_forecast_figure(schedule),
        width="stretch",
        key="microgrid_forecast_figure",
    )
    st.subheader("4-Hour ONNX Forecast & Planned Schedule")
    st.caption(
        f"solver={schedule.solver_status} | MILP {schedule.milp_solve_ms:.3f} ms | "
        f"plugin={schedule.forecast_plugin_id} | "
        f"integration_mode={schedule.integration_mode}"
    )
    if schedule.steps:
        st.dataframe(
            [
                {
                    "step_offset": step.step_offset,
                    "pv_forecast_kw": round(step.pv_forecast_kw, 2),
                    "wind_forecast_kw": round(step.wind_forecast_kw, 2),
                    "load_forecast_kw": round(step.load_forecast_kw, 2),
                    "bess_power_kw": round(step.bess_power_kw, 2),
                    "projected_soc_pct": round(step.projected_soc_pct, 2),
                    "flexible_load_kw": round(step.flexible_load_kw, 2),
                    "projected_grid_import_kw": round(
                        step.projected_grid_import_kw, 2
                    ),
                    "tou_tariff_usd_per_kwh": round(
                        step.tou_tariff_usd_per_kwh, 4
                    ),
                }
                for step in schedule.steps
            ],
            width="stretch",
            hide_index=True,
            key="microgrid_schedule_table",
        )

    st.subheader("Battery Health & Constraint Audit")
    constraints = schedule.constraints_verified
    violations = sum(
        1
        for ok in (
            constraints.soc_bounds_ok,
            constraints.inverter_limits_ok,
            constraints.flex_energy_obligation_ok,
            constraints.no_simultaneous_charge_discharge,
        )
        if not ok
    )
    battery_cols = st.columns(4)
    with battery_cols[0]:
        st.metric("Cumulative EFC", f"{status.bess_efc_cumulative:.4f}")
    with battery_cols[1]:
        st.metric(
            "Effective SoC Floor (%)", f"{status.bess_soc_min_effective_pct:.1f}"
        )
    with battery_cols[2]:
        st.metric("Constraint Violations", f"{violations} constraint violations")
    with battery_cols[3]:
        st.metric(
            "Energy Obligation",
            "MET" if constraints.flex_energy_obligation_ok else "VIOLATED",
        )
    st.caption(
        f"soc_bounds_ok={constraints.soc_bounds_ok} | "
        f"inverter_limits_ok={constraints.inverter_limits_ok} | "
        f"flex_energy_obligation_ok={constraints.flex_energy_obligation_ok} | "
        f"no_simultaneous_charge_discharge="
        f"{constraints.no_simultaneous_charge_discharge}"
    )
    st.plotly_chart(
        build_microgrid_soc_figure(schedule, status),
        width="stretch",
        key="microgrid_soc_figure",
    )

    st.subheader("Abnormal Operating Conditions & Ecrio Operational Recommendations")
    if status.active_conditions:
        st.caption("Active condition badges: " + " | ".join(status.active_conditions))
    if status.operating_condition != "NORMAL_GRID_CONNECTED":
        st.warning(f"Abnormal condition: {status.operating_condition}")
    else:
        st.success(f"Operating condition: {status.operating_condition}")
    for recommendation in status.active_recommendations:
        st.markdown(f"- {recommendation}")
    if not status.active_recommendations:
        st.info("No active microgrid operational advisories.")
    st.caption(
        f"Offline SQLite WAL advisories: {status.pending_offline_advisories} pending / "
        f"{status.synced_offline_advisories} synced | wind_enabled={status.wind_enabled}"
    )

    st.subheader("Edge Autonomy Control & Operational Recommendations")
    operator_id = str(
        st.text_input(
            "Microgrid Operator ID", value="op-rajesh", key="microgrid_operator_id"
        )
    )
    control_cols = st.columns(3)
    with control_cols[0]:
        toggle_label = (
            "Cut WAN Link (Local Edge Autonomy)"
            if status.cloud_connected
            else "Restore WAN Link (Cloud Sync)"
        )
        if st.button(toggle_label, key="microgrid_mode_toggle_button"):
            try:
                updated = client.set_microgrid_mode(
                    cloud_connected=not status.cloud_connected,
                    operator_id=operator_id,
                    reason="dashboard_operator_toggle",
                    wind_enabled=status.wind_enabled,
                )
                st.success(
                    f"Edge mode updated: cloud_connected={updated.cloud_connected} "
                    f"offline_autonomy_active={updated.offline_autonomy_active} "
                    f"condition={updated.operating_condition}"
                )
                st.rerun()
            except Exception as exc:
                st.error(f"Microgrid mode update failed: {exc}")
    with control_cols[1]:
        wind_label = (
            "Disable Microgrid Wind Mode"
            if status.wind_enabled
            else "Enable Microgrid Wind Mode"
        )
        if st.button(wind_label, key="microgrid_wind_toggle_button"):
            try:
                updated = client.set_microgrid_mode(
                    cloud_connected=status.cloud_connected,
                    operator_id=operator_id,
                    reason="dashboard_wind_toggle",
                    wind_enabled=not status.wind_enabled,
                )
                st.success(
                    f"Microgrid wind mode: wind_enabled={updated.wind_enabled}"
                )
                st.rerun()
            except Exception as exc:
                st.error(f"Microgrid wind mode update failed: {exc}")
    with control_cols[2]:
        if st.button("Refresh Microgrid Status", key="microgrid_refresh_button"):
            st.rerun()

    if trace is not None and selected_trace is not None:
        st.plotly_chart(
            build_ems_dispatch_figure(trace.steps, selected_step),
            width="stretch",
            key="ems_dispatch_figure",
        )
        legacy_cols = st.columns(5)
        with legacy_cols[0]:
            st.metric("BESS Net kW", f"{selected_trace.ems_bess_net_kw:.1f}")
        with legacy_cols[1]:
            st.metric(
                "BESS Mean SoC (%)", f"{selected_trace.ems_bess_mean_soc_pct:.1f}"
            )
        with legacy_cols[2]:
            st.metric(
                "Flex Load Shed (kW)",
                f"{selected_trace.ems_flexible_load_shed_kw:.1f}",
            )
        with legacy_cols[3]:
            st.metric(
                "Curtailment (kWh)", f"{selected_trace.ems_curtailment_kwh:.2f}"
            )
        with legacy_cols[4]:
            st.metric(
                "EMS Permitted",
                "YES"
                if selected_trace.ems_dispatch_permitted
                else "NO (FLISR conflict)",
            )
        plan = trace.last_dispatch_plan
        if plan is not None and plan.predicted_load_kw and plan.predicted_pv_kw:
            st.caption(
                f"4-hour forecast preview ({plan.horizon_steps} steps): "
                f"step-0 predicted load {plan.predicted_load_kw[0]:.1f} kW, "
                f"predicted PV {plan.predicted_pv_kw[0]:.1f} kW, "
                f"expected peak reduction {plan.expected_peak_reduction_pct:.2f}%"
            )
    elif trace is None or selected_trace is None:
        st.info(
            "Run a scenario to populate Module 3 historical dispatch and SoC traces."
        )


    _render_report_download_center(
        client,
        key_prefix="module_m3_report",
        token=report_token,
        scope="m3_microgrid",
    )



def _render_ntl_tab(
    client: DashboardClient,
    trace: ScenarioTracePayload | None,
    report_token: str = "",
) -> None:
    """Upgraded Module 5 energy accounting, AT&C/NTL separation and cases."""
    st.error(f"{NTL_AUDIT_NOTICE} \u2014 AUTO-DISCONNECT: DISABLED (AUDIT ONLY)")
    try:
        accounting = client.get_ntl_accounting()
        all_cases = client.list_ntl_cases(limit=200)
    except Exception as exc:
        st.error(f"Failed to fetch Module 5 energy accounting: {exc}")
        accounting = None
        all_cases = None

    if accounting is not None:
        waterfall = accounting.waterfall
        summary = all_cases.summary if all_cases is not None else None
        st.subheader(
            "Energy Accounting & NTL \u2014 Theft, Metering & Billing Separation (M5)"
        )
        st.caption(
            f"Feeder {accounting.feeder_id or 'n/a'} | step {accounting.step} | "
            f"integration_mode={accounting.integration_mode} | "
            f"proprietary_sdk_used: {accounting.proprietary_sdk_used} | "
            "AT&C losses are separated from suspected NTL theft."
        )
        kpi_columns = st.columns(6)
        with kpi_columns[0]:
            st.metric(
                "Energy Supplied vs Metered (kWh)",
                f"{waterfall.energy_supplied_kwh:.1f}",
                f"metered {waterfall.energy_metered_kwh:.1f} kWh",
            )
        with kpi_columns[1]:
            st.metric(
                "Technical Loss (%)",
                f"{waterfall.technical_loss_pct:.2f}%",
                f"{waterfall.technical_loss_kwh:.1f} kWh (OpenDSS physics)",
            )
        with kpi_columns[2]:
            st.metric(
                "AT&C Loss (%) vs Suspected NTL (%)",
                f"{waterfall.atc_loss_pct:.2f}%",
                f"Suspected NTL {waterfall.suspected_ntl_pct:.2f}%",
            )
        with kpi_columns[3]:
            st.metric(
                "Estimated Revenue-at-Risk ($)",
                f"${waterfall.estimated_revenue_at_risk_usd:.2f}",
                f"tariff ${waterfall.tariff_usd_per_kwh:.2f}/kWh",
            )
        with kpi_columns[4]:
            st.metric(
                "Open Investigation Cases",
                str(summary.open_cases if summary is not None else 0),
                (
                    f"{(summary.total_cases if summary is not None else 0)} total | "
                    f"{(summary.dispatched_cases if summary is not None else 0)} "
                    "dispatched | "
                    f"{(summary.closed_cases if summary is not None else 0)} closed"
                ),
            )
        with kpi_columns[5]:
            st.metric(
                "Collection Efficiency (%)",
                f"{waterfall.collection_efficiency_pct:.1f}%",
                f"billing eff {waterfall.billing_efficiency_pct:.2f}%",
            )
        st.plotly_chart(
            build_ntl_accounting_waterfall_figure(waterfall),
            width="stretch",
            key="ntl_accounting_waterfall_figure",
        )
        st.plotly_chart(
            build_ntl_dt_zone_residual_figure(accounting.dt_zones),
            width="stretch",
            key="ntl_dt_zone_residual_figure",
        )
        if accounting.dt_zones:
            ranked_zones = sorted(
                accounting.dt_zones,
                key=lambda zone: -zone.residual_unaccounted_kwh,
            )[:12]
            st.dataframe(
                [
                    {
                        "zone_id": zone.zone_id,
                        "upstream_transformer": zone.upstream_transformer_id,
                        "meters": ", ".join(zone.meter_ids),
                        "supplied_kwh": round(zone.energy_supplied_kwh, 2),
                        "metered_kwh": round(zone.energy_metered_kwh, 2),
                        "technical_loss_kwh": round(zone.technical_loss_kwh, 2),
                        "residual_kwh": round(zone.residual_unaccounted_kwh, 2),
                        "attributed_ntl_kwh": round(
                            zone.attributed_suspected_ntl_kwh, 2
                        ),
                        "attributed_drift_kwh": round(
                            zone.attributed_meter_drift_kwh, 2
                        ),
                        "suspected_ntl_pct": round(zone.suspected_ntl_pct, 2),
                        "revenue_at_risk_usd": round(
                            zone.estimated_revenue_at_risk_usd, 2
                        ),
                    }
                    for zone in ranked_zones
                ],
                width="stretch",
                hide_index=True,
            )

    if trace is not None and trace.ntl_audit is not None:
        audit = trace.ntl_audit
        st.markdown("#### Legacy NTL Audit & Suspicious Account Detail")
        legacy_cols = st.columns(3)
        with legacy_cols[0]:
            st.metric(
                "Unexplained NTL Residual (kWh)",
                f"{audit.unexplained_residual_kwh:.2f}",
            )
        with legacy_cols[1]:
            st.metric("Unexplained Loss (%)", f"{audit.unexplained_loss_pct:.3f}")
        with legacy_cols[2]:
            st.metric("Suspicious Accounts", str(len(audit.suspicious_accounts)))
        st.plotly_chart(
            build_ntl_suspicious_accounts_figure(audit),
            width="stretch",
            key="ntl_accounts_figure",
        )
        if audit.suspicious_accounts:
            st.dataframe(
                [
                    {
                        "meter_id": account.meter_id,
                        "bus_id": account.bus_id,
                        "classification": account.classification.value,
                        "root_cause_class": account.root_cause_class.value,
                        "recommended_team": account.recommended_team.value,
                        "priority_score": round(account.priority_score, 2),
                        "anomaly_score": round(account.anomaly_score, 4),
                        "attributed_kwh": round(account.attributed_kwh, 2),
                        "estimated_missing_kwh": round(
                            account.estimated_missing_kwh, 2
                        ),
                        "audit_action": account.recommended_audit_action,
                    }
                    for account in audit.suspicious_accounts
                ],
                width="stretch",
                hide_index=True,
            )
        else:
            st.info("No suspicious accounts flagged in the latest energy-balance window.")
        st.caption("Legacy residual waterfall chart retained for audit continuity.")
        st.plotly_chart(
            build_ntl_energy_balance_figure(audit),
            width="stretch",
            key="ntl_energy_balance_figure",
        )

    st.subheader("Prioritized Investigation Queue & Field-Crew Dispatch Panel")
    st.caption(
        "Four-way attribution routes NTL theft to Revenue Protection, meter "
        "drift to Metering Lab and billing gaps to Billing Audit. "
        "AUTO-DISCONNECT: DISABLED (AUDIT ONLY) \u2014 no remote consumer disconnect."
    )
    filter_columns = st.columns(2)
    with filter_columns[0]:
        root_cause_filter = str(
            st.selectbox(
                "Root Cause Filter",
                options=[
                    "ALL",
                    "SUSPECTED_NTL_THEFT",
                    "METER_DRIFT",
                    "COMMERCIAL_BILLING_DISCREPANCY",
                ],
                key="ntl_root_cause_filter",
            )
        )
    with filter_columns[1]:
        status_filter = str(
            st.selectbox(
                "Case Status Filter",
                options=[
                    "ALL",
                    "OPEN_FOR_INVESTIGATION",
                    "DISPATCHED_TO_FIELD",
                    "CLOSED",
                ],
                key="ntl_status_filter",
            )
        )
    try:
        filtered = client.list_ntl_cases(
            root_cause=root_cause_filter,
            status=status_filter,
            limit=200,
        )
    except Exception as exc:
        st.error(f"Failed to fetch NTL inspection cases: {exc}")
        filtered = None
    if filtered is not None:
        if not filtered.cases:
            st.info("No NTL inspection cases match the current filter.")
        else:
            st.dataframe(
                [
                    {
                        "case_id": case.case_id,
                        "meter_id": case.meter_id,
                        "dt_zone_id": case.dt_zone_id,
                        "root_cause_class": case.root_cause_class.value,
                        "priority_score": round(case.priority_score, 2),
                        "attributed_kwh": round(case.attributed_kwh, 2),
                        "revenue_at_risk_usd": round(
                            case.estimated_revenue_at_risk_usd, 2
                        ),
                        "recommended_team": case.recommended_team.value,
                        "status": case.status.value,
                        "auto_disconnect": case.auto_disconnect,
                    }
                    for case in filtered.cases
                ],
                width="stretch",
                hide_index=True,
            )
            case_ids = [case.case_id for case in filtered.cases]
            by_case = {case.case_id: case for case in filtered.cases}
            if (
                "ntl_case_select" in st.session_state
                and st.session_state.get("ntl_case_select") not in by_case
            ):
                del st.session_state["ntl_case_select"]
            selected_case_id = str(
                st.selectbox(
                    "Select NTL Inspection Case",
                    options=case_ids,
                    format_func=lambda case_id: (
                        f"{by_case[case_id].meter_id} | "
                        f"{by_case[case_id].root_cause_class.value} | "
                        f"{by_case[case_id].status.value} | "
                        f"priority {by_case[case_id].priority_score:.1f}"
                    ),
                    key="ntl_case_select",
                )
            )
            selected_case = by_case[selected_case_id]
            st.markdown(
                f"**Case** `{selected_case.case_id}` | **Meter** "
                f"`{selected_case.meter_id}` | **Zone** `{selected_case.dt_zone_id}` | "
                f"**Root cause** `{selected_case.root_cause_class.value}` | "
                f"**Team** `{selected_case.recommended_team.value}` | **Status** "
                f"`{selected_case.status.value}`"
            )
            st.caption(
                f"auto_disconnect={selected_case.auto_disconnect} | "
                f"plugin_id={selected_case.plugin_id} | "
                f"action: {selected_case.recommended_action}"
            )
            st.dataframe(
                [
                    {
                        "class": class_name,
                        "probability": round(probability, 4),
                    }
                    for class_name, probability in (
                        selected_case.class_probabilities.items()
                    )
                ],
                width="stretch",
                hide_index=True,
            )
            dispatch_cols = st.columns(3)
            with dispatch_cols[0]:
                dispatcher_id = str(
                    st.text_input(
                        "Dispatcher ID",
                        value="op-dispatch",
                        key="ntl_dispatcher_id",
                    )
                )
            with dispatch_cols[1]:
                crew_id = str(
                    st.text_input(
                        "Field Crew ID",
                        value="crew-7",
                        key="ntl_crew_id",
                    )
                )
            with dispatch_cols[2]:
                dispatch_notes = str(
                    st.text_input(
                        "Dispatch Notes",
                        value="",
                        key="ntl_dispatch_notes",
                    )
                )
            if st.button(
                "Dispatch Field Crew", key="ntl_dispatch_button", type="primary"
            ):
                try:
                    dispatched = client.dispatch_ntl_case(
                        selected_case.case_id,
                        dispatcher_id,
                        crew_id,
                        dispatch_notes,
                    )
                    st.success(
                        f"Case {dispatched.case_id} dispatched: "
                        f"status={dispatched.status.value}; "
                        f"transcript[{dispatched.transcript.channel_type}]="
                        f"{dispatched.transcript.message_text}"
                    )
                except Exception as exc:
                    st.error(f"Dispatch failed: {exc}")
            close_cols = st.columns(3)
            with close_cols[0]:
                inspector_id = str(
                    st.text_input(
                        "Inspector ID",
                        value="inspector-1",
                        key="ntl_inspector_id",
                    )
                )
            with close_cols[1]:
                outcome = str(
                    st.selectbox(
                        "Field Outcome",
                        options=[
                            "CONFIRMED_THEFT",
                            "CONFIRMED_METER_FAULT",
                            "CONFIRMED_BILLING_ERROR",
                            "CLEARED_NO_ISSUE",
                        ],
                        key="ntl_close_outcome",
                    )
                )
            with close_cols[2]:
                close_notes = str(
                    st.text_input(
                        "Closure Notes",
                        value="",
                        key="ntl_close_notes",
                    )
                )
            if st.button("Close Inspection Case", key="ntl_close_button"):
                try:
                    closed = client.close_ntl_case(
                        selected_case.case_id,
                        inspector_id,
                        outcome,
                        close_notes,
                    )
                    st.success(
                        f"Case {closed.case_id} closed: status={closed.status.value}; "
                        f"transcript[{closed.transcript.channel_type}]="
                        f"{closed.transcript.message_text}"
                    )
                except Exception as exc:
                    st.error(f"Close failed: {exc}")
            try:
                case_transcripts = client.list_escalations(
                    alert_id=selected_case.case_id, limit=50
                )
            except Exception as exc:
                st.error(f"Failed to fetch field-crew transcripts: {exc}")
                case_transcripts = []
            if case_transcripts:
                st.markdown("#### Live MCPTT Field-Worker Transcripts")
                st.dataframe(
                    [
                        {
                            "timestamp_utc": item.timestamp_utc.isoformat(),
                            "sender_role": item.sender_role,
                            "recipient_roles": ", ".join(item.recipient_roles),
                            "channel_type": item.channel_type,
                            "delivery_status": item.delivery_status,
                            "auto_disconnect": item.auto_disconnect,
                            "message_text": item.message_text,
                        }
                        for item in case_transcripts
                    ],
                    width="stretch",
                    hide_index=True,
                )
            else:
                st.info(
                    "No field-crew MCPTT transcripts recorded for this case yet."
                )
    st.caption("Safety lock: " + NTL_AUDIT_NOTICE)

    _render_report_download_center(
        client,
        key_prefix="module_m5_report",
        token=report_token,
        scope="m5_ntl_accounting",
    )



def _render_field_console_tab(
    client: DashboardClient,
    plugins: list[PluginRegistryEntry],
    alerts: list[EcrioAlertEnvelope],
    escalations: list[McpttEscalationTranscript],
    connectivity: ConnectivityStatusResponse | None,
) -> None:
    st.subheader("iota-e ONNX Plugin Registry")
    plugin_rows = [
        {
            "plugin_name": plugin.plugin_name,
            "version": plugin.model_version,
            "sha256": plugin.sha256_checksum[:12],
            "checksum_verified": plugin.checksum_verified,
            "p50_ms": round(plugin.p50_latency_ms, 4),
            "p95_ms": round(plugin.p95_latency_ms, 4),
            "max_ms": round(plugin.max_latency_ms, 4),
            "errors": plugin.error_count,
        }
        for plugin in plugins
    ]
    if plugin_rows:
        st.dataframe(plugin_rows, width="stretch", hide_index=True)
    else:
        st.info("No ONNX plugins registered.")

    st.subheader("Alert Inbox & Field Workflow")
    filter_col, selector_col = st.columns([1, 2])
    with filter_col:
        alert_filter = str(
            st.selectbox(
                "Alert Severity Filter",
                options=["All", "CRITICAL", "HIGH", "WARNING"],
                key="alert_filter",
            )
        )
    filtered_alerts = (
        list(alerts)
        if alert_filter == "All"
        else [alert for alert in alerts if alert.severity.value == alert_filter]
    )
    if not filtered_alerts:
        st.info("No alerts match the current filter.")
    else:
        by_id = {alert.alert_id: alert for alert in filtered_alerts}
        if (
            "alert_selector" in st.session_state
            and st.session_state.get("alert_selector") not in by_id
        ):
            del st.session_state["alert_selector"]
        with selector_col:
            selected_alert_id = str(
                st.selectbox(
                    "Select Alert",
                    options=list(by_id),
                    format_func=lambda alert_id: (
                        f"{by_id[alert_id].severity.value} | "
                        f"{by_id[alert_id].source_module.value} | "
                        f"{by_id[alert_id].asset_id} | {alert_id[:8]}"
                    ),
                    key="alert_selector",
                )
            )
        selected_alert = by_id[selected_alert_id]
        st.dataframe(
            [
                {
                    "alert_id": alert.alert_id,
                    "severity": alert.severity.value,
                    "source_module": alert.source_module.value,
                    "asset_id": alert.asset_id,
                    "sync_status": alert.sync_status.value,
                    "summary": alert.summary,
                }
                for alert in filtered_alerts
            ],
            width="stretch",
            hide_index=True,
        )
        mobile_col, glass_col = st.columns(2)
        with mobile_col:
            st.markdown("#### iota-dm Mobile Alert Card")
            mobile = client.get_mobile_card(selected_alert.alert_id)
            st.markdown(f"**{mobile.mobile_card.headline}**")
            st.caption(
                f"Severity: {mobile.severity.value} | Status: {mobile.sync_status.value} "
                f"| Talkgroup: {mobile.mcptt_talkgroup} | "
                f"proprietary_sdk_used: {mobile.proprietary_sdk_used}"
            )
            st.write(mobile.summary)
            if mobile.mobile_card.key_metrics:
                st.json(mobile.mobile_card.key_metrics)
            st.markdown("**Inspection checklist**")
            for item in mobile.mobile_card.inspection_checklist:
                st.markdown(f"- {item}")
        with glass_col:
            st.markdown("#### iota-dg Smart-Glass HUD Overlay")
            glass = client.get_glass_overlay(selected_alert.alert_id)
            st.markdown(f"**{glass.hud_banner}**")
            if SAFETY_APPROVAL_LOCK in glass.safety_lock_notice:
                st.error(glass.safety_lock_notice)
            elif "AUTO-DISCONNECT DISABLED" in glass.safety_lock_notice:
                st.warning(glass.safety_lock_notice)
            else:
                st.info(glass.safety_lock_notice)
            st.caption(
                f"interface_profile: {glass.interface_profile} | "
                f"proprietary_sdk_used: {glass.proprietary_sdk_used}"
            )
            for step in glass.glass_steps:
                st.markdown(f"{step.step_number}. {step.short_instruction}")
                if step.safety_warning:
                    st.error(step.safety_warning)

        operator_id = str(
            st.text_input("Operator ID", value="op-rajesh", key="operator_id")
        )
        operator_notes = str(
            st.text_input("Operator Notes", value="", key="operator_notes")
        )
        action_ack, action_resolve = st.columns(2)
        with action_ack:
            if st.button("Acknowledge Alert", key="ack_alert"):
                try:
                    updated = client.acknowledge_alert(
                        selected_alert.alert_id, operator_id, operator_notes
                    )
                    st.success(
                        f"Alert {updated.alert_id} acknowledged "
                        f"({updated.sync_status.value})"
                    )
                except Exception as exc:
                    st.error(f"Acknowledge failed: {exc}")
        with action_resolve:
            if st.button("Resolve Alert", key="resolve_alert"):
                try:
                    updated = client.resolve_alert(
                        selected_alert.alert_id, operator_id, operator_notes
                    )
                    st.success(
                        f"Alert {updated.alert_id} resolved "
                        f"({updated.sync_status.value})"
                    )
                except Exception as exc:
                    st.error(f"Resolve failed: {exc}")

    st.subheader("MCPTT Escalation Transcripts")
    if escalations:
        st.dataframe(
            [
                {
                    "escalation_id": item.escalation_id[:12],
                    "alert_id": item.alert_id[:12],
                    "sender_role": item.sender_role,
                    "recipient_roles": ", ".join(item.recipient_roles),
                    "channel_type": item.channel_type,
                    "talkgroup_id": item.talkgroup_id,
                    "delivery_status": item.delivery_status,
                    "auto_disconnect": item.auto_disconnect,
                    "message": item.message_text,
                }
                for item in escalations
            ],
            width="stretch",
            hide_index=True,
        )
    else:
        st.info("No MCPTT escalation transcripts recorded yet.")

    st.subheader("Connectivity Audit Trail")
    if connectivity is not None and connectivity.audit_trail:
        st.dataframe(
            [
                {
                    "timestamp_utc": entry.timestamp_utc.isoformat(),
                    "previous_mode": entry.previous_mode.value,
                    "new_mode": entry.new_mode.value,
                    "pending_queue_depth": entry.pending_queue_depth,
                    "reason": entry.reason,
                }
                for entry in connectivity.audit_trail
            ],
            width="stretch",
            hide_index=True,
        )
    else:
        st.info("No connectivity transitions recorded yet.")


def render_app(client: DashboardClient) -> None:
    """Render the complete GRIDMIND operations & field console for a client."""
    try:
        initial_heartbeat = client.get_heartbeat()
    except Exception as exc:
        st.error(f"GRIDMIND gateway unavailable: {exc}")
        return
    st.title("GRIDMIND \u2014 Distribution Grid Intelligence Platform")
    st.warning(PRODUCT_HOME_BANNER)
    profile = initial_heartbeat.compatibility_profile
    st.markdown(
        f"**Gateway:** `{initial_heartbeat.gateway_id}` | "
        f"**Compatibility:** `{profile.mode}` "
        f"(`proprietary_sdk_used: {profile.proprietary_sdk_used}`) | "
        f"**SQLite Journal:** `{initial_heartbeat.sqlite_journal_mode.upper()}`"
    )
    st.caption(profile.disclaimer)

    with st.sidebar:
        st.header("Operations Controls")
        st.subheader("Scenario Replay")
        selected_scenario = str(
            st.selectbox(
                "Scenario",
                options=list(SCENARIO_OPTIONS),
                format_func=lambda scenario_id: SCENARIO_LABELS.get(
                    str(scenario_id), str(scenario_id)
                ),
                key="scenario_select",
            )
        )
        simulate_outage = bool(
            st.checkbox(
                "Simulate Cloud WAN Outage During Scenario", key="simulate_outage"
            )
        )
        default_disconnect = 6 if selected_scenario == "scenario_b" else 40
        default_reconnect = 18 if selected_scenario == "scenario_b" else 80
        disconnect_step: int | None = None
        reconnect_step: int | None = None
        if simulate_outage:
            disconnect_step = int(
                st.number_input(
                    "disconnect_step",
                    min_value=0,
                    max_value=95,
                    value=default_disconnect,
                    step=1,
                    key="disconnect_step",
                )
            )
            reconnect_step = int(
                st.number_input(
                    "reconnect_step",
                    min_value=1,
                    max_value=95,
                    value=default_reconnect,
                    step=1,
                    key="reconnect_step",
                )
            )
        if st.button("Run Scenario", key="run_scenario", type="primary"):
            try:
                summary = client.run_scenario(
                    selected_scenario,
                    disconnect_step=disconnect_step,
                    reconnect_step=reconnect_step,
                )
                st.session_state["sim_step"] = 0
                st.success(
                    f"Scenario {summary.scenario_id} completed: "
                    f"{summary.steps_executed} steps, "
                    f"{summary.alerts_generated} alerts, "
                    f"{summary.offline_alerts_buffered} buffered offline"
                )
            except Exception as exc:
                st.error(f"Scenario execution failed: {exc}")

        st.subheader("Live Edge Connectivity & Resilience")
        if st.button("Go Offline (Cut Cloud Link)", key="go_offline"):
            try:
                client.set_connectivity(
                    ConnectivityMode.OFFLINE, "operator_console_offline"
                )
            except Exception as exc:
                st.error(f"Offline transition failed: {exc}")
        if st.button("Reconnect & Drain Outbox", key="reconnect_drain"):
            try:
                response = client.set_connectivity(
                    ConnectivityMode.ONLINE, "operator_console_reconnect"
                )
                if response.sync_report is not None:
                    st.session_state["last_sync_report"] = (
                        response.sync_report.model_dump(mode="json")
                    )
            except Exception as exc:
                st.error(f"Reconnect failed: {exc}")
        if st.button("Sync Pending", key="sync_pending"):
            try:
                report = client.sync_outbox()
                st.session_state["last_sync_report"] = report.model_dump(mode="json")
            except Exception as exc:
                st.error(f"Sync failed: {exc}")

        connectivity_sidebar: ConnectivityStatusResponse | None
        try:
            connectivity_sidebar = client.get_connectivity()
            st.markdown(
                f"**Connectivity:** `{connectivity_sidebar.connectivity_mode.value}` | "
                f"**Pending Outbox:** `{connectivity_sidebar.pending_outbox_count}`"
            )
        except Exception as exc:
            connectivity_sidebar = None
            st.error(f"Connectivity status unavailable: {exc}")
        last_sync = st.session_state.get("last_sync_report")
        if isinstance(last_sync, dict):
            st.caption(
                "Last sync: "
                f"attempted={last_sync.get('attempted')} "
                f"synced={last_sync.get('synced')} "
                f"remaining={last_sync.get('remaining_pending')} "
                f"mode={last_sync.get('final_mode')}"
            )

        st.subheader("Step Replay Scrubber")
        sidebar_trace: ScenarioTracePayload | None
        try:
            sidebar_trace = client.get_latest_trace()
        except Exception as exc:
            sidebar_trace = None
            st.error(f"Scenario trace unavailable: {exc}")
        selected_step = 0
        if sidebar_trace is not None and sidebar_trace.steps:
            max_step = len(sidebar_trace.steps) - 1
            current_step = st.session_state.get("sim_step")
            if (
                "sim_step" not in st.session_state
                or not isinstance(current_step, int)
                or current_step < 0
                or current_step > max_step
            ):
                st.session_state["sim_step"] = 0
            selected_step = int(
                st.slider(
                    "sim_step",
                    min_value=0,
                    max_value=max_step,
                    step=1,
                    key="sim_step",
                )
            )
            st.caption(
                f"Trace: {sidebar_trace.scenario_id} | step "
                f"{selected_step} / {max_step}"
            )
        else:
            st.caption("No scenario trace loaded yet.")

    try:
        heartbeat = client.get_heartbeat()
        plugins = client.list_plugins()
        alerts = client.list_alerts(limit=500)
        connectivity = connectivity_sidebar or client.get_connectivity()
        escalations = client.list_escalations(limit=500)
        trace = client.get_latest_trace()
        fleet = client.get_transformer_fleet()
        flisr_incidents = client.list_flisr_incidents(limit=100)
    except Exception as exc:
        st.error(f"Failed to fetch edge gateway state: {exc}")
        return

    try:
        interactive_state = client.get_simulation_state()
        interactive_token = (
            f"{interactive_state.feeder_id}|{interactive_state.scenario_id}|"
            f"{interactive_state.current_step}|"
            f"{interactive_state.latest_health_score}|"
            f"{len(interactive_state.recent_timeline)}|"
            f"{len(interactive_state.active_injections)}"
        )
    except Exception:
        interactive_token = "no-interactive"
    trace_token = (
        f"{trace.scenario_id}|{len(trace.steps)}|{trace.summary.alerts_generated}"
        if trace is not None
        else "no-trace"
    )
    report_token = (
        f"{heartbeat.total_alerts}|{heartbeat.pending_outbox_count}|"
        f"{len(alerts)}|{len(escalations)}|{selected_step}|"
        f"{interactive_token}|{trace_token}"
    )

    if trace is not None and trace.steps:
        selected_step = max(0, min(selected_step, len(trace.steps) - 1))
        selected_trace: ScenarioStepTrace | None = trace.steps[selected_step]
    else:
        selected_trace = None
    pending_approvals = (
        1 if selected_trace is not None and selected_trace.flisr_fault_detected else 0
    )
    if selected_trace is not None:
        composite_risk = f"{selected_trace.composite_risk_score:.1f}"
    elif trace is not None:
        composite_risk = f"{trace.summary.max_composite_risk_score:.1f}"
    else:
        composite_risk = "N/A"

    kpi_columns = st.columns(5)
    with kpi_columns[0]:
        st.metric("Gateway Status", heartbeat.status)
    with kpi_columns[1]:
        st.metric(
            "Connectivity & Outbox",
            connectivity.connectivity_mode.value,
            f"{connectivity.pending_outbox_count} pending",
        )
    with kpi_columns[2]:
        st.metric(f"ONNX Plugins ({len(plugins)})", str(len(plugins)))
    with kpi_columns[3]:
        st.metric("Composite Risk Score", composite_risk)
    with kpi_columns[4]:
        st.metric(
            "Active Alerts / Pending Approvals",
            f"{len(alerts)} / {pending_approvals}",
        )

    (
        tab_home,
        tab_unified,
        tab_topology,
        tab_transformer,
        tab_flisr,
        tab_ems,
        tab_ntl,
        tab_field,
    ) = st.tabs(
        [
            "Home — Digital Twin Command Center",
            "Executive Overview — Unified Platform",
            "Grid Monitoring & State Estimation (M4)",
            "Transformer Health (M1)",
            "Fault & FLISR (M2)",
            "Renewable EMS / Microgrid (M3)",
            "Energy Loss & NTL (M5)",
            "Ecrio Field Console (iota-e/dm/dg)",
        ]
    )
    with tab_home:
        _render_home_command_center_tab(client, report_token)
    with tab_unified:
        _render_unified_overview_tab(client)
        _render_report_download_center(
            client,
            key_prefix="unified_report",
            token=report_token,
            scope="unified",
        )
    with tab_topology:
        _render_topology_tab(client, trace, selected_step, selected_trace, report_token)
    with tab_transformer:
        _render_transformer_tab(
            client, trace, selected_step, selected_trace, fleet, report_token
        )
    with tab_flisr:
        _render_flisr_tab(
            client, selected_trace, selected_step, flisr_incidents, report_token
        )
    with tab_ems:
        _render_ems_tab(client, trace, selected_step, selected_trace, report_token)
    with tab_ntl:
        _render_ntl_tab(client, trace, report_token)
    with tab_field:
        _render_field_console_tab(
            client, plugins, alerts, escalations, connectivity
        )


def main() -> None:
    """Streamlit entrypoint selecting HTTP gateway or embedded adapter mode."""
    st.set_page_config(
        page_title="GRIDMIND Edge AI Distribution Grid Operations Console",
        layout="wide",
    )
    api_url = os.environ.get("GRIDMIND_API_URL", "").strip()
    if api_url:
        client = DashboardClient.from_http(api_url)
        try:
            render_app(client)
        finally:
            client.close()
        return
    db_path = os.environ.get(
        "GRIDMIND_DB_PATH", "data/runtime/gridmind_dashboard.sqlite"
    )
    embedded_client = _get_embedded_client(db_path)
    render_app(embedded_client)


if __name__ == "__main__":
    main()
