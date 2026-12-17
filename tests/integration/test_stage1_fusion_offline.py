"""Part C Stage 1 integration: 5-module pipeline, fusion & offline resilience.

Replays the three canonical scenarios through the real ``ScenarioRunner`` /
OpenDSS physics / ONNX Runtime plugins / SQLite WAL store:

* Scenario A (IEEE 13 thermal overload) - mandatory cloud-disconnect offline
  resilience gate with store-and-forward FIFO replay on reconnect.
* Scenario B (IEEE 123 faults) - FLISR priority and EMS suspension conflict.
* Scenario C (IEEE 123 solar + NTL) - 5-module fusion, NTL alert persistence
  and operator acknowledge/resolve lifecycle across a database reopen.
"""

from pathlib import Path

from gridmind.edge_runtime import (
    ConnectivityMode,
    GridMindEdgePipeline,
    OfflineEdgeStore,
    SimulatedCloudSink,
)
from gridmind.schemas import (
    EcrioAlertEnvelope,
    LossClassification,
    SeverityLevel,
    SourceModule,
    SyncStatus,
    TelemetryFrame,
)
from gridmind.simulation.scenario_runner import ScenarioRunner, load_scenario_config
from gridmind.telemetry import (
    InMemoryTelemetryBroker,
    TelemetryPublisher,
    TelemetrySubscriber,
)

ROOT = Path(__file__).resolve().parents[2]
SCENARIOS = ROOT / "configs" / "scenarios"


def _stream_setup(
    feeder_id: str, scenario_file: str
) -> tuple[ScenarioRunner, TelemetrySubscriber]:
    scenario = load_scenario_config(SCENARIOS / scenario_file)
    broker = InMemoryTelemetryBroker()
    broker.connect()
    publisher = TelemetryPublisher(broker, topic_prefix="gridmind")
    subscriber = TelemetrySubscriber(broker, topic_prefix="gridmind", feeder_id=feeder_id)
    runner = ScenarioRunner(scenario, project_root=ROOT, publisher=publisher)
    return runner, subscriber


def _alert_text(alert: EcrioAlertEnvelope) -> str:
    return alert.model_dump_json()


def test_scenario_a_cloud_disconnect_offline_resilience(tmp_path: Path) -> None:
    runner, subscriber = _stream_setup("ieee13", "scenario_a_overload.yaml")
    sink = SimulatedCloudSink()
    db_path = tmp_path / "scenario_a_edge.sqlite"
    pipeline = GridMindEdgePipeline.from_scenario_runner(
        runner, db_path, sink, project_root=ROOT
    )
    outputs = []
    modes: list[ConnectivityMode] = []
    pending_offline: list[int] = []
    delivered_at_79 = 0
    reconnect_report = None
    try:
        def on_frame(frame: TelemetryFrame) -> None:
            nonlocal delivered_at_79, reconnect_report
            step = frame.sim_step
            if step == 40:
                pipeline.resilience.set_offline("simulated_wan_outage")
                sink.is_reachable = False
            if step == 80:
                sink.is_reachable = True
                reconnect_report = pipeline.resilience.reconnect_and_sync("wan_restored")
            output = pipeline.process_frame(frame)
            outputs.append(output)
            modes.append(pipeline.resilience.mode)
            if 40 <= step <= 79:
                pending_offline.append(pipeline.store.get_store_stats().pending_outbox)
                for alert in output.decision.alerts:
                    stored = pipeline.store.get_alert(alert.alert_id)
                    assert stored is not None
                    assert stored.sync_status is SyncStatus.LOCAL_QUEUED
            if step == 79:
                delivered_at_79 = len(sink.delivered_envelopes)

        subscriber.subscribe(on_frame)
        result = runner.run()

        assert result.total_steps == 96
        assert len(outputs) == 96
        assert subscriber.dead_letter_count == 0
        assert [output.frame.sim_step for output in outputs] == list(range(96))
        assert all(output.pipeline_latency_ms >= 0.0 for output in outputs)

        # Steps 0..39 ONLINE, 40..79 OFFLINE, 80..95 ONLINE again.
        assert all(mode is ConnectivityMode.ONLINE for mode in modes[:40])
        assert all(mode is ConnectivityMode.OFFLINE for mode in modes[40:80])
        assert all(mode is ConnectivityMode.ONLINE for mode in modes[80:])

        # No alert was delivered while offline, but local WAL depth grew.
        assert delivered_at_79 == 0
        assert max(pending_offline) > 0
        offline_alerts = [
            (output.frame.sim_step, alert)
            for output in outputs
            if 40 <= output.frame.sim_step <= 79
            for alert in output.decision.alerts
        ]
        assert len(offline_alerts) > 0
        assert all(output.persistence.telemetry_saved for output in outputs[40:80])
        assert all(output.persistence.decision_saved for output in outputs[40:80])

        thermal_offline = [
            alert
            for _step, alert in offline_alerts
            if alert.source_module is SourceModule.TRANSFORMER_INTEL
        ]
        risk_levels = {alert.mobile_card.key_metrics["risk_level"] for alert in thermal_offline}
        assert {"ELEVATED", "HIGH", "CRITICAL"} <= risk_levels
        ems_offline = [
            alert
            for _step, alert in offline_alerts
            if alert.source_module is SourceModule.RENEWABLE_EMS
        ]
        assert len(ems_offline) > 0
        assert any("kW" in alert.summary for alert in ems_offline)

        assert reconnect_report is not None
        assert reconnect_report.attempted == len(offline_alerts)
        assert reconnect_report.synced == len(offline_alerts)
        assert reconnect_report.failed == 0
        assert reconnect_report.dead_lettered == 0
        assert reconnect_report.remaining_pending == 0
        assert reconnect_report.final_mode is ConnectivityMode.ONLINE

        # 100% delivery, strict chronological FIFO order, zero duplicates/drops.
        assert len(sink.delivered_envelopes) > 0
        assert sink.duplicate_delivery_count == 0
        delivered_ids = [alert.alert_id for alert in sink.delivered_envelopes]
        stored_ids = [alert.alert_id for alert in pipeline.store.list_alerts(limit=1000)]
        assert delivered_ids == stored_ids
        assert len(set(delivered_ids)) == len(delivered_ids)
        delivered_steps = [alert.timestamp_utc for alert in sink.delivered_envelopes]
        assert delivered_steps == sorted(delivered_steps)
        assert set(sink.received_idempotency_keys) == {
            f"alert:{alert_id}" for alert_id in delivered_ids
        }

        second_sync = pipeline.resilience.sync_pending()
        assert second_sync.attempted == 0
        assert second_sync.synced == 0
        assert second_sync.remaining_pending == 0
        assert second_sync.final_mode is ConnectivityMode.ONLINE

        audit = pipeline.store.list_connectivity_audit()
        assert [(entry.previous_mode, entry.new_mode) for entry in audit] == [
            (ConnectivityMode.ONLINE, ConnectivityMode.OFFLINE),
            (ConnectivityMode.OFFLINE, ConnectivityMode.SYNCING),
            (ConnectivityMode.SYNCING, ConnectivityMode.ONLINE),
        ]
        assert audit[0].reason == "simulated_wan_outage"
        assert audit[1].reason == "wan_restored"

        stats = pipeline.store.get_store_stats()
        assert stats.journal_mode == "wal"
        assert stats.telemetry_rows == 96
        assert stats.decision_rows == 96
        assert stats.total_alerts == len(delivered_ids)
        assert stats.pending_outbox == 0
        assert stats.dead_letter_outbox == 0
        assert all(
            alert.sync_status is SyncStatus.SYNCED
            for alert in pipeline.store.list_alerts(limit=1000)
        )

        health = pipeline.host.health_check()
        assert health["status"] == "HEALTHY"
        assert health["loaded_plugins"] == 8
        assert set(health["plugins"]) == {
            "transformer_risk",
            "transformer_fault_mode",
            "fault_classifier",
            "microgrid_renewable_forecast",
            "grid_anomaly_detector",
            "pv_load_forecast",
            "ntl_ranker",
            "ntl_root_cause_classifier",
        }
        assert all(
            int(plugin["error_count"]) == 0 for plugin in health["plugins"].values()
        )
    finally:
        pipeline.close()


def test_scenario_b_flisr_priority_and_ems_conflict_suppression(tmp_path: Path) -> None:
    runner, subscriber = _stream_setup("ieee123", "scenario_b_flisr.yaml")
    sink = SimulatedCloudSink()
    pipeline = GridMindEdgePipeline.from_scenario_runner(
        runner, tmp_path / "scenario_b_edge.sqlite", sink, project_root=ROOT
    )
    outputs = []
    try:
        def on_frame(frame: TelemetryFrame) -> None:
            outputs.append(pipeline.process_frame(frame))

        subscriber.subscribe(on_frame)
        result = runner.run()
        assert result.total_steps == 24
        assert len(outputs) == 24
        assert subscriber.dead_letter_count == 0

        faulted_indices = list(range(8, 12)) + list(range(16, 20))
        healthy_indices = list(range(0, 8)) + list(range(12, 16)) + list(range(20, 24))
        for index in faulted_indices:
            output = outputs[index]
            assert output.flisr_plan.fault_detected is True
            assert output.decision.ems_dispatch_permitted is False
            assert output.decision.dominant_module is SourceModule.FAULT_FLISR
            assert output.decision.highest_severity is SeverityLevel.CRITICAL
            assert output.decision.safety_violations == ()
            assert output.decision.safety_checks_passed is True
            assert output.decision.operator_approvals_pending == 1
            assert output.decision.conflict_resolutions
            conflict = " ".join(output.decision.conflict_resolutions)
            assert output.flisr_plan.suspected_section in conflict
            assert "suspended Module 3" in conflict
            assert "restoration" in conflict

        for index in healthy_indices:
            output = outputs[index]
            assert output.flisr_plan.fault_detected is False
            assert output.decision.ems_dispatch_permitted is True
            assert output.decision.dominant_module is not SourceModule.FAULT_FLISR
            assert output.decision.conflict_resolutions == ()
            assert all(
                alert.source_module is not SourceModule.FAULT_FLISR
                for alert in output.decision.alerts
            )

        # Deduplicated FLISR alerts on the first step of each fault window.
        assert outputs[8].flisr_plan.fault_type.value == "SLG"
        assert outputs[8].flisr_plan.suspected_section == "zone-02"
        slg_alerts = [
            alert
            for alert in outputs[8].decision.alerts
            if alert.source_module is SourceModule.FAULT_FLISR
        ]
        assert len(slg_alerts) == 1
        slg_alert = slg_alerts[0]
        assert slg_alert.severity is SeverityLevel.CRITICAL
        slg_glass = [step.short_instruction for step in slg_alert.glass_steps.steps]
        assert slg_glass[:4] == [
            "OPEN Sw2",
            "OPEN Sw4",
            "OPEN Sw6",
            "CLOSE gridmind_tie_135_160",
        ]
        assert any("OPERATOR APPROVAL REQUIRED" in text for text in slg_glass)
        slg_mobile = _alert_text(slg_alert.mobile_card).lower()
        for token in ("sw2", "sw4", "sw6", "gridmind_tie_135_160", "operator approval"):
            assert token in slg_mobile
        slg_glass_text = " ".join(slg_glass).lower()
        for token in ("sw2", "sw4", "sw6", "gridmind_tie_135_160", "operator approval"):
            assert token in slg_glass_text

        assert outputs[16].flisr_plan.fault_type.value == "THREE_PHASE"
        assert outputs[16].flisr_plan.suspected_section == "zone-04"
        three_phase_alerts = [
            alert
            for alert in outputs[16].decision.alerts
            if alert.source_module is SourceModule.FAULT_FLISR
        ]
        assert len(three_phase_alerts) == 1
        three_phase_alert = three_phase_alerts[0]
        assert three_phase_alert.severity is SeverityLevel.CRITICAL
        tp_glass = [step.short_instruction for step in three_phase_alert.glass_steps.steps]
        assert tp_glass[:3] == [
            "OPEN Sw4",
            "OPEN Sw5",
            "CLOSE gridmind_tie_151_300",
        ]
        assert any("OPERATOR APPROVAL REQUIRED" in text for text in tp_glass)
        tp_mobile = _alert_text(three_phase_alert.mobile_card).lower()
        for token in ("sw4", "sw5", "gridmind_tie_151_300", "operator approval"):
            assert token in tp_mobile

        flisr_alerts = [
            alert
            for output in outputs
            for alert in output.decision.alerts
            if alert.source_module is SourceModule.FAULT_FLISR
        ]
        assert len(flisr_alerts) == 2
        assert all(alert.severity is SeverityLevel.CRITICAL for alert in flisr_alerts)

        stats = pipeline.store.get_store_stats()
        assert stats.journal_mode == "wal"
        assert stats.telemetry_rows == 24
        assert stats.decision_rows == 24
        assert stats.pending_outbox == 0
        assert sink.duplicate_delivery_count == 0
        assert len(sink.delivered_envelopes) == stats.total_alerts
        assert pipeline.resilience.mode is ConnectivityMode.ONLINE
        health = pipeline.host.health_check()
        assert health["status"] == "HEALTHY"
        assert health["loaded_plugins"] == 8
        assert all(
            int(plugin["error_count"]) == 0 for plugin in health["plugins"].values()
        )
    finally:
        pipeline.close()


def test_scenario_c_five_module_fusion_and_ntl_audit_persistence(tmp_path: Path) -> None:
    runner, subscriber = _stream_setup("ieee123", "scenario_c_solar_ntl.yaml")
    sink = SimulatedCloudSink()
    db_path = tmp_path / "scenario_c_edge.sqlite"
    pipeline = GridMindEdgePipeline.from_scenario_runner(
        runner, db_path, sink, project_root=ROOT
    )
    outputs = []
    try:
        def on_frame(frame: TelemetryFrame) -> None:
            output = pipeline.process_frame(
                frame, run_ntl_audit=(frame.sim_step == 95)
            )
            outputs.append(output)

        subscriber.subscribe(on_frame)
        result = runner.run()
        assert result.total_steps == 96
        assert len(outputs) == 96
        assert subscriber.dead_letter_count == 0
        assert all(output.state_estimate.converged for output in outputs)

        stats = pipeline.store.get_store_stats()
        assert stats.journal_mode == "wal"
        assert stats.telemetry_rows == 96
        assert stats.decision_rows == 96
        assert stats.pending_outbox == 0

        last = outputs[95]
        assert last.ntl_audit is not None
        assert last.ntl_audit.auto_disconnect is False
        suspected = {
            record.meter_id
            for record in last.ntl_audit.suspicious_accounts
            if record.classification is LossClassification.SUSPECTED_NTL
        }
        assert suspected == {"s47", "s48", "s49b"}
        assert last.decision.safety_checks_passed is True

        ntl_alerts = [
            (output, alert)
            for output in outputs
            for alert in output.decision.alerts
            if alert.source_module is SourceModule.ENERGY_LOSS
        ]
        assert len(ntl_alerts) >= 1
        audit_output, alert = ntl_alerts[-1]
        assert audit_output.frame.sim_step == 95
        assert alert.severity in (SeverityLevel.HIGH, SeverityLevel.WARNING)
        assert alert.mobile_card.inspection_checklist
        assert alert.glass_steps.steps
        assert audit_output.decision.safety_checks_passed is True
        assert audit_output.decision.safety_violations == ()
        alert_text = _alert_text(alert)
        for token in ("s48", "s49b", "s47", "auto_disconnect=False"):
            assert token in alert_text
        assert alert.mobile_card.key_metrics["auto_disconnect"] == "false"
        assert alert.mobile_card.requires_acknowledgment is True

        # Operator workflow persists across a real SQLite reopen.
        acknowledged = pipeline.store.acknowledge_alert(
            alert.alert_id, "operator-c1", "field audit scheduled"
        )
        assert acknowledged.sync_status is SyncStatus.ACKNOWLEDGED
        assert acknowledged.acknowledged_at_utc is not None
        assert acknowledged.operator_notes is not None
        assert "field audit scheduled" in acknowledged.operator_notes
        resolved = pipeline.store.resolve_alert(
            alert.alert_id, "operator-c2", "bypass found and corrected"
        )
        assert resolved.sync_status is SyncStatus.RESOLVED
        assert resolved.resolved_at_utc is not None
        assert resolved.operator_notes is not None
        assert "field audit scheduled" in resolved.operator_notes
        assert "bypass found and corrected" in resolved.operator_notes
        assert len(pipeline.store.list_alerts(sync_status=SyncStatus.RESOLVED)) == 1
        assert len(pipeline.store.list_alerts(severity=SeverityLevel.HIGH)) >= 1
        health = pipeline.host.health_check()
        assert health["status"] == "HEALTHY"
        assert health["loaded_plugins"] == 8
        assert set(health["plugins"]) == {
            "transformer_risk",
            "transformer_fault_mode",
            "fault_classifier",
            "microgrid_renewable_forecast",
            "grid_anomaly_detector",
            "pv_load_forecast",
            "ntl_ranker",
            "ntl_root_cause_classifier",
        }
        assert all(
            int(plugin["error_count"]) == 0 for plugin in health["plugins"].values()
        )
    finally:
        pipeline.close()

    reopened = OfflineEdgeStore(db_path)
    try:
        persisted = reopened.get_alert(alert.alert_id)
        assert persisted is not None
        assert persisted.sync_status is SyncStatus.RESOLVED
        assert persisted.resolved_at_utc is not None
        assert persisted.operator_notes is not None
        assert "field audit scheduled" in persisted.operator_notes
        assert "bypass found and corrected" in persisted.operator_notes
        reopened_stats = reopened.get_store_stats()
        assert reopened_stats.journal_mode == "wal"
        assert reopened_stats.telemetry_rows == 96
        assert reopened_stats.decision_rows == 96
        assert len(reopened.list_alerts(feeder_id="ieee123", limit=1000)) == (
            reopened_stats.total_alerts
        )
    finally:
        reopened.close()
