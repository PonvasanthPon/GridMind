"""Unit tests for Part C Stage 1 - decision fusion engine & safety guardrails."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from gridmind.edge_runtime import (
    GRIDMIND_NAMESPACE_UUID,
    DecisionEngineConfig,
    DecisionFusionEngine,
    SafetyViolationRecord,
    deterministic_alert_id,
    load_decision_engine_config,
)
from gridmind.schemas import (
    DispatchPlanEvent,
    EcrioAlertEnvelope,
    FaultType,
    FlisrPlanEvent,
    LossClassification,
    NtlAuditEvent,
    RiskLevel,
    SeverityLevel,
    SourceModule,
    StateEstimateResult,
    SuspiciousAccountRecord,
    SwitchingStep,
    SyncStatus,
    TelemetryFrame,
    TransformerRiskEvent,
)

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "configs" / "decision_engine.yaml"
START = datetime(2026, 12, 15, 8, 0, tzinfo=UTC)
HORIZON = 4


def _frame(step: int = 10, feeder_id: str = "ieee123") -> TelemetryFrame:
    return TelemetryFrame(
        frame_id=f"test-step-{step:05d}",
        timestamp_utc=START + timedelta(minutes=15 * step),
        sim_step=step,
        dt_seconds=900.0,
        feeder_id=feeder_id,
        substation_p_kw=2500.0,
        substation_q_kvar=0.0,
        technical_losses_kw=30.0,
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


def _risk(
    asset_id: str = "sub",
    risk_level: RiskLevel = RiskLevel.CRITICAL,
    *,
    step: int = 10,
    headroom: float = 0.0,
) -> TransformerRiskEvent:
    return TransformerRiskEvent(
        timestamp_utc=START + timedelta(minutes=15 * step),
        sim_step=step,
        asset_id=asset_id,
        load_factor_k=1.15,
        top_oil_c=105.0,
        hot_spot_c=135.0 if risk_level is RiskLevel.CRITICAL else 112.0,
        thermal_residual_c=15.0,
        rate_of_rise_c_per_min=0.5,
        aging_factor_faa=4.2,
        anomaly_score=0.9,
        risk_level=risk_level,
        recommended_headroom_kva=headroom,
        inspection_action="Reduce transformer loading and inspect cooling",
        inference_latency_ms=0.2,
    )


def _flisr_plan(
    *,
    fault_detected: bool = True,
    fault_type: FaultType = FaultType.SLG,
    section: str = "zone-02",
    radiality: bool = True,
    powerflow: bool = True,
    step: int = 10,
) -> FlisrPlanEvent:
    bullets = [
        SwitchingStep(order=1, switch_name="Line.Sw2", action="OPEN", rationale="isolate"),
        SwitchingStep(order=2, switch_name="Line.Sw4", action="OPEN", rationale="isolate"),
        SwitchingStep(order=3, switch_name="Line.Sw6", action="OPEN", rationale="isolate"),
        SwitchingStep(
            order=4,
            switch_name="Line.gridmind_tie_135_160",
            action="CLOSE",
            rationale="backfeed",
        ),
    ]
    return FlisrPlanEvent(
        timestamp_utc=START + timedelta(minutes=15 * step),
        sim_step=step,
        feeder_id="ieee123",
        fault_detected=fault_detected,
        fault_type=fault_type if fault_detected else FaultType.NONE,
        suspected_section=section if fault_detected else None,
        affected_buses=["60"] if fault_detected else [],
        unserved_kw=1975.0 if fault_detected else 0.0,
        switching_sequence=bullets if fault_detected else [],
        restored_kw=1425.0 if fault_detected else 0.0,
        radiality_verified=radiality,
        powerflow_verified=powerflow,
        requires_operator_approval=True,
        solve_time_ms=3.0,
    )


def _dispatch_plan(
    *,
    shed_kw: float = 0.0,
    curtailment_kwh: float = 0.0,
    step: int = 10,
) -> DispatchPlanEvent:
    return DispatchPlanEvent(
        timestamp_utc=START + timedelta(minutes=15 * step),
        sim_step=step,
        feeder_id="ieee123",
        horizon_steps=HORIZON,
        bess_setpoints_kw={"gridmind_bess_23": [-100.0, 0.0, 0.0, 0.0]},
        flexible_load_shed_kw={"feeder_flexible_load": [shed_kw] * HORIZON},
        predicted_pv_kw=[300.0] * HORIZON,
        predicted_load_kw=[2500.0] * HORIZON,
        expected_curtailment_kwh=curtailment_kwh,
        expected_peak_reduction_pct=4.5,
        transformer_headroom_respected=True,
        solve_time_ms=2.0,
    )


def _state_estimate(bad_data_flags: list[str] | None = None) -> StateEstimateResult:
    return StateEstimateResult(
        timestamp_utc=START,
        sim_step=10,
        feeder_id="ieee123",
        converged=True,
        estimated_voltages_pu={"bus": {1: 1.02, 2: 1.02, 3: 1.02}},
        estimated_angles_deg={"bus": {1: 0.0, 2: 0.0, 3: 0.0}},
        voltage_rmse_pu=0.004,
        max_normalized_residual=4.2,
        bad_data_flags=list(bad_data_flags or []),
        observability_pct=85.0,
        solve_time_ms=10.0,
    )


def _suspicious(
    meter_id: str, classification: LossClassification = LossClassification.SUSPECTED_NTL
) -> SuspiciousAccountRecord:
    return SuspiciousAccountRecord(
        meter_id=meter_id,
        bus_id="bus-60",
        anomaly_score=0.98 if classification is LossClassification.SUSPECTED_NTL else 0.05,
        classification=classification,
        estimated_missing_kwh=400.0,
        recommended_audit_action="Inspect meter seals and CT/VT wiring",
    )


def _ntl_audit(
    accounts: list[SuspiciousAccountRecord] | None = None,
) -> NtlAuditEvent:
    end = START + timedelta(hours=24)
    return NtlAuditEvent(
        window_start_utc=START,
        window_end_utc=end,
        feeder_id="ieee123",
        energy_supplied_kwh=53000.0,
        energy_metered_kwh=49500.0,
        technical_loss_kwh=720.0,
        unexplained_residual_kwh=2780.0,
        unexplained_loss_pct=5.25,
        suspicious_accounts=list(accounts or []),
        auto_disconnect=False,
    )


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
def test_config_loads_canonical_yaml() -> None:
    config = load_decision_engine_config(CONFIG_PATH)
    assert config.deduplication.cooldown_steps == 4
    assert config.deduplication.escalate_immediately is True
    assert config.risk_weights.flisr_fault_critical == 45.0
    assert config.risk_weights.transformer_critical == 35.0
    assert config.thresholds.ems_alert_shed_kw == 100.0
    assert config.thresholds.ntl_min_suspicious_accounts == 1
    assert config.safety.require_flisr_operator_approval is True
    assert config.safety.suspend_ems_on_active_fault is True
    assert config.offline_sync.max_retry_attempts == 5
    assert config.offline_sync.default_batch_size == 50


def test_config_rejects_invalid_values() -> None:
    with pytest.raises(ValidationError):
        DecisionEngineConfig(deduplication={"cooldown_steps": -1})
    with pytest.raises(ValidationError):
        DecisionEngineConfig(thresholds={"ems_alert_shed_kw": -5.0})
    with pytest.raises(ValidationError):
        DecisionEngineConfig(offline_sync={"max_retry_attempts": 0})
    with pytest.raises(ValidationError):
        DecisionEngineConfig(safety={"extra_field": True})


# --------------------------------------------------------------------------- #
# Alerts, ordering and composite risk
# --------------------------------------------------------------------------- #
def test_single_transformer_alert_has_card_hud_and_score() -> None:
    engine = DecisionFusionEngine(load_decision_engine_config(CONFIG_PATH))
    snapshot = engine.evaluate(_frame(10), transformer_risks=[_risk("sub", RiskLevel.CRITICAL)])

    assert snapshot.composite_risk_score == pytest.approx(35.0)
    assert snapshot.highest_severity is SeverityLevel.CRITICAL
    assert snapshot.dominant_module is SourceModule.TRANSFORMER_INTEL
    assert snapshot.safety_checks_passed is True
    assert len(snapshot.alerts) == 1
    alert = snapshot.alerts[0]
    assert isinstance(alert, EcrioAlertEnvelope)
    assert alert.source_module is SourceModule.TRANSFORMER_INTEL
    assert alert.severity is SeverityLevel.CRITICAL
    assert alert.asset_id == "sub"
    assert alert.mobile_card.key_metrics["risk_level"] == "CRITICAL"
    assert alert.mobile_card.key_metrics["hot_spot_c"] == "135.00"
    assert alert.mobile_card.key_metrics["recommended_headroom_kva"] == "0.0"
    assert alert.mobile_card.requires_acknowledgment is True
    assert alert.mobile_card.inspection_checklist
    assert alert.glass_steps.steps
    assert all(len(step.short_instruction) <= 80 for step in alert.glass_steps.steps)
    assert len(alert.glass_steps.hud_banner) <= 60
    assert "Confirm EMS load relief active" in " ".join(
        step.short_instruction for step in alert.glass_steps.steps
    )
    encoded = alert.model_dump_json()
    assert EcrioAlertEnvelope.model_validate_json(encoded) == alert


def test_alert_ordering_severity_then_module_priority() -> None:
    engine = DecisionFusionEngine()
    snapshot = engine.evaluate(
        _frame(10),
        state_estimate=_state_estimate(["bus-45"]),
        transformer_risks=[_risk("sub", RiskLevel.CRITICAL)],
        dispatch_plan=_dispatch_plan(shed_kw=250.0),
        ntl_audit=_ntl_audit([_suspicious("m-1"), _suspicious("m-2"), _suspicious("m-3")]),
    )
    assert [alert.source_module for alert in snapshot.alerts] == [
        SourceModule.TRANSFORMER_INTEL,
        SourceModule.ENERGY_LOSS,
        SourceModule.STATE_ESTIMATION,
        SourceModule.RENEWABLE_EMS,
    ]
    assert [alert.severity for alert in snapshot.alerts] == [
        SeverityLevel.CRITICAL,
        SeverityLevel.HIGH,
        SeverityLevel.WARNING,
        SeverityLevel.WARNING,
    ]
    assert snapshot.composite_risk_score == pytest.approx(35.0 + 15.0 + 10.0 + 8.0)
    assert snapshot.dominant_module is SourceModule.TRANSFORMER_INTEL
    assert snapshot.highest_severity is SeverityLevel.CRITICAL


def test_composite_risk_score_is_capped_at_100() -> None:
    engine = DecisionFusionEngine()
    snapshot = engine.evaluate(
        _frame(10),
        state_estimate=_state_estimate(["bus-45"]),
        transformer_risks=[_risk("sub", RiskLevel.CRITICAL)],
        flisr_plan=_flisr_plan(),
        dispatch_plan=_dispatch_plan(shed_kw=250.0),
        ntl_audit=_ntl_audit([_suspicious("m-1")]),
    )
    assert snapshot.ems_dispatch_permitted is False
    assert snapshot.composite_risk_score == pytest.approx(100.0)
    assert snapshot.highest_severity is SeverityLevel.CRITICAL
    assert snapshot.dominant_module is SourceModule.FAULT_FLISR
    assert [alert.source_module for alert in snapshot.alerts] == [
        SourceModule.FAULT_FLISR,
        SourceModule.TRANSFORMER_INTEL,
        SourceModule.ENERGY_LOSS,
        SourceModule.STATE_ESTIMATION,
    ]
    assert all(a.source_module is not SourceModule.RENEWABLE_EMS for a in snapshot.alerts)


# --------------------------------------------------------------------------- #
# Deduplication and escalation
# --------------------------------------------------------------------------- #
def test_deduplication_suppresses_repeats_within_cooldown_and_passes_escalation() -> None:
    engine = DecisionFusionEngine()
    first = engine.evaluate(_frame(10), transformer_risks=[_risk("sub", RiskLevel.ELEVATED)])
    duplicate = engine.evaluate(_frame(11), transformer_risks=[_risk("sub", RiskLevel.ELEVATED)])
    duplicate_two = engine.evaluate(
        _frame(12), transformer_risks=[_risk("sub", RiskLevel.ELEVATED)]
    )
    escalated = engine.evaluate(_frame(13), transformer_risks=[_risk("sub", RiskLevel.HIGH)])
    lower = engine.evaluate(_frame(14), transformer_risks=[_risk("sub", RiskLevel.ELEVATED)])
    expired = engine.evaluate(_frame(19), transformer_risks=[_risk("sub", RiskLevel.ELEVATED)])

    assert len(first.alerts) == 1
    assert first.suppressed_duplicate_count == 0
    assert duplicate.alerts == ()
    assert duplicate.suppressed_duplicate_count == 1
    assert duplicate_two.alerts == ()
    assert duplicate_two.suppressed_duplicate_count == 1
    # severity increase passes immediately inside the cooldown window
    assert len(escalated.alerts) == 1
    assert escalated.alerts[0].severity is SeverityLevel.HIGH
    assert escalated.suppressed_duplicate_count == 0
    # lower severity inside the refreshed cooldown is suppressed
    assert lower.alerts == ()
    assert lower.suppressed_duplicate_count == 1
    # cooldown measured from the last *emitted* alert (step 13 -> step 19 > 4)
    assert len(expired.alerts) == 1
    assert expired.alerts[0].severity is SeverityLevel.WARNING

    engine.reset()
    after_reset = engine.evaluate(_frame(19), transformer_risks=[_risk("sub", RiskLevel.ELEVATED)])
    assert len(after_reset.alerts) == 1


def test_deduplication_keys_on_feeder_module_and_asset() -> None:
    engine = DecisionFusionEngine()
    engine.evaluate(_frame(10, "ieee123"), transformer_risks=[_risk("sub", RiskLevel.HIGH)])
    other_asset = engine.evaluate(
        _frame(11, "ieee123"), transformer_risks=[_risk("xfm1", RiskLevel.HIGH)]
    )
    other_feeder = engine.evaluate(
        _frame(11, "ieee13"), transformer_risks=[_risk("sub", RiskLevel.HIGH)]
    )
    assert len(other_asset.alerts) == 1
    assert other_asset.alerts[0].asset_id == "xfm1"
    assert len(other_feeder.alerts) == 1
    assert other_feeder.alerts[0].feeder_id == "ieee13"


# --------------------------------------------------------------------------- #
# Cross-module conflicts and safety guardrails
# --------------------------------------------------------------------------- #
def test_active_flisr_fault_suspends_ems_arbitrage() -> None:
    engine = DecisionFusionEngine()
    snapshot = engine.evaluate(
        _frame(10),
        flisr_plan=_flisr_plan(fault_detected=True, section="zone-02"),
        dispatch_plan=_dispatch_plan(shed_kw=400.0),
    )
    assert snapshot.ems_dispatch_permitted is False
    assert snapshot.safety_checks_passed is True
    assert snapshot.operator_approvals_pending == 1
    assert len(snapshot.conflict_resolutions) == 1
    conflict = snapshot.conflict_resolutions[0]
    assert "zone-02" in conflict
    assert "suspended Module 3" in conflict
    assert "restoration" in conflict
    assert [alert.source_module for alert in snapshot.alerts] == [SourceModule.FAULT_FLISR]
    assert snapshot.composite_risk_score == pytest.approx(45.0)
    assert snapshot.dominant_module is SourceModule.FAULT_FLISR


def test_healthy_flisr_allows_ems_advisory() -> None:
    engine = DecisionFusionEngine()
    snapshot = engine.evaluate(
        _frame(10),
        flisr_plan=_flisr_plan(fault_detected=False),
        dispatch_plan=_dispatch_plan(shed_kw=400.0),
    )
    assert snapshot.ems_dispatch_permitted is True
    assert snapshot.conflict_resolutions == ()
    assert snapshot.operator_approvals_pending == 0
    assert [alert.source_module for alert in snapshot.alerts] == [SourceModule.RENEWABLE_EMS]
    assert snapshot.composite_risk_score == pytest.approx(8.0)


def test_flisr_valid_plan_builds_switching_glass_steps_and_approval_gate() -> None:
    engine = DecisionFusionEngine()
    snapshot = engine.evaluate(_frame(10), flisr_plan=_flisr_plan())
    assert snapshot.safety_violations == ()
    assert snapshot.safety_checks_passed is True
    alert = snapshot.alerts[0]
    instructions = [step.short_instruction for step in alert.glass_steps.steps]
    assert instructions[:4] == [
        "OPEN Sw2",
        "OPEN Sw4",
        "OPEN Sw6",
        "CLOSE gridmind_tie_135_160",
    ]
    assert "OPERATOR APPROVAL REQUIRED \u2014 DO NOT AUTO-EXECUTE" in instructions
    assert "radiality_verified" in " ".join(alert.mobile_card.inspection_checklist).lower()
    assert alert.mobile_card.key_metrics["radiality_verified"] == "true"
    assert alert.mobile_card.key_metrics["powerflow_verified"] == "true"
    assert alert.mobile_card.key_metrics["operator_approval_text"] == (
        "OPERATOR APPROVAL REQUIRED \u2014 DO NOT AUTO-EXECUTE"
    )
    assert "1975" in alert.summary
    assert "1425" in alert.summary
    assert alert.severity is SeverityLevel.CRITICAL


def test_flisr_unverified_plan_downgraded_to_manual_without_switching_steps() -> None:
    engine = DecisionFusionEngine()
    snapshot = engine.evaluate(
        _frame(10),
        flisr_plan=_flisr_plan(radiality=False, powerflow=True),
    )
    assert snapshot.safety_checks_passed is False
    assert len(snapshot.safety_violations) == 1
    violation = snapshot.safety_violations[0]
    assert isinstance(violation, SafetyViolationRecord)
    assert violation.source_module is SourceModule.FAULT_FLISR
    assert violation.action_taken == "DOWNGRADED_TO_MANUAL"
    assert "radiality_verified=False" in violation.detail
    assert len(snapshot.alerts) == 1
    alert = snapshot.alerts[0]
    instructions = [step.short_instruction for step in alert.glass_steps.steps]
    assert all(not instruction.startswith(("OPEN", "CLOSE")) for instruction in instructions)
    assert any("HOLD" in instruction for instruction in instructions)
    assert any("OPERATOR APPROVAL REQUIRED" in instruction for instruction in instructions)
    assert alert.mobile_card.key_metrics["switching_sequence"] == "WITHHELD"


def test_flisr_missing_operator_approval_is_blocked() -> None:
    engine = DecisionFusionEngine()
    unsafe_plan = _flisr_plan().model_copy(update={"requires_operator_approval": False})
    snapshot = engine.evaluate(_frame(10), flisr_plan=unsafe_plan)
    assert snapshot.safety_checks_passed is False
    assert any(
        violation.action_taken == "BLOCKED"
        and violation.rule_name == "flisr_operator_approval_required"
        for violation in snapshot.safety_violations
    )
    alert = snapshot.alerts[0]
    instructions = [step.short_instruction for step in alert.glass_steps.steps]
    assert all(not instruction.startswith(("OPEN", "CLOSE")) for instruction in instructions)
    assert alert.mobile_card.key_metrics["switching_sequence"] == "WITHHELD"
    with pytest.raises(ValidationError):
        FlisrPlanEvent.model_validate(
            {**unsafe_plan.model_dump(), "requires_operator_approval": False}
        )


def test_ntl_alert_never_autonomously_disconnects_and_blocks_violation() -> None:
    engine = DecisionFusionEngine()
    audit = _ntl_audit(
        [
            _suspicious("s48"),
            _suspicious("s49b"),
            _suspicious("s47"),
            _suspicious("s50c", LossClassification.METER_DRIFT),
        ]
    )
    snapshot = engine.evaluate(_frame(10), ntl_audit=audit)
    assert snapshot.safety_checks_passed is True
    assert snapshot.composite_risk_score == pytest.approx(15.0)
    assert len(snapshot.alerts) == 1
    alert = snapshot.alerts[0]
    assert alert.source_module is SourceModule.ENERGY_LOSS
    assert alert.severity is SeverityLevel.HIGH
    assert "auto_disconnect=False" in alert.summary
    assert "s48" in alert.summary and "s49b" in alert.summary and "s47" in alert.summary
    assert "s50c" not in alert.mobile_card.key_metrics["suspected_ntl_accounts"]
    assert alert.mobile_card.key_metrics["auto_disconnect"] == "false"
    assert alert.mobile_card.inspection_checklist
    assert alert.glass_steps.steps
    assert "auto_disconnect=False" in alert.glass_steps.steps[-1].short_instruction

    # Drift-only accounts must not raise a suspected-NTL alert.
    drift_only = engine.evaluate(
        _frame(11),
        ntl_audit=_ntl_audit([_suspicious("s50c", LossClassification.METER_DRIFT)]),
    )
    assert drift_only.alerts == ()
    assert drift_only.composite_risk_score == pytest.approx(0.0)

    # Defensive block if a corrupted object ever carries auto_disconnect=True.
    bad_audit = audit.model_copy(update={"auto_disconnect": True})
    blocked = DecisionFusionEngine().evaluate(_frame(10), ntl_audit=bad_audit)
    assert blocked.safety_checks_passed is False
    assert any(
        violation.action_taken == "BLOCKED"
        and violation.rule_name == "ntl_auto_disconnect_forbidden"
        for violation in blocked.safety_violations
    )
    assert all(alert.source_module is not SourceModule.ENERGY_LOSS for alert in blocked.alerts)
    with pytest.raises(ValidationError):
        NtlAuditEvent.model_validate({**audit.model_dump(), "auto_disconnect": True})


# --------------------------------------------------------------------------- #
# Module 4 and Module 3 advisories
# --------------------------------------------------------------------------- #
def test_state_estimation_bad_data_alert_and_ems_curtailment_advisory() -> None:
    engine = DecisionFusionEngine()
    se_snapshot = engine.evaluate(
        _frame(10), state_estimate=_state_estimate(["bus-45", "sensor-9"])
    )
    assert se_snapshot.composite_risk_score == pytest.approx(10.0)
    assert [alert.source_module for alert in se_snapshot.alerts] == [
        SourceModule.STATE_ESTIMATION
    ]
    alert = se_snapshot.alerts[0]
    assert alert.severity is SeverityLevel.WARNING
    assert alert.mobile_card.key_metrics["flagged_bus_ids"] == "bus-45, sensor-9"
    assert "bus-45" in alert.summary and "sensor-9" in alert.summary
    assert alert.mobile_card.key_metrics["observability_pct"] == "85.0"

    clean = engine.evaluate(_frame(11), state_estimate=_state_estimate([]))
    assert clean.alerts == ()
    assert clean.composite_risk_score == pytest.approx(0.0)

    curtail = DecisionFusionEngine().evaluate(
        _frame(10), dispatch_plan=_dispatch_plan(shed_kw=0.0, curtailment_kwh=30.0)
    )
    assert curtail.composite_risk_score == pytest.approx(8.0)
    ems_alert = curtail.alerts[0]
    assert ems_alert.source_module is SourceModule.RENEWABLE_EMS
    assert ems_alert.severity is SeverityLevel.INFO
    assert ems_alert.mobile_card.key_metrics["expected_curtailment_kwh"] == "30.00"
    assert "30.0" in ems_alert.summary

    below = DecisionFusionEngine().evaluate(
        _frame(10), dispatch_plan=_dispatch_plan(shed_kw=50.0, curtailment_kwh=5.0)
    )
    assert below.alerts == ()
    assert below.composite_risk_score == pytest.approx(0.0)


# --------------------------------------------------------------------------- #
# Determinism and schema compatibility
# --------------------------------------------------------------------------- #
def test_cooldown_uses_canonical_key_and_ids_are_deterministic() -> None:
    alert_id = deterministic_alert_id(
        "ieee123", SourceModule.TRANSFORMER_INTEL, "sub", 10, SeverityLevel.CRITICAL
    )
    assert alert_id != deterministic_alert_id(
        "ieee123", SourceModule.TRANSFORMER_INTEL, "sub", 11, SeverityLevel.CRITICAL
    )
    assert alert_id != deterministic_alert_id(
        "ieee123", SourceModule.TRANSFORMER_INTEL, "sub", 10, SeverityLevel.HIGH
    )
    assert str(GRIDMIND_NAMESPACE_UUID) == "2b7c4e1a-9d3f-5c8e-b6a4-1f0d2c3b4a59"
    first = DecisionFusionEngine().evaluate(
        _frame(10), transformer_risks=[_risk("sub", RiskLevel.CRITICAL)]
    )
    second = DecisionFusionEngine().evaluate(
        _frame(10), transformer_risks=[_risk("sub", RiskLevel.CRITICAL)]
    )
    assert first.alerts[0].alert_id == second.alerts[0].alert_id
    assert first.alerts[0].alert_id == alert_id
    assert first.alerts[0].sync_status is SyncStatus.LOCAL_QUEUED
    synced = DecisionFusionEngine().evaluate(
        _frame(10),
        transformer_risks=[_risk("sub", RiskLevel.CRITICAL)],
        initial_sync_status=SyncStatus.SYNCED,
    )
    assert synced.alerts[0].sync_status is SyncStatus.SYNCED
