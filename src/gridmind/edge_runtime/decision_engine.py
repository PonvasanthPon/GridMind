"""Part C Stage 1 - cross-module decision fusion engine & safety guardrails.

Fuses outputs from all five GRIDMIND intelligence modules into one immutable
:class:`FusedDecisionSnapshot` and canonical :class:`EcrioAlertEnvelope`
objects (``iota-dm`` mobile cards + ``iota-dg`` glass overlay steps):

* **Module 2 (FLISR)** active faults are highest priority and suspend Module 3
  economic EMS arbitrage pending operator restoration.
* **Module 1 (Transformer Intelligence)** thermal risk events map to
  operator-facing severity and field-technician HUD instructions.
* **Module 4 (State Estimation)** bad-data flags produce a sensor-integrity
  warning with the flagged bus/sensor identifiers.
* **Module 3 (Renewable EMS)** heavy flexible-load shedding / PV curtailment
  produces an advisory when dispatch is permitted.
* **Module 5 (Energy Loss / NTL)** suspected theft accounts produce a field
  verification audit alert - never an automatic remote disconnect.

Hard safety invariants are enforced defensively: FLISR plans must carry
operator approval, radiality verification and OpenDSS power-flow verification;
NTL audit records must never request ``auto_disconnect``.  Violations are
recorded in ``SafetyViolationRecord`` entries and downgrade or block the alert.

Repeated alerts for the same ``(feeder_id, source_module, asset_id)`` are
deduplicated over a configurable cooldown while strict severity escalations
pass through immediately.  Alert identifiers are deterministic UUIDv5 values so
an offline replay can never create duplicate alert rows.
"""

import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import yaml
from pydantic import Field

from gridmind.schemas import (
    CROSS_MODULE_LOOP_CODES,
    PLATFORM_HEALTH_WEIGHTS,
    BackupHeadroomCheck,
    CrossModuleContext,
    CrossModuleDirective,
    DerAccountingSync,
    DispatchPlanEvent,
    EcrioAlertEnvelope,
    EnergyAccountingWaterfall,
    FaultHoldDirective,
    FlisrPlanEvent,
    GlassOverlayStep,
    GlassOverlaySteps,
    GridAnomalyClassification,
    GridConstraintAudit,
    GridMindModel,
    LossClassification,
    MobileAlertCard,
    NtlAuditEvent,
    PlatformStatus,
    RiskLevel,
    SeverityLevel,
    SourceModule,
    StateEstimateResult,
    SyncStatus,
    TelemetryFrame,
    ThermalReliefDirective,
    TransformerFaultMode,
    TransformerFleetSummary,
    TransformerRiskEvent,
    UnifiedPlatformHealthSnapshot,
    UtcDatetime,
    VoltageGuardDirective,
)

if TYPE_CHECKING:
    from gridmind.modules.renewable_ems.coordinator import (
        EmsStepDiagnostics,
        MicrogridStatusSnapshot,
    )

GRIDMIND_NAMESPACE_UUID = uuid.UUID("2b7c4e1a-9d3f-5c8e-b6a4-1f0d2c3b4a59")


class DeduplicationConfig(GridMindModel):
    """Alert deduplication policy."""

    cooldown_steps: int = Field(default=4, ge=0)
    escalate_immediately: bool = True


class RiskWeightsConfig(GridMindModel):
    """Deterministic composite risk score weights (0-100 scale)."""

    flisr_fault_critical: float = Field(default=45.0, ge=0.0)
    transformer_critical: float = Field(default=35.0, ge=0.0)
    transformer_high: float = Field(default=25.0, ge=0.0)
    transformer_elevated: float = Field(default=12.0, ge=0.0)
    state_estimation_bad_data: float = Field(default=10.0, ge=0.0)
    ems_heavy_load_shed: float = Field(default=8.0, ge=0.0)
    ntl_feeder_alert: float = Field(default=15.0, ge=0.0)


class ThresholdsConfig(GridMindModel):
    """Module trigger thresholds for operator-facing advisory alerts."""

    ems_alert_shed_kw: float = Field(default=100.0, ge=0.0)
    ems_alert_curtailment_kwh: float = Field(default=25.0, ge=0.0)
    se_bad_data_alert_count: int = Field(default=1, ge=0)
    ntl_min_suspicious_accounts: int = Field(default=1, ge=0)


class SafetyConfig(GridMindModel):
    """Hard human-in-the-loop and safety guardrail switches."""

    require_flisr_operator_approval: bool = True
    require_flisr_radiality_verified: bool = True
    require_flisr_powerflow_verified: bool = True
    forbid_ntl_auto_disconnect: bool = True
    suspend_ems_on_active_fault: bool = True


class OfflineSyncConfig(GridMindModel):
    """SQLite WAL / store-and-forward offline resilience settings."""

    max_retry_attempts: int = Field(default=5, ge=1)
    default_batch_size: int = Field(default=50, ge=1)
    sqlite_busy_timeout_ms: int = Field(default=5000, ge=0)


class DecisionEngineConfig(GridMindModel):
    """Top-level Part C config (``configs/decision_engine.yaml``)."""

    deduplication: DeduplicationConfig = Field(default_factory=DeduplicationConfig)
    risk_weights: RiskWeightsConfig = Field(default_factory=RiskWeightsConfig)
    thresholds: ThresholdsConfig = Field(default_factory=ThresholdsConfig)
    safety: SafetyConfig = Field(default_factory=SafetyConfig)
    offline_sync: OfflineSyncConfig = Field(default_factory=OfflineSyncConfig)


def load_decision_engine_config(config_path: str | Path) -> DecisionEngineConfig:
    """Load and validate ``configs/decision_engine.yaml``."""
    path = Path(config_path)
    if not path.is_file():
        raise FileNotFoundError(f"decision engine configuration not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    if not isinstance(raw, dict):
        raise ValueError(f"decision engine configuration must be a mapping: {path}")
    return DecisionEngineConfig.model_validate(raw)


class SafetyViolationRecord(GridMindModel):
    """One hard safety guardrail violation recorded during fusion."""

    source_module: SourceModule
    rule_name: str
    detail: str
    action_taken: Literal["BLOCKED", "DOWNGRADED_TO_MANUAL"]


class FusedDecisionSnapshot(GridMindModel):
    """Immutable cross-module decision state for one telemetry step."""

    timestamp_utc: UtcDatetime
    sim_step: int = Field(ge=0)
    feeder_id: str
    composite_risk_score: float = Field(ge=0.0, le=100.0)
    highest_severity: SeverityLevel
    dominant_module: SourceModule | None
    alerts: tuple[EcrioAlertEnvelope, ...]
    suppressed_duplicate_count: int = Field(ge=0)
    conflict_resolutions: tuple[str, ...]
    safety_violations: tuple[SafetyViolationRecord, ...]
    safety_checks_passed: bool
    ems_dispatch_permitted: bool
    operator_approvals_pending: int = Field(ge=0)


SEVERITY_RANK: dict[SeverityLevel, int] = {
    SeverityLevel.INFO: 0,
    SeverityLevel.WARNING: 1,
    SeverityLevel.HIGH: 2,
    SeverityLevel.CRITICAL: 3,
}

MODULE_PRIORITY: dict[SourceModule, int] = {
    SourceModule.FAULT_FLISR: 0,
    SourceModule.TRANSFORMER_INTEL: 1,
    SourceModule.STATE_ESTIMATION: 2,
    SourceModule.RENEWABLE_EMS: 3,
    SourceModule.ENERGY_LOSS: 4,
}

_TRANSFORMER_SEVERITY: dict[RiskLevel, SeverityLevel] = {
    RiskLevel.ELEVATED: SeverityLevel.WARNING,
    RiskLevel.HIGH: SeverityLevel.HIGH,
    RiskLevel.CRITICAL: SeverityLevel.CRITICAL,
}


def deterministic_alert_id(
    feeder_id: str,
    source_module: SourceModule,
    asset_id: str,
    sim_step: int,
    severity: SeverityLevel,
) -> str:
    """Deterministic UUIDv5 alert identifier (identical across offline replays)."""
    key = f"{feeder_id}|{source_module.value}|{asset_id}|{sim_step}|{severity.value}"
    return str(uuid.uuid5(GRIDMIND_NAMESPACE_UUID, key))


def deterministic_flisr_incident_id(
    feeder_id: str,
    suspected_section: str,
    fault_type: str,
    detected_step: int,
) -> str:
    """Deterministic UUIDv5 incident id from the first-detected fault tuple."""
    key = f"flisr|{feeder_id}|{suspected_section}|{fault_type}|{detected_step}"
    return str(uuid.uuid5(GRIDMIND_NAMESPACE_UUID, key))


def deterministic_cross_module_directive_id(
    feeder_id: str,
    sim_step: int,
    loop_code: str,
) -> str:
    """Deterministic UUIDv5 directive id keyed on (feeder, step, loop)."""
    key = f"cross_module_directive|{feeder_id}|{sim_step}|{loop_code}"
    return str(uuid.uuid5(GRIDMIND_NAMESPACE_UUID, key))


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "\u2026"


def _short_switch_name(switch_name: str) -> str:
    lowered = switch_name.lower()
    for prefix in ("line.", "switch."):
        if lowered.startswith(prefix):
            return switch_name[len(prefix) :]
    return switch_name


def _format_thermal_countdown(minutes: float | None) -> str:
    if minutes is None:
        return "not projected within 2 h"
    if minutes <= 0.0:
        return "0 min (limit reached)"
    return f"{minutes:.0f} min"


def _effective_transformer_risk(event: TransformerRiskEvent) -> RiskLevel:
    """Apply the sensor-fault safety guardrail defensively at fusion time."""
    if event.fault_mode is TransformerFaultMode.SENSOR_FAULT_OR_DRIFT:
        return RiskLevel.ELEVATED
    return event.risk_level


class DecisionFusionEngine:
    """Stateful fuser of all five module outputs with dedup and safety gates."""

    def __init__(self, config: DecisionEngineConfig | None = None) -> None:
        self._config = config if config is not None else DecisionEngineConfig()
        self._dedup: dict[tuple[str, SourceModule, str], tuple[int, SeverityLevel]] = {}

    @property
    def config(self) -> DecisionEngineConfig:
        return self._config

    def reset(self) -> None:
        """Clear per-feeder deduplication state between independent runs."""
        self._dedup.clear()

    # ----------------------------- alert factory ---------------------------- #
    def _build_alert(
        self,
        *,
        frame: TelemetryFrame,
        source_module: SourceModule,
        severity: SeverityLevel,
        asset_id: str,
        summary: str,
        headline: str,
        key_metrics: dict[str, str],
        root_cause_summary: str,
        inspection_checklist: Sequence[str],
        hud_banner: str,
        glass_steps: Sequence[tuple[str, str | None]],
        initial_sync_status: SyncStatus,
    ) -> EcrioAlertEnvelope:
        checklist = [item for item in inspection_checklist if item.strip()]
        if not checklist:
            checklist = ["Review alert and follow standard operating procedure"]
        overlay: list[GlassOverlayStep] = []
        for index, (instruction, warning) in enumerate(glass_steps, start=1):
            overlay.append(
                GlassOverlayStep(
                    step_number=index,
                    short_instruction=_clip(instruction, 80),
                    safety_warning=_clip(warning, 80) if warning is not None else None,
                )
            )
        if not overlay:
            overlay.append(
                GlassOverlayStep(
                    step_number=1,
                    short_instruction="Review alert details on the operator console",
                )
            )
        card = MobileAlertCard(
            headline=headline,
            asset_id=asset_id,
            severity=severity,
            key_metrics={str(key): str(value) for key, value in key_metrics.items()},
            root_cause_summary=root_cause_summary,
            inspection_checklist=checklist,
            requires_acknowledgment=True,
        )
        glass = GlassOverlaySteps(
            asset_id=asset_id,
            hud_banner=_clip(hud_banner, 60),
            steps=overlay,
        )
        return EcrioAlertEnvelope(
            alert_id=deterministic_alert_id(
                frame.feeder_id, source_module, asset_id, frame.sim_step, severity
            ),
            timestamp_utc=frame.timestamp_utc,
            feeder_id=frame.feeder_id,
            source_module=source_module,
            severity=severity,
            asset_id=asset_id,
            summary=summary,
            mobile_card=card,
            glass_steps=glass,
            sync_status=initial_sync_status,
        )

    # --------------------------- module 2 - FLISR --------------------------- #
    def _evaluate_flisr(
        self,
        frame: TelemetryFrame,
        flisr_plan: FlisrPlanEvent,
        *,
        initial_sync_status: SyncStatus,
        violations: list[SafetyViolationRecord],
    ) -> tuple[list[EcrioAlertEnvelope], bool]:
        """Return FLISR candidate alerts and whether EMS must be suspended."""
        safety = self._config.safety
        fault_active = bool(flisr_plan.fault_detected)
        if not fault_active:
            return [], False

        # Defensive access: validated contracts always carry Literal[True], but
        # model_construct / corrupted objects must still be blocked gracefully.
        approval_flag = bool(flisr_plan.model_dump().get("requires_operator_approval", False))
        approval_ok = (not safety.require_flisr_operator_approval) or approval_flag
        radiality_ok = (not safety.require_flisr_radiality_verified) or bool(
            flisr_plan.radiality_verified
        )
        powerflow_ok = (not safety.require_flisr_powerflow_verified) or bool(
            flisr_plan.powerflow_verified
        )
        withheld = False
        if not approval_ok:
            withheld = True
            violations.append(
                SafetyViolationRecord(
                    source_module=SourceModule.FAULT_FLISR,
                    rule_name="flisr_operator_approval_required",
                    detail=(
                        "FLISR plan does not carry requires_operator_approval=True; "
                        "autonomous switching is blocked"
                    ),
                    action_taken="BLOCKED",
                )
            )
        if not (radiality_ok and powerflow_ok):
            withheld = True
            violations.append(
                SafetyViolationRecord(
                    source_module=SourceModule.FAULT_FLISR,
                    rule_name="flisr_physics_verification",
                    detail=(
                        "FLISR plan lacks verified restoration physics: "
                        f"radiality_verified={flisr_plan.radiality_verified}, "
                        f"powerflow_verified={flisr_plan.powerflow_verified}; "
                        "downgraded to manual engineering study"
                    ),
                    action_taken="DOWNGRADED_TO_MANUAL",
                )
            )

        section = flisr_plan.suspected_section or "unknown_section"
        asset_id = flisr_plan.suspected_section or frame.feeder_id
        ordered = sorted(flisr_plan.switching_sequence, key=lambda item: item.order)
        switch_rows: list[tuple[str, str]] = [
            (item.action, _short_switch_name(item.switch_name)) for item in ordered
        ]
        instructions = [f"{action} {name}" for action, name in switch_rows]
        sequence_text = (
            " -> ".join(instructions) if instructions and not withheld else "WITHHELD"
        )
        buses_text = ", ".join(flisr_plan.affected_buses) if flisr_plan.affected_buses else "none"

        if withheld:
            glass_steps: list[tuple[str, str | None]] = [
                ("HOLD — DO NOT EXECUTE SWITCHING", "Unverified FLISR plan"),
                ("Escalate to engineering for manual study", None),
                ("OPERATOR APPROVAL REQUIRED — DO NOT AUTO-EXECUTE", "Manual study only"),
            ]
            checklist = [
                "Do not execute switching actions until engineering verifies the plan",
                "Confirm radiality and OpenDSS power-flow verification badges",
                "OPERATOR APPROVAL REQUIRED — DO NOT AUTO-EXECUTE",
            ]
        else:
            glass_steps = []
            for action, name in switch_rows:
                task = f"{action} {name}"
                warning = (
                    "OPERATOR APPROVAL REQUIRED — DO NOT AUTO-EXECUTE"
                    if action == "CLOSE"
                    else None
                )
                glass_steps.append((task, warning))
            glass_steps.append(
                (
                    "OPERATOR APPROVAL REQUIRED — DO NOT AUTO-EXECUTE",
                    "Human-in-the-loop switching approval",
                )
            )
            glass_steps.append(
                (
                    f"Verify badges: radiality={str(flisr_plan.radiality_verified).upper()}, "
                    f"PF={str(flisr_plan.powerflow_verified).upper()}",
                    None,
                )
            )
            checklist = [
                f"Operator approval required before any switching: {sequence_text}",
                "Confirm radiality_verified and powerflow_verified badges",
                f"Verify unserved {flisr_plan.unserved_kw:.1f} kW / restored "
                f"{flisr_plan.restored_kw:.1f} kW",
                "OPERATOR APPROVAL REQUIRED — DO NOT AUTO-EXECUTE",
            ]

        top_candidate = (
            flisr_plan.candidate_fault_locations[0]
            if flisr_plan.candidate_fault_locations
            else None
        )
        customer = flisr_plan.customer_impact
        protection_safety = flisr_plan.protection_safety
        protection_passed = (
            int(
                sum(
                    (
                        protection_safety.fault_zone_fully_isolated,
                        protection_safety.open_before_close_ordered,
                        protection_safety.radiality_tree_verified,
                        protection_safety.opendss_limits_verified,
                    )
                )
            )
            if protection_safety is not None
            else 0
        )
        key_metrics = {
            "fault_type": flisr_plan.fault_type.value,
            "suspected_section": section,
            "affected_buses": buses_text,
            "unserved_kw": f"{flisr_plan.unserved_kw:.1f}",
            "restored_kw": f"{flisr_plan.restored_kw:.1f}",
            "switching_sequence": sequence_text,
            "switching_step_count": str(len(switch_rows)),
            "requires_operator_approval": str(approval_flag).lower(),
            "radiality_verified": str(flisr_plan.radiality_verified).lower(),
            "powerflow_verified": str(flisr_plan.powerflow_verified).lower(),
            "operator_approval_text": "OPERATOR APPROVAL REQUIRED — DO NOT AUTO-EXECUTE",
            "probable_fault_segment": (
                top_candidate.line_name if top_candidate is not None else "n/a"
            ),
            "probable_segment_confidence": (
                f"{top_candidate.confidence:.2f}"
                if top_candidate is not None
                else "0.00"
            ),
            "top_probable_segments": (
                "; ".join(
                    f"{item.line_name} ({item.confidence:.0%})"
                    for item in flisr_plan.candidate_fault_locations
                )
                if flisr_plan.candidate_fault_locations
                else "n/a"
            ),
            "affected_customers": (
                str(customer.affected_customers) if customer is not None else "0"
            ),
            "restored_customers": (
                str(customer.restored_customers) if customer is not None else "0"
            ),
            "critical_loads_affected": (
                str(customer.critical_loads_affected)
                if customer is not None
                else "0"
            ),
            "critical_loads_restored": (
                str(customer.critical_loads_restored)
                if customer is not None
                else "0"
            ),
            "estimated_saidi_minutes_saved": (
                f"{customer.estimated_saidi_minutes_saved:.2f}"
                if customer is not None
                else "0.00"
            ),
            "fault_zone_fully_isolated": (
                str(protection_safety.fault_zone_fully_isolated).lower()
                if protection_safety is not None
                else "unknown"
            ),
            "open_before_close_ordered": (
                str(protection_safety.open_before_close_ordered).lower()
                if protection_safety is not None
                else "unknown"
            ),
            "protection_radiality_verified": (
                str(protection_safety.radiality_tree_verified).lower()
                if protection_safety is not None
                else "unknown"
            ),
            "opendss_limits_verified": (
                str(protection_safety.opendss_limits_verified).lower()
                if protection_safety is not None
                else "unknown"
            ),
            "protection_checks_passed": f"{protection_passed}/4",
            "protection_all_checks_passed": (
                str(protection_safety.all_checks_passed).lower()
                if protection_safety is not None
                else "unknown"
            ),
            "onnx_fault_confidence": (
                f"{flisr_plan.onnx_fault_confidence:.3f}"
                if flisr_plan.onnx_fault_confidence is not None
                else "n/a"
            ),
        }
        extra_summary: list[str] = []
        if top_candidate is not None:
            checklist.append(
                f"Patrol top probable segment {top_candidate.line_name} "
                f"({top_candidate.from_bus}->{top_candidate.to_bus}, confidence "
                f"{top_candidate.confidence:.0%}): {top_candidate.evidence}"
            )
            glass_steps.append(
                (
                    f"Patrol {top_candidate.line_name}: "
                    f"{top_candidate.from_bus}->{top_candidate.to_bus}",
                    "Hot equipment - use PPE",
                )
            )
            extra_summary.append(
                f"top segment {top_candidate.line_name} "
                f"({top_candidate.confidence:.0%})"
            )
        if customer is not None:
            checklist.append(
                f"Customer impact: {customer.restored_customers}/"
                f"{customer.affected_customers} restored, "
                f"{customer.critical_loads_restored}/"
                f"{customer.critical_loads_affected} critical loads restored; "
                f"modeled SAIDI saved {customer.estimated_saidi_minutes_saved:.2f} min"
            )
            glass_steps.append(
                (
                    f"Restored {customer.restored_customers}/"
                    f"{customer.affected_customers} customers; "
                    f"{customer.critical_loads_restored}/"
                    f"{customer.critical_loads_affected} critical",
                    None,
                )
            )
            extra_summary.append(
                f"{customer.restored_customers}/{customer.affected_customers} "
                f"customers restored"
            )
        if protection_safety is not None:
            checklist.append(
                f"Protection safety pre-check: {protection_passed}/4 PASSED "
                f"(zone isolated={str(protection_safety.fault_zone_fully_isolated).lower()}, "
                f"OPEN-before-CLOSE={str(protection_safety.open_before_close_ordered).lower()}, "
                f"radiality={str(protection_safety.radiality_tree_verified).lower()}, "
                f"OpenDSS limits={str(protection_safety.opendss_limits_verified).lower()})"
            )
            glass_steps.append(
                (
                    f"Protection pre-check {protection_passed}/4 PASSED",
                    "Operator approval still mandatory",
                )
            )
            extra_summary.append(f"protection pre-check {protection_passed}/4 PASSED")

        summary = (
            f"Module 2 FLISR {flisr_plan.fault_type.value} fault on {section}: "
            f"{flisr_plan.unserved_kw:.0f} kW unserved, {flisr_plan.restored_kw:.0f} kW "
            f"restorable; switching: {sequence_text}; "
            "OPERATOR APPROVAL REQUIRED \u2014 DO NOT AUTO-EXECUTE"
        )
        if extra_summary:
            summary += "; " + "; ".join(extra_summary)
        root_cause = (
            f"{flisr_plan.fault_type.value} fault detected in {section} affecting "
            f"buses {buses_text}; unserved {flisr_plan.unserved_kw:.1f} kW, "
            f"restorable {flisr_plan.restored_kw:.1f} kW. Operator approval is "
            "mandatory before executing any switching."
        )
        if top_candidate is not None:
            root_cause += (
                f" Top probable segment {top_candidate.line_name} "
                f"({top_candidate.from_bus}->{top_candidate.to_bus}, confidence "
                f"{top_candidate.confidence:.0%}): {top_candidate.evidence}."
            )
        if customer is not None:
            root_cause += (
                f" Customer impact {customer.restored_customers}/"
                f"{customer.affected_customers} restored, "
                f"{customer.critical_loads_restored}/"
                f"{customer.critical_loads_affected} critical loads restored; "
                f"modeled SAIDI saved {customer.estimated_saidi_minutes_saved:.2f} min."
            )
        if protection_safety is not None:
            root_cause += (
                f" Protection pre-check {protection_passed}/4 passed."
            )
        alert = self._build_alert(
            frame=frame,
            source_module=SourceModule.FAULT_FLISR,
            severity=SeverityLevel.CRITICAL,
            asset_id=asset_id,
            summary=summary,
            headline=f"FLISR {flisr_plan.fault_type.value} fault - {section} - operator approval",
            key_metrics=key_metrics,
            root_cause_summary=root_cause,
            inspection_checklist=checklist,
            hud_banner=f"FLISR {flisr_plan.fault_type.value} {section} - APPROVAL REQUIRED",
            glass_steps=glass_steps,
            initial_sync_status=initial_sync_status,
        )
        return [alert], bool(safety.suspend_ems_on_active_fault)

    # ------------------------ module 1 - transformers ----------------------- #
    def _transformer_alert(
        self,
        frame: TelemetryFrame,
        event: TransformerRiskEvent,
        *,
        initial_sync_status: SyncStatus,
    ) -> EcrioAlertEnvelope:
        effective_risk = _effective_transformer_risk(event)
        severity = _TRANSFORMER_SEVERITY.get(effective_risk, SeverityLevel.WARNING)
        asset = event.asset_id
        mode = event.fault_mode
        countdown = _format_thermal_countdown(event.estimated_minutes_to_120c)
        residual = event.thermal_residual_c
        hot_spot = event.hot_spot_c
        headroom = event.recommended_headroom_kva
        unbalance = event.phase_unbalance_pct

        key_metrics = {
            "risk_level": effective_risk.value,
            "fault_mode": mode.value,
            "health_index": f"{event.health_index:.1f}",
            "health_band": event.health_band,
            "load_factor_k": f"{event.load_factor_k:.3f}",
            "top_oil_c": f"{event.top_oil_c:.2f}",
            "hot_spot_c": f"{hot_spot:.2f}",
            "thermal_residual_c": f"{residual:.2f}",
            "aging_factor_faa": f"{event.aging_factor_faa:.4f}",
            "equivalent_aging_feqa": f"{event.equivalent_aging_feqa:.4f}",
            "cumulative_lol_pct": f"{event.cumulative_lol_pct:.5f}",
            "phase_unbalance_pct": f"{unbalance:.2f}",
            "estimated_minutes_to_120c": countdown,
            "predicted_hotspot_60m_c": (
                f"{event.predicted_hotspot_60m_c:.2f}"
                if event.predicted_hotspot_60m_c is not None
                else "n/a"
            ),
            "predicted_hotspot_120m_c": (
                f"{event.predicted_hotspot_120m_c:.2f}"
                if event.predicted_hotspot_120m_c is not None
                else "n/a"
            ),
            "anomaly_score": f"{event.anomaly_score:.4f}",
            "recommended_headroom_kva": f"{headroom:.1f}",
            "inspection_action": event.inspection_action,
        }

        if mode is TransformerFaultMode.COOLING_DEGRADATION:
            checklist = [
                f"Verify ONAF cooling fan breakers and relays on {asset}",
                f"Inspect radiator fins for fouling or blockage on {asset}",
                f"Check conservator oil-level sight glass on {asset}",
                (
                    f"Perform IR thermography: measured {hot_spot:.1f} C vs C57.91 "
                    f"expected {hot_spot - residual:.1f} C (residual = {residual:+.1f} C)"
                ),
                f"Note estimated time to 120 C countdown: {countdown}",
            ]
            glass_steps: list[tuple[str, str | None]] = [
                (
                    f"Check {asset} ONAF cooling fan breakers & relays",
                    "Lock out before fan inspection",
                ),
                (
                    f"Inspect {asset} radiator fins for fouling or blockage",
                    "Hot surfaces - use PPE",
                ),
                (
                    f"Compare {asset} hot spot {hot_spot:.1f} C vs C57.91 "
                    f"({residual:+.1f} C residual)",
                    None,
                ),
                (
                    f"Time to 120 C: {countdown} - monitor {asset} cooling bank",
                    None,
                ),
            ]
            headline = f"Transformer {asset} {mode.value} ({effective_risk.value})"
            root_cause = (
                f"{asset} cooling degradation diagnosed from positive C57.91 thermal "
                f"residual {residual:+.1f} C (hot spot {hot_spot:.1f} C, load factor "
                f"{event.load_factor_k:.2f}); health index {event.health_index:.1f} "
                f"({event.health_band}). {event.inspection_action}"
            )
        elif mode is TransformerFaultMode.PHASE_UNBALANCE_STRESS:
            checklist = [
                (
                    f"Measure A/B/C and neutral currents at {asset} with clamp meter "
                    f"(unbalance = {unbalance:.1f}%)"
                ),
                f"Inspect downstream single-phase lateral taps and open-phase fuses on {asset}",
                f"Verify neutral bushing temperature on {asset}",
                "Log phase currents and rebalance single-phase load across phases",
            ]
            glass_steps = [
                (
                    f"Measure {asset} A/B/C and neutral phase currents",
                    "Use CAT III clamp meter & PPE",
                ),
                (
                    f"Record unbalance = {unbalance:.1f}% on {asset} phase terminals",
                    None,
                ),
                (
                    f"Inspect {asset} single-phase lateral taps & open-phase fuses",
                    None,
                ),
                (
                    f"Verify {asset} neutral bushing temperature",
                    "Hot neutral - use IR scanner",
                ),
            ]
            headline = f"Transformer {asset} {mode.value} ({effective_risk.value})"
            root_cause = (
                f"{asset} phase-unbalance stress: NEMA current unbalance {unbalance:.1f}% "
                f"at load factor {event.load_factor_k:.2f} causing localized winding / "
                f"neutral heating; health index {event.health_index:.1f} "
                f"({event.health_band}). {event.inspection_action}"
            )
        elif mode is TransformerFaultMode.OVERLOAD_RAMP:
            checklist = [
                (
                    f"Verify Module 3 EMS load-relief dispatch on {asset} "
                    f"(headroom = {headroom:.1f} kVA)"
                ),
                f"Confirm tap-changer position and bus voltage on {asset}",
                f"Monitor estimated time to 120 C countdown: {countdown}",
                (
                    f"Prepare feeder load transfer if hot spot exceeds 130 C "
                    f"(current {hot_spot:.1f} C)"
                ),
            ]
            glass_steps = [
                (
                    f"Verify EMS load relief on {asset} ({headroom:.1f} kVA headroom)",
                    "Do not exceed thermal limit",
                ),
                (
                    f"Check {asset} tap-changer position & bus voltage",
                    "Verify regulator tap and voltage",
                ),
                (
                    f"Monitor {asset} time to 120 C: {countdown}",
                    None,
                ),
                (
                    f"Prepare load transfer if {asset} > 130 C",
                    f"Hot spot {hot_spot:.0f} C - monitor",
                ),
            ]
            headline = f"Transformer {asset} {mode.value} ({effective_risk.value})"
            root_cause = (
                f"{asset} overload ramp diagnosed at load factor {event.load_factor_k:.2f} "
                f"with hot spot {hot_spot:.1f} C and headroom {headroom:.1f} kVA; "
                f"health index {event.health_index:.1f} ({event.health_band}). "
                f"{event.inspection_action}"
            )
        elif mode is TransformerFaultMode.SENSOR_FAULT_OR_DRIFT:
            checklist = [
                f"DO NOT shed load based on unverified temperature reading on {asset}",
                f"Inspect top-oil RTD/PT100 wiring and terminal block on {asset}",
                f"Verify gateway ADC channel and sensor calibration for {asset}",
                f"Cross-check top-oil temperature on {asset} with handheld IR thermometer",
            ]
            glass_steps = [
                (
                    f"Verify {asset} RTD/PT100 wiring & terminal block",
                    "Do not shed load on bad reading",
                ),
                (
                    f"Check {asset} gateway ADC channel & calibration",
                    None,
                ),
                (
                    f"Cross-check {asset} oil temp with handheld IR thermometer",
                    "Confirm reading before dispatch",
                ),
            ]
            headline = f"Transformer {asset} {mode.value} ({effective_risk.value})"
            root_cause = (
                f"{asset} temperature sensor fault/drift suspected (thermal residual "
                f"{residual:+.1f} C); DO NOT execute load shedding on unverified "
                f"temperature. Verify RTD/PT100 wiring and cross-check with handheld IR "
                f"thermometer. {event.inspection_action}"
            )
        else:
            checklist = [
                event.inspection_action,
                f"Verify cooling fans and radiators on {asset}",
                f"Check oil gauge and IR thermography against {hot_spot:.1f} C hot spot",
            ]
            if headroom <= 0.0:
                checklist.append(f"Confirm EMS load relief active on {asset} (zero headroom)")
            glass_steps = [
                (
                    f"Verify cooling fans/radiators on {asset}",
                    "Hot equipment - use PPE",
                ),
                (
                    f"Check oil gauge & IR at {hot_spot:.1f} C",
                    "High surface temperature",
                ),
            ]
            if headroom <= 0.0:
                glass_steps.append(
                    (f"Confirm EMS load relief active on {asset}", "Zero thermal headroom")
                )
            else:
                glass_steps.append(
                    (
                        f"Respect headroom limit {headroom:.0f} kVA",
                        None,
                    )
                )
            headline = f"Transformer {asset} thermal {effective_risk.value}"
            root_cause = (
                f"{asset} shows {effective_risk.value} thermal stress at load factor "
                f"{event.load_factor_k:.2f} (hot spot {hot_spot:.1f} C, top oil "
                f"{event.top_oil_c:.1f} C, residual {residual:.1f} C). "
                f"{event.inspection_action}"
            )

        summary = (
            f"Transformer {asset} {mode.value} {effective_risk.value}: hot spot "
            f"{hot_spot:.1f} C, top oil {event.top_oil_c:.1f} C, load factor "
            f"{event.load_factor_k:.2f}, health {event.health_index:.1f}/100, "
            f"headroom {headroom:.1f} kVA, unbalance {unbalance:.1f}%"
        )
        return self._build_alert(
            frame=frame,
            source_module=SourceModule.TRANSFORMER_INTEL,
            severity=severity,
            asset_id=asset,
            summary=summary,
            headline=headline,
            key_metrics=key_metrics,
            root_cause_summary=root_cause,
            inspection_checklist=checklist,
            hud_banner=f"{effective_risk.value} {asset} hot spot {hot_spot:.0f} C",
            glass_steps=glass_steps,
            initial_sync_status=initial_sync_status,
        )

    # ---------------------- module 4 - state estimation --------------------- #
    def _state_estimation_alert(
        self,
        frame: TelemetryFrame,
        state_estimate: StateEstimateResult,
        *,
        initial_sync_status: SyncStatus,
    ) -> EcrioAlertEnvelope | None:
        if len(state_estimate.bad_data_flags) < self._config.thresholds.se_bad_data_alert_count:
            return None
        flagged = list(state_estimate.bad_data_flags)
        flagged_text = ", ".join(flagged) if flagged else "none"
        rmse = (
            f"{state_estimate.voltage_rmse_pu:.5f}"
            if state_estimate.voltage_rmse_pu is not None
            else "n/a"
        )
        key_metrics = {
            "bad_data_flag_count": str(len(flagged)),
            "flagged_bus_ids": flagged_text,
            "voltage_rmse_pu": rmse,
            "observability_pct": f"{state_estimate.observability_pct:.1f}",
            "max_normalized_residual": f"{state_estimate.max_normalized_residual:.2f}",
            "converged": str(state_estimate.converged).lower(),
        }
        return self._build_alert(
            frame=frame,
            source_module=SourceModule.STATE_ESTIMATION,
            severity=SeverityLevel.WARNING,
            asset_id="state_estimator",
            summary=(
                f"Module 4 state estimation flagged {len(flagged)} bad-data sensor(s): "
                f"{flagged_text}; voltage RMSE {rmse} p.u., observability "
                f"{state_estimate.observability_pct:.1f}%"
            ),
            headline="State estimation bad-data warning",
            key_metrics=key_metrics,
            root_cause_summary=(
                f"State estimator detected {len(flagged)} flagged measurement(s) at "
                f"{flagged_text}; voltage_rmse_pu={rmse}, observability_pct="
                f"{state_estimate.observability_pct:.1f}, max normalized residual "
                f"{state_estimate.max_normalized_residual:.2f}."
            ),
            inspection_checklist=[
                f"Inspect flagged measurement channels: {flagged_text}",
                "Verify sensor calibration against the substation SCADA reference",
                "Review bad-data flags and observability before acting on downstream decisions",
            ],
            hud_banner="State estimation bad-data warning",
            glass_steps=[
                (f"Inspect sensors: {flagged_text}", "Check sensor calibration"),
                ("Compare against SCADA reference", None),
                ("Review bad-data flags before dispatch", None),
            ],
            initial_sync_status=initial_sync_status,
        )

    # -------------------------- module 3 - EMS ------------------------------ #
    def _ems_alert(
        self,
        frame: TelemetryFrame,
        dispatch_plan: DispatchPlanEvent,
        *,
        initial_sync_status: SyncStatus,
    ) -> tuple[EcrioAlertEnvelope | None, bool]:
        thresholds = self._config.thresholds
        shed_values = [
            float(value)
            for schedule in dispatch_plan.flexible_load_shed_kw.values()
            for value in schedule
        ]
        max_shed = max(shed_values, default=0.0)
        step0_shed = max(
            (
                float(schedule[0])
                for schedule in dispatch_plan.flexible_load_shed_kw.values()
                if schedule
            ),
            default=0.0,
        )
        curtail = float(dispatch_plan.expected_curtailment_kwh)
        heavy_shed = max_shed > thresholds.ems_alert_shed_kw
        heavy_curtail = curtail >= thresholds.ems_alert_curtailment_kwh
        if not (heavy_shed or heavy_curtail):
            return None, False
        severity = SeverityLevel.WARNING if heavy_shed else SeverityLevel.INFO
        bess_step0 = {
            name: float(values[0]) for name, values in dispatch_plan.bess_setpoints_kw.items()
            if values
        }
        bess_text = (
            ", ".join(f"{name}={value:.1f} kW" for name, value in sorted(bess_step0.items()))
            if bess_step0
            else "none"
        )
        key_metrics = {
            "max_flexible_load_shed_kw": f"{max_shed:.1f}",
            "step0_flexible_load_shed_kw": f"{step0_shed:.1f}",
            "expected_curtailment_kwh": f"{curtail:.2f}",
            "expected_peak_reduction_pct": f"{dispatch_plan.expected_peak_reduction_pct:.2f}",
            "bess_setpoints_step0_kw": bess_text,
            "horizon_steps": str(dispatch_plan.horizon_steps),
            "transformer_headroom_respected": str(
                dispatch_plan.transformer_headroom_respected
            ).lower(),
        }
        reason = (
            f"flexible load shed up to {max_shed:.1f} kW exceeds "
            f"{thresholds.ems_alert_shed_kw:.1f} kW threshold"
            if heavy_shed
            else f"expected PV curtailment {curtail:.1f} kWh reaches "
            f"{thresholds.ems_alert_curtailment_kwh:.1f} kWh threshold"
        )
        return (
            self._build_alert(
                frame=frame,
                source_module=SourceModule.RENEWABLE_EMS,
                severity=severity,
                asset_id="renewable_ems",
                summary=(
                    f"Module 3 EMS operational advisory: {reason}; peak reduction "
                    f"{dispatch_plan.expected_peak_reduction_pct:.1f}%, BESS step-0 "
                    f"setpoints: {bess_text}"
                ),
                headline=f"EMS advisory - {max_shed:.0f} kW shed, peak -"
                f"{dispatch_plan.expected_peak_reduction_pct:.0f}%",
                key_metrics=key_metrics,
                root_cause_summary=(
                    f"Renewable EMS plan for step {frame.sim_step}: {reason}; flexible "
                    f"shed step0 {step0_shed:.1f} kW, expected curtailment {curtail:.1f} kWh, "
                    f"expected peak reduction {dispatch_plan.expected_peak_reduction_pct:.1f}%."
                ),
                inspection_checklist=[
                    "Confirm flexible load shed is bounded and within operator limits",
                    f"Verify BESS step-0 setpoints: {bess_text}",
                    "Monitor feeder transformer loading until the event clears",
                ],
                hud_banner="EMS load relief advisory",
                glass_steps=[
                    (f"EMS shed {max_shed:.0f} kW - verify load relief", "Bounded shed active"),
                    (f"BESS step-0: {bess_text}", None),
                    (
                        f"Peak reduction {dispatch_plan.expected_peak_reduction_pct:.1f}%",
                        None,
                    ),
                ],
                initial_sync_status=initial_sync_status,
            ),
            True,
        )

    # --------------------------- module 5 - NTL ----------------------------- #
    def _ntl_alert(
        self,
        frame: TelemetryFrame,
        ntl_audit: NtlAuditEvent,
        *,
        initial_sync_status: SyncStatus,
        violations: list[SafetyViolationRecord],
    ) -> tuple[EcrioAlertEnvelope | None, bool]:
        safety = self._config.safety
        blocked = False
        if safety.forbid_ntl_auto_disconnect:
            if getattr(ntl_audit, "auto_disconnect", None) is not False:
                violations.append(
                    SafetyViolationRecord(
                        source_module=SourceModule.ENERGY_LOSS,
                        rule_name="ntl_auto_disconnect_forbidden",
                        detail=(
                            "NtlAuditEvent had auto_disconnect other than False; "
                            "alert emission blocked"
                        ),
                        action_taken="BLOCKED",
                    )
                )
                blocked = True
            for account in ntl_audit.suspicious_accounts:
                if getattr(account, "auto_disconnect", False) is True:
                    violations.append(
                        SafetyViolationRecord(
                            source_module=SourceModule.ENERGY_LOSS,
                            rule_name="ntl_account_auto_disconnect_forbidden",
                            detail=(
                                f"Suspicious account {account.meter_id} carried "
                                "auto_disconnect=True; alert emission blocked"
                            ),
                            action_taken="BLOCKED",
                        )
                    )
                    blocked = True
        if blocked:
            return None, False

        suspected = [
            account
            for account in ntl_audit.suspicious_accounts
            if account.classification is LossClassification.SUSPECTED_NTL
        ]
        if not suspected or len(suspected) < self._config.thresholds.ntl_min_suspicious_accounts:
            return None, False
        suspected_ids = [account.meter_id for account in suspected]
        ids_text = ", ".join(suspected_ids)
        audit_actions = "; ".join(
            f"{account.meter_id}: {account.recommended_audit_action}"
            for account in suspected
        )
        key_metrics = {
            "energy_supplied_kwh": f"{ntl_audit.energy_supplied_kwh:.2f}",
            "energy_metered_kwh": f"{ntl_audit.energy_metered_kwh:.2f}",
            "technical_loss_kwh": f"{ntl_audit.technical_loss_kwh:.2f}",
            "unexplained_residual_kwh": f"{ntl_audit.unexplained_residual_kwh:.2f}",
            "unexplained_loss_pct": f"{ntl_audit.unexplained_loss_pct:.3f}",
            "suspected_ntl_accounts": ids_text,
            "suspected_ntl_count": str(len(suspected)),
            "auto_disconnect": "false",
            "field_verification_audit_only": "true",
        }
        return (
            self._build_alert(
                frame=frame,
                source_module=SourceModule.ENERGY_LOSS,
                severity=SeverityLevel.HIGH,
                asset_id="feeder_meters",
                summary=(
                    f"Module 5 NTL audit: E_sup {ntl_audit.energy_supplied_kwh:.1f} kWh, "
                    f"E_metered {ntl_audit.energy_metered_kwh:.1f} kWh, E_tech "
                    f"{ntl_audit.technical_loss_kwh:.1f} kWh, residual "
                    f"{ntl_audit.unexplained_residual_kwh:.1f} kWh "
                    f"({ntl_audit.unexplained_loss_pct:.2f}%); suspected NTL accounts: "
                    f"{ids_text}; auto_disconnect=False — field verification audit only"
                ),
                headline=f"NTL field audit - {len(suspected)} suspected account(s)",
                key_metrics=key_metrics,
                root_cause_summary=(
                    f"Feeder energy balance shows {ntl_audit.unexplained_residual_kwh:.1f} kWh "
                    f"unexplained ({ntl_audit.unexplained_loss_pct:.2f}% of supplied "
                    f"{ntl_audit.energy_supplied_kwh:.1f} kWh). Suspected NTL accounts: "
                    f"{ids_text}. auto_disconnect=False — dispatch field verification audit."
                ),
                inspection_checklist=[
                    f"Field audit suspected meters: {audit_actions}",
                    "Inspect meter seals, CT/VT wiring and bypass path at each account",
                    "Keep auto_disconnect=False — no remote consumer disconnection",
                ],
                hud_banner="NTL field verification audit",
                glass_steps=[
                    (f"Field audit meters: {ids_text}", "Do not disconnect remotely"),
                    ("Check meter seals, CT/VT wiring, bypass path", None),
                    ("auto_disconnect=False — field audit only", None),
                ],
                initial_sync_status=initial_sync_status,
            ),
            True,
        )

    # ------------------------------ dedup gate ------------------------------ #
    def _should_emit(
        self,
        feeder_id: str,
        source_module: SourceModule,
        asset_id: str,
        sim_step: int,
        severity: SeverityLevel,
    ) -> bool:
        key = (feeder_id, source_module, asset_id)
        previous = self._dedup.get(key)
        dedup = self._config.deduplication
        if previous is None:
            self._dedup[key] = (sim_step, severity)
            return True
        last_step, last_severity = previous
        escalated = SEVERITY_RANK[severity] > SEVERITY_RANK[last_severity]
        within_cooldown = 0 <= sim_step - last_step <= dedup.cooldown_steps
        if within_cooldown and not (escalated and dedup.escalate_immediately):
            return False
        self._dedup[key] = (sim_step, severity)
        return True

    # ------------------------- cross-module feedback ------------------------ #
    def analyze_m4_feedback(
        self,
        frame: TelemetryFrame,
        *,
        state_estimate: StateEstimateResult | None,
        grid_audit: GridConstraintAudit | None,
        grid_anomaly: GridAnomalyClassification | None,
        transformer_bus_map: Mapping[str, Sequence[str]] | None = None,
    ) -> CrossModuleContext:
        """Build initial cross-module context from Module 4 bad-data evidence."""
        bus_tokens: set[str] = set()
        max_lnr = 0.0
        anomaly_mode = "NORMAL_STATE"
        if state_estimate is not None:
            max_lnr = max(max_lnr, float(state_estimate.max_normalized_residual))
            for token in state_estimate.bad_data_flags:
                cleaned = str(token).strip().lower()
                if cleaned:
                    bus_tokens.add(cleaned)
            for candidate in state_estimate.bad_data_candidates:
                if candidate.is_bad_data or candidate.normalized_residual > 3.0:
                    cleaned = candidate.bus_id.strip().lower()
                    if cleaned:
                        bus_tokens.add(cleaned)
        if grid_audit is not None:
            max_lnr = max(max_lnr, float(grid_audit.max_lnr))
            for candidate in grid_audit.bad_data_candidates:
                if candidate.is_bad_data or candidate.normalized_residual > 3.0:
                    cleaned = candidate.bus_id.strip().lower()
                    if cleaned:
                        bus_tokens.add(cleaned)
        if grid_anomaly is not None:
            anomaly_mode = grid_anomaly.mode
        bad_data_detected = (
            bool(bus_tokens)
            or max_lnr > 3.0
            or anomaly_mode == "SENSOR_BAD_DATA_OR_BIAS"
        )
        untrusted_assets: list[str] = []
        if transformer_bus_map and bus_tokens:
            for asset_id, buses in transformer_bus_map.items():
                normalized_buses = {str(bus).strip().lower() for bus in buses}
                if normalized_buses & bus_tokens:
                    untrusted_assets.append(asset_id)
        return CrossModuleContext(
            feeder_id=frame.feeder_id,
            step=frame.sim_step,
            timestamp_utc=frame.timestamp_utc,
            bad_data_detected=bad_data_detected,
            bad_data_buses=tuple(sorted(bus_tokens)),
            bad_data_max_lnr=float(max_lnr),
            bad_data_anomaly_mode=anomaly_mode,
            m1_sensor_trust_assets=tuple(sorted(untrusted_assets)),
        )

    def plan_cross_module_steering(
        self,
        context: CrossModuleContext,
        *,
        frame: TelemetryFrame,
        state_estimate: StateEstimateResult | None,
        transformer_risks: Sequence[TransformerRiskEvent],
        flisr_plan: FlisrPlanEvent | None,
        grid_audit: GridConstraintAudit | None,
        grid_anomaly: GridAnomalyClassification | None,
        meter_bus_by_id: Mapping[str, str] | None = None,
    ) -> CrossModuleContext:
        """Derive M1/M2/M4 steering directives for the downstream modules."""
        risk_rank = {"NORMAL": 0, "ELEVATED": 1, "HIGH": 2, "CRITICAL": 3}
        relief_candidates = [
            event
            for event in transformer_risks
            if event.fault_mode is not TransformerFaultMode.SENSOR_FAULT_OR_DRIFT
            and (
                event.risk_level in (RiskLevel.ELEVATED, RiskLevel.HIGH, RiskLevel.CRITICAL)
                or event.health_index < 65.0
                or (
                    event.estimated_minutes_to_120c is not None
                    and event.estimated_minutes_to_120c <= 120.0
                )
            )
        ]
        thermal_relief: ThermalReliefDirective | None = None
        if relief_candidates:
            worst = max(
                relief_candidates,
                key=lambda item: (
                    risk_rank.get(item.risk_level.value, 0),
                    -item.health_index,
                    item.hot_spot_c,
                    item.asset_id,
                ),
            )
            minutes = worst.estimated_minutes_to_120c
            if (
                worst.risk_level is RiskLevel.CRITICAL
                or worst.health_index < 50.0
                or (minutes is not None and minutes <= 30.0)
            ):
                urgency: Any = "CRITICAL"
            elif (
                worst.risk_level is RiskLevel.HIGH
                or worst.health_index < 65.0
                or (minutes is not None and minutes <= 90.0)
            ):
                urgency = "HIGH"
            else:
                urgency = "ADVISORY"
            reading = frame.transformers.get(worst.asset_id)
            target_peak_reduction_kw = 0.0
            if reading is not None:
                gamma = {
                    "ELEVATED": 0.90,
                    "HIGH": 0.80,
                    "CRITICAL": 0.70,
                }.get(worst.risk_level.value, 1.0)
                target_peak_reduction_kw = max(
                    0.0, float(reading.load_kva) - float(reading.rated_kva) * gamma
                ) * 0.95
            minutes_text = (
                f"{minutes:.1f}m" if minutes is not None else "not_projected_within_120m"
            )
            thermal_relief = ThermalReliefDirective(
                step=frame.sim_step,
                timestamp_utc=frame.timestamp_utc,
                asset_id=worst.asset_id,
                target_peak_reduction_kw=float(target_peak_reduction_kw),
                urgency=urgency,
                trigger_reason=(
                    f"hotspot={worst.hot_spot_c:.1f}C, "
                    f"health_index={worst.health_index:.1f}, "
                    f"min_to_120c={minutes_text}, risk={worst.risk_level.value}, "
                    f"asset={worst.asset_id}, "
                    f"target_peak_reduction_kw={target_peak_reduction_kw:.1f}"
                ),
            )

        voltage_guard: VoltageGuardDirective | None = None
        if state_estimate is not None:
            magnitudes = [
                float(value)
                for phases in state_estimate.estimated_voltages_pu.values()
                for value in phases.values()
            ]
            if magnitudes:
                v_max = max(magnitudes)
                v_min = min(magnitudes)
                reverse_flow_kw = (
                    float(grid_audit.max_reverse_flow_kw) if grid_audit is not None else 0.0
                )
                anomaly_mode = (
                    grid_anomaly.mode if grid_anomaly is not None else "NORMAL_STATE"
                )
                guard_active = (
                    anomaly_mode == "VOLTAGE_OR_REVERSE_FLOW_STRESS"
                    or v_max > 1.045
                    or v_min < 0.955
                    or reverse_flow_kw > 5.0
                )
                if guard_active:
                    voltage_guard = VoltageGuardDirective(
                        step=frame.sim_step,
                        timestamp_utc=frame.timestamp_utc,
                        v_max_pu=max(1e-3, float(v_max)),
                        v_min_pu=max(1e-3, float(v_min)),
                        reverse_flow_kw=float(reverse_flow_kw),
                        guard_active=True,
                        trigger_reason=(
                            f"wls_vmax={v_max:.4f}pu, wls_vmin={v_min:.4f}pu, "
                            f"reverse_flow={reverse_flow_kw:.2f}kW, "
                            f"anomaly_mode={anomaly_mode}"
                        ),
                    )

        fault_hold: FaultHoldDirective | None = None
        backup_check: BackupHeadroomCheck | None = None
        if flisr_plan is not None and flisr_plan.fault_detected:
            fault_hold = FaultHoldDirective(
                step=frame.sim_step,
                timestamp_utc=frame.timestamp_utc,
                fault_type=flisr_plan.fault_type.value,
                suspected_section=flisr_plan.suspected_section or "unknown_section",
                active=True,
                reason=(
                    "M2 active fault detected: EMS enters FAULT_HOLD to suppress "
                    "non-essential BESS charging and flexible-load ramp-up"
                ),
            )
            head_asset = ""
            current_load_kva = 0.0
            rated_kva = 0.0
            if frame.transformers:
                head_asset = max(
                    sorted(frame.transformers),
                    key=lambda name: frame.transformers[name].load_kva,
                )
                reading = frame.transformers[head_asset]
                current_load_kva = float(reading.load_kva)
                rated_kva = float(reading.rated_kva)
            risk = next(
                (item for item in transformer_risks if item.asset_id == head_asset),
                None,
            )
            headroom_kva = (
                float(risk.recommended_headroom_kva)
                if risk is not None
                else max(0.0, rated_kva - current_load_kva)
            )
            restored_kw = float(flisr_plan.restored_kw)
            projected_kva = current_load_kva + restored_kw / 0.95
            thermal_violation_risk = bool(
                headroom_kva <= 0.0
                or (rated_kva > 0.0 and projected_kva > rated_kva)
                or (risk is not None and risk.risk_level is RiskLevel.CRITICAL)
            )
            backup_check = BackupHeadroomCheck(
                step=frame.sim_step,
                timestamp_utc=frame.timestamp_utc,
                fault_type=flisr_plan.fault_type.value,
                suspected_section=flisr_plan.suspected_section or "unknown_section",
                restored_kw=restored_kw,
                transformer_asset_id=head_asset,
                transformer_headroom_kva=headroom_kva,
                rated_kva=rated_kva,
                current_load_kva=current_load_kva,
                projected_loading_kva=float(projected_kva),
                thermal_violation_risk=thermal_violation_risk,
                requires_operator_approval=True,
            )

        guarded_meters: list[str] = []
        if context.bad_data_detected and meter_bus_by_id and context.bad_data_buses:
            bus_set = set(context.bad_data_buses)
            guarded_meters = sorted(
                meter_id
                for meter_id, bus_id in meter_bus_by_id.items()
                if str(bus_id).strip().lower() in bus_set
            )
        return context.model_copy(
            update={
                "m5_bad_data_guarded_meters": tuple(guarded_meters),
                "thermal_relief": thermal_relief,
                "voltage_guard": voltage_guard,
                "fault_hold": fault_hold,
                "backup_headroom_check": backup_check,
            }
        )

    @staticmethod
    def build_der_accounting_sync(
        frame: TelemetryFrame,
        dispatch_plan: DispatchPlanEvent,
        diagnostics: "EmsStepDiagnostics | None",
    ) -> DerAccountingSync:
        """Build the step-level M3 -> M5 DER accounting sync record."""
        dt_h = frame.dt_seconds / 3600.0
        pv_kw = float(sum(frame.pv_outputs_kw.values()))
        wind_kw = float(sum(frame.wind_outputs_kw.values()))
        bess_net_kw = float(sum(frame.bess_power_kw.values()))
        planned_bess_net_kw = float(
            sum(float(values[0]) for values in dispatch_plan.bess_setpoints_kw.values() if values)
        )
        flex_shifted_kwh = (
            abs(float(diagnostics.flexible_load_shifted_kw)) * dt_h
            if diagnostics is not None
            else 0.0
        )
        return DerAccountingSync(
            step=frame.sim_step,
            timestamp_utc=frame.timestamp_utc,
            pv_generation_kwh=pv_kw * dt_h,
            wind_generation_kwh=wind_kw * dt_h,
            bess_charge_kwh=max(0.0, -bess_net_kw) * dt_h,
            bess_discharge_kwh=max(0.0, bess_net_kw) * dt_h,
            planned_bess_net_kw=planned_bess_net_kw,
            flexible_load_shifted_kwh=flex_shifted_kwh,
            grid_import_kwh=(
                max(0.0, float(diagnostics.grid_import_kw)) * dt_h
                if diagnostics is not None
                else 0.0
            ),
            grid_export_kwh=(
                max(0.0, float(diagnostics.grid_export_kw)) * dt_h
                if diagnostics is not None
                else 0.0
            ),
            operating_condition=(
                diagnostics.operating_condition
                if diagnostics is not None
                else dispatch_plan.operating_condition
            ),
        )

    def build_cross_module_directives(
        self,
        context: CrossModuleContext,
        *,
        frame: TelemetryFrame,
        transformer_risks: Sequence[TransformerRiskEvent],
        flisr_plan: FlisrPlanEvent | None,
        dispatch_plan: DispatchPlanEvent | None,
        ems_diagnostics: "EmsStepDiagnostics | None",
        ntl_audit: NtlAuditEvent | None,
        state_estimate: StateEstimateResult | None,
        grid_audit: GridConstraintAudit | None,
        grid_anomaly: GridAnomalyClassification | None,
    ) -> tuple[CrossModuleDirective, ...]:
        """Build typed, deterministic per-step cross-module decision traces."""
        del state_estimate, grid_audit, grid_anomaly, transformer_risks
        directives: list[CrossModuleDirective] = []

        def make(
            loop_code: str,
            source_module: str,
            target_module: str,
            ecrio_channel: str,
            requires_human_approval: bool,
            trigger_signal: str,
            action_taken: str,
            quantified_impact: str,
        ) -> CrossModuleDirective:
            loop_literal: Any = loop_code
            source_literal: Any = source_module
            target_literal: Any = target_module
            channel_literal: Any = ecrio_channel
            return CrossModuleDirective(
                directive_id=deterministic_cross_module_directive_id(
                    frame.feeder_id, frame.sim_step, loop_code
                ),
                feeder_id=frame.feeder_id,
                step=frame.sim_step,
                timestamp=frame.timestamp_utc,
                loop_code=loop_literal,
                source_module=source_literal,
                target_module=target_literal,
                trigger_signal=trigger_signal,
                action_taken=action_taken,
                quantified_impact=quantified_impact,
                requires_human_approval=requires_human_approval,
                auto_disconnect=False,
                ecrio_channel=channel_literal,
            )

        plan = dispatch_plan
        diag = ems_diagnostics
        bess_net_kw = (
            float(sum(values[0] for values in plan.bess_setpoints_kw.values() if values))
            if plan is not None
            else 0.0
        )
        bess_discharge_kw = (
            float(
                sum(
                    max(0.0, values[0])
                    for values in plan.bess_setpoints_kw.values()
                    if values
                )
            )
            if plan is not None
            else 0.0
        )
        bess_charge_kw = (
            float(
                sum(
                    max(0.0, -values[0])
                    for values in plan.bess_setpoints_kw.values()
                    if values
                )
            )
            if plan is not None
            else 0.0
        )
        flex_shed_kw = (
            float(
                sum(
                    max(0.0, values[0])
                    for values in plan.flexible_load_shed_kw.values()
                    if values
                )
            )
            if plan is not None
            else 0.0
        )
        flex_shift_kw = (
            float(diag.flexible_load_shifted_kw) if diag is not None else 0.0
        )
        peak_reduction_pct = (
            float(plan.expected_peak_reduction_pct) if plan is not None else 0.0
        )
        curtailment_kwh = (
            float(plan.expected_curtailment_kwh) if plan is not None else 0.0
        )
        thermal_suppressed_charge_kw = (
            float(diag.thermal_relief_suppressed_charge_kw)
            if diag is not None
            else 0.0
        )

        if context.thermal_relief is not None:
            tr = context.thermal_relief
            directives.append(
                make(
                    "M1_TO_M3_THERMAL_RELIEF",
                    "M1",
                    "M3",
                    "iota-e",
                    False,
                    tr.trigger_reason,
                    (
                        f"Passed ThermalReliefDirective (urgency={tr.urgency}, "
                        f"target_peak_reduction_kw={tr.target_peak_reduction_kw:.1f}) "
                        f"to M3; thermal_relief_active="
                        f"{diag.thermal_relief_active if diag is not None else False}, "
                        "suppressed_step0_charge="
                        f"{thermal_suppressed_charge_kw:.1f} kW; thermal_import_limit="
                        f"{diag.thermal_limit_kw if diag is not None else 0.0:.1f} kW"
                    ),
                    (
                        f"BESS step-0 discharge {bess_discharge_kw:.1f} kW "
                        f"(net {bess_net_kw:+.1f} kW); flexible-load shed "
                        f"{flex_shed_kw:.1f} kW; flexible shift {flex_shift_kw:+.1f} kW; "
                        f"forecast peak reduction {peak_reduction_pct:.2f}%"
                    ),
                )
            )

        if context.voltage_guard is not None:
            vg = context.voltage_guard
            directives.append(
                make(
                    "M4_TO_M3_VOLTAGE_GUARD",
                    "M4",
                    "M3",
                    "iota-e",
                    False,
                    vg.trigger_reason,
                    (
                        f"Passed VoltageGuardDirective (v_max={vg.v_max_pu:.4f} pu, "
                        f"v_min={vg.v_min_pu:.4f} pu, reverse_flow="
                        f"{vg.reverse_flow_kw:.2f} kW) to M3; voltage_guard_active="
                        f"{diag.voltage_guard_active if diag is not None else False}, "
                        f"voltage_regime="
                        f"{diag.voltage_regime if diag is not None else 'NORMAL'}, "
                        "high-voltage export cap and max-absorb steering enforced"
                    ),
                    (
                        f"BESS step-0 charge {bess_charge_kw:.1f} kW "
                        f"(net {bess_net_kw:+.1f} kW), discharge "
                        f"{bess_discharge_kw:.1f} kW; flexible-load shift "
                        f"{flex_shift_kw:+.1f} kW; forecast curtailment "
                        f"{curtailment_kwh:.2f} kWh"
                    ),
                )
            )

        if context.bad_data_detected:
            assets = context.m1_sensor_trust_assets
            bad_bus_text = ",".join(context.bad_data_buses) or "none"
            trigger = (
                f"max_lnr={context.bad_data_max_lnr:.2f}, "
                f"anomaly_mode={context.bad_data_anomaly_mode}, "
                f"bad_data_buses={bad_bus_text}"
            )
            directives.append(
                make(
                    "M4_TO_M1_SENSOR_TRUST",
                    "M4",
                    "M1",
                    "iota-e",
                    False,
                    trigger,
                    (
                        "Applied M1 sensor-trust guard to transformer thermal "
                        f"decisions for assets: {', '.join(assets) or 'none (guard armed)'}; "
                        "untrusted HIGH/CRITICAL risks capped at ELEVATED pending "
                        "sensor verification"
                    ),
                    (
                        f"guarded_transformer_assets={len(assets)}; "
                        f"flagged_bad_data_buses={len(context.bad_data_buses)}"
                    ),
                )
            )
            guarded = sorted(
                set(context.m5_bad_data_guarded_meters)
                | (
                    set(ntl_audit.bad_data_guarded_meters)
                    if ntl_audit is not None
                    else set()
                )
            )
            directives.append(
                make(
                    "M4_TO_M5_BAD_DATA_GUARD",
                    "M4",
                    "M5",
                    "iota-e",
                    False,
                    trigger,
                    (
                        "M5 bad-data guard annotated flagged SCADA/AMI meter buses; "
                        "corrupted measurement bias routed to TECHNICAL_LOSS_VARIANCE "
                        "and excluded from SUSPECTED_NTL_THEFT attribution "
                        "(auto_disconnect=False)"
                    ),
                    (
                        f"bad_data_guarded_meters={len(guarded)}"
                        + (f" ({', '.join(guarded)})" if guarded else "")
                        + f"; audit_window_guard_applied="
                        f"{bool(guarded) or ntl_audit is not None}"
                    ),
                )
            )

        if (
            context.fault_hold is not None
            and flisr_plan is not None
            and flisr_plan.fault_detected
        ):
            fh = context.fault_hold
            directives.append(
                make(
                    "M2_TO_M3_FAULT_HOLD",
                    "M2",
                    "M3",
                    "iota-e",
                    True,
                    (
                        f"fault_detected=true, fault_type={fh.fault_type}, "
                        f"section={fh.suspected_section}, "
                        f"unserved_kw={flisr_plan.unserved_kw:.1f}, "
                        "requires_operator_approval=true"
                    ),
                    (
                        "M3 placed in FAULT_HOLD: step-0 BESS charging suppressed and "
                        "flexible-load ramp-up held at baseline while FLISR switching "
                        "awaits operator approval"
                    ),
                    (
                        f"fault_hold_active="
                        f"{diag.fault_hold_active if diag is not None else False}; "
                        f"suppressed_bess_charge="
                        f"{diag.fault_hold_suppressed_charge_kw if diag is not None else 0.0:.1f}"
                        " kW; held_flexible_load="
                        f"{diag.fault_hold_held_flexible_kw if diag is not None else 0.0:.1f}"
                        " kW; "
                        "BESS step-0 held at 0.0 kW"
                    ),
                )
            )

        if context.backup_headroom_check is not None:
            bh = context.backup_headroom_check
            directives.append(
                make(
                    "M2_TO_M1_BACKUP_HEADROOM_CHECK",
                    "M2",
                    "M1",
                    "iota-dm",
                    True,
                    (
                        f"fault_type={bh.fault_type}, section={bh.suspected_section}, "
                        f"restored_kw={bh.restored_kw:.1f}, "
                        f"backup_transformer={bh.transformer_asset_id}, "
                        f"headroom_kva={bh.transformer_headroom_kva:.1f}"
                    ),
                    (
                        "Verified backup/head transformer thermal headroom against "
                        "FLISR restored load; plan remains operator-approval advisory "
                        "(requires_operator_approval=True)"
                    ),
                    (
                        f"projected_loading={bh.projected_loading_kva:.1f} kVA vs "
                        f"rated={bh.rated_kva:.1f} kVA; headroom="
                        f"{bh.transformer_headroom_kva:.1f} kVA; "
                        f"thermal_violation_risk={bh.thermal_violation_risk}; "
                        "requires_human_approval=True"
                    ),
                )
            )

        sync = context.der_sync
        if sync is not None and (
            sync.pv_generation_kwh > 0.0
            or sync.wind_generation_kwh > 0.0
            or sync.bess_charge_kwh > 0.0
            or sync.bess_discharge_kwh > 0.0
            or abs(sync.planned_bess_net_kw) > 1e-6
            or sync.flexible_load_shifted_kwh > 1e-6
            or sync.grid_export_kwh > 0.0
        ):
            sync_applied = (
                bool(ntl_audit.der_accounting_sync_applied)
                if ntl_audit is not None
                else True
            )
            directives.append(
                make(
                    "M3_TO_M5_DER_ACCOUNTING_SYNC",
                    "M3",
                    "M5",
                    "iota-e",
                    False,
                    (
                        f"pv={sync.pv_generation_kwh:.3f}kWh, "
                        f"wind={sync.wind_generation_kwh:.3f}kWh, "
                        f"bess_charge={sync.bess_charge_kwh:.3f}kWh, "
                        f"bess_discharge={sync.bess_discharge_kwh:.3f}kWh, "
                        f"planned_bess_net={sync.planned_bess_net_kw:+.1f}kW, "
                        f"flex_shift={sync.flexible_load_shifted_kwh:.3f}kWh"
                    ),
                    (
                        "Shared step-level M3 PV/wind generation, BESS throughput and "
                        "flexible-load shift with M5 RDSS energy accounting; legitimate "
                        "DER charging/export excluded from NTL theft attribution"
                    ),
                    (
                        f"der_accounting_sync_applied={sync_applied}; PV "
                        f"{sync.pv_generation_kwh:.2f} kWh; BESS charge/discharge "
                        f"{sync.bess_charge_kwh:.2f}/{sync.bess_discharge_kwh:.2f} kWh; "
                        f"flexible shift {sync.flexible_load_shifted_kwh:.2f} kWh; "
                        f"grid_export {sync.grid_export_kwh:.2f} kWh"
                    ),
                )
            )

        loop_order = {code: index for index, code in enumerate(CROSS_MODULE_LOOP_CODES)}
        directives.sort(
            key=lambda item: (loop_order.get(item.loop_code, 99), item.directive_id)
        )
        return tuple(directives)

    def build_platform_health_snapshot(
        self,
        *,
        feeder_id: str,
        scenario_id: str,
        frame: TelemetryFrame,
        fleet: TransformerFleetSummary | None,
        flisr_plan: FlisrPlanEvent | None,
        flisr_incidents_total: int,
        microgrid: "MicrogridStatusSnapshot | None",
        ems_diagnostics: "EmsStepDiagnostics | None",
        state_estimate: StateEstimateResult | None,
        grid_audit: GridConstraintAudit | None,
        grid_anomaly: GridAnomalyClassification | None,
        ntl_accounting: EnergyAccountingWaterfall | None,
        ntl_audit: NtlAuditEvent | None,
        open_ntl_cases: int,
        total_ntl_cases: int,
        active_feedback_loops: Sequence[str],
        total_directives: int,
        registered_onnx_plugins: int,
        offline_wal_pending: int,
        cloud_connected: bool,
    ) -> UnifiedPlatformHealthSnapshot:
        """Assemble the weighted five-module unified platform health snapshot."""
        risk_rank = {"NORMAL": 0, "ELEVATED": 1, "HIGH": 2, "CRITICAL": 3}
        fleet_assets = fleet.assets if fleet is not None else ()
        fleet_min = (
            float(fleet.fleet_min_health_index) if fleet is not None else 100.0
        )
        fleet_mean = (
            float(fleet.fleet_mean_health_index) if fleet is not None else 100.0
        )
        assets_at_risk = (
            int(fleet.assets_at_risk_count) if fleet is not None else 0
        )
        total_assets = int(fleet.total_assets) if fleet is not None else 0
        max_lol_pct = max(
            (float(asset.cumulative_lol_pct) for asset in fleet_assets), default=0.0
        )
        max_hot_spot_c = max(
            (float(asset.hot_spot_c) for asset in fleet_assets), default=0.0
        )
        worst_risk_level = (
            max(
                (asset.risk_level.value for asset in fleet_assets),
                key=lambda value: risk_rank.get(value, 0),
            )
            if fleet_assets
            else "NORMAL"
        )
        m1_score = max(0.0, min(100.0, fleet_mean))

        fault_detected = bool(flisr_plan is not None and flisr_plan.fault_detected)
        if not fault_detected or flisr_plan is None:
            m2_score = 100.0
            fault_type = "NONE"
            suspected_section = ""
            unserved_kw = 0.0
            restored_kw = 0.0
            radiality_verified = True
            powerflow_verified = True
            saidi_saved = 0.0
        else:
            fault_type = flisr_plan.fault_type.value
            suspected_section = flisr_plan.suspected_section or ""
            unserved_kw = float(flisr_plan.unserved_kw)
            restored_kw = float(flisr_plan.restored_kw)
            radiality_verified = bool(flisr_plan.radiality_verified)
            powerflow_verified = bool(flisr_plan.powerflow_verified)
            restoration_ratio = (
                min(1.0, restored_kw / unserved_kw) if unserved_kw > 0.0 else 0.0
            )
            m2_score = 100.0 * restoration_ratio * (
                1.0 if (radiality_verified and powerflow_verified) else 0.5
            )
            saidi_saved = (
                float(flisr_plan.customer_impact.estimated_saidi_minutes_saved)
                if flisr_plan.customer_impact is not None
                else 0.0
            )

        energy_obligation_met = (
            bool(microgrid.energy_obligation_met) if microgrid is not None else True
        )
        m3_checks = [
            energy_obligation_met,
            bool(ems_diagnostics.thermal_headroom_respected)
            if ems_diagnostics is not None
            else True,
            bool(ems_diagnostics.flexible_load_energy_obligation_met)
            if ems_diagnostics is not None
            else True,
        ]
        m3_score = 100.0 * sum(1 for item in m3_checks if item) / len(m3_checks)
        m3_summary: dict[str, object] = {
            "operating_condition": (
                microgrid.operating_condition
                if microgrid is not None
                else "UNKNOWN"
            ),
            "cumulative_savings_usd": (
                float(microgrid.cumulative_savings_usd)
                if microgrid is not None
                else 0.0
            ),
            "bess_efc_cumulative": (
                float(microgrid.bess_efc_cumulative)
                if microgrid is not None
                else 0.0
            ),
            "offline_autonomy_active": (
                bool(microgrid.offline_autonomy_active)
                if microgrid is not None
                else False
            ),
            "cloud_connected": cloud_connected,
            "energy_obligation_met": energy_obligation_met,
            "bess_soc_pct": (
                float(microgrid.bess_soc_pct) if microgrid is not None else 0.0
            ),
            "bess_power_kw": (
                float(microgrid.bess_power_kw) if microgrid is not None else 0.0
            ),
            "milp_solve_ms": (
                float(microgrid.milp_solve_ms) if microgrid is not None else 0.0
            ),
            "constraint_autonomy_score": float(m3_score),
            "module_score": float(m3_score),
        }

        if state_estimate is None:
            direct_obs_pct = 0.0
            observability_pct = 0.0
            max_lnr = 0.0
            chi_square_passed = True
            topology_consistent = True
            bad_data_flag_count = 0
            voltage_rmse: float | None = None
            anomaly_mode = "NORMAL_STATE"
            v_min = 1.0
            v_max = 1.0
            max_reverse_flow_kw = 0.0
            m4_score = 100.0
        else:
            observability_map = state_estimate.observability_map
            observability_pct = float(state_estimate.observability_pct)
            direct_obs_pct = (
                float(observability_map.direct_observability_pct)
                if observability_map is not None
                else observability_pct
            )
            max_lnr = (
                float(grid_audit.max_lnr)
                if grid_audit is not None
                else float(state_estimate.max_normalized_residual)
            )
            chi_square_passed = (
                bool(observability_map.chi_square_passed)
                if observability_map is not None
                else True
            )
            topology_consistent = (
                bool(grid_audit.topology_consistent)
                if grid_audit is not None
                else bool(state_estimate.topology_consistent)
            )
            bad_data_flag_count = len(state_estimate.bad_data_flags)
            voltage_rmse = state_estimate.voltage_rmse_pu
            anomaly_mode = (
                grid_anomaly.mode
                if grid_anomaly is not None
                else "NORMAL_STATE"
            )
            magnitudes = [
                float(value)
                for phases in state_estimate.estimated_voltages_pu.values()
                for value in phases.values()
            ]
            v_min = min(magnitudes) if magnitudes else 1.0
            v_max = max(magnitudes) if magnitudes else 1.0
            max_reverse_flow_kw = (
                float(grid_audit.max_reverse_flow_kw) if grid_audit is not None else 0.0
            )
            obs_score = min(100.0, 100.0 * direct_obs_pct / 30.0)
            integrity = 100.0
            if not chi_square_passed:
                integrity -= 25.0
            if bad_data_flag_count > 0 or max_lnr > 3.0:
                integrity -= 35.0
            if not topology_consistent:
                integrity -= 20.0
            if anomaly_mode != "NORMAL_STATE":
                integrity -= 15.0
            integrity = max(0.0, min(100.0, integrity))
            m4_score = 0.4 * obs_score + 0.6 * integrity
        m4_summary: dict[str, object] = {
            "direct_observability_pct": float(direct_obs_pct),
            "observability_pct": float(observability_pct),
            "voltage_rmse_pu": voltage_rmse,
            "anomaly_mode": anomaly_mode,
            "chi_square_passed": chi_square_passed,
            "max_lnr": float(max_lnr),
            "v_min_pu": float(v_min),
            "v_max_pu": float(v_max),
            "max_reverse_flow_kw": float(max_reverse_flow_kw),
            "topology_consistent": topology_consistent,
            "bad_data_flag_count": int(bad_data_flag_count),
            "wls_observability_integrity_score": float(m4_score),
            "module_score": float(m4_score),
        }

        waterfall = ntl_accounting
        if waterfall is None and ntl_audit is not None:
            waterfall = ntl_audit.accounting
        if waterfall is None:
            atc_loss_pct = 0.0
            suspected_ntl_pct = 0.0
            billing_efficiency_pct = 0.0
            residual_unaccounted_kwh = 0.0
            attributed_suspected_ntl_kwh = 0.0
            commercial_billing_gap_kwh = 0.0
            der_sync_applied = False
            m5_score = 100.0
        else:
            atc_loss_pct = float(waterfall.atc_loss_pct)
            suspected_ntl_pct = float(waterfall.suspected_ntl_pct)
            billing_efficiency_pct = float(waterfall.billing_efficiency_pct)
            residual_unaccounted_kwh = float(waterfall.residual_unaccounted_kwh)
            attributed_suspected_ntl_kwh = float(waterfall.attributed_suspected_ntl_kwh)
            commercial_billing_gap_kwh = float(waterfall.commercial_billing_gap_kwh)
            der_sync_applied = bool(waterfall.der_accounting_sync_applied)
            m5_score = max(0.0, min(100.0, 100.0 - atc_loss_pct))
        m5_summary: dict[str, object] = {
            "atc_loss_pct": atc_loss_pct,
            "suspected_ntl_pct": suspected_ntl_pct,
            "billing_efficiency_pct": billing_efficiency_pct,
            "residual_unaccounted_kwh": residual_unaccounted_kwh,
            "attributed_suspected_ntl_kwh": attributed_suspected_ntl_kwh,
            "commercial_billing_gap_kwh": commercial_billing_gap_kwh,
            "open_audit_cases": int(open_ntl_cases),
            "total_audit_cases": int(total_ntl_cases),
            "energy_accounting_health_score": float(m5_score),
            "der_accounting_sync_applied": der_sync_applied,
            "auto_disconnect": False,
            "module_score": float(m5_score),
        }
        m1_summary: dict[str, object] = {
            "fleet_min_health_index": float(fleet_min),
            "fleet_mean_health_index": float(fleet_mean),
            "assets_at_risk_count": int(assets_at_risk),
            "total_assets": int(total_assets),
            "max_cumulative_lol_pct": float(max_lol_pct),
            "worst_risk_level": worst_risk_level,
            "worst_hot_spot_c": float(max_hot_spot_c),
            "module_score": float(m1_score),
        }
        m2_summary: dict[str, object] = {
            "fault_detected": fault_detected,
            "fault_type": fault_type,
            "suspected_section": suspected_section,
            "unserved_kw": unserved_kw,
            "restored_kw": restored_kw,
            "radiality_verified": radiality_verified,
            "powerflow_verified": powerflow_verified,
            "requires_operator_approval": True,
            "flisr_incidents_total": int(flisr_incidents_total),
            "saidi_minutes_saved": float(saidi_saved),
            "module_score": float(m2_score),
        }
        scores: dict[str, float] = {
            "M1": m1_score,
            "M2": m2_score,
            "M3": m3_score,
            "M4": m4_score,
            "M5": m5_score,
        }
        composite = sum(
            PLATFORM_HEALTH_WEIGHTS[module] * scores[module]
            for module in ("M1", "M2", "M3", "M4", "M5")
        )
        composite = round(max(0.0, min(100.0, composite)), 2)
        if composite >= 90.0:
            status: PlatformStatus = "OPTIMAL"
        elif composite >= 75.0:
            status = "ADVISORY"
        elif composite >= 50.0:
            status = "DEGRADED"
        else:
            status = "CRITICAL_ATTENTION"
        return UnifiedPlatformHealthSnapshot(
            feeder_id=feeder_id,
            scenario_id=scenario_id,
            step=frame.sim_step,
            timestamp=frame.timestamp_utc,
            platform_health_score=composite,
            platform_status=status,
            module_summaries={
                "M1": m1_summary,
                "M2": m2_summary,
                "M3": m3_summary,
                "M4": m4_summary,
                "M5": m5_summary,
            },
            active_feedback_loops=sorted(set(active_feedback_loops)),
            total_cross_module_directives=int(total_directives),
            registered_onnx_plugins=int(registered_onnx_plugins),
            offline_wal_pending=int(offline_wal_pending),
            cloud_connected=bool(cloud_connected),
            safety_invariants={
                "software_only": True,
                "human_in_the_loop_flisr": True,
                "audit_only_ntl": True,
                "proprietary_sdk_used": False,
            },
            integration_mode="GENERIC_OPEN_API_EMULATION",
            proprietary_sdk_used=False,
        )

    # -------------------------------- public -------------------------------- #
    def evaluate(
        self,
        frame: TelemetryFrame,
        state_estimate: StateEstimateResult | None = None,
        transformer_risks: Sequence[TransformerRiskEvent] = (),
        flisr_plan: FlisrPlanEvent | None = None,
        dispatch_plan: DispatchPlanEvent | None = None,
        ntl_audit: NtlAuditEvent | None = None,
        initial_sync_status: SyncStatus = SyncStatus.LOCAL_QUEUED,
    ) -> FusedDecisionSnapshot:
        """Fuse one step of module outputs into a deduplicated decision snapshot."""
        weights = self._config.risk_weights
        violations: list[SafetyViolationRecord] = []
        conflicts: list[str] = []
        candidates: list[EcrioAlertEnvelope] = []
        score = 0.0
        pending_approvals = 0
        ems_permitted = True
        highest_rank = SEVERITY_RANK[SeverityLevel.INFO]

        # Module 2 - FLISR has highest priority and can suspend EMS arbitrage.
        if flisr_plan is not None:
            flisr_alerts, suspend_ems = self._evaluate_flisr(
                frame, flisr_plan, initial_sync_status=initial_sync_status, violations=violations
            )
            candidates.extend(flisr_alerts)
            if flisr_plan.fault_detected:
                score += weights.flisr_fault_critical
                highest_rank = max(highest_rank, SEVERITY_RANK[SeverityLevel.CRITICAL])
                approval_flag = bool(
                    flisr_plan.model_dump().get("requires_operator_approval", False)
                )
                if approval_flag:
                    pending_approvals += 1
                if suspend_ems:
                    ems_permitted = False
                    section = flisr_plan.suspected_section or "feeder"
                    conflicts.append(
                        f"Active fault detected on {section}: suspended Module 3 "
                        "economic BESS arbitrage pending operator FLISR restoration"
                    )

        # Module 1 - transformer thermal intelligence.
        transformer_weights: list[float] = []
        for event in transformer_risks:
            effective_risk = _effective_transformer_risk(event)
            if effective_risk is RiskLevel.NORMAL:
                continue
            alert = self._transformer_alert(
                frame, event, initial_sync_status=initial_sync_status
            )
            candidates.append(alert)
            highest_rank = max(highest_rank, SEVERITY_RANK[alert.severity])
            if effective_risk is RiskLevel.CRITICAL:
                transformer_weights.append(weights.transformer_critical)
            elif effective_risk is RiskLevel.HIGH:
                transformer_weights.append(weights.transformer_high)
            elif effective_risk is RiskLevel.ELEVATED:
                transformer_weights.append(weights.transformer_elevated)
        if transformer_weights:
            score += max(transformer_weights)

        # Module 4 - state estimation bad-data integrity.
        if state_estimate is not None:
            se_alert = self._state_estimation_alert(
                frame, state_estimate, initial_sync_status=initial_sync_status
            )
            if se_alert is not None:
                candidates.append(se_alert)
                score += weights.state_estimation_bad_data
                highest_rank = max(highest_rank, SEVERITY_RANK[se_alert.severity])

        # Module 3 - renewable EMS advisory (suspended during active FLISR fault).
        if ems_permitted and dispatch_plan is not None:
            ems_alert, ems_triggered = self._ems_alert(
                frame, dispatch_plan, initial_sync_status=initial_sync_status
            )
            if ems_alert is not None and ems_triggered:
                candidates.append(ems_alert)
                score += weights.ems_heavy_load_shed
                highest_rank = max(highest_rank, SEVERITY_RANK[ems_alert.severity])

        # Module 5 - NTL field verification audit.
        if ntl_audit is not None:
            ntl_alert, ntl_triggered = self._ntl_alert(
                frame, ntl_audit, initial_sync_status=initial_sync_status, violations=violations
            )
            if ntl_alert is not None and ntl_triggered:
                candidates.append(ntl_alert)
                score += weights.ntl_feeder_alert
                highest_rank = max(highest_rank, SEVERITY_RANK[ntl_alert.severity])

        # Deterministic ordering: severity descending, module priority ascending.
        candidates.sort(
            key=lambda alert: (
                -SEVERITY_RANK[alert.severity],
                MODULE_PRIORITY.get(alert.source_module, 99),
            )
        )
        emitted: list[EcrioAlertEnvelope] = []
        suppressed = 0
        for alert in candidates:
            if self._should_emit(
                alert.feeder_id,
                alert.source_module,
                alert.asset_id,
                frame.sim_step,
                alert.severity,
            ):
                emitted.append(alert)
            else:
                suppressed += 1

        dominant: SourceModule | None = candidates[0].source_module if candidates else None
        highest = SeverityLevel.INFO
        for severity, rank in SEVERITY_RANK.items():
            if rank == highest_rank:
                highest = severity
                break
        return FusedDecisionSnapshot(
            timestamp_utc=frame.timestamp_utc,
            sim_step=frame.sim_step,
            feeder_id=frame.feeder_id,
            composite_risk_score=float(min(100.0, max(0.0, score))),
            highest_severity=highest,
            dominant_module=dominant,
            alerts=tuple(emitted),
            suppressed_duplicate_count=suppressed,
            conflict_resolutions=tuple(conflicts),
            safety_violations=tuple(violations),
            safety_checks_passed=not violations,
            ems_dispatch_permitted=ems_permitted,
            operator_approvals_pending=pending_approvals,
        )
