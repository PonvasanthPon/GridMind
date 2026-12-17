"""GRIDMIND Unified Operations & Field Console (Streamlit + Plotly).

All displayed metrics come from :class:`~gridmind.dashboard.client.DashboardClient`
(HTTP gateway or embedded in-process adapter); the dashboard never imports
OpenDSS directly.  The console exposes all five coupled distribution modules,
honest generic Ecrio-compatible attribution, safety locks and field workflows.
"""

from __future__ import annotations

import os
from typing import Any

import streamlit as st

from gridmind.dashboard.charts import (
    build_ems_dispatch_figure,
    build_feeder_topology_figure,
    build_microgrid_dispatch_figure,
    build_microgrid_forecast_figure,
    build_microgrid_soc_figure,
    build_ntl_energy_balance_figure,
    build_ntl_suspicious_accounts_figure,
    build_transformer_thermal_figure,
    build_voltage_profile_figure,
)
from gridmind.dashboard.client import DashboardClient
from gridmind.edge_runtime.ecrio_adapter import (
    ConnectivityStatusResponse,
    McpttEscalationTranscript,
    PluginRegistryEntry,
    ScenarioStepTrace,
    ScenarioTracePayload,
)
from gridmind.edge_runtime.offline_store import ConnectivityMode
from gridmind.schemas import (
    EcrioAlertEnvelope,
    FlisrIncidentRecord,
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


@st.cache_resource
def _get_embedded_client(db_path: str) -> DashboardClient:
    from gridmind.edge_runtime.ecrio_adapter import EcrioAdapterService

    adapter = EcrioAdapterService.from_config(db_path=db_path)
    return DashboardClient.from_adapter(adapter)


def _render_topology_tab(
    trace: ScenarioTracePayload | None,
    selected_step: int,
    selected_trace: ScenarioStepTrace | None,
) -> None:
    if trace is None or selected_trace is None:
        st.info("Run a scenario to populate real M4 topology and voltage data.")
        return
    highlighted = tuple(
        step.split(" ", 1)[-1] for step in selected_trace.flisr_switching_steps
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
    st.plotly_chart(
        build_voltage_profile_figure(trace.steps, selected_step),
        width="stretch",
        key="voltage_profile_figure",
    )
    col_rmse, col_obs, col_flags = st.columns(3)
    with col_rmse:
        st.metric("WLS Voltage RMSE (p.u.)", f"{selected_trace.voltage_rmse_pu:.5f}")
    with col_obs:
        st.metric("Observability (%)", f"{selected_trace.observability_pct:.1f}")
    with col_flags:
        st.metric("Bad-Data Flags", str(len(selected_trace.bad_data_flags)))
    if selected_trace.bad_data_flags:
        st.warning(
            "Flagged measurements: " + ", ".join(selected_trace.bad_data_flags)
        )


def _format_minutes(value: float | None) -> str:
    if value is None:
        return "N/A (>120 min)"
    if value <= 0.0:
        return "0 min"
    return f"{value:.0f} min"


def _render_transformer_tab(
    trace: ScenarioTracePayload | None,
    selected_step: int,
    selected_trace: ScenarioStepTrace | None,
    fleet: TransformerFleetSummary | None = None,
) -> None:
    if trace is None or selected_trace is None:
        st.info("Run a scenario to populate IEEE C57.91 transformer thermal traces.")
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


def _render_flisr_tab(
    client: DashboardClient,
    selected_trace: ScenarioStepTrace | None,
    selected_step: int,
    incidents: list[FlisrIncidentRecord],
) -> None:
    del selected_step
    st.warning(FLISR_APPROVAL_NOTICE)
    if selected_trace is None and not incidents:
        st.info("Run a scenario to populate Module 2 fault detection and FLISR plans.")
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


def _render_ems_tab(
    client: DashboardClient,
    trace: ScenarioTracePayload | None,
    selected_step: int,
    selected_trace: ScenarioStepTrace | None,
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


def _render_ntl_tab(trace: ScenarioTracePayload | None) -> None:
    st.error(NTL_AUDIT_NOTICE)
    if trace is None or trace.ntl_audit is None:
        st.info("Run a scenario with Module 5 auditing to populate NTL reconciliation.")
        return
    audit = trace.ntl_audit
    cols = st.columns(3)
    with cols[0]:
        st.metric(
            "Unexplained NTL Residual (kWh)",
            f"{audit.unexplained_residual_kwh:.2f}",
        )
    with cols[1]:
        st.metric("Unexplained Loss (%)", f"{audit.unexplained_loss_pct:.3f}")
    with cols[2]:
        st.metric(
            "Suspicious Accounts",
            str(len(audit.suspicious_accounts)),
        )
    st.plotly_chart(
        build_ntl_energy_balance_figure(audit),
        width="stretch",
        key="ntl_energy_balance_figure",
    )
    st.plotly_chart(
        build_ntl_suspicious_accounts_figure(audit),
        width="stretch",
        key="ntl_accounts_figure",
    )
    if audit.suspicious_accounts:
        rows: list[dict[str, Any]] = [
            {
                "meter_id": account.meter_id,
                "bus_id": account.bus_id,
                "classification": account.classification.value,
                "anomaly_score": round(account.anomaly_score, 4),
                "estimated_missing_kwh": round(account.estimated_missing_kwh, 2),
                "audit_action": account.recommended_audit_action,
            }
            for account in audit.suspicious_accounts
        ]
        st.dataframe(rows, width="stretch", hide_index=True)
    else:
        st.info("No suspicious accounts flagged in the latest energy-balance window.")
    st.caption("Safety lock: " + NTL_AUDIT_NOTICE)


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
    st.title("GRIDMIND \u2014 Edge AI Distribution Grid Operations Console")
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
        tab_topology,
        tab_transformer,
        tab_flisr,
        tab_ems,
        tab_ntl,
        tab_field,
    ) = st.tabs(
        [
            "Topology & Visibility (M4)",
            "Transformer Health (M1)",
            "Fault & FLISR (M2)",
            "Renewable EMS / Microgrid (M3)",
            "Energy Loss & NTL (M5)",
            "Ecrio Field Console (iota-e/dm/dg)",
        ]
    )
    with tab_topology:
        _render_topology_tab(trace, selected_step, selected_trace)
    with tab_transformer:
        _render_transformer_tab(trace, selected_step, selected_trace, fleet)
    with tab_flisr:
        _render_flisr_tab(client, selected_trace, selected_step, flisr_incidents)
    with tab_ems:
        _render_ems_tab(client, trace, selected_step, selected_trace)
    with tab_ntl:
        _render_ntl_tab(trace)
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
