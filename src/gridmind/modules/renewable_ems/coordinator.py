"""Module 3 coordinator - ONNX solar/wind/load forecast -> sparse HiGHS MILP.

:class:`RenewableEmsCoordinator` couples Module 3's forecasters and optimizer to
the live telemetry stream:

1. the legacy ``pv_load_forecast`` ONNX plugin remains loaded/invoked for
   backward compatibility, while the 6th plugin ``microgrid_renewable_forecast``
   predicts the next 16 steps of solar PV, wind and feeder load locally;
2. the head-of-feeder transformer's Module 1 risk event becomes the thermal
   ceiling and Module 4 voltage extremes select the voltage-margin regime;
3. the cached sparse HiGHS optimizer produces BESS setpoints, flexible-load
   schedules with hard energy-delivery obligations, renewable curtailment and
   ToU energy/cost accounting;
4. the deterministic :class:`MicrogridConditionClassifier` emits abnormal
   condition findings and operator-actionable recommendations; and
5. during WAN/cloud outages the controller runs fully local with the offline
   BESS SoC reserve floor, zero cloud calls and durable SQLite advisory queueing.

:func:`simulate_7day_closed_loop` is a self-contained rollout helper used to
prove BESS SoC / inverter constraints over long horizons.
"""

import statistics
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

import numpy as np

from gridmind.edge_runtime import OnnxPluginHost
from gridmind.modules.renewable_ems.config import RenewableEmsConfig
from gridmind.modules.renewable_ems.forecaster import (
    ForecastHorizonResult,
    PvLoadForecaster,
    generate_training_profiles,
)
from gridmind.modules.renewable_ems.microgrid_forecaster import (
    MicrogridHorizonForecast,
    MicrogridRenewableForecaster,
)
from gridmind.modules.renewable_ems.microgrid_physics import (
    MicrogridAnomalyEvent,
    MicrogridConditionClassifier,
    MicrogridOperatingCondition,
    MicrogridOperatingObservation,
    generate_wind_speed_profile,
    wind_turbine_power_kw,
)
from gridmind.modules.renewable_ems.optimizer import (
    BessUnitSpec,
    EmsOptimizationInput,
    EmsOptimizationSolution,
    RollingHorizonOptimizer,
    TransformerThermalLimit,
)
from gridmind.schemas import (
    DispatchPlanEvent,
    FaultHoldDirective,
    RiskLevel,
    StateEstimateResult,
    TelemetryFrame,
    ThermalReliefDirective,
    TransformerRiskEvent,
    TransformerSensorReading,
    VoltageGuardDirective,
)
from gridmind.simulation.opendss_engine import (
    FeederConfig,
    PowerFlowSnapshot,
    load_feeder_config,
)

TariffOverrideMode = Literal["STANDARD_TOU", "PEAK_EVENT"]


@dataclass(frozen=True)
class MicrogridScheduleStep:
    """One step of the 16-step forward microgrid dispatch schedule."""

    step_offset: int
    pv_forecast_kw: float
    wind_forecast_kw: float
    load_forecast_kw: float
    bess_power_kw: float
    projected_soc_pct: float
    flexible_load_kw: float
    projected_grid_import_kw: float
    tou_tariff_usd_per_kwh: float


@dataclass(frozen=True)
class MicrogridScheduleSnapshot:
    """Forward horizon schedule plus constraint verification flags."""

    steps: tuple[MicrogridScheduleStep, ...]
    solver_status: str
    milp_solve_ms: float
    soc_bounds_ok: bool
    inverter_limits_ok: bool
    flex_energy_obligation_ok: bool
    no_simultaneous_charge_discharge: bool
    forecast_plugin_id: str = "microgrid_renewable_forecast"


@dataclass(frozen=True)
class MicrogridStatusSnapshot:
    """Current microgrid EMS status snapshot exposed to the gateway API."""

    feeder_id: str
    timestamp_utc: datetime | None
    sim_step: int
    cloud_connected: bool
    offline_autonomy_active: bool
    operating_condition: str
    pv_available_kw: float
    pv_dispatched_kw: float
    wind_available_kw: float
    wind_dispatched_kw: float
    total_load_kw: float
    flexible_load_kw: float
    flexible_load_shifted_kw: float
    bess_soc_pct: float
    bess_power_kw: float
    bess_efc_cumulative: float
    bess_soc_min_effective_pct: float
    grid_import_kw: float
    tou_tariff_usd_per_kwh: float
    cumulative_cost_usd: float
    cumulative_savings_usd: float
    renewable_self_consumption_pct: float
    total_curtailment_kwh: float
    milp_solve_ms: float
    active_recommendations: tuple[str, ...]
    active_conditions: tuple[str, ...] = ()
    wind_enabled: bool = False
    tariff_override_mode: str = "STANDARD_TOU"
    energy_obligation_met: bool = True
    optimization_horizon_cost_usd: float = 0.0
    optimization_horizon_savings_usd: float = 0.0
    forecast_plugin_id: str = "microgrid_renewable_forecast"
    microgrid_forecast_latency_ms: float = 0.0


@dataclass(frozen=True)
class EmsStepDiagnostics:
    """Per-step diagnostics exposed as ``coordinator.last_diagnostics``."""

    milp_solve_ms: float
    forecast_latency_ms: float
    thermal_limit_kw: float
    thermal_asset_id: str
    voltage_regime: str
    bess_step0_setpoints_kw: dict[str, float]
    projected_end_soc_pct: dict[str, float]
    peak_import_kw: float
    uncontrolled_peak_kw: float
    expected_peak_reduction_pct: float
    thermal_headroom_respected: bool
    curtailment_kw: tuple[float, ...]
    shed_kw: tuple[float, ...]
    import_kw: tuple[float, ...]
    export_kw: tuple[float, ...]
    overload_kw: tuple[float, ...]
    pv_available_kw: float = 0.0
    wind_available_kw: float = 0.0
    pv_dispatched_kw: float = 0.0
    wind_dispatched_kw: float = 0.0
    pv_curtailed_kw: float = 0.0
    wind_curtailed_kw: float = 0.0
    flexible_load_kw: float = 0.0
    flexible_load_shifted_kw: float = 0.0
    flexible_load_energy_obligation_met: bool = True
    energy_cost_usd: float = 0.0
    baseline_energy_cost_usd: float = 0.0
    cost_savings_usd: float = 0.0
    step_energy_cost_usd: float = 0.0
    cumulative_cost_usd: float = 0.0
    cumulative_savings_usd: float = 0.0
    renewable_self_consumption_pct: float = 0.0
    renewable_penetration_pct: float = 0.0
    total_curtailment_kwh: float = 0.0
    avoided_conventional_import_kwh: float = 0.0
    bess_efc_cumulative: float = 0.0
    bess_efc_per_day_2h: float = 0.0
    bess_mode_reversals_2h: int = 0
    grid_import_kw: float = 0.0
    grid_export_kw: float = 0.0
    tou_price_usd_per_kwh: float = 0.0
    effective_soc_min_pct: float = 15.0
    effective_soc_max_pct: float = 90.0
    operating_condition: str = "NORMAL_GRID_CONNECTED"
    active_conditions: tuple[str, ...] = ()
    recommendations: tuple[str, ...] = ()
    anomalies: tuple[MicrogridAnomalyEvent, ...] = ()
    offline_autonomy_active: bool = False
    solver_used_binary_fallback: bool = False
    forecast_plugin_id: str = "microgrid_renewable_forecast"
    microgrid_forecast_latency_ms: float = 0.0
    thermal_relief_active: bool = False
    thermal_relief_suppressed_charge_kw: float = 0.0
    voltage_guard_active: bool = False
    fault_hold_active: bool = False
    fault_hold_suppressed_charge_kw: float = 0.0
    fault_hold_held_flexible_kw: float = 0.0


class RenewableEmsCoordinator:
    """Forecast -> thermal/voltage coupling -> sparse MILP -> DispatchPlanEvent."""

    def __init__(
        self,
        config: RenewableEmsConfig,
        feeder_config: FeederConfig,
        forecaster: PvLoadForecaster,
        optimizer: RollingHorizonOptimizer,
        microgrid_forecaster: MicrogridRenewableForecaster | None = None,
    ) -> None:
        self._config = config
        self._feeder_config = feeder_config
        self._forecaster = forecaster
        self._optimizer = optimizer
        if microgrid_forecaster is None:
            pv_nameplate = sum(float(unit.rated_kw) for unit in feeder_config.pv_units)
            base_load = max(forecaster.base_load_kw, forecaster.pv_nameplate_kw)
            microgrid_forecaster = MicrogridRenewableForecaster(
                config,
                forecaster.host,
                pv_nameplate_kw=pv_nameplate if pv_nameplate > 0 else 1000.0,
                base_load_kw=base_load,
            )
        self._microgrid_forecaster = microgrid_forecaster
        self._last_diagnostics: EmsStepDiagnostics | None = None
        self._last_solution: EmsOptimizationSolution | None = None
        self._last_frame: TelemetryFrame | None = None
        self._last_plan: DispatchPlanEvent | None = None
        self._last_schedule: MicrogridScheduleSnapshot | None = None
        self._last_forecast_routed_kw: tuple[int, float] | None = None

        # Autonomy / mode state
        self._cloud_connected = True
        self._offline_reserve_override_pct: float | None = None
        self._wind_enabled = bool(config.wind.default_enabled)
        self._tariff_override_mode: TariffOverrideMode = "STANDARD_TOU"
        self._bess_soc_max_override_pct: float | None = None
        self._inverter_derate_factor: float = 1.0

        # Abnormal-condition detection and rolling battery health state
        self._classifier = MicrogridConditionClassifier()
        window_steps = max(1, round(2.0 / config.step_hours))
        self._recent_throughput_kwh: deque[float] = deque(maxlen=window_steps)
        self._recent_power_signs: deque[int] = deque(maxlen=window_steps)
        self._cumulative_efc_by_unit: dict[str, float] = {
            unit.name: 0.0 for unit in feeder_config.bess_units
        }
        self._total_nominal_energy_kwh = max(
            1e-9,
            sum(float(unit.energy_kwh) for unit in feeder_config.bess_units),
        )
        self._recent_total_throughput_kwh: deque[float] = deque(maxlen=window_steps)

        # Cumulative energy / cost accounting
        self._cumulative_cost_usd = 0.0
        self._cumulative_savings_usd = 0.0
        self._cumulative_curtailment_kwh = 0.0
        self._cumulative_renewable_available_kwh = 0.0
        self._cumulative_renewable_self_consumed_kwh = 0.0
        self._cumulative_load_kwh = 0.0
        self._cumulative_avoided_import_kwh = 0.0
        self._fallback_wind_speed_profile: np.ndarray | None = None

    @classmethod
    def from_base_snapshot(
        cls,
        config: RenewableEmsConfig,
        feeder_config_path: str | Path,
        plugin_host: OnnxPluginHost,
        base_snapshot: PowerFlowSnapshot,
        *,
        project_root: Path | None = None,
    ) -> "RenewableEmsCoordinator":
        """Build a coordinator from a feeder YAML + converged base-case snapshot."""
        feeder_config = load_feeder_config(feeder_config_path)
        pv_nameplate_kw = sum(unit.rated_kw for unit in feeder_config.pv_units)
        base_load_kw = base_snapshot.substation_p_kw - base_snapshot.total_losses_kw
        forecaster = PvLoadForecaster(
            config,
            plugin_host,
            pv_nameplate_kw=pv_nameplate_kw,
            base_load_kw=base_load_kw,
            project_root=project_root,
        )
        microgrid_forecaster = MicrogridRenewableForecaster(
            config,
            plugin_host,
            pv_nameplate_kw=pv_nameplate_kw if pv_nameplate_kw > 0 else 1000.0,
            base_load_kw=max(base_load_kw, 1.0),
            project_root=project_root,
        )
        optimizer = RollingHorizonOptimizer(config)
        return cls(
            config,
            feeder_config,
            forecaster,
            optimizer,
            microgrid_forecaster=microgrid_forecaster,
        )

    # ------------------------------ properties ----------------------------- #
    @property
    def config(self) -> RenewableEmsConfig:
        return self._config

    @property
    def forecaster(self) -> PvLoadForecaster:
        return self._forecaster

    @property
    def microgrid_forecaster(self) -> MicrogridRenewableForecaster:
        return self._microgrid_forecaster

    @property
    def optimizer(self) -> RollingHorizonOptimizer:
        return self._optimizer

    @property
    def last_diagnostics(self) -> EmsStepDiagnostics | None:
        return self._last_diagnostics

    @property
    def last_solution(self) -> EmsOptimizationSolution | None:
        return self._last_solution

    @property
    def last_plan(self) -> DispatchPlanEvent | None:
        return self._last_plan

    @property
    def last_schedule(self) -> MicrogridScheduleSnapshot | None:
        return self._last_schedule

    @property
    def last_anomalies(self) -> tuple[MicrogridAnomalyEvent, ...]:
        if self._last_diagnostics is None:
            return ()
        return self._last_diagnostics.anomalies

    @property
    def operating_condition(self) -> MicrogridOperatingCondition:
        if self._last_diagnostics is None:
            return (
                MicrogridOperatingCondition.NORMAL_GRID_CONNECTED
                if self._cloud_connected
                else MicrogridOperatingCondition.AUTONOMOUS_OFFLINE_MODE
            )
        return MicrogridOperatingCondition(self._last_diagnostics.operating_condition)

    @property
    def cloud_connected(self) -> bool:
        return self._cloud_connected

    @property
    def offline_autonomy_active(self) -> bool:
        return not self._cloud_connected

    @property
    def wind_enabled(self) -> bool:
        return self._wind_enabled

    @property
    def tariff_override_mode(self) -> TariffOverrideMode:
        return self._tariff_override_mode

    @property
    def cumulative_efc(self) -> dict[str, float]:
        return dict(self._cumulative_efc_by_unit)

    @property
    def cumulative_efc_total(self) -> float:
        return float(sum(self._cumulative_efc_by_unit.values()))

    def set_connectivity(
        self,
        cloud_connected: bool,
        offline_soc_reserve_pct: float | None = None,
    ) -> None:
        """Update WAN/cloud connectivity and optional offline reserve floor."""
        self._cloud_connected = bool(cloud_connected)
        if offline_soc_reserve_pct is not None:
            if not 15.0 <= offline_soc_reserve_pct <= 50.0:
                raise ValueError("offline_soc_reserve_pct must lie in [15, 50]")
            self._offline_reserve_override_pct = float(offline_soc_reserve_pct)

    def set_wind_enabled(self, enabled: bool) -> None:
        self._wind_enabled = bool(enabled)

    def set_tariff_override_mode(self, mode: TariffOverrideMode) -> None:
        if mode not in ("STANDARD_TOU", "PEAK_EVENT"):
            raise ValueError(f"unsupported tariff_override_mode: {mode}")
        self._tariff_override_mode = mode

    def set_bess_constraints(
        self,
        *,
        soc_max_pct: float | None = None,
        inverter_derate_factor: float = 1.0,
    ) -> None:
        """Tighten physical BESS upper-SoC / inverter bounds for what-if drills."""
        if not 0.0 < inverter_derate_factor <= 1.0:
            raise ValueError("inverter_derate_factor must lie in (0, 1]")
        if soc_max_pct is not None and not (
            self._config.bess.soc_min_pct
            <= soc_max_pct
            <= self._config.bess.soc_max_pct
        ):
            raise ValueError(
                "soc_max_pct must lie within configured BESS SoC bounds "
                f"[{self._config.bess.soc_min_pct}, {self._config.bess.soc_max_pct}]"
            )
        self._bess_soc_max_override_pct = (
            None if soc_max_pct is None else float(soc_max_pct)
        )
        self._inverter_derate_factor = float(inverter_derate_factor)

    def clear_bess_constraints(self) -> None:
        self._bess_soc_max_override_pct = None
        self._inverter_derate_factor = 1.0

    def effective_soc_max_pct(self) -> float:
        if self._bess_soc_max_override_pct is None:
            return float(self._config.bess.soc_max_pct)
        return float(
            min(self._config.bess.soc_max_pct, self._bess_soc_max_override_pct)
        )

    @property
    def inverter_derate_factor(self) -> float:
        return float(self._inverter_derate_factor)

    def effective_soc_min_pct(self) -> float:
        return self._config.bess.effective_soc_min_pct(
            cloud_connected=self._cloud_connected,
            offline_reserve_pct=self._offline_reserve_override_pct,
        )

    # ---------------------------- coupling helpers -------------------------- #
    def _thermal_limit(
        self,
        frame: TelemetryFrame,
        transformer_risks: Sequence[TransformerRiskEvent],
    ) -> TransformerThermalLimit:
        """Head-of-feeder transformer (largest load_kva) as the binding thermal limit."""
        if not frame.transformers:
            raise ValueError("telemetry frame carries no transformer readings")
        head_name = max(
            sorted(frame.transformers), key=lambda name: frame.transformers[name].load_kva
        )
        reading = frame.transformers[head_name]
        risk = next((item for item in transformer_risks if item.asset_id == head_name), None)
        if risk is not None:
            return TransformerThermalLimit(
                asset_id=head_name,
                rated_kva=reading.rated_kva,
                current_load_kva=reading.load_kva,
                risk_level=risk.risk_level,
                recommended_headroom_kva=risk.recommended_headroom_kva,
            )
        return TransformerThermalLimit(
            asset_id=head_name,
            rated_kva=reading.rated_kva,
            current_load_kva=reading.load_kva,
            risk_level=RiskLevel.NORMAL,
            recommended_headroom_kva=max(0.0, reading.rated_kva - reading.load_kva),
        )

    @staticmethod
    def _voltage_extremes(
        state_estimate: StateEstimateResult | None,
    ) -> tuple[float | None, float | None]:
        if state_estimate is None:
            return None, None
        magnitudes = [
            float(value)
            for phases in state_estimate.estimated_voltages_pu.values()
            for value in phases.values()
        ]
        if not magnitudes:
            return None, None
        return max(magnitudes), min(magnitudes)

    def _bess_specs(self, frame: TelemetryFrame) -> tuple[BessUnitSpec, ...]:
        units: list[BessUnitSpec] = []
        for bess in self._feeder_config.bess_units:
            soc = float(
                frame.bess_soc_pct.get(bess.name, self._config.bess.default_initial_soc_pct)
            )
            derived_max_kw = float(bess.max_kw) * self._inverter_derate_factor
            units.append(
                BessUnitSpec(
                    name=bess.name,
                    max_kw=derived_max_kw,
                    energy_kwh=float(bess.energy_kwh),
                    soc_pct=soc,
                    p_charge_max_kw=derived_max_kw,
                    p_discharge_max_kw=derived_max_kw,
                )
            )
        return tuple(units)

    def _flexible_load_baselines(self) -> dict[str, tuple[float, ...]]:
        h = self._config.horizon_steps
        return {
            spec.load_id: tuple(float(spec.baseline_kw) for _ in range(h))
            for spec in self._config.flexible_loads
        }

    def _fallback_wind(self, frame: TelemetryFrame) -> tuple[float, float]:
        """Deterministic wind speed/output used only when telemetry lacks wind fields."""
        step = max(0, int(frame.sim_step))
        needed = max(96, step + 1)
        if (
            self._fallback_wind_speed_profile is None
            or self._fallback_wind_speed_profile.size < needed
        ):
            self._fallback_wind_speed_profile = generate_wind_speed_profile(
                needed,
                seed=self._config.seed,
                step_minutes=self._config.step_minutes,
                start_hour=0.0,
            )
        speed = float(self._fallback_wind_speed_profile[step])
        kw = wind_turbine_power_kw(
            speed,
            rated_kw=self._config.wind.rated_kw,
            cut_in_ms=self._config.wind.cut_in_ms,
            rated_ms=self._config.wind.rated_ms,
            cut_out_ms=self._config.wind.cut_out_ms,
            air_density_ratio=self._config.wind.air_density_ratio,
        )
        return speed, kw

    def _guard_step0_soc(
        self,
        frame: TelemetryFrame,
        solution: EmsOptimizationSolution,
    ) -> EmsOptimizationSolution:
        """Clamp step-0 charging so telemetry SoC cannot exceed ``soc_max_pct``."""
        dt_h = self._config.step_hours
        soc_max = self.effective_soc_max_pct()
        units = {unit.name: unit for unit in self._feeder_config.bess_units}
        charge = dict(solution.charge_kw)
        setpoints = dict(solution.bess_setpoints_kw)
        changed = False
        for name, unit in units.items():
            if name not in charge or name not in setpoints:
                continue
            step0_charge = charge[name][0]
            if step0_charge <= 0.0:
                continue
            soc = float(
                frame.bess_soc_pct.get(name, self._config.bess.default_initial_soc_pct)
            )
            max_charge_kw = max(
                0.0, (soc_max - soc) * float(unit.energy_kwh) / (100.0 * dt_h)
            )
            if step0_charge <= max_charge_kw:
                continue
            discharge0 = solution.discharge_kw[name][0]
            charge[name] = (max_charge_kw, *charge[name][1:])
            setpoints[name] = (discharge0 - max_charge_kw, *setpoints[name][1:])
            changed = True
        if not changed:
            return solution
        return replace(solution, charge_kw=charge, bess_setpoints_kw=setpoints)

    def _apply_thermal_relief_guard(
        self, solution: EmsOptimizationSolution
    ) -> tuple[EmsOptimizationSolution, float]:
        """Suppress step-0 BESS charging while M1 reports thermal stress."""
        charge = dict(solution.charge_kw)
        setpoints = dict(solution.bess_setpoints_kw)
        suppressed = 0.0
        changed = False
        for name, values in charge.items():
            if not values:
                continue
            charging_kw = max(0.0, float(values[0]))
            if charging_kw <= 0.0:
                continue
            suppressed += charging_kw
            charge[name] = (0.0, *values[1:])
            discharge0 = float(solution.discharge_kw.get(name, (0.0,))[0])
            if setpoints.get(name):
                setpoints[name] = (discharge0, *setpoints[name][1:])
            changed = True
        if not changed:
            return solution, 0.0
        return (
            replace(solution, charge_kw=charge, bess_setpoints_kw=setpoints),
            float(suppressed),
        )

    def _apply_fault_hold(
        self, solution: EmsOptimizationSolution
    ) -> tuple[EmsOptimizationSolution, float, float]:
        """Hold step-0 BESS and flexible-load ramp-up during an active fault."""
        suppressed_charge = sum(
            max(0.0, float(values[0]))
            for values in solution.charge_kw.values()
            if values
        )
        charge = {
            name: (0.0, *values[1:]) for name, values in solution.charge_kw.items()
        }
        discharge = {
            name: (0.0, *values[1:])
            for name, values in solution.discharge_kw.items()
        }
        setpoints = {
            name: (0.0, *values[1:])
            for name, values in solution.bess_setpoints_kw.items()
        }
        scheduled = dict(solution.flexible_load_scheduled_kw)
        shifted = dict(solution.flexible_load_shifted_kw)
        held_flexible = 0.0
        baselines = solution.flexible_load_baseline_kw
        for load_id, values in scheduled.items():
            shifted_values = shifted.get(load_id, ())
            if shifted_values:
                held_flexible += abs(float(shifted_values[0]))
            baseline_values = baselines.get(load_id, ())
            baseline0 = float(baseline_values[0]) if baseline_values else float(values[0])
            scheduled[load_id] = (baseline0, *values[1:])
            if shifted_values:
                shifted[load_id] = (0.0, *shifted_values[1:])
        shed = list(solution.flexible_load_shed_kw)
        if shed:
            shed[0] = 0.0
        return (
            replace(
                solution,
                charge_kw=charge,
                discharge_kw=discharge,
                bess_setpoints_kw=setpoints,
                flexible_load_shed_kw=tuple(shed),
                flexible_load_scheduled_kw=scheduled,
                flexible_load_shifted_kw=shifted,
            ),
            float(suppressed_charge),
            float(held_flexible),
        )

    def _charge_headroom_kw(self, frame: TelemetryFrame) -> float:
        dt_h = self._config.step_hours
        soc_max = self.effective_soc_max_pct()
        total = 0.0
        for unit in self._feeder_config.bess_units:
            soc = float(
                frame.bess_soc_pct.get(unit.name, self._config.bess.default_initial_soc_pct)
            )
            headroom_kwh = max(0.0, (soc_max - soc) / 100.0 * float(unit.energy_kwh))
            total += min(float(unit.max_kw), headroom_kwh / dt_h)
        return float(total)

    def _build_schedule(
        self,
        frame: TelemetryFrame,
        solution: EmsOptimizationSolution,
        units: Sequence[BessUnitSpec],
    ) -> MicrogridScheduleSnapshot:
        h = self._config.horizon_steps
        dt_h = self._config.step_hours
        eta_c = self._config.bess.charge_efficiency
        eta_d = self._config.bess.discharge_efficiency
        soc_max_effective = self.effective_soc_max_pct()
        soc_state = {
            unit.name: float(
                min(
                    soc_max_effective,
                    max(
                        0.0,
                        frame.bess_soc_pct.get(
                            unit.name, self._config.bess.default_initial_soc_pct
                        ),
                    ),
                )
            )
            for unit in units
        }
        energy_by_name = {unit.name: float(unit.energy_kwh) for unit in units}
        steps: list[MicrogridScheduleStep] = []
        for t in range(h):
            fleet_power = 0.0
            for unit in units:
                ch = solution.charge_kw[unit.name][t]
                dis = solution.discharge_kw[unit.name][t]
                fleet_power += dis - ch
                delta_pct = (
                    dt_h
                    * (eta_c * ch - dis / eta_d)
                    / energy_by_name[unit.name]
                    * 100.0
                )
                soc_state[unit.name] = min(
                    soc_max_effective,
                    max(self._config.bess.soc_min_pct, soc_state[unit.name] + delta_pct),
                )
            mean_soc = (
                sum(soc_state.values()) / len(soc_state) if soc_state else 0.0
            )
            flex_kw = sum(
                values[t]
                for values in solution.flexible_load_scheduled_kw.values()
                if t < len(values)
            )
            wind_pred = (
                solution.predicted_wind_kw[t]
                if t < len(solution.predicted_wind_kw)
                else 0.0
            )
            steps.append(
                MicrogridScheduleStep(
                    step_offset=t,
                    pv_forecast_kw=float(solution.predicted_pv_kw[t]),
                    wind_forecast_kw=float(wind_pred),
                    load_forecast_kw=float(solution.predicted_load_kw[t]),
                    bess_power_kw=float(fleet_power),
                    projected_soc_pct=float(mean_soc),
                    flexible_load_kw=float(flex_kw),
                    projected_grid_import_kw=float(solution.import_kw[t]),
                    tou_tariff_usd_per_kwh=float(
                        solution.tou_prices_usd_per_kwh[t]
                        if t < len(solution.tou_prices_usd_per_kwh)
                        else 0.0
                    ),
                )
            )
        return MicrogridScheduleSnapshot(
            steps=tuple(steps),
            solver_status=(
                "OPTIMAL_BINARY_FALLBACK"
                if solution.solver_used_binary_fallback
                else "OPTIMAL"
            ),
            milp_solve_ms=float(solution.solve_time_ms),
            soc_bounds_ok=bool(solution.soc_bounds_ok),
            inverter_limits_ok=bool(solution.inverter_limits_ok),
            flex_energy_obligation_ok=bool(solution.flex_energy_obligation_ok),
            no_simultaneous_charge_discharge=bool(
                solution.no_simultaneous_charge_discharge
            ),
        )

    # --------------------------------- process ------------------------------ #
    def process(
        self,
        frame: TelemetryFrame,
        state_estimate: StateEstimateResult,
        transformer_risks: Sequence[TransformerRiskEvent],
        *,
        thermal_relief: ThermalReliefDirective | None = None,
        voltage_guard: VoltageGuardDirective | None = None,
        fault_hold: FaultHoldDirective | None = None,
    ) -> DispatchPlanEvent:
        """Produce the optimal ``DispatchPlanEvent`` for one telemetry step.

        Optional cross-module directives from :class:`DecisionFusionEngine`
        steer the rolling-horizon MILP: M1 thermal relief penalises near-term
        import/charging, M4 voltage guard tightens the high-voltage regime from
        WLS limits/reverse flow, and M2 fault hold suppresses non-essential
        step-0 BESS charging and flexible-load ramp-up during active faults.
        """
        dt = self._config.step_hours
        h = self._config.horizon_steps
        legacy_forecast: ForecastHorizonResult = self._forecaster.forecast(frame)
        microgrid_forecast: MicrogridHorizonForecast = (
            self._microgrid_forecaster.forecast(frame)
        )
        if self._wind_enabled:
            predicted_pv_kw = microgrid_forecast.predicted_pv_kw
            predicted_wind = microgrid_forecast.predicted_wind_kw
            predicted_load_kw = microgrid_forecast.predicted_load_kw
        else:
            # Preserve the legacy v1.0 Scenario A/C PV+load physics while still
            # invoking the 6th ONNX plugin every step (its wind channel is
            # enabled whenever microgrid wind mode is active).
            predicted_pv_kw = legacy_forecast.predicted_pv_kw
            predicted_wind = (0.0,) * h
            predicted_load_kw = legacy_forecast.predicted_load_kw
        thermal_limit = self._thermal_limit(frame, transformer_risks)
        voltage_max, voltage_min = self._voltage_extremes(state_estimate)
        voltage_guard_active = bool(voltage_guard and voltage_guard.guard_active)
        if voltage_guard_active and voltage_guard is not None:
            voltage_max = max(float(voltage_max or 0.0), float(voltage_guard.v_max_pu))
            voltage_min = min(
                float(voltage_min) if voltage_min is not None else 2.0,
                float(voltage_guard.v_min_pu),
            )
        units = self._bess_specs(frame)
        baselines = self._flexible_load_baselines()
        fault_hold_active = bool(fault_hold and fault_hold.active)

        optimization_input = EmsOptimizationInput(
            timestamp_utc=frame.timestamp_utc,
            feeder_id=frame.feeder_id,
            predicted_pv_kw=predicted_pv_kw,
            predicted_load_kw=predicted_load_kw,
            bess_units=units,
            thermal_limit=thermal_limit,
            voltage_max_pu=voltage_max,
            voltage_min_pu=voltage_min,
            predicted_wind_kw=predicted_wind,
            flexible_load_specs=self._config.flexible_loads,
            flexible_load_baselines_kw=baselines,
            offline_autonomy=not self._cloud_connected,
            offline_soc_reserve_pct=self._offline_reserve_override_pct,
            peak_event_active=self._tariff_override_mode == "PEAK_EVENT",
            thermal_relief_urgency=(
                thermal_relief.urgency if thermal_relief is not None else None
            ),
            voltage_guard_active=voltage_guard_active,
            reverse_flow_kw=(
                float(voltage_guard.reverse_flow_kw)
                if voltage_guard is not None
                else 0.0
            ),
            fault_hold_active=fault_hold_active,
            soc_max_pct=self.effective_soc_max_pct(),
        )
        solution = self._guard_step0_soc(
            frame, self._optimizer.solve(optimization_input)
        )
        suppressed_charge_kw = 0.0
        held_flexible_kw = 0.0
        thermal_suppressed_charge_kw = 0.0
        if thermal_relief is not None:
            solution, thermal_suppressed_charge_kw = (
                self._apply_thermal_relief_guard(solution)
            )
        if fault_hold_active:
            solution, suppressed_charge_kw, held_flexible_kw = (
                self._apply_fault_hold(solution)
            )
        self._last_solution = solution
        self._last_frame = frame
        self._last_schedule = self._build_schedule(frame, solution, units)

        # -------------------- battery cycle / EFC accounting ---------------- #
        step_throughput_total = 0.0
        fleet_power = 0.0
        for unit in self._feeder_config.bess_units:
            ch0 = solution.charge_kw[unit.name][0]
            dis0 = solution.discharge_kw[unit.name][0]
            throughput = (ch0 + dis0) * dt
            step_throughput_total += throughput
            unit_efc = throughput / (2.0 * float(unit.energy_kwh))
            self._cumulative_efc_by_unit[unit.name] = (
                self._cumulative_efc_by_unit.get(unit.name, 0.0) + unit_efc
            )
        fleet_power = sum(solution.bess_setpoints_kw[unit.name][0] for unit in units)
        self._recent_total_throughput_kwh.append(step_throughput_total)
        if fleet_power > 1e-3:
            self._recent_power_signs.append(1)
        elif fleet_power < -1e-3:
            self._recent_power_signs.append(-1)
        else:
            self._recent_power_signs.append(0)
        efc_per_day_2h = (
            sum(self._recent_total_throughput_kwh)
            / (2.0 * self._total_nominal_energy_kwh)
            * (24.0 / 2.0)
        )
        reversals = 0
        last_sign = 0
        for sign in self._recent_power_signs:
            if sign == 0:
                continue
            if last_sign != 0 and sign != last_sign:
                reversals += 1
            last_sign = sign

        # -------------------- realized step cost accounting ---------------- #
        pv_now = float(sum(frame.pv_outputs_kw.values()))
        if self._wind_enabled:
            if frame.wind_outputs_kw or frame.wind_speed_ms > 0.0:
                wind_speed_now = float(frame.wind_speed_ms)
                wind_now = float(sum(frame.wind_outputs_kw.values()))
                if not frame.wind_outputs_kw and wind_speed_now > 0.0:
                    wind_now = wind_turbine_power_kw(
                        wind_speed_now,
                        rated_kw=self._config.wind.rated_kw,
                        cut_in_ms=self._config.wind.cut_in_ms,
                        rated_ms=self._config.wind.rated_ms,
                        cut_out_ms=self._config.wind.cut_out_ms,
                        air_density_ratio=self._config.wind.air_density_ratio,
                    )
            else:
                wind_speed_now, wind_now = self._fallback_wind(frame)
        else:
            wind_now = 0.0
            wind_speed_now = 0.0
        renewable_available_now = pv_now + wind_now
        renewable_forecast_for_now = renewable_available_now
        if self._last_forecast_routed_kw is not None:
            routed_step, routed_kw = self._last_forecast_routed_kw
            if routed_step == frame.sim_step:
                renewable_forecast_for_now = routed_kw
        next_forecast_renewable = float(predicted_pv_kw[0] + predicted_wind[0])
        self._last_forecast_routed_kw = (
            frame.sim_step + 1,
            next_forecast_renewable,
        )

        step_baseline_import = max(
            0.0,
            solution.predicted_load_kw[0]
            - solution.predicted_pv_kw[0]
            - (solution.predicted_wind_kw[0] if solution.predicted_wind_kw else 0.0),
        )
        step_avoided_import_kwh = max(
            0.0, step_baseline_import - solution.import_kw[0]
        ) * dt
        self._cumulative_cost_usd += solution.energy_cost_step0_usd
        self._cumulative_savings_usd += (
            solution.baseline_energy_cost_step0_usd - solution.energy_cost_step0_usd
        )
        self._cumulative_curtailment_kwh += solution.curtailment_kw[0] * dt
        step_renewable_available_kwh = (
            solution.predicted_pv_kw[0]
            + (solution.predicted_wind_kw[0] if solution.predicted_wind_kw else 0.0)
        ) * dt
        step_renewable_delivered_kwh = max(
            0.0, step_renewable_available_kwh - solution.curtailment_kw[0] * dt
        )
        step_export_renewable = min(
            solution.export_kw[0] * dt, step_renewable_delivered_kwh
        )
        step_self_consumed_kwh = max(
            0.0, step_renewable_delivered_kwh - step_export_renewable
        )
        self._cumulative_renewable_available_kwh += step_renewable_available_kwh
        self._cumulative_renewable_self_consumed_kwh += step_self_consumed_kwh
        self._cumulative_load_kwh += solution.predicted_load_kw[0] * dt
        self._cumulative_avoided_import_kwh += step_avoided_import_kwh
        cumulative_self_consumption_pct = (
            100.0
            * min(
                1.0,
                self._cumulative_renewable_self_consumed_kwh
                / self._cumulative_renewable_available_kwh,
            )
            if self._cumulative_renewable_available_kwh > 1e-9
            else 0.0
        )

        # -------------------- abnormal operating condition ----------------- #
        soc_values = list(frame.bess_soc_pct.values())
        observation = MicrogridOperatingObservation(
            timestamp_utc=frame.timestamp_utc,
            sim_step=frame.sim_step,
            cloud_connected=self._cloud_connected,
            renewable_forecast_kw=renewable_forecast_for_now,
            renewable_actual_kw=renewable_available_now,
            efc_per_day_2h=float(efc_per_day_2h),
            mode_reversals_2h=int(reversals),
            voltage_max_pu=float(voltage_max if voltage_max is not None else 1.0),
            voltage_min_pu=float(voltage_min if voltage_min is not None else 1.0),
            renewable_available_kw=float(renewable_available_now),
            load_kw=float(
                max(
                    0.0,
                    frame.substation_p_kw
                    + pv_now
                    + (wind_now if self._wind_enabled else 0.0)
                    + sum(frame.bess_power_kw.values())
                    - frame.technical_losses_kw,
                )
            ),
            bess_soc_pct=float(
                max(soc_values)
                if soc_values
                else self._config.bess.default_initial_soc_pct
            ),
            soc_max_pct=self.effective_soc_max_pct(),
            bess_charge_headroom_kw=self._charge_headroom_kw(frame),
            curtailment_kw=float(solution.curtailment_kw[0]),
        )
        anomalies = self._classifier.classify(observation)
        primary_condition = self._classifier.primary_condition(anomalies)
        recommendations = tuple(
            dict.fromkeys(event.recommendation for event in anomalies if event.recommendation)
        )
        active_conditions = tuple(event.condition.value for event in anomalies)

        flex_scheduled_total = sum(
            values[0] for values in solution.flexible_load_scheduled_kw.values()
        )
        flex_shifted_total = sum(
            values[0] for values in solution.flexible_load_shifted_kw.values()
        )
        wind_disp0 = (
            solution.wind_dispatched_kw[0]
            if solution.wind_dispatched_kw
            else 0.0
        )
        pv_disp0 = (
            solution.pv_dispatched_kw[0]
            if solution.pv_dispatched_kw
            else max(0.0, solution.predicted_pv_kw[0] - solution.curtailment_kw[0])
        )
        pv_curt0 = solution.pv_curtailed_kw[0] if solution.pv_curtailed_kw else 0.0
        wind_curt0 = solution.wind_curtailed_kw[0] if solution.wind_curtailed_kw else 0.0
        effective_soc_min = solution.effective_soc_min_pct
        cumulative_efc_total = self.cumulative_efc_total
        price0 = (
            solution.tou_prices_usd_per_kwh[0]
            if solution.tou_prices_usd_per_kwh
            else 0.0
        )

        self._last_diagnostics = EmsStepDiagnostics(
            milp_solve_ms=solution.solve_time_ms,
            forecast_latency_ms=microgrid_forecast.inference_latency_ms,
            thermal_limit_kw=solution.thermal_limit_kw,
            thermal_asset_id=thermal_limit.asset_id,
            voltage_regime=solution.voltage_regime,
            bess_step0_setpoints_kw={
                name: values[0] for name, values in solution.bess_setpoints_kw.items()
            },
            projected_end_soc_pct=dict(solution.end_soc_pct),
            peak_import_kw=solution.peak_import_kw,
            uncontrolled_peak_kw=solution.uncontrolled_peak_kw,
            expected_peak_reduction_pct=solution.expected_peak_reduction_pct,
            thermal_headroom_respected=solution.transformer_headroom_respected,
            curtailment_kw=solution.curtailment_kw,
            shed_kw=solution.flexible_load_shed_kw,
            import_kw=solution.import_kw,
            export_kw=solution.export_kw,
            overload_kw=solution.overload_kw,
            pv_available_kw=float(solution.predicted_pv_kw[0]),
            wind_available_kw=float(
                solution.predicted_wind_kw[0] if solution.predicted_wind_kw else 0.0
            ),
            pv_dispatched_kw=float(pv_disp0),
            wind_dispatched_kw=float(wind_disp0),
            pv_curtailed_kw=float(pv_curt0),
            wind_curtailed_kw=float(wind_curt0),
            flexible_load_kw=float(flex_scheduled_total),
            flexible_load_shifted_kw=float(flex_shifted_total),
            flexible_load_energy_obligation_met=bool(solution.energy_obligation_met),
            energy_cost_usd=float(solution.energy_cost_usd),
            baseline_energy_cost_usd=float(solution.baseline_energy_cost_usd),
            cost_savings_usd=float(solution.cost_savings_usd),
            step_energy_cost_usd=float(solution.energy_cost_step0_usd),
            cumulative_cost_usd=float(self._cumulative_cost_usd),
            cumulative_savings_usd=float(self._cumulative_savings_usd),
            renewable_self_consumption_pct=float(cumulative_self_consumption_pct),
            renewable_penetration_pct=float(solution.renewable_penetration_pct),
            total_curtailment_kwh=float(self._cumulative_curtailment_kwh),
            avoided_conventional_import_kwh=float(self._cumulative_avoided_import_kwh),
            bess_efc_cumulative=float(cumulative_efc_total),
            bess_efc_per_day_2h=float(efc_per_day_2h),
            bess_mode_reversals_2h=int(reversals),
            grid_import_kw=float(solution.import_kw[0]),
            grid_export_kw=float(solution.export_kw[0]),
            tou_price_usd_per_kwh=float(price0),
            effective_soc_min_pct=float(effective_soc_min),
            effective_soc_max_pct=float(solution.effective_soc_max_pct),
            operating_condition=primary_condition.value,
            active_conditions=active_conditions,
            recommendations=recommendations,
            anomalies=anomalies,
            offline_autonomy_active=not self._cloud_connected,
            solver_used_binary_fallback=bool(solution.solver_used_binary_fallback),
            forecast_plugin_id="microgrid_renewable_forecast",
            microgrid_forecast_latency_ms=float(microgrid_forecast.inference_latency_ms),
            thermal_relief_active=thermal_relief is not None,
            thermal_relief_suppressed_charge_kw=float(thermal_suppressed_charge_kw),
            voltage_guard_active=voltage_guard_active,
            fault_hold_active=fault_hold_active,
            fault_hold_suppressed_charge_kw=float(suppressed_charge_kw),
            fault_hold_held_flexible_kw=float(held_flexible_kw),
        )

        plan = DispatchPlanEvent(
            timestamp_utc=frame.timestamp_utc,
            sim_step=frame.sim_step,
            feeder_id=frame.feeder_id,
            horizon_steps=self._config.horizon_steps,
            bess_setpoints_kw={
                name: list(values) for name, values in solution.bess_setpoints_kw.items()
            },
            flexible_load_shed_kw={
                self._config.constraints.flexible_load_id: list(
                    solution.flexible_load_shed_kw
                )
            },
            predicted_pv_kw=list(solution.predicted_pv_kw),
            predicted_load_kw=list(solution.predicted_load_kw),
            expected_curtailment_kwh=solution.expected_curtailment_kwh,
            expected_peak_reduction_pct=solution.expected_peak_reduction_pct,
            transformer_headroom_respected=solution.transformer_headroom_respected,
            solve_time_ms=solution.solve_time_ms,
            predicted_wind_kw=list(solution.predicted_wind_kw),
            flexible_load_baseline_kw={
                name: list(values)
                for name, values in solution.flexible_load_baseline_kw.items()
            },
            flexible_load_scheduled_kw={
                name: list(values)
                for name, values in solution.flexible_load_scheduled_kw.items()
            },
            flexible_load_shifted_kw={
                name: list(values)
                for name, values in solution.flexible_load_shifted_kw.items()
            },
            energy_cost_usd=float(solution.energy_cost_usd),
            baseline_energy_cost_usd=float(solution.baseline_energy_cost_usd),
            cost_savings_usd=float(solution.cost_savings_usd),
            renewable_self_consumption_pct=float(cumulative_self_consumption_pct),
            renewable_penetration_pct=float(solution.renewable_penetration_pct),
            total_curtailment_kwh=float(solution.expected_curtailment_kwh),
            avoided_conventional_import_kwh=float(
                solution.avoided_conventional_import_kwh
            ),
            bess_efc_cumulative=float(cumulative_efc_total),
            operating_condition=primary_condition.value,
        )
        self._last_plan = plan
        return plan

    # --------------------------- status snapshot --------------------------- #
    def status_snapshot(self) -> MicrogridStatusSnapshot:
        diag = self._last_diagnostics
        frame = self._last_frame
        feeder_id = (
            frame.feeder_id
            if frame is not None
            else (self._feeder_config.feeder_id if self._feeder_config else "")
        )
        if diag is None:
            condition = (
                MicrogridOperatingCondition.NORMAL_GRID_CONNECTED.value
                if self._cloud_connected
                else MicrogridOperatingCondition.AUTONOMOUS_OFFLINE_MODE.value
            )
            default_recs = (
                ()
                if self._cloud_connected
                else ("Offline autonomy active - local ONNX + MILP dispatch.",)
            )
            return MicrogridStatusSnapshot(
                feeder_id=feeder_id,
                timestamp_utc=None,
                sim_step=0,
                cloud_connected=self._cloud_connected,
                offline_autonomy_active=not self._cloud_connected,
                operating_condition=condition,
                pv_available_kw=0.0,
                pv_dispatched_kw=0.0,
                wind_available_kw=0.0,
                wind_dispatched_kw=0.0,
                total_load_kw=0.0,
                flexible_load_kw=0.0,
                flexible_load_shifted_kw=0.0,
                bess_soc_pct=self._config.bess.default_initial_soc_pct,
                bess_power_kw=0.0,
                bess_efc_cumulative=self.cumulative_efc_total,
                bess_soc_min_effective_pct=self.effective_soc_min_pct(),
                grid_import_kw=0.0,
                tou_tariff_usd_per_kwh=0.0,
                cumulative_cost_usd=float(self._cumulative_cost_usd),
                cumulative_savings_usd=float(self._cumulative_savings_usd),
                renewable_self_consumption_pct=0.0,
                total_curtailment_kwh=float(self._cumulative_curtailment_kwh),
                milp_solve_ms=0.0,
                active_recommendations=default_recs,
                active_conditions=(condition,),
                wind_enabled=self._wind_enabled,
                tariff_override_mode=self._tariff_override_mode,
                energy_obligation_met=True,
                optimization_horizon_cost_usd=0.0,
                optimization_horizon_savings_usd=0.0,
            )
        soc_values = list(frame.bess_soc_pct.values()) if frame is not None else []
        mean_soc = statistics.mean(soc_values) if soc_values else 0.0
        return MicrogridStatusSnapshot(
            feeder_id=feeder_id,
            timestamp_utc=frame.timestamp_utc if frame is not None else None,
            sim_step=frame.sim_step if frame is not None else 0,
            cloud_connected=self._cloud_connected,
            offline_autonomy_active=not self._cloud_connected,
            operating_condition=diag.operating_condition,
            pv_available_kw=diag.pv_available_kw,
            pv_dispatched_kw=diag.pv_dispatched_kw,
            wind_available_kw=diag.wind_available_kw,
            wind_dispatched_kw=diag.wind_dispatched_kw,
            total_load_kw=float(
                (frame.substation_p_kw + sum(frame.pv_outputs_kw.values())
                 + sum(frame.wind_outputs_kw.values())
                 + sum(frame.bess_power_kw.values())
                 - frame.technical_losses_kw)
                if frame is not None
                else 0.0
            ),
            flexible_load_kw=diag.flexible_load_kw,
            flexible_load_shifted_kw=diag.flexible_load_shifted_kw,
            bess_soc_pct=float(mean_soc),
            bess_power_kw=float(sum(diag.bess_step0_setpoints_kw.values())),
            bess_efc_cumulative=diag.bess_efc_cumulative,
            bess_soc_min_effective_pct=diag.effective_soc_min_pct,
            grid_import_kw=diag.grid_import_kw,
            tou_tariff_usd_per_kwh=diag.tou_price_usd_per_kwh,
            cumulative_cost_usd=diag.cumulative_cost_usd,
            cumulative_savings_usd=diag.cumulative_savings_usd,
            renewable_self_consumption_pct=diag.renewable_self_consumption_pct,
            total_curtailment_kwh=diag.total_curtailment_kwh,
            milp_solve_ms=diag.milp_solve_ms,
            active_recommendations=diag.recommendations,
            active_conditions=diag.active_conditions,
            wind_enabled=self._wind_enabled,
            tariff_override_mode=self._tariff_override_mode,
            energy_obligation_met=diag.flexible_load_energy_obligation_met,
            optimization_horizon_cost_usd=diag.energy_cost_usd,
            optimization_horizon_savings_usd=diag.cost_savings_usd,
            microgrid_forecast_latency_ms=diag.microgrid_forecast_latency_ms,
        )


# --------------------------------------------------------------------------- #
# Long-horizon closed-loop simulation helper
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class ClosedLoopSummary:
    """Aggregate verification metrics of a multi-day closed-loop EMS rollout."""

    steps: int
    soc_violations: int
    inverter_violations: int
    simultaneous_charge_discharge_steps: int
    median_solve_ms: float
    max_solve_ms: float
    min_soc_pct: float
    max_soc_pct: float
    final_soc_pct: dict[str, float]
    baseline_peak_import_kw: float
    ems_peak_import_kw: float
    peak_reduction_pct: float
    planned_shed_kwh: float
    planned_curtailment_kwh: float


def simulate_7day_closed_loop(
    config: RenewableEmsConfig,
    feeder_config_path: str | Path,
    plugin_host: OnnxPluginHost,
    *,
    seed: int = 20260301,
    days: int = 7,
    base_load_kw: float = 3500.0,
    transformer_rated_kva: float = 5000.0,
    project_root: Path | None = None,
) -> ClosedLoopSummary:
    """Roll out the full Module 3 loop over ``days`` of synthetic profiles."""
    feeder = load_feeder_config(feeder_config_path)
    pv_nameplate_kw = sum(unit.rated_kw for unit in feeder.pv_units)
    forecaster = PvLoadForecaster(
        config,
        plugin_host,
        pv_nameplate_kw=pv_nameplate_kw,
        base_load_kw=base_load_kw,
        project_root=project_root,
    )
    microgrid_forecaster = MicrogridRenewableForecaster(
        config,
        plugin_host,
        pv_nameplate_kw=pv_nameplate_kw,
        base_load_kw=base_load_kw,
        project_root=project_root,
    )
    optimizer = RollingHorizonOptimizer(config)
    coordinator = RenewableEmsCoordinator(
        config,
        feeder,
        forecaster,
        optimizer,
        microgrid_forecaster=microgrid_forecaster,
    )

    profiles = generate_training_profiles(seed, days, step_minutes=config.step_minutes)
    steps = profiles.pv_norm.size
    start = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    step_delta = timedelta(minutes=config.step_minutes)
    dt_h = config.step_hours
    eta_c = config.bess.charge_efficiency
    eta_d = config.bess.discharge_efficiency
    pf = config.constraints.assumed_power_factor
    soc_min = config.bess.soc_min_pct
    soc_max = config.bess.soc_max_pct

    soc = {unit.name: config.bess.default_initial_soc_pct for unit in feeder.bess_units}
    pending_charge = {unit.name: 0.0 for unit in feeder.bess_units}
    pending_discharge = {unit.name: 0.0 for unit in feeder.bess_units}

    soc_violations = 0
    inverter_violations = 0
    simultaneous_steps = 0
    solve_times: list[float] = []
    baseline_peak = 0.0
    ems_peak = 0.0
    planned_shed_kwh = 0.0
    planned_curtailment_kwh = 0.0
    min_soc_seen = 100.0
    max_soc_seen = 0.0

    for step in range(steps):
        timestamp = start + step_delta * step
        pv_kw = float(profiles.pv_norm[step]) * pv_nameplate_kw
        gross_load_kw = float(profiles.load_norm[step]) * base_load_kw

        applied: dict[str, float] = {}
        for unit in feeder.bess_units:
            pch = pending_charge[unit.name]
            pdis = pending_discharge[unit.name]
            if pch > 1e-6 and pdis > 1e-6:
                simultaneous_steps += 1
            delta_kwh = (eta_c * pch - pdis / eta_d) * dt_h
            soc[unit.name] += delta_kwh / unit.energy_kwh * 100.0
            if not (soc_min - 1e-6 <= soc[unit.name] <= soc_max + 1e-6):
                soc_violations += 1
            applied[unit.name] = pdis - pch
            if abs(applied[unit.name]) > unit.max_kw + 1e-6:
                inverter_violations += 1
            min_soc_seen = min(min_soc_seen, soc[unit.name])
            max_soc_seen = max(max_soc_seen, soc[unit.name])

        bess_total = sum(applied.values())
        losses_kw = 0.02 * gross_load_kw
        substation_kw = gross_load_kw + losses_kw - pv_kw - bess_total
        load_kva = max(0.0, substation_kw) / pf
        thermal_reading = TransformerSensorReading(
            asset_id="sub",
            load_kva=load_kva,
            rated_kva=transformer_rated_kva,
            load_factor_k=load_kva / transformer_rated_kva,
            phase_currents_a=[load_kva / 4.16 / 1.732] * 3,
            phase_unbalance_pct=0.0,
            ambient_temp_c=float(profiles.ambient_c[step]),
            top_oil_temp_c=60.0,
            hot_spot_temp_c=80.0,
            aging_factor_faa=0.1,
        )
        frame = TelemetryFrame(
            frame_id=f"closed-loop-step-{step:05d}",
            timestamp_utc=timestamp,
            sim_step=step,
            dt_seconds=config.step_minutes * 60.0,
            feeder_id="ieee123",
            substation_p_kw=substation_kw,
            substation_q_kvar=0.0,
            technical_losses_kw=losses_kw,
            bus_measurements={},
            branch_currents_a={},
            transformers={"sub": thermal_reading},
            smart_meters={},
            pv_outputs_kw={"pv": pv_kw},
            bess_soc_pct=dict(soc),
            bess_power_kw=dict(applied),
            switch_states={},
            ambient_temp_c=float(profiles.ambient_c[step]),
            sensor_observability_pct=0.0,
        )
        state_estimate = StateEstimateResult(
            timestamp_utc=timestamp,
            sim_step=step,
            feeder_id="ieee123",
            converged=True,
            estimated_voltages_pu={"bus": {1: 1.0}},
            estimated_angles_deg={},
            voltage_rmse_pu=None,
            max_normalized_residual=0.0,
            bad_data_flags=[],
            observability_pct=100.0,
            solve_time_ms=0.0,
        )
        risk = TransformerRiskEvent(
            timestamp_utc=timestamp,
            sim_step=step,
            asset_id="sub",
            load_factor_k=load_kva / transformer_rated_kva,
            top_oil_c=60.0,
            hot_spot_c=80.0,
            thermal_residual_c=0.0,
            rate_of_rise_c_per_min=0.0,
            aging_factor_faa=0.1,
            anomaly_score=0.0,
            risk_level=RiskLevel.NORMAL,
            recommended_headroom_kva=max(0.0, transformer_rated_kva - load_kva),
            inspection_action="routine",
            inference_latency_ms=0.0,
        )

        coordinator.process(frame, state_estimate, [risk])
        solution = coordinator.last_solution
        assert solution is not None
        for unit in feeder.bess_units:
            pending_charge[unit.name] = solution.charge_kw[unit.name][0]
            pending_discharge[unit.name] = solution.discharge_kw[unit.name][0]
        planned_shed_kwh += solution.flexible_load_shed_kw[0] * dt_h
        planned_curtailment_kwh += solution.curtailment_kw[0] * dt_h
        solve_times.append(solution.solve_time_ms)
        baseline_peak = max(baseline_peak, max(0.0, gross_load_kw - pv_kw))
        ems_peak = max(ems_peak, max(0.0, substation_kw))

    reduction = (
        max(0.0, (baseline_peak - ems_peak) / baseline_peak * 100.0)
        if baseline_peak > 1e-6
        else 0.0
    )
    return ClosedLoopSummary(
        steps=steps,
        soc_violations=soc_violations,
        inverter_violations=inverter_violations,
        simultaneous_charge_discharge_steps=simultaneous_steps,
        median_solve_ms=float(statistics.median(solve_times)) if solve_times else 0.0,
        max_solve_ms=float(max(solve_times)) if solve_times else 0.0,
        min_soc_pct=float(min_soc_seen),
        max_soc_pct=float(max_soc_seen),
        final_soc_pct={name: float(value) for name, value in soc.items()},
        baseline_peak_import_kw=float(baseline_peak),
        ems_peak_import_kw=float(ems_peak),
        peak_reduction_pct=float(reduction),
        planned_shed_kwh=float(planned_shed_kwh),
        planned_curtailment_kwh=float(planned_curtailment_kwh),
    )
