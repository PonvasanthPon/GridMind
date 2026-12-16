"""Unit tests for Part C Stage 1 - SQLite WAL store & offline resilience manager."""

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from gridmind.edge_runtime import (
    ConnectivityMode,
    DecisionEngineConfig,
    FusedDecisionSnapshot,
    OfflineEdgeStore,
    OfflineResilienceManager,
    SimulatedCloudSink,
    deterministic_alert_id,
    load_decision_engine_config,
)
from gridmind.schemas import (
    EcrioAlertEnvelope,
    GlassOverlayStep,
    GlassOverlaySteps,
    MobileAlertCard,
    SeverityLevel,
    SourceModule,
    SyncStatus,
    TelemetryFrame,
)

ROOT = Path(__file__).resolve().parents[2]
CONFIG = load_decision_engine_config(ROOT / "configs" / "decision_engine.yaml")
START = datetime(2026, 12, 15, 8, 0, tzinfo=UTC)


def _frame(step: int, feeder_id: str = "ieee123") -> TelemetryFrame:
    return TelemetryFrame(
        frame_id=f"frame-{step:05d}",
        timestamp_utc=START + timedelta(minutes=15 * step),
        sim_step=step,
        dt_seconds=900.0,
        feeder_id=feeder_id,
        substation_p_kw=2000.0,
        substation_q_kvar=0.0,
        technical_losses_kw=20.0,
        bus_measurements={},
        branch_currents_a={},
        transformers={},
        smart_meters={},
        pv_outputs_kw={},
        bess_soc_pct={},
        bess_power_kw={},
        switch_states={},
        ambient_temp_c=25.0,
        sensor_observability_pct=0.0,
    )


def _alert(
    step: int,
    index: int = 0,
    *,
    feeder_id: str = "ieee123",
    severity: SeverityLevel = SeverityLevel.WARNING,
) -> EcrioAlertEnvelope:
    asset_id = f"asset-{index}"
    alert_id = deterministic_alert_id(
        feeder_id, SourceModule.TRANSFORMER_INTEL, asset_id, step, severity
    )
    return EcrioAlertEnvelope(
        alert_id=alert_id,
        timestamp_utc=START + timedelta(minutes=15 * step),
        feeder_id=feeder_id,
        source_module=SourceModule.TRANSFORMER_INTEL,
        severity=severity,
        asset_id=asset_id,
        summary=f"Test alert {index} at step {step}",
        mobile_card=MobileAlertCard(
            headline="Test alert",
            asset_id=asset_id,
            severity=severity,
            key_metrics={"step": str(step)},
            root_cause_summary="Synthetic test root cause",
            inspection_checklist=["Inspect the asset"],
        ),
        glass_steps=GlassOverlaySteps(
            asset_id=asset_id,
            hud_banner="Test alert",
            steps=[GlassOverlayStep(step_number=1, short_instruction="Inspect the asset")],
        ),
    )


def _decision(
    step: int, alerts: list[EcrioAlertEnvelope] | None = None, feeder_id: str = "ieee123"
) -> FusedDecisionSnapshot:
    items = tuple(alerts or [])
    return FusedDecisionSnapshot(
        timestamp_utc=START + timedelta(minutes=15 * step),
        sim_step=step,
        feeder_id=feeder_id,
        composite_risk_score=25.0 if items else 0.0,
        highest_severity=SeverityLevel.WARNING if items else SeverityLevel.INFO,
        dominant_module=SourceModule.TRANSFORMER_INTEL if items else None,
        alerts=items,
        suppressed_duplicate_count=0,
        conflict_resolutions=(),
        safety_violations=(),
        safety_checks_passed=True,
        ems_dispatch_permitted=True,
        operator_approvals_pending=0,
    )


def test_file_backed_store_uses_wal_and_memory_store_works(tmp_path: Path) -> None:
    db_path = tmp_path / "edge.sqlite"
    store = OfflineEdgeStore(db_path)
    try:
        stats = store.get_store_stats()
        assert stats.journal_mode == "wal"
        assert stats.telemetry_rows == 0
        assert stats.decision_rows == 0
        assert stats.total_alerts == 0
        assert stats.outbox_pending == 0
        with sqlite3.connect(db_path) as direct:
            row = direct.execute("PRAGMA journal_mode").fetchone()
            assert row is not None and str(row[0]).lower() == "wal"
            tables = {
                str(r[0])
                for r in direct.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            assert {
                "telemetry_snapshots",
                "fused_decisions",
                "alerts",
                "outbox_queue",
                "connectivity_audit",
            } <= tables
    finally:
        store.close()

    memory = OfflineEdgeStore(":memory:")
    try:
        assert memory.save_telemetry(_frame(1)) is True
        assert memory.get_store_stats().telemetry_rows == 1
    finally:
        memory.close()


def test_duplicate_alert_id_creates_one_alert_and_one_outbox_row(tmp_path: Path) -> None:
    store = OfflineEdgeStore(tmp_path / "dedupe.sqlite")
    try:
        envelope = _alert(3, 1)
        assert store.persist_and_enqueue_alert(envelope, "ieee123", 3) is True
        assert store.persist_and_enqueue_alert(envelope, "ieee123", 3) is False
        stats = store.get_store_stats()
        assert stats.total_alerts == 1
        assert stats.pending_outbox == 1
        assert stats.synced_outbox == 0
        pending = store.fetch_pending_outbox()
        assert len(pending) == 1
        record = pending[0]
        assert record.idempotency_key == f"alert:{envelope.alert_id}"
        assert record.alert_id == envelope.alert_id
        assert record.state == "PENDING"
        assert record.attempt_count == 0
        assert record.last_error is None
        assert record.envelope() == envelope

        frame = _frame(3)
        assert store.save_telemetry(frame) is True
        assert store.save_telemetry(frame) is False
        decision = _decision(3, [envelope])
        assert store.save_decision(decision) is True
        assert store.save_decision(decision) is False
        assert store.get_store_stats().telemetry_rows == 1
        assert store.get_store_stats().decision_rows == 1
    finally:
        store.close()


def test_managed_offline_buffer_reconnect_fifo_sync_and_idempotent_retry(
    tmp_path: Path,
) -> None:
    store = OfflineEdgeStore(tmp_path / "offline.sqlite")
    sink = SimulatedCloudSink()
    manager = OfflineResilienceManager(store, sink, CONFIG)
    try:
        assert manager.mode is ConnectivityMode.ONLINE
        manager.set_offline("wan_down")
        assert manager.mode is ConnectivityMode.OFFLINE
        expected_ids: list[str] = []
        for step in range(1, 6):
            alerts = [_alert(step, 0), _alert(step, 1)] if step == 3 else [_alert(step, 0)]
            if step == 5:
                alerts = []
            decision = _decision(step, alerts)
            result = manager.ingest_step(_frame(step), decision)
            expected_ids.extend(alert.alert_id for alert in alerts)
            assert result.alerts_persisted == len(alerts)
            assert result.alerts_duplicate == 0
        assert len(expected_ids) == 5
        assert manager.mode is ConnectivityMode.OFFLINE
        assert sink.delivered_envelopes == []
        stats = store.get_store_stats()
        assert stats.telemetry_rows == 5
        assert stats.decision_rows == 5
        assert stats.total_alerts == 5
        assert stats.pending_outbox == 5
        queued = store.list_alerts(sync_status=SyncStatus.LOCAL_QUEUED)
        assert [alert.alert_id for alert in queued] == expected_ids

        offline_report = manager.sync_pending()
        assert offline_report.attempted == 0
        assert offline_report.remaining_pending == 5
        assert offline_report.final_mode is ConnectivityMode.OFFLINE

        report = manager.reconnect_and_sync("wan_restored")
        assert report.attempted == 5
        assert report.synced == 5
        assert report.failed == 0
        assert report.dead_lettered == 0
        assert report.remaining_pending == 0
        assert report.final_mode is ConnectivityMode.ONLINE
        assert [alert.alert_id for alert in sink.delivered_envelopes] == expected_ids
        assert sink.received_idempotency_keys == [f"alert:{aid}" for aid in expected_ids]
        assert sink.duplicate_delivery_count == 0
        assert store.get_store_stats().pending_outbox == 0
        assert store.get_store_stats().synced_outbox == 5
        assert all(
            alert.sync_status is SyncStatus.SYNCED
            for alert in store.list_alerts(feeder_id="ieee123")
        )

        again = manager.sync_pending()
        assert again.attempted == 0
        assert again.synced == 0
        assert again.failed == 0
        assert again.remaining_pending == 0
        assert again.final_mode is ConnectivityMode.ONLINE
        assert len(sink.delivered_envelopes) == 5

        audit = store.list_connectivity_audit()
        assert [(entry.previous_mode, entry.new_mode) for entry in audit] == [
            (ConnectivityMode.ONLINE, ConnectivityMode.OFFLINE),
            (ConnectivityMode.OFFLINE, ConnectivityMode.SYNCING),
            (ConnectivityMode.SYNCING, ConnectivityMode.ONLINE),
        ]
        assert audit[0].reason == "wan_down"
        assert audit[1].reason == "wan_restored"
        assert audit[1].pending_queue_depth == 5
        assert audit[2].pending_queue_depth == 0
    finally:
        store.close()


def test_mid_drain_partial_failure_keeps_synced_rows_and_recovers(
    tmp_path: Path,
) -> None:
    store = OfflineEdgeStore(tmp_path / "partial.sqlite")
    sink = SimulatedCloudSink(fail_after_n_deliveries=2)
    manager = OfflineResilienceManager(store, sink, CONFIG)
    try:
        manager.set_offline("planned_outage")
        expected_ids: list[str] = []
        for step in range(1, 6):
            alerts = [_alert(step, 0)]
            manager.ingest_step(_frame(step), _decision(step, alerts))
            expected_ids.extend(a.alert_id for a in alerts)
        first = manager.reconnect_and_sync("link_back")
        assert first.attempted == 3
        assert first.synced == 2
        assert first.failed == 1
        assert first.dead_lettered == 0
        assert first.remaining_pending == 3
        assert first.final_mode is ConnectivityMode.OFFLINE
        assert manager.mode is ConnectivityMode.OFFLINE
        assert [a.alert_id for a in sink.delivered_envelopes] == expected_ids[:2]
        assert sink.duplicate_delivery_count == 0
        stats = store.get_store_stats()
        assert stats.synced_outbox == 2
        assert stats.pending_outbox == 3
        assert len(store.list_alerts(sync_status=SyncStatus.SYNCED)) == 2
        assert len(store.list_alerts(sync_status=SyncStatus.LOCAL_QUEUED)) == 3
        pending = store.fetch_pending_outbox()
        assert [record.alert_id for record in pending] == expected_ids[2:]
        assert pending[0].attempt_count == 1
        assert pending[0].last_error is not None
        assert pending[0].last_error.startswith("ConnectionError")

        second = manager.reconnect_and_sync("link_back_again")
        assert second.attempted == 3
        assert second.synced == 3
        assert second.failed == 0
        assert second.dead_lettered == 0
        assert second.remaining_pending == 0
        assert second.final_mode is ConnectivityMode.ONLINE
        assert [a.alert_id for a in sink.delivered_envelopes] == expected_ids
        assert sink.duplicate_delivery_count == 0
        assert len(store.list_alerts(sync_status=SyncStatus.SYNCED)) == 5
        audit = [
            (entry.previous_mode, entry.new_mode)
            for entry in store.list_connectivity_audit()
        ]
        assert audit == [
            (ConnectivityMode.ONLINE, ConnectivityMode.OFFLINE),
            (ConnectivityMode.OFFLINE, ConnectivityMode.SYNCING),
            (ConnectivityMode.SYNCING, ConnectivityMode.OFFLINE),
            (ConnectivityMode.OFFLINE, ConnectivityMode.SYNCING),
            (ConnectivityMode.SYNCING, ConnectivityMode.ONLINE),
        ]
    finally:
        store.close()


def test_online_ingest_transport_failure_falls_back_offline_without_loss(
    tmp_path: Path,
) -> None:
    store = OfflineEdgeStore(tmp_path / "fallback.sqlite")
    sink = SimulatedCloudSink(is_reachable=False)
    manager = OfflineResilienceManager(store, sink, CONFIG)
    try:
        alerts = [_alert(1, 0), _alert(1, 1)]
        result = manager.ingest_step(_frame(1), _decision(1, alerts))
        assert result.alerts_persisted == 2
        assert result.pending_outbox == 2
        assert manager.mode is ConnectivityMode.OFFLINE
        assert store.get_store_stats().pending_outbox == 2
        audit = store.list_connectivity_audit()
        assert len(audit) == 1
        assert audit[0].previous_mode is ConnectivityMode.ONLINE
        assert audit[0].new_mode is ConnectivityMode.OFFLINE
        assert audit[0].reason.startswith("sync_failed")
        sink.is_reachable = True
        report = manager.reconnect_and_sync("back")
        assert report.synced == 2
        assert report.failed == 0
        assert report.remaining_pending == 0
        assert report.final_mode is ConnectivityMode.ONLINE
        assert sink.duplicate_delivery_count == 0
    finally:
        store.close()


def test_retry_exhaustion_dead_letters_poison_row_and_drains_next(
    tmp_path: Path,
) -> None:
    store = OfflineEdgeStore(tmp_path / "dead.sqlite")
    sink = SimulatedCloudSink(is_reachable=False)
    manager = OfflineResilienceManager(
        store, sink, CONFIG, max_retry_attempts=3, initial_mode=ConnectivityMode.OFFLINE
    )
    try:
        first_alert = _alert(1, 0)
        second_alert = _alert(2, 0)
        manager.ingest_step(_frame(1), _decision(1, [first_alert]))
        manager.ingest_step(_frame(2), _decision(2, [second_alert]))
        first = manager.reconnect_and_sync("try_1")
        assert first.failed == 1
        assert first.dead_lettered == 0
        assert first.remaining_pending == 2
        assert manager.mode is ConnectivityMode.OFFLINE
        second = manager.reconnect_and_sync("try_2")
        assert second.failed == 1
        assert second.dead_lettered == 0
        assert second.remaining_pending == 2
        third = manager.reconnect_and_sync("try_3")
        assert third.failed == 1
        assert third.dead_lettered == 1
        assert third.synced == 0
        assert third.remaining_pending == 1
        stats = store.get_store_stats()
        assert stats.dead_letter_outbox == 1
        assert stats.pending_outbox == 1
        assert sink.delivered_envelopes == []

        sink.is_reachable = True
        recovery = manager.reconnect_and_sync("try_4")
        assert recovery.synced == 1
        assert recovery.failed == 0
        assert recovery.remaining_pending == 0
        assert recovery.final_mode is ConnectivityMode.ONLINE
        assert [a.alert_id for a in sink.delivered_envelopes] == [second_alert.alert_id]
        assert store.get_alert(first_alert.alert_id) is not None
    finally:
        store.close()


def test_direct_outbox_failure_and_retry_contract(tmp_path: Path) -> None:
    store = OfflineEdgeStore(tmp_path / "direct.sqlite")
    try:
        envelope = _alert(4, 0)
        store.persist_and_enqueue_alert(envelope, "ieee123", 4)
        record = store.fetch_pending_outbox()[0]
        assert store.record_outbox_failure(record.seq_id, "first", 2) == "PENDING"
        pending = store.fetch_pending_outbox()
        assert pending[0].attempt_count == 1
        assert pending[0].last_error == "first"
        assert store.record_outbox_failure(record.seq_id, "second", 2) == "DEAD_LETTER"
        assert store.fetch_pending_outbox() == []
        assert store.get_store_stats().dead_letter_outbox == 1
        with pytest.raises(KeyError):
            store.mark_outbox_synced(record.seq_id, "missing-alert", datetime.now(UTC))
    finally:
        store.close()


def test_crash_restart_durability_reopens_sqlite_file_and_drains(tmp_path: Path) -> None:
    db_path = tmp_path / "restart.sqlite"
    store = OfflineEdgeStore(db_path)
    sink = SimulatedCloudSink()
    manager = OfflineResilienceManager(store, sink, CONFIG)
    expected_ids: list[str] = []
    try:
        manager.set_offline("restart_test")
        for step in range(1, 4):
            alerts = [_alert(step, 0), _alert(step, 1)] if step == 2 else [_alert(step, 0)]
            manager.ingest_step(_frame(step), _decision(step, alerts))
            expected_ids.extend(alert.alert_id for alert in alerts)
        before = store.get_store_stats()
        assert before.telemetry_rows == 3
        assert before.decision_rows == 3
        assert before.total_alerts == 4
        assert before.pending_outbox == 4
    finally:
        store.close()

    reopened = OfflineEdgeStore(db_path)
    try:
        stats = reopened.get_store_stats()
        assert stats.journal_mode == "wal"
        assert stats.telemetry_rows == 3
        assert stats.decision_rows == 3
        assert stats.total_alerts == 4
        assert stats.pending_outbox == 4
        assert [a.alert_id for a in reopened.list_alerts()] == expected_ids
        new_sink = SimulatedCloudSink()
        new_manager = OfflineResilienceManager(
            reopened, new_sink, CONFIG, initial_mode=ConnectivityMode.OFFLINE
        )
        report = new_manager.reconnect_and_sync("after_restart")
        assert report.attempted == 4
        assert report.synced == 4
        assert report.failed == 0
        assert report.remaining_pending == 0
        assert report.final_mode is ConnectivityMode.ONLINE
        assert [a.alert_id for a in new_sink.delivered_envelopes] == expected_ids
        assert new_sink.duplicate_delivery_count == 0
        assert reopened.get_store_stats().synced_outbox == 4
    finally:
        reopened.close()


def test_operator_ack_resolve_persistence_and_offline_status_preservation(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "operator.sqlite"
    store = OfflineEdgeStore(db_path)
    sink = SimulatedCloudSink()
    manager = OfflineResilienceManager(store, sink, CONFIG)
    try:
        manager.set_offline("offline_ops")
        alert = _alert(1, 0)
        resolved_offline = _alert(1, 1)
        manager.ingest_step(_frame(1), _decision(1, [alert, resolved_offline]))
        acked = store.acknowledge_alert(alert.alert_id, "op-7", "panel sealed")
        assert acked.sync_status is SyncStatus.ACKNOWLEDGED
        assert acked.acknowledged_at_utc is not None
        assert acked.operator_notes is not None
        assert "op-7" in acked.operator_notes
        assert "panel sealed" in acked.operator_notes
        assert store.get_alert(alert.alert_id) == acked

        resolved = store.resolve_alert(resolved_offline.alert_id, "op-8", "meter replaced")
        assert resolved.sync_status is SyncStatus.RESOLVED
        assert resolved.resolved_at_utc is not None
        assert resolved.operator_notes is not None
        assert "meter replaced" in resolved.operator_notes

        report = manager.reconnect_and_sync("link_back")
        assert report.synced == 2
        assert report.failed == 0
        # Sync refreshes outbox/alerts delivery state but never overwrites
        # locally recorded operator statuses.
        after_ack_sync = store.get_alert(alert.alert_id)
        assert after_ack_sync is not None
        assert after_ack_sync.sync_status is SyncStatus.ACKNOWLEDGED
        after_resolve_sync = store.get_alert(resolved_offline.alert_id)
        assert after_resolve_sync is not None
        assert after_resolve_sync.sync_status is SyncStatus.RESOLVED
        assert store.get_store_stats().synced_outbox == 2

        final = store.resolve_alert(alert.alert_id, "op-9", "bypass removed")
        assert final.sync_status is SyncStatus.RESOLVED
        assert final.resolved_at_utc is not None
        assert final.operator_notes is not None
        assert "panel sealed" in final.operator_notes
        assert "bypass removed" in final.operator_notes

        assert len(store.list_alerts(feeder_id="ieee123")) == 2
        assert len(store.list_alerts(sync_status=SyncStatus.RESOLVED)) == 2
        assert len(store.list_alerts(severity=SeverityLevel.WARNING)) == 2
        assert store.list_alerts(feeder_id="other") == []
        assert store.get_alert("does-not-exist") is None
        with pytest.raises(KeyError):
            store.acknowledge_alert("does-not-exist", "op")
        with pytest.raises(KeyError):
            store.resolve_alert("does-not-exist", "op")
    finally:
        store.close()

    with sqlite3.connect(db_path) as direct:
        row = direct.execute(
            "SELECT acknowledged_by, acknowledged_at_utc, resolved_at_utc, operator_notes "
            "FROM alerts WHERE alert_id = ?",
            (alert.alert_id,),
        ).fetchone()
        assert row is not None
        assert row[0] == "op-7"
        assert row[1] is not None
        assert row[2] is not None
        assert "panel sealed" in str(row[3])
        assert "bypass removed" in str(row[3])

    reopened = OfflineEdgeStore(db_path)
    try:
        persisted = reopened.get_alert(alert.alert_id)
        assert persisted is not None
        assert persisted.sync_status is SyncStatus.RESOLVED
        assert persisted.operator_notes is not None
        assert "panel sealed" in persisted.operator_notes
        assert "bypass removed" in persisted.operator_notes
        assert persisted.resolved_at_utc is not None
    finally:
        reopened.close()


def test_store_context_manager_close_guard_and_config_validation(tmp_path: Path) -> None:
    db_path = tmp_path / "ctx.sqlite"
    with OfflineEdgeStore(db_path) as store:
        assert store.save_telemetry(_frame(1)) is True
        decision = _decision(1)
        assert store.save_decision(decision) is True
        stats = store.get_store_stats()
        assert stats.telemetry_snapshots == 1
        assert stats.fused_decisions == 1
        assert stats.alerts == 0
        assert stats.outbox_pending == 0
    with pytest.raises(RuntimeError, match="closed"):
        store.get_store_stats()

    with pytest.raises(ValueError):
        OfflineResilienceManager(
            OfflineEdgeStore(":memory:"),
            SimulatedCloudSink(),
            DecisionEngineConfig(),
            max_retry_attempts=0,
        )
    with pytest.raises(ValueError):
        OfflineResilienceManager(
            OfflineEdgeStore(":memory:"),
            SimulatedCloudSink(),
            DecisionEngineConfig(),
            default_batch_size=-1,
        )
