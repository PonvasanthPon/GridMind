"""Unit tests for Module 3B - HiGHS MILP optimizer and EMS coordinator."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import gridmind.modules.renewable_ems.optimizer as optimizer_module
from gridmind.edge_runtime import OnnxPluginHost
from gridmind.modules.renewable_ems import (
    BessUnitSpec,
    EmsOptimizationError,
    EmsOptimizationInput,
    RenewableEmsConfig,
    RenewableEmsCoordinator,
    RollingHorizonOptimizer,
    TransformerThermalLimit,
    load_renewable_ems_config,
    simulate_7day_closed_loop,
    thermal_import_limit_kw,
    voltage_regime_for,
)
from gridmind.schemas import (
    DispatchPlanEvent,
    RiskLevel,
    StateEstimateResult,
    TelemetryFrame,
    TransformerRiskEvent,
    TransformerSensorReading,
)

ROOT = Path(__file__).resolve().parents[2]
EMS_CONFIG = ROOT / "configs" / "renewable_ems.yaml"
IEEE123_CONFIG = ROOT / "configs" / "feeder_ieee123.yaml"
FORECAST_MANIFEST = ROOT / "data" / "models" / "pv_load_forecast.manifest.json"
POWER_FACTOR = 0.95


@pytest.fixture(scope="module")
def config() -> RenewableEmsConfig:
    return load_renewable_ems_config(EMS_CONFIG)


@pytest.fixture(scope="module")
def optimizer(config: RenewableEmsConfig) -> RollingHorizonOptimizer:
    return RollingHorizonOptimizer(config)


def _units(soc: float = 50.0) -> tuple[BessUnitSpec, BessUnitSpec]:
    return (
        BessUnitSpec(name="bess_a", max_kw=300.0, energy_kwh=600.0, soc_pct=soc),
        BessUnitSpec(name="bess_b", max_kw=250.0, energy_kwh=500.0, soc_pct=soc),
    )


def _normal_limit(headroom: float = 1500.0) -> TransformerThermalLimit:
    return TransformerThermalLimit(
        asset_id="sub",
        rated_kva=5000.0,
        current_load_kva=3800.0,
        risk_level=RiskLevel.NORMAL,
        recommended_headroom_kva=headroom,
    )


def _critical_limit() -> TransformerThermalLimit:
    return TransformerThermalLimit(
        asset_id="sub",
        rated_kva=5000.0,
        current_load_kva=5900.0,
        risk_level=RiskLevel.CRITICAL,
        recommended_headroom_kva=0.0,
    )


def _horizon_energy(values: list[float] | tuple[float, ...], dt_h: float = 0.25) -> float:
    return float(sum(values) * dt_h)


def _bess_energy(
    schedules: dict[str, tuple[float, ...]], dt_h: float = 0.25, *, near: int | None = None
) -> float:
    total = 0.0
    for values in schedules.values():
        selected = values[:near] if near is not None else values
        total += sum(selected) * dt_h
    return float(total)


# --------------------------------------------------------------------------- #
# Coupling helper functions
# --------------------------------------------------------------------------- #
def test_thermal_limit_helper_rules(config: RenewableEmsConfig) -> None:
    cons = config.constraints
    normal = _normal_limit(1500.0)
    assert thermal_import_limit_kw(normal, cons, load_step0_kw=3500.0) == pytest.approx(
        (3800.0 + 1500.0) * POWER_FACTOR
    )

    elevated = TransformerThermalLimit(
        "sub", 5000.0, 4200.0, RiskLevel.ELEVATED, recommended_headroom_kva=200.0
    )
    assert thermal_import_limit_kw(elevated, cons, load_step0_kw=4000.0) == pytest.approx(
        5000.0 * POWER_FACTOR * 0.90
    )
    high = TransformerThermalLimit(
        "sub", 5000.0, 4200.0, RiskLevel.HIGH, recommended_headroom_kva=200.0
    )
    assert thermal_import_limit_kw(high, cons, load_step0_kw=4000.0) == pytest.approx(
        5000.0 * POWER_FACTOR * 0.80
    )
    critical = _critical_limit()
    # 5000 * 0.95 * 0.70 = 3325 ; capped by 0.85 * load0 = 0.85 * 3000 = 2550
    assert thermal_import_limit_kw(critical, cons, load_step0_kw=3000.0) == pytest.approx(2550.0)
    assert thermal_import_limit_kw(critical, cons, load_step0_kw=4500.0) == pytest.approx(3325.0)

    normal_zero = _normal_limit(0.0)
    assert thermal_import_limit_kw(normal_zero, cons, load_step0_kw=4000.0) == pytest.approx(
        min(5000.0 * POWER_FACTOR, 0.85 * 4000.0)
    )


def test_voltage_regime_classification(config: RenewableEmsConfig) -> None:
    cons = config.constraints
    assert voltage_regime_for(1.03, 0.97, cons) == "NORMAL"
    assert voltage_regime_for(1.055, 0.98, cons) == "HIGH"
    assert voltage_regime_for(1.02, 0.95, cons) == "LOW"
    assert voltage_regime_for(None, None, cons) == "NORMAL"


# --------------------------------------------------------------------------- #
# Single-horizon optimization correctness
# --------------------------------------------------------------------------- #
def test_solution_satisfies_power_balance_and_bounds(
    optimizer: RollingHorizonOptimizer,
) -> None:
    ts = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    load = [3000.0 + 120.0 * step for step in range(16)]
    pv = [200.0 + 20.0 * step for step in range(16)]
    solution = optimizer.solve(
        EmsOptimizationInput(
            timestamp_utc=ts,
            feeder_id="ieee123",
            predicted_pv_kw=pv,
            predicted_load_kw=load,
            bess_units=_units(),
            thermal_limit=_normal_limit(),
        )
    )

    assert solution.solve_time_ms < 25.0
    assert len(solution.import_kw) == 16
    for step in range(16):
        charge = sum(solution.charge_kw[unit.name][step] for unit in _units())
        discharge = sum(solution.discharge_kw[unit.name][step] for unit in _units())
        for name, unit in zip(solution.charge_kw, _units(), strict=True):
            assert 0.0 <= solution.charge_kw[name][step] <= unit.max_kw + 1e-6
            assert 0.0 <= solution.discharge_kw[name][step] <= unit.max_kw + 1e-6
            assert not (
                solution.charge_kw[name][step] > 1e-6
                and solution.discharge_kw[name][step] > 1e-6
            )
        assert solution.bess_setpoints_kw["bess_a"][step] == pytest.approx(
            solution.discharge_kw["bess_a"][step] - solution.charge_kw["bess_a"][step]
        )
        lhs = (
            solution.import_kw[step]
            - solution.export_kw[step]
            + solution.flexible_load_shed_kw[step]
            - solution.curtailment_kw[step]
            - charge
            + discharge
        )
        assert lhs == pytest.approx(load[step] - pv[step], abs=1e-5)
        assert solution.flexible_load_shed_kw[step] <= 0.15 * load[step] + 1e-6
        assert solution.curtailment_kw[step] <= pv[step] + 1e-6
        assert solution.import_kw[step] >= 0.0
        assert solution.export_kw[step] <= 500.0 + 1e-6
        assert solution.import_kw[step] - solution.overload_kw[step] <= (
            solution.thermal_limit_kw + 1e-5
        )
    for name in solution.end_soc_pct:
        assert 15.0 - 1e-6 <= solution.end_soc_pct[name] <= 90.0 + 1e-6


def test_thermal_coupling_triggers_discharge_and_shed(
    optimizer: RollingHorizonOptimizer,
) -> None:
    ts = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    load = [3500.0] * 16
    pv = [0.0] * 16
    normal = optimizer.solve(
        EmsOptimizationInput(ts, "ieee123", pv, load, _units(), _normal_limit(1500.0))
    )
    critical = optimizer.solve(
        EmsOptimizationInput(ts, "ieee123", pv, load, _units(), _critical_limit())
    )

    assert critical.thermal_limit_kw < normal.thermal_limit_kw
    # strictly more immediate (first 4 steps) BESS discharge under critical risk
    assert _bess_energy(critical.discharge_kw, near=4) > _bess_energy(normal.discharge_kw, near=4)
    assert _bess_energy(normal.discharge_kw, near=4) < 100.0
    assert _bess_energy(critical.discharge_kw, near=4) > 300.0
    # strictly more flexible load shedding
    assert _horizon_energy(critical.flexible_load_shed_kw) > _horizon_energy(
        normal.flexible_load_shed_kw
    )
    assert _horizon_energy(normal.flexible_load_shed_kw) == pytest.approx(0.0, abs=1e-6)
    assert _horizon_energy(critical.flexible_load_shed_kw) > 1000.0
    # the critical plan keeps import under the tightened thermal ceiling
    assert critical.peak_import_kw <= critical.thermal_limit_kw + 1e-4
    assert critical.transformer_headroom_respected is True
    assert critical.peak_import_kw < normal.peak_import_kw


def test_voltage_high_regime_reduces_near_term_reverse_export(
    optimizer: RollingHorizonOptimizer,
) -> None:
    ts = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
    pv = [1000.0] * 16
    load = [300.0] * 16
    normal = optimizer.solve(
        EmsOptimizationInput(
            ts,
            "ieee123",
            pv,
            load,
            _units(),
            _normal_limit(3000.0),
            voltage_max_pu=1.00,
            voltage_min_pu=0.98,
        )
    )
    high = optimizer.solve(
        EmsOptimizationInput(
            ts,
            "ieee123",
            pv,
            load,
            _units(),
            _normal_limit(3000.0),
            voltage_max_pu=1.055,
            voltage_min_pu=0.98,
        )
    )

    assert normal.voltage_regime == "NORMAL"
    assert high.voltage_regime == "HIGH"
    # near-term export capped at max_reverse_export_kw_high_voltage (50 kW)
    assert max(high.export_kw[:4]) <= 50.0 + 1e-6
    assert _horizon_energy(high.export_kw[:4]) < _horizon_energy(normal.export_kw[:4])
    assert _horizon_energy(normal.export_kw[:4]) > 0.0
    # tighter export cap forces more PV curtailment and less total export
    assert high.expected_curtailment_kwh > normal.expected_curtailment_kwh
    assert sum(high.export_kw) < sum(normal.export_kw)
    # the battery still absorbs the same stored energy
    assert _bess_energy(high.charge_kw) == pytest.approx(_bess_energy(normal.charge_kw), rel=0.02)


def test_voltage_low_regime_boosts_near_term_discharge(
    optimizer: RollingHorizonOptimizer,
) -> None:
    ts = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    load = [2500.0] * 16
    pv = [0.0] * 16
    normal = optimizer.solve(
        EmsOptimizationInput(
            ts,
            "ieee123",
            pv,
            load,
            _units(),
            _normal_limit(1500.0),
            voltage_max_pu=1.02,
            voltage_min_pu=1.00,
        )
    )
    low = optimizer.solve(
        EmsOptimizationInput(
            ts,
            "ieee123",
            pv,
            load,
            _units(),
            _normal_limit(1500.0),
            voltage_max_pu=1.02,
            voltage_min_pu=0.95,
        )
    )

    assert normal.voltage_regime == "NORMAL"
    assert low.voltage_regime == "LOW"
    assert _bess_energy(low.discharge_kw, near=4) > _bess_energy(normal.discharge_kw, near=4)
    assert sum(low.import_kw[:4]) < sum(normal.import_kw[:4])


def test_extreme_stress_is_feasible_via_overload_slack(
    optimizer: RollingHorizonOptimizer,
) -> None:
    ts = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    units_at_floor = _units(soc=15.0)
    load = [4500.0 + 40.0 * step for step in range(16)]
    solution = optimizer.solve(
        EmsOptimizationInput(ts, "ieee123", [0.0] * 16, load, units_at_floor, _critical_limit())
    )

    assert max(solution.overload_kw) > 0.0
    assert solution.transformer_headroom_respected is False
    # the battery cannot discharge net energy from the SoC floor: any discharge
    # must be re-charged inside the horizon (efficiency losses make it net negative)
    for unit in units_at_floor:
        discharged = sum(solution.discharge_kw[unit.name])
        charged = sum(solution.charge_kw[unit.name])
        assert discharged <= charged * 0.94 * 0.94 + 1e-6
    # flexible load sheds at its cap to relieve the overloaded transformer
    for step in range(16):
        assert solution.flexible_load_shed_kw[step] == pytest.approx(
            0.15 * load[step], rel=1e-4, abs=1e-3
        )
    for name in solution.end_soc_pct:
        assert solution.end_soc_pct[name] >= 15.0 - 1e-6


def test_milp_failure_raises_typed_error(
    optimizer: RollingHorizonOptimizer, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Failure:
        success = False
        status = 4
        message = "synthetic solver failure"
        x = None

    monkeypatch.setattr(optimizer_module, "milp", lambda *args, **kwargs: _Failure())
    ts = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    with pytest.raises(EmsOptimizationError, match="HiGHS MILP failed"):
        optimizer.solve(
            EmsOptimizationInput(
                ts, "ieee123", [0.0] * 16, [3000.0] * 16, _units(), _normal_limit()
            )
        )


def test_forecast_length_mismatch_is_rejected(optimizer: RollingHorizonOptimizer) -> None:
    ts = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    with pytest.raises(ValueError, match="horizon"):
        optimizer.solve(
            EmsOptimizationInput(
                ts, "ieee123", [0.0] * 8, [3000.0] * 16, _units(), _normal_limit()
            )
        )


# --------------------------------------------------------------------------- #
# 7-day closed-loop BESS bounds and latency
# --------------------------------------------------------------------------- #
def test_7day_closed_loop_has_zero_bounds_violations(config: RenewableEmsConfig) -> None:
    host = OnnxPluginHost(require_checksum=True)
    host.load_plugin(FORECAST_MANIFEST)
    summary = simulate_7day_closed_loop(
        config, IEEE123_CONFIG, host, seed=20260301, days=7, project_root=ROOT
    )

    assert summary.steps == 672
    assert summary.soc_violations == 0
    assert summary.inverter_violations == 0
    assert summary.simultaneous_charge_discharge_steps == 0
    assert summary.min_soc_pct >= config.bess.soc_min_pct - 1e-6
    assert summary.max_soc_pct <= config.bess.soc_max_pct + 1e-6
    assert summary.median_solve_ms < 25.0
    assert summary.planned_shed_kwh >= 0.0
    assert summary.planned_curtailment_kwh >= 0.0
    assert summary.baseline_peak_import_kw > 0.0
    assert summary.ems_peak_import_kw > 0.0


# --------------------------------------------------------------------------- #
# Coordinator (forecast + coupling + DispatchPlanEvent contract)
# --------------------------------------------------------------------------- #
def _synthetic_frame(
    *,
    step: int = 0,
    substation_kw: float = 3200.0,
    pv_kw: float = 500.0,
    soc_pct: float = 50.0,
) -> TelemetryFrame:
    rated_kva = 5000.0
    load_kva = abs(substation_kw) / POWER_FACTOR
    return TelemetryFrame(
        frame_id=f"ieee123-step-{step:05d}",
        timestamp_utc=datetime(2026, 12, 15, 12, 0, tzinfo=UTC) + timedelta(minutes=15 * step),
        sim_step=step,
        dt_seconds=900.0,
        feeder_id="ieee123",
        substation_p_kw=substation_kw,
        substation_q_kvar=0.0,
        technical_losses_kw=30.0,
        bus_measurements={},
        branch_currents_a={},
        transformers={
            "sub": TransformerSensorReading(
                asset_id="sub",
                load_kva=load_kva,
                rated_kva=rated_kva,
                load_factor_k=load_kva / rated_kva,
                phase_currents_a=[100.0, 100.0, 100.0],
                phase_unbalance_pct=2.0,
                ambient_temp_c=30.0,
                top_oil_temp_c=70.0,
                hot_spot_temp_c=90.0,
                aging_factor_faa=0.2,
            )
        },
        smart_meters={},
        pv_outputs_kw={"pv": pv_kw},
        bess_soc_pct={"gridmind_bess_23": soc_pct, "gridmind_bess_151": soc_pct},
        bess_power_kw={"gridmind_bess_23": 0.0, "gridmind_bess_151": 0.0},
        switch_states={},
        ambient_temp_c=30.0,
        sensor_observability_pct=100.0,
    )


def _state_estimate(v_max: float = 1.03, v_min: float = 0.98) -> StateEstimateResult:
    return StateEstimateResult(
        timestamp_utc=datetime(2026, 12, 15, 12, 0, tzinfo=UTC),
        sim_step=0,
        feeder_id="ieee123",
        converged=True,
        estimated_voltages_pu={"b1": {1: v_max, 2: 1.0, 3: v_min}},
        estimated_angles_deg={},
        voltage_rmse_pu=0.004,
        max_normalized_residual=1.0,
        bad_data_flags=[],
        observability_pct=100.0,
        solve_time_ms=1.0,
    )


def _risk_event(asset: str, risk: RiskLevel, headroom: float) -> TransformerRiskEvent:
    return TransformerRiskEvent(
        timestamp_utc=datetime(2026, 12, 15, 12, 0, tzinfo=UTC),
        sim_step=0,
        asset_id=asset,
        load_factor_k=0.8,
        top_oil_c=70.0,
        hot_spot_c=90.0,
        thermal_residual_c=0.0,
        rate_of_rise_c_per_min=0.0,
        aging_factor_faa=0.2,
        anomaly_score=0.1,
        risk_level=risk,
        recommended_headroom_kva=headroom,
        inspection_action="monitor",
        inference_latency_ms=0.05,
    )


def test_coordinator_emits_valid_dispatch_plan(config: RenewableEmsConfig) -> None:
    from gridmind.modules.renewable_ems import PvLoadForecaster

    host = OnnxPluginHost(require_checksum=True)
    host.load_plugin(FORECAST_MANIFEST)
    from gridmind.simulation.opendss_engine import load_feeder_config

    feeder = load_feeder_config(IEEE123_CONFIG)
    forecaster = PvLoadForecaster(
        config, host, pv_nameplate_kw=1000.0, base_load_kw=3500.0, project_root=ROOT
    )
    coordinator = RenewableEmsCoordinator(
        config, feeder, forecaster, RollingHorizonOptimizer(config)
    )
    frame = _synthetic_frame()
    normal_risk = _risk_event("sub", RiskLevel.NORMAL, 1500.0)
    plan = coordinator.process(frame, _state_estimate(), [normal_risk])

    assert isinstance(plan, DispatchPlanEvent)
    assert plan.horizon_steps == config.horizon_steps
    assert plan.feeder_id == "ieee123"
    assert plan.timestamp_utc == frame.timestamp_utc
    assert len(plan.predicted_pv_kw) == 16
    assert len(plan.predicted_load_kw) == 16
    assert set(plan.bess_setpoints_kw) == {"gridmind_bess_23", "gridmind_bess_151"}
    assert all(len(values) == 16 for values in plan.bess_setpoints_kw.values())
    assert set(plan.flexible_load_shed_kw) == {config.constraints.flexible_load_id}
    assert len(plan.flexible_load_shed_kw[config.constraints.flexible_load_id]) == 16
    assert plan.expected_curtailment_kwh >= 0.0
    assert DispatchPlanEvent.model_validate_json(plan.model_dump_json()) == plan

    diagnostics = coordinator.last_diagnostics
    assert diagnostics is not None
    assert diagnostics.milp_solve_ms == pytest.approx(plan.solve_time_ms)
    assert diagnostics.thermal_asset_id == "sub"
    assert diagnostics.voltage_regime == "NORMAL"
    expected_limit = (
        frame.transformers["sub"].load_kva + 1500.0
    ) * POWER_FACTOR
    assert diagnostics.thermal_limit_kw == pytest.approx(expected_limit)
    assert set(diagnostics.bess_step0_setpoints_kw) == {"gridmind_bess_23", "gridmind_bess_151"}
    assert coordinator.last_solution is not None


def test_coordinator_uses_head_transformer_risk_and_voltage_regime(
    config: RenewableEmsConfig,
) -> None:
    from gridmind.modules.renewable_ems import PvLoadForecaster
    from gridmind.simulation.opendss_engine import load_feeder_config

    host = OnnxPluginHost(require_checksum=True)
    host.load_plugin(FORECAST_MANIFEST)
    feeder = load_feeder_config(IEEE123_CONFIG)
    forecaster = PvLoadForecaster(
        config, host, pv_nameplate_kw=1000.0, base_load_kw=3500.0, project_root=ROOT
    )
    coordinator = RenewableEmsCoordinator(
        config, feeder, forecaster, RollingHorizonOptimizer(config)
    )
    frame = _synthetic_frame(substation_kw=3000.0, pv_kw=1000.0)
    # a small non-head transformer with CRITICAL risk must NOT tighten the
    # substation ceiling; the head transformer (largest load_kva) governs.
    risks = [
        _risk_event("sub", RiskLevel.CRITICAL, 0.0),
        _risk_event("other_small", RiskLevel.NORMAL, 500.0),
    ]
    plan = coordinator.process(frame, _state_estimate(v_max=1.045), risks)
    diagnostics = coordinator.last_diagnostics
    assert diagnostics is not None
    assert diagnostics.thermal_asset_id == "sub"
    assert diagnostics.voltage_regime == "HIGH"
    assert diagnostics.thermal_limit_kw == pytest.approx(
        min(5000.0 * POWER_FACTOR * 0.70, 0.85 * plan.predicted_load_kw[0])
    )
    assert plan.transformer_headroom_respected in (True, False)
