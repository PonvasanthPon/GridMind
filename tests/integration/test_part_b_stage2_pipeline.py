"""Part B Stage 2 integration: Modules 4 + 1 (Scenario A) and Modules 4 + 2 (Scenario B).

Both tests stream a canonical scenario through
``ScenarioRunner -> TelemetryPublisher -> InMemoryTelemetryBroker ->
TelemetrySubscriber -> ThreePhaseWLSEstimator -> Module 1 / Module 2`` with no
external daemon and no disk mutation.
"""

from pathlib import Path

import pytest

from gridmind.edge_runtime import OnnxPluginHost
from gridmind.modules.fault_flisr import FlisrCoordinator, load_flisr_config
from gridmind.modules.state_estimation import (
    ThreePhaseNetworkModel,
    ThreePhaseWLSEstimator,
    load_state_estimation_config,
)
from gridmind.modules.transformer_intel import (
    TransformerIntelligenceMonitor,
    load_transformer_intel_config,
)
from gridmind.schemas import (
    FaultType,
    FlisrPlanEvent,
    RiskLevel,
    StateEstimateResult,
    TelemetryFrame,
    TransformerRiskEvent,
)
from gridmind.simulation import load_c5791_config
from gridmind.simulation.scenario_runner import ScenarioRunner, load_scenario_config
from gridmind.telemetry import (
    InMemoryTelemetryBroker,
    TelemetryPublisher,
    TelemetrySubscriber,
)

ROOT = Path(__file__).resolve().parents[2]
SCENARIOS = ROOT / "configs" / "scenarios"
ESTIMATION_CONFIG = load_state_estimation_config(ROOT / "configs" / "state_estimation.yaml")
THERMAL_CONFIG = load_c5791_config(ROOT / "configs" / "transformer_c5791.yaml")
INTEL_CONFIG = load_transformer_intel_config(ROOT / "configs" / "transformer_intel.yaml")
FLISR_CONFIG = load_flisr_config(ROOT / "configs" / "flisr.yaml")


def _broker_pipeline(feeder_id: str) -> tuple[
    InMemoryTelemetryBroker, TelemetryPublisher, TelemetrySubscriber
]:
    broker = InMemoryTelemetryBroker()
    broker.connect()
    publisher = TelemetryPublisher(broker, topic_prefix="gridmind")
    subscriber = TelemetrySubscriber(broker, topic_prefix="gridmind", feeder_id=feeder_id)
    return broker, publisher, subscriber


# --------------------------------------------------------------------------- #
# Scenario A - Modules 4 + 1 (overload early warning)
# --------------------------------------------------------------------------- #
def test_scenario_a_streams_through_state_estimation_and_transformer_intel() -> None:
    _broker, publisher, subscriber = _broker_pipeline("ieee13")
    runner = ScenarioRunner.from_yaml(
        SCENARIOS / "scenario_a_overload.yaml", project_root=ROOT, publisher=publisher
    )
    estimator = ThreePhaseWLSEstimator(ThreePhaseNetworkModel(runner.engine), ESTIMATION_CONFIG)
    host = OnnxPluginHost(require_checksum=True)
    monitor = TransformerIntelligenceMonitor(host, THERMAL_CONFIG, INTEL_CONFIG, project_root=ROOT)

    estimates: list[StateEstimateResult] = []
    risk_by_step: list[dict[str, TransformerRiskEvent]] = []

    def on_frame(frame: TelemetryFrame) -> None:
        snapshot = runner.last_snapshot
        assert snapshot is not None
        estimate = estimator.estimate(frame, ground_truth_voltages=snapshot.bus_voltages_pu)
        estimates.append(estimate)
        risk_by_step.append({event.asset_id: event for event in monitor.evaluate(frame, estimate)})

    subscriber.subscribe(on_frame)
    result = runner.run()

    assert result.total_steps == 96
    assert [frame.sim_step for frame in result.frames] == list(range(96))
    assert subscriber.received_count == 96
    assert subscriber.dead_letter_count == 0
    assert len(estimates) == 96
    assert all(estimate.converged for estimate in estimates)
    assert all(
        estimate.voltage_rmse_pu is not None and estimate.voltage_rmse_pu < 0.015
        for estimate in estimates
    )

    sub_events = [step["sub"] for step in risk_by_step]
    assert len(sub_events) == 96
    first_warning = next(
        index
        for index, event in enumerate(sub_events)
        if event.risk_level in (RiskLevel.ELEVATED, RiskLevel.HIGH, RiskLevel.CRITICAL)
    )
    first_breach = next(
        index for index, event in enumerate(sub_events) if event.hot_spot_c >= 120.0
    )
    assert first_warning < first_breach
    assert sub_events[0].risk_level is RiskLevel.NORMAL
    assert any(event.recommended_headroom_kva == 0.0 for event in sub_events)
    assert any(
        event.risk_level is RiskLevel.CRITICAL for event in sub_events
    )

    metrics = host.get_metrics("transformer_risk")
    assert metrics.total_inferences == 96 * 5
    assert metrics.error_count == 0
    assert metrics.p50_latency_ms is not None
    assert metrics.p95_latency_ms is not None
    assert metrics.p95_latency_ms >= metrics.p50_latency_ms


# --------------------------------------------------------------------------- #
# Scenario B - Modules 4 + 2 (fault detection + FLISR)
# --------------------------------------------------------------------------- #
def test_scenario_b_streams_through_state_estimation_and_flisr() -> None:
    scenario = load_scenario_config(SCENARIOS / "scenario_b_flisr.yaml")
    _broker, publisher, subscriber = _broker_pipeline("ieee123")
    runner = ScenarioRunner(scenario, project_root=ROOT, publisher=publisher)

    # The coordinator must bind to the runner's engine: OpenDSS is a process-wide
    # singleton and the tie lines live in the active circuit.
    coordinator = FlisrCoordinator(runner.engine, FLISR_CONFIG)
    estimator = ThreePhaseWLSEstimator(
        ThreePhaseNetworkModel(runner.engine, coordinator.base_snapshot), ESTIMATION_CONFIG
    )

    plans: list[FlisrPlanEvent] = []
    estimates: list[StateEstimateResult] = []

    def on_frame(frame: TelemetryFrame) -> None:
        snapshot = runner.last_snapshot
        assert snapshot is not None
        estimate = estimator.estimate(frame, ground_truth_voltages=snapshot.bus_voltages_pu)
        estimates.append(estimate)
        plans.append(coordinator.process(frame, estimate))

    subscriber.subscribe(on_frame)
    result = runner.run()

    assert result.total_steps == 24
    assert [frame.sim_step for frame in result.frames] == list(range(24))
    assert subscriber.received_count == 24
    assert subscriber.dead_letter_count == 0
    assert len(plans) == 24
    assert all(estimate.converged for estimate in estimates)

    # Healthy steps 0..7
    for step in range(0, 8):
        plan = plans[step]
        assert plan.fault_detected is False
        assert plan.fault_type is FaultType.NONE
        assert plan.switching_sequence == []
        assert plan.requires_operator_approval is True

    # SLG on bus 60: active steps 8..11, cleared at step 12
    slg_zone = coordinator.graph.zone_of("60")
    for step in range(8, 12):
        plan = plans[step]
        assert plan.fault_detected is True
        assert plan.fault_type is FaultType.SLG
        assert plan.suspected_section == slg_zone
        assert plan.radiality_verified is True
        assert plan.powerflow_verified is True
        assert plan.requires_operator_approval is True
        assert plan.unserved_kw == pytest.approx(1975.0)
        assert plan.restored_kw == pytest.approx(1425.0)
        assert [item.action for item in plan.switching_sequence] == [
            "OPEN",
            "OPEN",
            "OPEN",
            "CLOSE",
        ]
        assert [item.switch_name for item in plan.switching_sequence] == [
            "Line.Sw2",
            "Line.Sw4",
            "Line.Sw6",
            "Line.gridmind_tie_135_160",
        ]

    # Clean recovery after clearance: steps 12..15
    for step in range(12, 16):
        assert plans[step].fault_detected is False
        assert plans[step].fault_type is FaultType.NONE

    # 3PH on bus 67: active steps 16..19, cleared at step 20
    three_phase_zone = coordinator.graph.zone_of("67")
    for step in range(16, 20):
        plan = plans[step]
        assert plan.fault_detected is True
        assert plan.fault_type is FaultType.THREE_PHASE
        assert plan.suspected_section == three_phase_zone
        assert plan.radiality_verified is True
        assert plan.powerflow_verified is True
        assert plan.unserved_kw == pytest.approx(1425.0)
        assert plan.restored_kw == pytest.approx(320.0)
        assert [item.action for item in plan.switching_sequence] == ["OPEN", "OPEN", "CLOSE"]
        assert plan.switching_sequence[-1].switch_name == "Line.gridmind_tie_151_300"

    for step in range(20, 24):
        assert plans[step].fault_detected is False
        assert plans[step].fault_type is FaultType.NONE

    # Every plan is a valid, operator-gated contract
    for plan in plans:
        assert FlisrPlanEvent.model_validate_json(plan.model_dump_json()) == plan

    # The advisory FLISR loop never mutated the live engine's switching state
    switch_states = runner.engine.get_switch_states()
    assert all(closed for name, closed in switch_states.items() if "tie" not in name)
    assert not any(closed for name, closed in switch_states.items() if "gridmind_tie" in name)
    assert runner.engine.active_fault is None
