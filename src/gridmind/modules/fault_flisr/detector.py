"""Module 2A - three-phase short-circuit fault detector and FLISR configuration.

The detector compares a :class:`~gridmind.schemas.telemetry.TelemetryFrame`
against baseline branch currents and voltage thresholds:

* **Raw observed bus voltages always win** over the WLS estimate when a bus is
  directly instrumented, so Laplacian smoothing in Module 4 can never mask a
  localised fault sag;
* buses without a live sensor fall back to
  :class:`~gridmind.schemas.events.StateEstimateResult` estimated voltages.

Fault classification looks at the deepest-sag bus and counts the phases that are
below the sag threshold (or within ``phase_sag_window_pu`` of the minimum):
1 sagged phase -> ``SLG``, 2 -> ``LL``, 3 -> ``THREE_PHASE``.
"""

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from gridmind.schemas import (
    FaultType,
    GridMindModel,
    StateEstimateResult,
    TelemetryFrame,
)
from gridmind.simulation.opendss_engine import PowerFlowSnapshot


class FaultDetectionConfig(BaseModel):
    """Fault detection thresholds (``fault_detection`` block of flisr.yaml)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    voltage_sag_threshold_pu: float = Field(default=0.70, gt=0.0, lt=1.0)
    current_surge_ratio: float = Field(default=2.2, gt=0.0)
    min_sagged_buses: int = Field(default=1, ge=1)
    voltage_depression_pu: float = Field(default=0.90, gt=0.0, lt=1.0)
    phase_sag_window_pu: float = Field(default=0.15, ge=0.0)


class PowerFlowLimitsConfig(BaseModel):
    """Emergency voltage and transformer loading limits for restoration checks."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    v_min_pu: float = Field(default=0.90, gt=0.0)
    v_max_pu: float = Field(default=1.10, gt=0.0)
    max_loading_pct: float = Field(default=120.0, gt=0.0)

    def model_post_init(self, __context: object) -> None:
        if self.v_max_pu <= self.v_min_pu:
            raise ValueError("v_max_pu must be greater than v_min_pu")


class LoadPriorityConfig(BaseModel):
    """Priority weights used by the restoration objective."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    default_weight: float = Field(default=1.0, ge=0.0)
    bus_weights: dict[str, float] = Field(default_factory=dict)

    @field_validator("bus_weights")
    @classmethod
    def _check_weights(cls, value: dict[str, float]) -> dict[str, float]:
        negative = {bus: weight for bus, weight in value.items() if weight < 0.0}
        if negative:
            raise ValueError(f"bus priority weights must be non-negative: {negative}")
        return {bus.lower(): weight for bus, weight in value.items()}

    def weight_for(self, bus: str) -> float:
        return self.bus_weights.get(bus.lower(), self.default_weight)


class CustomerImpactConfig(BaseModel):
    """Deterministic customer census, critical buses and modeled SAIDI inputs."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    customers_per_10kw: float = Field(default=1.0, gt=0.0)
    min_customers_per_active_load_bus: int = Field(default=1, ge=1)
    commercial_load_threshold_kw: float = Field(default=100.0, ge=0.0)
    critical_bus_ids: list[str] = Field(default_factory=list)
    manual_restoration_assumed_min: float = Field(default=90.0, ge=0.0)
    flisr_switching_assumed_min: float = Field(default=5.0, ge=0.0)

    @field_validator("critical_bus_ids")
    @classmethod
    def _normalise_critical_buses(cls, value: list[str]) -> list[str]:
        cleaned = [bus.strip().lower() for bus in value if bus.strip()]
        if len(cleaned) != len(set(cleaned)):
            raise ValueError("critical_bus_ids must not contain duplicates")
        return cleaned

    @model_validator(mode="after")
    def _check_assumptions(self) -> "CustomerImpactConfig":
        if self.manual_restoration_assumed_min < self.flisr_switching_assumed_min:
            raise ValueError(
                "manual_restoration_assumed_min must be >= flisr_switching_assumed_min"
            )
        return self


class FaultLocalizationConfig(BaseModel):
    """Probable faulted line-segment ranking settings."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    top_candidates: int = Field(default=3, ge=1, le=10)


class TieSwitchConfig(BaseModel):
    """Declaration of an in-memory normally-open tie line (see flisr.yaml)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    bus1: str
    bus2: str
    phases: int = Field(default=3, ge=1, le=3)
    r_ohm: float = Field(default=1e-3, ge=0.0)
    x_ohm: float = Field(default=1e-3, ge=0.0)


class FlisrConfig(BaseModel):
    """Top-level Module 2 configuration (``configs/flisr.yaml``)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    fault_detection: FaultDetectionConfig = Field(default_factory=FaultDetectionConfig)
    powerflow_limits: PowerFlowLimitsConfig = Field(default_factory=PowerFlowLimitsConfig)
    load_priority: LoadPriorityConfig = Field(default_factory=LoadPriorityConfig)
    switch_penalty_kw: float = Field(default=1.0, ge=0.0)
    tie_switches: list[TieSwitchConfig] = Field(default_factory=list)
    customer_impact: CustomerImpactConfig = Field(default_factory=CustomerImpactConfig)
    fault_localization: FaultLocalizationConfig = Field(
        default_factory=FaultLocalizationConfig
    )


def load_flisr_config(config_path: str | Path) -> FlisrConfig:
    """Load and validate ``configs/flisr.yaml``."""
    path = Path(config_path)
    if not path.is_file():
        raise FileNotFoundError(f"FLISR configuration not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    if not isinstance(raw, dict):
        raise ValueError(f"FLISR configuration must be a mapping: {path}")
    return FlisrConfig.model_validate(raw)


class FaultDetectionResult(GridMindModel):
    """Outcome of one fault-detection pass: type, location evidence and severity.

    ``surged_branches`` maps every branch whose current ratio reached the surge
    threshold to that ratio.  A low-impedance fault collapses the faulted phase
    voltage almost uniformly across the phase, so the *path* of surged branches
    (deepest one farthest from the source) is what actually localises the
    faulted switch-bounded zone.
    """

    fault_detected: bool
    fault_type: FaultType
    candidate_fault_buses: list[str]
    min_voltage_pu: float
    max_current_ratio: float
    sagged_phases: list[int]
    surged_branches: dict[str, float] = Field(default_factory=dict)
    onnx_fault_confidence: float | None = Field(default=None, ge=0.0, le=1.0)


class FaultDetector:
    """Threshold-based three-phase short-circuit detector."""

    def __init__(self, config: FlisrConfig, base_snapshot: PowerFlowSnapshot) -> None:
        self._config = config.fault_detection
        self._base_currents: dict[str, float] = {
            name: (max(currents) if currents else 0.0)
            for name, currents in base_snapshot.branch_currents_a.items()
        }

    @property
    def config(self) -> FaultDetectionConfig:
        return self._config

    def _voltage_map(
        self, frame: TelemetryFrame, state_estimate: StateEstimateResult | None
    ) -> dict[str, dict[int, float]]:
        voltages: dict[str, dict[int, float]] = {}
        if state_estimate is not None:
            for bus, phases in state_estimate.estimated_voltages_pu.items():
                voltages[bus.lower()] = {int(p): float(v) for p, v in phases.items()}
        # Raw observed measurements take precedence over the smoothed estimate.
        for bus, measurement in frame.bus_measurements.items():
            if measurement.observed and measurement.phase_voltages_pu:
                voltages[bus.lower()] = {
                    int(p): float(v) for p, v in measurement.phase_voltages_pu.items()
                }
        return voltages

    def _branch_ratios(self, frame: TelemetryFrame) -> dict[str, float]:
        ratios: dict[str, float] = {}
        for branch, currents in frame.branch_currents_a.items():
            baseline = self._base_currents.get(branch)
            if baseline is None or not currents:
                continue
            ratios[branch] = max(currents) / max(baseline, 1e-6)
        return ratios

    def detect(
        self,
        frame: TelemetryFrame,
        state_estimate: StateEstimateResult | None = None,
    ) -> FaultDetectionResult:
        """Detect and classify a short-circuit fault from one telemetry frame."""
        voltages = self._voltage_map(frame, state_estimate)
        branch_ratios = self._branch_ratios(frame)
        max_ratio = max((1.0, *branch_ratios.values()))
        if not voltages:
            return FaultDetectionResult(
                fault_detected=False,
                fault_type=FaultType.NONE,
                candidate_fault_buses=[],
                min_voltage_pu=1.0,
                max_current_ratio=float(max_ratio),
                sagged_phases=[],
            )

        per_bus_min = {bus: min(phases.values()) for bus, phases in voltages.items()}
        min_voltage = min(per_bus_min.values())

        sagged_buses = sorted(
            (
                bus
                for bus, magnitude in per_bus_min.items()
                if magnitude < self._config.voltage_sag_threshold_pu
            ),
            key=lambda bus: (per_bus_min[bus], bus),
        )
        voltage_sag = len(sagged_buses) >= self._config.min_sagged_buses
        current_surge = (
            max_ratio >= self._config.current_surge_ratio
            and min_voltage < self._config.voltage_depression_pu
        )
        fault_detected = voltage_sag or current_surge

        if not fault_detected:
            return FaultDetectionResult(
                fault_detected=False,
                fault_type=FaultType.NONE,
                candidate_fault_buses=[],
                min_voltage_pu=float(min_voltage),
                max_current_ratio=float(max_ratio),
                sagged_phases=[],
            )

        fault_bus = (
            sagged_buses[0]
            if sagged_buses
            else min(per_bus_min, key=lambda bus: per_bus_min[bus])
        )
        phases = voltages[fault_bus]
        deepest = min(phases.values())
        sagged_phases = sorted(
            phase
            for phase, magnitude in phases.items()
            if magnitude < self._config.voltage_sag_threshold_pu
            or magnitude <= deepest + self._config.phase_sag_window_pu
        )
        if len(sagged_phases) >= 3:
            fault_type = FaultType.THREE_PHASE
        elif len(sagged_phases) == 2:
            fault_type = FaultType.LL
        else:
            fault_type = FaultType.SLG

        candidates = sagged_buses if sagged_buses else [fault_bus]
        surged = {
            branch: float(ratio)
            for branch, ratio in branch_ratios.items()
            if ratio >= self._config.current_surge_ratio
        }
        return FaultDetectionResult(
            fault_detected=True,
            fault_type=fault_type,
            candidate_fault_buses=candidates,
            min_voltage_pu=float(min_voltage),
            max_current_ratio=float(max_ratio),
            sagged_phases=sagged_phases,
            surged_branches=surged,
        )
