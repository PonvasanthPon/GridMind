"""Pillar 4 integration tests: Module 4 REST API, dashboard client and Streamlit UI."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from gridmind.dashboard.client import DashboardClient
from gridmind.edge_runtime import EcrioAdapterService, create_app

ROOT = Path(__file__).resolve().parents[2]
APP_PATH = ROOT / "src" / "gridmind" / "dashboard" / "app.py"


def _all_ui_text(app: AppTest) -> str:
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
        for element in getattr(app, attribute, []):
            value = getattr(element, "value", element)
            parts.append(str(value))
    for metric in app.metric:
        parts.append(f"{metric.label}: {metric.value}")
    return "\n".join(parts)


def test_grid_monitoring_rest_routes_openapi_and_observability_filters(
    tmp_path: Path,
) -> None:
    app = create_app(db_path=tmp_path / "pillar4_api.sqlite")
    with TestClient(app) as client:
        initial_state = client.get("/api/v1/grid/state")
        assert initial_state.status_code == 200
        initial_body = initial_state.json()
        assert initial_body["integration_mode"] == "GENERIC_OPEN_API_EMULATION"
        assert initial_body["proprietary_sdk_used"] is False
        assert initial_body["anomaly_classification"]["plugin_id"] == "grid_anomaly_detector"

        initial_obs = client.get("/api/v1/grid/observability")
        assert initial_obs.status_code == 200
        assert initial_obs.json()["buses"] == []

        paths = client.get("/openapi.json").json()["paths"]
        assert len(paths) == 33
        assert sum(len(methods) for methods in paths.values()) == 34
        assert {
            "/api/v1/grid/state",
            "/api/v1/grid/observability",
            "/api/v1/grid/topology/audit",
        } <= set(paths)
        schema = client.get("/openapi.json").json()
        assert "Grid Monitoring & State Estimation (Module 4)" in {
            tag["name"] for tag in schema["tags"]
        }

        run = client.post(
            "/api/v1/scenarios/run", json={"scenario_id": "scenario_a"}
        )
        assert run.status_code == 200
        assert run.json()["steps_executed"] == 96

        state_response = client.get("/api/v1/grid/state")
        assert state_response.status_code == 200
        state = state_response.json()
        assert state["feeder_id"] == "ieee13"
        assert state["step"] == 95
        assert state["integration_mode"] == "GENERIC_OPEN_API_EMULATION"
        assert state["proprietary_sdk_used"] is False
        summary = state["observability_summary"]
        assert summary["total_buses"] == (
            summary["direct_sensor_buses"] + summary["pseudo_estimated_buses"]
        )
        assert summary["direct_observability_pct"] == pytest.approx(
            100.0 * summary["direct_sensor_buses"] / summary["total_buses"]
        )
        counts = summary["source_counts"]
        assert (
            counts["substation_count"]
            + counts["transformer_count"]
            + counts["smart_meter_count"]
            + counts["pseudo_count"]
        ) > 0
        assert (
            summary["mean_posterior_sigma_direct_pu"]
            < summary["mean_posterior_sigma_pseudo_pu"]
        )
        assert state["wls_metrics"]["converged"] is True
        assert state["wls_metrics"]["solve_time_ms"] >= 0.0
        assert state["wls_metrics"]["chi_square_threshold"] > 0.0
        assert state["voltage_summary"]["v_min_pu"] <= state["voltage_summary"]["v_max_pu"]
        assert state["anomaly_classification"]["plugin_id"] == "grid_anomaly_detector"
        assert isinstance(state["ecrio_alerts"], list)
        assert isinstance(state["top_unbalanced_buses"], list)
        assert isinstance(state["emerging_constraints"], list)
        assert isinstance(state["bad_data_candidates"], list)
        assert isinstance(state["reverse_power_flow_branches"], list)

        obs_response = client.get("/api/v1/grid/observability")
        assert obs_response.status_code == 200
        obs = obs_response.json()
        assert obs["feeder_id"] == "ieee13"
        assert len(obs["buses"]) == obs["total_buses"]
        assert obs["direct_sensor_buses"] + obs["pseudo_estimated_buses"] == obs["total_buses"]
        assert any(bus["observability_tier"] == "DIRECT_SENSOR" for bus in obs["buses"])
        assert any(bus["observability_tier"] == "PSEUDO_ESTIMATED" for bus in obs["buses"])
        direct_only = client.get(
            "/api/v1/grid/observability", params={"tier": "DIRECT_SENSOR"}
        )
        assert direct_only.status_code == 200
        assert all(
            bus["observability_tier"] == "DIRECT_SENSOR"
            for bus in direct_only.json()["buses"]
        )
        pseudo_only = client.get(
            "/api/v1/grid/observability", params={"tier": "PSEUDO_ESTIMATED"}
        )
        assert pseudo_only.status_code == 200
        assert all(
            bus["observability_tier"] == "PSEUDO_ESTIMATED"
            for bus in pseudo_only.json()["buses"]
        )
        violations_only = client.get(
            "/api/v1/grid/observability", params={"only_violations": "true"}
        )
        assert violations_only.status_code == 200
        assert all(
            bus["ansi_status"] != "NORMAL"
            for bus in violations_only.json()["buses"]
        )
        invalid_tier = client.get(
            "/api/v1/grid/observability", params={"tier": "UNKNOWN"}
        )
        assert invalid_tier.status_code == 422

        plugins = client.get("/api/v1/plugins").json()
        assert len(plugins) == 8
        detector = next(
            item for item in plugins if item["plugin_name"] == "grid_anomaly_detector"
        )
        assert detector["inference_count"] == 96
        assert detector["error_count"] == 0
        assert detector["checksum_verified"] is True


def test_grid_topology_audit_modes_and_http_422_validation(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "pillar4_audit.sqlite")
    with TestClient(app) as client:
        live = client.post(
            "/api/v1/grid/topology/audit", json={"mode": "LIVE_CHECK"}
        )
        assert live.status_code == 200
        live_body = live.json()
        assert live_body["audit_mode"] == "LIVE_CHECK"
        assert live_body["chi_square_passed"] is True
        assert live_body["topology_consistent"] is True
        assert live_body["anomaly_mode"] == "NORMAL_STATE"
        assert live_body["ecrio_alert_payload"]["proprietary_sdk_used"] is False
        assert live_body["proprietary_sdk_used"] is False

        bias = client.post(
            "/api/v1/grid/topology/audit",
            json={
                "mode": "INJECT_SENSOR_BIAS",
                "target_bus": "632",
                "bias_pu": 0.10,
            },
        )
        assert bias.status_code == 200
        bias_body = bias.json()
        assert bias_body["anomaly_mode"] == "SENSOR_BAD_DATA_OR_BIAS"
        assert bias_body["topology_consistent"] is True
        assert bias_body["topology_candidates"] == []
        assert bias_body["bad_data_candidates"]
        top_bad = bias_body["bad_data_candidates"][0]
        assert top_bad["bus_id"] == "632"
        assert top_bad["is_bad_data"] is True
        assert top_bad["normalized_residual"] > 3.5
        assert bias_body["max_lnr"] > 3.5
        assert bias_body["recommended_action"]
        assert bias_body["ecrio_alert_payload"]["interface_tag"] == "iota-dm"

        switch = client.post(
            "/api/v1/grid/topology/audit",
            json={
                "mode": "INJECT_SWITCH_MISMATCH",
                "target_switch": "Line.671692",
            },
        )
        assert switch.status_code == 200
        switch_body = switch.json()
        assert switch_body["anomaly_mode"] == "TOPOLOGY_MISMATCH"
        assert switch_body["topology_consistent"] is False
        assert switch_body["topology_candidates"]
        top_switch = switch_body["topology_candidates"][0]
        assert top_switch["switch_id"] == "Line.671692"
        assert top_switch["assumed_state"] == "CLOSED"
        assert top_switch["inferred_state"] == "OPEN"
        assert top_switch["confidence"] >= 0.55
        assert top_switch["evidence"]
        assert switch_body["ecrio_alert_payload"]["severity"] in {"HIGH", "CRITICAL"}

        out_of_range_high = client.post(
            "/api/v1/grid/topology/audit",
            json={"mode": "INJECT_SENSOR_BIAS", "target_bus": "632", "bias_pu": 0.5},
        )
        assert out_of_range_high.status_code == 422
        out_of_range_low = client.post(
            "/api/v1/grid/topology/audit",
            json={"mode": "INJECT_SENSOR_BIAS", "target_bus": "632", "bias_pu": -0.5},
        )
        assert out_of_range_low.status_code == 422
        invalid_mode = client.post(
            "/api/v1/grid/topology/audit", json={"mode": "NOT_A_MODE"}
        )
        assert invalid_mode.status_code == 422


def test_dashboard_grid_client_http_embedded_parity(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "pillar4_http.sqlite")
    adapter = EcrioAdapterService.from_config(db_path=tmp_path / "pillar4_embed.sqlite")
    with TestClient(app) as test_client:
        http_client = DashboardClient.from_http(
            "http://testserver", client=test_client
        )
        embedded_client = DashboardClient.from_adapter(adapter)
        try:
            assert http_client.transport_mode == "http"
            assert embedded_client.transport_mode == "embedded"
            http_client.run_scenario("scenario_b")
            embedded_client.run_scenario("scenario_b")

            http_state = http_client.get_grid_state()
            embedded_state = embedded_client.get_grid_state()
            assert http_state.feeder_id == embedded_state.feeder_id == "ieee123"
            assert http_state.step == embedded_state.step == 23
            assert (
                http_state.observability_summary.total_buses
                == embedded_state.observability_summary.total_buses
            )
            assert (
                http_state.observability_summary.direct_sensor_buses
                == embedded_state.observability_summary.direct_sensor_buses
            )
            assert http_state.anomaly_classification.mode == (
                embedded_state.anomaly_classification.mode
            )
            assert http_state.topology_consistent == embedded_state.topology_consistent
            assert http_state.proprietary_sdk_used is False
            assert embedded_state.proprietary_sdk_used is False

            http_obs = http_client.get_grid_observability()
            embedded_obs = embedded_client.get_grid_observability()
            assert len(http_obs.buses) == len(embedded_obs.buses) == http_obs.total_buses
            assert [bus.bus_id for bus in http_obs.buses] == [
                bus.bus_id for bus in embedded_obs.buses
            ]
            assert http_obs.buses == embedded_obs.buses
            assert http_obs.source_counts == embedded_obs.source_counts

            http_audit = http_client.run_topology_audit(
                mode="INJECT_SENSOR_BIAS", target_bus="106", bias_pu=0.10
            )
            embedded_audit = embedded_client.run_topology_audit(
                mode="INJECT_SENSOR_BIAS", target_bus="106", bias_pu=0.10
            )
            assert http_audit.audit_mode == embedded_audit.audit_mode
            assert http_audit.anomaly_mode == embedded_audit.anomaly_mode == (
                "SENSOR_BAD_DATA_OR_BIAS"
            )
            assert http_audit.topology_consistent == embedded_audit.topology_consistent
            assert http_audit.bad_data_candidates[0].bus_id == "106"
            assert embedded_audit.bad_data_candidates[0].bus_id == "106"
            assert http_audit.ecrio_alert_payload.interface_tag == (
                embedded_audit.ecrio_alert_payload.interface_tag
            )
        finally:
            http_client.close()
            embedded_client.close()
            adapter.close()


def test_streamlit_m4_grid_monitoring_tab_renders_and_runs_audit(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.delenv("GRIDMIND_API_URL", raising=False)
    monkeypatch.setenv("GRIDMIND_DB_PATH", str(tmp_path / "pillar4_dashboard.sqlite"))
    app_test = AppTest.from_file(str(APP_PATH), default_timeout=60)
    app_test.run(timeout=60)
    assert not app_test.exception

    app_test.selectbox(key="scenario_select").select("scenario_b").run(timeout=60)
    assert not app_test.exception
    app_test.button(key="run_scenario").click().run(timeout=120)
    assert not app_test.exception
    app_test.slider(key="sim_step").set_value(8).run(timeout=60)
    assert not app_test.exception

    text = _all_ui_text(app_test)
    for expected in (
        "Intelligent Distribution Grid Monitoring & Three-Phase State Estimation (M4)",
        "Direct Observability (%)",
        "WLS Solve Time & RMSE (p.u.)",
        "Voltage Violations (Total / Unmetered Caught)",
        "Max Phase Unbalance (VUF %)",
        "Reverse Power Flow Branches",
        "7th ONNX Anomaly Status",
        "grid_anomaly_detector",
        "Constraint & Hotspot Tables",
        "Phase Unbalance Hotspots",
        "Reverse Power Flow Branches",
        "Emerging Thermal / Loading Constraints",
        "Bad-Data Localization & Switch Topology Consistency",
        "Interactive Topology & Bad-Data Audit (Read-Only)",
        "Topology consistent: True",
        "integration_mode=GENERIC_OPEN_API_EMULATION",
        "proprietary_sdk_used: False",
    ):
        assert expected in text
    charts = app_test.get("plotly_chart")
    assert len(charts) >= 6

    app_test.selectbox(key="grid_audit_mode").select("INJECT_SENSOR_BIAS").run(
        timeout=60
    )
    assert not app_test.exception
    app_test.text_input(key="grid_audit_target_bus").set_value("106").run(timeout=60)
    assert not app_test.exception
    app_test.button(key="run_grid_topology_audit").click().run(timeout=120)
    assert not app_test.exception
    audit_text = _all_ui_text(app_test)
    assert "anomaly=SENSOR_BAD_DATA_OR_BIAS" in audit_text
    assert "Anomaly Mode" in audit_text
    assert "Recommended action:" in audit_text
    assert "iota-dm" in audit_text
