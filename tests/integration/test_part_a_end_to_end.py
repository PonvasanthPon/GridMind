"""End-to-end Part A integration tests (Stage 3).

Each test replays a full canonical scenario through
``ScenarioRunner -> OpenDSSEngine -> TransformerThermalBank ->
VirtualSensorEmulator -> TelemetryPublisher -> InMemoryTelemetryBroker ->
TelemetrySubscriber`` with no running Mosquitto daemon required.
"""

from pathlib import Path

import pytest

from gridmind.schemas import TelemetryFrame
from gridmind.simulation.scenario_runner import ScenarioRunner
from gridmind.telemetry import (
    InMemoryTelemetryBroker,
    TelemetryPublisher,
    TelemetrySubscriber,
)

ROOT = Path(__file__).resolve().parents[2]
SCENARIOS = ROOT / "configs" / "scenarios"


def _run_scenario(
    scenario_file: str, feeder_id: str
) -> tuple[list[TelemetryFrame], TelemetrySubscriber, InMemoryTelemetryBroker]:
    broker = InMemoryTelemetryBroker()
    broker.connect()
    publisher = TelemetryPublisher(broker, topic_prefix="gridmind")
    subscriber = TelemetrySubscriber(broker, topic_prefix="gridmind", feeder_id=feeder_id)
    received: list[TelemetryFrame] = []
    subscriber.subscribe(received.append)

    runner = ScenarioRunner.from_yaml(
        SCENARIOS / scenario_file, project_root=ROOT, publisher=publisher
    )
    result = runner.run()
    return result.frames, subscriber, broker


# --------------------------------------------------------------------------- #
# Scenario A - 96-step (24 h) transformer thermal overload
# --------------------------------------------------------------------------- #
def test_scenario_a_streams_96_frames_with_zero_drops() -> None:
    frames, subscriber, broker = _run_scenario("scenario_a_overload.yaml", "ieee13")

    assert len(frames) == 96
    assert subscriber.received_count == 96
    assert subscriber.dead_letter_count == 0
    # 96 frame envelopes + 96 x 5 transformer payloads
    assert broker.published_count == 96 * (1 + 5)
    assert broker.delivered_count == 96
    assert [frame.sim_step for frame in frames] == list(range(96))
    assert frames[0].frame_id == "ieee13-step-00000"
    assert frames[-1].frame_id == "ieee13-step-00095"
    assert frames[0].dt_seconds == 900.0


def test_scenario_a_is_deterministically_replayable() -> None:
    first, _subscriber_a, _broker_a = _run_scenario("scenario_a_overload.yaml", "ieee13")
    second, _subscriber_b, _broker_b = _run_scenario("scenario_a_overload.yaml", "ieee13")

    assert len(first) == len(second) == 96
    assert first == second
    assert [frame.model_dump_json() for frame in first] == [
        frame.model_dump_json() for frame in second
    ]


def test_scenario_a_overload_raises_hot_spot_temperature() -> None:
    frames, _subscriber, _broker = _run_scenario("scenario_a_overload.yaml", "ieee13")

    hot_spots = [frame.transformers["sub"].hot_spot_temp_c for frame in frames]
    peak = max(hot_spots)

    assert peak > 130.0
    assert peak > hot_spots[0] + 20.0
    assert frames[-1].transformers["sub"].load_factor_k > 0.0
    assert all(frame.sensor_observability_pct > 0.0 for frame in frames)


# --------------------------------------------------------------------------- #
# Scenario B - primary feeder fault and FLISR
# --------------------------------------------------------------------------- #
def test_scenario_b_fault_sag_and_clean_recovery() -> None:
    frames, subscriber, _broker = _run_scenario("scenario_b_flisr.yaml", "ieee123")

    assert len(frames) == 24
    assert subscriber.received_count == 24
    assert subscriber.dead_letter_count == 0
    # FLISR needs full observability, so every bus is instrumented
    assert all(frame.sensor_observability_pct == 100.0 for frame in frames)

    # SLG on bus 60 is active for steps 8..11 and cleared at step 12
    for step in range(8, 12):
        measurement = frames[step].bus_measurements["60"]
        assert measurement.observed is True
        assert measurement.phase_voltages_pu[1] < 0.70
    for step in (12, 13, 14, 15):
        assert frames[step].bus_measurements["60"].phase_voltages_pu[1] > 0.90

    # 3PH on bus 67 is active for steps 16..19 and cleared at step 20
    for step in range(16, 20):
        measurement = frames[step].bus_measurements["67"]
        assert measurement.observed is True
        assert all(value < 0.70 for value in measurement.phase_voltages_pu.values())
    for step in (20, 21, 22, 23):
        assert all(
            value > 0.90 for value in frames[step].bus_measurements["67"].phase_voltages_pu.values()
        )


# --------------------------------------------------------------------------- #
# Scenario C - midday solar surge with NTL injection
# --------------------------------------------------------------------------- #
def test_scenario_c_pv_peak_and_ntl_shortfall() -> None:
    frames, subscriber, _broker = _run_scenario("scenario_c_solar_ntl.yaml", "ieee123")

    assert len(frames) == 96
    assert subscriber.received_count == 96
    assert subscriber.dead_letter_count == 0

    # PV is held at 100 % of nameplate for steps 40..56 (10:00-14:00)
    for step in range(40, 57):
        assert frames[step].pv_outputs_kw["gridmind_pv_13"] == pytest.approx(300.0)
        assert frames[step].pv_outputs_kw["gridmind_pv_97"] == pytest.approx(200.0)
    assert frames[0].pv_outputs_kw["gridmind_pv_13"] == pytest.approx(0.0)
    assert frames[95].pv_outputs_kw["gridmind_pv_13"] == pytest.approx(0.0)

    midday = frames[48]
    bypass_expectations = {"s47": 0.30, "s48": 0.45, "s49b": 0.50, "s50c": 0.02}
    for meter_id, fraction in bypass_expectations.items():
        reading = midday.smart_meters[meter_id]
        assert reading.true_interval_kwh is not None
        assert reading.true_interval_kwh > 0.0
        assert reading.interval_kwh == pytest.approx(
            reading.true_interval_kwh * (1.0 - fraction), rel=0.05
        )

    # An untouched meter still reports the true interval energy
    clean = midday.smart_meters["s1a"]
    assert clean.true_interval_kwh is not None
    assert clean.interval_kwh == pytest.approx(clean.true_interval_kwh, rel=0.05)
