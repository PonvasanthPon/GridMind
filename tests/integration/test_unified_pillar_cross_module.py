"""Unified Pillar integration tests: closed-loop cross-module intelligence,
composite platform health, unified REST APIs, dashboard parity and handoff sync.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from streamlit.testing.v1 import AppTest

from gridmind.dashboard.client import DashboardClient
from gridmind.edge_runtime import (
    EcrioAdapterService,
    EdgeStepOutput,
    GridMindEdgePipeline,
    OfflineEdgeStore,
    OnnxPluginHost,
    create_app,
)
from gridmind.modules.energy_loss import NtlCoordinator, load_energy_loss_config
from gridmind.schemas import (
    CROSS_MODULE_LOOP_CODES,
    CrossModuleDirective,
    LossClassification,
    NtlRootCauseClass,
    SmartMeterReading,
    TelemetryFrame,
    UnifiedPlatformHealthSnapshot,
)
from gridmind.simulation import OpenDSSEngine
from gridmind.simulation.scenario_runner import ScenarioRunner, load_scenario_config
from gridmind.telemetry import (
    InMemoryTelemetryBroker,
    TelemetryPublisher,
    TelemetrySubscriber,
)

ROOT = Path(__file__).resolve().parents[2]
SCENARIO_DIR = ROOT / "configs" / "scenarios"
LOSS_CONFIG = load_energy_loss_config(ROOT / "configs" / "energy_loss.yaml")
APP_PATH = ROOT / "src" / "gridmind" / "dashboard" / "app.py"
HANDOFF_DIR = ROOT / "docs" / "handoff"
START = datetime(2026, 12, 15, 0, 0, tzinfo=UTC)
ALLOWED_STATUSES = {"OPTIMAL", "ADVISORY", "DEGRADED", "CRITICAL_ATTENTION"}


def _run_scenario_pipeline(
    scenario_file: str,
    feeder_id: str,
    work_dir: Path,
    *,
    run_ntl_audit: bool = False,
    scenario_updates: dict[str, Any] | None = None,
) -> list[EdgeStepOutput]:
    scenario = load_scenario_config(SCENARIO_DIR / scenario_file)
    if scenario_updates:
        scenario = scenario.model_copy(update=scenario_updates)
    broker = InMemoryTelemetryBroker()
    broker.connect()
    publisher = TelemetryPublisher(broker, topic_prefix="gridmind")
    subscriber = TelemetrySubscriber(
        broker, topic_prefix="gridmind", feeder_id=feeder_id
    )
    runner = ScenarioRunner(scenario, project_root=ROOT, publisher=publisher)
    pipeline = GridMindEdgePipeline.from_scenario_runner(
        runner, work_dir / "unified_edge.sqlite", project_root=ROOT
    )
    outputs: list[EdgeStepOutput] = []

    def on_frame(frame: TelemetryFrame) -> None:
        outputs.append(
            pipeline.process_frame(
                frame,
                run_ntl_audit=(
                    run_ntl_audit and frame.sim_step == scenario.num_steps - 1
                ),
            )
        )

    subscriber.subscribe(on_frame)
    try:
        runner.run()
    finally:
        pipeline.close()
    return outputs


@pytest.fixture(scope="module")
def scenario_a_outputs(tmp_path_factory: pytest.TempPathFactory) -> list[EdgeStepOutput]:
    return _run_scenario_pipeline(
        "scenario_a_overload.yaml",
        "ieee13",
        tmp_path_factory.mktemp("unified_scenario_a"),
    )


@pytest.fixture(scope="module")
def scenario_b_outputs(tmp_path_factory: pytest.TempPathFactory) -> list[EdgeStepOutput]:
    return _run_scenario_pipeline(
        "scenario_b_flisr.yaml",
        "ieee123",
        tmp_path_factory.mktemp("unified_scenario_b"),
    )


@pytest.fixture(scope="module")
def scenario_c_outputs(tmp_path_factory: pytest.TempPathFactory) -> list[EdgeStepOutput]:
    return _run_scenario_pipeline(
        "scenario_c_solar_ntl.yaml",
        "ieee123",
        tmp_path_factory.mktemp("unified_scenario_c"),
        run_ntl_audit=True,
    )


def _synthetic_ntl_frames() -> tuple[list[TelemetryFrame], dict[str, float]]:
    base = {
        "healthy1": 100.0,
        "healthy2": 100.0,
        "healthy3": 100.0,
        "healthy4": 100.0,
        "healthy5": 100.0,
        "theft": 100.0,
    }
    steps = 96
    rng = np.random.Generator(np.random.PCG64(17))
    step_index = np.arange(steps)
    hours = (step_index % 96) * 0.25
    shape = 0.9 + 0.15 * np.sin(2.0 * np.pi * (hours - 8.0) / 24.0)
    true_kw = {meter_id: kw * shape for meter_id, kw in base.items()}
    true_energy = {
        meter_id: true_kw[meter_id] * 0.25 * (1.0 + rng.normal(0.0, 0.003, steps))
        for meter_id in base
    }
    frames: list[TelemetryFrame] = []
    for step in range(steps):
        meters: dict[str, SmartMeterReading] = {}
        for meter_id in sorted(base):
            energy = float(true_energy[meter_id][step])
            if meter_id == "theft":
                energy *= 0.65
            meters[meter_id] = SmartMeterReading(
                meter_id=meter_id,
                bus_id=f"bus-{meter_id}",
                interval_kwh=energy,
            )
        total_true_kw = sum(kw * shape[step] for kw in base.values())
        frames.append(
            TelemetryFrame(
                frame_id=f"synthetic-unified-{step:05d}",
                timestamp_utc=START + timedelta(minutes=15 * step),
                sim_step=step,
                dt_seconds=900.0,
                feeder_id="synthetic-unified",
                substation_p_kw=float(total_true_kw) + 10.0,
                substation_q_kvar=0.0,
                technical_losses_kw=10.0,
                bus_measurements={},
                branch_currents_a={},
                transformers={},
                smart_meters=meters,
                pv_outputs_kw={},
                bess_soc_pct={},
                bess_power_kw={},
                switch_states={},
                ambient_temp_c=25.0,
                sensor_observability_pct=100.0,
            )
        )
    return frames, base


def test_scenario_a_m1_to_m3_closed_loop_thermal_relief(
    scenario_a_outputs: list[EdgeStepOutput],
) -> None:
    outputs = scenario_a_outputs
    assert len(outputs) == 96
    thermal = [
        directive
        for output in outputs
        for directive in output.cross_module_directives
        if directive.loop_code == "M1_TO_M3_THERMAL_RELIEF"
    ]
    assert thermal
    assert all(
        directive.source_module == "M1"
        and directive.target_module == "M3"
        and directive.ecrio_channel == "iota-e"
        and directive.requires_human_approval is False
        and directive.auto_disconnect is False
        for directive in thermal
    )
    assert any(
        "hotspot=" in directive.trigger_signal
        and "health_index=" in directive.trigger_signal
        and "target_peak_reduction_kw=" in directive.trigger_signal
        for directive in thermal
    )
    assert any(
        "ThermalReliefDirective" in directive.action_taken
        and "thermal_relief_active=True" in directive.action_taken
        for directive in thermal
    )
    assert any(
        "BESS step-0 discharge" in directive.quantified_impact
        and "flexible-load shed" in directive.quantified_impact
        and "forecast peak reduction" in directive.quantified_impact
        for directive in thermal
    )
    impact_steps = {directive.step for directive in thermal}
    assert min(impact_steps) <= 56
    positive_discharge_steps = [
        output.frame.sim_step
        for output in outputs
        if output.frame.sim_step in impact_steps
        and sum(
            max(0.0, values[0])
            for values in output.dispatch_plan.bess_setpoints_kw.values()
            if values
        )
        > 0.0
    ]
    assert positive_discharge_steps
    health_scores = [
        output.unified_health.platform_health_score
        for output in outputs
        if output.unified_health is not None
    ]
    assert len(health_scores) == 96
    assert all(0.0 <= score <= 100.0 for score in health_scores)
    assert max(health_scores) - min(health_scores) > 5.0
    assert all(
        any(
            directive.loop_code == "M1_TO_M3_THERMAL_RELIEF"
            for directive in output.cross_module_directives
        )
        is (output.frame.sim_step in impact_steps)
        for output in outputs
    )


def test_scenario_b_m2_fault_holds_and_backup_headroom_checks(
    scenario_b_outputs: list[EdgeStepOutput],
) -> None:
    outputs = scenario_b_outputs
    assert len(outputs) == 24
    fault_steps = set(range(8, 12)) | set(range(16, 20))
    for output in outputs:
        step = output.frame.sim_step
        assert output.flisr_plan.requires_operator_approval is True
        m2_directives = [
            directive
            for directive in output.cross_module_directives
            if directive.source_module == "M2"
        ]
        loop_codes = {directive.loop_code for directive in m2_directives}
        if step in fault_steps:
            assert loop_codes == {
                "M2_TO_M3_FAULT_HOLD",
                "M2_TO_M1_BACKUP_HEADROOM_CHECK",
            }
            assert all(
                directive.requires_human_approval is True
                and directive.auto_disconnect is False
                for directive in m2_directives
            )
            hold = next(
                directive
                for directive in m2_directives
                if directive.loop_code == "M2_TO_M3_FAULT_HOLD"
            )
            assert "fault_detected=true" in hold.trigger_signal
            assert "FAULT_HOLD" in hold.action_taken
            assert "fault_hold_active=True" in hold.quantified_impact
            assert "suppressed_bess_charge=" in hold.quantified_impact
            check = next(
                directive
                for directive in m2_directives
                if directive.loop_code == "M2_TO_M1_BACKUP_HEADROOM_CHECK"
            )
            assert check.ecrio_channel == "iota-dm"
            assert "headroom_kva=" in check.trigger_signal
            assert "requires_operator_approval=True" in check.action_taken
            assert "requires_human_approval=True" in check.quantified_impact
            assert all(
                abs(float(values[0])) <= 1e-9
                for values in output.dispatch_plan.bess_setpoints_kw.values()
                if values
            )
        else:
            assert m2_directives == []


def test_scenario_b_healthy_steps_have_zero_m2_fault_directives(
    scenario_b_outputs: list[EdgeStepOutput],
) -> None:
    outputs = scenario_b_outputs
    fault_steps = set(range(8, 12)) | set(range(16, 20))
    healthy_outputs = [
        output for output in outputs if output.frame.sim_step not in fault_steps
    ]
    assert len(healthy_outputs) == 16
    assert all(not output.flisr_plan.fault_detected for output in healthy_outputs)
    for loop_code in (
        "M2_TO_M3_FAULT_HOLD",
        "M2_TO_M1_BACKUP_HEADROOM_CHECK",
    ):
        matched = [
            directive
            for output in healthy_outputs
            for directive in output.cross_module_directives
            if directive.loop_code == loop_code
        ]
        assert matched == []


def test_scenario_c_m4_voltage_guard_and_m3_m5_der_accounting_sync(
    scenario_c_outputs: list[EdgeStepOutput],
) -> None:
    outputs = scenario_c_outputs
    assert len(outputs) == 96
    voltage_guard = [
        directive
        for output in outputs
        for directive in output.cross_module_directives
        if directive.loop_code == "M4_TO_M3_VOLTAGE_GUARD"
    ]
    der_sync = [
        directive
        for output in outputs
        for directive in output.cross_module_directives
        if directive.loop_code == "M3_TO_M5_DER_ACCOUNTING_SYNC"
    ]
    assert voltage_guard
    assert der_sync
    assert all(
        directive.source_module == "M4"
        and directive.target_module == "M3"
        and directive.auto_disconnect is False
        for directive in voltage_guard
    )
    assert any(
        "wls_vmax=" in directive.trigger_signal
        and "reverse_flow=" in directive.trigger_signal
        for directive in voltage_guard
    )
    assert any(
        "voltage_guard_active=True" in directive.action_taken
        and "voltage_regime=" in directive.action_taken
        for directive in voltage_guard
    )
    assert all(
        directive.source_module == "M3"
        and directive.target_module == "M5"
        and directive.auto_disconnect is False
        for directive in der_sync
    )
    assert any(
        "pv=" in directive.trigger_signal
        and "bess_charge=" in directive.trigger_signal
        and "flex_shift=" in directive.trigger_signal
        for directive in der_sync
    )
    assert any(
        "der_accounting_sync_applied=True" in directive.quantified_impact
        for directive in der_sync
    )
    final = outputs[-1]
    assert final.ntl_audit is not None
    assert final.ntl_audit.auto_disconnect is False
    assert final.ntl_audit.accounting is not None
    waterfall = final.ntl_audit.accounting
    assert waterfall.auto_disconnect is False
    assert waterfall.der_accounting_sync_applied is True
    assert waterfall.der_pv_generation_kwh > 0.0
    assert waterfall.flexible_load_shifted_kwh > 0.0
    assert final.ntl_audit.der_accounting_sync_applied is True
    assert all(
        output.state_estimate is not None
        and output.grid_anomaly is not None
        for output in outputs
    )


def test_scenario_c_four_way_attribution_recall_drift_and_clean_control(
    scenario_c_outputs: list[EdgeStepOutput],
) -> None:
    outputs = scenario_c_outputs
    final = outputs[-1]
    assert final.ntl_audit is not None
    records = {
        record.meter_id: record for record in final.ntl_audit.suspicious_accounts
    }
    theft_ids = {
        record.meter_id
        for record in final.ntl_audit.suspicious_accounts
        if record.classification is LossClassification.SUSPECTED_NTL
    }
    assert theft_ids == {"s47", "s48", "s49b"}
    for meter_id in ("s47", "s48", "s49b"):
        assert records[meter_id].root_cause_class is NtlRootCauseClass.SUSPECTED_NTL_THEFT
        assert records[meter_id].auto_disconnect is False
    assert records["s50c"].classification is LossClassification.METER_DRIFT
    assert records["s50c"].root_cause_class is NtlRootCauseClass.METER_DRIFT
    assert records["s50c"].auto_disconnect is False
    assert all(
        candidate.auto_disconnect is False
        for candidate in final.ntl_audit.investigation_candidates
    )
    assert final.ntl_audit.accounting is not None
    assert final.ntl_audit.accounting.auto_disconnect is False

    clean_scenario = load_scenario_config(
        SCENARIO_DIR / "scenario_c_solar_ntl.yaml"
    ).model_copy(update={"sensor_overrides": {"ntl_bypass_meters": {}}})
    clean_runner = ScenarioRunner(clean_scenario, project_root=ROOT)
    clean_frames = clean_runner.run().frames
    engine = OpenDSSEngine.from_yaml(ROOT / "configs" / "feeder_ieee123.yaml")
    engine.load()
    base_kw = {
        name: float(kw)
        for name, (_bus, kw) in engine.get_load_kw_by_name().items()
    }
    coordinator = NtlCoordinator(
        LOSS_CONFIG,
        OnnxPluginHost(require_checksum=True),
        account_base_kw=base_kw,
        project_root=ROOT,
        topology_edges=engine.get_topology_edges(),
        source_bus=engine.source_bus,
    )
    clean_event = coordinator.audit(clean_frames)
    assert sum(
        1
        for record in clean_event.suspicious_accounts
        if record.classification is LossClassification.SUSPECTED_NTL
    ) == 0
    assert clean_event.investigation_candidates == []
    assert clean_event.accounting is not None
    assert clean_event.accounting.attributed_suspected_ntl_kwh == pytest.approx(0.0)
    assert clean_event.auto_disconnect is False


def test_bad_data_injection_triggers_m4_to_m1_and_m4_to_m5_guards(
    tmp_path: Path,
) -> None:
    biased_updates: dict[str, Any] = {
        "num_steps": 4,
        "sensor_overrides": {
            "ami_observability_ratio": 1.0,
            "drift_sensors": {"150": 0.10, "47": 0.10},
        },
    }
    outputs = _run_scenario_pipeline(
        "scenario_c_solar_ntl.yaml",
        "ieee123",
        tmp_path,
        run_ntl_audit=True,
        scenario_updates=biased_updates,
    )
    assert len(outputs) == 4
    first = outputs[0]
    assert "150" in {bus.lower() for bus in first.state_estimate.bad_data_flags}
    assert "47" in {bus.lower() for bus in first.state_estimate.bad_data_flags}
    assert first.grid_anomaly is not None
    assert first.grid_anomaly.mode == "SENSOR_BAD_DATA_OR_BIAS"
    first_codes = {
        directive.loop_code for directive in first.cross_module_directives
    }
    assert {
        "M4_TO_M1_SENSOR_TRUST",
        "M4_TO_M5_BAD_DATA_GUARD",
    } <= first_codes
    sensor_trust = next(
        directive
        for directive in first.cross_module_directives
        if directive.loop_code == "M4_TO_M1_SENSOR_TRUST"
    )
    guard = next(
        directive
        for directive in first.cross_module_directives
        if directive.loop_code == "M4_TO_M5_BAD_DATA_GUARD"
    )
    assert "max_lnr=" in sensor_trust.trigger_signal
    assert "150" in sensor_trust.trigger_signal
    assert "guarded_transformer_assets=1" in sensor_trust.quantified_impact
    assert "reg1a" in sensor_trust.action_taken
    assert "bad-data guard" in guard.action_taken
    assert "s47" in guard.quantified_impact
    assert "auto_disconnect=False" in guard.action_taken
    reg1a = next(event for event in first.transformer_risks if event.asset_id == "reg1a")
    assert reg1a.sensor_trust_guarded is True
    assert "M4 sensor-trust guard" in reg1a.sensor_trust_note
    assert all(
        directive.auto_disconnect is False
        for output in outputs
        for directive in output.cross_module_directives
    )


def test_m5_bad_data_guard_prevents_theft_misclassification() -> None:
    frames, base_kw = _synthetic_ntl_frames()
    host = OnnxPluginHost(require_checksum=True)
    coordinator = NtlCoordinator(
        LOSS_CONFIG,
        host,
        account_base_kw=base_kw,
        project_root=ROOT,
    )
    baseline = coordinator.audit(frames)
    assert any(
        candidate.meter_id == "theft"
        and candidate.root_cause_class is NtlRootCauseClass.SUSPECTED_NTL_THEFT
        for candidate in baseline.investigation_candidates
    )
    assert baseline.bad_data_guarded_meters == []

    guarded = coordinator.audit(frames, bad_data_buses=["bus-theft"])
    assert guarded.auto_disconnect is False
    assert "theft" in guarded.bad_data_guarded_meters
    assert all(
        candidate.meter_id != "theft"
        for candidate in guarded.investigation_candidates
    )
    assert all(
        record.classification is not LossClassification.SUSPECTED_NTL
        for record in guarded.suspicious_accounts
    )
    guarded_record = next(
        record for record in guarded.suspicious_accounts if record.meter_id == "theft"
    )
    assert guarded_record.classification is LossClassification.TECHNICAL_LOSS_VARIANCE
    assert guarded_record.root_cause_class is NtlRootCauseClass.NORMAL
    assert guarded_record.bad_data_guard_applied is True
    assert guarded_record.attributed_kwh == pytest.approx(0.0)
    assert "M4 bad-data guard" in guarded_record.recommended_audit_action
    assert guarded.accounting is not None
    assert guarded.accounting.attributed_suspected_ntl_kwh == pytest.approx(0.0)
    assert guarded.accounting.auto_disconnect is False


def test_unified_platform_health_snapshot_bounds_drop_and_safety_invariants(
    scenario_a_outputs: list[EdgeStepOutput],
    scenario_b_outputs: list[EdgeStepOutput],
    scenario_c_outputs: list[EdgeStepOutput],
) -> None:
    snapshots: list[UnifiedPlatformHealthSnapshot] = []
    for outputs in (
        scenario_a_outputs,
        scenario_b_outputs,
        scenario_c_outputs,
    ):
        for output in outputs:
            assert output.unified_health is not None
            snapshots.append(output.unified_health)
    assert len(snapshots) == 96 + 24 + 96
    for snapshot in snapshots:
        assert 0.0 <= snapshot.platform_health_score <= 100.0
        assert snapshot.platform_status in ALLOWED_STATUSES
        assert set(snapshot.module_summaries) == {"M1", "M2", "M3", "M4", "M5"}
        assert all(snapshot.module_summaries[key] for key in snapshot.module_summaries)
        assert snapshot.registered_onnx_plugins == 8
        assert snapshot.integration_mode == "GENERIC_OPEN_API_EMULATION"
        assert snapshot.proprietary_sdk_used is False
        assert snapshot.safety_invariants == {
            "software_only": True,
            "human_in_the_loop_flisr": True,
            "audit_only_ntl": True,
            "proprietary_sdk_used": False,
        }
        assert set(snapshot.active_feedback_loops) <= set(CROSS_MODULE_LOOP_CODES)

    def scores(outputs: list[EdgeStepOutput]) -> list[float]:
        return [
            output.unified_health.platform_health_score
            for output in outputs
            if output.unified_health is not None
        ]

    scenario_a_scores = scores(scenario_a_outputs)
    scenario_b_scores = scores(scenario_b_outputs)
    scenario_c_scores = scores(scenario_c_outputs)
    nominal = max(scenario_c_scores)
    stressed = min(min(scenario_a_scores), min(scenario_b_scores))
    assert nominal > stressed + 5.0
    assert nominal >= 95.0
    assert stressed < 90.0
    assert min(scenario_c_scores) >= 90.0
    assert min(scenario_a_scores) < sum(scenario_a_scores) / len(scenario_a_scores)
    assert min(scenario_b_scores) < sum(scenario_b_scores) / len(scenario_b_scores)
    stressed_snapshot = min(
        (output for output in scenario_b_outputs if output.unified_health is not None),
        key=lambda output: (
            output.unified_health.platform_health_score
            if output.unified_health is not None
            else 100.0
        ),
    )
    assert stressed_snapshot.unified_health is not None
    assert stressed_snapshot.unified_health.platform_status in {
        "DEGRADED",
        "CRITICAL_ATTENTION",
    }
    final_c = scenario_c_outputs[-1].unified_health
    assert final_c is not None
    assert final_c.active_feedback_loops == [
        "M3_TO_M5_DER_ACCOUNTING_SYNC",
        "M4_TO_M3_VOLTAGE_GUARD",
    ]
    assert final_c.total_cross_module_directives > 0


def test_unified_rest_overview_and_decisions_filters_and_422_validation(
    tmp_path: Path,
) -> None:
    app = create_app(db_path=tmp_path / "unified_api.sqlite")
    with TestClient(app) as client:
        initial_overview = client.get("/api/v1/unified/overview")
        assert initial_overview.status_code == 200
        initial_body = initial_overview.json()
        assert 0.0 <= initial_body["platform_health_score"] <= 100.0
        assert initial_body["registered_onnx_plugins"] == 8
        assert initial_body["integration_mode"] == "GENERIC_OPEN_API_EMULATION"
        assert initial_body["proprietary_sdk_used"] is False
        assert initial_body["safety_invariants"] == {
            "software_only": True,
            "human_in_the_loop_flisr": True,
            "audit_only_ntl": True,
            "proprietary_sdk_used": False,
        }
        initial_decisions = client.get("/api/v1/unified/decisions")
        assert initial_decisions.status_code == 200
        assert initial_decisions.json()["total_count"] == 0
        assert set(initial_decisions.json()["loop_counts"]) == set(
            CROSS_MODULE_LOOP_CODES
        )

        run = client.post("/api/v1/scenarios/run", json={"scenario_id": "scenario_c"})
        assert run.status_code == 200
        overview_response = client.get("/api/v1/unified/overview")
        assert overview_response.status_code == 200
        overview = overview_response.json()
        assert overview["feeder_id"] == "ieee123"
        assert overview["scenario_id"] == "scenario_c"
        assert overview["step"] == 95
        assert 0.0 <= overview["platform_health_score"] <= 100.0
        assert overview["platform_status"] in ALLOWED_STATUSES
        assert set(overview["module_summaries"]) == {"M1", "M2", "M3", "M4", "M5"}
        assert {
            "M3_TO_M5_DER_ACCOUNTING_SYNC",
            "M4_TO_M3_VOLTAGE_GUARD",
        } <= set(overview["active_feedback_loops"])
        assert overview["total_cross_module_directives"] > 0
        assert overview["registered_onnx_plugins"] == 8
        assert overview["cloud_connected"] is True
        assert overview["offline_wal_pending"] == 0
        assert overview["integration_mode"] == "GENERIC_OPEN_API_EMULATION"
        assert overview["proprietary_sdk_used"] is False
        assert overview["safety_invariants"]["audit_only_ntl"] is True

        decisions_response = client.get(
            "/api/v1/unified/decisions", params={"limit": 25}
        )
        assert decisions_response.status_code == 200
        decisions_body = decisions_response.json()
        assert decisions_body["total_count"] > 25
        assert len(decisions_body["decisions"]) == 25
        assert sum(decisions_body["loop_counts"].values()) == decisions_body["total_count"]
        assert decisions_body["integration_mode"] == "GENERIC_OPEN_API_EMULATION"
        assert decisions_body["proprietary_sdk_used"] is False
        for decision in decisions_body["decisions"]:
            assert decision["auto_disconnect"] is False
            assert decision["ecrio_channel"] in {
                "iota-e",
                "iota-dm",
                "iota-dg",
                "MCPTT_PTT",
            }
            assert decision["trigger_signal"]
            assert decision["action_taken"]
            assert decision["quantified_impact"]

        filtered_loop = client.get(
            "/api/v1/unified/decisions",
            params={"loop_code": "M3_TO_M5_DER_ACCOUNTING_SYNC", "limit": 200},
        )
        assert filtered_loop.status_code == 200
        filtered_loop_body = filtered_loop.json()
        assert filtered_loop_body["total_count"] == 96
        assert all(
            decision["loop_code"] == "M3_TO_M5_DER_ACCOUNTING_SYNC"
            for decision in filtered_loop_body["decisions"]
        )

        filtered_source = client.get(
            "/api/v1/unified/decisions",
            params={"source_module": "M4", "limit": 200},
        )
        assert filtered_source.status_code == 200
        filtered_source_body = filtered_source.json()
        assert filtered_source_body["total_count"] > 0
        assert all(
            decision["source_module"] == "M4"
            for decision in filtered_source_body["decisions"]
        )
        assert sum(filtered_source_body["loop_counts"].values()) == (
            filtered_source_body["total_count"]
        )

        assert (
            client.get(
                "/api/v1/unified/decisions", params={"source_module": "M9"}
            ).status_code
            == 422
        )
        assert (
            client.get("/api/v1/unified/decisions", params={"limit": 0}).status_code
            == 422
        )
        assert (
            client.get("/api/v1/unified/decisions", params={"limit": 999}).status_code
            == 422
        )


def test_dashboard_client_unified_http_embedded_parity(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "unified_http.sqlite")
    adapter = EcrioAdapterService.from_config(
        db_path=tmp_path / "unified_embedded.sqlite"
    )
    try:
        with TestClient(app) as test_client:
            http_dashboard = DashboardClient.from_http(
                "http://testserver", client=test_client
            )
            embedded_dashboard = DashboardClient.from_adapter(adapter)
            assert http_dashboard.transport_mode == "http"
            assert embedded_dashboard.transport_mode == "embedded"
            http_dashboard.run_scenario("scenario_a")
            embedded_dashboard.run_scenario("scenario_a")

            http_overview = http_dashboard.get_unified_overview()
            embedded_overview = embedded_dashboard.get_unified_overview()
            assert http_overview.feeder_id == embedded_overview.feeder_id == "ieee13"
            assert http_overview.scenario_id == embedded_overview.scenario_id == "scenario_a"
            assert http_overview.step == embedded_overview.step == 95
            assert http_overview.platform_health_score == pytest.approx(
                embedded_overview.platform_health_score
            )
            assert http_overview.platform_status == embedded_overview.platform_status
            assert (
                http_overview.active_feedback_loops
                == embedded_overview.active_feedback_loops
            )
            assert (
                http_overview.total_cross_module_directives
                == embedded_overview.total_cross_module_directives
            )
            assert (
                http_overview.registered_onnx_plugins
                == embedded_overview.registered_onnx_plugins
                == 8
            )
            assert http_overview.safety_invariants == embedded_overview.safety_invariants
            assert http_overview.proprietary_sdk_used is False
            assert embedded_overview.proprietary_sdk_used is False
            assert set(http_overview.module_summaries) == set(
                embedded_overview.module_summaries
            )
            for module in ("M1", "M2", "M3", "M4", "M5"):
                http_summary = dict(http_overview.module_summaries[module])
                embedded_summary = dict(embedded_overview.module_summaries[module])
                http_summary.pop("milp_solve_ms", None)
                embedded_summary.pop("milp_solve_ms", None)
                assert http_summary == embedded_summary

            http_decisions = http_dashboard.get_unified_decisions(limit=200)
            embedded_decisions = embedded_dashboard.get_unified_decisions(limit=200)
            assert http_decisions.total_count == embedded_decisions.total_count
            assert http_decisions.loop_counts == embedded_decisions.loop_counts
            assert http_decisions.decisions == embedded_decisions.decisions

            http_filtered = http_dashboard.get_unified_decisions(
                loop_code="M1_TO_M3_THERMAL_RELIEF",
                source_module="M1",
                limit=5,
            )
            embedded_filtered = embedded_dashboard.get_unified_decisions(
                loop_code="M1_TO_M3_THERMAL_RELIEF",
                source_module="M1",
                limit=5,
            )
            assert http_filtered.total_count == embedded_filtered.total_count > 0
            assert http_filtered.decisions == embedded_filtered.decisions
            assert len(http_filtered.decisions) == 5
    finally:
        adapter.close()


def test_streamlit_unified_overview_tab_renders_without_exception(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.delenv("GRIDMIND_API_URL", raising=False)
    monkeypatch.setenv("GRIDMIND_DB_PATH", str(tmp_path / "unified_dashboard.sqlite"))
    app_test = AppTest.from_file(str(APP_PATH), default_timeout=60)
    app_test.run(timeout=60)
    assert not app_test.exception
    text_parts: list[str] = []
    for attribute in (
        "title",
        "header",
        "subheader",
        "markdown",
        "caption",
        "warning",
        "error",
        "info",
        "success",
        "text",
    ):
        for element in getattr(app_test, attribute, []):
            text_parts.append(str(getattr(element, "value", element)))
    for metric in app_test.metric:
        text_parts.append(f"{metric.label}: {metric.value}")
    text = "\n".join(text_parts)
    for expected in (
        "Unified Operations Overview",
        "Executive Safety Guardrails",
        "Software-Only Digital Twin | Human-in-the-Loop FLISR | "
        "Audit-Only NTL | Generic Open-API Ecrio Emulation",
        "Platform Health Score (0-100)",
        "ONNX Plugins Verified",
        "M1 Fleet Health Index",
        "M2 FLISR Incidents",
        "M3 ToU Savings",
        "M4 WLS Observability",
        "M5 AT&C vs Suspected NTL",
        "Cross-Module Intelligence Fusion Panel",
    ):
        assert expected in text
    assert len(app_test.get("plotly_chart")) >= 6
    assert len(app_test.dataframe) >= 2


def test_handoff_openapi_registry_and_readme_relative_links_integrity() -> None:
    spec = json.loads(
        (HANDOFF_DIR / "openapi_ecrio_compatible.json").read_text(encoding="utf-8")
    )
    paths = spec["paths"]
    assert len(paths) == 33
    assert sum(len(methods) for methods in paths.values()) == 34
    assert {
        "/api/v1/unified/overview",
        "/api/v1/unified/decisions",
    } <= set(paths)
    assert "Unified Platform Intelligence" in {
        tag["name"] for tag in spec["tags"]
    }

    registry = json.loads(
        (HANDOFF_DIR / "model_registry.json").read_text(encoding="utf-8")
    )
    models = registry["models"]
    assert len(models) == 8
    assert registry["proprietary_sdk_used"] is False
    for entry in models:
        assert entry["checksum_verified"] is True
        model_path = ROOT / entry["model_path"]
        manifest_path = ROOT / entry["manifest_path"]
        assert model_path.is_file()
        assert manifest_path.is_file()
        actual = hashlib.sha256(model_path.read_bytes()).hexdigest()
        assert actual == entry["sha256"]
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert manifest["sha256"] == actual
        assert manifest["plugin_id"] == entry["plugin_id"] == entry["name"]

    schemas_dir = HANDOFF_DIR / "schemas"
    for filename in (
        "cross_module_directive.schema.json",
        "unified_platform_health_snapshot.schema.json",
        "unified_decision_log_response.schema.json",
    ):
        schema = json.loads(
            (schemas_dir / filename).read_text(encoding="utf-8")
        )
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    links = re.findall(r"\[[^\]]+\]\(([^)]+)\)", readme)
    assert links
    checked = 0
    for raw in links:
        target = raw.strip().strip("<>")
        if target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        target_path = target.split("#", 1)[0]
        if not target_path:
            continue
        assert (ROOT / target_path).exists(), f"broken README link: {target}"
        checked += 1
    assert checked >= 5
    assert (ROOT / "docs" / "Ecrio.txt").is_file()
    assert (ROOT / "docs" / "Gridmind Technical Proposal.pdf").is_file()


def test_unified_directive_sqlite_persistence_and_safety_schema_locks(
    tmp_path: Path, scenario_b_outputs: list[EdgeStepOutput]
) -> None:
    directives = [
        directive
        for output in scenario_b_outputs
        for directive in output.cross_module_directives
    ]
    assert directives
    by_loop: dict[str, CrossModuleDirective] = {}
    for directive in directives:
        by_loop.setdefault(str(directive.loop_code), directive)
    selected = list(by_loop.values())
    assert len(selected) == len(CROSS_MODULE_LOOP_CODES)
    db_path = tmp_path / "unified_directives.sqlite"
    store = OfflineEdgeStore(db_path)
    try:
        for directive in selected:
            assert store.save_cross_module_directive(directive) is True
        assert store.save_cross_module_directive(selected[0]) is False
        stats = store.get_store_stats()
        assert stats.cross_module_directives == len(selected)
        loaded = store.list_cross_module_directives(limit=1000)
        assert [item.directive_id for item in loaded] == [
            item.directive_id for item in selected
        ]
        frozen = store.list_cross_module_directives(
            loop_code="M2_TO_M3_FAULT_HOLD", limit=1000
        )
        assert frozen
        assert all(
            item.loop_code == "M2_TO_M3_FAULT_HOLD" for item in frozen
        )
        by_source = store.list_cross_module_directives(
            source_module="M2", limit=1000
        )
        assert len(by_source) == len(frozen) * 2
    finally:
        store.close()

    reopened = OfflineEdgeStore(db_path)
    try:
        reloaded = reopened.list_cross_module_directives(limit=1000)
        assert len(reloaded) == len(selected)
        assert reloaded[0].directive_id == selected[0].directive_id
        assert reloaded[0].quantified_impact == selected[0].quantified_impact
    finally:
        reopened.close()

    payload = selected[0].model_dump()
    payload["auto_disconnect"] = True
    with pytest.raises(ValidationError):
        CrossModuleDirective.model_validate(payload)
    with pytest.raises(ValidationError):
        UnifiedPlatformHealthSnapshot.model_validate(
            {
                "safety_invariants": {
                    "software_only": True,
                    "human_in_the_loop_flisr": False,
                    "audit_only_ntl": True,
                    "proprietary_sdk_used": False,
                }
            }
        )
    with pytest.raises(ValidationError):
        UnifiedPlatformHealthSnapshot.model_validate({"proprietary_sdk_used": True})


def test_unified_decision_and_overview_models_validate_json_round_trip(
    scenario_c_outputs: list[EdgeStepOutput],
) -> None:
    final = scenario_c_outputs[-1]
    assert final.unified_health is not None
    snapshot_json = final.unified_health.model_dump_json()
    parsed = UnifiedPlatformHealthSnapshot.model_validate_json(snapshot_json)
    assert parsed == final.unified_health
    directive = next(
        directive
        for output in scenario_c_outputs
        for directive in output.cross_module_directives
    )
    assert CrossModuleDirective.model_validate_json(
        directive.model_dump_json()
    ) == directive
    assert directive.timestamp.tzinfo is not None
    bound_codes = {str(code) for code in CROSS_MODULE_LOOP_CODES}
    assert all(
        str(directive_item.loop_code) in bound_codes
        for output in scenario_c_outputs
        for directive_item in output.cross_module_directives
    )
