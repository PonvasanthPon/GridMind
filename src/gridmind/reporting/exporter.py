"""Multi-format engineering report exporter (CSV, JSON, PDF 1.4, PNG).

Builds deterministic, metadata-complete engineering reports for the unified
executive view and Modules M1-M5 directly from live GRIDMIND state.  PDF and
PNG generation use zero external browser / Chromium / TeX dependencies: PDF
uses the pure-Python :mod:`gridmind.reporting.pdf_writer`, and PNG charts use
Pillow with deterministic 1200x700 charts.
"""

from __future__ import annotations

import csv
import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from io import StringIO

from gridmind.edge_runtime.ecrio_adapter import (
    GridStateMonitoringResponse,
    MicrogridScheduleResponse,
    MicrogridStatusResponse,
    ScenarioStepTrace,
    ScenarioTracePayload,
)
from gridmind.reporting.pdf_writer import PDFWriter
from gridmind.reporting.png_charts import render_scope_chart
from gridmind.schemas import (
    DigitalTwinTopologySnapshot,
    EcrioAlertEnvelope,
    EnergyAccountingResponse,
    EngineeringReportPayload,
    FlisrIncidentRecord,
    ReportCell,
    ReportFormat,
    ReportScope,
    SimulationTimelineEntry,
    TransformerFleetSummary,
    UnifiedPlatformHealthSnapshot,
)

REPORT_SCOPE_LABELS: dict[ReportScope, str] = {
    "unified": "Unified Executive Platform",
    "m1_transformer": "Module 1 - Transformer Thermal Intelligence",
    "m2_fault_flisr": "Module 2 - Fault Detection & FLISR",
    "m3_microgrid": "Module 3 - Renewable Microgrid EMS",
    "m4_state_estimation": "Module 4 - Grid Monitoring & State Estimation",
    "m5_ntl_accounting": "Module 5 - Energy Accounting & NTL",
}

MEDIA_TYPES: dict[ReportFormat, str] = {
    "csv": "text/csv; charset=utf-8",
    "json": "application/json",
    "pdf": "application/pdf",
    "png": "image/png",
}

_SCOPE_MODULE: dict[ReportScope, str] = {
    "unified": "UNIFIED",
    "m1_transformer": "M1",
    "m2_fault_flisr": "M2",
    "m3_microgrid": "M3",
    "m4_state_estimation": "M4",
    "m5_ntl_accounting": "M5",
}

_SCOPE_ALERT_SOURCE: dict[ReportScope, set[str]] = {
    "unified": {
        "simulation",
        "transformer_intel",
        "fault_flisr",
        "renewable_ems",
        "state_estimation",
        "energy_loss",
        "decision_engine",
    },
    "m1_transformer": {"transformer_intel", "decision_engine"},
    "m2_fault_flisr": {"fault_flisr", "decision_engine"},
    "m3_microgrid": {"renewable_ems", "decision_engine"},
    "m4_state_estimation": {"state_estimation", "decision_engine"},
    "m5_ntl_accounting": {"energy_loss", "decision_engine"},
}


@dataclass(frozen=True)
class ReportSources:
    """Live typed state inputs used to assemble one report payload."""

    unified: UnifiedPlatformHealthSnapshot
    fleet: TransformerFleetSummary | None
    grid_state: GridStateMonitoringResponse
    microgrid_status: MicrogridStatusResponse
    microgrid_schedule: MicrogridScheduleResponse
    accounting: EnergyAccountingResponse
    alerts: Sequence[EcrioAlertEnvelope]
    flisr_incidents: Sequence[FlisrIncidentRecord]
    trace: ScenarioTracePayload | None = None
    topology: DigitalTwinTopologySnapshot | None = None
    history: Sequence[SimulationTimelineEntry] = ()


@dataclass(frozen=True)
class ReportExportResult:
    """Generated report artifact with HTTP-ready metadata."""

    scope: ReportScope
    fmt: ReportFormat
    filename: str
    media_type: str
    content: bytes

    @property
    def byte_size(self) -> int:
        return len(self.content)

    @property
    def sha256_hex(self) -> str:
        return hashlib.sha256(self.content).hexdigest()

    @property
    def content_disposition(self) -> str:
        return f'attachment; filename="{self.filename}"'


def _add_row(rows: list[dict[str, ReportCell]], **fields: ReportCell) -> None:
    rows.append(fields)


def _as_float(value: object, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value)
    return default


def _add_metric(
    metrics: dict[str, float],
    units: dict[str, str],
    name: str,
    value: float,
    unit: str,
) -> None:
    metrics[name] = round(float(value), 6)
    units[name] = unit


def _add_bool_metric(
    metrics: dict[str, float],
    units: dict[str, str],
    name: str,
    value: bool,
) -> None:
    metrics[name] = 1.0 if value else 0.0
    units[name] = "boolean"


def _timeseries_rows(sources: ReportSources) -> list[dict[str, ReportCell]]:
    rows: list[dict[str, ReportCell]] = []
    if sources.trace is not None and sources.trace.steps:
        for step in sources.trace.steps:
            _add_row(
                rows,
                sim_step=int(step.sim_step),
                timestamp_utc=step.timestamp_utc.isoformat(),
                substation_import_kw=round(float(step.substation_import_kw), 4),
                pv_generation_kw=round(float(step.total_pv_kw), 4),
                load_kw=round(float(step.total_load_kw), 4),
                bess_power_kw=round(float(step.ems_bess_net_kw), 4),
                bess_soc_pct=round(float(step.ems_bess_mean_soc_pct), 4),
                voltage_min_pu=round(float(step.voltage_min_pu), 6),
                voltage_max_pu=round(float(step.voltage_max_pu), 6),
                voltage_rmse_pu=round(float(step.voltage_rmse_pu), 6),
                transformer_hot_spot_c=round(float(step.transformer_hot_spot_c), 4),
                transformer_top_oil_c=round(float(step.transformer_top_oil_c), 4),
                transformer_health_index=round(
                    float(step.transformer_health_index), 4
                ),
                transformer_risk_level=step.transformer_risk_level,
                transformer_fault_mode=step.transformer_fault_mode,
                flisr_fault_detected=bool(step.flisr_fault_detected),
                flisr_unserved_kw=round(float(step.flisr_unserved_kw), 4),
                flisr_restored_kw=round(float(step.flisr_restored_kw), 4),
                ems_curtailment_kwh=round(float(step.ems_curtailment_kwh), 4),
                alerts_count=int(step.alerts_emitted_count),
                composite_risk_score=round(float(step.composite_risk_score), 4),
            )
        return rows
    for entry in sources.history:
        _add_row(
            rows,
            sim_step=int(entry.sim_step),
            timestamp_utc=entry.timestamp_utc.isoformat(),
            substation_import_kw=round(float(entry.substation_import_kw), 4),
            pv_generation_kw=round(float(entry.pv_generation_kw), 4),
            wind_generation_kw=round(float(entry.wind_generation_kw), 4),
            load_kw=round(float(entry.load_kw), 4),
            bess_power_kw=round(float(entry.bess_power_kw), 4),
            bess_soc_pct=round(float(entry.bess_soc_pct), 4),
            voltage_min_pu=round(float(entry.voltage_min_pu), 6),
            voltage_max_pu=round(float(entry.voltage_max_pu), 6),
            transformer_hot_spot_c=round(float(entry.transformer_hot_spot_c), 4),
            transformer_top_oil_c=round(float(entry.transformer_top_oil_c), 4),
            transformer_health_index=round(float(entry.transformer_health_index), 4),
            transformer_risk_level=entry.transformer_risk_level,
            transformer_fault_mode=entry.transformer_fault_mode,
            flisr_fault_detected=bool(entry.flisr_fault_detected),
            flisr_unserved_kw=round(float(entry.flisr_unserved_kw), 4),
            flisr_restored_kw=round(float(entry.flisr_restored_kw), 4),
            grid_anomaly_mode=entry.grid_anomaly_mode,
            platform_health_score=round(float(entry.platform_health_score), 4),
            alerts_count=int(entry.alerts_count),
            directives_count=int(entry.directives_count),
            operating_condition=entry.operating_condition,
            estimated_loss_pct=round(float(entry.estimated_loss_pct), 4),
            atc_loss_pct=round(float(entry.atc_loss_pct), 4),
            suspected_ntl_pct=round(float(entry.suspected_ntl_pct), 4),
        )
    return rows


def _last_step_metrics(sources: ReportSources) -> ScenarioStepTrace | None:
    if sources.trace is not None and sources.trace.steps:
        return sources.trace.steps[-1]
    return None


def _last_history_entry(sources: ReportSources) -> SimulationTimelineEntry | None:
    if sources.history:
        return sources.history[-1]
    return None


def _filter_alerts(
    scope: ReportScope, alerts: Sequence[EcrioAlertEnvelope]
) -> list[EcrioAlertEnvelope]:
    allowed = _SCOPE_ALERT_SOURCE.get(scope, set())
    return [
        alert for alert in alerts if str(alert.source_module.value) in allowed
    ]


def _build_unified_payload(sources: ReportSources) -> tuple[
    dict[str, float], dict[str, str], dict[str, str], list[dict[str, ReportCell]]
]:
    metrics: dict[str, float] = {}
    units: dict[str, str] = {}
    text: dict[str, str] = {}
    assets: list[dict[str, ReportCell]] = []
    unified = sources.unified
    _add_metric(metrics, units, "platform_health_score", unified.platform_health_score, "score")
    for module in ("M1", "M2", "M3", "M4", "M5"):
        summary = unified.module_summaries.get(module, {})
        score = _as_float(summary.get("module_score", 0.0), 0.0)
        _add_metric(metrics, units, f"{module.lower()}_module_score", score, "score")
        _add_row(
            assets,
            module=module,
            module_score=round(score, 4),
            platform_health_score=round(float(unified.platform_health_score), 4),
        )
    _add_metric(
        metrics,
        units,
        "total_cross_module_directives",
        float(unified.total_cross_module_directives),
        "count",
    )
    _add_metric(
        metrics,
        units,
        "active_feedback_loops_count",
        float(len(unified.active_feedback_loops)),
        "count",
    )
    _add_metric(
        metrics,
        units,
        "registered_onnx_plugins",
        float(unified.registered_onnx_plugins),
        "count",
    )
    _add_metric(
        metrics, units, "offline_wal_pending", float(unified.offline_wal_pending), "count"
    )
    _add_bool_metric(metrics, units, "cloud_connected", bool(unified.cloud_connected))
    if sources.topology is not None:
        topo = sources.topology
        _add_metric(
            metrics,
            units,
            "monitored_transformers",
            float(topo.monitored_transformers),
            "count",
        )
        _add_metric(metrics, units, "active_anomalies", float(topo.active_anomalies), "count")
        _add_metric(
            metrics,
            units,
            "current_network_loading_pct",
            topo.current_network_loading_pct,
            "%",
        )
        _add_metric(
            metrics, units, "renewable_generation_kw", topo.renewable_generation_kw, "kW"
        )
        _add_metric(metrics, units, "bess_soc_pct", topo.bess_soc_pct, "%")
        _add_metric(metrics, units, "active_faults", float(topo.active_faults), "count")
        _add_metric(
            metrics, units, "estimated_loss_pct", topo.estimated_loss_pct, "%"
        )
        _add_metric(metrics, units, "atc_loss_pct", topo.atc_loss_pct, "%")
        _add_metric(metrics, units, "suspected_ntl_pct", topo.suspected_ntl_pct, "%")
    grid = sources.grid_state
    _add_metric(
        metrics,
        units,
        "direct_observability_pct",
        grid.observability_summary.direct_observability_pct,
        "%",
    )
    _add_metric(metrics, units, "v_min_pu", grid.voltage_summary.v_min_pu, "p.u.")
    _add_metric(metrics, units, "v_max_pu", grid.voltage_summary.v_max_pu, "p.u.")
    _add_metric(
        metrics,
        units,
        "total_alerts",
        float(len(sources.alerts)),
        "count",
    )
    text.update(
        {
            "feeder_id": unified.feeder_id,
            "scenario_id": unified.scenario_id,
            "platform_status": str(unified.platform_status),
            "integration_mode": str(unified.integration_mode),
            "active_feedback_loops": ", ".join(unified.active_feedback_loops) or "none",
            "safety_invariants": ", ".join(
                f"{key}={str(value).lower()}"
                for key, value in sorted(unified.safety_invariants.items())
            ),
        }
    )
    return metrics, units, text, assets


def _build_m1_payload(sources: ReportSources) -> tuple[
    dict[str, float], dict[str, str], dict[str, str], list[dict[str, ReportCell]]
]:
    metrics: dict[str, float] = {}
    units: dict[str, str] = {}
    text: dict[str, str] = {}
    assets: list[dict[str, ReportCell]] = []
    fleet = sources.fleet
    last_step = _last_step_metrics(sources)
    last_history = _last_history_entry(sources)
    if fleet is not None:
        _add_metric(metrics, units, "monitored_transformers", float(fleet.total_assets), "count")
        _add_metric(
            metrics, units, "fleet_min_health_index", fleet.fleet_min_health_index, "score"
        )
        _add_metric(
            metrics, units, "fleet_mean_health_index", fleet.fleet_mean_health_index, "score"
        )
        _add_metric(
            metrics, units, "assets_at_risk_count", float(fleet.assets_at_risk_count), "count"
        )
        worst = sorted(fleet.assets, key=lambda item: item.health_index)
        if worst:
            _add_metric(metrics, units, "worst_hot_spot_c", worst[0].hot_spot_c, "deg C")
            _add_metric(metrics, units, "worst_top_oil_c", worst[0].top_oil_c, "deg C")
            _add_metric(
                metrics,
                units,
                "max_cumulative_lol_pct",
                max(item.cumulative_lol_pct for item in fleet.assets),
                "%",
            )
            text["worst_risk_level"] = str(worst[0].risk_level)
            text["worst_fault_mode"] = str(worst[0].fault_mode)
            text["worst_health_band"] = str(worst[0].health_band)
        for asset in worst:
            _add_row(
                assets,
                asset_id=asset.asset_id,
                health_index=round(float(asset.health_index), 3),
                health_band=str(asset.health_band),
                fault_mode=str(asset.fault_mode),
                risk_level=str(asset.risk_level),
                load_factor_k=round(float(asset.load_factor_k), 4),
                top_oil_c=round(float(asset.top_oil_c), 3),
                hot_spot_c=round(float(asset.hot_spot_c), 3),
                aging_factor_faa=round(float(asset.aging_factor_faa), 4),
                cumulative_lol_pct=round(float(asset.cumulative_lol_pct), 5),
                phase_unbalance_pct=round(float(asset.phase_unbalance_pct), 3),
                recommended_headroom_kva=round(
                    float(asset.recommended_headroom_kva), 3
                ),
                estimated_minutes_to_120c=asset.estimated_minutes_to_120c,
                sensor_trust_guarded=bool(asset.sensor_trust_guarded),
            )
    elif last_step is not None:
        _add_metric(
            metrics, units, "monitored_transformers", 1.0, "count"
        )
        _add_metric(
            metrics, units, "worst_hot_spot_c", last_step.transformer_hot_spot_c, "deg C"
        )
        _add_metric(
            metrics, units, "worst_top_oil_c", last_step.transformer_top_oil_c, "deg C"
        )
        _add_metric(
            metrics,
            units,
            "fleet_min_health_index",
            last_step.transformer_health_index,
            "score",
        )
        text["worst_risk_level"] = last_step.transformer_risk_level
        text["worst_fault_mode"] = last_step.transformer_fault_mode
        _add_row(
            assets,
            asset_id="feeder_worst_transformer",
            health_index=round(float(last_step.transformer_health_index), 3),
            risk_level=last_step.transformer_risk_level,
            fault_mode=last_step.transformer_fault_mode,
            hot_spot_c=round(float(last_step.transformer_hot_spot_c), 3),
            top_oil_c=round(float(last_step.transformer_top_oil_c), 3),
        )
    elif last_history is not None:
        _add_metric(metrics, units, "monitored_transformers", 1.0, "count")
        _add_metric(
            metrics, units, "worst_hot_spot_c", last_history.transformer_hot_spot_c, "deg C"
        )
        _add_metric(
            metrics, units, "fleet_min_health_index", last_history.transformer_health_index, "score"
        )
        text["worst_risk_level"] = last_history.transformer_risk_level
        text["worst_fault_mode"] = last_history.transformer_fault_mode
    else:
        _add_metric(metrics, units, "monitored_transformers", 0.0, "count")
    if sources.topology is not None and "monitored_transformers" not in metrics:
        _add_metric(
            metrics,
            units,
            "monitored_transformers",
            float(sources.topology.monitored_transformers),
            "count",
        )
    return metrics, units, text, assets


def _build_m2_payload(sources: ReportSources) -> tuple[
    dict[str, float], dict[str, str], dict[str, str], list[dict[str, ReportCell]]
]:
    metrics: dict[str, float] = {}
    units: dict[str, str] = {}
    text: dict[str, str] = {}
    assets: list[dict[str, ReportCell]] = []
    incidents = list(sources.flisr_incidents)
    last_step = _last_step_metrics(sources)
    last_history = _last_history_entry(sources)
    _add_metric(metrics, units, "flisr_incidents_total", float(len(incidents)), "count")
    if last_step is not None:
        _add_bool_metric(
            metrics, units, "active_fault_detected", bool(last_step.flisr_fault_detected)
        )
        _add_metric(metrics, units, "unserved_kw", last_step.flisr_unserved_kw, "kW")
        _add_metric(metrics, units, "restored_kw", last_step.flisr_restored_kw, "kW")
        _add_bool_metric(
            metrics, units, "radiality_verified", bool(last_step.flisr_radiality_verified)
        )
        _add_bool_metric(
            metrics,
            units,
            "powerflow_verified",
            bool(last_step.flisr_powerflow_verified),
        )
        text["fault_type"] = last_step.flisr_fault_type or "NONE"
        text["suspected_section"] = last_step.flisr_suspected_section or "none"
    elif last_history is not None:
        _add_bool_metric(
            metrics, units, "active_fault_detected", bool(last_history.flisr_fault_detected)
        )
        _add_metric(metrics, units, "unserved_kw", last_history.flisr_unserved_kw, "kW")
        _add_metric(metrics, units, "restored_kw", last_history.flisr_restored_kw, "kW")
        text["fault_type"] = last_history.flisr_fault_type or "NONE"
        text["suspected_section"] = last_history.flisr_suspected_section or "none"
    else:
        _add_bool_metric(metrics, units, "active_fault_detected", False)
        _add_metric(metrics, units, "unserved_kw", 0.0, "kW")
        _add_metric(metrics, units, "restored_kw", 0.0, "kW")
    if incidents:
        _add_bool_metric(
            metrics,
            units,
            "all_plans_requires_operator_approval",
            all(bool(incident.plan.requires_operator_approval) for incident in incidents),
        )
        restored_values = [
            float(incident.plan.restored_kw) for incident in incidents
        ]
        _add_metric(
            metrics,
            units,
            "max_incident_restored_kw",
            max(restored_values) if restored_values else 0.0,
            "kW",
        )
        radiality_pass = sum(
            1 for incident in incidents if bool(incident.plan.radiality_verified)
        )
        powerflow_pass = sum(
            1 for incident in incidents if bool(incident.plan.powerflow_verified)
        )
        total = max(1, len(incidents))
        _add_metric(
            metrics, units, "radiality_verified_pct", radiality_pass / total * 100.0, "%"
        )
        _add_metric(
            metrics, units, "powerflow_verified_pct", powerflow_pass / total * 100.0, "%"
        )
        for incident in incidents:
            plan = incident.plan
            _add_row(
                assets,
                incident_id=incident.incident_id,
                detected_step=int(incident.detected_step),
                status=str(incident.status.value),
                fault_type=str(plan.fault_type.value),
                suspected_section=plan.suspected_section or "",
                unserved_kw=round(float(plan.unserved_kw), 3),
                restored_kw=round(float(plan.restored_kw), 3),
                radiality_verified=bool(plan.radiality_verified),
                powerflow_verified=bool(plan.powerflow_verified),
                requires_operator_approval=bool(plan.requires_operator_approval),
                switching_steps_count=len(plan.switching_sequence),
                operator_id=incident.operator_id or "",
            )
    else:
        _add_metric(metrics, units, "radiality_verified_pct", 100.0, "%")
        _add_metric(metrics, units, "powerflow_verified_pct", 100.0, "%")
    _add_bool_metric(metrics, units, "requires_operator_approval", True)
    text["safety_lock"] = "OPERATOR APPROVAL REQUIRED - DO NOT AUTO-EXECUTE"
    return metrics, units, text, assets


def _build_m3_payload(sources: ReportSources) -> tuple[
    dict[str, float], dict[str, str], dict[str, str], list[dict[str, ReportCell]]
]:
    metrics: dict[str, float] = {}
    units: dict[str, str] = {}
    text: dict[str, str] = {}
    assets: list[dict[str, ReportCell]] = []
    status = sources.microgrid_status
    schedule = sources.microgrid_schedule
    _add_metric(metrics, units, "pv_available_kw", status.pv_available_kw, "kW")
    _add_metric(metrics, units, "pv_dispatched_kw", status.pv_dispatched_kw, "kW")
    _add_metric(metrics, units, "wind_available_kw", status.wind_available_kw, "kW")
    _add_metric(metrics, units, "wind_dispatched_kw", status.wind_dispatched_kw, "kW")
    _add_metric(metrics, units, "total_load_kw", status.total_load_kw, "kW")
    _add_metric(metrics, units, "flexible_load_kw", status.flexible_load_kw, "kW")
    _add_metric(
        metrics, units, "flexible_load_shifted_kw", status.flexible_load_shifted_kw, "kW"
    )
    _add_metric(metrics, units, "bess_soc_pct", status.bess_soc_pct, "%")
    _add_metric(metrics, units, "bess_power_kw", status.bess_power_kw, "kW")
    _add_metric(metrics, units, "bess_efc_cumulative", status.bess_efc_cumulative, "EFC")
    _add_metric(metrics, units, "grid_import_kw", status.grid_import_kw, "kW")
    _add_metric(
        metrics, units, "tou_tariff_usd_per_kwh", status.tou_tariff_usd_per_kwh, "USD/kWh"
    )
    _add_metric(metrics, units, "cumulative_cost_usd", status.cumulative_cost_usd, "USD")
    _add_metric(
        metrics, units, "cumulative_savings_usd", status.cumulative_savings_usd, "USD"
    )
    _add_metric(
        metrics,
        units,
        "renewable_self_consumption_pct",
        status.renewable_self_consumption_pct,
        "%",
    )
    _add_metric(metrics, units, "total_curtailment_kwh", status.total_curtailment_kwh, "kWh")
    _add_metric(metrics, units, "milp_solve_ms", status.milp_solve_ms, "ms")
    _add_metric(
        metrics,
        units,
        "bess_soc_min_effective_pct",
        status.bess_soc_min_effective_pct,
        "%",
    )
    constraints = schedule.constraints_verified
    _add_bool_metric(metrics, units, "soc_bounds_ok", bool(constraints.soc_bounds_ok))
    _add_bool_metric(metrics, units, "inverter_limits_ok", bool(constraints.inverter_limits_ok))
    _add_bool_metric(
        metrics,
        units,
        "flex_energy_obligation_ok",
        bool(constraints.flex_energy_obligation_ok),
    )
    _add_bool_metric(
        metrics,
        units,
        "no_simultaneous_charge_discharge",
        bool(constraints.no_simultaneous_charge_discharge),
    )
    text.update(
        {
            "operating_condition": str(status.operating_condition),
            "cloud_connected": str(bool(status.cloud_connected)).lower(),
            "wind_enabled": str(bool(status.wind_enabled)).lower(),
            "tariff_override_mode": str(status.tariff_override_mode),
            "solver_status": str(schedule.solver_status),
            "forecast_plugin_id": str(schedule.forecast_plugin_id),
            "active_conditions": ", ".join(status.active_conditions) or "none",
        }
    )
    for step in schedule.steps:
        _add_row(
            assets,
            step_offset=int(step.step_offset),
            pv_forecast_kw=round(float(step.pv_forecast_kw), 3),
            wind_forecast_kw=round(float(step.wind_forecast_kw), 3),
            load_forecast_kw=round(float(step.load_forecast_kw), 3),
            bess_power_kw=round(float(step.bess_power_kw), 3),
            projected_soc_pct=round(float(step.projected_soc_pct), 3),
            flexible_load_kw=round(float(step.flexible_load_kw), 3),
            projected_grid_import_kw=round(float(step.projected_grid_import_kw), 3),
            tou_tariff_usd_per_kwh=round(float(step.tou_tariff_usd_per_kwh), 5),
        )
    return metrics, units, text, assets


def _build_m4_payload(sources: ReportSources) -> tuple[
    dict[str, float], dict[str, str], dict[str, str], list[dict[str, ReportCell]]
]:
    metrics: dict[str, float] = {}
    units: dict[str, str] = {}
    text: dict[str, str] = {}
    assets: list[dict[str, ReportCell]] = []
    grid = sources.grid_state
    obs = grid.observability_summary
    wls = grid.wls_metrics
    voltage = grid.voltage_summary
    _add_metric(metrics, units, "direct_observability_pct", obs.direct_observability_pct, "%")
    _add_metric(metrics, units, "total_buses", float(obs.total_buses), "count")
    _add_metric(metrics, units, "direct_sensor_buses", float(obs.direct_sensor_buses), "count")
    _add_metric(
        metrics, units, "pseudo_estimated_buses", float(obs.pseudo_estimated_buses), "count"
    )
    _add_metric(metrics, units, "wls_solve_time_ms", wls.solve_time_ms, "ms")
    _add_metric(metrics, units, "voltage_rmse_pu", wls.rmse_pu or 0.0, "p.u.")
    _add_metric(metrics, units, "chi_square_j", wls.chi_square_j, "chi2")
    _add_metric(metrics, units, "chi_square_threshold", wls.chi_square_threshold, "chi2")
    _add_bool_metric(metrics, units, "chi_square_passed", bool(wls.chi_square_passed))
    _add_metric(metrics, units, "max_lnr", wls.max_lnr, "sigma")
    _add_metric(metrics, units, "v_min_pu", voltage.v_min_pu, "p.u.")
    _add_metric(metrics, units, "v_max_pu", voltage.v_max_pu, "p.u.")
    _add_metric(
        metrics,
        units,
        "total_voltage_violations",
        float(voltage.total_voltage_violations),
        "count",
    )
    _add_metric(
        metrics,
        units,
        "unmetered_voltage_violations_caught",
        float(voltage.unmetered_voltage_violations_caught),
        "count",
    )
    _add_metric(
        metrics,
        units,
        "reverse_power_flow_count",
        float(len(grid.reverse_power_flow_branches)),
        "count",
    )
    max_vuf = (
        float(grid.top_unbalanced_buses[0].vuf_pct)
        if grid.top_unbalanced_buses
        else 0.0
    )
    _add_metric(metrics, units, "max_vuf_pct", max_vuf, "%")
    _add_bool_metric(metrics, units, "topology_consistent", bool(grid.topology_consistent))
    _add_metric(
        metrics,
        units,
        "anomaly_confidence",
        grid.anomaly_classification.confidence,
        "probability",
    )
    text.update(
        {
            "anomaly_mode": str(grid.anomaly_classification.mode),
            "v_min_bus": voltage.v_min_bus or "n/a",
            "v_max_bus": voltage.v_max_bus or "n/a",
            "topology_consistent": str(bool(grid.topology_consistent)).lower(),
            "bad_data_flags": str(len(grid.bad_data_candidates)),
        }
    )
    if sources.topology is not None:
        for node in sources.topology.nodes:
            if node.asset_type not in ("BUS", "SUBSTATION"):
                continue
            details = node.inspector_details
            _add_row(
                assets,
                bus_id=str(details.get("bus_id", node.node_id)),
                voltage_pu=round(float(node.voltage_pu), 5),
                vuf_pct=round(_as_float(details.get("vuf_pct", 0.0)), 3),
                observability_tier=node.observability_tier,
                sensor_source=str(details.get("sensor_source", "")),
                status=node.status,
            )
    if not assets:
        for hotspot in grid.top_unbalanced_buses:
            _add_row(
                assets,
                bus_id=hotspot.bus_id,
                voltage_pu=0.0,
                vuf_pct=round(float(hotspot.vuf_pct), 3),
                v2_v1_ratio=round(float(hotspot.v2_v1_ratio), 5),
                severity=str(hotspot.severity),
                status=str(hotspot.severity),
            )
    return metrics, units, text, assets


def _build_m5_payload(sources: ReportSources) -> tuple[
    dict[str, float], dict[str, str], dict[str, str], list[dict[str, ReportCell]]
]:
    metrics: dict[str, float] = {}
    units: dict[str, str] = {}
    text: dict[str, str] = {}
    assets: list[dict[str, ReportCell]] = []
    accounting = sources.accounting
    waterfall = accounting.waterfall
    _add_metric(metrics, units, "energy_supplied_kwh", waterfall.energy_supplied_kwh, "kWh")
    _add_metric(metrics, units, "technical_loss_kwh", waterfall.technical_loss_kwh, "kWh")
    _add_metric(metrics, units, "technical_loss_pct", waterfall.technical_loss_pct, "%")
    _add_metric(metrics, units, "energy_metered_kwh", waterfall.energy_metered_kwh, "kWh")
    _add_metric(metrics, units, "energy_billed_kwh", waterfall.energy_billed_kwh, "kWh")
    _add_metric(
        metrics, units, "residual_unaccounted_kwh", waterfall.residual_unaccounted_kwh, "kWh"
    )
    _add_metric(
        metrics,
        units,
        "commercial_billing_gap_kwh",
        waterfall.commercial_billing_gap_kwh,
        "kWh",
    )
    _add_metric(
        metrics,
        units,
        "attributed_meter_drift_kwh",
        waterfall.attributed_meter_drift_kwh,
        "kWh",
    )
    _add_metric(
        metrics,
        units,
        "attributed_suspected_ntl_kwh",
        waterfall.attributed_suspected_ntl_kwh,
        "kWh",
    )
    _add_metric(
        metrics, units, "billing_efficiency_pct", waterfall.billing_efficiency_pct, "%"
    )
    _add_metric(
        metrics,
        units,
        "collection_efficiency_pct",
        waterfall.collection_efficiency_pct,
        "%",
    )
    _add_metric(metrics, units, "td_loss_pct", waterfall.td_loss_pct, "%")
    _add_metric(metrics, units, "atc_loss_pct", waterfall.atc_loss_pct, "%")
    _add_metric(metrics, units, "suspected_ntl_pct", waterfall.suspected_ntl_pct, "%")
    _add_metric(
        metrics,
        units,
        "estimated_revenue_at_risk_usd",
        waterfall.estimated_revenue_at_risk_usd,
        "USD",
    )
    _add_metric(
        metrics, units, "der_pv_generation_kwh", waterfall.der_pv_generation_kwh, "kWh"
    )
    _add_metric(
        metrics,
        units,
        "der_wind_generation_kwh",
        waterfall.der_wind_generation_kwh,
        "kWh",
    )
    _add_metric(metrics, units, "bess_charge_kwh", waterfall.bess_charge_kwh, "kWh")
    _add_metric(metrics, units, "bess_discharge_kwh", waterfall.bess_discharge_kwh, "kWh")
    _add_metric(
        metrics,
        units,
        "flexible_load_shifted_kwh",
        waterfall.flexible_load_shifted_kwh,
        "kWh",
    )
    _add_metric(metrics, units, "der_export_kwh", waterfall.der_export_kwh, "kWh")
    _add_bool_metric(
        metrics,
        units,
        "der_accounting_sync_applied",
        bool(waterfall.der_accounting_sync_applied),
    )
    _add_bool_metric(metrics, units, "auto_disconnect", bool(waterfall.auto_disconnect))
    text.update(
        {
            "integration_mode": str(accounting.integration_mode),
            "proprietary_sdk_used": str(bool(accounting.proprietary_sdk_used)).lower(),
            "auto_disconnect": str(bool(waterfall.auto_disconnect)).lower(),
            "safety_lock": "AUDIT ONLY - AUTO-DISCONNECT DISABLED",
            "tariff_usd_per_kwh": f"{waterfall.tariff_usd_per_kwh:.4f}",
        }
    )
    for zone in accounting.dt_zones:
        _add_row(
            assets,
            record_type="DT_ZONE",
            zone_id=zone.zone_id,
            upstream_transformer_id=zone.upstream_transformer_id,
            meter_count=int(zone.meter_count),
            energy_supplied_kwh=round(float(zone.energy_supplied_kwh), 3),
            technical_loss_kwh=round(float(zone.technical_loss_kwh), 3),
            energy_metered_kwh=round(float(zone.energy_metered_kwh), 3),
            residual_unaccounted_kwh=round(float(zone.residual_unaccounted_kwh), 3),
            attributed_suspected_ntl_kwh=round(
                float(zone.attributed_suspected_ntl_kwh), 3
            ),
            attributed_meter_drift_kwh=round(
                float(zone.attributed_meter_drift_kwh), 3
            ),
            suspected_ntl_pct=round(float(zone.suspected_ntl_pct), 3),
            estimated_revenue_at_risk_usd=round(
                float(zone.estimated_revenue_at_risk_usd), 3
            ),
            auto_disconnect=bool(zone.auto_disconnect),
        )
    if sources.trace is not None and sources.trace.ntl_audit is not None:
        for account in sources.trace.ntl_audit.suspicious_accounts:
            _add_row(
                assets,
                record_type="SUSPICIOUS_ACCOUNT",
                meter_id=account.meter_id,
                bus_id=account.bus_id,
                dt_zone_id=account.dt_zone_id,
                classification=str(account.classification.value),
                root_cause_class=str(account.root_cause_class.value),
                recommended_team=str(account.recommended_team.value),
                priority_score=round(float(account.priority_score), 3),
                anomaly_score=round(float(account.anomaly_score), 5),
                attributed_kwh=round(float(account.attributed_kwh), 3),
                estimated_missing_kwh=round(float(account.estimated_missing_kwh), 3),
                bad_data_guard_applied=bool(account.bad_data_guard_applied),
                auto_disconnect=bool(account.auto_disconnect),
            )
    return metrics, units, text, assets


def build_report_payload(
    scope: ReportScope, sources: ReportSources
) -> EngineeringReportPayload:
    """Assemble a typed report document payload for ``scope``."""
    unified = sources.unified
    module_scores: dict[str, float] = {}
    for module in ("M1", "M2", "M3", "M4", "M5"):
        module_scores[module] = _as_float(
            unified.module_summaries.get(module, {}).get("module_score", 0.0)
        )
    builders = {
        "unified": _build_unified_payload,
        "m1_transformer": _build_m1_payload,
        "m2_fault_flisr": _build_m2_payload,
        "m3_microgrid": _build_m3_payload,
        "m4_state_estimation": _build_m4_payload,
        "m5_ntl_accounting": _build_m5_payload,
    }
    metrics, units, text, assets = builders[scope](sources)
    filtered_alerts = _filter_alerts(scope, sources.alerts)
    alert_lines = [
        f"[{alert.severity.value}] {alert.source_module.value} "
        f"{alert.asset_id}: {alert.summary}"
        for alert in filtered_alerts[:50]
    ]
    recommendations: list[str] = []
    if scope in ("unified", "m3_microgrid"):
        recommendations.extend(sources.microgrid_status.active_recommendations[:10])
    for alert in filtered_alerts[:10]:
        checklist = alert.mobile_card.inspection_checklist
        if checklist:
            recommendations.append(f"{alert.asset_id}: {checklist[0]}")
    recommendations = list(dict.fromkeys(recommendations))[:20]
    incident_rows: list[dict[str, ReportCell]] = []
    for incident in sources.flisr_incidents[:25]:
        _add_row(
            incident_rows,
            incident_id=incident.incident_id,
            detected_step=int(incident.detected_step),
            status=str(incident.status.value),
            fault_type=str(incident.plan.fault_type.value),
            suspected_section=incident.plan.suspected_section or "",
            restored_kw=round(float(incident.plan.restored_kw), 3),
            requires_operator_approval=bool(incident.plan.requires_operator_approval),
        )
    feeder_id = (
        unified.feeder_id
        or sources.grid_state.feeder_id
        or sources.microgrid_status.feeder_id
        or sources.accounting.feeder_id
    )
    scenario_id = (
        unified.scenario_id
        or (sources.trace.scenario_id if sources.trace is not None else "")
    )
    return EngineeringReportPayload(
        scope=scope,
        generated_at=datetime.now(UTC),
        feeder_id=feeder_id,
        scenario_id=scenario_id,
        sim_step=int(unified.step),
        platform_health_score=float(unified.platform_health_score),
        platform_status=str(unified.platform_status),
        module_scores=module_scores,
        summary_metrics=metrics,
        metric_units=units,
        summary_text=text,
        timeseries=_timeseries_rows(sources),
        assets=assets,
        alerts=alert_lines,
        recommendations=recommendations,
        flisr_incidents=incident_rows,
    )


def _format_cell(value: ReportCell) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


def _export_csv(payload: EngineeringReportPayload) -> bytes:
    buffer = StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(
        [
            "scope",
            "module",
            "metric",
            "value",
            "unit",
            "sim_step",
            "timestamp_utc",
            "asset_id",
            "feeder_id",
            "scenario_id",
            "telemetry_source",
            "proprietary_sdk_used",
            "auto_disconnect",
        ]
    )
    module = _SCOPE_MODULE[payload.scope]
    timestamp = payload.generated_at.isoformat()
    metadata = [
        payload.feeder_id,
        payload.scenario_id,
        str(payload.telemetry_source),
        "false",
        "false",
    ]
    for metric, metric_value in sorted(payload.summary_metrics.items()):
        writer.writerow(
            [
                payload.scope,
                module,
                metric,
                _format_cell(metric_value),
                payload.metric_units.get(metric, ""),
                payload.sim_step,
                timestamp,
                "",
                *metadata,
            ]
        )
    for row in payload.timeseries:
        step_value = row.get("sim_step", "")
        row_timestamp = str(row.get("timestamp_utc", timestamp))
        for metric, series_value in sorted(row.items()):
            if metric in ("sim_step", "timestamp_utc") or series_value is None:
                continue
            writer.writerow(
                [
                    payload.scope,
                    module,
                    metric,
                    _format_cell(series_value),
                    payload.metric_units.get(metric, ""),
                    step_value,
                    row_timestamp,
                    "",
                    *metadata,
                ]
            )
    for index, asset in enumerate(payload.assets):
        asset_id = ""
        for key in (
            "asset_id",
            "meter_id",
            "bus_id",
            "zone_id",
            "incident_id",
            "step_offset",
            "module",
        ):
            if asset.get(key) is not None:
                asset_id = str(asset[key])
                break
        if not asset_id:
            asset_id = f"asset_{index}"
        for metric, asset_value in sorted(asset.items()):
            if asset_value is None or metric in (
                "asset_id",
                "meter_id",
                "bus_id",
                "zone_id",
            ):
                continue
            writer.writerow(
                [
                    payload.scope,
                    module,
                    metric,
                    _format_cell(asset_value),
                    payload.metric_units.get(metric, ""),
                    payload.sim_step,
                    timestamp,
                    asset_id,
                    *metadata,
                ]
            )
    return buffer.getvalue().encode("utf-8")


def _export_json(payload: EngineeringReportPayload) -> bytes:
    serialized = json.dumps(
        payload.model_dump(mode="json"), indent=2, sort_keys=True
    )
    return (serialized + "\n").encode("utf-8")


def _export_pdf(payload: EngineeringReportPayload) -> bytes:
    writer = PDFWriter(title=f"GRIDMIND {payload.scope}")
    writer.add_title(
        f"GRIDMIND v{payload.gridmind_version} Engineering Report"
    )
    writer.add_heading(REPORT_SCOPE_LABELS[payload.scope], level=1)
    writer.add_paragraph(
        "Real-Time Simulated Telemetry - 100% Software-Only Digital Twin. "
        "Decision Support Only.",
        bold=True,
        font_size=9.0,
    )
    writer.add_heading("Report Metadata", level=2)
    writer.add_table(
        ["Field", "Value"],
        [
            ["Scope", payload.scope],
            ["Generated at (UTC)", payload.generated_at.isoformat()],
            ["Feeder", payload.feeder_id or "n/a"],
            ["Scenario", payload.scenario_id or "n/a"],
            ["Simulation step", str(payload.sim_step)],
            ["Telemetry source", str(payload.telemetry_source)],
            ["Integration mode", str(payload.integration_mode)],
            ["GRIDMIND version", payload.gridmind_version],
            ["proprietary_sdk_used", str(bool(payload.proprietary_sdk_used)).lower()],
            ["auto_disconnect", str(bool(payload.auto_disconnect)).lower()],
            [
                "Platform health score",
                f"{payload.platform_health_score:.2f} ({payload.platform_status})",
            ],
        ],
        font_size=8.5,
        column_widths=[1.3, 3.7],
    )
    writer.add_heading("Executive KPI Summary", level=2)
    metric_rows = [
        [
            metric,
            _format_cell(value),
            payload.metric_units.get(metric, ""),
        ]
        for metric, value in sorted(payload.summary_metrics.items())
    ]
    if metric_rows:
        writer.add_table(
            ["Metric", "Value", "Unit"],
            metric_rows,
            font_size=8.0,
            column_widths=[3.0, 1.2, 0.8],
        )
    if payload.module_scores:
        writer.add_heading("Five-Module Scorecard", level=2)
        writer.add_table(
            ["Module", "Score (0-100)"],
            [
                [module, f"{score:.2f}"]
                for module, score in sorted(payload.module_scores.items())
            ],
            font_size=8.5,
            column_widths=[1.5, 1.5],
        )
    if payload.summary_text:
        writer.add_heading("Engineering Notes", level=2)
        writer.add_table(
            ["Field", "Value"],
            [[key, value] for key, value in sorted(payload.summary_text.items())],
            font_size=8.0,
            column_widths=[1.3, 3.7],
        )
    if payload.assets:
        writer.add_heading("Detailed Asset & Schedule Payload", level=2)
        columns = list(payload.assets[0].keys())[:6]
        sample_count = min(len(payload.assets), 25)
        writer.add_paragraph(
            f"Showing {sample_count} of {len(payload.assets)} rows; the JSON and "
            "CSV exports carry the complete tabular payload.",
            font_size=8.0,
        )
        writer.add_table(
            columns,
            [
                [_format_cell(row.get(column)) for column in columns]
                for row in payload.assets[:sample_count]
            ],
            font_size=7.5,
        )
    writer.add_heading("Active Alerts & Recommendations", level=2)
    if payload.alerts:
        for line in payload.alerts[:35]:
            writer.add_paragraph(f"* {line}", font_size=8.0)
    else:
        writer.add_paragraph("No active alerts recorded for this scope.", font_size=8.5)
    if payload.recommendations:
        writer.add_heading("Operator Recommendations", level=2)
        for item in payload.recommendations[:20]:
            writer.add_paragraph(f"* {item}", font_size=8.0)
    writer.add_heading("Honest Boundaries & Safety Disclaimer", level=2)
    for boundary in payload.system_boundaries:
        writer.add_paragraph(f"* {boundary}", font_size=8.0)
    writer.add_paragraph(payload.safety_disclaimer, font_size=8.5)
    return writer.build()


def _export_png(payload: EngineeringReportPayload) -> bytes:
    return render_scope_chart(payload.scope, payload)


def export_report_payload(
    payload: EngineeringReportPayload, fmt: ReportFormat
) -> ReportExportResult:
    """Serialise ``payload`` into the requested report format."""
    filename = f"gridmind_{payload.scope}.{fmt}"
    if fmt == "csv":
        content = _export_csv(payload)
    elif fmt == "json":
        content = _export_json(payload)
    elif fmt == "pdf":
        content = _export_pdf(payload)
    else:
        content = _export_png(payload)
    return ReportExportResult(
        scope=payload.scope,
        fmt=fmt,
        filename=filename,
        media_type=MEDIA_TYPES[fmt],
        content=content,
    )


class EngineeringReportExporter:
    """Facade for building and exporting all scopes and formats."""

    @staticmethod
    def build_payload(scope: ReportScope, sources: ReportSources) -> EngineeringReportPayload:
        return build_report_payload(scope, sources)

    @staticmethod
    def export(
        payload: EngineeringReportPayload, fmt: ReportFormat
    ) -> ReportExportResult:
        return export_report_payload(payload, fmt)

    @staticmethod
    def export_from_sources(
        scope: ReportScope, fmt: ReportFormat, sources: ReportSources
    ) -> ReportExportResult:
        payload = build_report_payload(scope, sources)
        return export_report_payload(payload, fmt)
