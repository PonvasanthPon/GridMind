"""Part B Stage 1 integration: telemetry stream -> ONNX-ready pipeline -> WLS.

Each test replays a canonical scenario through
``ScenarioRunner -> TelemetryPublisher -> InMemoryTelemetryBroker ->
TelemetrySubscriber -> ThreePhaseWLSEstimator`` with no external daemons.
"""

from pathlib import Path

from gridmind.modules.state_estimation import (
    ThreePhaseNetworkModel,
    ThreePhaseWLSEstimator,
    load_state_estimation_config,
)
from gridmind.schemas import StateEstimateResult, TelemetryFrame
from gridmind.simulation import OpenDSSEngine
from gridmind.simulation.scenario_runner import ScenarioRunner, load_scenario_config
from gridmind.telemetry import (
    InMemoryTelemetryBroker,
    TelemetryPublisher,
    TelemetrySubscriber,
)

ROOT = Path(__file__).resolve().parents[2]
SCENARIOS = ROOT / "configs" / "scenarios"
ESTIMATION_CONFIG = load_state_estimation_config(ROOT / "configs" / "state_estimation.yaml")
STREAM_STEPS = 24
RMSE_LIMIT_PU = 0.015


def _stream(
    scenario_file: str, feeder_yaml: str, feeder_id: str, steps: int
) -> tuple[list[StateEstimateResult], TelemetrySubscriber, int]:
    """Replay ``steps`` scenario steps straight into the state estimator."""
    base_engine = OpenDSSEngine.from_yaml(ROOT / feeder_yaml)
    base_engine.load()
    estimator = ThreePhaseWLSEstimator(
        ThreePhaseNetworkModel(base_engine), ESTIMATION_CONFIG
    )

    broker = InMemoryTelemetryBroker()
    broker.connect()
    publisher = TelemetryPublisher(broker, topic_prefix="gridmind")
    subscriber = TelemetrySubscriber(broker, topic_prefix="gridmind", feeder_id=feeder_id)

    config = load_scenario_config(SCENARIOS / scenario_file).model_copy(
        update={"num_steps": steps}
    )
    runner = ScenarioRunner(config, project_root=ROOT, publisher=publisher)

    results: list[StateEstimateResult] = []

    def on_frame(frame: TelemetryFrame) -> None:
        snapshot = runner.last_snapshot
        results.append(
            estimator.estimate(
                frame,
                ground_truth_voltages=snapshot.bus_voltages_pu if snapshot is not None else None,
            )
        )

    subscriber.subscribe(on_frame)
    run_result = runner.run()
    return results, subscriber, run_result.frames_published


def test_scenario_a_overload_stream_produces_estimates() -> None:
    results, subscriber, published = _stream(
        "scenario_a_overload.yaml", "configs/feeder_ieee13.yaml", "ieee13", STREAM_STEPS
    )

    assert len(results) == STREAM_STEPS
    assert published == STREAM_STEPS
    assert subscriber.received_count == STREAM_STEPS
    assert subscriber.dead_letter_count == 0

    for result in results:
        assert result.converged is True
        assert result.feeder_id == "ieee13"
        assert result.voltage_rmse_pu is not None
        assert result.voltage_rmse_pu < RMSE_LIMIT_PU
        assert result.solve_time_ms < 25.0
        assert sum(len(phases) for phases in result.estimated_voltages_pu.values()) == 41


def test_scenario_c_solar_stream_produces_estimates() -> None:
    results, subscriber, published = _stream(
        "scenario_c_solar_ntl.yaml", "configs/feeder_ieee123.yaml", "ieee123", STREAM_STEPS
    )

    assert len(results) == STREAM_STEPS
    assert published == STREAM_STEPS
    assert subscriber.received_count == STREAM_STEPS
    assert subscriber.dead_letter_count == 0

    for result in results:
        assert result.converged is True
        assert result.feeder_id == "ieee123"
        assert result.voltage_rmse_pu is not None
        assert result.voltage_rmse_pu < RMSE_LIMIT_PU
        assert sum(len(phases) for phases in result.estimated_voltages_pu.values()) == 278


def test_full_scenario_c_sweep_covers_the_pv_surge() -> None:
    """Full 96-step replay so the midday PV plateau is actually exercised."""
    results, subscriber, _published = _stream(
        "scenario_c_solar_ntl.yaml", "configs/feeder_ieee123.yaml", "ieee123", 96
    )

    assert len(results) == 96
    assert subscriber.received_count == 96
    assert subscriber.dead_letter_count == 0
    assert all(result.converged for result in results)

    worst = max(result.voltage_rmse_pu for result in results if result.voltage_rmse_pu is not None)
    assert worst < RMSE_LIMIT_PU
    assert all(result.bad_data_flags == [] for result in results)
