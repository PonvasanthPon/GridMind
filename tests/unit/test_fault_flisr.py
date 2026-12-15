"""Unit tests for Module 2 - fault detection, zone isolation and FLISR restoration."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import pytest

from gridmind.modules.fault_flisr import (
    FaultDetectionResult,
    FaultDetector,
    FaultZoneLocator,
    FeederTopologyGraph,
    FlisrCoordinator,
    FlisrRestorer,
    load_flisr_config,
)
from gridmind.schemas import FaultType, FlisrPlanEvent, StateEstimateResult
from gridmind.simulation import OpenDSSEngine, TransformerThermalBank, load_c5791_config
from gridmind.simulation.scenario_runner import ScenarioRunner
from gridmind.simulation.virtual_sensors import SensorConfig, VirtualSensorEmulator

FaultKind = Literal["SLG", "LL", "3PH"]

ROOT = Path(__file__).resolve().parents[2]
IEEE13_CONFIG = ROOT / "configs" / "feeder_ieee13.yaml"
IEEE123_CONFIG = ROOT / "configs" / "feeder_ieee123.yaml"
FLISR_CONFIG = ROOT / "configs" / "flisr.yaml"
THERMAL_CONFIG = load_c5791_config(ROOT / "configs" / "transformer_c5791.yaml")
TIMESTAMP = datetime(2026, 12, 15, 6, 0, tzinfo=UTC)
DT_SECONDS = 900.0
AMBIENT_C = 25.0
FULL_VISIBILITY = SensorConfig(seed=1, ami_observability_ratio=1.0, voltage_noise_std_pu=0.004)


@pytest.fixture(scope="module")
def flisr_config():
    return load_flisr_config(FLISR_CONFIG)


class _Harness:
    """IEEE 123 engine with the configured tie lines attached in memory."""

    def __init__(self, config) -> None:
        self.config = config
        self.engine = OpenDSSEngine.from_yaml(IEEE123_CONFIG)
        self.engine.load()
        for tie in config.tie_switches:
            self.engine.add_tie_switch(
                tie.name,
                tie.bus1,
                tie.bus2,
                phases=tie.phases,
                r_ohm=tie.r_ohm,
                x_ohm=tie.x_ohm,
            )
        base = self.engine.solve(advance_step=False)
        self.graph = FeederTopologyGraph(self.engine)
        self.locator = FaultZoneLocator(self.graph)
        self.detector = FaultDetector(config, base)
        self.bank = TransformerThermalBank(THERMAL_CONFIG, self.engine.transformer_names)
        self.emulator = VirtualSensorEmulator(
            FULL_VISIBILITY, substation_bus=self.engine.source_bus
        )
        # Built on the healthy base network, exactly as in production.
        self.coordinator = FlisrCoordinator(self.engine, config, base_snapshot=base)

    def _frame_from(self, snapshot):
        thermal = self.bank.step_from_snapshot(snapshot, AMBIENT_C, DT_SECONDS)
        return self.emulator.emulate(
            snapshot=snapshot,
            thermal_states=thermal,
            timestamp_utc=TIMESTAMP,
            dt_seconds=DT_SECONDS,
            ambient_temp_c=AMBIENT_C,
            bess_soc_pct={},
            bess_power_kw={},
            pv_outputs_kw={},
            meter_loads_kw=self.engine.get_load_kw_by_name(),
        )

    def solve_faulted(self, bus: str, fault: FaultKind):
        self.engine.reset()
        self.engine.clear_fault()
        self.engine.inject_fault(bus, fault, r_ohm=0.01)
        snapshot = self.engine.solve(advance_step=False)
        return snapshot, self._frame_from(snapshot)

    def base_frame(self):
        self.engine.reset()
        self.engine.clear_fault()
        snapshot = self.engine.solve(advance_step=False)
        return snapshot, self._frame_from(snapshot)


@pytest.fixture
def harness(flisr_config) -> _Harness:
    return _Harness(flisr_config)


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
def test_flisr_config_defaults(flisr_config) -> None:
    detection = flisr_config.fault_detection
    assert detection.voltage_sag_threshold_pu == 0.70
    assert detection.current_surge_ratio == 2.2
    assert detection.min_sagged_buses == 1
    limits = flisr_config.powerflow_limits
    assert limits.v_min_pu == 0.90
    assert limits.v_max_pu == 1.10
    assert limits.max_loading_pct == 120.0
    assert flisr_config.load_priority.default_weight == 1.0
    assert flisr_config.load_priority.weight_for("48") == 1.5
    assert flisr_config.load_priority.weight_for("76") == 1.5
    assert flisr_config.load_priority.weight_for("1") == 1.0
    assert flisr_config.switch_penalty_kw == 1.0
    assert [tie.name for tie in flisr_config.tie_switches] == [
        "gridmind_tie_135_160",
        "gridmind_tie_151_300",
        "gridmind_tie_97_151",
        "gridmind_tie_54_94",
    ]


def test_flisr_config_rejects_invalid_limits() -> None:
    from gridmind.modules.fault_flisr import PowerFlowLimitsConfig, TieSwitchConfig

    with pytest.raises(ValueError, match="v_max_pu"):
        PowerFlowLimitsConfig(v_min_pu=1.0, v_max_pu=0.9)
    with pytest.raises(ValueError):
        TieSwitchConfig(name="t", bus1="1", bus2="2", phases=4)


# --------------------------------------------------------------------------- #
# Detector
# --------------------------------------------------------------------------- #
def test_detector_has_zero_false_positives_on_scenario_a(flisr_config) -> None:
    engine = OpenDSSEngine.from_yaml(IEEE13_CONFIG)
    engine.load()
    base = engine.solve(advance_step=False)
    detector = FaultDetector(flisr_config.model_copy(update={"tie_switches": []}), base)

    scenario = ROOT / "configs/scenarios/scenario_a_overload.yaml"
    result = ScenarioRunner.from_yaml(scenario, project_root=ROOT).run()
    detections = [detector.detect(frame) for frame in result.frames]

    assert len(detections) == 96
    assert sum(detection.fault_detected for detection in detections) == 0
    assert min(detection.min_voltage_pu for detection in detections) > 0.70


def test_detector_has_zero_false_positives_on_scenario_c(flisr_config) -> None:
    engine = OpenDSSEngine.from_yaml(IEEE123_CONFIG)
    engine.load()
    base = engine.solve(advance_step=False)
    detector = FaultDetector(flisr_config, base)

    scenario = ROOT / "configs/scenarios/scenario_c_solar_ntl.yaml"
    result = ScenarioRunner.from_yaml(scenario, project_root=ROOT).run()
    detections = [detector.detect(frame) for frame in result.frames]

    assert len(detections) == 96
    assert sum(detection.fault_detected for detection in detections) == 0


def test_base_load_has_no_fault(harness: _Harness) -> None:
    _snapshot, frame = harness.base_frame()
    detection = harness.detector.detect(frame)
    assert detection.fault_detected is False
    assert detection.fault_type is FaultType.NONE
    assert detection.sagged_phases == []


@pytest.mark.parametrize(
    ("fault", "expected_type", "expected_phases"),
    [
        ("SLG", FaultType.SLG, [1]),
        ("LL", FaultType.LL, [1, 2]),
        ("3PH", FaultType.THREE_PHASE, [1, 2, 3]),
    ],
)
def test_detector_classifies_fault_types(
    harness: _Harness, fault: FaultKind, expected_type: FaultType, expected_phases: list[int]
) -> None:
    _snapshot, frame = harness.solve_faulted("67", fault)
    detection = harness.detector.detect(frame)

    assert detection.fault_detected is True
    assert detection.fault_type is expected_type
    assert detection.sagged_phases == expected_phases
    assert detection.min_voltage_pu < 0.70
    assert detection.max_current_ratio >= 2.2
    assert detection.surged_branches


def test_detector_prefers_raw_observed_sag_over_smoothed_estimate(harness: _Harness) -> None:
    _snapshot, frame = harness.solve_faulted("60", "SLG")
    # A heavily smoothed WLS estimate that hides the sag must not mask the fault
    smoothed = StateEstimateResult(
        timestamp_utc=frame.timestamp_utc,
        sim_step=frame.sim_step,
        feeder_id=frame.feeder_id,
        converged=True,
        estimated_voltages_pu={
            bus: {phase: 1.0 for phase in measurement.phase_voltages_pu}
            for bus, measurement in frame.bus_measurements.items()
        },
        estimated_angles_deg={},
        max_normalized_residual=0.0,
        observability_pct=100.0,
        solve_time_ms=1.0,
    )
    detection = harness.detector.detect(frame, smoothed)
    assert detection.fault_detected is True
    assert detection.fault_type is FaultType.SLG


def test_detector_falls_back_to_state_estimate_for_blind_buses(harness: _Harness) -> None:
    _snapshot, frame = harness.solve_faulted("60", "SLG")
    blind = frame.model_copy(
        update={
            "bus_measurements": {
                bus: measurement.model_copy(
                    update={"observed": False, "phase_voltages_pu": {}}
                )
                for bus, measurement in frame.bus_measurements.items()
            }
        }
    )
    estimate = StateEstimateResult(
        timestamp_utc=frame.timestamp_utc,
        sim_step=frame.sim_step,
        feeder_id=frame.feeder_id,
        converged=True,
        estimated_voltages_pu={
            "60": {1: 0.02, 2: 1.05, 3: 1.02},
            "67": {1: 0.98, 2: 1.0, 3: 1.0},
        },
        estimated_angles_deg={},
        max_normalized_residual=1.0,
        observability_pct=50.0,
        solve_time_ms=1.0,
    )
    detection = harness.detector.detect(blind, estimate)
    assert detection.fault_detected is True
    assert detection.fault_type is FaultType.SLG
    assert detection.max_current_ratio >= 2.2


# --------------------------------------------------------------------------- #
# Topology graph and zone localisation
# --------------------------------------------------------------------------- #
def test_topology_graph_partitions_ieee123_into_switch_bounded_zones(
    harness: _Harness,
) -> None:
    graph = harness.graph
    zones = graph.zones

    assert len(zones) == 9
    all_buses = [bus for zone in zones for bus in zone.buses]
    assert len(all_buses) == len(set(all_buses)) == 132
    assert graph.zone_of("150") == graph.zone_of("150r") == graph.source_zone_id
    assert "60" in graph.zone(graph.zone_of("60")).buses
    assert "67" not in graph.zone(graph.zone_of("60")).buses
    assert sum(zone.total_load_kw for zone in zones) == pytest.approx(3490.0)
    ties = {name for _b1, _b2, name, is_tie, _closed in graph.switch_edges() if is_tie}
    assert "Line.gridmind_tie_135_160" in ties
    assert "Line.Sw7" in ties


def test_locator_identifies_bus60_fault_zone(harness: _Harness) -> None:
    _snapshot, frame = harness.solve_faulted("60", "SLG")
    detection = harness.detector.detect(frame)
    isolation = harness.locator.locate(detection, switch_states=frame.switch_states)
    graph = harness.graph

    zone = graph.zone(isolation.faulted_zone_id)
    assert "60" in zone.buses
    assert isolation.upstream_switch == "Line.Sw2"
    assert isolation.downstream_switches == ["Line.Sw4", "Line.Sw6"]
    assert isolation.downstream_healthy_zones
    assert graph.zone_of("67") in isolation.downstream_healthy_zones
    assert graph.zone_of("300") in isolation.downstream_healthy_zones
    assert "67" in isolation.downstream_healthy_buses
    assert isolation.unserved_kw == pytest.approx(1975.0)  # 550 + 1105 + 320 kW


def test_locator_identifies_bus67_fault_zone(harness: _Harness) -> None:
    _snapshot, frame = harness.solve_faulted("67", "3PH")
    detection = harness.detector.detect(frame)
    isolation = harness.locator.locate(detection, switch_states=frame.switch_states)
    graph = harness.graph

    assert "67" in graph.zone(isolation.faulted_zone_id).buses
    assert isolation.upstream_switch == "Line.Sw4"
    assert isolation.downstream_switches == ["Line.Sw5"]
    assert isolation.downstream_healthy_zones == [graph.zone_of("300")]
    assert isolation.unserved_kw == pytest.approx(1425.0)  # 1105 + 320 kW


def test_locator_rejects_non_fault_detection(harness: _Harness) -> None:
    locator: FaultZoneLocator = harness.locator
    clean = FaultDetectionResult(
        fault_detected=False,
        fault_type=FaultType.NONE,
        candidate_fault_buses=[],
        min_voltage_pu=1.0,
        max_current_ratio=1.0,
        sagged_phases=[],
    )
    with pytest.raises(ValueError, match="fault_detected is False"):
        locator.locate(clean, switch_states={})


def test_graph_exposes_ties_and_source_bus(harness: _Harness) -> None:
    graph = FeederTopologyGraph(harness.engine)
    assert graph.source_bus == harness.engine.source_bus
    assert "Line.gridmind_tie_135_160" in graph.tie_switch_names
    assert graph.load_kw("48") == pytest.approx(210.0)


# --------------------------------------------------------------------------- #
# OpenDSS tie-switch API
# --------------------------------------------------------------------------- #
def test_add_tie_switch_registers_open_tie() -> None:
    engine = OpenDSSEngine.from_yaml(IEEE123_CONFIG)
    engine.load()
    engine.add_tie_switch("probe_tie_135_160", "135", "160", phases=3)

    states = engine.get_switch_states()
    assert states["Line.probe_tie_135_160"] is False
    edge = next(
        edge
        for edge in engine.get_topology_edges()
        if edge.element_name == "Line.probe_tie_135_160"
    )
    assert edge.is_switch is True
    assert edge.is_closed is False
    assert edge.normally_open is True
    assert edge.phases == [1, 2, 3]

    engine.set_switch_state("Line.probe_tie_135_160", True)
    engine.solve(advance_step=False)
    assert engine.get_switch_states()["Line.probe_tie_135_160"] is True
    engine.reset()
    assert engine.get_switch_states()["Line.probe_tie_135_160"] is False


def test_add_tie_switch_validates_inputs() -> None:
    engine = OpenDSSEngine.from_yaml(IEEE123_CONFIG)
    engine.load()
    with pytest.raises(ValueError, match="already exists"):
        engine.add_tie_switch("Sw1", "135", "160")
    with pytest.raises(ValueError, match="does not exist"):
        engine.add_tie_switch("probe_bad_bus", "135", "no_such_bus")
    with pytest.raises(ValueError, match="no node"):
        engine.add_tie_switch("probe_bad_phase", "94", "135", phases=3)
    with pytest.raises(ValueError, match="phases"):
        engine.add_tie_switch("probe_bad_phase_count", "135", "160", phases=5)


# ===================== PHASE 3: restorer and coordinator =================== #
def test_coordinator_registration_is_idempotent(flisr_config) -> None:
    engine = OpenDSSEngine.from_yaml(IEEE123_CONFIG)
    engine.load()
    first = FlisrCoordinator(engine, flisr_config)
    second = FlisrCoordinator(engine, flisr_config)
    assert first.graph.zone_of("60") == second.graph.zone_of("60")
    assert len([name for name in engine.get_switch_states() if "gridmind_tie" in name]) == 4


def test_flisr_plan_for_bus60_slg_restores_downstream_zone(harness: _Harness) -> None:
    _snapshot, frame = harness.solve_faulted("60", "SLG")
    coordinator = harness.coordinator
    switches_before = harness.engine.get_switch_states()
    fault_before = harness.engine.active_fault

    plan = coordinator.process(frame)

    assert plan.fault_detected is True
    assert plan.fault_type is FaultType.SLG
    assert plan.suspected_section == harness.graph.zone_of("60")
    assert plan.radiality_verified is True
    assert plan.powerflow_verified is True
    assert plan.unserved_kw == pytest.approx(1975.0)
    assert plan.restored_kw == pytest.approx(1425.0)
    assert plan.requires_operator_approval is True
    assert "60" in plan.affected_buses

    actions = [step.action for step in plan.switching_sequence]
    assert actions == ["OPEN", "OPEN", "OPEN", "CLOSE"]
    assert [step.order for step in plan.switching_sequence] == [1, 2, 3, 4]
    assert [step.switch_name for step in plan.switching_sequence[:3]] == [
        "Line.Sw2",
        "Line.Sw4",
        "Line.Sw6",
    ]
    assert plan.switching_sequence[-1].switch_name == "Line.gridmind_tie_135_160"

    # The caller's live engine is left completely untouched
    assert harness.engine.get_switch_states() == switches_before
    assert harness.engine.active_fault == fault_before
    assert FlisrPlanEvent.model_validate_json(plan.model_dump_json()) == plan


def test_flisr_plan_for_bus67_three_phase_restores_smaller_zone(harness: _Harness) -> None:
    _snapshot, frame = harness.solve_faulted("67", "3PH")
    plan = harness.coordinator.process(frame)

    assert plan.fault_detected is True
    assert plan.fault_type is FaultType.THREE_PHASE
    assert plan.radiality_verified is True
    assert plan.powerflow_verified is True
    assert plan.unserved_kw == pytest.approx(1425.0)
    assert plan.restored_kw == pytest.approx(320.0)
    actions = [(step.action, step.switch_name) for step in plan.switching_sequence]
    assert actions == [
        ("OPEN", "Line.Sw4"),
        ("OPEN", "Line.Sw5"),
        ("CLOSE", "Line.gridmind_tie_151_300"),
    ]


def test_flisr_plan_for_ll_fault_is_classified_and_restored(harness: _Harness) -> None:
    _snapshot, frame = harness.solve_faulted("67", "LL")
    plan = harness.coordinator.process(frame)

    assert plan.fault_detected is True
    assert plan.fault_type is FaultType.LL
    assert plan.radiality_verified is True
    assert plan.powerflow_verified is True
    assert plan.restored_kw == pytest.approx(320.0)


def test_flisr_plan_for_zone_without_downstream_restoration_is_isolation_only(
    harness: _Harness,
) -> None:
    _snapshot, frame = harness.solve_faulted("47", "SLG")
    plan = harness.coordinator.process(frame)

    assert plan.fault_detected is True
    assert plan.restored_kw == 0.0
    assert plan.radiality_verified is True
    assert plan.powerflow_verified is True
    assert [(step.action, step.switch_name) for step in plan.switching_sequence] == [
        ("OPEN", "Line.Sw3")
    ]


def test_no_fault_frame_returns_clean_fast_path_plan(harness: _Harness) -> None:
    _snapshot, frame = harness.base_frame()
    plan = harness.coordinator.process(frame)

    assert plan.fault_detected is False
    assert plan.fault_type is FaultType.NONE
    assert plan.switching_sequence == []
    assert plan.restored_kw == 0.0
    assert plan.requires_operator_approval is True


def test_radiality_check_rejects_closed_loop(harness: _Harness) -> None:
    restorer: FlisrRestorer = harness.coordinator.restorer
    isolated = dict(harness.engine.get_switch_states())
    for name in ("Line.Sw2", "Line.Sw4", "Line.Sw6"):
        isolated[name] = False

    # Two ties simultaneously energise the same island -> loop
    looped = dict(isolated)
    looped["Line.gridmind_tie_135_160"] = True
    looped["Line.gridmind_tie_97_151"] = True
    radial, _energized = restorer._radial_check(looped, frozenset({"60"}))
    assert radial is False

    single = dict(isolated)
    single["Line.gridmind_tie_135_160"] = True
    radial_ok, energized = restorer._radial_check(single, frozenset({"60"}))
    assert radial_ok is True
    assert "160" in energized
    assert "60" not in energized


def test_radiality_check_rejects_energising_faulted_zone(harness: _Harness) -> None:
    restorer = harness.coordinator.restorer
    # Fault in zone of bus 67: opening Sw4 + Sw5 isolates it; zone of bus 54 is
    # still energised, so closing tie 54-94 would back-feed the faulted zone.
    states = dict(harness.engine.get_switch_states())
    states["Line.Sw4"] = False
    states["Line.Sw5"] = False
    states["Line.gridmind_tie_54_94"] = True
    fault_buses = frozenset(harness.graph.zone(harness.graph.zone_of("67")).buses)
    radial, _energized = restorer._radial_check(states, fault_buses)
    assert radial is False


def test_powerflow_check_rejects_voltage_violating_tie_and_accepts_verified_tie(
    harness: _Harness,
) -> None:
    restorer = harness.coordinator.restorer
    fault_buses = frozenset(harness.graph.zone(harness.graph.zone_of("60")).buses)
    base_states = dict(harness.engine.get_switch_states())
    for name in ("Line.Sw2", "Line.Sw4", "Line.Sw6"):
        base_states[name] = False

    # gridmind_tie_97_151 is radial for this fault but backfeeds reg4 in reverse
    # and drops bus 160 below 0.90 p.u. -> OpenDSS verification must reject it.
    rejected_states = dict(base_states)
    rejected_states["Line.gridmind_tie_97_151"] = True
    radial, energized = restorer._radial_check(rejected_states, fault_buses)
    assert radial is True
    try:
        assert restorer._power_flow_ok(rejected_states, energized) is False

        accepted_states = dict(base_states)
        accepted_states["Line.gridmind_tie_135_160"] = True
        radial_ok, energized_ok = restorer._radial_check(accepted_states, fault_buses)
        assert radial_ok is True
        assert restorer._power_flow_ok(accepted_states, energized_ok) is True
    finally:
        harness.engine.reset()


def test_restorer_handles_fault_without_upstream_switch(harness: _Harness) -> None:
    """A detection located inside the source zone has no upstream switch."""
    _snapshot, frame = harness.base_frame()
    switches_before = harness.engine.get_switch_states()
    detection = FaultDetectionResult(
        fault_detected=True,
        fault_type=FaultType.SLG,
        candidate_fault_buses=["150"],
        min_voltage_pu=0.2,
        max_current_ratio=1.0,
        sagged_phases=[1],
        surged_branches={},
    )
    plan = harness.coordinator.restorer.plan_restoration(frame, detection)
    assert plan.fault_detected is True
    assert plan.switching_sequence == []
    assert plan.radiality_verified is False
    assert plan.powerflow_verified is False
    assert harness.engine.get_switch_states() == switches_before
