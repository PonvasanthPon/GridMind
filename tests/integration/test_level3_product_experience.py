"""Level 3 industrial product integration tests (v3.0.0-ecrio-handover).

Covers the visual digital twin topology, interactive playback and replay
history, all eight bounded disturbance injectors, CSV/JSON/PDF/PNG report
exports across all six scopes, the 5 new product REST routes, dashboard
HTTP/embedded parity, headless Streamlit product UI, launchers and handbook
integrity. Every assertion uses the live deterministic engine; no metric is
mocked.
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from PIL import Image
from pydantic import ValidationError
from streamlit.testing.v1 import AppTest

from gridmind.dashboard.client import DashboardClient
from gridmind.edge_runtime import EcrioAdapterService, create_app
from gridmind.schemas import (
    INJECTION_TYPES,
    REPORT_FORMATS,
    REPORT_SCOPES,
    EngineeringReportPayload,
    ScenarioInjectionRequest,
    SimulationControlRequest,
)
from gridmind.simulation.interactive_controller import InteractiveSimulationController

ROOT = Path(__file__).resolve().parents[2]
APP_PATH = ROOT / "src" / "gridmind" / "dashboard" / "app.py"
HANDOFF_DIR = ROOT / "docs" / "handoff"
HANDBOOK_DIR = ROOT / "docs" / "handbook"
BANNED_TERMS = ("pandapower", "PyTorch")
PLACEHOLDER_MARKERS = ("[TBD]", "[Insert ", "TODO:", "[XX]")


def _finite(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _new_controller(
    feeder_id: str = "ieee13", scenario_id: str = "scenario_a"
) -> InteractiveSimulationController:
    controller = InteractiveSimulationController(project_root=ROOT)
    controller.reset(feeder_id=feeder_id, scenario_id=scenario_id)
    return controller


def _assert_topology_contract(snapshot: Any, expected_feeder: str) -> None:
    assert snapshot.feeder_id == expected_feeder
    assert snapshot.nodes and snapshot.edges
    assert snapshot.telemetry_source == "REAL_TIME_SIMULATED_TELEMETRY"
    assert snapshot.integration_mode == "GENERIC_OPEN_API_EMULATION"
    assert snapshot.proprietary_sdk_used is False
    assert snapshot.auto_disconnect is False
    node_ids = {node.node_id for node in snapshot.nodes}
    assert len(node_ids) == len(snapshot.nodes)
    asset_types = {node.asset_type for node in snapshot.nodes}
    assert {
        "SUBSTATION",
        "TRANSFORMER",
        "BUS",
        "PV_DER",
        "BESS",
        "CONSUMER_LOAD",
    } <= asset_types
    assert asset_types <= {
        "SUBSTATION",
        "TRANSFORMER",
        "BUS",
        "PV_DER",
        "WIND_DER",
        "BESS",
        "CONSUMER_LOAD",
    }
    for node in snapshot.nodes:
        assert _finite(node.x) and _finite(node.y)
        assert _finite(node.voltage_pu) and _finite(node.loading_pct)
        assert node.inspector_details
        assert node.status in {"NORMAL", "WARNING", "CRITICAL", "FAULTED", "OFFLINE"}
        assert node.observability_tier in {"DIRECT_SENSOR", "PSEUDO_ESTIMATED"}
    edge_types = {edge.edge_type for edge in snapshot.edges}
    assert edge_types <= {
        "FEEDER_LINE",
        "TRANSFORMER_LINK",
        "SECTIONALIZING_SWITCH",
        "TIE_SWITCH",
    }
    for edge in snapshot.edges:
        assert edge.from_node in node_ids
        assert edge.to_node in node_ids
        assert _finite(edge.loading_pct) and edge.loading_pct >= 0.0
    assert snapshot.monitored_transformers == sum(
        1 for node in snapshot.nodes if node.asset_type == "TRANSFORMER"
    )
    assert snapshot.summary.monitored_transformers == snapshot.monitored_transformers
    assert snapshot.summary.active_anomalies == snapshot.active_anomalies
    assert snapshot.summary.platform_health_score == snapshot.platform_health_score
    assert 0.0 <= snapshot.platform_health_score <= 100.0
    assert _finite(snapshot.current_network_loading_pct)
    assert _finite(snapshot.estimated_loss_pct)


def _collect_ui_text(app_test: AppTest) -> str:
    parts: list[str] = []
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
            parts.append(str(getattr(element, "value", element)))
    for metric in app_test.metric:
        parts.append(f"{metric.label}: {metric.value}")
    return "\n".join(parts)


# --------------------------------------------------------------------------- #
# 1-2 Digital twin topology snapshots
# --------------------------------------------------------------------------- #
def test_digital_twin_topology_ieee13_contract() -> None:
    with _new_controller("ieee13", "scenario_a") as controller:
        snapshot = controller.topology_snapshot()
        _assert_topology_contract(snapshot, "ieee13")
        assert len(snapshot.nodes) == 39
        assert len(snapshot.edges) == 22
        assert snapshot.summary.active_faults == 0


def test_digital_twin_topology_ieee123_contract() -> None:
    with _new_controller("ieee123", "scenario_c") as controller:
        snapshot = controller.topology_snapshot()
        _assert_topology_contract(snapshot, "ieee123")
        assert len(snapshot.nodes) > 100
        assert "TIE_SWITCH" in {edge.edge_type for edge in snapshot.edges}
        assert "WIND_DER" not in {node.asset_type for node in snapshot.nodes}


# --------------------------------------------------------------------------- #
# 3-4 Playback controls and replay history
# --------------------------------------------------------------------------- #
def test_interactive_playback_controls_and_speed() -> None:
    with InteractiveSimulationController(project_root=ROOT) as controller:
        initial = controller.state()
        assert initial.status == "IDLE"
        assert initial.current_step == 0
        assert initial.total_steps == 96
        assert initial.telemetry_source == "REAL_TIME_SIMULATED_TELEMETRY"
        assert controller.start().status == "RUNNING"
        stepped = controller.step(2)
        assert stepped.current_step == 2
        assert stepped.status == "RUNNING"
        assert len(controller.replay_history()) == 2
        paused = controller.pause()
        assert paused.status == "PAUSED"
        assert controller.step(1).current_step == 3
        assert controller.status == "PAUSED"
        fast = controller.set_speed(5.0)
        assert fast.speed_multiplier == 5.0
        with pytest.raises(ValueError):
            controller.set_speed(3.0)
        with pytest.raises(ValidationError):
            SimulationControlRequest(action="SET_SPEED")
        reset = controller.apply_control(
            SimulationControlRequest(
                action="RESET", feeder_id="ieee123", scenario_id="scenario_b"
            )
        )
        assert reset.status == "IDLE"
        assert reset.current_step == 0
        assert reset.feeder_id == "ieee123"
        assert reset.scenario_id == "scenario_b"
        assert reset.total_steps == 24
        assert reset.active_injections == []
        assert reset.recent_timeline == []
        with pytest.raises(ValueError):
            controller.reset(feeder_id="ieee13", scenario_id="unknown_scenario")


def test_replay_history_records_simulated_telemetry() -> None:
    with _new_controller() as controller:
        result = controller.step(3)
        history = controller.replay_history()
        assert len(history) == 3
        assert len(result.recent_timeline) == 3
        assert [entry.sim_step for entry in history] == [0, 1, 2]
        for entry in history:
            assert entry.feeder_id == "ieee13"
            assert entry.timestamp_utc.tzinfo is not None
            assert _finite(entry.substation_import_kw)
            assert _finite(entry.transformer_hot_spot_c)
            assert _finite(entry.platform_health_score)
            assert 0.0 <= entry.platform_health_score <= 100.0
            assert isinstance(entry.operating_condition, str)
            assert entry.operating_condition
        assert result.latest_health_score == history[-1].platform_health_score


# --------------------------------------------------------------------------- #
# 5-12 All eight interactive scenario injectors
# --------------------------------------------------------------------------- #
def test_inject_transformer_overload_triggers_m1_m3_relief() -> None:
    with _new_controller() as controller:
        response = controller.inject(
            ScenarioInjectionRequest(
                injection_type="TRANSFORMER_OVERLOAD",
                severity=1.0,
                notes="executive demo overload",
            )
        )
        assert response.applied is True
        assert response.telemetry_source == "REAL_TIME_SIMULATED_TELEMETRY"
        assert {"M1", "M3"} <= set(response.responding_modules)
        assert response.requires_operator_approval is True
        assert response.auto_disconnect is False
        assert response.details["load_multiplier_scale"] == pytest.approx(1.45)
        assert float(response.details["max_transformer_loading_pct"]) > 100.0
        assert "M1_TO_M3_THERMAL_RELIEF" in response.responding_directives
        assert response.active_injections
        assert response.active_injections[0].reversible is True
        output = controller.last_output
        assert output is not None
        assert any(risk.risk_level.value != "NORMAL" for risk in output.transformer_risks)


def test_inject_transformer_degradation_diagnoses_cooling_mode() -> None:
    with _new_controller() as controller:
        response = controller.inject(
            ScenarioInjectionRequest(
                injection_type="TRANSFORMER_DEGRADATION", severity=1.0
            )
        )
        assert "M1" in response.responding_modules
        assert response.details["detected_fault_mode"] == "COOLING_DEGRADATION"
        assert float(response.details["cooling_efficiency_factor"]) == pytest.approx(0.55)
        assert float(response.details["hot_spot_c"]) > 80.0
        assert response.auto_disconnect is False
        output = controller.last_output
        assert output is not None
        assert any(
            str(risk.fault_mode) == "COOLING_DEGRADATION"
            for risk in output.transformer_risks
        )


def test_inject_feeder_fault_supports_slg_ll_and_three_phase() -> None:
    for fault_type in ("SLG", "LL", "THREE_PHASE"):
        with _new_controller("ieee123", "scenario_b") as controller:
            response = controller.inject(
                ScenarioInjectionRequest(
                    injection_type="FEEDER_FAULT",
                    target_asset="60",
                    fault_type=fault_type,
                    severity=1.0,
                )
            )
            assert "M2" in response.responding_modules
            assert response.details["fault_detected"] is True
            assert response.details["detected_fault_type"] == fault_type
            assert response.details["requires_operator_approval"] is True
            assert response.details["suspected_section"]
            assert response.auto_disconnect is False
            assert response.new_alert_count >= 0
            output = controller.last_output
            assert output is not None
            assert output.flisr_plan.requires_operator_approval is True
            assert output.flisr_plan.fault_detected is True


def test_inject_renewable_fluctuation_cloud_drop_and_surge() -> None:
    with _new_controller() as controller:
        drop = controller.inject(
            ScenarioInjectionRequest(
                injection_type="RENEWABLE_FLUCTUATION",
                renewable_mode="CLOUD_DROP",
                severity=1.0,
            )
        )
        assert {"M3", "M4"} <= set(drop.responding_modules)
        assert drop.details["pv_scale"] == pytest.approx(0.4)
        assert drop.details["pv_floor_fraction"] == pytest.approx(0.85)
        assert drop.details["voltage_guard_active"] is True
        assert "M4_TO_M3_VOLTAGE_GUARD" in drop.responding_directives
        drop_pv = float(drop.details["pv_generation_kw"])
    with _new_controller() as controller:
        surge = controller.inject(
            ScenarioInjectionRequest(
                injection_type="RENEWABLE_FLUCTUATION",
                renewable_mode="SURGE",
                severity=1.0,
            )
        )
        assert {"M3", "M4"} <= set(surge.responding_modules)
        assert surge.details["pv_scale"] == pytest.approx(1.4)
        assert float(surge.details["pv_generation_kw"]) > drop_pv
        assert surge.auto_disconnect is False


def test_inject_battery_constraint_respects_tightened_bounds() -> None:
    with _new_controller() as controller:
        response = controller.inject(
            ScenarioInjectionRequest(
                injection_type="BATTERY_CONSTRAINT", severity=1.0
            )
        )
        assert "M3" in response.responding_modules
        assert response.details["bess_soc_max_pct"] == pytest.approx(60.0)
        assert response.details["inverter_derate_factor"] == pytest.approx(0.5)
        assert response.details["effective_soc_max_pct"] == pytest.approx(60.0)
        assert response.details["solution_effective_soc_max_pct"] == pytest.approx(60.0)
        assert response.details["constraint_violations"] == 0
        assert response.details["inverter_derate_factor_active"] == pytest.approx(0.5)
        pipeline = controller.pipeline
        assert pipeline is not None
        schedule = pipeline.ems_coordinator.last_schedule
        assert schedule is not None
        assert schedule.soc_bounds_ok is True
        assert schedule.inverter_limits_ok is True
        assert schedule.flex_energy_obligation_ok is True
        assert schedule.no_simultaneous_charge_discharge is True
        assert all(step.projected_soc_pct <= 60.0001 for step in schedule.steps)
        assert all(abs(step.bess_power_kw) <= 150.0001 for step in schedule.steps)


def test_inject_voltage_imbalance_triggers_m4_unbalance_hotspot() -> None:
    with _new_controller("ieee13", "scenario_a") as controller:
        response = controller.inject(
            ScenarioInjectionRequest(
                injection_type="VOLTAGE_IMBALANCE", severity=1.0
            )
        )
        assert "M4" in response.responding_modules
        assert float(response.details["max_vuf_pct"]) >= 2.2
        assert response.details["grid_anomaly_mode"] == "PHASE_UNBALANCE_OR_OVERLOAD"
        output = controller.last_output
        assert output is not None
        assert output.flisr_plan.fault_detected is False
        assert output.grid_audit is not None
        assert output.grid_audit.max_vuf_pct >= 2.2
        assert response.requires_operator_approval is True
        assert response.auto_disconnect is False


def test_inject_energy_theft_discrepancy_is_audit_only() -> None:
    with _new_controller("ieee13", "scenario_a") as controller:
        response = controller.inject(
            ScenarioInjectionRequest(
                injection_type="ENERGY_THEFT_DISCREPANCY",
                severity=1.0,
                notes="metering shortfall audit",
            )
        )
        assert "M5" in response.responding_modules
        assert response.details["auto_disconnect"] is False
        assert response.details["meter_id"] == "611"
        assert response.details["bypass_fraction"] == pytest.approx(0.4)
        assert float(response.details["residual_unaccounted_kwh"]) > 0.0
        assert int(response.details["case_count"]) >= 1
        assert response.auto_disconnect is False
        output = controller.last_output
        assert output is not None
        assert output.ntl_audit is not None
        assert output.ntl_audit.auto_disconnect is False
        assert output.ntl_audit.accounting is not None
        assert output.ntl_audit.accounting.auto_disconnect is False
        assert any(
            account.classification.value == "SUSPECTED_NTL"
            and account.auto_disconnect is False
            for account in output.ntl_audit.suspicious_accounts
        )


def test_inject_communication_interruption_offline_and_bad_data_guard() -> None:
    with _new_controller("ieee13", "scenario_a") as controller:
        response = controller.inject(
            ScenarioInjectionRequest(
                injection_type="COMMUNICATION_INTERRUPTION", severity=1.0
            )
        )
        assert {"M3", "M4", "M5"} <= set(response.responding_modules)
        assert response.details["offline"] is True
        assert str(response.details["bad_data_flags"])
        assert response.details["m4_to_m5_bad_data_guard"] is True
        assert response.details["operating_condition"] == "AUTONOMOUS_OFFLINE_MODE"
        assert int(response.details["offline_wal_pending"]) >= 1
        assert response.details["sensor_bias_pu"] == pytest.approx(0.10)
        assert "M4_TO_M5_BAD_DATA_GUARD" in response.responding_directives
        assert "M4_TO_M1_SENSOR_TRUST" in response.responding_directives
        state = controller.state()
        assert state.cloud_connected is False
        assert state.active_injections
        reset = controller.reset(feeder_id="ieee13", scenario_id="scenario_a")
        assert reset.cloud_connected is True
        assert reset.active_injections == []
        assert reset.current_step == 0


def test_all_eight_injection_types_are_bounded_and_locked() -> None:
    assert len(INJECTION_TYPES) == 8
    for injection_type in INJECTION_TYPES:
        with _new_controller() as controller:
            response = controller.inject(
                ScenarioInjectionRequest(injection_type=injection_type, severity=1.0)
            )
            assert response.injection_type == injection_type
            assert response.responding_modules
            assert set(response.responding_modules) <= {"M1", "M2", "M3", "M4", "M5"}
            assert response.applied is True
            assert response.requires_operator_approval is True
            assert response.auto_disconnect is False
            record = response.active_injections[0]
            assert record.requires_operator_approval is True
            assert record.auto_disconnect is False
            assert record.reversible is True
            assert controller.state().current_step == 1


# --------------------------------------------------------------------------- #
# 13-15 Multi-format engineering reports
# --------------------------------------------------------------------------- #
def test_report_exports_csv_and_json_across_all_scopes(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "reports_csv_json.sqlite")
    with TestClient(app) as client:
        reset = client.post(
            "/api/v1/simulation/control",
            json={"action": "RESET", "feeder_id": "ieee13", "scenario_id": "scenario_a"},
        )
        assert reset.status_code == 200
        step = client.post(
            "/api/v1/simulation/control", json={"action": "STEP", "steps": 2}
        )
        assert step.status_code == 200
        for scope in REPORT_SCOPES:
            csv_response = client.get(f"/api/v1/reports/export/{scope}/csv")
            assert csv_response.status_code == 200
            assert "text/csv" in csv_response.headers["content-type"]
            assert csv_response.headers["content-disposition"] == (
                f'attachment; filename="gridmind_{scope}.csv"'
            )
            rows = list(csv.DictReader(io.StringIO(csv_response.text)))
            assert rows
            assert "scope" in rows[0] and "metric" in rows[0] and "unit" in rows[0]
            assert all(row["scope"] == scope for row in rows)
            assert all(row["proprietary_sdk_used"] == "false" for row in rows)
            assert all(row["auto_disconnect"] == "false" for row in rows)

            json_response = client.get(f"/api/v1/reports/export/{scope}/json")
            assert json_response.status_code == 200
            assert "application/json" in json_response.headers["content-type"]
            assert json_response.headers["content-disposition"] == (
                f'attachment; filename="gridmind_{scope}.json"'
            )
            payload = json.loads(json_response.text)
            assert payload["scope"] == scope
            assert payload["gridmind_version"] == "3.0.0"
            assert payload["telemetry_source"] == "REAL_TIME_SIMULATED_TELEMETRY"
            assert payload["proprietary_sdk_used"] is False
            assert payload["auto_disconnect"] is False
            assert payload["integration_mode"] == "GENERIC_OPEN_API_EMULATION"
            assert isinstance(payload["generated_at"], str)
            assert payload["summary_metrics"]
            assert set(payload["summary_metrics"]) <= set(payload["metric_units"])
            assert isinstance(payload["timeseries"], list)
            assert payload["timeseries"]
            assert payload["safety_disclaimer"]


def test_report_exports_pdf_and_png_across_all_scopes(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "reports_pdf_png.sqlite")
    with TestClient(app) as client:
        reset = client.post(
            "/api/v1/simulation/control",
            json={"action": "RESET", "feeder_id": "ieee13", "scenario_id": "scenario_a"},
        )
        assert reset.status_code == 200
        step = client.post(
            "/api/v1/simulation/control", json={"action": "STEP", "steps": 2}
        )
        assert step.status_code == 200
        injected = client.post(
            "/api/v1/simulation/inject",
            json={"injection_type": "ENERGY_THEFT_DISCREPANCY", "severity": 1.0},
        )
        assert injected.status_code == 200
        for scope in REPORT_SCOPES:
            pdf_response = client.get(f"/api/v1/reports/export/{scope}/pdf")
            assert pdf_response.status_code == 200
            assert pdf_response.headers["content-type"] == "application/pdf"
            assert pdf_response.headers["content-disposition"] == (
                f'attachment; filename="gridmind_{scope}.pdf"'
            )
            pdf_bytes = pdf_response.content
            assert pdf_bytes.startswith(b"%PDF-1.4")
            assert pdf_bytes.strip().endswith(b"%%EOF")
            assert len(pdf_bytes) > 1024
            assert b"xref" in pdf_bytes and b"startxref" in pdf_bytes

            png_response = client.get(f"/api/v1/reports/export/{scope}/png")
            assert png_response.status_code == 200
            assert png_response.headers["content-type"] == "image/png"
            assert png_response.headers["content-disposition"] == (
                f'attachment; filename="gridmind_{scope}.png"'
            )
            png_bytes = png_response.content
            assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
            assert len(png_bytes) > 1024
            with Image.open(io.BytesIO(png_bytes)) as image:
                image.load()
                assert image.format == "PNG"
                assert image.size[0] >= 1000 and image.size[1] >= 600
                assert image.size == (1200, 700)


def test_report_export_invalid_scope_or_format_returns_422(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "reports_invalid.sqlite")
    with TestClient(app) as client:
        assert client.get("/api/v1/reports/export/not_a_scope/csv").status_code == 422
        assert client.get("/api/v1/reports/export/unified/xlsx").status_code == 422
        assert client.get("/api/v1/reports/export/unified/PDF").status_code == 422
        invalid_severity = client.post(
            "/api/v1/simulation/inject",
            json={"injection_type": "TRANSFORMER_OVERLOAD", "severity": 9.0},
        )
        assert invalid_severity.status_code == 422
        invalid_action = client.post(
            "/api/v1/simulation/control", json={"action": "TELEPORT"}
        )
        assert invalid_action.status_code == 422
        invalid_speed = client.post(
            "/api/v1/simulation/control", json={"action": "SET_SPEED"}
        )
        assert invalid_speed.status_code == 422
        unknown_scenario = client.post(
            "/api/v1/simulation/control",
            json={"action": "RESET", "scenario_id": "scenario_x"},
        )
        assert unknown_scenario.status_code == 400


# --------------------------------------------------------------------------- #
# 16 Product REST routes and OpenAPI surface
# --------------------------------------------------------------------------- #
def test_product_rest_routes_and_openapi_38_paths(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "product_api.sqlite")
    with TestClient(app) as client:
        state = client.get("/api/v1/simulation/state")
        assert state.status_code == 200
        state_body = state.json()
        assert state_body["telemetry_source"] == "REAL_TIME_SIMULATED_TELEMETRY"
        assert state_body["status"] == "IDLE"
        assert state_body["total_steps"] == 96
        assert state_body["proprietary_sdk_used"] is False
        assert state_body["auto_disconnect"] is False

        topology = client.get("/api/v1/twin/topology")
        assert topology.status_code == 200
        topo_body = topology.json()
        assert topo_body["nodes"] and topo_body["edges"]
        assert topo_body["summary"]["monitored_transformers"] == 5

        reset = client.post(
            "/api/v1/simulation/control",
            json={"action": "RESET", "feeder_id": "ieee13", "scenario_id": "scenario_a"},
        )
        assert reset.status_code == 200
        start = client.post("/api/v1/simulation/control", json={"action": "START"})
        assert start.json()["status"] == "RUNNING"
        step = client.post(
            "/api/v1/simulation/control", json={"action": "STEP", "steps": 2}
        )
        assert step.json()["current_step"] == 2
        pause = client.post("/api/v1/simulation/control", json={"action": "PAUSE"})
        assert pause.json()["status"] == "PAUSED"
        speed = client.post(
            "/api/v1/simulation/control",
            json={"action": "SET_SPEED", "speed_multiplier": 5.0},
        )
        assert speed.json()["speed_multiplier"] == 5.0

        injected = client.post(
            "/api/v1/simulation/inject",
            json={"injection_type": "BATTERY_CONSTRAINT", "severity": 1.0},
        )
        assert injected.status_code == 200
        inject_body = injected.json()
        assert "M3" in inject_body["responding_modules"]
        assert inject_body["telemetry_source"] == "REAL_TIME_SIMULATED_TELEMETRY"
        assert inject_body["requires_operator_approval"] is True
        assert inject_body["auto_disconnect"] is False
        assert inject_body["details"]["constraint_violations"] == 0

        spec = client.get("/openapi.json").json()
        paths = spec["paths"]
        assert len(paths) == 38
        assert sum(len(methods) for methods in paths.values()) == 39
        product_paths = {
            "/api/v1/twin/topology",
            "/api/v1/simulation/state",
            "/api/v1/simulation/control",
            "/api/v1/simulation/inject",
            "/api/v1/reports/export/{scope}/{fmt}",
        }
        assert product_paths <= set(paths)
        assert {
            "/health",
            "/api/v1/plugins",
            "/api/v1/unified/overview",
            "/api/v1/unified/decisions",
            "/api/v1/scenarios/run",
        } <= set(paths)
        assert "Interactive Product & Reporting" in {
            tag["name"] for tag in spec["tags"]
        }


# --------------------------------------------------------------------------- #
# 17 Dashboard client HTTP / embedded parity
# --------------------------------------------------------------------------- #
def test_dashboard_client_http_embedded_parity(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "parity_http.sqlite")
    adapter = EcrioAdapterService.from_config(
        db_path=tmp_path / "parity_embedded.sqlite"
    )
    try:
        with TestClient(app) as test_client:
            http = DashboardClient.from_http(
                "http://testserver", client=test_client
            )
            embedded = DashboardClient.from_adapter(adapter)
            assert http.transport_mode == "http"
            assert embedded.transport_mode == "embedded"

            http_topo = http.get_digital_twin_topology()
            embedded_topo = embedded.get_digital_twin_topology()
            assert http_topo.feeder_id == embedded_topo.feeder_id == "ieee13"
            assert [node.node_id for node in http_topo.nodes] == [
                node.node_id for node in embedded_topo.nodes
            ]
            assert len(http_topo.edges) == len(embedded_topo.edges)
            assert http_topo.summary.monitored_transformers == (
                embedded_topo.summary.monitored_transformers
            )

            http_reset = http.control_simulation(
                "RESET", feeder_id="ieee13", scenario_id="scenario_a"
            )
            embedded_reset = embedded.control_simulation(
                "RESET", feeder_id="ieee13", scenario_id="scenario_a"
            )
            assert (http_reset.status, http_reset.current_step) == (
                embedded_reset.status,
                embedded_reset.current_step,
            )
            http.control_simulation("START")
            embedded.control_simulation("START")
            http_step = http.control_simulation("STEP", steps=2)
            embedded_step = embedded.control_simulation("STEP", steps=2)
            assert http_step.current_step == embedded_step.current_step == 2
            assert http_step.status == embedded_step.status == "RUNNING"
            http_pause = http.control_simulation("PAUSE")
            embedded_pause = embedded.control_simulation("PAUSE")
            assert http_pause.status == embedded_pause.status == "PAUSED"
            http_speed = http.control_simulation("SET_SPEED", speed_multiplier=5.0)
            embedded_speed = embedded.control_simulation(
                "SET_SPEED", speed_multiplier=5.0
            )
            assert http_speed.speed_multiplier == embedded_speed.speed_multiplier == 5.0

            http_inject = http.inject_scenario_disturbance(
                "FEEDER_FAULT", target_asset="671", fault_type="SLG", severity=1.0
            )
            embedded_inject = embedded.inject_scenario_disturbance(
                "FEEDER_FAULT", target_asset="671", fault_type="SLG", severity=1.0
            )
            assert http_inject.responding_modules == embedded_inject.responding_modules
            assert http_inject.updated_health_score == pytest.approx(
                embedded_inject.updated_health_score
            )
            assert http_inject.details == embedded_inject.details
            assert http_inject.auto_disconnect is False

            for scope in REPORT_SCOPES:
                http_json = json.loads(http.export_report(scope, "json"))
                embedded_json = json.loads(embedded.export_report(scope, "json"))
                assert set(http_json["summary_metrics"]) == set(
                    embedded_json["summary_metrics"]
                )
                assert all(
                    _finite(value)
                    for value in http_json["summary_metrics"].values()
                )
                assert all(
                    _finite(value)
                    for value in embedded_json["summary_metrics"].values()
                )
                assert set(http_json["module_scores"]) == set(
                    embedded_json["module_scores"]
                )
                assert http_json["scope"] == embedded_json["scope"] == scope
                assert http_json["proprietary_sdk_used"] is False
                assert embedded_json["proprietary_sdk_used"] is False
                http_csv = http.export_report(scope, "csv")
                embedded_csv = embedded.export_report(scope, "csv")
                assert http_csv.splitlines()[0] == embedded_csv.splitlines()[0]
                assert len(http_csv.splitlines()) > 1 and len(embedded_csv.splitlines()) > 1

            for fmt in REPORT_FORMATS:
                http_bytes = http.export_report("unified", fmt)
                embedded_bytes = embedded.export_report("unified", fmt)
                assert http_bytes and embedded_bytes
                if fmt == "pdf":
                    assert http_bytes.startswith(b"%PDF-1.4")
                    assert embedded_bytes.startswith(b"%PDF-1.4")
                elif fmt == "png":
                    assert http_bytes.startswith(b"\x89PNG\r\n\x1a\n")
                    assert embedded_bytes.startswith(b"\x89PNG\r\n\x1a\n")

            http_state = http.get_simulation_state()
            embedded_state = embedded.get_simulation_state()
            assert http_state.current_step == embedded_state.current_step == 3
            assert len(http_state.active_injections) == len(
                embedded_state.active_injections
            )
    finally:
        adapter.close()


# --------------------------------------------------------------------------- #
# 18 Headless Streamlit product UI
# --------------------------------------------------------------------------- #
def test_streamlit_product_home_digital_twin_apptest(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.delenv("GRIDMIND_API_URL", raising=False)
    monkeypatch.setenv("GRIDMIND_DB_PATH", str(tmp_path / "product_app.sqlite"))
    app_test = AppTest.from_file(str(APP_PATH), default_timeout=120)
    app_test.run(timeout=120)
    assert not app_test.exception
    initial_text = _collect_ui_text(app_test)
    for expected in (
        "GRIDMIND — Distribution Grid Intelligence Platform",
        "Real-Time Simulated Telemetry — 100% Software-Only Digital Twin | "
        "Decision Support Only",
        "Overall Grid Health (0-100)",
        "Monitored Transformers",
        "Active Anomalies",
        "Current Network Loading (%)",
        "Renewable Generation (kW)",
        "Battery SoC & Status",
        "Active Faults",
        "Estimated Distribution Losses (AT&C % / NTL %)",
        "Interactive Visual Distribution Grid Digital Twin Map",
        "Asset Inspector",
        "Interactive Simulation & Scenario Injection Control Panel",
        "8-Scenario Disturbance Injector",
        "Analytical Report Download Center (Unified + M1-M5)",
    ):
        assert expected in initial_text
    assert len(app_test.get("download_button")) >= 24
    assert app_test.selectbox(key="asset_inspector_select")
    assert len(app_test.get("plotly_chart")) >= 8

    app_test.button(key="home_sim_step_1").click().run(timeout=120)
    assert not app_test.exception
    scrubbers = [
        slider for slider in app_test.slider if slider.key == "home_replay_scrubber"
    ]
    assert scrubbers
    assert "Replay Scrubber" in str(getattr(scrubbers[0], "label", ""))
    stepped_text = _collect_ui_text(app_test)
    assert "Replay Step" in stepped_text

    app_test.button(key="home_inject_button").click().run(timeout=120)
    assert not app_test.exception
    injected_text = _collect_ui_text(app_test)
    assert "Injection TRANSFORMER_OVERLOAD executed at step" in injected_text
    assert "responding modules:" in injected_text
    assert "Active Injections" in injected_text
    assert "Replay Step" in injected_text


# --------------------------------------------------------------------------- #
# 19 Launcher, packaging, handoff and handbook integrity
# --------------------------------------------------------------------------- #
def test_launcher_docker_requirements_and_handbook_integrity() -> None:
    launcher_files = (
        ROOT / "launcher" / "start.sh",
        ROOT / "launcher" / "stop.sh",
        ROOT / "launcher" / "start.bat",
        ROOT / "launcher" / "stop.bat",
        ROOT / "requirements.txt",
    )
    for path in launcher_files:
        assert path.is_file(), f"missing launcher artifact: {path}"
        assert path.stat().st_size > 0

    start_sh = (ROOT / "launcher" / "start.sh").read_text(encoding="utf-8")
    stop_sh = (ROOT / "launcher" / "stop.sh").read_text(encoding="utf-8")
    start_bat = (ROOT / "launcher" / "start.bat").read_text(encoding="utf-8")
    stop_bat = (ROOT / "launcher" / "stop.bat").read_text(encoding="utf-8")
    assert "docker compose" in start_sh
    assert "scripts/run_local_stack.py" in start_sh
    assert "docker compose down" in stop_sh
    assert "docker compose" in start_bat and "run_local_stack.py" in start_bat
    assert ".venv\\Scripts\\python.exe" in start_bat
    assert "docker compose down" in stop_bat

    bash_check = subprocess.run(
        ["bash", "-n", "launcher/start.sh", "launcher/stop.sh"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert bash_check.returncode == 0, bash_check.stderr
    dry_run = subprocess.run(
        ["bash", "launcher/start.sh", "--local", "--dry-run"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert dry_run.returncode == 0, dry_run.stderr
    assert "http://127.0.0.1:8000/docs" in dry_run.stdout
    assert "http://127.0.0.1:8501" in dry_run.stdout
    assert "gridmind.edge_runtime.api:create_app" in dry_run.stdout

    compose = yaml.safe_load(
        (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    )
    services = compose["services"]
    assert set(services) == {"mosquitto", "edge-api", "dashboard"}
    assert "healthcheck" in services["edge-api"]
    assert "healthcheck" in services["dashboard"]
    assert "gridmind_runtime_data" in compose["volumes"]
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "org.opencontainers.image.version=\"3.0.0\"" in dockerfile
    assert "HEALTHCHECK" in dockerfile

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    declared = set(pyproject["project"]["dependencies"])
    requirement_lines = {
        line.strip()
        for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    assert requirement_lines == declared
    requirements_text = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    for banned in BANNED_TERMS:
        assert banned.lower() not in requirements_text.lower()

    expected_handbooks = (
        "01_INSTALLATION_AND_USER_MANUAL.md",
        "02_TECHNICAL_DESIGN_AND_POWER_MODELLING.md",
        "03_AI_ML_AND_TESTING_VALIDATION_REPORT.md",
        "04_LIMITATIONS_ASSUMPTIONS_AND_INDUSTRIAL_DEPLOYMENT.md",
    )
    for filename in expected_handbooks:
        path = HANDBOOK_DIR / filename
        assert path.is_file(), f"missing handbook: {filename}"
        content = path.read_text(encoding="utf-8")
        assert len(content) > 3000
        for marker in PLACEHOLDER_MARKERS:
            assert marker not in content
        for banned in BANNED_TERMS:
            assert banned.lower() not in content.lower()
    handbook_01 = (HANDBOOK_DIR / expected_handbooks[0]).read_text(encoding="utf-8")
    handbook_02 = (HANDBOOK_DIR / expected_handbooks[1]).read_text(encoding="utf-8")
    handbook_03 = (HANDBOOK_DIR / expected_handbooks[2]).read_text(encoding="utf-8")
    handbook_04 = (HANDBOOK_DIR / expected_handbooks[3]).read_text(encoding="utf-8")
    assert "15-Minute Live Executive Demonstration Script" in handbook_01
    assert "C57.91-2011" in handbook_02 and "HiGHS" in handbook_02
    assert "0.0272 ms" in handbook_03 and "453" in handbook_03
    assert "Capability Matrix" in handbook_04

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "Quick Launch (`launcher/`)" in readme
    assert "v3.0.0-ecrio-handover" in readme
    assert "38 paths / 39 operations" in readme
    for marker in PLACEHOLDER_MARKERS:
        assert marker not in readme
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
    assert checked >= 12
    for filename in expected_handbooks:
        assert filename in readme

    for openapi_name in ("openapi.json", "openapi_ecrio_compatible.json"):
        spec = json.loads((HANDOFF_DIR / openapi_name).read_text(encoding="utf-8"))
        assert len(spec["paths"]) == 38
        assert sum(len(methods) for methods in spec["paths"].values()) == 39
        assert "/api/v1/twin/topology" in spec["paths"]
    registry = json.loads(
        (HANDOFF_DIR / "model_registry.json").read_text(encoding="utf-8")
    )
    assert len(registry["models"]) == 8
    assert all(entry["checksum_verified"] for entry in registry["models"])
    schema_names = {
        path.name
        for path in (HANDOFF_DIR / "schemas").glob("*.schema.json")
    }
    assert len(schema_names) == 13
    assert {
        "digital_twin_topology_snapshot.schema.json",
        "interactive_simulation_state_response.schema.json",
        "scenario_injection_response.schema.json",
    } <= schema_names
    assert EngineeringReportPayload.model_validate(
        EngineeringReportPayload(scope="unified").model_dump()
    ).proprietary_sdk_used is False
