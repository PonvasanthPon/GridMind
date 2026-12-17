"""Pillar 3 integration tests: microgrid API, offline WAL autonomy, dashboard."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from gridmind.dashboard.client import DashboardClient
from gridmind.edge_runtime import (
    EcrioAdapterService,
    MicrogridModeRequest,
    ScenarioRunRequest,
    SimulatedCloudSink,
    create_app,
)
from gridmind.schemas import MicrogridAdvisorySyncStatus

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


def test_microgrid_rest_routes_and_mode_validation(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "microgrid_api.sqlite")
    with TestClient(app) as client:
        status = client.get("/api/v1/microgrid/status")
        assert status.status_code == 200
        body = status.json()
        assert body["cloud_connected"] is True
        assert body["offline_autonomy_active"] is False
        assert body["operating_condition"] == "NORMAL_GRID_CONNECTED"
        assert body["integration_mode"] == "GENERIC_OPEN_API_EMULATION"
        assert body["proprietary_sdk_used"] is False
        assert body["bess_soc_min_effective_pct"] == pytest.approx(15.0)
        assert body["forecast_plugin_id"] == "microgrid_renewable_forecast"

        schedule = client.get("/api/v1/microgrid/schedule")
        assert schedule.status_code == 200
        schedule_body = schedule.json()
        assert len(schedule_body["steps"]) == 16
        assert schedule_body["horizon_steps"] == 16
        assert schedule_body["solver_status"] == "NO_SOLUTION"
        assert schedule_body["forecast_plugin_id"] == "microgrid_renewable_forecast"
        assert schedule_body["proprietary_sdk_used"] is False
        assert set(schedule_body["constraints_verified"]) == {
            "soc_bounds_ok",
            "inverter_limits_ok",
            "flex_energy_obligation_ok",
            "no_simultaneous_charge_discharge",
        }

        invalid_low = client.post(
            "/api/v1/microgrid/mode",
            json={
                "cloud_connected": False,
                "offline_soc_reserve_pct": 10.0,
                "operator_id": "op-1",
                "reason": "bad low",
            },
        )
        assert invalid_low.status_code == 422
        invalid_high = client.post(
            "/api/v1/microgrid/mode",
            json={
                "cloud_connected": False,
                "offline_soc_reserve_pct": 50.01,
                "operator_id": "op-1",
                "reason": "bad high",
            },
        )
        assert invalid_high.status_code == 422
        invalid_operator = client.post(
            "/api/v1/microgrid/mode",
            json={"cloud_connected": False, "operator_id": ""},
        )
        assert invalid_operator.status_code == 422

        offline = client.post(
            "/api/v1/microgrid/mode",
            json={
                "cloud_connected": False,
                "offline_soc_reserve_pct": 30.0,
                "tariff_override_mode": "PEAK_EVENT",
                "operator_id": "op-1",
                "reason": "planned WAN outage",
            },
        )
        assert offline.status_code == 200
        offline_body = offline.json()
        assert offline_body["cloud_connected"] is False
        assert offline_body["offline_autonomy_active"] is True
        assert offline_body["operating_condition"] == "AUTONOMOUS_OFFLINE_MODE"
        assert offline_body["bess_soc_min_effective_pct"] == pytest.approx(30.0)
        assert offline_body["tariff_override_mode"] == "PEAK_EVENT"
        assert offline_body["proprietary_sdk_used"] is False
        assert offline_body["active_recommendations"]

        persisted = client.get("/api/v1/microgrid/status").json()
        assert persisted["cloud_connected"] is False
        assert persisted["bess_soc_min_effective_pct"] == pytest.approx(30.0)

        restored = client.post(
            "/api/v1/microgrid/mode",
            json={
                "cloud_connected": True,
                "tariff_override_mode": "STANDARD_TOU",
                "operator_id": "op-1",
                "reason": "WAN restored",
            },
        )
        assert restored.status_code == 200
        assert restored.json()["cloud_connected"] is True
        assert restored.json()["bess_soc_min_effective_pct"] == pytest.approx(15.0)

        paths = client.get("/openapi.json").json()["paths"]
        assert len(paths) == 24
        assert sum(len(methods) for methods in paths.values()) == 25
        assert {
            "/api/v1/microgrid/status",
            "/api/v1/microgrid/schedule",
            "/api/v1/microgrid/mode",
        } <= set(paths)


def test_scenario_c_microgrid_status_schedule_and_sixth_plugin_metrics(
    tmp_path: Path,
) -> None:
    app = create_app(db_path=tmp_path / "scenario_c_microgrid.sqlite")
    with TestClient(app) as client:
        run = client.post("/api/v1/scenarios/run", json={"scenario_id": "scenario_c"})
        assert run.status_code == 200
        assert run.json()["steps_executed"] == 96

        status = client.get("/api/v1/microgrid/status").json()
        assert status["feeder_id"] == "ieee123"
        assert status["sim_step"] == 95
        assert status["cloud_connected"] is True
        assert status["operating_condition"] in {
            "NORMAL_GRID_CONNECTED",
            "CURTAILMENT_PRESSURE",
        }
        assert status["wind_enabled"] is False
        assert status["energy_obligation_met"] is True
        assert status["cumulative_savings_usd"] > 0.0
        assert status["bess_efc_cumulative"] > 0.0
        assert status["renewable_self_consumption_pct"] >= 0.0
        assert status["flexible_load_kw"] >= 0.0
        assert status["integration_mode"] == "GENERIC_OPEN_API_EMULATION"
        assert status["proprietary_sdk_used"] is False
        assert status["active_recommendations"]

        schedule = client.get("/api/v1/microgrid/schedule").json()
        assert len(schedule["steps"]) == 16
        assert schedule["horizon_steps"] == 16
        assert schedule["solver_status"] in {"OPTIMAL", "OPTIMAL_BINARY_FALLBACK"}
        assert schedule["milp_solve_ms"] < 25.0
        assert schedule["forecast_plugin_id"] == "microgrid_renewable_forecast"
        assert all(schedule["constraints_verified"].values())
        offsets = [step["step_offset"] for step in schedule["steps"]]
        assert offsets == list(range(16))
        assert all(step["load_forecast_kw"] > 0.0 for step in schedule["steps"])
        assert all(0.0 <= step["projected_soc_pct"] <= 100.0 for step in schedule["steps"])

        plugins = {
            entry["plugin_name"]: entry for entry in client.get("/api/v1/plugins").json()
        }
        assert len(plugins) == 6
        assert plugins["microgrid_renewable_forecast"]["inference_count"] == 96
        assert plugins["microgrid_renewable_forecast"]["error_count"] == 0
        assert plugins["microgrid_renewable_forecast"]["checksum_verified"] is True
        assert plugins["pv_load_forecast"]["inference_count"] == 96

        # Enable microgrid wind mode (runtime OpenDSS injection at IEEE123 bus 67)
        mode = client.post(
            "/api/v1/microgrid/mode",
            json={
                "cloud_connected": True,
                "operator_id": "op-wind",
                "reason": "enable microgrid wind",
                "wind_enabled": True,
            },
        )
        assert mode.status_code == 200
        assert mode.json()["wind_enabled"] is True
        wind_run = client.post(
            "/api/v1/scenarios/run", json={"scenario_id": "scenario_b"}
        )
        assert wind_run.status_code == 200
        wind_status = client.get("/api/v1/microgrid/status").json()
        assert wind_status["wind_enabled"] is True
        assert wind_status["wind_available_kw"] > 0.0
        assert wind_status["wind_dispatched_kw"] > 0.0
        wind_schedule = client.get("/api/v1/microgrid/schedule").json()
        assert max(step["wind_forecast_kw"] for step in wind_schedule["steps"]) > 0.0
        plugin_after = {
            entry["plugin_name"]: entry for entry in client.get("/api/v1/plugins").json()
        }
        assert plugin_after["microgrid_renewable_forecast"]["inference_count"] == 120


def test_offline_microgrid_advisory_wal_queue_and_zero_drop_sync(
    tmp_path: Path,
) -> None:
    adapter = EcrioAdapterService.from_config(db_path=tmp_path / "offline_mg.sqlite")
    try:
        summary = adapter.run_scenario(
            ScenarioRunRequest(
                scenario_id="scenario_b",
                disconnect_step=8,
                reconnect_step=16,
            )
        )
        assert summary.steps_executed == 24
        assert summary.microgrid_advisories_buffered == 24
        assert summary.microgrid_advisories_synced == 24
        assert summary.microgrid_advisories_dropped == 0
        assert summary.microgrid_advisories_duplicates == 0
        assert summary.microgrid_advisories_pending == 0
        advisories = adapter.store.list_microgrid_advisories(limit=200)
        assert len(advisories) == 24
        assert {item.interface_tag for item in advisories} == {
            "iota-e",
            "iota-dm",
            "iota-dg",
        }
        assert all(
            item.sync_status is MicrogridAdvisorySyncStatus.SYNCED
            for item in advisories
        )
        assert all(item.idempotency_key for item in advisories)
        assert len({item.advisory_id for item in advisories}) == 24
        assert adapter.store.pending_microgrid_advisory_count() == 0
        assert isinstance(adapter.cloud_sink, SimulatedCloudSink)
        sink = adapter.cloud_sink
        assert len(sink.delivered_microgrid_advisories) == 24
        assert sink.microgrid_duplicate_delivery_count == 0

        # Mode change while offline queues an iota-dm advisory and tightens reserve.
        offline_status = adapter.set_microgrid_mode(
            MicrogridModeRequest(
                cloud_connected=False,
                offline_soc_reserve_pct=35.0,
                operator_id="op-offline",
                reason="simulate local edge autonomy",
            )
        )
        assert offline_status.cloud_connected is False
        assert offline_status.offline_autonomy_active is True
        assert offline_status.bess_soc_min_effective_pct == pytest.approx(35.0)
        assert offline_status.operating_condition == "AUTONOMOUS_OFFLINE_MODE"
        assert offline_status.pending_offline_advisories == 1
        mode_events = [
            item
            for item in adapter.store.list_microgrid_advisories(
                sync_status=MicrogridAdvisorySyncStatus.PENDING, limit=20
            )
            if item.condition == "MICROGRID_MODE_CHANGE"
        ]
        assert len(mode_events) == 1
        assert mode_events[0].interface_tag == "iota-dm"
        assert "op-offline" in mode_events[0].message

        restored = adapter.set_microgrid_mode(
            MicrogridModeRequest(
                cloud_connected=True,
                operator_id="op-offline",
                reason="restore cloud sync",
            )
        )
        assert restored.cloud_connected is True
        assert restored.pending_offline_advisories == 0
        assert adapter.store.pending_microgrid_advisory_count() == 0
        assert adapter.get_microgrid_status().bess_soc_min_effective_pct == (
            pytest.approx(15.0)
        )
    finally:
        adapter.close()


def test_dashboard_client_http_embedded_microgrid_parity(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "http_mg.sqlite")
    adapter = EcrioAdapterService.from_config(db_path=tmp_path / "embedded_mg.sqlite")
    with TestClient(app) as test_client:
        http_client = DashboardClient.from_http("http://testserver", client=test_client)
        embedded_client = DashboardClient.from_adapter(adapter)
        try:
            http_status = http_client.get_microgrid_status()
            embedded_status = embedded_client.get_microgrid_status()
            assert http_status.cloud_connected == embedded_status.cloud_connected
            assert http_status.bess_soc_min_effective_pct == pytest.approx(
                embedded_status.bess_soc_min_effective_pct
            )
            assert http_status.operating_condition == embedded_status.operating_condition
            assert http_status.proprietary_sdk_used is False
            http_schedule = http_client.get_microgrid_schedule()
            embedded_schedule = embedded_client.get_microgrid_schedule()
            assert len(http_schedule.steps) == len(embedded_schedule.steps) == 16
            assert http_schedule.solver_status == embedded_schedule.solver_status

            http_offline = http_client.set_microgrid_mode(
                cloud_connected=False,
                operator_id="op-parity",
                reason="http offline",
                offline_soc_reserve_pct=30.0,
                wind_enabled=True,
            )
            embedded_offline = embedded_client.set_microgrid_mode(
                cloud_connected=False,
                operator_id="op-parity",
                reason="embedded offline",
                offline_soc_reserve_pct=30.0,
                wind_enabled=True,
            )
            assert http_offline.cloud_connected is embedded_offline.cloud_connected is False
            assert http_offline.offline_autonomy_active is True
            assert embedded_offline.offline_autonomy_active is True
            assert http_offline.bess_soc_min_effective_pct == pytest.approx(30.0)
            assert embedded_offline.bess_soc_min_effective_pct == pytest.approx(30.0)
            assert http_offline.operating_condition == embedded_offline.operating_condition
            assert http_offline.wind_enabled is embedded_offline.wind_enabled is True
            assert http_client.set_microgrid_mode(
                cloud_connected=True,
                operator_id="op-parity",
                reason="http online",
            ).cloud_connected is True
            assert embedded_client.set_microgrid_mode(
                cloud_connected=True,
                operator_id="op-parity",
                reason="embedded online",
            ).cloud_connected is True

            http_client.run_scenario("scenario_b")
            embedded_client.run_scenario("scenario_b")
            http_sched = http_client.get_microgrid_schedule()
            embedded_sched = embedded_client.get_microgrid_schedule()
            assert len(http_sched.steps) == len(embedded_sched.steps) == 16
            assert http_sched.solver_status == embedded_sched.solver_status
            assert http_sched.constraints_verified == (
                embedded_sched.constraints_verified
            )
            for http_step, embedded_step in zip(
                http_sched.steps, embedded_sched.steps, strict=True
            ):
                assert http_step.step_offset == embedded_step.step_offset
                assert http_step.pv_forecast_kw == pytest.approx(
                    embedded_step.pv_forecast_kw
                )
                assert http_step.wind_forecast_kw == pytest.approx(
                    embedded_step.wind_forecast_kw
                )
                assert http_step.load_forecast_kw == pytest.approx(
                    embedded_step.load_forecast_kw, rel=1e-4
                )
                assert http_step.bess_power_kw == pytest.approx(
                    embedded_step.bess_power_kw, abs=1e-3
                )
                assert http_step.projected_soc_pct == pytest.approx(
                    embedded_step.projected_soc_pct, abs=1e-3
                )
                assert http_step.flexible_load_kw == pytest.approx(
                    embedded_step.flexible_load_kw, abs=1e-3
                )
            http_status = http_client.get_microgrid_status()
            embedded_status = embedded_client.get_microgrid_status()
            assert http_status.bess_efc_cumulative == pytest.approx(
                embedded_status.bess_efc_cumulative
            )
            assert http_status.cumulative_savings_usd == pytest.approx(
                embedded_status.cumulative_savings_usd
            )
            assert http_status.flexible_load_kw == pytest.approx(
                embedded_status.flexible_load_kw
            )
        finally:
            http_client.close()
            embedded_client.close()
            adapter.close()


def test_streamlit_m3_tab_upgrade_renders_and_toggles_autonomy(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.delenv("GRIDMIND_API_URL", raising=False)
    monkeypatch.setenv("GRIDMIND_DB_PATH", str(tmp_path / "p3_dashboard.sqlite"))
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
        "Renewable Microgrid EMS & Local Edge Autonomy",
        "Solar + Wind Output (kW)",
        "BESS SoC & Cumulative EFC",
        "Flexible Load Shifted (kW)",
        "ToU Cost Savings ($)",
        "Renewable Self-Consumption (%)",
        "Edge Mode",
        "CLOUD_SYNCED",
        "4-Hour ONNX Forecast & Planned Schedule",
        "microgrid_renewable_forecast",
        "Battery Health & Constraint Audit",
        "Constraint Violations",
        "0 constraint violations",
        "Abnormal Operating Conditions & Ecrio Operational Recommendations",
        "Edge Autonomy Control & Operational Recommendations",
        "Active condition badges:",
        "integration_mode=GENERIC_OPEN_API_EMULATION",
    ):
        assert expected in text
    charts = app_test.get("plotly_chart")
    assert len(charts) >= 6
    schedule_rows = "\n".join(
        str(frame.value.to_dict(orient="records"))
        if hasattr(frame.value, "to_dict")
        else str(frame.value)
        for frame in app_test.dataframe
    )
    assert "pv_forecast_kw" in schedule_rows
    assert "tou_tariff_usd_per_kwh" in schedule_rows

    app_test.button(key="microgrid_mode_toggle_button").click().run(timeout=120)
    assert not app_test.exception
    offline_text = _all_ui_text(app_test)
    assert "LOCAL_EDGE_AUTONOMOUS" in offline_text
    assert "AUTONOMOUS_OFFLINE_MODE" in offline_text

    app_test.button(key="microgrid_mode_toggle_button").click().run(timeout=120)
    assert not app_test.exception
    restored_text = _all_ui_text(app_test)
    assert "CLOUD_SYNCED" in restored_text
    assert "LOCAL_EDGE_AUTONOMOUS" not in restored_text
