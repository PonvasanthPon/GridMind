"""Part C Stage 2 integration: FastAPI Edge AI Gateway via TestClient.

Every test uses a real FastAPI ``TestClient`` backed by a temporary SQLite WAL
database under ``tmp_path`` and the committed SHA-256 verified ONNX models.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gridmind.edge_runtime import create_app

REQUIRED_PATHS = {
    "/health",
    "/api/v1/plugins",
    "/api/v1/plugins/{plugin_name}",
    "/api/v1/infer/{plugin_name}",
    "/api/v1/alerts",
    "/api/v1/alerts/{alert_id}",
    "/api/v1/alerts/{alert_id}/mobile-card",
    "/api/v1/alerts/{alert_id}/glass-overlay",
    "/api/v1/alerts/{alert_id}/acknowledge",
    "/api/v1/alerts/{alert_id}/resolve",
    "/api/v1/connectivity",
    "/api/v1/connectivity/sync",
    "/api/v1/escalations",
    "/api/v1/scenarios/run",
    "/api/v1/transformers/fleet",
    "/api/v1/flisr/incidents",
    "/api/v1/flisr/incidents/{incident_id}",
    "/api/v1/flisr/incidents/{incident_id}/approve",
    "/api/v1/flisr/incidents/{incident_id}/reject",
    "/api/v1/flisr/incidents/{incident_id}/resolve",
    "/api/v1/microgrid/status",
    "/api/v1/microgrid/schedule",
    "/api/v1/microgrid/mode",
    "/api/v1/ntl/accounting",
    "/api/v1/ntl/cases",
    "/api/v1/unified/overview",
    "/api/v1/unified/decisions",
}


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(db_path=tmp_path / "stage2_gateway.sqlite")
    with TestClient(app) as test_client:
        yield test_client


def test_openapi_schema_and_honest_attribution(client: TestClient) -> None:
    schema_response = client.get("/openapi.json")
    assert schema_response.status_code == 200
    schema = schema_response.json()
    assert schema["openapi"].startswith("3.1")
    assert set(schema["paths"]) >= REQUIRED_PATHS
    assert len(schema["paths"]) == 33
    operation_count = sum(len(methods) for methods in schema["paths"].values())
    assert operation_count == 34
    assert schema["info"]["title"] == (
        "GRIDMIND Edge AI Gateway (Ecrio iota-e Compatible API)"
    )
    assert schema["info"]["version"] == "0.1.0"
    description = schema["info"]["description"]
    lowered = description.lower()
    assert "generic" in lowered
    assert "iota-e" in lowered and "iota-dm" in lowered and "iota-dg" in lowered
    assert "mcptt" in lowered
    assert "sqlite wal" in lowered
    assert "proprietary_sdk_used is false" in lowered
    assert "no proprietary ecrio sdk binaries" in lowered
    tag_names = {tag["name"] for tag in schema["tags"]}
    for tag in (
        "Health & Management",
        "ONNX Plugins (iota-e)",
        "Alerts & Field Workflows",
        "Connectivity & Offline Sync",
        "MCPTT Escalations",
        "Scenario Replay",
        "Fault & FLISR (Module 2)",
        "Microgrid EMS (Module 3)",
        "Grid Monitoring & State Estimation (Module 4)",
        "Energy Accounting & NTL (Module 5)",
    ):
        assert tag in tag_names

    docs_response = client.get("/docs")
    assert docs_response.status_code == 200
    assert "swagger" in docs_response.text.lower()

    health_response = client.get("/health")
    assert health_response.status_code == 200
    health = health_response.json()
    assert health["status"] == "HEALTHY"
    assert health["loaded_plugins_count"] == 8
    assert health["connectivity_mode"] == "ONLINE"
    assert health["sqlite_journal_mode"] == "wal"
    assert health["compatibility_profile"]["proprietary_sdk_used"] is False
    assert health["compatibility_profile"]["mode"] == "GENERIC_OPEN_API_EMULATION"
    assert "no proprietary Ecrio SDK" in health["compatibility_profile"]["disclaimer"]


def test_onnx_plugin_registry_and_live_inference_endpoints(client: TestClient) -> None:
    registry_response = client.get("/api/v1/plugins")
    assert registry_response.status_code == 200
    registry = registry_response.json()
    assert {entry["plugin_name"] for entry in registry} == {
        "transformer_risk",
        "transformer_fault_mode",
        "fault_classifier",
        "microgrid_renewable_forecast",
        "grid_anomaly_detector",
        "pv_load_forecast",
        "ntl_ranker",
        "ntl_root_cause_classifier",
    }
    for entry in registry:
        assert len(entry["sha256_checksum"]) == 64
        assert entry["checksum_verified"] is True
        assert entry["execution_providers"] == ["CPUExecutionProvider"]
        assert entry["inputs"] and entry["outputs"]
        assert entry["error_count"] == 0

    plugin_response = client.get("/api/v1/plugins/transformer_risk")
    assert plugin_response.status_code == 200
    assert plugin_response.json()["plugin_name"] == "transformer_risk"
    assert plugin_response.json()["inputs"][0]["shape"] == [None, 8]

    transformer_response = client.post(
        "/api/v1/infer/transformer_risk",
        json={"inputs": {"features": [[1.0, 90.0, 100.0, 5.0, 3.0, 0.2, 1.0, 1.5]]}},
    )
    assert transformer_response.status_code == 200
    transformer = transformer_response.json()
    assert transformer["plugin_name"] == "transformer_risk"
    assert transformer["model_version"] == "1.0.0"
    assert transformer["checksum_verified"] is True
    assert transformer["latency_ms"] > 0.0
    probabilities = transformer["outputs"]["probabilities"]
    assert len(probabilities) == 1 and len(probabilities[0]) == 2
    assert sum(probabilities[0]) == pytest.approx(1.0, abs=1e-4)
    assert len(transformer["outputs"]["label"][0]) == 1

    pv_features = [0.0, 1.0, 0.2, 0.1, 0.0, 0.0, 0.55, 0.55, 0.55, 0.52, 0.1, 0.6]
    pv_response = client.post(
        "/api/v1/infer/pv_load_forecast",
        json={"inputs": {"features": [pv_features]}},
    )
    assert pv_response.status_code == 200
    pv = pv_response.json()
    assert pv["checksum_verified"] is True
    assert len(pv["outputs"]["variable"]) == 1
    assert len(pv["outputs"]["variable"][0]) == 32

    ntl_response = client.post(
        "/api/v1/infer/ntl_ranker",
        json={"inputs": {"features": [[1.0, 1.0, 0.0, 0.0, 0.0, 0.99, 0.01, 0.0]]}},
    )
    assert ntl_response.status_code == 200
    ntl = ntl_response.json()
    assert ntl["checksum_verified"] is True
    assert len(ntl["outputs"]["probabilities"]) == 1
    assert len(ntl["outputs"]["probabilities"][0]) == 2
    assert sum(ntl["outputs"]["probabilities"][0]) == pytest.approx(1.0, abs=1e-4)

    updated = client.get("/api/v1/plugins/transformer_risk")
    assert updated.status_code == 200
    assert updated.json()["inference_count"] >= 1
    assert updated.json()["p50_latency_ms"] >= 0.0
    assert client.get("/api/v1/plugins/pv_load_forecast").json()["inference_count"] >= 1
    assert client.get("/api/v1/plugins/ntl_ranker").json()["inference_count"] >= 1

    missing_plugin = client.get("/api/v1/plugins/nonexistent")
    assert missing_plugin.status_code == 404
    assert "detail" in missing_plugin.json()
    missing_infer = client.post(
        "/api/v1/infer/nonexistent",
        json={"inputs": {"features": [[0.1] * 8]}},
    )
    assert missing_infer.status_code == 404
    bad_shape = client.post(
        "/api/v1/infer/transformer_risk",
        json={"inputs": {"features": [[0.1, 0.2, 0.3]]}},
    )
    assert bad_shape.status_code == 422
    assert isinstance(bad_shape.json()["detail"], str)
    empty_inputs = client.post(
        "/api/v1/infer/transformer_risk", json={"inputs": {}}
    )
    assert empty_inputs.status_code == 422


def test_scenario_a_offline_resilience_and_operator_workflow_via_rest(
    client: TestClient,
) -> None:
    run_response = client.post(
        "/api/v1/scenarios/run",
        json={"scenario_id": "scenario_a", "disconnect_step": 40, "reconnect_step": 80},
    )
    assert run_response.status_code == 200
    summary = run_response.json()
    assert summary["scenario_id"] == "scenario_a"
    assert summary["feeder_id"] == "ieee13"
    assert summary["steps_executed"] == 96
    assert summary["alerts_generated"] > 0
    assert summary["escalations_generated"] == summary["alerts_generated"]
    assert summary["offline_alerts_buffered"] > 0
    assert 0.0 < summary["max_composite_risk_score"] <= 100.0
    assert summary["disconnect_step"] == 40
    assert summary["reconnect_step"] == 80
    assert summary["reconnect_sync_report"] is not None
    sync_report = summary["reconnect_sync_report"]
    assert sync_report["synced"] == summary["offline_alerts_buffered"]
    assert sync_report["attempted"] == summary["offline_alerts_buffered"]
    assert sync_report["failed"] == 0
    assert sync_report["remaining_pending"] == 0
    assert sync_report["final_mode"] == "ONLINE"
    assert summary["duplicate_deliveries"] == 0
    assert summary["final_connectivity_mode"] == "ONLINE"
    assert summary["mean_step_latency_ms"] > 0.0

    alerts_response = client.get("/api/v1/alerts", params={"feeder_id": "ieee13"})
    assert alerts_response.status_code == 200
    alerts = alerts_response.json()
    assert len(alerts) == summary["alerts_generated"]
    target = next(
        alert
        for alert in alerts
        if alert["source_module"] == "transformer_intel"
        and alert["severity"] in ("CRITICAL", "HIGH")
    )
    alert_id = target["alert_id"]

    detail = client.get(f"/api/v1/alerts/{alert_id}")
    assert detail.status_code == 200
    assert detail.json() == target

    mobile_response = client.get(f"/api/v1/alerts/{alert_id}/mobile-card")
    assert mobile_response.status_code == 200
    mobile = mobile_response.json()
    assert mobile["interface_profile"] == "iota-dm-compatible"
    assert mobile["proprietary_sdk_used"] is False
    assert mobile["alert_id"] == alert_id
    assert mobile["mobile_card"]["inspection_checklist"]
    assert mobile["acknowledge_url"] == f"/api/v1/alerts/{alert_id}/acknowledge"
    assert mobile["resolve_url"] == f"/api/v1/alerts/{alert_id}/resolve"
    expected_talkgroup = (
        "tg-control-room-primary"
        if target["severity"] == "CRITICAL"
        else "tg-field-ops-dispatch"
    )
    assert mobile["mcptt_talkgroup"] == expected_talkgroup

    glass_response = client.get(f"/api/v1/alerts/{alert_id}/glass-overlay")
    assert glass_response.status_code == 200
    glass = glass_response.json()
    assert glass["interface_profile"] == "iota-dg-compatible"
    assert glass["proprietary_sdk_used"] is False
    assert glass["glass_steps"]
    assert len(glass["hud_banner"]) <= 80
    assert glass["safety_lock_notice"] == "VERIFY FIELD CONDITIONS"

    ack_response = client.post(
        f"/api/v1/alerts/{alert_id}/acknowledge",
        json={"operator_id": "op-rajesh", "notes": "Dispatching field crew"},
    )
    assert ack_response.status_code == 200
    acknowledged = ack_response.json()
    assert acknowledged["sync_status"] == "ACKNOWLEDGED"
    assert acknowledged["acknowledged_at_utc"] is not None
    assert "Dispatching field crew" in acknowledged["operator_notes"]

    resolve_response = client.post(
        f"/api/v1/alerts/{alert_id}/resolve",
        json={"operator_id": "op-rajesh", "notes": "Cooling fan restored"},
    )
    assert resolve_response.status_code == 200
    resolved = resolve_response.json()
    assert resolved["sync_status"] == "RESOLVED"
    assert resolved["resolved_at_utc"] is not None
    assert "Cooling fan restored" in resolved["operator_notes"]

    invalid_ack = client.post(
        f"/api/v1/alerts/{alert_id}/acknowledge",
        json={"operator_id": "op-rajesh", "notes": "too late"},
    )
    assert invalid_ack.status_code == 400

    resolved_list = client.get(
        "/api/v1/alerts",
        params={"feeder_id": "ieee13", "sync_status": "RESOLVED"},
    )
    assert resolved_list.status_code == 200
    assert alert_id in {item["alert_id"] for item in resolved_list.json()}
    critical_list = client.get("/api/v1/alerts", params={"severity": "CRITICAL"})
    assert critical_list.status_code == 200
    assert all(item["severity"] == "CRITICAL" for item in critical_list.json())

    escalations_response = client.get("/api/v1/escalations")
    assert escalations_response.status_code == 200
    escalations = escalations_response.json()
    edge_transcripts = [
        item for item in escalations if item["sender_role"] == "GRIDMIND_EDGE_AI"
    ]
    assert len(edge_transcripts) == summary["escalations_generated"]
    assert all(item["auto_disconnect"] is False for item in escalations)
    buffered = [
        item for item in escalations if item["delivery_status"] == "BUFFERED_OFFLINE"
    ]
    assert len(buffered) == summary["offline_alerts_buffered"]
    control_room = [
        item
        for item in escalations
        if item["alert_id"] == alert_id and item["sender_role"] == "CONTROL_ROOM"
    ]
    assert len(control_room) == 1
    assert control_room[0]["recipient_roles"] == ["FIELD_CREW"]
    assert control_room[0]["auto_disconnect"] is False
    assert "op-rajesh" in control_room[0]["message_text"]
    assert "Dispatching field crew" in control_room[0]["message_text"]

    alert_escalations = client.get(
        "/api/v1/escalations", params={"alert_id": alert_id}
    )
    assert alert_escalations.status_code == 200
    assert len(alert_escalations.json()) == 2

    for suffix in ("", "/mobile-card", "/glass-overlay"):
        missing = client.get(f"/api/v1/alerts/does-not-exist{suffix}")
        assert missing.status_code == 404
        assert isinstance(missing.json()["detail"], str)


def test_scenario_b_flisr_glass_overlay_and_connectivity_toggle_via_rest(
    client: TestClient,
) -> None:
    offline_response = client.post(
        "/api/v1/connectivity",
        json={"mode": "OFFLINE", "reason": "manual_maintenance_test"},
    )
    assert offline_response.status_code == 200
    offline_status = offline_response.json()
    assert offline_status["connectivity_mode"] == "OFFLINE"
    assert offline_status["pending_outbox_count"] == 0
    assert offline_status["sync_report"] is None
    assert offline_status["audit_trail"][-1]["previous_mode"] == "ONLINE"
    assert offline_status["audit_trail"][-1]["new_mode"] == "OFFLINE"
    assert offline_status["audit_trail"][-1]["reason"] == "manual_maintenance_test"

    run_response = client.post(
        "/api/v1/scenarios/run", json={"scenario_id": "scenario_b"}
    )
    assert run_response.status_code == 200
    summary = run_response.json()
    assert summary["scenario_id"] == "scenario_b"
    assert summary["feeder_id"] == "ieee123"
    assert summary["steps_executed"] == 24
    assert summary["alerts_generated"] > 0
    assert summary["escalations_generated"] == summary["alerts_generated"]
    assert summary["offline_alerts_buffered"] == summary["alerts_generated"]
    assert summary["reconnect_sync_report"] is None
    assert summary["duplicate_deliveries"] == 0
    assert summary["final_connectivity_mode"] == "OFFLINE"

    pending_status = client.get("/api/v1/connectivity")
    assert pending_status.status_code == 200
    assert pending_status.json()["connectivity_mode"] == "OFFLINE"
    assert pending_status.json()["pending_outbox_count"] == summary["alerts_generated"]

    alerts = client.get("/api/v1/alerts").json()
    flisr_alerts = [
        alert
        for alert in alerts
        if alert["source_module"] == "fault_flisr"
        and alert["severity"] == "CRITICAL"
    ]
    assert len(flisr_alerts) == 2
    by_zone = {
        "zone-02": next(alert for alert in flisr_alerts if "zone-02" in alert["summary"]),
        "zone-04": next(alert for alert in flisr_alerts if "zone-04" in alert["summary"]),
    }
    expected_actions = {
        "zone-02": ("Sw2", "Sw4", "Sw6", "gridmind_tie_135_160"),
        "zone-04": ("Sw4", "Sw5", "gridmind_tie_151_300"),
    }
    for zone, alert in by_zone.items():
        glass_response = client.get(
            f"/api/v1/alerts/{alert['alert_id']}/glass-overlay"
        )
        assert glass_response.status_code == 200
        glass = glass_response.json()
        assert glass["interface_profile"] == "iota-dg-compatible"
        assert glass["proprietary_sdk_used"] is False
        assert "OPERATOR APPROVAL REQUIRED" in glass["safety_lock_notice"]
        instructions = " ".join(
            step["short_instruction"] for step in glass["glass_steps"]
        )
        assert len(glass["glass_steps"]) >= 4
        for token in expected_actions[zone]:
            assert token in instructions
        assert "OPERATOR APPROVAL REQUIRED" in instructions
        mobile_response = client.get(
            f"/api/v1/alerts/{alert['alert_id']}/mobile-card"
        )
        assert mobile_response.status_code == 200
        assert mobile_response.json()["proprietary_sdk_used"] is False

    online_response = client.post(
        "/api/v1/connectivity",
        json={"mode": "ONLINE", "reason": "link_restored"},
    )
    assert online_response.status_code == 200
    online_status = online_response.json()
    assert online_status["connectivity_mode"] == "ONLINE"
    assert online_status["pending_outbox_count"] == 0
    assert online_status["sync_report"] is not None
    assert online_status["sync_report"]["synced"] == summary["alerts_generated"]
    assert online_status["sync_report"]["remaining_pending"] == 0
    assert online_status["sync_report"]["final_mode"] == "ONLINE"
    audit_modes = [
        (item["previous_mode"], item["new_mode"])
        for item in online_status["audit_trail"]
    ]
    assert audit_modes[-2:] == [
        ("OFFLINE", "SYNCING"),
        ("SYNCING", "ONLINE"),
    ]

    sync_response = client.post("/api/v1/connectivity/sync")
    assert sync_response.status_code == 200
    sync = sync_response.json()
    assert sync["attempted"] == 0
    assert sync["synced"] == 0
    assert sync["remaining_pending"] == 0
    assert sync["final_mode"] == "ONLINE"
    synced_alerts = client.get(
        "/api/v1/alerts", params={"sync_status": "SYNCED"}
    ).json()
    assert len(synced_alerts) == summary["alerts_generated"]
    all_escalations = client.get("/api/v1/escalations", params={"limit": 500}).json()
    assert all(item["auto_disconnect"] is False for item in all_escalations)
    assert all(
        item["delivery_status"] == "BUFFERED_OFFLINE" for item in all_escalations
    )


def test_invalid_scenario_parameters_rejected_cleanly(client: TestClient) -> None:
    reversed_range = client.post(
        "/api/v1/scenarios/run",
        json={"scenario_id": "scenario_a", "disconnect_step": 60, "reconnect_step": 40},
    )
    assert reversed_range.status_code == 400
    assert "reconnect_step" in reversed_range.json()["detail"]
    equal_range = client.post(
        "/api/v1/scenarios/run",
        json={"scenario_id": "scenario_a", "disconnect_step": 60, "reconnect_step": 60},
    )
    assert equal_range.status_code == 400
    assert "reconnect_step" in equal_range.json()["detail"]

    invalid_scenario = client.post(
        "/api/v1/scenarios/run", json={"scenario_id": "scenario_z"}
    )
    assert invalid_scenario.status_code == 422
    assert isinstance(invalid_scenario.json()["detail"], str)

    invalid_transition = client.post(
        "/api/v1/connectivity", json={"mode": "SYNCING", "reason": "manual"}
    )
    assert invalid_transition.status_code == 400
    assert "SYNCING" in invalid_transition.json()["detail"]

    invalid_mode = client.post(
        "/api/v1/connectivity", json={"mode": "BOGUS", "reason": "manual"}
    )
    assert invalid_mode.status_code == 422
    assert isinstance(invalid_mode.json()["detail"], str)
