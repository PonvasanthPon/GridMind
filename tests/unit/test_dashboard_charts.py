"""Unit tests for Part C Stage 3 - Plotly charts & dual-mode DashboardClient."""

import math
from pathlib import Path
from typing import Any

import plotly.graph_objects as go
import pytest
from fastapi.testclient import TestClient

from gridmind.dashboard.charts import (
    build_ems_dispatch_figure,
    build_feeder_topology_figure,
    build_ntl_energy_balance_figure,
    build_ntl_suspicious_accounts_figure,
    build_transformer_thermal_figure,
    build_voltage_profile_figure,
)
from gridmind.dashboard.client import DashboardClient
from gridmind.edge_runtime import (
    ConnectivityMode,
    EcrioAdapterService,
    ScenarioRunRequest,
    ScenarioTracePayload,
    create_app,
)
from gridmind.schemas import SeverityLevel, SyncStatus


@pytest.fixture(scope="module")
def scenario_traces(tmp_path_factory: pytest.TempPathFactory) -> dict[str, ScenarioTracePayload]:
    temp_dir = tmp_path_factory.mktemp("dashboard_traces")
    adapter = EcrioAdapterService.from_config(db_path=temp_dir / "traces.sqlite")
    traces: dict[str, ScenarioTracePayload] = {}
    try:
        for scenario_id in ("scenario_a", "scenario_b", "scenario_c"):
            summary = adapter.run_scenario(ScenarioRunRequest(scenario_id=scenario_id))
            assert summary.steps_executed in (24, 96)
            trace = adapter.get_latest_trace()
            assert trace is not None
            traces[scenario_id] = trace
    finally:
        adapter.close()
    return traces


def _assert_no_nan(value: Any) -> None:
    if isinstance(value, float):
        assert not math.isnan(value)
        assert not math.isinf(value)
    elif isinstance(value, dict):
        for item in value.values():
            _assert_no_nan(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _assert_no_nan(item)


def _assert_valid_figure(figure: go.Figure, expected_title_fragment: str) -> None:
    assert isinstance(figure, go.Figure)
    assert len(figure.data) > 0
    payload = figure.to_dict()
    _assert_no_nan(payload)
    title = str(figure.layout.title.text or "")
    assert expected_title_fragment.lower() in title.lower()


def test_all_six_plotly_builders_use_real_scenario_traces(
    scenario_traces: dict[str, ScenarioTracePayload],
) -> None:
    for scenario_id, trace in scenario_traces.items():
        assert len(trace.steps) == trace.summary.steps_executed
        assert trace.topology_edges
        assert trace.last_dispatch_plan is not None
        assert trace.ntl_audit is not None
        step = trace.steps[len(trace.steps) // 2]
        highlighted = tuple(
            item.split(" ", 1)[-1] for item in step.flisr_switching_steps
        )
        topology = build_feeder_topology_figure(
            trace.topology_edges,
            step.bus_voltages_pu,
            highlighted_switches=highlighted,
        )
        _assert_valid_figure(topology, "Feeder Topology")
        topology_again = build_feeder_topology_figure(
            trace.topology_edges,
            step.bus_voltages_pu,
            highlighted_switches=highlighted,
        )
        assert topology.to_dict()["data"] == topology_again.to_dict()["data"]

        voltage = build_voltage_profile_figure(trace.steps, step.sim_step)
        _assert_valid_figure(voltage, "Voltage Profile")
        voltage_y = [float(value) for value in voltage.data[0].y]
        assert voltage_y == pytest.approx([item.voltage_min_pu for item in trace.steps])

        thermal = build_transformer_thermal_figure(trace.steps, step.sim_step)
        _assert_valid_figure(thermal, "Transformer Thermal")

        ems = build_ems_dispatch_figure(trace.steps, step.sim_step)
        _assert_valid_figure(ems, "Renewable EMS")
        ems_import = [float(value) for value in ems.data[0].y]
        assert ems_import == pytest.approx(
            [item.substation_import_kw for item in trace.steps]
        )

        audit = trace.ntl_audit
        assert audit is not None
        waterfall = build_ntl_energy_balance_figure(audit)
        _assert_valid_figure(waterfall, "Energy Balance")
        waterfall_data = waterfall.data[0]
        assert float(waterfall_data.y[0]) == pytest.approx(audit.energy_supplied_kwh)
        assert float(waterfall_data.y[1]) == pytest.approx(-audit.energy_metered_kwh)
        assert float(waterfall_data.y[2]) == pytest.approx(-audit.technical_loss_kwh)
        assert float(waterfall_data.y[3]) == pytest.approx(
            audit.unexplained_residual_kwh
        )

        accounts = build_ntl_suspicious_accounts_figure(audit)
        _assert_valid_figure(accounts, "Suspicious Accounts")
        account_data = accounts.data[0]
        assert list(account_data.y) == [
            account.meter_id for account in audit.suspicious_accounts
        ]
        assert scenario_id in scenario_traces


def test_scenario_a_and_b_topology_highlight_and_empty_clean_bars(
    scenario_traces: dict[str, ScenarioTracePayload],
) -> None:
    trace_a = scenario_traces["scenario_a"]
    step_a = next(
        step for step in trace_a.steps if step.transformer_risk_level == "CRITICAL"
    )
    assert step_a.transformer_headroom_kva <= 400.0
    topology_a = build_feeder_topology_figure(
        trace_a.topology_edges, step_a.bus_voltages_pu
    )
    _assert_valid_figure(topology_a, "Feeder Topology")
    trace_c = scenario_traces["scenario_c"]
    audit_c = trace_c.ntl_audit
    assert audit_c is not None
    assert {account.meter_id for account in audit_c.suspicious_accounts} >= {
        "s47",
        "s48",
        "s49b",
        "s50c",
    }
    accounts_c = build_ntl_suspicious_accounts_figure(audit_c)
    _assert_valid_figure(accounts_c, "Suspicious Accounts")
    assert len(accounts_c.data) == 1
    trace_b = scenario_traces["scenario_b"]
    fault_step = next(step for step in trace_b.steps if step.flisr_fault_detected)
    assert fault_step.flisr_switching_steps
    assert fault_step.flisr_radiality_verified is True
    assert fault_step.flisr_powerflow_verified is True
    topology_b = build_feeder_topology_figure(
        trace_b.topology_edges,
        fault_step.bus_voltages_pu,
        highlighted_switches=tuple(
            item.split(" ", 1)[-1] for item in fault_step.flisr_switching_steps
        ),
    )
    _assert_valid_figure(topology_b, "Feeder Topology")
    trace_names = [str(trace.name or "") for trace in topology_b.data]
    assert any("FLISR switched" in name for name in trace_names)


def test_http_and_embedded_dashboard_clients_have_parity(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "http_gateway.sqlite")
    adapter = EcrioAdapterService.from_config(db_path=tmp_path / "embedded.sqlite")
    with TestClient(app) as test_client:
        http_client = DashboardClient.from_http(
            "http://testserver", client=test_client
        )
        embedded_client = DashboardClient.from_adapter(adapter)
        try:
            assert http_client.transport_mode == "http"
            assert embedded_client.transport_mode == "embedded"
            assert http_client.get_latest_trace() is None
            assert embedded_client.get_latest_trace() is None

            http_health = http_client.get_heartbeat()
            embedded_health = embedded_client.get_heartbeat()
            assert http_health.status == embedded_health.status == "HEALTHY"
            assert http_health.loaded_plugins_count == 6
            assert embedded_health.loaded_plugins_count == 6
            assert http_health.sqlite_journal_mode == "wal"
            assert http_health.compatibility_profile.proprietary_sdk_used is False
            assert embedded_health.compatibility_profile.proprietary_sdk_used is False

            http_plugins = http_client.list_plugins()
            embedded_plugins = embedded_client.list_plugins()
            assert [p.plugin_name for p in http_plugins] == [
                p.plugin_name for p in embedded_plugins
            ]
            assert [p.sha256_checksum for p in http_plugins] == [
                p.sha256_checksum for p in embedded_plugins
            ]
            assert http_client.list_alerts(limit=500) == []
            assert embedded_client.list_alerts(limit=500) == []

            http_summary = http_client.run_scenario("scenario_b")
            embedded_summary = embedded_client.run_scenario("scenario_b")
            for field in (
                "scenario_id",
                "feeder_id",
                "steps_executed",
                "alerts_generated",
                "escalations_generated",
                "offline_alerts_buffered",
                "duplicate_deliveries",
                "final_connectivity_mode",
                "max_composite_risk_score",
            ):
                assert getattr(http_summary, field) == getattr(embedded_summary, field)

            http_trace = http_client.get_latest_trace()
            embedded_trace = embedded_client.get_latest_trace()
            assert http_trace is not None and embedded_trace is not None
            assert http_trace.scenario_id == embedded_trace.scenario_id == "scenario_b"
            assert len(http_trace.steps) == len(embedded_trace.steps) == 24
            assert len(http_trace.topology_edges) == len(embedded_trace.topology_edges)
            assert http_trace.topology_edges == embedded_trace.topology_edges
            for http_step, embedded_step in zip(
                http_trace.steps, embedded_trace.steps, strict=True
            ):
                assert http_step.sim_step == embedded_step.sim_step
                assert http_step.substation_import_kw == pytest.approx(
                    embedded_step.substation_import_kw
                )
                assert http_step.transformer_hot_spot_c == pytest.approx(
                    embedded_step.transformer_hot_spot_c
                )
                assert http_step.flisr_fault_detected == embedded_step.flisr_fault_detected
                assert http_step.flisr_switching_steps == embedded_step.flisr_switching_steps
                assert http_step.connectivity_mode == embedded_step.connectivity_mode
                assert http_step.alerts_emitted_count == embedded_step.alerts_emitted_count
            assert http_trace.ntl_audit is not None
            assert embedded_trace.ntl_audit is not None
            assert http_trace.ntl_audit.unexplained_residual_kwh == pytest.approx(
                embedded_trace.ntl_audit.unexplained_residual_kwh
            )

            http_alerts = http_client.list_alerts(limit=500)
            embedded_alerts = embedded_client.list_alerts(limit=500)
            assert [a.alert_id for a in http_alerts] == [
                a.alert_id for a in embedded_alerts
            ]
            flisr_alert = next(
                alert
                for alert in http_alerts
                if alert.source_module.value == "fault_flisr"
            )
            http_mobile = http_client.get_mobile_card(flisr_alert.alert_id)
            embedded_mobile = embedded_client.get_mobile_card(flisr_alert.alert_id)
            assert http_mobile == embedded_mobile
            assert http_mobile.proprietary_sdk_used is False
            http_glass = http_client.get_glass_overlay(flisr_alert.alert_id)
            embedded_glass = embedded_client.get_glass_overlay(flisr_alert.alert_id)
            assert http_glass == embedded_glass
            assert "OPERATOR APPROVAL REQUIRED" in http_glass.safety_lock_notice

            http_ack = http_client.acknowledge_alert(
                flisr_alert.alert_id, "op-parity", "field crew dispatched"
            )
            embedded_ack = embedded_client.acknowledge_alert(
                flisr_alert.alert_id, "op-parity", "field crew dispatched"
            )
            assert http_ack.sync_status is SyncStatus.ACKNOWLEDGED
            assert embedded_ack.sync_status is SyncStatus.ACKNOWLEDGED
            assert http_ack.operator_notes == embedded_ack.operator_notes
            http_resolved = http_client.resolve_alert(
                flisr_alert.alert_id, "op-parity", "restored"
            )
            embedded_resolved = embedded_client.resolve_alert(
                flisr_alert.alert_id, "op-parity", "restored"
            )
            assert http_resolved.sync_status is SyncStatus.RESOLVED
            assert embedded_resolved.sync_status is SyncStatus.RESOLVED
            assert http_resolved.operator_notes == embedded_resolved.operator_notes

            http_escalations = http_client.list_escalations(limit=500)
            embedded_escalations = embedded_client.list_escalations(limit=500)
            assert [e.escalation_id for e in http_escalations] == [
                e.escalation_id for e in embedded_escalations
            ]
            assert all(e.auto_disconnect is False for e in http_escalations)
            assert any(e.sender_role == "CONTROL_ROOM" for e in http_escalations)
            filtered_http = http_client.list_alerts(
                severity=SeverityLevel.CRITICAL, limit=500
            )
            filtered_embedded = embedded_client.list_alerts(
                severity=SeverityLevel.CRITICAL, limit=500
            )
            assert [a.alert_id for a in filtered_http] == [
                a.alert_id for a in filtered_embedded
            ]

            http_offline = http_client.set_connectivity(
                ConnectivityMode.OFFLINE, "parity_test"
            )
            embedded_offline = embedded_client.set_connectivity(
                ConnectivityMode.OFFLINE, "parity_test"
            )
            assert http_offline.connectivity_mode is ConnectivityMode.OFFLINE
            assert embedded_offline.connectivity_mode is ConnectivityMode.OFFLINE
            assert http_client.get_connectivity().audit_trail[-1].reason == "parity_test"
            assert (
                embedded_client.get_connectivity().audit_trail[-1].reason
                == "parity_test"
            )
            http_online = http_client.set_connectivity(
                ConnectivityMode.ONLINE, "parity_restore"
            )
            embedded_online = embedded_client.set_connectivity(
                ConnectivityMode.ONLINE, "parity_restore"
            )
            assert http_online.connectivity_mode is ConnectivityMode.ONLINE
            assert embedded_online.connectivity_mode is ConnectivityMode.ONLINE
            assert http_online.sync_report is not None
            assert embedded_online.sync_report is not None
            http_sync = http_client.sync_outbox()
            embedded_sync = embedded_client.sync_outbox()
            assert http_sync.attempted == embedded_sync.attempted == 0
            assert http_sync.synced == embedded_sync.synced == 0
        finally:
            http_client.close()
            embedded_client.close()
            adapter.close()
