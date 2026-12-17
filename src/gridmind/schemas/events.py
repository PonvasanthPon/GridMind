"""Contracts 2-6 - module-to-module event payloads.

Each event is a versioned, immutable envelope produced by one GRIDMIND module
and consumed by the decision engine (and, where noted, by other modules).
"""

from enum import StrEnum
from typing import Literal

from pydantic import Field, model_validator

from gridmind.schemas.common import FaultType, GridMindModel, RiskLevel, UtcDatetime
from gridmind.schemas.energy_accounting import (
    DtZoneEnergyBalance,
    EnergyAccountingWaterfall,
    NtlInvestigationCandidate,
    NtlRecommendedTeam,
    NtlRootCauseClass,
)
from gridmind.schemas.monitoring import (
    BadDataCandidate,
    FeederObservabilityMap,
    GridAnomalyClassification,
    GridConstraintAudit,
    MeasurementSourceCounts,
    TopologyMismatchCandidate,
)


class StateEstimateResult(GridMindModel):
    """Contract 2 - Module 4 (3-phase WLS state estimation) -> all modules."""

    schema_version: str = "1.0.0"
    timestamp_utc: UtcDatetime
    sim_step: int = Field(ge=0)
    feeder_id: str
    converged: bool
    estimated_voltages_pu: dict[str, dict[int, float]]
    estimated_angles_deg: dict[str, dict[int, float]]
    voltage_rmse_pu: float | None = Field(default=None, ge=0.0)
    max_normalized_residual: float = Field(ge=0.0)
    bad_data_flags: list[str] = Field(default_factory=list)
    observability_pct: float = Field(ge=0.0, le=100.0)
    solve_time_ms: float = Field(ge=0.0)
    source_counts: MeasurementSourceCounts | None = None
    observability_map: FeederObservabilityMap | None = None
    bad_data_candidates: tuple[BadDataCandidate, ...] = ()
    topology_consistent: bool = True
    topology_candidates: tuple[TopologyMismatchCandidate, ...] = ()
    constraint_audit: GridConstraintAudit | None = None
    anomaly_classification: GridAnomalyClassification | None = None


class TransformerFaultMode(StrEnum):
    """Module 1 physical operating / degradation mode diagnosis."""

    NORMAL = "NORMAL"
    OVERLOAD_RAMP = "OVERLOAD_RAMP"
    COOLING_DEGRADATION = "COOLING_DEGRADATION"
    PHASE_UNBALANCE_STRESS = "PHASE_UNBALANCE_STRESS"
    SENSOR_FAULT_OR_DRIFT = "SENSOR_FAULT_OR_DRIFT"


class TransformerRiskEvent(GridMindModel):
    """Contract 3 - Module 1 (transformer intelligence) -> decision + Module 3."""

    schema_version: str = "1.0.0"
    timestamp_utc: UtcDatetime
    sim_step: int = Field(ge=0)
    asset_id: str
    load_factor_k: float = Field(ge=0.0)
    top_oil_c: float
    hot_spot_c: float
    thermal_residual_c: float
    rate_of_rise_c_per_min: float
    aging_factor_faa: float = Field(ge=0.0)
    anomaly_score: float = Field(ge=0.0, le=1.0)
    risk_level: RiskLevel
    recommended_headroom_kva: float = Field(ge=0.0)
    inspection_action: str
    inference_latency_ms: float = Field(ge=0.0)
    fault_mode: TransformerFaultMode = TransformerFaultMode.NORMAL
    health_index: float = Field(default=100.0, ge=0.0, le=100.0)
    health_band: Literal["GOOD", "FAIR", "POOR", "CRITICAL"] = "GOOD"
    equivalent_aging_feqa: float = Field(default=1.0, ge=0.0)
    cumulative_lol_pct: float = Field(default=0.0, ge=0.0)
    phase_unbalance_pct: float = Field(default=0.0, ge=0.0)
    predicted_hotspot_60m_c: float | None = None
    predicted_hotspot_120m_c: float | None = None
    estimated_minutes_to_120c: float | None = Field(default=None, ge=0.0)
    estimated_minutes_to_140c: float | None = Field(default=None, ge=0.0)
    diagnostic_rationale: str = ""
    sensor_trust_guarded: bool = False
    sensor_trust_note: str = ""


class TransformerFleetSummary(GridMindModel):
    """Fleet-level ranked transformer health snapshot for Module 1."""

    feeder_id: str = ""
    timestamp_utc: UtcDatetime | None = None
    sim_step: int = Field(default=0, ge=0)
    total_assets: int = Field(default=0, ge=0)
    fleet_min_health_index: float = Field(default=100.0, ge=0.0, le=100.0)
    fleet_mean_health_index: float = Field(default=100.0, ge=0.0, le=100.0)
    assets_at_risk_count: int = Field(default=0, ge=0)
    assets: tuple[TransformerRiskEvent, ...] = ()


class FaultLocationCandidate(GridMindModel):
    """One ranked probable faulted line segment inside an isolated zone."""

    line_name: str
    from_bus: str
    to_bus: str
    zone_id: str
    confidence: float = Field(ge=0.0, le=1.0)
    surge_ratio: float = Field(ge=0.0)
    evidence: str


class CustomerImpactSummary(GridMindModel):
    """Deterministic customer / critical-load census and modeled SAIDI benefit."""

    affected_customers: int = Field(ge=0)
    restored_customers: int = Field(ge=0)
    isolated_customers: int = Field(ge=0)
    critical_loads_affected: int = Field(ge=0)
    critical_loads_restored: int = Field(ge=0)
    manual_restoration_assumed_min: float = Field(default=90.0, ge=0.0)
    flisr_switching_assumed_min: float = Field(default=5.0, ge=0.0)
    estimated_saidi_minutes_saved: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def _check_census_consistency(self) -> "CustomerImpactSummary":
        if self.affected_customers != self.restored_customers + self.isolated_customers:
            raise ValueError(
                "affected_customers must equal restored_customers + isolated_customers"
            )
        if self.critical_loads_restored > self.critical_loads_affected:
            raise ValueError(
                "critical_loads_restored must not exceed critical_loads_affected"
            )
        if self.manual_restoration_assumed_min < self.flisr_switching_assumed_min:
            raise ValueError(
                "manual_restoration_assumed_min must be >= flisr_switching_assumed_min"
            )
        return self


class FlisrCandidateEvaluation(GridMindModel):
    """Audit record of one candidate tie-switch restoration evaluation."""

    tie_switch_name: str
    from_bus: str
    to_bus: str
    isolation_passed: bool
    radiality_passed: bool
    powerflow_passed: bool
    min_voltage_pu: float | None = None
    max_voltage_pu: float | None = None
    max_loading_pct: float | None = None
    restored_kw: float = Field(default=0.0, ge=0.0)
    switching_steps_count: int = Field(default=0, ge=0)
    selected: bool = False
    rejection_reason: str | None = None


class ProtectionSafetyReport(GridMindModel):
    """Four-point protection-system safety pre-check for a FLISR plan."""

    fault_zone_fully_isolated: bool
    open_before_close_ordered: bool
    radiality_tree_verified: bool
    opendss_limits_verified: bool
    all_checks_passed: bool
    notes: tuple[str, ...] = ()


class SwitchingStep(GridMindModel):
    """One operator-approved switching action inside a FLISR plan."""

    order: int = Field(ge=1)
    switch_name: str
    action: Literal["OPEN", "CLOSE"]
    rationale: str


class FlisrPlanEvent(GridMindModel):
    """Contract 4 - Module 2 (fault / FLISR) -> decision engine.

    HARD SAFETY INVARIANT: ``requires_operator_approval`` is typed as
    ``Literal[True]`` so that autonomous switching can never be expressed in a
    validated contract - Pydantic rejects ``False`` with a ``ValidationError``.
    """

    schema_version: str = "1.0.0"
    timestamp_utc: UtcDatetime
    sim_step: int = Field(ge=0)
    feeder_id: str
    fault_detected: bool
    fault_type: FaultType
    suspected_section: str | None = None
    affected_buses: list[str] = Field(default_factory=list)
    unserved_kw: float = Field(default=0.0, ge=0.0)
    switching_sequence: list[SwitchingStep] = Field(default_factory=list)
    restored_kw: float = Field(default=0.0, ge=0.0)
    radiality_verified: bool = False
    powerflow_verified: bool = False
    requires_operator_approval: Literal[True] = True
    solve_time_ms: float = Field(ge=0.0)
    candidate_fault_locations: tuple[FaultLocationCandidate, ...] = ()
    customer_impact: CustomerImpactSummary | None = None
    candidate_plans_evaluated: tuple[FlisrCandidateEvaluation, ...] = ()
    protection_safety: ProtectionSafetyReport | None = None
    onnx_fault_confidence: float | None = Field(default=None, ge=0.0, le=1.0)


class FlisrIncidentStatus(StrEnum):
    """Human-in-the-loop FLISR incident lifecycle status."""

    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED_SWITCHING_SIMULATED = "APPROVED_SWITCHING_SIMULATED"
    REJECTED_MANUAL_HOLD = "REJECTED_MANUAL_HOLD"
    RESOLVED = "RESOLVED"


class FlisrIncidentRecord(GridMindModel):
    """Durable operator-approval incident record for one detected FLISR fault."""

    incident_id: str
    feeder_id: str
    detected_step: int = Field(ge=0)
    timestamp_utc: UtcDatetime
    status: FlisrIncidentStatus = FlisrIncidentStatus.AWAITING_APPROVAL
    plan: FlisrPlanEvent
    operator_id: str | None = None
    operator_notes: str = ""
    approved_at_utc: UtcDatetime | None = None
    resolved_at_utc: UtcDatetime | None = None
    switching_authorized: bool = False

    @model_validator(mode="after")
    def _check_switching_authorization(self) -> "FlisrIncidentRecord":
        if (
            self.switching_authorized
            and self.status is FlisrIncidentStatus.AWAITING_APPROVAL
        ):
            raise ValueError(
                "switching_authorized cannot be True while AWAITING_APPROVAL"
            )
        if self.switching_authorized and self.approved_at_utc is None:
            raise ValueError(
                "switching_authorized requires an explicit operator approved_at_utc"
            )
        return self


class DispatchPlanEvent(GridMindModel):
    """Contract 5 - Module 3 (renewable EMS) -> decision -> OpenDSS.

    BESS setpoints use the project-wide sign convention: positive kW discharges
    into the feeder, negative kW charges from the feeder.
    """

    schema_version: str = "1.0.0"
    timestamp_utc: UtcDatetime
    sim_step: int = Field(ge=0)
    feeder_id: str
    horizon_steps: int = Field(ge=1)
    bess_setpoints_kw: dict[str, list[float]]
    flexible_load_shed_kw: dict[str, list[float]] = Field(default_factory=dict)
    predicted_pv_kw: list[float]
    predicted_load_kw: list[float]
    expected_curtailment_kwh: float = Field(ge=0.0)
    expected_peak_reduction_pct: float
    transformer_headroom_respected: bool = True
    solve_time_ms: float = Field(ge=0.0)
    predicted_wind_kw: list[float] = Field(default_factory=list)
    flexible_load_baseline_kw: dict[str, list[float]] = Field(default_factory=dict)
    flexible_load_scheduled_kw: dict[str, list[float]] = Field(default_factory=dict)
    flexible_load_shifted_kw: dict[str, list[float]] = Field(default_factory=dict)
    energy_cost_usd: float = 0.0
    baseline_energy_cost_usd: float = 0.0
    cost_savings_usd: float = 0.0
    renewable_self_consumption_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    renewable_penetration_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    total_curtailment_kwh: float = Field(default=0.0, ge=0.0)
    avoided_conventional_import_kwh: float = Field(default=0.0, ge=0.0)
    bess_efc_cumulative: float = Field(default=0.0, ge=0.0)
    operating_condition: str = "NORMAL_GRID_CONNECTED"

    @model_validator(mode="after")
    def _check_horizon_lengths(self) -> "DispatchPlanEvent":
        if len(self.predicted_pv_kw) != self.horizon_steps:
            raise ValueError(
                f"predicted_pv_kw must have horizon_steps={self.horizon_steps} entries, "
                f"got {len(self.predicted_pv_kw)}"
            )
        if len(self.predicted_load_kw) != self.horizon_steps:
            raise ValueError(
                f"predicted_load_kw must have horizon_steps={self.horizon_steps} entries, "
                f"got {len(self.predicted_load_kw)}"
            )
        for asset_id, schedule in self.bess_setpoints_kw.items():
            if len(schedule) != self.horizon_steps:
                raise ValueError(
                    f"bess_setpoints_kw['{asset_id}'] must have "
                    f"horizon_steps={self.horizon_steps} entries, got {len(schedule)}"
                )
        for field_name in (
            "flexible_load_shed_kw",
            "flexible_load_baseline_kw",
            "flexible_load_scheduled_kw",
            "flexible_load_shifted_kw",
        ):
            schedules = getattr(self, field_name)
            for asset_id, schedule in schedules.items():
                if len(schedule) != self.horizon_steps:
                    raise ValueError(
                        f"{field_name}['{asset_id}'] must have "
                        f"horizon_steps={self.horizon_steps} entries, got {len(schedule)}"
                    )
        if self.predicted_wind_kw and len(self.predicted_wind_kw) != self.horizon_steps:
            raise ValueError(
                f"predicted_wind_kw must have horizon_steps={self.horizon_steps} "
                f"entries, got {len(self.predicted_wind_kw)}"
            )
        return self


class LossClassification(StrEnum):
    """Module 5 per-account loss classification (backward-compatible)."""

    NORMAL = "NORMAL"
    METER_DRIFT = "METER_DRIFT"
    TECHNICAL_LOSS_VARIANCE = "TECHNICAL_LOSS_VARIANCE"
    SUSPECTED_NTL = "SUSPECTED_NTL"
    COMMERCIAL_BILLING_DISCREPANCY = "COMMERCIAL_BILLING_DISCREPANCY"


class SuspiciousAccountRecord(GridMindModel):
    """One meter flagged by the non-technical-loss ranker."""

    meter_id: str
    bus_id: str
    anomaly_score: float = Field(ge=0.0, le=1.0)
    classification: LossClassification
    estimated_missing_kwh: float = Field(ge=0.0)
    recommended_audit_action: str
    root_cause_class: NtlRootCauseClass = NtlRootCauseClass.NORMAL
    recommended_team: NtlRecommendedTeam = NtlRecommendedTeam.NO_ACTION
    attributed_kwh: float = Field(default=0.0, ge=0.0)
    revenue_at_risk_usd: float = Field(default=0.0, ge=0.0)
    priority_score: float = Field(default=0.0, ge=0.0, le=100.0)
    class_probabilities: dict[str, float] = Field(default_factory=dict)
    dt_zone_id: str = ""
    bad_data_guard_applied: bool = False
    auto_disconnect: Literal[False] = False


class NtlAuditEvent(GridMindModel):
    """Contract 6 - Module 5 (non-technical loss detection) -> decision engine.

    HARD SAFETY INVARIANT: ``auto_disconnect`` is typed as ``Literal[False]`` so
    that automatic consumer disconnection can never be expressed in a validated
    contract - Pydantic rejects ``True`` with a ``ValidationError``.
    """

    schema_version: str = "1.0.0"
    window_start_utc: UtcDatetime
    window_end_utc: UtcDatetime
    feeder_id: str
    energy_supplied_kwh: float = Field(ge=0.0)
    energy_metered_kwh: float = Field(ge=0.0)
    technical_loss_kwh: float = Field(ge=0.0)
    unexplained_residual_kwh: float
    unexplained_loss_pct: float
    suspicious_accounts: list[SuspiciousAccountRecord] = Field(default_factory=list)
    auto_disconnect: Literal[False] = False
    accounting: EnergyAccountingWaterfall | None = None
    dt_zones: list[DtZoneEnergyBalance] = Field(default_factory=list)
    investigation_candidates: list[NtlInvestigationCandidate] = Field(
        default_factory=list
    )
    commercial_billing_gap_kwh: float = Field(default=0.0, ge=0.0)
    attributed_meter_drift_kwh: float = Field(default=0.0, ge=0.0)
    attributed_suspected_ntl_kwh: float = Field(default=0.0, ge=0.0)
    bad_data_guarded_meters: list[str] = Field(default_factory=list)
    der_accounting_sync_applied: bool = False

    @model_validator(mode="after")
    def _check_window(self) -> "NtlAuditEvent":
        if self.window_end_utc <= self.window_start_utc:
            raise ValueError("window_end_utc must be strictly after window_start_utc")
        return self


class MicrogridAdvisorySyncStatus(StrEnum):
    """Durable delivery state of one queued microgrid advisory."""

    PENDING = "PENDING"
    SYNCED = "SYNCED"


class MicrogridAdvisory(GridMindModel):
    """Outbox record for Ecrio ``iota-e`` / ``iota-dm`` / ``iota-dg`` delivery."""

    advisory_id: str
    idempotency_key: str
    feeder_id: str
    sim_step: int = Field(ge=0)
    timestamp_utc: UtcDatetime
    interface_tag: Literal["iota-e", "iota-dm", "iota-dg"]
    condition: str
    message: str
    recommendation: str
    sync_status: MicrogridAdvisorySyncStatus = MicrogridAdvisorySyncStatus.PENDING
    synced_at_utc: UtcDatetime | None = None
