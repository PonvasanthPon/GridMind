"""Module 3 coordinator - ONNX forecast -> HiGHS MILP -> ``DispatchPlanEvent``.

:class:`RenewableEmsCoordinator` couples Module 3's forecaster and optimizer to
the live telemetry stream:

1. the ONNX forecaster observes the telemetry frame and predicts the next
   ``horizon_steps`` of PV generation and gross feeder load;
2. the head-of-feeder (largest ``load_kva``) transformer's Module 1 risk event
   becomes the thermal ceiling and Module 4's estimated voltage extremes select
   the voltage-margin regime;
3. the HiGHS MILP produces the optimal BESS setpoints, flexible-load shedding
   and PV curtailment, validated and emitted as a :class:`DispatchPlanEvent`.

:func:`simulate_7day_closed_loop` is a self-contained, efficiency-consistent
rollout helper used to prove BESS state-of-charge / inverter bounds over long
horizons and to compare the EMS against an uncontrolled baseline.
"""

import statistics
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from gridmind.edge_runtime import OnnxPluginHost
from gridmind.modules.renewable_ems.config import RenewableEmsConfig
from gridmind.modules.renewable_ems.forecaster import (
    ForecastHorizonResult,
    PvLoadForecaster,
    generate_training_profiles,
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
    RiskLevel,
    StateEstimateResult,
    TelemetryFrame,
    TransformerRiskEvent,
    TransformerSensorReading,
)
from gridmind.simulation.opendss_engine import (
    FeederConfig,
    PowerFlowSnapshot,
    load_feeder_config,
)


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


class RenewableEmsCoordinator:
    """Forecast -> thermal/voltage coupling -> MILP -> ``DispatchPlanEvent``."""

    def __init__(
        self,
        config: RenewableEmsConfig,
        feeder_config: FeederConfig,
        forecaster: PvLoadForecaster,
        optimizer: RollingHorizonOptimizer,
    ) -> None:
        self._config = config
        self._feeder_config = feeder_config
        self._forecaster = forecaster
        self._optimizer = optimizer
        self._last_diagnostics: EmsStepDiagnostics | None = None
        self._last_solution: EmsOptimizationSolution | None = None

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
        """Build a coordinator from a feeder YAML + converged base-case snapshot.

        ``pv_nameplate_kw`` is the summed PV nameplate rating of the feeder and
        ``base_load_kw`` is the base-case gross feeder load
        (``substation_p_kw - total_losses_kw`` with zero PV/BESS output).
        """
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
        optimizer = RollingHorizonOptimizer(config)
        return cls(config, feeder_config, forecaster, optimizer)

    # ------------------------------ properties ----------------------------- #
    @property
    def config(self) -> RenewableEmsConfig:
        return self._config

    @property
    def forecaster(self) -> PvLoadForecaster:
        return self._forecaster

    @property
    def optimizer(self) -> RollingHorizonOptimizer:
        return self._optimizer

    @property
    def last_diagnostics(self) -> EmsStepDiagnostics | None:
        return self._last_diagnostics

    @property
    def last_solution(self) -> EmsOptimizationSolution | None:
        return self._last_solution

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
            units.append(
                BessUnitSpec(
                    name=bess.name,
                    max_kw=float(bess.max_kw),
                    energy_kwh=float(bess.energy_kwh),
                    soc_pct=soc,
                )
            )
        return tuple(units)

    def _guard_step0_soc(
        self,
        frame: TelemetryFrame,
        solution: EmsOptimizationSolution,
    ) -> EmsOptimizationSolution:
        """Clamp step-0 charging so telemetry SoC cannot exceed ``soc_max_pct``.

        The MILP accounts charging with ``charge_efficiency`` while live plant
        telemetry may track SoC on a lossless basis; capping the step-0 charge
        with the lossless gain as an upper bound keeps the BESS inside its SoC
        band under either accounting convention.
        """
        dt_h = self._config.step_hours
        soc_max = self._config.bess.soc_max_pct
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

    # --------------------------------- process ------------------------------ #
    def process(
        self,
        frame: TelemetryFrame,
        state_estimate: StateEstimateResult,
        transformer_risks: Sequence[TransformerRiskEvent],
    ) -> DispatchPlanEvent:
        """Produce the optimal ``DispatchPlanEvent`` for one telemetry step."""
        forecast: ForecastHorizonResult = self._forecaster.forecast(frame)
        thermal_limit = self._thermal_limit(frame, transformer_risks)
        voltage_max, voltage_min = self._voltage_extremes(state_estimate)

        optimization_input = EmsOptimizationInput(
            timestamp_utc=frame.timestamp_utc,
            feeder_id=frame.feeder_id,
            predicted_pv_kw=forecast.predicted_pv_kw,
            predicted_load_kw=forecast.predicted_load_kw,
            bess_units=self._bess_specs(frame),
            thermal_limit=thermal_limit,
            voltage_max_pu=voltage_max,
            voltage_min_pu=voltage_min,
        )
        solution = self._guard_step0_soc(frame, self._optimizer.solve(optimization_input))
        self._last_solution = solution
        self._last_diagnostics = EmsStepDiagnostics(
            milp_solve_ms=solution.solve_time_ms,
            forecast_latency_ms=forecast.inference_latency_ms,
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
        )

        return DispatchPlanEvent(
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
            predicted_pv_kw=list(forecast.predicted_pv_kw),
            predicted_load_kw=list(forecast.predicted_load_kw),
            expected_curtailment_kwh=solution.expected_curtailment_kwh,
            expected_peak_reduction_pct=solution.expected_peak_reduction_pct,
            transformer_headroom_respected=solution.transformer_headroom_respected,
            solve_time_ms=solution.solve_time_ms,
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
    """Roll out the full Module 3 loop over ``days`` of synthetic profiles.

    The state-of-charge update follows the exact MILP energy dynamics
    (``dE = dt * (eta_c * Pch - Pdis / eta_d)``), so bound violations can only
    occur if the optimizer itself misbehaves.
    """
    feeder = load_feeder_config(feeder_config_path)
    pv_nameplate_kw = sum(unit.rated_kw for unit in feeder.pv_units)
    forecaster = PvLoadForecaster(
        config,
        plugin_host,
        pv_nameplate_kw=pv_nameplate_kw,
        base_load_kw=base_load_kw,
        project_root=project_root,
    )
    optimizer = RollingHorizonOptimizer(config)
    coordinator = RenewableEmsCoordinator(config, feeder, forecaster, optimizer)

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
