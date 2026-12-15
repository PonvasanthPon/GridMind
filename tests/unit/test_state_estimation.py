"""Unit tests for the three-phase WLS state estimator (Part B, Stage 1, Phase 2)."""

import statistics
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from gridmind.modules.state_estimation import (
    StateEstimationConfig,
    ThreePhaseNetworkModel,
    ThreePhaseWLSEstimator,
    load_state_estimation_config,
)
from gridmind.schemas import StateEstimateResult
from gridmind.simulation import OpenDSSEngine, TransformerThermalBank, load_c5791_config
from gridmind.simulation.virtual_sensors import SensorConfig, VirtualSensorEmulator

ROOT = Path(__file__).resolve().parents[2]
IEEE13_CONFIG = ROOT / "configs" / "feeder_ieee13.yaml"
IEEE123_CONFIG = ROOT / "configs" / "feeder_ieee123.yaml"
THERMAL_CONFIG = load_c5791_config(ROOT / "configs" / "transformer_c5791.yaml")
ESTIMATION_CONFIG = load_state_estimation_config(ROOT / "configs" / "state_estimation.yaml")

TIMESTAMP = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
DT_SECONDS = 900.0
AMBIENT_C = 30.0

NOISY_SENSORS = SensorConfig(seed=42, ami_observability_ratio=0.30, voltage_noise_std_pu=0.01)


def _build(feeder_config: Path):
    engine = OpenDSSEngine.from_yaml(feeder_config)
    engine.load()
    network = ThreePhaseNetworkModel(engine)
    bank = TransformerThermalBank(THERMAL_CONFIG, engine.transformer_names)
    estimator = ThreePhaseWLSEstimator(network, ESTIMATION_CONFIG)
    return engine, network, bank, estimator


def _frame(engine: OpenDSSEngine, bank: TransformerThermalBank, sensors: SensorConfig):
    snapshot = engine.solve()
    thermal_states = bank.step_from_snapshot(snapshot, AMBIENT_C, DT_SECONDS)
    emulator = VirtualSensorEmulator(sensors, substation_bus=engine.source_bus)
    frame = emulator.emulate(
        snapshot=snapshot,
        thermal_states=thermal_states,
        timestamp_utc=TIMESTAMP,
        dt_seconds=DT_SECONDS,
        ambient_temp_c=AMBIENT_C,
        bess_soc_pct={},
        bess_power_kw={},
        pv_outputs_kw={},
        meter_loads_kw=engine.get_load_kw_by_name(),
    )
    return snapshot, frame


@pytest.fixture
def ieee13_setup():
    return _build(IEEE13_CONFIG)


@pytest.fixture
def ieee123_setup():
    return _build(IEEE123_CONFIG)


# --------------------------------------------------------------------------- #
# Network model
# --------------------------------------------------------------------------- #
def test_network_model_covers_every_three_phase_node(ieee13_setup) -> None:
    _engine, network, _bank, _estimator = ieee13_setup

    assert network.node_count == 41
    assert network.source_bus == "sourcebus"
    assert network.p_sub_base_kw > 0.0
    assert len(network.v_ref) == network.node_count
    assert len(network.theta_ref) == network.node_count
    assert network.source_voltage_ref.shape == (network.node_count,)
    assert all(phase in (1, 2, 3) for _bus, phase in network.nodes)


def test_laplacian_is_symmetric_with_zero_row_sums(ieee123_setup) -> None:
    _engine, network, _bank, _estimator = ieee123_setup

    laplacian = network.laplacian()
    assert laplacian.shape == (network.node_count, network.node_count)
    assert (laplacian - laplacian.T).nnz == 0
    assert np.allclose(np.asarray(laplacian.sum(axis=1)).ravel(), 0.0)


def test_open_switch_removes_electrical_coupling(ieee13_setup) -> None:
    _engine, network, _bank, _estimator = ieee13_setup

    closed = network.laplacian()
    opened = network.laplacian({"Line.671692": False})

    index_671 = network.node_index[("671", 1)]
    index_692 = network.node_index[("692", 1)]
    assert closed[index_671, index_692] != 0.0
    assert opened[index_671, index_692] == 0.0


# --------------------------------------------------------------------------- #
# Reconstruction accuracy
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("multiplier", [0.75, 1.00, 1.25])
def test_ieee13_accuracy_at_30_percent_observability(ieee13_setup, multiplier: float) -> None:
    engine, _network, bank, estimator = ieee13_setup
    engine.set_load_multiplier(multiplier)

    snapshot, frame = _frame(engine, bank, NOISY_SENSORS)
    result = estimator.estimate(frame, ground_truth_voltages=snapshot.bus_voltages_pu)

    assert result.converged is True
    assert result.voltage_rmse_pu is not None
    assert result.voltage_rmse_pu < 0.01
    assert result.solve_time_ms < 25.0
    assert result.feeder_id == "ieee13"
    assert StateEstimateResult.model_validate_json(result.model_dump_json()) == result


def test_ieee13_accuracy_with_pv_injection(ieee13_setup) -> None:
    engine, _network, bank, estimator = ieee13_setup
    engine.set_load_multiplier(1.0)
    for unit in engine.config.pv_units:
        engine.set_pv_output(unit.name, unit.rated_kw)

    snapshot, frame = _frame(engine, bank, NOISY_SENSORS)
    result = estimator.estimate(frame, ground_truth_voltages=snapshot.bus_voltages_pu)

    assert result.converged is True
    assert result.voltage_rmse_pu is not None
    assert result.voltage_rmse_pu < 0.01


@pytest.mark.parametrize("multiplier", [0.80, 1.00, 1.20])
def test_ieee123_accuracy_at_30_percent_observability(ieee123_setup, multiplier: float) -> None:
    engine, _network, bank, estimator = ieee123_setup
    engine.set_load_multiplier(multiplier)

    snapshot, frame = _frame(engine, bank, NOISY_SENSORS)
    result = estimator.estimate(frame, ground_truth_voltages=snapshot.bus_voltages_pu)

    assert result.converged is True
    assert result.voltage_rmse_pu is not None
    assert result.voltage_rmse_pu < 0.01
    # Every node - including the ~70 % blind spots - is reconstructed
    assert sum(len(phases) for phases in result.estimated_voltages_pu.values()) == 278


def test_ieee123_median_solve_time(ieee123_setup) -> None:
    engine, _network, bank, estimator = ieee123_setup

    solve_times: list[float] = []
    for multiplier in (0.80, 1.00, 1.20):
        engine.set_load_multiplier(multiplier)
        _snapshot, frame = _frame(engine, bank, NOISY_SENSORS)
        solve_times.append(estimator.estimate(frame).solve_time_ms)

    assert statistics.median(solve_times) < 25.0


def test_unobserved_buses_are_reconstructed_not_skipped(ieee13_setup) -> None:
    engine, network, bank, estimator = ieee13_setup
    engine.set_load_multiplier(1.0)

    snapshot, frame = _frame(engine, bank, NOISY_SENSORS)
    result = estimator.estimate(frame, ground_truth_voltages=snapshot.bus_voltages_pu)

    observed = {bus for bus, item in frame.bus_measurements.items() if item.observed}
    assert len(observed) < len(frame.bus_measurements)
    assert set(result.estimated_voltages_pu) == {bus for bus, _phase in network.nodes}
    for _bus, phases in result.estimated_voltages_pu.items():
        for phase, magnitude in phases.items():
            assert 0.0 <= magnitude <= 1.5
            assert phase in (1, 2, 3)
            assert np.isfinite(magnitude)


def test_estimated_angles_stay_within_pm_180(ieee13_setup) -> None:
    engine, _network, bank, estimator = ieee13_setup
    engine.set_load_multiplier(1.3)

    _snapshot, frame = _frame(engine, bank, NOISY_SENSORS)
    result = estimator.estimate(frame)

    for phases in result.estimated_angles_deg.values():
        for angle in phases.values():
            assert -180.0 <= angle <= 180.0


# --------------------------------------------------------------------------- #
# Bad-data detection
# --------------------------------------------------------------------------- #
def test_ten_percent_bias_is_flagged_and_isolated(ieee13_setup) -> None:
    engine, network, bank, estimator = ieee13_setup
    engine.set_load_multiplier(1.0)

    _snapshot, probe_frame = _frame(engine, bank, NOISY_SENSORS)
    target = next(
        bus
        for bus in sorted(probe_frame.bus_measurements)
        if bus != network.source_bus and probe_frame.bus_measurements[bus].observed
    )

    biased = NOISY_SENSORS.model_copy(update={"drift_sensors": {target: 0.10}})
    snapshot, frame = _frame(engine, bank, biased)
    result = estimator.estimate(frame, ground_truth_voltages=snapshot.bus_voltages_pu)

    assert target in result.bad_data_flags
    assert result.max_normalized_residual > 3.5
    # The corrupted sensor must not poison the reconstructed grid state
    assert result.voltage_rmse_pu is not None
    assert result.voltage_rmse_pu < 0.01


def test_ten_percent_bias_is_flagged_on_ieee123(ieee123_setup) -> None:
    engine, network, bank, estimator = ieee123_setup
    engine.set_load_multiplier(1.0)

    _snapshot, probe_frame = _frame(engine, bank, NOISY_SENSORS)
    target = next(
        bus
        for bus in sorted(probe_frame.bus_measurements)
        if bus != network.source_bus and probe_frame.bus_measurements[bus].observed
    )

    biased = NOISY_SENSORS.model_copy(update={"drift_sensors": {target: 0.10}})
    snapshot, frame = _frame(engine, bank, biased)
    result = estimator.estimate(frame, ground_truth_voltages=snapshot.bus_voltages_pu)

    assert target in result.bad_data_flags
    assert result.max_normalized_residual > 3.5
    assert result.voltage_rmse_pu is not None
    assert result.voltage_rmse_pu < 0.01


@pytest.mark.parametrize("seed", range(10))
def test_clean_frames_produce_no_false_flags(ieee13_setup, seed: int) -> None:
    engine, _network, bank, estimator = ieee13_setup
    engine.set_load_multiplier(1.0)

    clean = SensorConfig(
        seed=100 + seed, ami_observability_ratio=0.30, voltage_noise_std_pu=0.004
    )
    _snapshot, frame = _frame(engine, bank, clean)
    result = estimator.estimate(frame)

    assert result.bad_data_flags == []
    assert result.max_normalized_residual < 3.5


def test_substation_slack_is_never_dropped(ieee13_setup) -> None:
    engine, network, bank, estimator = ieee13_setup
    engine.set_load_multiplier(1.0)

    biased = NOISY_SENSORS.model_copy(
        update={"drift_sensors": {network.source_bus: 0.10}}
    )
    snapshot, frame = _frame(engine, bank, biased)
    result = estimator.estimate(frame, ground_truth_voltages=snapshot.bus_voltages_pu)

    # The suspicious slack is reported but retained, so the SCADA anchor survives
    assert network.source_bus in result.bad_data_flags
    assert result.converged is True


# --------------------------------------------------------------------------- #
# Topology updates and configuration
# --------------------------------------------------------------------------- #
def test_topology_update_after_switch_opening(ieee13_setup) -> None:
    engine, network, bank, estimator = ieee13_setup
    engine.set_switch_state("Line.671692", closed=False)

    snapshot, frame = _frame(engine, bank, NOISY_SENSORS)
    estimator.update_topology(snapshot.switch_states)
    result = estimator.estimate(frame)

    assert result.converged is True
    assert result.solve_time_ms < 25.0
    assert set(result.estimated_voltages_pu) == {bus for bus, _phase in network.nodes}


def test_configuration_defaults_match_yaml() -> None:
    assert ESTIMATION_CONFIG.scada_sigma_pu == 0.001
    assert ESTIMATION_CONFIG.ami_sigma_pu == 0.01
    assert ESTIMATION_CONFIG.delayed_sigma_multiplier == 2.0
    assert ESTIMATION_CONFIG.laplacian_weight == 10000.0
    assert ESTIMATION_CONFIG.prior_weight == 1.0
    assert ESTIMATION_CONFIG.bad_data_threshold == 3.5
    assert ESTIMATION_CONFIG.max_bad_data_iters == 5


def test_configuration_validation() -> None:
    with pytest.raises(ValueError):
        StateEstimationConfig(ami_sigma_pu=0.0)
    with pytest.raises(ValueError):
        StateEstimationConfig(bad_data_threshold=0.0)
    with pytest.raises(ValueError):
        StateEstimationConfig(delayed_sigma_multiplier=0.5)


def test_frame_without_measurements_falls_back_to_the_prior(ieee13_setup) -> None:
    engine, network, bank, estimator = ieee13_setup
    engine.set_load_multiplier(1.0)

    snapshot, frame = _frame(engine, bank, NOISY_SENSORS)
    blinded = frame.model_copy(
        update={
            "bus_measurements": {
                bus: item.model_copy(
                    update={"observed": False, "phase_voltages_pu": {}}
                )
                for bus, item in frame.bus_measurements.items()
            }
        }
    )

    result = estimator.estimate(blinded, ground_truth_voltages=snapshot.bus_voltages_pu)
    assert result.converged is True
    assert result.observability_pct == 0.0
    assert result.voltage_rmse_pu is not None
    assert result.voltage_rmse_pu < 0.05
    assert len(result.estimated_voltages_pu) == len({bus for bus, _ in network.nodes})
