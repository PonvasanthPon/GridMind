"""Contract 1 - ``TelemetryFrame``: one synchronized virtual-sensor observation.

A frame is emitted once per simulation step by the virtual sensor layer and is
deliberately *sparse* and *noisy*: unobserved buses carry an empty
``phase_voltages_pu`` map so that downstream state estimation genuinely has to
reconstruct blind spots.
"""

from enum import StrEnum

from pydantic import Field, field_validator

from gridmind.schemas.common import GridMindModel, PhaseVoltages, UtcDatetime


class SensorQualityFlag(StrEnum):
    """Quality annotation attached to every virtual sensor reading."""

    OK = "OK"
    NOISY = "NOISY"
    DRIFTED = "DRIFTED"
    DELAYED = "DELAYED"
    MISSING = "MISSING"
    BAD_DATA = "BAD_DATA"


class BusVoltageMeasurement(GridMindModel):
    """Per-bus three-phase voltage observation (possibly masked)."""

    bus_id: str
    phase_voltages_pu: PhaseVoltages = Field(default_factory=dict)
    phase_angles_deg: PhaseVoltages | None = None
    observed: bool = True
    quality: SensorQualityFlag = SensorQualityFlag.OK
    measurement_delay_ms: float = Field(default=0.0, ge=0.0)

    @field_validator("phase_voltages_pu")
    @classmethod
    def _check_non_negative(cls, value: PhaseVoltages) -> PhaseVoltages:
        negative = {phase: magnitude for phase, magnitude in value.items() if magnitude < 0.0}
        if negative:
            raise ValueError(f"phase magnitudes must be >= 0.0; got {negative}")
        return value


class TransformerSensorReading(GridMindModel):
    """Electrical + thermal observation for one transformer asset."""

    asset_id: str
    load_kva: float = Field(ge=0.0)
    rated_kva: float = Field(gt=0.0)
    load_factor_k: float = Field(ge=0.0)
    phase_currents_a: list[float]
    phase_unbalance_pct: float = Field(ge=0.0)
    neg_seq_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    neutral_current_a: float = Field(default=0.0, ge=0.0)
    ambient_temp_c: float
    top_oil_temp_c: float
    hot_spot_temp_c: float
    aging_factor_faa: float = Field(ge=0.0)
    quality: SensorQualityFlag = SensorQualityFlag.OK

    @field_validator("phase_currents_a")
    @classmethod
    def _check_currents(cls, value: list[float]) -> list[float]:
        negative = [current for current in value if current < 0.0]
        if negative:
            raise ValueError(f"phase currents must be >= 0.0 A; got {negative}")
        return value


class SmartMeterReading(GridMindModel):
    """AMI energy reading for one metered load.

    ``true_interval_kwh`` is the un-corrupted ground truth.  It is populated only
    by benchmark/evaluation harnesses and is optional during live inference.
    ``billed_interval_kwh`` is optional billing-system energy (when absent the
    metered interval is treated as billed for commercial-gap accounting).
    """

    meter_id: str
    bus_id: str
    interval_kwh: float = Field(ge=0.0)
    true_interval_kwh: float | None = Field(default=None, ge=0.0)
    billed_interval_kwh: float | None = Field(default=None, ge=0.0)
    observed: bool = True
    quality: SensorQualityFlag = SensorQualityFlag.OK


class TelemetryFrame(GridMindModel):
    """Versioned envelope carrying every sensor reading for one simulation step."""

    schema_version: str = "1.0.0"
    frame_id: str
    timestamp_utc: UtcDatetime
    sim_step: int = Field(ge=0)
    dt_seconds: float = Field(gt=0.0)
    feeder_id: str
    substation_p_kw: float
    substation_q_kvar: float
    technical_losses_kw: float = Field(ge=0.0)
    bus_measurements: dict[str, BusVoltageMeasurement]
    branch_currents_a: dict[str, list[float]]
    transformers: dict[str, TransformerSensorReading]
    smart_meters: dict[str, SmartMeterReading]
    pv_outputs_kw: dict[str, float]
    bess_soc_pct: dict[str, float]
    bess_power_kw: dict[str, float]
    switch_states: dict[str, bool]
    ambient_temp_c: float
    wind_speed_ms: float = Field(default=0.0, ge=0.0)
    wind_outputs_kw: dict[str, float] = Field(default_factory=dict)
    sensor_observability_pct: float = Field(ge=0.0, le=100.0)
    metadata: dict[str, str | int | float | bool] = Field(default_factory=dict)

    @field_validator("bess_soc_pct")
    @classmethod
    def _check_soc(cls, value: dict[str, float]) -> dict[str, float]:
        invalid = {name: soc for name, soc in value.items() if not 0.0 <= soc <= 100.0}
        if invalid:
            raise ValueError(f"BESS state of charge must lie in [0, 100] %; got {invalid}")
        return value

    @field_validator("branch_currents_a")
    @classmethod
    def _check_branch_currents(cls, value: dict[str, list[float]]) -> dict[str, list[float]]:
        for name, currents in value.items():
            if any(current < 0.0 for current in currents):
                raise ValueError(f"branch '{name}' has negative phase current")
        return value
