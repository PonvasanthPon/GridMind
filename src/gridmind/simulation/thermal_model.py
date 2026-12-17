"""IEEE Std C57.91-2011 Clause 7 coupled electro-thermal transformer model.

Continuous-time state (per transformer)::

    dTheta_to,U(K) = dTheta_to,R * ((K^2 * R + 1) / (R + 1))^n
    tau_to * d(theta_to)/dt = -(theta_to - theta_a) + dTheta_to,U(K) / eta_cool
    dTheta_H,U(K)  = dTheta_H,R * K^(2m)
    tau_w  * d(dTheta_H)/dt = dTheta_H,U(K) - dTheta_H
    theta_H(t)     = theta_to(t) + dTheta_H(t)

``K`` is the per-unit load factor taken from an OpenDSS
:class:`~gridmind.simulation.opendss_engine.PowerFlowSnapshot` and is held
constant across a simulation step, as is the ambient temperature.

Integration uses 4th-order Runge-Kutta with internal sub-stepping capped by
``max_substep_s`` (default 30 s) so that 15-minute outer steps stay stable
against the 5-minute winding time constant.

Aging telemetry (``F_AA``, ``F_EQA``, cumulative equivalent aging hours) is
**instantaneous thermal-stress telemetry**.  It is deliberately *not* a
multi-year remaining-useful-life forecast.
"""

import math
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, field_validator

from gridmind.simulation.opendss_engine import PowerFlowSnapshot

NORMAL_INSULATION_LIFE_HOURS = 180_000.0


class ThermalRegime(StrEnum):
    """IEEE C57.91 thermal operating regime."""

    NORMAL = "NORMAL"
    PLANNED_OVERLOAD = "PLANNED_OVERLOAD"
    LONG_TIME_EMERGENCY = "LONG_TIME_EMERGENCY"
    SHORT_TIME_EMERGENCY = "SHORT_TIME_EMERGENCY"


class C5791Config(BaseModel):
    """Nameplate constants and solver settings for the Clause 7 model."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    rated_top_oil_rise_c: float = 55.0
    rated_hotspot_grad_c: float = 25.0
    loss_ratio_r: float = 5.0
    oil_exp_n: float = 0.8
    winding_exp_m: float = 0.8
    tau_oil_min: float = 180.0
    tau_winding_min: float = 5.0
    ref_hotspot_c: float = 110.0
    normal_life_hours: float = NORMAL_INSULATION_LIFE_HOURS
    cooling_efficiency_factor: float = 1.0
    max_substep_s: float = 30.0
    feqa_window_hours: float = 24.0
    arrhenius_constant: float = 15000.0
    kelvin_offset: float = 273.0
    normal_top_oil_limit_c: float = 105.0
    planned_top_oil_limit_c: float = 110.0
    normal_hotspot_limit_c: float = 120.0
    planned_hotspot_limit_c: float = 130.0
    long_time_emergency_hotspot_limit_c: float = 140.0
    forecast_horizon_steps: int = 8
    forecast_step_minutes: float = 15.0
    forecast_cooling_efficiency_min: float = 0.40
    phase_unbalance_watch_pct: float = 10.0
    phase_unbalance_severe_pct: float = 25.0
    health_thermal_penalty_max: float = 45.0
    health_thermal_start_c: float = 80.0
    health_thermal_full_c: float = 140.0
    health_cooling_penalty_max: float = 25.0
    health_cooling_residual_span_c: float = 15.0
    health_cooling_residual_weight: float = 0.75
    health_cooling_anomaly_weight: float = 0.25
    health_unbalance_penalty_max: float = 15.0
    health_unbalance_start_pct: float = 5.0
    health_unbalance_full_pct: float = 25.0
    health_aging_penalty_max: float = 15.0
    health_aging_feqa_reference: float = 20.0
    health_aging_lol_reference_pct: float = 0.5
    health_aging_feqa_weight: float = 0.75
    health_aging_lol_weight: float = 0.25
    health_good_min: float = 85.0
    health_fair_min: float = 70.0
    health_poor_min: float = 50.0

    @field_validator(
        "rated_top_oil_rise_c",
        "rated_hotspot_grad_c",
        "loss_ratio_r",
        "tau_oil_min",
        "tau_winding_min",
        "normal_life_hours",
        "max_substep_s",
        "feqa_window_hours",
        "arrhenius_constant",
        "forecast_step_minutes",
        "forecast_cooling_efficiency_min",
        "health_cooling_residual_span_c",
        "health_aging_feqa_reference",
        "health_aging_lol_reference_pct",
    )
    @classmethod
    def _check_positive(cls, value: float) -> float:
        if value <= 0.0:
            raise ValueError("C57.91 constants must be positive")
        return value

    @field_validator("forecast_horizon_steps")
    @classmethod
    def _check_forecast_horizon(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("forecast_horizon_steps must be positive")
        return value

    @field_validator("cooling_efficiency_factor")
    @classmethod
    def _check_cooling(cls, value: float) -> float:
        if not 0.0 < value <= 1.0:
            raise ValueError("cooling_efficiency_factor must lie in (0, 1]")
        return value

    @field_validator("forecast_cooling_efficiency_min")
    @classmethod
    def _check_forecast_cooling_min(cls, value: float) -> float:
        if not 0.0 < value <= 1.0:
            raise ValueError("forecast_cooling_efficiency_min must lie in (0, 1]")
        return value

    @field_validator(
        "phase_unbalance_watch_pct",
        "phase_unbalance_severe_pct",
        "health_thermal_penalty_max",
        "health_cooling_penalty_max",
        "health_unbalance_penalty_max",
        "health_aging_penalty_max",
        "health_unbalance_start_pct",
    )
    @classmethod
    def _check_non_negative(cls, value: float) -> float:
        if value < 0.0:
            raise ValueError("health-index and unbalance thresholds must be non-negative")
        return value

    @field_validator(
        "health_cooling_residual_weight",
        "health_cooling_anomaly_weight",
        "health_aging_feqa_weight",
        "health_aging_lol_weight",
    )
    @classmethod
    def _check_weight(cls, value: float) -> float:
        if not 0.0 <= value <= 1.0:
            raise ValueError("health-index weights must lie in [0, 1]")
        return value

    def model_post_init(self, __context: object) -> None:
        if not (
            self.normal_top_oil_limit_c
            < self.planned_top_oil_limit_c
            and self.normal_hotspot_limit_c
            < self.planned_hotspot_limit_c
            < self.long_time_emergency_hotspot_limit_c
        ):
            raise ValueError("thermal regime limits must be strictly increasing")
        if self.phase_unbalance_severe_pct < self.phase_unbalance_watch_pct:
            raise ValueError("phase_unbalance_severe_pct must be >= watch percentage")
        if self.health_thermal_full_c <= self.health_thermal_start_c:
            raise ValueError("health_thermal_full_c must exceed health_thermal_start_c")
        if self.health_unbalance_full_pct <= self.health_unbalance_start_pct:
            raise ValueError("health_unbalance_full_pct must exceed start percentage")
        if not (
            100.0 >= self.health_good_min > self.health_fair_min > self.health_poor_min >= 0.0
        ):
            raise ValueError("health-index bands must satisfy 100 >= GOOD > FAIR > POOR >= 0")
        if abs(
            self.health_cooling_residual_weight + self.health_cooling_anomaly_weight - 1.0
        ) > 1e-9:
            raise ValueError("cooling health weights must sum to 1.0")
        if abs(self.health_aging_feqa_weight + self.health_aging_lol_weight - 1.0) > 1e-9:
            raise ValueError("aging health weights must sum to 1.0")


def load_c5791_config(config_path: str | Path) -> C5791Config:
    """Load and validate ``configs/transformer_c5791.yaml``."""
    path = Path(config_path)
    if not path.is_file():
        raise FileNotFoundError(f"C57.91 configuration not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    if not isinstance(raw, dict):
        raise ValueError(f"C57.91 configuration must be a mapping: {path}")
    return C5791Config.model_validate(raw)


def aging_acceleration_factor(hot_spot_c: float, config: C5791Config | None = None) -> float:
    """Arrhenius aging acceleration factor ``F_AA`` for 110 degC reference insulation.

    ``F_AA = exp(B / T_ref - B / (theta_H + kelvin_offset))`` with
    ``T_ref = ref_hotspot_c + kelvin_offset``.  The integer 273 offset reproduces
    the IEEE C57.91-2011 reference values (``F_AA = 1.0`` at 110 degC).
    """
    settings = config if config is not None else C5791Config()
    absolute_k = hot_spot_c + settings.kelvin_offset
    if absolute_k <= 0.0:
        raise ValueError(f"hot-spot temperature {hot_spot_c} degC is not physically valid")
    reference_k = settings.ref_hotspot_c + settings.kelvin_offset
    return math.exp(
        settings.arrhenius_constant / reference_k - settings.arrhenius_constant / absolute_k
    )


def classify_thermal_regime(
    top_oil_c: float, hot_spot_c: float, config: C5791Config | None = None
) -> ThermalRegime:
    """Classify the IEEE C57.91 operating regime.

    ``SHORT_TIME_EMERGENCY`` when ``theta_to > 110`` or ``theta_H > 140``;
    ``LONG_TIME_EMERGENCY`` for ``130 < theta_H <= 140``;
    ``PLANNED_OVERLOAD`` for ``120 < theta_H <= 130``.

    A top-oil temperature above the normal limit (105 degC) with a hot spot still
    inside the normal band has no dedicated IEEE row; it is reported as
    ``PLANNED_OVERLOAD`` because the unit has left the normal regime.
    """
    settings = config if config is not None else C5791Config()
    if (
        top_oil_c > settings.planned_top_oil_limit_c
        or hot_spot_c > settings.long_time_emergency_hotspot_limit_c
    ):
        return ThermalRegime.SHORT_TIME_EMERGENCY
    if hot_spot_c > settings.planned_hotspot_limit_c:
        return ThermalRegime.LONG_TIME_EMERGENCY
    if hot_spot_c > settings.normal_hotspot_limit_c or top_oil_c > settings.normal_top_oil_limit_c:
        return ThermalRegime.PLANNED_OVERLOAD
    return ThermalRegime.NORMAL


@dataclass(frozen=True)
class ThermalForecastResult:
    """Side-effect-free short-horizon IEEE C57.91 thermal forecast.

    ``estimated_minutes_to_120c`` / ``estimated_minutes_to_140c`` are
    physics-integrated short-horizon countdowns across the forecast window
    (linear interpolation at the first crossing), never multi-year RUL claims.
    """

    projected_hotspot_c: tuple[float, ...]
    predicted_hotspot_60m_c: float
    predicted_hotspot_120m_c: float
    estimated_minutes_to_120c: float | None
    estimated_minutes_to_140c: float | None


class TransformerThermalState(BaseModel):
    """Immutable thermal telemetry for one transformer after one step."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    transformer_name: str
    load_factor_k: float
    ambient_c: float
    top_oil_c: float
    hotspot_gradient_c: float
    hot_spot_c: float
    aging_acceleration_factor: float
    interval_equivalent_aging_factor: float
    cumulative_equivalent_aging_hours: float
    loss_of_life_fraction: float
    thermal_regime: ThermalRegime
    thermal_headroom_c: float
    rate_of_rise_c_per_min: float
    simulated_hours: float
    dt_seconds: float
    loss_of_life_pct: float = 0.0


class TransformerThermalModel:
    """Coupled top-oil / hot-spot ODE model for a single transformer."""

    def __init__(self, name: str, config: C5791Config) -> None:
        self._name = name
        self._config = config
        self._tau_oil_s = config.tau_oil_min * 60.0
        self._tau_winding_s = config.tau_winding_min * 60.0
        self._top_oil_c = 0.0
        self._hotspot_gradient_c = 0.0
        self._cumulative_aging_hours = 0.0
        self._simulated_seconds = 0.0
        self._window: deque[tuple[float, float]] = deque()
        self._initialized = False

    # ------------------------------ properties ----------------------------- #
    @property
    def name(self) -> str:
        return self._name

    @property
    def config(self) -> C5791Config:
        return self._config

    @property
    def initialized(self) -> bool:
        return self._initialized

    @property
    def top_oil_c(self) -> float:
        return self._top_oil_c

    @property
    def hotspot_gradient_c(self) -> float:
        return self._hotspot_gradient_c

    @property
    def hot_spot_c(self) -> float:
        return self._top_oil_c + self._hotspot_gradient_c

    @property
    def cumulative_equivalent_aging_hours(self) -> float:
        return self._cumulative_aging_hours

    @property
    def simulated_hours(self) -> float:
        return self._simulated_seconds / 3600.0

    @property
    def interval_equivalent_aging_factor(self) -> float:
        """Time-weighted mean ``F_AA`` over the rolling window (``F_EQA``)."""
        total_hours = sum(hours for hours, _ in self._window)
        if total_hours <= 0.0:
            return 0.0
        return sum(hours * factor for hours, factor in self._window) / total_hours

    @property
    def equivalent_aging_factor(self) -> float:
        """IEEE C57.91 Clause 5 Equivalent Aging Factor ``F_EQA`` alias."""
        return self.interval_equivalent_aging_factor

    @property
    def cumulative_loss_of_life_pct(self) -> float:
        """Cumulative thermal-stress loss-of-life percentage over observed steps."""
        return (self._cumulative_aging_hours / self._config.normal_life_hours) * 100.0

    @property
    def loss_of_life_pct(self) -> float:
        """Alias for :attr:`cumulative_loss_of_life_pct`."""
        return self.cumulative_loss_of_life_pct

    # ------------------------------- physics ------------------------------- #
    @staticmethod
    def _validate_inputs(load_factor_k: float, ambient_c: float) -> None:
        if not math.isfinite(load_factor_k) or load_factor_k < 0.0:
            raise ValueError(f"load factor must be finite and non-negative: {load_factor_k}")
        if not math.isfinite(ambient_c):
            raise ValueError(f"ambient temperature must be finite: {ambient_c}")

    def ultimate_top_oil_rise_c(self, load_factor_k: float) -> float:
        """``dTheta_to,U(K)`` - ultimate top-oil rise over ambient at load ``K``."""
        self._validate_inputs(load_factor_k, 0.0)
        ratio = (load_factor_k**2 * self._config.loss_ratio_r + 1.0) / (
            self._config.loss_ratio_r + 1.0
        )
        # float() pins the result: typeshed types ``float ** float`` as Any.
        return float(self._config.rated_top_oil_rise_c * ratio**self._config.oil_exp_n)

    def ultimate_hotspot_gradient_c(self, load_factor_k: float) -> float:
        """``dTheta_H,U(K)`` - ultimate winding hot-spot gradient at load ``K``."""
        self._validate_inputs(load_factor_k, 0.0)
        return float(
            self._config.rated_hotspot_grad_c
            * load_factor_k ** (2.0 * self._config.winding_exp_m)
        )

    def steady_state_c(self, load_factor_k: float, ambient_c: float) -> tuple[float, float]:
        """Return ``(top_oil_c, hotspot_gradient_c)`` at thermal equilibrium."""
        self._validate_inputs(load_factor_k, ambient_c)
        top_oil = ambient_c + self.ultimate_top_oil_rise_c(
            load_factor_k
        ) / self._config.cooling_efficiency_factor
        return top_oil, self.ultimate_hotspot_gradient_c(load_factor_k)

    def initialize_steady_state(self, load_factor_k: float, ambient_c: float) -> None:
        """Set the thermal state to equilibrium for ``K``/``ambient`` (t = 0)."""
        self._top_oil_c, self._hotspot_gradient_c = self.steady_state_c(load_factor_k, ambient_c)
        self._initialized = True

    def set_cooling_efficiency(self, factor: float) -> None:
        """Update the cooling efficiency factor (radiator fouling / fan degradation).

        The current thermal state is preserved - only the ultimate top-oil rise
        changes - which is the physically correct behaviour for a mid-run
        degradation event.  The new configuration is re-validated.
        """
        updated = self._config.model_copy(update={"cooling_efficiency_factor": factor})
        self._config = C5791Config.model_validate(updated.model_dump())

    def _derivatives(
        self, top_oil_c: float, gradient_c: float, load_factor_k: float, ambient_c: float
    ) -> tuple[float, float]:
        d_top_oil = (
            -(top_oil_c - ambient_c)
            + self.ultimate_top_oil_rise_c(load_factor_k)
            / self._config.cooling_efficiency_factor
        ) / self._tau_oil_s
        d_gradient = (
            self.ultimate_hotspot_gradient_c(load_factor_k) - gradient_c
        ) / self._tau_winding_s
        return d_top_oil, d_gradient

    def _rk4_step(
        self, top_oil_c: float, gradient_c: float, load_factor_k: float, ambient_c: float, h: float
    ) -> tuple[float, float]:
        k1 = self._derivatives(top_oil_c, gradient_c, load_factor_k, ambient_c)
        k2 = self._derivatives(
            top_oil_c + 0.5 * h * k1[0], gradient_c + 0.5 * h * k1[1], load_factor_k, ambient_c
        )
        k3 = self._derivatives(
            top_oil_c + 0.5 * h * k2[0], gradient_c + 0.5 * h * k2[1], load_factor_k, ambient_c
        )
        k4 = self._derivatives(
            top_oil_c + h * k3[0], gradient_c + h * k3[1], load_factor_k, ambient_c
        )
        return (
            top_oil_c + h / 6.0 * (k1[0] + 2.0 * k2[0] + 2.0 * k3[0] + k4[0]),
            gradient_c + h / 6.0 * (k1[1] + 2.0 * k2[1] + 2.0 * k3[1] + k4[1]),
        )

    def _push_window(self, hours: float, mean_factor: float) -> None:
        self._window.append((hours, mean_factor))
        total = sum(entry_hours for entry_hours, _ in self._window)
        while len(self._window) > 1 and total > self._config.feqa_window_hours:
            dropped, _ = self._window.popleft()
            total -= dropped

    def step(
        self, load_factor_k: float, ambient_c: float, dt_seconds: float
    ) -> TransformerThermalState:
        """Advance the coupled ODEs by ``dt_seconds`` at constant ``K``/ambient."""
        self._validate_inputs(load_factor_k, ambient_c)
        if not math.isfinite(dt_seconds) or dt_seconds <= 0.0:
            raise ValueError(f"dt_seconds must be finite and positive: {dt_seconds}")
        if not self._initialized:
            self.initialize_steady_state(load_factor_k, ambient_c)

        substeps = max(1, math.ceil(dt_seconds / self._config.max_substep_s))
        h = dt_seconds / substeps

        step_aging_hours = 0.0
        for _ in range(substeps):
            self._top_oil_c, self._hotspot_gradient_c = self._rk4_step(
                self._top_oil_c, self._hotspot_gradient_c, load_factor_k, ambient_c, h
            )
            step_aging_hours += aging_acceleration_factor(self.hot_spot_c, self._config) * (
                h / 3600.0
            )

        step_hours = dt_seconds / 3600.0
        self._cumulative_aging_hours += step_aging_hours
        self._simulated_seconds += dt_seconds
        self._push_window(step_hours, step_aging_hours / step_hours)

        d_top_oil, d_gradient = self._derivatives(
            self._top_oil_c, self._hotspot_gradient_c, load_factor_k, ambient_c
        )
        hot_spot_c = self.hot_spot_c

        return TransformerThermalState(
            transformer_name=self._name,
            load_factor_k=load_factor_k,
            ambient_c=ambient_c,
            top_oil_c=self._top_oil_c,
            hotspot_gradient_c=self._hotspot_gradient_c,
            hot_spot_c=hot_spot_c,
            aging_acceleration_factor=aging_acceleration_factor(hot_spot_c, self._config),
            interval_equivalent_aging_factor=self.interval_equivalent_aging_factor,
            cumulative_equivalent_aging_hours=self._cumulative_aging_hours,
            loss_of_life_fraction=self._cumulative_aging_hours / self._config.normal_life_hours,
            loss_of_life_pct=self.cumulative_loss_of_life_pct,
            thermal_regime=classify_thermal_regime(self._top_oil_c, hot_spot_c, self._config),
            thermal_headroom_c=self._config.normal_hotspot_limit_c - hot_spot_c,
            rate_of_rise_c_per_min=(d_top_oil + d_gradient) * 60.0,
            simulated_hours=self.simulated_hours,
            dt_seconds=dt_seconds,
        )

    def forecast_thermal_trajectory(
        self,
        top_oil_c: float,
        hot_spot_c: float,
        ambient_c: float,
        load_factor_k: float,
        cooling_efficiency: float | None = None,
        horizon_steps: int = 8,
        step_minutes: float = 15.0,
        load_factor_ramp_per_step: float = 0.0,
    ) -> ThermalForecastResult:
        """Integrate the C57.91 Clause 7 ODEs forward without mutating live state.

        The forecast starts from the supplied measured thermal state and load
        factor, uses the provided online-estimated ``cooling_efficiency`` and
        advances ``horizon_steps`` intervals of ``step_minutes``.  It is a
        physics-integrated short-horizon countdown, not a multi-year RUL.
        """
        if horizon_steps <= 0:
            raise ValueError(f"horizon_steps must be positive: {horizon_steps}")
        if not math.isfinite(step_minutes) or step_minutes <= 0.0:
            raise ValueError(f"step_minutes must be finite and positive: {step_minutes}")
        values = (top_oil_c, hot_spot_c, ambient_c, load_factor_k, load_factor_ramp_per_step)
        if not all(math.isfinite(value) for value in values):
            raise ValueError("forecast inputs must all be finite")
        if load_factor_k < 0.0:
            raise ValueError(f"load factor must be non-negative: {load_factor_k}")
        eta = (
            self._config.cooling_efficiency_factor
            if cooling_efficiency is None
            else cooling_efficiency
        )
        minimum_eta = self._config.forecast_cooling_efficiency_min
        if not math.isfinite(eta) or not minimum_eta <= eta <= 1.0:
            raise ValueError(
                f"cooling_efficiency must lie in [{minimum_eta:.2f}, 1.0]: {eta}"
            )
        cfg = self._config.model_copy(update={"cooling_efficiency_factor": float(eta)})
        tau_oil_s = cfg.tau_oil_min * 60.0
        tau_winding_s = cfg.tau_winding_min * 60.0

        def ultimate_top_oil_rise(load_k: float) -> float:
            ratio = (load_k * load_k * cfg.loss_ratio_r + 1.0) / (cfg.loss_ratio_r + 1.0)
            return float(cfg.rated_top_oil_rise_c * ratio**cfg.oil_exp_n)

        def ultimate_gradient(load_k: float) -> float:
            return float(cfg.rated_hotspot_grad_c * load_k ** (2.0 * cfg.winding_exp_m))

        def derivatives(
            oil_c: float, gradient_c: float, load_k: float
        ) -> tuple[float, float]:
            d_oil = (
                -(oil_c - ambient_c)
                + ultimate_top_oil_rise(load_k) / cfg.cooling_efficiency_factor
            ) / tau_oil_s
            d_gradient = (ultimate_gradient(load_k) - gradient_c) / tau_winding_s
            return d_oil, d_gradient

        def rk4(
            oil_c: float,
            gradient_c: float,
            load_k: float,
            dt_s: float,
        ) -> tuple[float, float]:
            k1 = derivatives(oil_c, gradient_c, load_k)
            k2 = derivatives(
                oil_c + 0.5 * dt_s * k1[0],
                gradient_c + 0.5 * dt_s * k1[1],
                load_k,
            )
            k3 = derivatives(
                oil_c + 0.5 * dt_s * k2[0],
                gradient_c + 0.5 * dt_s * k2[1],
                load_k,
            )
            k4 = derivatives(
                oil_c + dt_s * k3[0], gradient_c + dt_s * k3[1], load_k
            )
            return (
                oil_c + dt_s / 6.0 * (k1[0] + 2.0 * k2[0] + 2.0 * k3[0] + k4[0]),
                gradient_c
                + dt_s / 6.0 * (k1[1] + 2.0 * k2[1] + 2.0 * k3[1] + k4[1]),
            )

        oil_c = float(top_oil_c)
        gradient_c = float(hot_spot_c) - oil_c
        projected: list[float] = []
        step_seconds = step_minutes * 60.0
        for index in range(horizon_steps):
            load_k = load_factor_k + load_factor_ramp_per_step * index
            if load_k < -1e-9:
                raise ValueError(
                    f"projected load factor at step {index} is negative: {load_k}"
                )
            load_k = max(0.0, load_k)
            substeps = max(1, math.ceil(step_seconds / cfg.max_substep_s))
            substep_s = step_seconds / substeps
            for _ in range(substeps):
                oil_c, gradient_c = rk4(oil_c, gradient_c, load_k, substep_s)
            projected.append(oil_c + gradient_c)

        tuple_projected = tuple(projected)

        def predicted_at(minutes: float) -> float:
            exact_steps = minutes / step_minutes
            rounded = round(exact_steps)
            if abs(exact_steps - rounded) < 1e-9:
                if rounded <= 0:
                    return float(hot_spot_c)
                if rounded <= len(tuple_projected):
                    return tuple_projected[rounded - 1]
                return tuple_projected[-1]
            lower = max(0, math.floor(exact_steps))
            upper = min(len(tuple_projected), lower + 1)
            if upper <= 0:
                return float(hot_spot_c)
            lower_value = (
                float(hot_spot_c) if lower == 0 else tuple_projected[lower - 1]
            )
            upper_value = tuple_projected[upper - 1]
            fraction = exact_steps - lower
            return lower_value + (upper_value - lower_value) * fraction

        def minutes_to(threshold_c: float) -> float | None:
            if hot_spot_c >= threshold_c:
                return 0.0
            previous_minutes = 0.0
            previous_temp = float(hot_spot_c)
            for index, projected_temp in enumerate(tuple_projected, start=1):
                current_minutes = index * step_minutes
                if projected_temp >= threshold_c:
                    if projected_temp == previous_temp:
                        return current_minutes
                    fraction = (threshold_c - previous_temp) / (
                        projected_temp - previous_temp
                    )
                    return previous_minutes + max(0.0, min(1.0, fraction)) * (
                        current_minutes - previous_minutes
                    )
                previous_minutes = current_minutes
                previous_temp = projected_temp
            return None

        return ThermalForecastResult(
            projected_hotspot_c=tuple_projected,
            predicted_hotspot_60m_c=float(predicted_at(60.0)),
            predicted_hotspot_120m_c=float(predicted_at(120.0)),
            estimated_minutes_to_120c=minutes_to(cfg.normal_hotspot_limit_c),
            estimated_minutes_to_140c=minutes_to(
                cfg.long_time_emergency_hotspot_limit_c
            ),
        )


class TransformerThermalBank:
    """One :class:`TransformerThermalModel` per transformer found in OpenDSS."""

    def __init__(self, config: C5791Config, transformer_names: Sequence[str]) -> None:
        self._config = config
        self._models: dict[str, TransformerThermalModel] = {
            name: TransformerThermalModel(name, config) for name in transformer_names
        }

    @property
    def config(self) -> C5791Config:
        return self._config

    @property
    def transformer_names(self) -> tuple[str, ...]:
        return tuple(self._models)

    def model_for(self, transformer_name: str) -> TransformerThermalModel:
        return self._models[transformer_name]

    def set_cooling_efficiency(self, transformer_name: str, factor: float) -> None:
        """Apply a cooling-efficiency change to one registered transformer."""
        self._models[transformer_name].set_cooling_efficiency(factor)

    @classmethod
    def from_snapshot(
        cls,
        snapshot: PowerFlowSnapshot,
        config: C5791Config,
        ambient_c: float,
        *,
        steady_state: bool = True,
    ) -> "TransformerThermalBank":
        """Build a bank from an OpenDSS snapshot, optionally at equilibrium."""
        bank = cls(config, sorted(snapshot.transformer_metrics))
        if steady_state:
            load_factors = {
                name: metrics.load_factor_k
                for name, metrics in snapshot.transformer_metrics.items()
            }
            bank.initialize_steady_state(load_factors, ambient_c)
        return bank

    def initialize_steady_state(self, load_factors: Mapping[str, float], ambient_c: float) -> None:
        """Initialise every registered transformer at thermal equilibrium."""
        missing = set(self._models) - set(load_factors)
        if missing:
            raise KeyError(f"missing load factors for transformers: {sorted(missing)}")
        for name, model in self._models.items():
            model.initialize_steady_state(load_factors[name], ambient_c)

    def step_from_snapshot(
        self, snapshot: PowerFlowSnapshot, ambient_c: float, dt_seconds: float
    ) -> dict[str, TransformerThermalState]:
        """Advance every transformer using the snapshot's electrical loading."""
        unknown = set(snapshot.transformer_metrics) - set(self._models)
        missing = set(self._models) - set(snapshot.transformer_metrics)
        if unknown or missing:
            raise KeyError(
                f"transformer set mismatch between bank and snapshot "
                f"(unknown={sorted(unknown)}, missing={sorted(missing)})"
            )
        return {
            name: self._models[name].step(metrics.load_factor_k, ambient_c, dt_seconds)
            for name, metrics in snapshot.transformer_metrics.items()
        }


# Compatibility alias: the C57.91 nameplate configuration is also exported under
# the descriptive name used by downstream Part B/C modules.
TransformerThermalConfig = C5791Config
