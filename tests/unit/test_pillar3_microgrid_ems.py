"""Unit tests for Pillar 3 - microgrid physics, flexible loads, EMP/ONNX & autonomy."""

from __future__ import annotations

import hashlib
import math
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from gridmind.edge_runtime import EcrioAdapterService, OnnxPluginHost
from gridmind.modules.renewable_ems import (
    BessUnitSpec,
    EmsOptimizationInput,
    FlexibleLoadSpec,
    MicrogridConditionClassifier,
    MicrogridOperatingCondition,
    MicrogridOperatingObservation,
    MicrogridRenewableForecaster,
    RenewableEmsConfig,
    RenewableEmsCoordinator,
    RollingHorizonOptimizer,
    TransformerThermalLimit,
    equivalent_full_cycles,
    generate_microgrid_training_profiles,
    generate_wind_speed_profile,
    load_renewable_ems_config,
    step_throughput_kwh,
    train_and_export_microgrid_forecaster,
    wind_turbine_power_curve_kw,
    wind_turbine_power_kw,
)
from gridmind.modules.renewable_ems.microgrid_forecaster import (
    MICROGRID_FORECAST_FEATURES,
    MICROGRID_FORECAST_PLUGIN_ID,
)
from gridmind.schemas import (
    RiskLevel,
    StateEstimateResult,
    TelemetryFrame,
    TransformerSensorReading,
)
from gridmind.simulation import load_feeder_config
from gridmind.simulation.scenario_runner import ScenarioRunner, load_scenario_config
from gridmind.telemetry import (
    InMemoryTelemetryBroker,
    TelemetryPublisher,
    TelemetrySubscriber,
)

ROOT = Path(__file__).resolve().parents[2]
EMS_CONFIG = ROOT / "configs" / "renewable_ems.yaml"
IEEE13_FEEDER = ROOT / "configs" / "feeder_ieee13.yaml"
MANIFEST_PATH = ROOT / "data" / "models" / "microgrid_renewable_forecast.manifest.json"
ONNX_PATH = ROOT / "data" / "models" / "microgrid_renewable_forecast.onnx"


@pytest.fixture(scope="module")
def config() -> RenewableEmsConfig:
    return load_renewable_ems_config(EMS_CONFIG)


def _optimizer_input(
    ts: datetime,
    load: list[float],
    pv: list[float],
    units: tuple[BessUnitSpec, ...] | None = None,
    *,
    specs: tuple[FlexibleLoadSpec, ...] = (),
    wind: list[float] | None = None,
    offline: bool = False,
) -> EmsOptimizationInput:
    return EmsOptimizationInput(
        timestamp_utc=ts,
        feeder_id="ieee123",
        predicted_pv_kw=pv,
        predicted_load_kw=load,
        bess_units=units
        or (
            BessUnitSpec("bess_a", 300.0, 600.0, 50.0),
            BessUnitSpec("bess_b", 250.0, 500.0, 50.0),
        ),
        thermal_limit=TransformerThermalLimit(
            asset_id="sub",
            rated_kva=5000.0,
            current_load_kva=3800.0,
            risk_level=RiskLevel.NORMAL,
            recommended_headroom_kva=1500.0,
        ),
        predicted_wind_kw=wind,
        flexible_load_specs=specs,
        offline_autonomy=offline,
    )


def _state_estimate() -> StateEstimateResult:
    return StateEstimateResult(
        timestamp_utc=datetime(2026, 12, 15, 12, 0, tzinfo=UTC),
        sim_step=0,
        feeder_id="ieee123",
        converged=True,
        estimated_voltages_pu={"b1": {1: 1.02, 2: 1.0, 3: 0.985}},
        estimated_angles_deg={},
        voltage_rmse_pu=0.004,
        max_normalized_residual=1.0,
        bad_data_flags=[],
        observability_pct=100.0,
        solve_time_ms=0.5,
    )


def _frame(*, step: int = 0, wind_enabled: bool = False) -> TelemetryFrame:
    ts = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    return TelemetryFrame(
        frame_id=f"p3-step-{step}",
        timestamp_utc=ts,
        sim_step=step,
        dt_seconds=900.0,
        feeder_id="ieee123",
        substation_p_kw=2500.0 if not wind_enabled else 2350.0,
        substation_q_kvar=0.0,
        technical_losses_kw=40.0,
        bus_measurements={},
        branch_currents_a={},
        transformers={
            "sub": TransformerSensorReading(
                asset_id="sub",
                load_kva=2500.0 / 0.95,
                rated_kva=5000.0,
                load_factor_k=0.53,
                phase_currents_a=[100.0, 100.0, 100.0],
                phase_unbalance_pct=2.0,
                ambient_temp_c=26.0,
                top_oil_temp_c=65.0,
                hot_spot_temp_c=85.0,
                aging_factor_faa=0.2,
            )
        },
        smart_meters={},
        pv_outputs_kw={"gridmind_pv_13": 300.0},
        bess_soc_pct={"gridmind_bess_23": 50.0, "gridmind_bess_151": 50.0},
        bess_power_kw={"gridmind_bess_23": 0.0, "gridmind_bess_151": 0.0},
        switch_states={},
        ambient_temp_c=26.0,
        wind_speed_ms=9.5 if wind_enabled else 0.0,
        wind_outputs_kw=(
            {"gridmind_wind_67": 112.0} if wind_enabled else {}
        ),
        sensor_observability_pct=100.0,
    )


def test_wind_turbine_cubic_power_curve_and_deterministic_profile() -> None:
    assert wind_turbine_power_kw(0.0) == 0.0
    assert wind_turbine_power_kw(2.99) == 0.0
    assert wind_turbine_power_kw(3.0) == 0.0
    v = 7.5
    expected = 200.0 * (v**3 - 3.0**3) / (12.0**3 - 3.0**3)
    assert wind_turbine_power_kw(v) == pytest.approx(expected)
    assert wind_turbine_power_kw(12.0) == pytest.approx(200.0)
    assert wind_turbine_power_kw(20.0) == pytest.approx(200.0)
    assert wind_turbine_power_kw(25.0) == 0.0
    assert wind_turbine_power_kw(35.0) == 0.0
    assert wind_turbine_power_kw(9.0, air_density_ratio=0.9) == pytest.approx(
        0.9 * 200.0 * (9.0**3 - 27.0) / (12.0**3 - 27.0)
    )
    curve = wind_turbine_power_curve_kw(
        np.asarray([0.0, 3.0, 6.0, 7.5, 12.0, 20.0, 25.0, 30.0])
    )
    assert curve.tolist() == pytest.approx(
        [
            wind_turbine_power_kw(speed)
            for speed in [0.0, 3.0, 6.0, 7.5, 12.0, 20.0, 25.0, 30.0]
        ]
    )
    assert np.all(curve >= 0.0) and np.all(curve <= 200.0)

    first = generate_wind_speed_profile(96, seed=20260401)
    second = generate_wind_speed_profile(96, seed=20260401)
    assert np.array_equal(first, second)
    assert float(first.min()) >= 0.0
    assert float(first.max()) > 6.0
    gust = generate_wind_speed_profile(
        96, seed=20260401, gust_window=(10, 20, 0.3)
    )
    assert np.all(gust[10:20] <= first[10:20] + 1e-9)
    with pytest.raises(ValueError):
        wind_turbine_power_kw(5.0, rated_kw=0.0)
    with pytest.raises(ValueError):
        wind_turbine_power_kw(5.0, cut_in_ms=12.0, rated_ms=3.0)


def test_flexible_load_defaults_and_validation(config: RenewableEmsConfig) -> None:
    assert [spec.load_id for spec in config.flexible_loads] == [
        "ev_fleet_depot",
        "hvac_thermal_shift",
    ]
    ev = config.flexible_loads[0]
    hvac = config.flexible_loads[1]
    assert (ev.p_min_kw, ev.p_max_kw, ev.required_energy_kwh) == (
        0.0,
        120.0,
        360.0,
    )
    assert (hvac.p_min_kw, hvac.p_max_kw, hvac.required_energy_kwh) == (
        15.0,
        90.0,
        840.0,
    )
    assert ev.required_energy_for_horizon_kwh(4.0) == pytest.approx(60.0)
    assert hvac.required_energy_for_horizon_kwh(4.0) == pytest.approx(140.0)
    with pytest.raises(ValidationError):
        FlexibleLoadSpec(
            load_id="bad",
            p_min_kw=80.0,
            p_max_kw=50.0,
            required_energy_kwh=100.0,
            baseline_kw=60.0,
        )
    with pytest.raises(ValidationError):
        FlexibleLoadSpec(
            load_id="too_much",
            p_min_kw=0.0,
            p_max_kw=50.0,
            required_energy_kwh=2000.0,
            baseline_kw=50.0,
        )


def test_flexible_load_shift_reduces_peak_period_energy_and_cost(
    config: RenewableEmsConfig,
) -> None:
    optimizer = RollingHorizonOptimizer(config)
    ts = datetime(2026, 12, 15, 13, 0, tzinfo=UTC)
    load = [2600.0 + 40.0 * step for step in range(16)]
    pv = [200.0 + 10.0 * step for step in range(16)]
    baseline = optimizer.solve(_optimizer_input(ts, load, pv))
    shifted = optimizer.solve(
        _optimizer_input(ts, load, pv, specs=config.flexible_loads)
    )
    assert shifted.energy_obligation_met is True
    assert shifted.flex_energy_obligation_ok is True
    assert shifted.flexible_load_schedules
    assert len(shifted.flexible_load_schedules) == 2
    for schedule in shifted.flexible_load_schedules:
        assert schedule.delivered_energy_kwh == pytest.approx(
            schedule.required_energy_kwh, abs=1e-3
        )
        assert schedule.energy_obligation_met is True
        baseline_values = schedule.baseline_kw
        scheduled_values = schedule.scheduled_kw
        shifted_values = schedule.shifted_kw
        assert len(scheduled_values) == 16
        assert all(
            scheduled_values[t] == pytest.approx(
                baseline_values[t] + shifted_values[t], abs=1e-6
            )
            for t in range(16)
        )
        assert all(0.0 <= value <= 120.0 or 15.0 <= value <= 90.0 for value in scheduled_values)
    ev = shifted.flexible_load_scheduled_kw["ev_fleet_depot"]
    hvac = shifted.flexible_load_scheduled_kw["hvac_thermal_shift"]
    # Hours 16 and 17 occur at indices 11..15 -> flexible load is not increased there.
    assert all(ev[t] <= 15.0 + 1e-4 for t in range(11, 16))
    assert all(hvac[t] <= 35.0 + 1e-4 for t in range(11, 16))
    assert any(ev[t] > 15.0 + 1e-4 for t in range(0, 11))
    assert any(hvac[t] > 35.0 + 1e-4 for t in range(0, 11))
    assert shifted.energy_cost_usd < shifted.baseline_energy_cost_usd
    assert shifted.energy_cost_usd <= baseline.energy_cost_usd + 1e-6
    assert shifted.cost_savings_usd > 0.0


def test_battery_constraints_efc_accounting_and_no_simultaneous_cycling(
    config: RenewableEmsConfig,
) -> None:
    optimizer = RollingHorizonOptimizer(config)
    ts = datetime(2026, 12, 15, 17, 0, tzinfo=UTC)
    units = (
        BessUnitSpec(
            "bess_a",
            max_kw=300.0,
            energy_kwh=600.0,
            soc_pct=85.0,
            p_charge_max_kw=50.0,
            p_discharge_max_kw=40.0,
            s_max_kva=40.0,
        ),
        BessUnitSpec("bess_b", max_kw=250.0, energy_kwh=500.0, soc_pct=50.0),
    )
    solution = optimizer.solve(
        _optimizer_input(
            ts,
            [3000.0] * 16,
            [0.0] * 16,
            units,
            specs=config.flexible_loads,
        )
    )
    assert solution.soc_bounds_ok is True
    assert solution.inverter_limits_ok is True
    assert solution.flex_energy_obligation_ok is True
    assert solution.no_simultaneous_charge_discharge is True
    assert max(solution.charge_kw["bess_a"]) <= 40.0 + 1e-6
    assert max(solution.discharge_kw["bess_a"]) <= 40.0 + 1e-6
    for unit in units:
        for t in range(16):
            assert solution.charge_kw[unit.name][t] <= unit.max_kw + 1e-6
            assert solution.discharge_kw[unit.name][t] <= unit.max_kw + 1e-6
            assert (
                solution.charge_kw[unit.name][t]
                * solution.discharge_kw[unit.name][t]
                < 1e-6
            )
        assert 15.0 - 1e-4 <= solution.end_soc_pct[unit.name] <= 90.0 + 1e-4
    assert step_throughput_kwh(100.0, 50.0, 0.25) == pytest.approx(37.5)
    assert equivalent_full_cycles(300.0, 600.0) == pytest.approx(0.25)
    assert config.bess.degradation_cost_per_kwh > 0.0


def test_abnormal_operating_condition_classifier_triggers_all_modes() -> None:
    classifier = MicrogridConditionClassifier()
    normal = classifier.classify(
        MicrogridOperatingObservation(
            sim_step=0,
            cloud_connected=True,
            renewable_forecast_kw=0.0,
            renewable_actual_kw=100.0,
            efc_per_day_2h=0.2,
            mode_reversals_2h=0,
            voltage_max_pu=1.01,
            voltage_min_pu=0.99,
            renewable_available_kw=100.0,
            load_kw=200.0,
            bess_soc_pct=50.0,
            bess_charge_headroom_kw=100.0,
        )
    )
    assert normal[0].condition is MicrogridOperatingCondition.NORMAL_GRID_CONNECTED
    assert normal[0].recommendation

    offline = classifier.classify(
        MicrogridOperatingObservation(
            sim_step=1,
            cloud_connected=False,
            bess_soc_pct=50.0,
            soc_max_pct=90.0,
        )
    )
    assert any(
        event.condition is MicrogridOperatingCondition.AUTONOMOUS_OFFLINE_MODE
        and event.recommendation
        for event in offline
    )

    # Under-performance requires two consecutive steps with >25 % shortfall.
    first = classifier.classify(
        MicrogridOperatingObservation(
            sim_step=2,
            renewable_forecast_kw=100.0,
            renewable_actual_kw=40.0,
        )
    )
    assert all(
        event.condition is not MicrogridOperatingCondition.RENEWABLE_UNDERPERFORMANCE
        for event in first
    )
    second = classifier.classify(
        MicrogridOperatingObservation(
            sim_step=3,
            renewable_forecast_kw=100.0,
            renewable_actual_kw=40.0,
        )
    )
    under = next(
        event
        for event in second
        if event.condition is MicrogridOperatingCondition.RENEWABLE_UNDERPERFORMANCE
    )
    assert under.recommendation
    assert under.metrics["shortfall_pct"] == pytest.approx(60.0)

    cycling = classifier.classify(
        MicrogridOperatingObservation(
            sim_step=4,
            efc_per_day_2h=3.2,
            mode_reversals_2h=4,
        )
    )
    assert any(
        event.condition is MicrogridOperatingCondition.EXCESSIVE_BATTERY_CYCLING
        and event.recommendation
        for event in cycling
    )
    voltage = classifier.classify(
        MicrogridOperatingObservation(
            sim_step=5,
            voltage_max_pu=1.06,
            voltage_min_pu=0.94,
        )
    )
    assert any(
        event.condition is MicrogridOperatingCondition.VOLTAGE_EXCURSION_RISK
        and event.recommendation
        for event in voltage
    )
    curtailment = classifier.classify(
        MicrogridOperatingObservation(
            sim_step=6,
            renewable_available_kw=300.0,
            load_kw=50.0,
            bess_soc_pct=89.0,
            soc_max_pct=90.0,
            bess_charge_headroom_kw=50.0,
        )
    )
    assert any(
        event.condition is MicrogridOperatingCondition.CURTAILMENT_PRESSURE
        and event.recommendation
        for event in curtailment
    )
    assert all(event.recommendation for event in voltage)


def test_committed_sixth_onnx_plugin_shape_checksum_quality_and_latency(
    tmp_path: Path,
) -> None:
    host = OnnxPluginHost(require_checksum=True)
    manifest = host.load_plugin(MANIFEST_PATH)
    assert manifest.plugin_id == MICROGRID_FORECAST_PLUGIN_ID
    assert manifest.inputs[0].feature_names == list(MICROGRID_FORECAST_FEATURES)
    assert manifest.inputs[0].shape == [None, 16]
    assert manifest.outputs[0].shape == [None, 48]
    assert manifest.outputs[0].dtype == "float32"
    digest = hashlib.sha256(ONNX_PATH.read_bytes()).hexdigest()
    assert manifest.sha256 == digest
    assert ONNX_PATH.stat().st_size < 2 * 1024 * 1024
    metadata = manifest.metadata
    for channel in ("pv", "wind", "load"):
        assert float(metadata[f"{channel}_r2"]) >= 0.90
        assert float(metadata[f"{channel}_nrmse"]) < 0.10

    rng = np.random.default_rng(7)
    batch = rng.uniform(0.0, 1.0, size=(16, 16)).astype(np.float32)
    result = host.infer(MICROGRID_FORECAST_PLUGIN_ID, {"features": batch})
    output = np.asarray(result.outputs["variable"])
    assert output.shape == (16, 48)
    assert np.all(np.isfinite(output))
    assert host.get_metrics(MICROGRID_FORECAST_PLUGIN_ID).error_count == 0
    latencies: list[float] = []
    single = batch[:1]
    for _ in range(80):
        inference = host.infer(MICROGRID_FORECAST_PLUGIN_ID, {"features": single})
        latencies.append(inference.latency_ms)
    latencies.sort()
    assert float(np.percentile(latencies, 50)) < 1.0
    assert float(np.percentile(latencies, 95)) < 2.0

    adapter = EcrioAdapterService.from_config(db_path=tmp_path / "plugins.sqlite")
    try:
        assert len(adapter.list_plugins()) == 7
        assert MICROGRID_FORECAST_PLUGIN_ID in {
            entry.plugin_name for entry in adapter.list_plugins()
        }
    finally:
        adapter.close()


def test_sixth_onnx_training_retrain_reproduces_quality_and_parity(
    tmp_path: Path,
) -> None:
    metrics = train_and_export_microgrid_forecaster(tmp_path, days=30)
    assert metrics.pv_r2 >= 0.90
    assert metrics.wind_r2 >= 0.90
    assert metrics.load_r2 >= 0.90
    assert metrics.pv_nrmse < 0.10
    assert metrics.wind_nrmse < 0.10
    assert metrics.load_nrmse < 0.10
    assert metrics.onnx_max_abs_diff < 1e-4
    assert metrics.p50_latency_ms < 1.0
    assert metrics.p95_latency_ms < 2.0
    assert (tmp_path / "microgrid_renewable_forecast.onnx").stat().st_size < 2 * 1024 * 1024
    profiles = generate_microgrid_training_profiles()
    assert profiles.pv_kw.size > 4000
    assert profiles.pv_kw.size == profiles.wind_kw.size == profiles.load_kw.size

    host = OnnxPluginHost(require_checksum=True)
    host.load_plugin(metrics.manifest_path)
    out = host.infer(
        MICROGRID_FORECAST_PLUGIN_ID,
        {"features": np.zeros((2, 16), dtype=np.float32)},
    ).outputs["variable"]
    assert out.shape == (2, 48)


def test_production_microgrid_forecaster_uses_physical_plant_ratings(
    config: RenewableEmsConfig,
) -> None:
    host = OnnxPluginHost(require_checksum=True)
    forecaster = MicrogridRenewableForecaster(
        config,
        host,
        pv_nameplate_kw=450.0,
        base_load_kw=3400.0,
        project_root=ROOT,
    )
    forecast = forecaster.forecast(_frame())
    assert len(forecast.predicted_pv_kw) == 16
    assert len(forecast.predicted_wind_kw) == 16
    assert len(forecast.predicted_load_kw) == 16
    assert all(value >= 0.0 for value in forecast.predicted_pv_kw)
    assert all(value >= 0.0 for value in forecast.predicted_wind_kw)
    assert all(value >= 0.0 for value in forecast.predicted_load_kw)
    # Night-time PV must be explicitly clamped to zero by the wrapper.
    midnight_ts = datetime(2026, 12, 15, 0, 0, tzinfo=UTC)
    night_frame = _frame().model_copy(update={"timestamp_utc": midnight_ts})
    night_result = forecaster.forecast(night_frame)
    assert night_result.predicted_pv_kw == (0.0,) * 16
    assert night_result.inference_latency_ms >= 0.0
    with pytest.raises(ValueError):
        MicrogridRenewableForecaster(
            config,
            host,
            pv_nameplate_kw=0.0,
            base_load_kw=3400.0,
            project_root=ROOT,
        )


def test_runtime_wind_injection_in_opendss_without_dss_edits() -> None:
    scenario = load_scenario_config(
        ROOT / "configs" / "scenarios" / "scenario_c_solar_ntl.yaml"
    ).model_copy(update={"num_steps": 6})
    broker = InMemoryTelemetryBroker()
    broker.connect()
    publisher = TelemetryPublisher(broker, topic_prefix="gridmind")
    subscriber = TelemetrySubscriber(broker, topic_prefix="gridmind")
    runner = ScenarioRunner(scenario, project_root=ROOT, publisher=publisher)
    runner.enable_microgrid_wind(bus="67", kv=4.16, rated_kw=200.0)
    frames: list[TelemetryFrame] = []
    subscriber.subscribe(frames.append)
    result = runner.run()
    assert result.total_steps == 6
    assert len(frames) == 6
    assert runner.engine.runtime_generator_names() == ("gridmind_wind_67",)
    assert all(frame.wind_speed_ms >= 0.0 for frame in frames)
    assert any(
        frame.wind_outputs_kw.get("gridmind_wind_67", 0.0) > 0.0 for frame in frames
    )
    assert all(
        0.0 <= frame.wind_outputs_kw.get("gridmind_wind_67", 0.0) <= 200.0
        for frame in frames
    )
    assert subscriber.dead_letter_count == 0


def test_offline_edge_autonomy_tightens_soc_floor_and_runs_local_milp(
    config: RenewableEmsConfig,
) -> None:
    host = OnnxPluginHost(require_checksum=True)
    feeder = load_feeder_config(ROOT / "configs" / "feeder_ieee123.yaml")
    runner = ScenarioRunner(
        load_scenario_config(
            ROOT / "configs" / "scenarios" / "scenario_b_flisr.yaml"
        ),
        project_root=ROOT,
    )
    base_snapshot = runner.engine.solve(advance_step=False)
    coordinator = RenewableEmsCoordinator.from_base_snapshot(
        config,
        ROOT / "configs" / "feeder_ieee123.yaml",
        host,
        base_snapshot,
        project_root=ROOT,
    )
    assert coordinator.effective_soc_min_pct() == pytest.approx(15.0)
    coordinator.set_connectivity(False, offline_soc_reserve_pct=30.0)
    assert coordinator.effective_soc_min_pct() == pytest.approx(30.0)
    frame = _frame()
    plan = coordinator.process(frame, _state_estimate(), [])
    diagnostics = coordinator.last_diagnostics
    assert plan.bess_setpoints_kw
    assert diagnostics is not None
    assert diagnostics.offline_autonomy_active is True
    assert diagnostics.effective_soc_min_pct == pytest.approx(30.0)
    assert diagnostics.operating_condition == "AUTONOMOUS_OFFLINE_MODE"
    assert diagnostics.recommendations
    assert coordinator.offline_autonomy_active is True
    assert len(feeder.bess_units) == 2
    solution = coordinator.last_solution
    assert solution is not None
    for name, soc in solution.end_soc_pct.items():
        assert soc >= 30.0 - 1e-3, name
    assert coordinator.last_schedule is not None
    assert len(coordinator.last_schedule.steps) == config.horizon_steps
    status = coordinator.status_snapshot()
    assert status.offline_autonomy_active is True
    assert status.bess_soc_min_effective_pct == pytest.approx(30.0)
    assert status.active_recommendations
    coordinator.set_connectivity(True)
    assert coordinator.effective_soc_min_pct() == pytest.approx(15.0)
    with pytest.raises(ValueError):
        coordinator.set_connectivity(False, offline_soc_reserve_pct=70.0)


def test_microgrid_wind_mode_status_and_anomaly_recommendations(
    config: RenewableEmsConfig,
) -> None:
    host = OnnxPluginHost(require_checksum=True)
    runner = ScenarioRunner(
        load_scenario_config(
            ROOT / "configs" / "scenarios" / "scenario_c_solar_ntl.yaml"
        ).model_copy(update={"num_steps": 3}),
        project_root=ROOT,
    )
    runner.enable_microgrid_wind(bus="67", kv=4.16, rated_kw=200.0)
    base_snapshot = runner.engine.solve(advance_step=False)
    coordinator = RenewableEmsCoordinator.from_base_snapshot(
        config,
        ROOT / "configs" / "feeder_ieee123.yaml",
        host,
        base_snapshot,
        project_root=ROOT,
    )
    coordinator.set_wind_enabled(True)
    frame = _frame(wind_enabled=True)
    plan = coordinator.process(frame, _state_estimate(), [])
    assert len(plan.predicted_wind_kw) == 16
    assert any(value > 0.0 for value in plan.predicted_wind_kw)
    assert coordinator.last_diagnostics is not None
    assert coordinator.last_diagnostics.wind_available_kw > 0.0
    status = coordinator.status_snapshot()
    assert status.wind_enabled is True
    assert status.wind_dispatched_kw >= 0.0
    assert math.isfinite(status.milp_solve_ms)
    assert status.active_recommendations
