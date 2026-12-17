"""Contract models for Module 4 grid monitoring, observability and diagnostics.

These immutable Pydantic v2 records extend the three-phase WLS state estimator
with source-attributed measurement weighting, full-feeder observability and
posterior uncertainty, constraint audits, topology consistency diagnostics and
7th ONNX grid-anomaly classification.  Every field carries deterministic safe
defaults so older serialized payloads remain valid.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator

from gridmind.schemas.common import GridMindModel, UtcDatetime

MeasurementSourceName = Literal[
    "SUBSTATION_SCADA",
    "TRANSFORMER_MONITOR",
    "SMART_METER_AMI",
    "PSEUDO_MEASUREMENT",
]
ObservabilityTier = Literal["DIRECT_SENSOR", "PSEUDO_ESTIMATED"]
AnsiVoltageStatus = Literal["NORMAL", "RANGE_A_WARN", "RANGE_B_VIOLATION"]
GridAnomalyMode = Literal[
    "NORMAL_STATE",
    "SENSOR_BAD_DATA_OR_BIAS",
    "TOPOLOGY_MISMATCH",
    "VOLTAGE_OR_REVERSE_FLOW_STRESS",
    "PHASE_UNBALANCE_OR_OVERLOAD",
]

GRID_ANOMALY_FEATURE_NAMES: tuple[str, ...] = (
    "v_min_pu",
    "v_max_pu",
    "v_spread_pu",
    "max_vuf_pct",
    "max_v2_v1_ratio",
    "max_lnr",
    "lnr_exceed_count",
    "chi_square_ratio",
    "max_switch_delta_v_pu",
    "coherent_zone_residual_ratio",
    "max_reverse_flow_kw",
    "max_loading_pct",
    "direct_observability_pct",
    "unmetered_violation_count",
)
GRID_ANOMALY_CLASSES: tuple[GridAnomalyMode, ...] = (
    "NORMAL_STATE",
    "SENSOR_BAD_DATA_OR_BIAS",
    "TOPOLOGY_MISMATCH",
    "VOLTAGE_OR_REVERSE_FLOW_STRESS",
    "PHASE_UNBALANCE_OR_OVERLOAD",
)


class MeasurementSourceCounts(GridMindModel):
    """Per-source node measurement counts (direct sources + pseudo priors)."""

    substation_count: int = Field(default=0, ge=0)
    transformer_count: int = Field(default=0, ge=0)
    smart_meter_count: int = Field(default=0, ge=0)
    pseudo_count: int = Field(default=0, ge=0)

    @property
    def total(self) -> int:
        return (
            self.substation_count
            + self.transformer_count
            + self.smart_meter_count
            + self.pseudo_count
        )


class BusObservabilityEntry(GridMindModel):
    """Per-bus reconstructed state, uncertainty and visibility classification."""

    bus_id: str
    phases_present: list[str]
    observability_tier: ObservabilityTier
    sensor_source: MeasurementSourceName
    estimated_v_pu: dict[str, float]
    posterior_sigma_pu: float = Field(ge=0.0)
    ansi_status: AnsiVoltageStatus
    vuf_pct: float = Field(ge=0.0)
    v2_v1_ratio: float = Field(ge=0.0)

    @field_validator("phases_present")
    @classmethod
    def _check_phases(cls, value: list[str]) -> list[str]:
        invalid = [phase for phase in value if phase not in {"A", "B", "C"}]
        if invalid:
            raise ValueError(f"phases_present only accepts A/B/C; got {invalid}")
        return value

    @field_validator("estimated_v_pu")
    @classmethod
    def _check_estimated_keys(cls, value: dict[str, float]) -> dict[str, float]:
        invalid = [phase for phase in value if phase not in {"A", "B", "C"}]
        if invalid:
            raise ValueError(f"estimated_v_pu keys only accept A/B/C; got {invalid}")
        return value


class FeederObservabilityMap(GridMindModel):
    """Full-feeder observability, posterior uncertainty and chi-square summary."""

    schema_version: str = "1.0.0"
    feeder_id: str
    sim_step: int = Field(default=0, ge=0)
    timestamp_utc: UtcDatetime
    total_buses: int = Field(default=0, ge=0)
    direct_sensor_buses: int = Field(default=0, ge=0)
    pseudo_estimated_buses: int = Field(default=0, ge=0)
    direct_observability_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    mean_posterior_sigma_direct_pu: float = Field(default=0.0, ge=0.0)
    mean_posterior_sigma_pseudo_pu: float = Field(default=0.0, ge=0.0)
    source_counts: MeasurementSourceCounts = Field(
        default_factory=MeasurementSourceCounts
    )
    chi_square_j: float = Field(default=0.0, ge=0.0)
    degrees_of_freedom: int = Field(default=1, ge=1)
    chi_square_threshold: float = Field(default=0.0, ge=0.0)
    chi_square_passed: bool = True
    buses: tuple[BusObservabilityEntry, ...] = ()


class BadDataCandidate(GridMindModel):
    """Ranked per-measurement normalized residual candidate."""

    bus_id: str
    phase: int = Field(ge=1, le=3)
    sensor_source: MeasurementSourceName
    measured_pu: float
    estimated_pu: float
    normalized_residual: float = Field(ge=0.0)
    is_bad_data: bool = False


class PhaseImbalanceHotspot(GridMindModel):
    """One three-phase bus ranked by NEMA VUF and Fortescue V2/V1 ratio."""

    rank: int = Field(ge=1)
    bus_id: str
    vuf_pct: float = Field(ge=0.0)
    v2_v1_ratio: float = Field(ge=0.0)
    severity: Literal["NORMAL", "WARNING", "CRITICAL"] = "NORMAL"
    exceeds_warning: bool = False
    exceeds_critical: bool = False


class LoadingConstraintRecord(GridMindModel):
    """Transformer or line loading constraint evaluation."""

    element_id: str
    element_type: Literal["transformer", "line"]
    loading_pct: float = Field(ge=0.0)
    status: Literal["NORMAL", "EMERGING_CONSTRAINT", "OVERLOAD"]
    rated_value: float = Field(default=0.0, ge=0.0)
    measured_value: float = Field(default=0.0, ge=0.0)
    phase: int | None = Field(default=None, ge=1, le=3)


class ReversePowerFlowBranch(GridMindModel):
    """Branch carrying sustained active power from downstream toward source."""

    branch_name: str
    from_bus: str
    to_bus: str
    p_from_to_kw: float
    p_reverse_kw: float = Field(ge=0.0)
    downstream_voltage_pu: float
    upstream_voltage_pu: float
    local_voltage_rise_pu: float


class VoltageViolationRecord(GridMindModel):
    """One bus-phase ANSI C84.1 voltage range warning or violation."""

    bus_id: str
    phase: int = Field(ge=1, le=3)
    voltage_pu: float = Field(ge=0.0)
    ansi_status: Literal["RANGE_A_WARN", "RANGE_B_VIOLATION"]
    observability_tier: ObservabilityTier


class TopologyMismatchCandidate(GridMindModel):
    """Ranked unreported switch-state mismatch evidence."""

    switch_id: str
    from_bus: str
    to_bus: str
    assumed_state: Literal["OPEN", "CLOSED"]
    inferred_state: Literal["OPEN", "CLOSED"]
    delta_v_pu: float = Field(ge=0.0)
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: str


class TopologyCheckResult(GridMindModel):
    """Outcome of deterministic switch-state topology consistency checking."""

    topology_consistent: bool = True
    topology_candidates: tuple[TopologyMismatchCandidate, ...] = ()
    max_switch_delta_v_pu: float = Field(default=0.0, ge=0.0)
    coherent_zone_residual_ratio: float = Field(default=0.0, ge=0.0, le=1.0)

    @property
    def consistent(self) -> bool:
        return self.topology_consistent

    @property
    def candidates(self) -> tuple[TopologyMismatchCandidate, ...]:
        return self.topology_candidates


class GridConstraintAudit(GridMindModel):
    """Six-category distribution-grid visibility and constraint audit."""

    schema_version: str = "1.0.0"
    feeder_id: str = ""
    sim_step: int = Field(default=0, ge=0)
    total_voltage_violations: int = Field(default=0, ge=0)
    unmetered_voltage_violations_caught: int = Field(default=0, ge=0)
    voltage_violations: tuple[VoltageViolationRecord, ...] = ()
    top_unbalanced_buses: tuple[PhaseImbalanceHotspot, ...] = ()
    phase_imbalance_hotspots: tuple[PhaseImbalanceHotspot, ...] = ()
    emerging_constraints: tuple[LoadingConstraintRecord, ...] = ()
    reverse_power_flow_branches: tuple[ReversePowerFlowBranch, ...] = ()
    bad_data_candidates: tuple[BadDataCandidate, ...] = ()
    topology_consistent: bool = True
    topology_candidates: tuple[TopologyMismatchCandidate, ...] = ()
    max_loading_pct: float = Field(default=0.0, ge=0.0)
    max_vuf_pct: float = Field(default=0.0, ge=0.0)
    max_v2_v1_ratio: float = Field(default=0.0, ge=0.0)
    max_reverse_flow_kw: float = Field(default=0.0, ge=0.0)
    max_lnr: float = Field(default=0.0, ge=0.0)
    lnr_exceed_count: int = Field(default=0, ge=0)
    chi_square_j: float = Field(default=0.0, ge=0.0)
    chi_square_threshold: float = Field(default=0.0, ge=0.0)
    chi_square_ratio: float = Field(default=0.0, ge=0.0)
    max_switch_delta_v_pu: float = Field(default=0.0, ge=0.0)
    coherent_zone_residual_ratio: float = Field(
        default=0.0, ge=0.0, le=1.0
    )
    direct_observability_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    unmetered_violation_count: int = Field(default=0, ge=0)
    feature_vector: tuple[float, ...] = ()


class GridAnomalyClassification(GridMindModel):
    """7th ONNX plugin classification with deterministic guardrail metadata."""

    plugin_id: Literal["grid_anomaly_detector"] = "grid_anomaly_detector"
    mode: GridAnomalyMode = "NORMAL_STATE"
    class_index: int = Field(default=0, ge=0, le=4)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    class_probabilities: dict[str, float] = Field(default_factory=dict)
    guardrail_applied: bool = False
    raw_mode: GridAnomalyMode | None = None
    latency_ms: float = Field(default=0.0, ge=0.0)
