"""Module 3 microgrid physics, flexible-load and abnormal-condition models.

Pure software-only physics helpers for GRIDMIND's renewable microgrid EMS:

* an IEC-style cubic wind-turbine power curve (rated 200 kW, cut-in 3 m/s,
  rated 12 m/s, cut-out 25 m/s);
* deterministic 15-minute wind-speed profiles complementary to daytime solar;
* typed flexible-load scheduling models (EV depot and HVAC thermal shifting);
* a deterministic, physics-grounded microgrid abnormal-condition classifier.

Nothing in this module injects hardware commands directly; runtime OpenDSS
injection is performed by :class:`~gridmind.simulation.opendss_engine.OpenDSSEngine`
through in-memory generator commands when microgrid wind mode is enabled.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

import numpy as np
from pydantic import Field, field_validator

from gridmind.schemas.common import GridMindModel, UtcDatetime

Array = np.ndarray[Any, Any]

WIND_RATED_KW = 200.0
WIND_CUT_IN_MS = 3.0
WIND_RATED_MS = 12.0
WIND_CUT_OUT_MS = 25.0


def wind_turbine_power_kw(
    wind_speed_ms: float,
    *,
    rated_kw: float = WIND_RATED_KW,
    cut_in_ms: float = WIND_CUT_IN_MS,
    rated_ms: float = WIND_RATED_MS,
    cut_out_ms: float = WIND_CUT_OUT_MS,
    air_density_ratio: float = 1.0,
) -> float:
    """Return turbine active power (kW) for one wind speed (m/s).

    The cubic ramp between cut-in and rated speed is

    ``P(v) = P_rated * (v^3 - v_ci^3) / (v_r^3 - v_ci^3)``

    scaled by ``air_density_ratio`` (default 1.0) and clipped to
    ``[0, P_rated]``.  Output is exactly zero below cut-in and at/above cut-out.
    """
    if rated_kw <= 0.0:
        raise ValueError("rated_kw must be positive")
    if not 0.0 < cut_in_ms < rated_ms < cut_out_ms:
        raise ValueError("wind curve speeds must satisfy 0 < cut_in < rated < cut_out")
    if air_density_ratio <= 0.0:
        raise ValueError("air_density_ratio must be positive")
    speed = float(wind_speed_ms)
    if not math.isfinite(speed):
        return 0.0
    if speed < cut_in_ms or speed >= cut_out_ms:
        return 0.0
    if speed >= rated_ms:
        power = rated_kw * air_density_ratio
    else:
        numerator = speed**3 - cut_in_ms**3
        denominator = rated_ms**3 - cut_in_ms**3
        power = rated_kw * air_density_ratio * numerator / denominator
    return float(min(rated_kw, max(0.0, power)))


def wind_turbine_power_curve_kw(
    wind_speeds_ms: Array,
    *,
    rated_kw: float = WIND_RATED_KW,
    cut_in_ms: float = WIND_CUT_IN_MS,
    rated_ms: float = WIND_RATED_MS,
    cut_out_ms: float = WIND_CUT_OUT_MS,
    air_density_ratio: float = 1.0,
) -> Array:
    """Vectorised version of :func:`wind_turbine_power_kw`."""
    speeds = np.asarray(wind_speeds_ms, dtype=np.float64)
    if rated_kw <= 0.0:
        raise ValueError("rated_kw must be positive")
    if not 0.0 < cut_in_ms < rated_ms < cut_out_ms:
        raise ValueError("wind curve speeds must satisfy 0 < cut_in < rated < cut_out")
    if air_density_ratio <= 0.0:
        raise ValueError("air_density_ratio must be positive")
    below = (speeds < cut_in_ms) | (speeds >= cut_out_ms) | ~np.isfinite(speeds)
    cubic = (
        rated_kw
        * air_density_ratio
        * (speeds**3 - cut_in_ms**3)
        / (rated_ms**3 - cut_in_ms**3)
    )
    rated = np.full_like(speeds, rated_kw * air_density_ratio, dtype=np.float64)
    curve = np.where(speeds >= rated_ms, rated, cubic)
    curve = np.clip(curve, 0.0, rated_kw)
    return np.where(below, 0.0, curve)


def generate_wind_speed_profile(
    steps: int,
    *,
    seed: int = 20260401,
    step_minutes: float = 15.0,
    start_hour: float = 0.0,
    base_speed_ms: float = 7.8,
    diurnal_amplitude_ms: float = 2.4,
    synoptic_amplitude_ms: float = 1.8,
    noise_std_ms: float = 0.30,
    gust_window: tuple[int, int, float] | None = None,
    gust_scale: float = 0.35,
) -> Array:
    """Deterministic wind-speed profile (m/s) complementary to daytime PV.

    Wind peaks in the evening/night (around 21:00 local phase of the profile)
    and carries a slow multi-day synoptic modulation plus an AR(1) fluctuation.
    An optional ``gust_window = (start_step, end_step, scale)`` can inject a
    deterministic lull/ramp shock for abnormal-condition testing.
    """
    if steps <= 0:
        return np.zeros(0, dtype=np.float64)
    if step_minutes <= 0.0:
        raise ValueError("step_minutes must be positive")
    rng = np.random.Generator(np.random.PCG64(seed))
    count = int(steps)
    t = np.arange(count, dtype=np.float64)
    hour = (start_hour + t * step_minutes / 60.0) % 24.0
    day = t * step_minutes / (60.0 * 24.0)
    # Evening/night wind maximum (complementary to midday solar PV).
    diurnal = diurnal_amplitude_ms * np.cos(2.0 * np.pi * (hour - 21.0) / 24.0)
    synoptic = synoptic_amplitude_ms * np.sin(
        2.0 * np.pi * day / 2.7 + 0.9
    )
    rho, sigma = 0.86, max(0.0, float(noise_std_ms))
    noise = np.zeros(count, dtype=np.float64)
    if count > 1 and sigma > 0.0:
        draws = rng.normal(0.0, 1.0, count)
        innov = sigma * math.sqrt(1.0 - rho * rho)
        for index in range(1, count):
            noise[index] = rho * noise[index - 1] + innov * draws[index]
    speed = np.maximum(0.0, base_speed_ms + diurnal + synoptic + noise)
    if gust_window is not None:
        start, end, scale = gust_window
        if 0 <= start < end <= count:
            speed[start:end] *= max(0.0, float(scale))
    return speed.astype(np.float64)


def generate_wind_kw_profile(
    steps: int,
    *,
    seed: int = 20260401,
    step_minutes: float = 15.0,
    start_hour: float = 0.0,
    base_speed_ms: float = 7.8,
    diurnal_amplitude_ms: float = 2.4,
    synoptic_amplitude_ms: float = 1.8,
    noise_std_ms: float = 0.30,
    gust_window: tuple[int, int, float] | None = None,
    gust_scale: float = 0.35,
    rated_kw: float = WIND_RATED_KW,
    air_density_ratio: float = 1.0,
) -> Array:
    """Deterministic wind turbine output (kW) from the cubic power curve."""
    speeds = generate_wind_speed_profile(
        steps,
        seed=seed,
        step_minutes=step_minutes,
        start_hour=start_hour,
        base_speed_ms=base_speed_ms,
        diurnal_amplitude_ms=diurnal_amplitude_ms,
        synoptic_amplitude_ms=synoptic_amplitude_ms,
        noise_std_ms=noise_std_ms,
        gust_window=gust_window,
        gust_scale=gust_scale,
    )
    return wind_turbine_power_curve_kw(
        speeds, rated_kw=rated_kw, air_density_ratio=air_density_ratio
    )


# --------------------------------------------------------------------------- #
# Flexible controllable loads
# --------------------------------------------------------------------------- #
class FlexibleLoadSpec(GridMindModel):
    """One controllable microgrid load with a hard energy-delivery obligation."""

    load_id: str = Field(min_length=1)
    p_min_kw: float = Field(default=0.0, ge=0.0)
    p_max_kw: float = Field(gt=0.0)
    required_energy_kwh: float = Field(gt=0.0)
    baseline_kw: float = Field(ge=0.0)
    window_hours: float = Field(default=24.0, gt=0.0)
    allowable_window: str = "00:00-24:00"

    @field_validator("allowable_window")
    @classmethod
    def _check_window_label(cls, value: str) -> str:
        if "-" not in value:
            raise ValueError("allowable_window must look like 'HH:MM-HH:MM'")
        return value

    def model_post_init(self, __context: object) -> None:
        if not self.p_min_kw <= self.p_max_kw:
            raise ValueError("p_min_kw must not exceed p_max_kw")
        if self.required_energy_kwh > self.p_max_kw * self.window_hours:
            raise ValueError(
                "required_energy_kwh exceeds the maximum deliverable energy "
                f"({self.p_max_kw * self.window_hours:.1f} kWh)"
            )
        if self.required_energy_kwh < self.p_min_kw * self.window_hours:
            raise ValueError(
                "required_energy_kwh is below the minimum mandatory energy "
                f"({self.p_min_kw * self.window_hours:.1f} kWh)"
            )

    def required_energy_for_horizon_kwh(self, horizon_hours: float) -> float:
        """Proportional energy obligation across a rolling scheduling horizon."""
        if horizon_hours <= 0.0:
            raise ValueError("horizon_hours must be positive")
        return float(self.required_energy_kwh * horizon_hours / self.window_hours)


class FlexibleLoadSchedule(GridMindModel):
    """Scheduled vs. unscheduled baseline trajectory of one flexible load."""

    load_id: str
    baseline_kw: tuple[float, ...]
    scheduled_kw: tuple[float, ...]
    shifted_kw: tuple[float, ...]
    required_energy_kwh: float = Field(ge=0.0)
    delivered_energy_kwh: float = Field(ge=0.0)
    energy_obligation_met: bool


def default_flexible_load_specs() -> tuple[FlexibleLoadSpec, FlexibleLoadSpec]:
    """Canonical industrial/campus flexible loads for the edge microgrid."""
    return (
        FlexibleLoadSpec(
            load_id="ev_fleet_depot",
            p_min_kw=0.0,
            p_max_kw=120.0,
            required_energy_kwh=360.0,
            baseline_kw=15.0,
            window_hours=24.0,
            allowable_window="00:00-24:00",
        ),
        FlexibleLoadSpec(
            load_id="hvac_thermal_shift",
            p_min_kw=15.0,
            p_max_kw=90.0,
            required_energy_kwh=840.0,
            baseline_kw=35.0,
            window_hours=24.0,
            allowable_window="00:00-24:00",
        ),
    )


# --------------------------------------------------------------------------- #
# Abnormal microgrid operating condition detection
# --------------------------------------------------------------------------- #
class MicrogridOperatingCondition(StrEnum):
    """Structured abnormal-condition taxonomy for Module 3."""

    NORMAL_GRID_CONNECTED = "NORMAL_GRID_CONNECTED"
    AUTONOMOUS_OFFLINE_MODE = "AUTONOMOUS_OFFLINE_MODE"
    RENEWABLE_UNDERPERFORMANCE = "RENEWABLE_UNDERPERFORMANCE"
    EXCESSIVE_BATTERY_CYCLING = "EXCESSIVE_BATTERY_CYCLING"
    VOLTAGE_EXCURSION_RISK = "VOLTAGE_EXCURSION_RISK"
    CURTAILMENT_PRESSURE = "CURTAILMENT_PRESSURE"


class MicrogridAnomalyEvent(GridMindModel):
    """One deterministic microgrid operating-condition finding + operator action."""

    condition: MicrogridOperatingCondition
    sim_step: int = Field(default=0, ge=0)
    timestamp_utc: UtcDatetime | None = None
    active: bool = True
    severity: Literal["INFO", "WARNING", "HIGH", "CRITICAL"] = "WARNING"
    message: str
    recommendation: str
    metrics: dict[str, float] = Field(default_factory=dict)


class MicrogridOperatingObservation(GridMindModel):
    """Inputs to one operating-condition classification pass."""

    timestamp_utc: UtcDatetime | None = None
    sim_step: int = Field(default=0, ge=0)
    cloud_connected: bool = True
    renewable_forecast_kw: float = Field(default=0.0, ge=0.0)
    renewable_actual_kw: float = Field(default=0.0, ge=0.0)
    efc_per_day_2h: float = Field(default=0.0, ge=0.0)
    mode_reversals_2h: int = Field(default=0, ge=0)
    voltage_max_pu: float = 1.0
    voltage_min_pu: float = 1.0
    renewable_available_kw: float = Field(default=0.0, ge=0.0)
    load_kw: float = Field(default=0.0, ge=0.0)
    bess_soc_pct: float = Field(default=50.0, ge=0.0, le=100.0)
    soc_max_pct: float = Field(default=90.0, ge=0.0, le=100.0)
    bess_charge_headroom_kw: float = Field(default=0.0, ge=0.0)
    curtailment_kw: float = Field(default=0.0, ge=0.0)


_RECOMMENDATIONS: dict[MicrogridOperatingCondition, str] = {
    MicrogridOperatingCondition.AUTONOMOUS_OFFLINE_MODE: (
        "Continue local ONNX forecasting and HiGHS MILP dispatch with zero cloud "
        "calls; enforce the offline SoC reserve and queue Ecrio advisories in the "
        "SQLite WAL outbox until WAN connectivity returns."
    ),
    MicrogridOperatingCondition.RENEWABLE_UNDERPERFORMANCE: (
        "Inspect PV inverter strings, turbine pitch/braking and cloud/icing "
        "conditions; keep BESS reserve and shift flexible EV/HVAC load to "
        "verified generation hours."
    ),
    MicrogridOperatingCondition.EXCESSIVE_BATTERY_CYCLING: (
        "Raise the throughput degradation penalty, enforce a charge/discharge "
        "deadband and block micro-cycling to protect battery cycle life."
    ),
    MicrogridOperatingCondition.VOLTAGE_EXCURSION_RISK: (
        "Hold Volt-VAR reactive absorption/injection, verify regulator tap "
        "positions and cap reverse export until voltage returns inside band."
    ),
    MicrogridOperatingCondition.CURTAILMENT_PRESSURE: (
        "Shift flexible EV-delta and HVAC pre-cooling into the renewable surplus "
        "window, curtail only unavoidable excess and hold BESS at safe ceiling."
    ),
    MicrogridOperatingCondition.NORMAL_GRID_CONNECTED: (
        "No abnormal microgrid condition; maintain ToU-aware battery dispatch, "
        "flexible-load shifting and renewable self-consumption."
    ),
}


class MicrogridConditionClassifier:
    """Deterministic abnormal-condition detector with rolling streak state."""

    def __init__(
        self,
        *,
        underperformance_fraction: float = 0.25,
        underperformance_min_forecast_kw: float = 40.0,
        underperformance_consecutive_steps: int = 2,
        excessive_efc_per_day_2h: float = 2.5,
        excessive_reversals_2h: int = 3,
        voltage_max_limit_pu: float = 1.045,
        voltage_min_limit_pu: float = 0.955,
        soc_max_headroom_margin_pct: float = 2.0,
    ) -> None:
        if not 0.0 < underperformance_fraction < 1.0:
            raise ValueError("underperformance_fraction must lie in (0, 1)")
        if underperformance_consecutive_steps < 1:
            raise ValueError("underperformance_consecutive_steps must be >= 1")
        if not 0.0 < voltage_min_limit_pu < voltage_max_limit_pu:
            raise ValueError("voltage limits must satisfy min < max")
        self.underperformance_fraction = underperformance_fraction
        self.underperformance_min_forecast_kw = underperformance_min_forecast_kw
        self.underperformance_consecutive_steps = underperformance_consecutive_steps
        self.excessive_efc_per_day_2h = excessive_efc_per_day_2h
        self.excessive_reversals_2h = excessive_reversals_2h
        self.voltage_max_limit_pu = voltage_max_limit_pu
        self.voltage_min_limit_pu = voltage_min_limit_pu
        self.soc_max_headroom_margin_pct = soc_max_headroom_margin_pct
        self._underperformance_streak = 0

    @property
    def consecutive_underperformance_steps(self) -> int:
        return self._underperformance_streak

    def reset(self) -> None:
        self._underperformance_streak = 0

    def classify(
        self, observation: MicrogridOperatingObservation
    ) -> tuple[MicrogridAnomalyEvent, ...]:
        """Classify one step and return active events (NORMAL if none)."""
        events: list[MicrogridAnomalyEvent] = []
        ts = observation.timestamp_utc
        step = observation.sim_step

        if not observation.cloud_connected:
            events.append(
                MicrogridAnomalyEvent(
                    condition=MicrogridOperatingCondition.AUTONOMOUS_OFFLINE_MODE,
                    sim_step=step,
                    timestamp_utc=ts,
                    severity="HIGH",
                    message=(
                        "WAN/cloud link unavailable; local edge microgrid autonomy "
                        "is active with tightened battery SoC reserve."
                    ),
                    recommendation=_RECOMMENDATIONS[
                        MicrogridOperatingCondition.AUTONOMOUS_OFFLINE_MODE
                    ],
                    metrics={
                        "cloud_connected": 0.0,
                        "bess_soc_pct": observation.bess_soc_pct,
                    },
                )
            )

        forecast = observation.renewable_forecast_kw
        actual = observation.renewable_actual_kw
        if (
            forecast > self.underperformance_min_forecast_kw
            and actual < forecast * (1.0 - self.underperformance_fraction)
        ):
            self._underperformance_streak += 1
        else:
            self._underperformance_streak = 0
        if self._underperformance_streak >= self.underperformance_consecutive_steps:
            shortfall_pct = (
                (forecast - actual) / forecast * 100.0 if forecast > 0.0 else 0.0
            )
            events.append(
                MicrogridAnomalyEvent(
                    condition=MicrogridOperatingCondition.RENEWABLE_UNDERPERFORMANCE,
                    sim_step=step,
                    timestamp_utc=ts,
                    severity="HIGH",
                    message=(
                        f"Renewable output {actual:.1f} kW trails {forecast:.1f} kW "
                        f"forecast by {shortfall_pct:.1f}% for "
                        f"{self._underperformance_streak} consecutive steps."
                    ),
                    recommendation=_RECOMMENDATIONS[
                        MicrogridOperatingCondition.RENEWABLE_UNDERPERFORMANCE
                    ],
                    metrics={
                        "forecast_kw": forecast,
                        "actual_kw": actual,
                        "shortfall_pct": shortfall_pct,
                        "consecutive_steps": float(self._underperformance_streak),
                    },
                )
            )

        if (
            observation.efc_per_day_2h > self.excessive_efc_per_day_2h
            or observation.mode_reversals_2h >= self.excessive_reversals_2h
        ):
            events.append(
                MicrogridAnomalyEvent(
                    condition=MicrogridOperatingCondition.EXCESSIVE_BATTERY_CYCLING,
                    sim_step=step,
                    timestamp_utc=ts,
                    severity="WARNING",
                    message=(
                        f"Battery cycling rate {observation.efc_per_day_2h:.2f} EFC/day "
                        f"with {observation.mode_reversals_2h} mode reversals over 2 h."
                    ),
                    recommendation=_RECOMMENDATIONS[
                        MicrogridOperatingCondition.EXCESSIVE_BATTERY_CYCLING
                    ],
                    metrics={
                        "efc_per_day_2h": observation.efc_per_day_2h,
                        "mode_reversals_2h": float(observation.mode_reversals_2h),
                    },
                )
            )

        if (
            observation.voltage_max_pu > self.voltage_max_limit_pu
            or observation.voltage_min_pu < self.voltage_min_limit_pu
        ):
            events.append(
                MicrogridAnomalyEvent(
                    condition=MicrogridOperatingCondition.VOLTAGE_EXCURSION_RISK,
                    sim_step=step,
                    timestamp_utc=ts,
                    severity="HIGH",
                    message=(
                        f"Feeder voltage band [{observation.voltage_min_pu:.4f}, "
                        f"{observation.voltage_max_pu:.4f}] p.u. breaches limits "
                        f"[{self.voltage_min_limit_pu:.3f}, "
                        f"{self.voltage_max_limit_pu:.3f}] p.u."
                    ),
                    recommendation=_RECOMMENDATIONS[
                        MicrogridOperatingCondition.VOLTAGE_EXCURSION_RISK
                    ],
                    metrics={
                        "voltage_min_pu": observation.voltage_min_pu,
                        "voltage_max_pu": observation.voltage_max_pu,
                    },
                )
            )

        soc_near_max = (
            observation.bess_soc_pct
            >= observation.soc_max_pct - self.soc_max_headroom_margin_pct
        )
        surplus_kw = observation.renewable_available_kw - observation.load_kw
        if soc_near_max and (
            (surplus_kw > observation.bess_charge_headroom_kw and surplus_kw > 0.0)
            or observation.curtailment_kw > 0.0
        ):
            events.append(
                MicrogridAnomalyEvent(
                    condition=MicrogridOperatingCondition.CURTAILMENT_PRESSURE,
                    sim_step=step,
                    timestamp_utc=ts,
                    severity="WARNING",
                    message=(
                        f"Renewable surplus {max(0.0, surplus_kw):.1f} kW exceeds "
                        f"BESS charge headroom {observation.bess_charge_headroom_kw:.1f} kW "
                        f"at SoC {observation.bess_soc_pct:.1f}%."
                    ),
                    recommendation=_RECOMMENDATIONS[
                        MicrogridOperatingCondition.CURTAILMENT_PRESSURE
                    ],
                    metrics={
                        "surplus_kw": max(0.0, surplus_kw),
                        "charge_headroom_kw": observation.bess_charge_headroom_kw,
                        "bess_soc_pct": observation.bess_soc_pct,
                    },
                )
            )

        if not events:
            events.append(
                MicrogridAnomalyEvent(
                    condition=MicrogridOperatingCondition.NORMAL_GRID_CONNECTED,
                    sim_step=step,
                    timestamp_utc=ts,
                    severity="INFO",
                    message="Microgrid operating within nominal grid-connected bounds.",
                    recommendation=_RECOMMENDATIONS[
                        MicrogridOperatingCondition.NORMAL_GRID_CONNECTED
                    ],
                    metrics={
                        "renewable_actual_kw": actual,
                        "load_kw": observation.load_kw,
                    },
                )
            )
        return tuple(events)

    @staticmethod
    def primary_condition(
        events: tuple[MicrogridAnomalyEvent, ...],
    ) -> MicrogridOperatingCondition:
        """Return the highest-priority active condition from a classify result."""
        priority = {
            MicrogridOperatingCondition.AUTONOMOUS_OFFLINE_MODE: 0,
            MicrogridOperatingCondition.VOLTAGE_EXCURSION_RISK: 1,
            MicrogridOperatingCondition.RENEWABLE_UNDERPERFORMANCE: 2,
            MicrogridOperatingCondition.CURTAILMENT_PRESSURE: 3,
            MicrogridOperatingCondition.EXCESSIVE_BATTERY_CYCLING: 4,
            MicrogridOperatingCondition.NORMAL_GRID_CONNECTED: 5,
        }
        if not events:
            return MicrogridOperatingCondition.NORMAL_GRID_CONNECTED
        return min(events, key=lambda item: priority[item.condition]).condition


# --------------------------------------------------------------------------- #
# Battery cycle / degradation accounting helpers
# --------------------------------------------------------------------------- #
def step_throughput_kwh(
    charge_kw: float, discharge_kw: float, step_hours: float
) -> float:
    """Battery energy throughput (kWh) for one step."""
    if step_hours <= 0.0:
        raise ValueError("step_hours must be positive")
    return float((max(0.0, charge_kw) + max(0.0, discharge_kw)) * step_hours)


def equivalent_full_cycles(
    throughput_kwh: float, nominal_energy_kwh: float
) -> float:
    """Cumulative Equivalent Full Cycles from energy throughput."""
    if nominal_energy_kwh <= 0.0:
        raise ValueError("nominal_energy_kwh must be positive")
    return float(max(0.0, throughput_kwh) / (2.0 * nominal_energy_kwh))


def utc_now_or(value: UtcDatetime | None) -> datetime:
    return value if value is not None else datetime.now(UTC)
