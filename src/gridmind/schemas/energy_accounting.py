"""Module 5 Pillar 5 contracts - energy accounting and NTL inspection cases.

These immutable Pydantic v2 models separate technical losses, commercial /
billing gaps, meter calibration drift and suspected non-technical loss (theft)
while enforcing the hard audit-only safety invariant
``auto_disconnect: Literal[False] = False`` on every accounting, candidate and
inspection-case payload.
"""

from enum import StrEnum
from typing import Literal

from pydantic import Field, field_validator, model_validator

from gridmind.schemas.common import GridMindModel, UtcDatetime, utc_now

NTL_ROOT_CAUSE_CLASSES: tuple[str, ...] = (
    "NORMAL",
    "METER_DRIFT",
    "COMMERCIAL_BILLING_DISCREPANCY",
    "SUSPECTED_NTL_THEFT",
)

NTL_ROOT_CAUSE_FEATURE_NAMES: tuple[str, ...] = (
    "consumption_ratio_vs_baseline",
    "step_drop_magnitude",
    "linear_drift_slope",
    "day_night_ratio_shift",
    "peer_group_zscore",
    "dt_zone_residual_pct",
    "zero_or_flat_read_fraction",
    "billing_metered_gap_ratio",
    "load_factor_drop",
    "voltage_current_correlation_drop",
    "phase_unbalance_proxy",
    "weekday_weekend_anomaly",
)


class NtlRootCauseClass(StrEnum):
    """Four-way energy-accounting root-cause classification."""

    NORMAL = "NORMAL"
    METER_DRIFT = "METER_DRIFT"
    COMMERCIAL_BILLING_DISCREPANCY = "COMMERCIAL_BILLING_DISCREPANCY"
    SUSPECTED_NTL_THEFT = "SUSPECTED_NTL_THEFT"


class NtlRecommendedTeam(StrEnum):
    """Utility team routed for a detected root cause."""

    NO_ACTION = "NO_ACTION"
    METERING_LAB = "METERING_LAB"
    BILLING_AUDIT = "BILLING_AUDIT"
    REVENUE_PROTECTION = "REVENUE_PROTECTION"


class NtlInspectionStatus(StrEnum):
    """Durable field-inspection case lifecycle status."""

    OPEN_FOR_INVESTIGATION = "OPEN_FOR_INVESTIGATION"
    DISPATCHED_TO_FIELD = "DISPATCHED_TO_FIELD"
    CONFIRMED_THEFT = "CONFIRMED_THEFT"
    CONFIRMED_METER_FAULT = "CONFIRMED_METER_FAULT"
    CONFIRMED_BILLING_ERROR = "CONFIRMED_BILLING_ERROR"
    CLEARED_NO_ISSUE = "CLEARED_NO_ISSUE"


NTL_TERMINAL_CASE_STATUSES: frozenset[NtlInspectionStatus] = frozenset(
    {
        NtlInspectionStatus.CONFIRMED_THEFT,
        NtlInspectionStatus.CONFIRMED_METER_FAULT,
        NtlInspectionStatus.CONFIRMED_BILLING_ERROR,
        NtlInspectionStatus.CLEARED_NO_ISSUE,
    }
)


def is_terminal_ntl_status(status: NtlInspectionStatus) -> bool:
    """Return True for the four terminal field-inspection closure states."""
    return status in NTL_TERMINAL_CASE_STATUSES


class EnergyAccountingWaterfall(GridMindModel):
    """Feeder-level RDSS / DISCOM energy accounting decomposition."""

    feeder_id: str = ""
    window_start_utc: UtcDatetime | None = None
    window_end_utc: UtcDatetime | None = None
    energy_supplied_kwh: float = Field(default=0.0, ge=0.0)
    technical_loss_kwh: float = Field(default=0.0, ge=0.0)
    technical_loss_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    energy_metered_kwh: float = Field(default=0.0, ge=0.0)
    energy_billed_kwh: float = Field(default=0.0, ge=0.0)
    residual_unaccounted_kwh: float = Field(default=0.0, ge=0.0)
    commercial_billing_gap_kwh: float = Field(default=0.0, ge=0.0)
    attributed_meter_drift_kwh: float = Field(default=0.0, ge=0.0)
    attributed_suspected_ntl_kwh: float = Field(default=0.0, ge=0.0)
    billing_efficiency_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    collection_efficiency_pct: float = Field(default=96.5, gt=0.0, le=100.0)
    td_loss_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    atc_loss_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    suspected_ntl_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    estimated_revenue_at_risk_usd: float = Field(default=0.0, ge=0.0)
    tariff_usd_per_kwh: float = Field(default=0.14, gt=0.0, le=5.0)
    der_pv_generation_kwh: float = Field(default=0.0, ge=0.0)
    der_wind_generation_kwh: float = Field(default=0.0, ge=0.0)
    bess_charge_kwh: float = Field(default=0.0, ge=0.0)
    bess_discharge_kwh: float = Field(default=0.0, ge=0.0)
    bess_net_discharge_kwh: float = 0.0
    flexible_load_shifted_kwh: float = Field(default=0.0, ge=0.0)
    der_export_kwh: float = Field(default=0.0, ge=0.0)
    der_accounting_sync_applied: bool = False
    auto_disconnect: Literal[False] = False

    @model_validator(mode="after")
    def _check_window(self) -> "EnergyAccountingWaterfall":
        if (
            self.window_start_utc is not None
            and self.window_end_utc is not None
            and self.window_end_utc <= self.window_start_utc
        ):
            raise ValueError("window_end_utc must be strictly after window_start_utc")
        return self


class DtZoneEnergyBalance(GridMindModel):
    """Distribution-transformer / lateral-zone energy accounting window."""

    zone_id: str
    upstream_transformer_id: str = ""
    bus_ids: tuple[str, ...] = ()
    meter_ids: tuple[str, ...] = ()
    meter_count: int = Field(default=0, ge=0)
    energy_supplied_kwh: float = Field(default=0.0, ge=0.0)
    technical_loss_kwh: float = Field(default=0.0, ge=0.0)
    technical_loss_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    energy_metered_kwh: float = Field(default=0.0, ge=0.0)
    energy_billed_kwh: float = Field(default=0.0, ge=0.0)
    residual_unaccounted_kwh: float = Field(default=0.0, ge=0.0)
    commercial_billing_gap_kwh: float = Field(default=0.0, ge=0.0)
    attributed_meter_drift_kwh: float = Field(default=0.0, ge=0.0)
    attributed_suspected_ntl_kwh: float = Field(default=0.0, ge=0.0)
    billing_efficiency_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    collection_efficiency_pct: float = Field(default=96.5, gt=0.0, le=100.0)
    td_loss_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    atc_loss_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    suspected_ntl_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    estimated_revenue_at_risk_usd: float = Field(default=0.0, ge=0.0)
    tariff_usd_per_kwh: float = Field(default=0.14, gt=0.0, le=5.0)
    auto_disconnect: Literal[False] = False


class NtlInvestigationCandidate(GridMindModel):
    """One prioritized revenue-protection / metering-lab / billing candidate."""

    meter_id: str
    bus_id: str = ""
    dt_zone_id: str = ""
    root_cause_class: NtlRootCauseClass
    recommended_team: NtlRecommendedTeam
    recommended_action: str
    priority_score: float = Field(ge=0.0, le=100.0)
    class_probabilities: dict[str, float] = Field(default_factory=dict)
    attributed_kwh: float = Field(default=0.0, ge=0.0)
    estimated_revenue_at_risk_usd: float = Field(default=0.0, ge=0.0)
    anomaly_score: float = Field(default=0.0, ge=0.0, le=1.0)
    evidence: dict[str, float] = Field(default_factory=dict)
    plugin_id: Literal["ntl_root_cause_classifier"] = "ntl_root_cause_classifier"
    bad_data_guard_applied: bool = False
    auto_disconnect: Literal[False] = False

    @field_validator("class_probabilities")
    @classmethod
    def _check_probabilities(
        cls, value: dict[str, float]
    ) -> dict[str, float]:
        for name, probability in value.items():
            if name not in NTL_ROOT_CAUSE_CLASSES:
                raise ValueError(f"unknown NTL root-cause class '{name}'")
            if not 0.0 <= float(probability) <= 1.0:
                raise ValueError(
                    f"probability for '{name}' must lie in [0, 1]: {probability}"
                )
        return value


class NtlInspectionCase(GridMindModel):
    """Durable SQLite field-inspection case for one flagged meter/root cause."""

    case_id: str
    feeder_id: str
    meter_id: str
    bus_id: str = ""
    dt_zone_id: str = ""
    root_cause_class: NtlRootCauseClass
    priority_score: float = Field(ge=0.0, le=100.0)
    class_probabilities: dict[str, float] = Field(default_factory=dict)
    attributed_kwh: float = Field(default=0.0, ge=0.0)
    estimated_revenue_at_risk_usd: float = Field(default=0.0, ge=0.0)
    recommended_team: NtlRecommendedTeam
    recommended_action: str
    status: NtlInspectionStatus = NtlInspectionStatus.OPEN_FOR_INVESTIGATION
    plugin_id: Literal["ntl_root_cause_classifier"] = "ntl_root_cause_classifier"
    auto_disconnect: Literal[False] = False
    created_at_utc: UtcDatetime = Field(default_factory=utc_now)
    updated_at_utc: UtcDatetime = Field(default_factory=utc_now)
    dispatched_at_utc: UtcDatetime | None = None
    dispatcher_id: str | None = None
    crew_id: str | None = None
    closed_at_utc: UtcDatetime | None = None
    inspector_id: str | None = None
    outcome: NtlInspectionStatus | None = None
    notes: str = ""
    evidence: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_lifecycle(self) -> "NtlInspectionCase":
        if self.outcome is not None and not is_terminal_ntl_status(self.outcome):
            raise ValueError("outcome must be a terminal inspection closure state")
        if is_terminal_ntl_status(self.status) and self.outcome is None:
            raise ValueError("terminal inspection status requires an outcome")
        if self.status is NtlInspectionStatus.DISPATCHED_TO_FIELD and (
            self.dispatched_at_utc is None or not self.crew_id
        ):
            raise ValueError(
                "DISPATCHED_TO_FIELD requires dispatched_at_utc and crew_id"
            )
        return self

    @field_validator("class_probabilities")
    @classmethod
    def _check_probabilities(
        cls, value: dict[str, float]
    ) -> dict[str, float]:
        for name, probability in value.items():
            if name not in NTL_ROOT_CAUSE_CLASSES:
                raise ValueError(f"unknown NTL root-cause class '{name}'")
            if not 0.0 <= float(probability) <= 1.0:
                raise ValueError(
                    f"probability for '{name}' must lie in [0, 1]: {probability}"
                )
        return value


class NtlCaseSummary(GridMindModel):
    """Aggregate counts for the NTL field-inspection case queue."""

    total_cases: int = Field(default=0, ge=0)
    open_cases: int = Field(default=0, ge=0)
    dispatched_cases: int = Field(default=0, ge=0)
    closed_cases: int = Field(default=0, ge=0)
    by_root_cause: dict[str, int] = Field(default_factory=dict)
    by_status: dict[str, int] = Field(default_factory=dict)


class NtlCaseListResponse(GridMindModel):
    """Priority-sorted NTL inspection case list with summary counts."""

    feeder_id: str = ""
    root_cause_filter: str = "ALL"
    status_filter: str = "ALL"
    summary: NtlCaseSummary = Field(default_factory=NtlCaseSummary)
    root_cause_counts: dict[str, int] = Field(default_factory=dict)
    status_counts: dict[str, int] = Field(default_factory=dict)
    cases: tuple[NtlInspectionCase, ...] = ()
    auto_disconnect: Literal[False] = False
    integration_mode: Literal["GENERIC_OPEN_API_EMULATION"] = (
        "GENERIC_OPEN_API_EMULATION"
    )
    proprietary_sdk_used: Literal[False] = False


class EnergyAccountingResponse(GridMindModel):
    """Module 5 REST view of feeder + DT-zone energy accounting."""

    feeder_id: str = ""
    step: int = Field(default=0, ge=0)
    timestamp_utc: UtcDatetime = Field(default_factory=utc_now)
    waterfall: EnergyAccountingWaterfall = Field(
        default_factory=EnergyAccountingWaterfall
    )
    dt_zones: tuple[DtZoneEnergyBalance, ...] = ()
    collection_efficiency_pct: float = Field(default=96.5, gt=0.0, le=100.0)
    tariff_usd_per_kwh: float = Field(default=0.14, gt=0.0, le=5.0)
    auto_disconnect: Literal[False] = False
    integration_mode: Literal["GENERIC_OPEN_API_EMULATION"] = (
        "GENERIC_OPEN_API_EMULATION"
    )
    proprietary_sdk_used: Literal[False] = False


class NtlCaseDispatchRequest(GridMindModel):
    """Operator dispatch request for one field-inspection case."""

    dispatcher_id: str = Field(min_length=1)
    crew_id: str = Field(min_length=1)
    notes: str = ""


class NtlCaseCloseRequest(GridMindModel):
    """Field-crew closure request for one inspection case."""

    inspector_id: str = Field(min_length=1)
    outcome: Literal[
        "CONFIRMED_THEFT",
        "CONFIRMED_METER_FAULT",
        "CONFIRMED_BILLING_ERROR",
        "CLEARED_NO_ISSUE",
    ]
    notes: str = ""
