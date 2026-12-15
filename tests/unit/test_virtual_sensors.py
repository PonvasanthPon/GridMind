"""Unit tests for the deterministic virtual sensor emulator (Stage 3, Phase 2A)."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from gridmind.schemas import SensorQualityFlag, TelemetryFrame
from gridmind.simulation import (
    OpenDSSEngine,
    TransformerThermalBank,
    load_c5791_config,
)
from gridmind.simulation.virtual_sensors import (
    SensorConfig,
    VirtualSensorEmulator,
    load_sensor_config,
)

ROOT = Path(__file__).resolve().parents[2]
IEEE13_CONFIG = ROOT / "configs" / "feeder_ieee13.yaml"
SENSORS_CONFIG = ROOT / "configs" / "sensors.yaml"
THERMAL_CONFIG = load_c5791_config(ROOT / "configs" / "transformer_c5791.yaml")
TIMESTAMP = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
DT_SECONDS = 900.0
AMBIENT_C = 30.0
SUBSTATION_BUS = "sourcebus"


@pytest.fixture(scope="module")
def snapshot_and_thermal():
    """One real OpenDSS solve plus the matching thermal states."""
    engine = OpenDSSEngine.from_yaml(IEEE13_CONFIG)
    engine.load()
    snapshot = engine.solve()
    bank = TransformerThermalBank.from_snapshot(snapshot, THERMAL_CONFIG, ambient_c=AMBIENT_C)
    thermal_states = bank.step_from_snapshot(snapshot, AMBIENT_C, DT_SECONDS)
    meter_loads = engine.get_load_kw_by_name()
    return snapshot, thermal_states, meter_loads


def _emulate(
    emulator: VirtualSensorEmulator,
    snapshot_and_thermal: tuple,
    *,
    pv_outputs_kw: dict[str, float] | None = None,
    bess_power_kw: dict[str, float] | None = None,
) -> TelemetryFrame:
    snapshot, thermal_states, meter_loads = snapshot_and_thermal
    return emulator.emulate(
        snapshot=snapshot,
        thermal_states=thermal_states,
        timestamp_utc=TIMESTAMP,
        dt_seconds=DT_SECONDS,
        ambient_temp_c=AMBIENT_C,
        bess_soc_pct={"gridmind_bess_671": 50.0},
        bess_power_kw=bess_power_kw or {"gridmind_bess_671": 0.0},
        pv_outputs_kw=pv_outputs_kw or {"gridmind_pv_671": 0.0},
        meter_loads_kw=meter_loads,
    )


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
def test_default_sensor_config_matches_yaml() -> None:
    config = load_sensor_config(SENSORS_CONFIG)
    assert config.seed == 42
    assert config.voltage_noise_std_pu == 0.004
    assert config.current_noise_std_pct == 1.0
    assert config.temp_noise_std_c == 0.35
    assert config.meter_noise_std_pct == 0.5
    assert config.ami_observability_ratio == 0.35
    assert config.delay_ms_mean == 45.0
    assert config.delay_ms_std == 15.0
    assert config.delay_ms_max == 250.0
    assert config.packet_dropout_prob == 0.0
    assert config.drift_sensors == {}
    assert config.ntl_bypass_meters == {}
    assert config.mqtt_topic_prefix == "gridmind"


def test_sensor_config_validation() -> None:
    with pytest.raises(ValueError, match="ntl_bypass_meters"):
        SensorConfig(ntl_bypass_meters={"s1": 0.95})
    with pytest.raises(ValueError, match="delay_ms_max"):
        SensorConfig(delay_ms_mean=300.0, delay_ms_max=250.0)
    with pytest.raises(ValueError, match="mqtt_topic_prefix"):
        SensorConfig(mqtt_topic_prefix="grid/mind")
    with pytest.raises(ValueError):
        SensorConfig(ami_observability_ratio=1.5)


# --------------------------------------------------------------------------- #
# Determinism
# --------------------------------------------------------------------------- #
def test_same_seed_produces_bit_identical_frames(snapshot_and_thermal: tuple) -> None:
    config = load_sensor_config(SENSORS_CONFIG)
    first = VirtualSensorEmulator(config, substation_bus=SUBSTATION_BUS)
    second = VirtualSensorEmulator(config, substation_bus=SUBSTATION_BUS)

    frame_a = _emulate(first, snapshot_and_thermal)
    frame_b = _emulate(second, snapshot_and_thermal)

    assert frame_a == frame_b
    assert frame_a.model_dump_json() == frame_b.model_dump_json()


def test_different_seeds_produce_distinct_noise(snapshot_and_thermal: tuple) -> None:
    base = load_sensor_config(SENSORS_CONFIG)
    first = VirtualSensorEmulator(
        base.model_copy(update={"seed": 1}), substation_bus=SUBSTATION_BUS
    )
    second = VirtualSensorEmulator(
        base.model_copy(update={"seed": 2}), substation_bus=SUBSTATION_BUS
    )

    frame_a = _emulate(first, snapshot_and_thermal)
    frame_b = _emulate(second, snapshot_and_thermal)

    assert frame_a != frame_b
    assert frame_a.frame_id == frame_b.frame_id


def test_repeated_calls_on_one_emulator_advance_the_stream(
    snapshot_and_thermal: tuple,
) -> None:
    emulator = VirtualSensorEmulator(
        load_sensor_config(SENSORS_CONFIG), substation_bus=SUBSTATION_BUS
    )
    first = _emulate(emulator, snapshot_and_thermal)
    second = _emulate(emulator, snapshot_and_thermal)
    assert first != second


# --------------------------------------------------------------------------- #
# Sparsity masking
# --------------------------------------------------------------------------- #
def test_substation_is_always_observed_and_blind_spots_are_masked(
    snapshot_and_thermal: tuple,
) -> None:
    emulator = VirtualSensorEmulator(
        load_sensor_config(SENSORS_CONFIG), substation_bus=SUBSTATION_BUS
    )
    frame = _emulate(emulator, snapshot_and_thermal)

    assert SUBSTATION_BUS in emulator.observed_buses
    substation = frame.bus_measurements[SUBSTATION_BUS]
    assert substation.observed is True
    assert substation.quality is not SensorQualityFlag.MISSING
    assert substation.phase_voltages_pu

    unobserved = [item for item in frame.bus_measurements.values() if not item.observed]
    assert unobserved
    for measurement in unobserved:
        assert measurement.quality is SensorQualityFlag.MISSING
        assert measurement.phase_voltages_pu == {}
        assert measurement.phase_angles_deg is None
        assert measurement.measurement_delay_ms == 0.0

    assert frame.sensor_observability_pct == pytest.approx(
        100.0 * len(emulator.observed_buses) / len(frame.bus_measurements)
    )


def test_full_observability_ratio_observes_every_bus(snapshot_and_thermal: tuple) -> None:
    config = load_sensor_config(SENSORS_CONFIG).model_copy(
        update={"ami_observability_ratio": 1.0}
    )
    emulator = VirtualSensorEmulator(config, substation_bus=SUBSTATION_BUS)
    frame = _emulate(emulator, snapshot_and_thermal)

    assert all(item.observed for item in frame.bus_measurements.values())
    assert frame.sensor_observability_pct == 100.0


def test_observed_buses_require_a_first_frame() -> None:
    emulator = VirtualSensorEmulator(
        load_sensor_config(SENSORS_CONFIG), substation_bus=SUBSTATION_BUS
    )
    with pytest.raises(RuntimeError, match="first emulate"):
        _ = emulator.observed_buses


# --------------------------------------------------------------------------- #
# Drift, noise and latency
# --------------------------------------------------------------------------- #
def test_drift_bias_is_exact_and_flagged(snapshot_and_thermal: tuple) -> None:
    config = load_sensor_config(SENSORS_CONFIG).model_copy(
        update={"voltage_noise_std_pu": 0.0, "drift_sensors": {"671": 0.05}}
    )
    emulator = VirtualSensorEmulator(config, substation_bus=SUBSTATION_BUS)
    frame = _emulate(emulator, snapshot_and_thermal)

    snapshot = snapshot_and_thermal[0]
    measurement = frame.bus_measurements["671"]
    assert measurement.quality is SensorQualityFlag.DRIFTED
    for phase, true_value in snapshot.bus_voltages_pu["671"].items():
        assert measurement.phase_voltages_pu[phase] == pytest.approx(true_value + 0.05, abs=1e-12)


def test_noise_free_configuration_reports_ok_quality(snapshot_and_thermal: tuple) -> None:
    config = load_sensor_config(SENSORS_CONFIG).model_copy(
        update={"voltage_noise_std_pu": 0.0, "delay_ms_std": 0.0, "delay_ms_mean": 10.0}
    )
    emulator = VirtualSensorEmulator(config, substation_bus=SUBSTATION_BUS)
    frame = _emulate(emulator, snapshot_and_thermal)

    measurement = frame.bus_measurements[SUBSTATION_BUS]
    assert measurement.quality is SensorQualityFlag.OK
    assert measurement.measurement_delay_ms == pytest.approx(10.0)


def test_large_latency_is_flagged_delayed(snapshot_and_thermal: tuple) -> None:
    config = load_sensor_config(SENSORS_CONFIG).model_copy(
        update={"delay_ms_mean": 200.0, "delay_ms_std": 0.0, "delay_ms_max": 250.0}
    )
    emulator = VirtualSensorEmulator(config, substation_bus=SUBSTATION_BUS)
    frame = _emulate(emulator, snapshot_and_thermal)

    observed = [item for item in frame.bus_measurements.values() if item.observed]
    assert observed
    assert all(item.quality is SensorQualityFlag.DELAYED for item in observed)


def test_drift_takes_precedence_over_delay_flag(snapshot_and_thermal: tuple) -> None:
    config = load_sensor_config(SENSORS_CONFIG).model_copy(
        update={
            "delay_ms_mean": 200.0,
            "delay_ms_std": 0.0,
            "drift_sensors": {"671": 0.01},
        }
    )
    emulator = VirtualSensorEmulator(config, substation_bus=SUBSTATION_BUS)
    frame = _emulate(emulator, snapshot_and_thermal)
    assert frame.bus_measurements["671"].quality is SensorQualityFlag.DRIFTED


def test_packet_dropout_masks_observed_buses(snapshot_and_thermal: tuple) -> None:
    config = load_sensor_config(SENSORS_CONFIG).model_copy(
        update={"ami_observability_ratio": 1.0, "packet_dropout_prob": 0.5}
    )
    emulator = VirtualSensorEmulator(config, substation_bus=SUBSTATION_BUS)
    frame = _emulate(emulator, snapshot_and_thermal)

    missing = [item for item in frame.bus_measurements.values() if not item.observed]
    assert missing
    assert all(item.quality is SensorQualityFlag.MISSING for item in missing)


# --------------------------------------------------------------------------- #
# Smart meters and NTL injection
# --------------------------------------------------------------------------- #
def test_meter_energy_is_derived_from_real_load_power(snapshot_and_thermal: tuple) -> None:
    _snapshot, _thermal, meter_loads = snapshot_and_thermal
    config = load_sensor_config(SENSORS_CONFIG).model_copy(update={"meter_noise_std_pct": 0.0})
    emulator = VirtualSensorEmulator(config, substation_bus=SUBSTATION_BUS)
    frame = _emulate(emulator, snapshot_and_thermal)

    assert set(frame.smart_meters) == set(meter_loads)
    meter_id, (bus_id, load_kw) = next(iter(meter_loads.items()))
    reading = frame.smart_meters[meter_id]
    assert reading.bus_id == bus_id
    assert reading.true_interval_kwh == pytest.approx(load_kw * DT_SECONDS / 3600.0)
    assert reading.interval_kwh == pytest.approx(reading.true_interval_kwh)


def test_ntl_bypass_reduces_interval_energy_exactly(snapshot_and_thermal: tuple) -> None:
    config = load_sensor_config(SENSORS_CONFIG).model_copy(
        update={"meter_noise_std_pct": 0.0, "ntl_bypass_meters": {"671": 0.30}}
    )
    emulator = VirtualSensorEmulator(config, substation_bus=SUBSTATION_BUS)
    frame = _emulate(emulator, snapshot_and_thermal)

    reading = frame.smart_meters["671"]
    assert reading.true_interval_kwh is not None
    assert reading.interval_kwh == pytest.approx(reading.true_interval_kwh * 0.70)


# --------------------------------------------------------------------------- #
# Frame contents and failure modes
# --------------------------------------------------------------------------- #
def test_frame_carries_physics_and_dispatch_context(snapshot_and_thermal: tuple) -> None:
    snapshot, _thermal, _meters = snapshot_and_thermal
    emulator = VirtualSensorEmulator(
        load_sensor_config(SENSORS_CONFIG), substation_bus=SUBSTATION_BUS
    )
    frame = _emulate(
        emulator,
        snapshot_and_thermal,
        pv_outputs_kw={"gridmind_pv_671": 123.0},
        bess_power_kw={"gridmind_bess_671": -50.0},
    )

    assert frame.frame_id == f"{snapshot.feeder_id}-step-{snapshot.step_index:05d}"
    assert frame.sim_step == snapshot.step_index
    assert frame.dt_seconds == DT_SECONDS
    assert frame.substation_p_kw == snapshot.substation_p_kw
    assert frame.technical_losses_kw == snapshot.total_losses_kw
    assert frame.switch_states == snapshot.switch_states
    assert frame.pv_outputs_kw == {"gridmind_pv_671": 123.0}
    assert frame.bess_power_kw == {"gridmind_bess_671": -50.0}
    assert frame.bess_soc_pct == {"gridmind_bess_671": 50.0}
    assert set(frame.transformers) == set(snapshot.transformer_metrics)
    assert frame.metadata["substation_bus"] == SUBSTATION_BUS


def test_missing_thermal_state_is_rejected(snapshot_and_thermal: tuple) -> None:
    snapshot, _thermal_states, meter_loads = snapshot_and_thermal
    emulator = VirtualSensorEmulator(
        load_sensor_config(SENSORS_CONFIG), substation_bus=SUBSTATION_BUS
    )
    with pytest.raises(KeyError, match="thermal state"):
        emulator.emulate(
            snapshot=snapshot,
            thermal_states={},
            timestamp_utc=TIMESTAMP,
            dt_seconds=DT_SECONDS,
            ambient_temp_c=AMBIENT_C,
            bess_soc_pct={},
            bess_power_kw={},
            pv_outputs_kw={},
            meter_loads_kw=meter_loads,
        )


def test_invalid_step_size_is_rejected(snapshot_and_thermal: tuple) -> None:
    snapshot, thermal_states, meter_loads = snapshot_and_thermal
    emulator = VirtualSensorEmulator(
        load_sensor_config(SENSORS_CONFIG), substation_bus=SUBSTATION_BUS
    )
    with pytest.raises(ValueError, match="dt_seconds"):
        emulator.emulate(
            snapshot=snapshot,
            thermal_states=thermal_states,
            timestamp_utc=TIMESTAMP,
            dt_seconds=0.0,
            ambient_temp_c=AMBIENT_C,
            bess_soc_pct={},
            bess_power_kw={},
            pv_outputs_kw={},
            meter_loads_kw=meter_loads,
        )
