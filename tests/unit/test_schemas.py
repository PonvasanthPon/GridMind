"""Unit tests for the canonical GRIDMIND data contracts (Stage 3, Phase 1A)."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from gridmind.schemas import (
    BusVoltageMeasurement,
    DispatchPlanEvent,
    EcrioAlertEnvelope,
    FaultType,
    FlisrPlanEvent,
    GlassOverlayStep,
    GlassOverlaySteps,
    GridMindModel,
    LossClassification,
    MobileAlertCard,
    NtlAuditEvent,
    RiskLevel,
    SensorQualityFlag,
    SeverityLevel,
    SmartMeterReading,
    SourceModule,
    StateEstimateResult,
    SuspiciousAccountRecord,
    SwitchingStep,
    SyncStatus,
    TelemetryFrame,
    TransformerRiskEvent,
    TransformerSensorReading,
)

TIMESTAMP = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
WINDOW_START = datetime(2026, 12, 14, 0, 0, tzinfo=UTC)
WINDOW_END = datetime(2026, 12, 15, 0, 0, tzinfo=UTC)


# --------------------------------------------------------------------------- #
# Builders for the seven canonical contracts
# --------------------------------------------------------------------------- #
def make_telemetry_frame() -> TelemetryFrame:
    return TelemetryFrame(
        frame_id="ieee13-step-00007",
        timestamp_utc=TIMESTAMP,
        sim_step=7,
        dt_seconds=900.0,
        feeder_id="ieee13",
        substation_p_kw=3567.05,
        substation_q_kvar=1736.44,
        technical_losses_kw=112.39,
        bus_measurements={
            "sourcebus": BusVoltageMeasurement(
                bus_id="sourcebus",
                phase_voltages_pu={1: 1.0, 2: 1.0, 3: 1.0},
                phase_angles_deg={1: 0.0, 2: -120.0, 3: 120.0},
            ),
            "671": BusVoltageMeasurement(
                bus_id="671",
                phase_voltages_pu={},
                observed=False,
                quality=SensorQualityFlag.MISSING,
            ),
        },
        branch_currents_a={"650632": [120.5, 118.2, 119.9]},
        transformers={
            "sub": TransformerSensorReading(
                asset_id="sub",
                load_kva=3967.2,
                rated_kva=5000.0,
                load_factor_k=0.7934,
                phase_currents_a=[18.0, 19.7, 22.3],
                phase_unbalance_pct=11.41,
                ambient_temp_c=30.0,
                top_oil_temp_c=85.2,
                hot_spot_temp_c=110.4,
                aging_factor_faa=1.02,
            )
        },
        smart_meters={
            "671": SmartMeterReading(
                meter_id="671",
                bus_id="671",
                interval_kwh=288.75,
                true_interval_kwh=288.75,
            )
        },
        pv_outputs_kw={"gridmind_pv_671": 120.0},
        bess_soc_pct={"gridmind_bess_671": 50.0},
        bess_power_kw={"gridmind_bess_671": 0.0},
        switch_states={"Line.671692": True},
        ambient_temp_c=30.0,
        sensor_observability_pct=37.5,
        metadata={"scenario": "scenario_a_overload", "run": 1, "ratio": 0.5, "flag": True},
    )


def make_state_estimate() -> StateEstimateResult:
    return StateEstimateResult(
        timestamp_utc=TIMESTAMP,
        sim_step=7,
        feeder_id="ieee13",
        converged=True,
        estimated_voltages_pu={"671": {1: 0.998, 2: 1.002, 3: 0.995}},
        estimated_angles_deg={"671": {1: -1.2, 2: -121.4, 3: 118.9}},
        voltage_rmse_pu=0.0021,
        max_normalized_residual=2.4,
        bad_data_flags=["634a"],
        observability_pct=35.0,
        solve_time_ms=4.2,
    )


def make_transformer_risk_event() -> TransformerRiskEvent:
    return TransformerRiskEvent(
        timestamp_utc=TIMESTAMP,
        sim_step=7,
        asset_id="sub",
        load_factor_k=1.28,
        top_oil_c=108.4,
        hot_spot_c=124.2,
        thermal_residual_c=3.1,
        rate_of_rise_c_per_min=0.42,
        aging_factor_faa=3.6,
        anomaly_score=0.71,
        risk_level=RiskLevel.HIGH,
        recommended_headroom_kva=820.0,
        inspection_action="Inspect radiators and verify fan operation",
        inference_latency_ms=1.8,
    )


def make_flisr_plan_event() -> FlisrPlanEvent:
    return FlisrPlanEvent(
        timestamp_utc=TIMESTAMP,
        sim_step=9,
        feeder_id="ieee123",
        fault_detected=True,
        fault_type=FaultType.SLG,
        suspected_section="60-97",
        affected_buses=["60", "61", "62"],
        unserved_kw=420.0,
        switching_sequence=[
            SwitchingStep(
                order=1,
                switch_name="Line.Sw5",
                action="OPEN",
                rationale="Isolate the faulted section",
            ),
            SwitchingStep(
                order=2,
                switch_name="Line.Sw7",
                action="CLOSE",
                rationale="Back-feed from the adjacent feeder",
            ),
        ],
        restored_kw=395.0,
        radiality_verified=True,
        powerflow_verified=True,
        solve_time_ms=12.4,
    )


def make_dispatch_plan_event() -> DispatchPlanEvent:
    return DispatchPlanEvent(
        timestamp_utc=TIMESTAMP,
        sim_step=40,
        feeder_id="ieee123",
        horizon_steps=4,
        bess_setpoints_kw={"gridmind_bess_23": [100.0, 50.0, -25.0, -100.0]},
        flexible_load_shed_kw={"flex_1": [0.0, 0.0, 10.0, 20.0]},
        predicted_pv_kw=[820.0, 900.0, 910.0, 880.0],
        predicted_load_kw=[2400.0, 2500.0, 2550.0, 2600.0],
        expected_curtailment_kwh=0.0,
        expected_peak_reduction_pct=12.5,
        solve_time_ms=38.0,
    )


def make_ntl_audit_event() -> NtlAuditEvent:
    return NtlAuditEvent(
        window_start_utc=WINDOW_START,
        window_end_utc=WINDOW_END,
        feeder_id="ieee123",
        energy_supplied_kwh=51200.0,
        energy_metered_kwh=47800.0,
        technical_loss_kwh=1800.0,
        unexplained_residual_kwh=1600.0,
        unexplained_loss_pct=3.13,
        suspicious_accounts=[
            SuspiciousAccountRecord(
                meter_id="s47",
                bus_id="47",
                anomaly_score=0.92,
                classification=LossClassification.SUSPECTED_NTL,
                estimated_missing_kwh=756.0,
                recommended_audit_action="Schedule field inspection of meter s47",
            )
        ],
    )


def make_ecrio_alert_envelope() -> EcrioAlertEnvelope:
    return EcrioAlertEnvelope(
        alert_id="alert-0001",
        timestamp_utc=TIMESTAMP,
        feeder_id="ieee13",
        source_module=SourceModule.TRANSFORMER_INTEL,
        severity=SeverityLevel.HIGH,
        asset_id="sub",
        summary="Substation transformer approaching planned-overload hot-spot limit",
        mobile_card=MobileAlertCard(
            headline="Transformer sub thermal risk",
            asset_id="sub",
            severity=SeverityLevel.HIGH,
            key_metrics={"Hot-Spot": "124.2 C", "Load Factor": "1.28 pu"},
            root_cause_summary="Sustained afternoon overload combined with cooling degradation",
            inspection_checklist=[
                "Verify radiator airflow and fan operation",
                "Check oil level and ambient conditions",
            ],
        ),
        glass_steps=GlassOverlaySteps(
            asset_id="sub",
            hud_banner="TX SUB - THERMAL RISK",
            steps=[
                GlassOverlayStep(
                    step_number=1,
                    short_instruction="Scan transformer nameplate",
                    safety_warning="Keep 2 m clearance",
                ),
                GlassOverlayStep(step_number=2, short_instruction="Photograph radiator bank"),
            ],
        ),
        sync_status=SyncStatus.LOCAL_QUEUED,
    )


CONTRACT_BUILDERS: list[Callable[[], GridMindModel]] = [
    make_telemetry_frame,
    make_state_estimate,
    make_transformer_risk_event,
    make_flisr_plan_event,
    make_dispatch_plan_event,
    make_ntl_audit_event,
    make_ecrio_alert_envelope,
]


# --------------------------------------------------------------------------- #
# Round-trip, versioning and immutability
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("builder", CONTRACT_BUILDERS, ids=lambda builder: builder.__name__)
def test_json_round_trip_is_lossless(builder: Callable[[], GridMindModel]) -> None:
    contract = builder()
    restored = type(contract).model_validate_json(contract.model_dump_json())
    assert restored == contract


@pytest.mark.parametrize("builder", CONTRACT_BUILDERS, ids=lambda builder: builder.__name__)
def test_envelopes_carry_schema_version(builder: Callable[[], GridMindModel]) -> None:
    contract = builder()
    assert contract.schema_version == "1.0.0"


def test_contracts_are_immutable() -> None:
    frame = make_telemetry_frame()
    with pytest.raises(ValidationError):
        frame.sim_step = 99


@pytest.mark.parametrize("builder", CONTRACT_BUILDERS, ids=lambda builder: builder.__name__)
def test_extra_fields_are_rejected(builder: Callable[[], GridMindModel]) -> None:
    contract = builder()
    payload = contract.model_dump()
    payload["unexpected_field"] = 1
    with pytest.raises(ValidationError):
        type(contract).model_validate(payload)


# --------------------------------------------------------------------------- #
# Timestamp validation
# --------------------------------------------------------------------------- #
def test_naive_timestamp_is_rejected() -> None:
    payload = make_telemetry_frame().model_dump()
    payload["timestamp_utc"] = datetime(2026, 12, 15, 12, 0)
    with pytest.raises(ValidationError, match="timezone-aware"):
        TelemetryFrame.model_validate(payload)


def test_non_utc_offset_is_rejected() -> None:
    payload = make_ecrio_alert_envelope().model_dump()
    payload["timestamp_utc"] = datetime(2026, 12, 15, 12, 0, tzinfo=timezone(timedelta(hours=2)))
    with pytest.raises(ValidationError, match="UTC"):
        EcrioAlertEnvelope.model_validate(payload)


def test_ntl_window_timestamps_must_be_aware() -> None:
    payload = make_ntl_audit_event().model_dump()
    payload["window_start_utc"] = datetime(2026, 12, 14, 0, 0)
    with pytest.raises(ValidationError, match="timezone-aware"):
        NtlAuditEvent.model_validate(payload)


# --------------------------------------------------------------------------- #
# Hard safety invariants
# --------------------------------------------------------------------------- #
def test_flisr_cannot_bypass_operator_approval() -> None:
    payload = make_flisr_plan_event().model_dump()
    payload["requires_operator_approval"] = False
    with pytest.raises(ValidationError):
        FlisrPlanEvent.model_validate(payload)


def test_flisr_defaults_to_operator_approval() -> None:
    assert make_flisr_plan_event().requires_operator_approval is True


def test_ntl_cannot_auto_disconnect() -> None:
    payload = make_ntl_audit_event().model_dump()
    payload["auto_disconnect"] = True
    with pytest.raises(ValidationError):
        NtlAuditEvent.model_validate(payload)


def test_ntl_defaults_to_no_auto_disconnect() -> None:
    assert make_ntl_audit_event().auto_disconnect is False


# --------------------------------------------------------------------------- #
# Cross-field consistency
# --------------------------------------------------------------------------- #
def test_dispatch_plan_horizon_must_match_predictions() -> None:
    payload = make_dispatch_plan_event().model_dump()
    payload["predicted_pv_kw"] = [820.0, 900.0]
    with pytest.raises(ValidationError, match="predicted_pv_kw"):
        DispatchPlanEvent.model_validate(payload)

    payload = make_dispatch_plan_event().model_dump()
    payload["predicted_load_kw"] = [2400.0]
    with pytest.raises(ValidationError, match="predicted_load_kw"):
        DispatchPlanEvent.model_validate(payload)


def test_dispatch_plan_bess_schedule_must_match_horizon() -> None:
    payload = make_dispatch_plan_event().model_dump()
    payload["bess_setpoints_kw"] = {"gridmind_bess_23": [100.0, 50.0]}
    with pytest.raises(ValidationError, match="bess_setpoints_kw"):
        DispatchPlanEvent.model_validate(payload)


def test_dispatch_plan_flexible_load_schedule_must_match_horizon() -> None:
    payload = make_dispatch_plan_event().model_dump()
    payload["flexible_load_shed_kw"] = {"flex_1": [0.0]}
    with pytest.raises(ValidationError, match="flexible_load_shed_kw"):
        DispatchPlanEvent.model_validate(payload)


def test_ntl_window_must_be_forward_in_time() -> None:
    payload = make_ntl_audit_event().model_dump()
    payload["window_end_utc"] = payload["window_start_utc"] - timedelta(hours=1)
    with pytest.raises(ValidationError, match="window_end_utc"):
        NtlAuditEvent.model_validate(payload)


# --------------------------------------------------------------------------- #
# HUD / field-level constraints
# --------------------------------------------------------------------------- #
def test_glass_overlay_text_limits() -> None:
    with pytest.raises(ValidationError):
        GlassOverlayStep(step_number=1, short_instruction="x" * 81)
    with pytest.raises(ValidationError):
        GlassOverlayStep(step_number=1, short_instruction="ok", safety_warning="y" * 81)

    step = GlassOverlayStep(step_number=1, short_instruction="x" * 80, safety_warning="y" * 80)
    assert len(step.short_instruction) == 80


def test_glass_overlay_requires_steps_and_banner_limit() -> None:
    with pytest.raises(ValidationError):
        GlassOverlaySteps(asset_id="sub", hud_banner="TX", steps=[])
    with pytest.raises(ValidationError):
        GlassOverlaySteps(
            asset_id="sub",
            hud_banner="z" * 61,
            steps=[GlassOverlayStep(step_number=1, short_instruction="ok")],
        )


def test_mobile_card_requires_checklist() -> None:
    with pytest.raises(ValidationError):
        MobileAlertCard(
            headline="h",
            asset_id="sub",
            severity=SeverityLevel.INFO,
            key_metrics={},
            root_cause_summary="none",
            inspection_checklist=[],
        )


def test_bus_measurement_phase_and_magnitude_validation() -> None:
    with pytest.raises(ValidationError, match="phase keys"):
        BusVoltageMeasurement(bus_id="671", phase_voltages_pu={4: 1.0})
    with pytest.raises(ValidationError, match=r">= 0\.0"):
        BusVoltageMeasurement(bus_id="671", phase_voltages_pu={1: -0.1})


def test_telemetry_frame_value_ranges() -> None:
    payload = make_telemetry_frame().model_dump()
    payload["bess_soc_pct"] = {"gridmind_bess_671": 101.0}
    with pytest.raises(ValidationError, match="state of charge"):
        TelemetryFrame.model_validate(payload)

    payload = make_telemetry_frame().model_dump()
    payload["sensor_observability_pct"] = 120.0
    with pytest.raises(ValidationError):
        TelemetryFrame.model_validate(payload)

    payload = make_telemetry_frame().model_dump()
    payload["branch_currents_a"] = {"650632": [-1.0]}
    with pytest.raises(ValidationError, match="negative phase current"):
        TelemetryFrame.model_validate(payload)


def test_transformer_sensor_reading_requires_positive_rating() -> None:
    with pytest.raises(ValidationError):
        TransformerSensorReading(
            asset_id="sub",
            load_kva=10.0,
            rated_kva=0.0,
            load_factor_k=1.0,
            phase_currents_a=[1.0],
            phase_unbalance_pct=0.0,
            ambient_temp_c=25.0,
            top_oil_temp_c=60.0,
            hot_spot_temp_c=80.0,
            aging_factor_faa=0.1,
        )


def test_risk_event_score_is_bounded() -> None:
    payload = make_transformer_risk_event().model_dump()
    payload["anomaly_score"] = 1.5
    with pytest.raises(ValidationError):
        TransformerRiskEvent.model_validate(payload)
