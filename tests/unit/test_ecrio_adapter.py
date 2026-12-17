"""Unit tests for Part C Stage 2 - generic Ecrio-compatible adapter service."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from gridmind.edge_runtime import (
    AdapterStateError,
    AdapterValidationError,
    ConnectivityMode,
    EcrioAdapterConfig,
    EcrioAdapterService,
    PluginInferenceRequest,
    PluginNotFoundError,
    PluginSchemaError,
    ScenarioRunRequest,
    deterministic_alert_id,
    load_ecrio_adapter_config,
)
from gridmind.schemas import (
    EcrioAlertEnvelope,
    GlassOverlayStep,
    GlassOverlaySteps,
    MobileAlertCard,
    SeverityLevel,
    SourceModule,
    SyncStatus,
)

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "configs" / "ecrio_adapter.yaml"
START = datetime(2026, 12, 15, 8, 0, tzinfo=UTC)


def _alert(
    *,
    severity: SeverityLevel = SeverityLevel.CRITICAL,
    source_module: SourceModule = SourceModule.TRANSFORMER_INTEL,
    asset_id: str = "sub",
    step: int = 10,
    glass_texts: list[str] | None = None,
) -> EcrioAlertEnvelope:
    alert_id = deterministic_alert_id("ieee123", source_module, asset_id, step, severity)
    instructions = glass_texts or ["Inspect cooling fans and oil gauge", "Verify field conditions"]
    summary = f"{source_module.value} {severity.value} alert on {asset_id}"
    if source_module is SourceModule.ENERGY_LOSS:
        summary += "; auto_disconnect=False - field audit only"
    return EcrioAlertEnvelope(
        alert_id=alert_id,
        timestamp_utc=START + timedelta(minutes=15 * step),
        feeder_id="ieee123",
        source_module=source_module,
        severity=severity,
        asset_id=asset_id,
        summary=summary,
        mobile_card=MobileAlertCard(
            headline=f"{severity.value} {asset_id}",
            asset_id=asset_id,
            severity=severity,
            key_metrics={"asset": asset_id},
            root_cause_summary="Synthetic test alert",
            inspection_checklist=["Inspect asset", "Follow field procedure"],
            requires_acknowledgment=True,
        ),
        glass_steps=GlassOverlaySteps(
            asset_id=asset_id,
            hud_banner=f"{severity.value} {asset_id}",
            steps=[
                GlassOverlayStep(step_number=index, short_instruction=text)
                for index, text in enumerate(instructions, start=1)
            ],
        ),
    )


def _flisr_alert() -> EcrioAlertEnvelope:
    return _alert(
        severity=SeverityLevel.CRITICAL,
        source_module=SourceModule.FAULT_FLISR,
        asset_id="zone-02",
        step=8,
        glass_texts=[
            "OPEN Sw2",
            "OPEN Sw4",
            "OPEN Sw6",
            "CLOSE gridmind_tie_135_160",
            "OPERATOR APPROVAL REQUIRED \u2014 DO NOT AUTO-EXECUTE",
        ],
    )


def test_config_loads_and_rejects_proprietary_claims() -> None:
    config = load_ecrio_adapter_config(CONFIG_PATH)
    assert config.gateway_id == "gridmind-edge-01"
    assert config.compatibility_mode == "GENERIC_OPEN_API_EMULATION"
    assert config.proprietary_sdk_used is False
    assert len(config.default_plugins) == 8
    assert config.mcptt.simulated_delivery_latency_ms == 18.5
    assert SeverityLevel.WARNING in config.mcptt.escalate_severities
    assert config.scenarios.scenario_a == "configs/scenarios/scenario_a_overload.yaml"
    with pytest.raises(ValidationError):
        EcrioAdapterConfig.model_validate(
            {**config.model_dump(), "proprietary_sdk_used": True}
        )


def test_heartbeat_reports_healthy_non_proprietary_gateway(tmp_path: Path) -> None:
    adapter = EcrioAdapterService.from_config(db_path=tmp_path / "adapter.sqlite")
    try:
        heartbeat = adapter.heartbeat()
        assert heartbeat.gateway_id == "gridmind-edge-01"
        assert heartbeat.site_name == "IEEE-Distribution-Substation-Sim"
        assert heartbeat.adapter_version == "0.1.0"
        assert heartbeat.status == "HEALTHY"
        assert heartbeat.connectivity_mode is ConnectivityMode.ONLINE
        assert heartbeat.loaded_plugins_count == 8
        assert set(heartbeat.plugin_names) == {
            "transformer_risk",
            "transformer_fault_mode",
            "fault_classifier",
            "microgrid_renewable_forecast",
            "grid_anomaly_detector",
            "pv_load_forecast",
            "ntl_ranker",
            "ntl_root_cause_classifier",
        }
        assert heartbeat.onnx_total_errors == 0
        assert heartbeat.sqlite_journal_mode == "wal"
        assert heartbeat.pending_outbox_count == 0
        assert heartbeat.dead_letter_count == 0
        assert heartbeat.total_alerts == 0
        assert heartbeat.total_escalations == 0
        assert heartbeat.uptime_seconds >= 0.0
        assert heartbeat.compatibility_profile.proprietary_sdk_used is False
        assert heartbeat.compatibility_profile.mode == "GENERIC_OPEN_API_EMULATION"
        assert "iota-e-onnx-plugins" in heartbeat.compatibility_profile.mapped_interfaces
        assert "no proprietary Ecrio SDK" in heartbeat.compatibility_profile.disclaimer
    finally:
        adapter.close()


def test_adapter_loads_plugins_and_runs_live_inference(tmp_path: Path) -> None:
    adapter = EcrioAdapterService.from_config(db_path=tmp_path / "plugins.sqlite")
    try:
        entries = adapter.list_plugins()
        assert {entry.plugin_name for entry in entries} == {
            "transformer_risk",
            "transformer_fault_mode",
            "fault_classifier",
            "microgrid_renewable_forecast",
            "grid_anomaly_detector",
            "pv_load_forecast",
            "ntl_ranker",
            "ntl_root_cause_classifier",
        }
        for entry in entries:
            assert len(entry.sha256_checksum) == 64
            assert entry.checksum_verified is True
            assert entry.model_version == "1.0.0"
            assert entry.execution_providers == ("CPUExecutionProvider",)
            assert entry.inputs and entry.outputs
            assert entry.error_count == 0

        transformer_features = [[1.0, 90.0, 100.0, 5.0, 3.0, 0.2, 1.0, 1.5]]
        transformer = adapter.run_plugin_inference(
            "transformer_risk",
            PluginInferenceRequest(inputs={"features": transformer_features}),
        )
        assert transformer.plugin_name == "transformer_risk"
        assert transformer.checksum_verified is True
        assert transformer.latency_ms > 0.0
        probabilities = transformer.outputs["probabilities"]
        assert len(probabilities) == 1 and len(probabilities[0]) == 2
        assert sum(probabilities[0]) == pytest.approx(1.0, abs=1e-4)
        assert "label" in transformer.outputs and len(transformer.outputs["label"][0]) == 1

        fault = adapter.run_plugin_inference(
            "fault_classifier",
            {
                "features": [
                    [
                        0.92,
                        0.99,
                        0.99,
                        0.07,
                        2.56,
                        1.07,
                        1.03,
                        0.63,
                        0.71,
                        0.0,
                        2.56,
                        0.998,
                    ]
                ]
            },
        )
        assert fault.checksum_verified is True
        assert len(fault.outputs["probabilities"]) == 1
        assert len(fault.outputs["probabilities"][0]) == 4
        assert sum(fault.outputs["probabilities"][0]) == pytest.approx(1.0, abs=1e-4)

        pv_features = [[0.0, 1.0] + [0.0] * 9 + [0.0]]
        forecast = adapter.run_plugin_inference(
            "pv_load_forecast", {"features": pv_features}
        )
        assert forecast.checksum_verified is True
        assert forecast.outputs["variable"][0].__len__() == 32
        assert len(forecast.outputs["variable"]) == 1

        fault_mode = adapter.run_plugin_inference(
            "transformer_fault_mode",
            {
                "features": [
                    [0.8, 80.0, 100.0, 0.5, 2.0, 0.2, 5.0, 0.05, 0.5, 0.6]
                ]
            },
        )
        assert fault_mode.checksum_verified is True
        assert len(fault_mode.outputs["probabilities"]) == 1
        assert len(fault_mode.outputs["probabilities"][0]) == 5
        assert sum(fault_mode.outputs["probabilities"][0]) == pytest.approx(
            1.0, abs=1e-4
        )
        assert len(fault_mode.outputs["label"][0]) == 1

        ntl = adapter.run_plugin_inference(
            "ntl_ranker", {"features": [[1.0, 1.0, 0.0, 0.0, 0.0, 0.99, 0.01, 0.0]]}
        )
        assert len(ntl.outputs["probabilities"]) == 1
        assert len(ntl.outputs["probabilities"][0]) == 2
        assert sum(ntl.outputs["probabilities"][0]) == pytest.approx(1.0, abs=1e-4)

        registry = {entry.plugin_name: entry for entry in adapter.list_plugins()}
        assert registry["transformer_risk"].inference_count >= 1
        assert registry["pv_load_forecast"].inference_count >= 1
        assert registry["transformer_fault_mode"].inference_count >= 1
        assert registry["fault_classifier"].inference_count >= 1
        assert registry["ntl_ranker"].inference_count >= 1
        assert registry["transformer_risk"].p50_latency_ms >= 0.0

        with pytest.raises(PluginNotFoundError):
            adapter.get_plugin("does_not_exist")
        with pytest.raises(PluginNotFoundError):
            adapter.run_plugin_inference("missing", {"features": [[0.1] * 8]})
        with pytest.raises(PluginSchemaError):
            adapter.run_plugin_inference(
                "transformer_risk", {"features": [[0.1, 0.2, 0.3]]}
            )
        with pytest.raises(PluginSchemaError):
            adapter.run_plugin_inference(
                "transformer_risk", {"features": [[0.1] * 8, [0.1] * 2]}
            )
        with pytest.raises(PluginSchemaError):
            adapter.run_plugin_inference("transformer_risk", {})
    finally:
        adapter.close()


def test_mobile_and_glass_payloads_enforce_safety_lock_notices(tmp_path: Path) -> None:
    adapter = EcrioAdapterService.from_config(db_path=tmp_path / "payloads.sqlite")
    try:
        flisr = _flisr_alert()
        mobile = adapter.build_mobile_payload(flisr)
        assert mobile.interface_profile == "iota-dm-compatible"
        assert mobile.proprietary_sdk_used is False
        assert mobile.alert_id == flisr.alert_id
        assert mobile.mobile_card.inspection_checklist
        assert mobile.acknowledge_url == (
            f"/api/v1/alerts/{flisr.alert_id}/acknowledge"
        )
        assert mobile.resolve_url == f"/api/v1/alerts/{flisr.alert_id}/resolve"
        assert mobile.mcptt_talkgroup == "tg-control-room-primary"

        glass = adapter.build_glass_payload(flisr)
        assert glass.interface_profile == "iota-dg-compatible"
        assert glass.proprietary_sdk_used is False
        assert "OPERATOR APPROVAL REQUIRED" in glass.safety_lock_notice
        assert len(glass.glass_steps) == 5
        assert glass.glass_steps[0].short_instruction == "OPEN Sw2"
        assert len(glass.hud_banner) <= 80

        ntl = _alert(
            severity=SeverityLevel.HIGH,
            source_module=SourceModule.ENERGY_LOSS,
            asset_id="feeder_meters",
            step=95,
        )
        ntl_glass = adapter.build_glass_payload(ntl)
        assert "AUTO-DISCONNECT DISABLED" in ntl_glass.safety_lock_notice
        ntl_mobile = adapter.build_mobile_payload(ntl)
        assert ntl_mobile.mcptt_talkgroup == "tg-field-ops-dispatch"

        thermal = _alert(severity=SeverityLevel.WARNING, step=52)
        assert adapter.build_glass_payload(thermal).safety_lock_notice == (
            "VERIFY FIELD CONDITIONS"
        )

        adapter.store.persist_and_enqueue_alert(flisr, "ieee123", 8)
        assert adapter.mobile_payload(flisr.alert_id).alert_id == flisr.alert_id
        assert adapter.glass_payload(flisr.alert_id).alert_id == flisr.alert_id
        with pytest.raises(KeyError):
            adapter.mobile_payload("missing-alert")
    finally:
        adapter.close()


def test_mcptt_escalation_routing_delivery_and_acknowledgment_transcript(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "escalations.sqlite"
    adapter = EcrioAdapterService.from_config(db_path=db_path)
    try:
        critical = _flisr_alert()
        escalation = adapter.escalate_alert(critical)
        assert escalation is not None
        assert len(escalation.escalation_id) == 36
        assert escalation.channel_type == "MCPTT_PTT"
        assert escalation.talkgroup_id == "tg-control-room-primary"
        assert escalation.recipient_roles == ("CONTROL_ROOM", "FIELD_CREW")
        assert escalation.sender_role == "GRIDMIND_EDGE_AI"
        assert escalation.requires_operator_approval is True
        assert escalation.auto_disconnect is False
        assert escalation.delivery_latency_ms == 18.5
        assert escalation.delivery_status == "DELIVERED"
        repeated = adapter.escalate_alert(critical)
        assert repeated is not None
        assert repeated.escalation_id == escalation.escalation_id
        assert len(adapter.list_escalations(alert_id=critical.alert_id)) == 1

        high = _alert(severity=SeverityLevel.HIGH, step=51)
        high_esc = adapter.escalate_alert(high)
        assert high_esc is not None
        assert high_esc.channel_type == "IMS_SIP"
        assert high_esc.talkgroup_id == "tg-field-ops-dispatch"
        assert high_esc.recipient_roles == ("CONTROL_ROOM", "FIELD_CREW")

        warning = _alert(severity=SeverityLevel.WARNING, step=52)
        warning_esc = adapter.escalate_alert(warning)
        assert warning_esc is not None
        assert warning_esc.channel_type == "RCS_FALLBACK"
        assert warning_esc.recipient_roles == ("FIELD_CREW",)
        assert warning_esc.talkgroup_id == "tg-field-ops-dispatch"

        info = _alert(severity=SeverityLevel.INFO, step=53)
        assert adapter.escalate_alert(info) is None

        adapter.set_connectivity(ConnectivityMode.OFFLINE, "test_outage")
        offline_alert = _alert(severity=SeverityLevel.WARNING, asset_id="xfm1", step=54)
        offline_esc = adapter.escalate_alert(offline_alert)
        assert offline_esc is not None
        assert offline_esc.delivery_status == "BUFFERED_OFFLINE"
        adapter.set_connectivity(ConnectivityMode.ONLINE, "test_restore")

        adapter.store.persist_and_enqueue_alert(critical, "ieee123", 8)
        acknowledged = adapter.acknowledge_alert(
            critical.alert_id, "op-7", "dispatching field crew"
        )
        assert acknowledged.sync_status is SyncStatus.ACKNOWLEDGED
        transcripts = adapter.list_escalations(alert_id=critical.alert_id)
        assert len(transcripts) == 2
        ack_transcript = next(
            item for item in transcripts if item.sender_role == "CONTROL_ROOM"
        )
        assert ack_transcript.recipient_roles == ("FIELD_CREW",)
        assert ack_transcript.auto_disconnect is False
        assert ack_transcript.requires_operator_approval is True
        assert "op-7" in ack_transcript.message_text
        assert "dispatching field crew" in ack_transcript.message_text
        assert all(item.auto_disconnect is False for item in adapter.list_escalations())

        resolved = adapter.resolve_alert(critical.alert_id, "op-7", "restored")
        assert resolved.sync_status is SyncStatus.RESOLVED
        with pytest.raises(AdapterStateError):
            adapter.acknowledge_alert(critical.alert_id, "op-8", "late ack")
        with pytest.raises(AdapterStateError):
            adapter.resolve_alert(critical.alert_id, "op-8", "duplicate resolve")
        with pytest.raises(KeyError):
            adapter.acknowledge_alert("missing-alert", "op-7")
    finally:
        adapter.close()

    reopened = EcrioAdapterService.from_config(db_path=db_path)
    try:
        persisted = reopened.list_escalations()
        assert len(persisted) >= 5
        assert any(item.sender_role == "CONTROL_ROOM" for item in persisted)
        assert all(item.auto_disconnect is False for item in persisted)
        assert reopened.heartbeat().total_escalations == len(persisted)
    finally:
        reopened.close()


def test_adapter_validates_scenario_parameters(tmp_path: Path) -> None:
    adapter = EcrioAdapterService.from_config(db_path=tmp_path / "validation.sqlite")
    try:
        with pytest.raises(AdapterValidationError):
            adapter.run_scenario(
                ScenarioRunRequest(
                    scenario_id="scenario_a", disconnect_step=60, reconnect_step=40
                )
            )
        with pytest.raises(ValidationError):
            ScenarioRunRequest(scenario_id="scenario_z")
        with pytest.raises(AdapterStateError):
            adapter.set_connectivity(ConnectivityMode.SYNCING, "manual")
    finally:
        adapter.close()
