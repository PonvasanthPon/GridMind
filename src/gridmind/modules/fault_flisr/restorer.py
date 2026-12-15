"""Module 2B - two-stage radiality- and OpenDSS-verified FLISR restorer.

Stage 1 isolates the faulted switch-bounded zone by opening its upstream
boundary switch first (clears the fault current) and then every downstream
boundary switch so the healthy downstream zones are decoupled from the fault.

Stage 2 enumerates tie-switch back-feed candidates and ranks them by

    score = sum_b weight_b * P_load_b - switch_penalty_kw * n_tie_closes

Every candidate must pass **two independent hard safety checks** before it can
be recommended:

1. **NetworkX radiality & fault isolation** - the component energised from the
   source bus must be a tree (no loops) and must be disjoint from the isolated
   fault-zone buses;
2. **Live OpenDSS three-phase power flow** - the candidate switching state is
   applied to the engine inside a ``try/finally`` state-restoration block (the
   caller's engine is never left mutated), the circuit must converge with every
   energised bus inside the emergency voltage band and every transformer inside
   the emergency loading limit.

The emitted :class:`~gridmind.schemas.events.FlisrPlanEvent` is advisory only:
``requires_operator_approval`` is ``Literal[True]`` by contract.
"""

import contextlib
import itertools
import time
from collections.abc import Mapping
from dataclasses import dataclass

import networkx as nx

from gridmind.modules.fault_flisr.detector import (
    FaultDetectionResult,
    FaultDetector,
    FlisrConfig,
)
from gridmind.modules.fault_flisr.locator import (
    FaultZoneIsolation,
    FaultZoneLocator,
    FeederTopologyGraph,
)
from gridmind.schemas import (
    FaultType,
    FlisrPlanEvent,
    StateEstimateResult,
    SwitchingStep,
    TelemetryFrame,
)
from gridmind.simulation.opendss_engine import (
    OpenDSSConvergenceError,
    OpenDSSEngine,
    PowerFlowSnapshot,
)

_MAX_EXACT_SEARCH_TIES = 8


@dataclass(frozen=True)
class _Candidate:
    ties: tuple[str, ...]
    states: dict[str, bool]
    energized_nodes: frozenset[str]
    score: float
    restored_kw: float
    restored_zones: tuple[str, ...]


class FlisrRestorer:
    """Two-stage isolation + tie-switch restoration planner with dual verification."""

    def __init__(
        self, engine: OpenDSSEngine, graph: FeederTopologyGraph, config: FlisrConfig
    ) -> None:
        self._engine = engine
        self._graph = graph
        self._config = config
        self._locator = FaultZoneLocator(graph)
        self._tie_order: dict[str, int] = {}
        for index, tie in enumerate(config.tie_switches):
            key = tie.name.lower() if "." in tie.name else f"line.{tie.name.lower()}"
            self._tie_order[key] = index

    @property
    def graph(self) -> FeederTopologyGraph:
        return self._graph

    def _tie_rank(self, ties: tuple[str, ...]) -> tuple[int, ...]:
        return tuple(self._tie_order.get(tie.lower(), len(self._tie_order)) for tie in ties)

    # ------------------------------ graph checks --------------------------- #
    def _radial_check(
        self, states: Mapping[str, bool], fault_buses: frozenset[str]
    ) -> tuple[bool, frozenset[str]]:
        closed = self._graph.closed_graph(states)
        source = self._graph.source_bus
        if source not in closed:
            return False, frozenset()
        energized = nx.node_connected_component(closed, source)
        energized_nodes = frozenset(str(node) for node in energized)
        if not energized_nodes.isdisjoint(fault_buses):
            return False, frozenset()
        subgraph = closed.subgraph(energized)
        if not nx.is_tree(subgraph):
            return False, frozenset()
        return True, energized_nodes

    def _score(
        self,
        states: Mapping[str, bool],
        energized_before: frozenset[str],
        ties: tuple[str, ...],
    ) -> tuple[float, float, tuple[str, ...]]:
        tree = self._graph.build_zone_tree(states)
        restored_zones = tuple(
            zone.zone_id
            for zone in self._graph.zones
            if zone.zone_id in tree.reachable and zone.zone_id not in energized_before
        )
        weights = self._config.load_priority
        weighted_load = sum(
            weights.weight_for(bus) * self._graph.load_kw(bus)
            for zone_id in restored_zones
            for bus in self._graph.zone(zone_id).buses
        )
        restored_kw = sum(
            self._graph.zone(zone_id).total_load_kw for zone_id in restored_zones
        )
        score = weighted_load - self._config.switch_penalty_kw * len(ties)
        return score, restored_kw, restored_zones

    def _evaluate_candidate(
        self,
        post_states: Mapping[str, bool],
        ties: tuple[str, ...],
        energized_before: frozenset[str],
        fault_buses: frozenset[str],
    ) -> _Candidate | None:
        states = dict(post_states)
        for tie in ties:
            states[tie] = True
        radial, energized_nodes = self._radial_check(states, fault_buses)
        if not radial:
            return None
        score, restored_kw, restored_zones = self._score(states, energized_before, ties)
        return _Candidate(
            ties=ties,
            states=states,
            energized_nodes=energized_nodes,
            score=score,
            restored_kw=restored_kw,
            restored_zones=restored_zones,
        )

    def _candidate_subsets(self, tie_choices: list[str]) -> list[tuple[str, ...]]:
        if len(tie_choices) <= _MAX_EXACT_SEARCH_TIES:
            subsets: list[tuple[str, ...]] = []
            for size in range(len(tie_choices) + 1):
                subsets.extend(itertools.combinations(tie_choices, size))
            return subsets
        # Large tie sets: greedy forward selection over the same ranking.
        return [()] + [(tie,) for tie in tie_choices] + [tuple(tie_choices)]

    # --------------------------- OpenDSS verification ---------------------- #
    def _power_flow_ok(self, states: Mapping[str, bool], energized_nodes: frozenset[str]) -> bool:
        for name, closed in states.items():
            self._engine.set_switch_state(name, closed)
        try:
            snapshot = self._engine.solve(advance_step=False)
        except OpenDSSConvergenceError:
            return False

        limits = self._config.powerflow_limits
        voltages = {bus.lower(): phases for bus, phases in snapshot.bus_voltages_pu.items()}
        for bus in energized_nodes:
            phases = voltages.get(bus)
            if phases is None:
                return False
            for magnitude in phases.values():
                if not limits.v_min_pu <= magnitude <= limits.v_max_pu:
                    return False
        max_loading = limits.max_loading_pct / 100.0
        return all(
            metrics.load_factor_k <= max_loading
            for metrics in snapshot.transformer_metrics.values()
        )

    # -------------------------------- planning ----------------------------- #
    def plan_restoration(
        self,
        frame: TelemetryFrame,
        detection: FaultDetectionResult,
        isolation: FaultZoneIsolation | None = None,
        *,
        switch_states: Mapping[str, bool] | None = None,
    ) -> FlisrPlanEvent:
        """Build a verified switching plan for one detected fault (advisory only)."""
        started = time.perf_counter()
        states = dict(switch_states if switch_states is not None else frame.switch_states)

        if not detection.fault_detected:
            return FlisrPlanEvent(
                timestamp_utc=frame.timestamp_utc,
                sim_step=frame.sim_step,
                feeder_id=frame.feeder_id,
                fault_detected=False,
                fault_type=FaultType.NONE,
                solve_time_ms=(time.perf_counter() - started) * 1000.0,
            )

        if isolation is None:
            isolation = self._locator.locate(detection, switch_states=states)

        if isolation.upstream_switch is None:
            # Fault inside the source zone: no downstream switch can clear it.
            return FlisrPlanEvent(
                timestamp_utc=frame.timestamp_utc,
                sim_step=frame.sim_step,
                feeder_id=frame.feeder_id,
                fault_detected=True,
                fault_type=detection.fault_type,
                suspected_section=isolation.faulted_zone_id,
                affected_buses=isolation.isolated_fault_buses,
                unserved_kw=isolation.unserved_kw,
                switching_sequence=[],
                restored_kw=0.0,
                radiality_verified=False,
                powerflow_verified=False,
                solve_time_ms=(time.perf_counter() - started) * 1000.0,
            )

        # -------- Stage 1: fault isolation sequence ------------------------ #
        isolation_steps: list[SwitchingStep] = []
        open_switches: list[str] = [isolation.upstream_switch]
        isolation_steps.append(
            SwitchingStep(
                order=1,
                switch_name=isolation.upstream_switch,
                action="OPEN",
                rationale=(
                    f"Open upstream sectionalizing switch to isolate faulted zone "
                    f"{isolation.faulted_zone_id} from the substation source"
                ),
            )
        )
        for switch_name in isolation.downstream_switches:
            open_switches.append(switch_name)
            isolation_steps.append(
                SwitchingStep(
                    order=len(isolation_steps) + 1,
                    switch_name=switch_name,
                    action="OPEN",
                    rationale=(
                        f"Open downstream boundary switch to decouple healthy downstream "
                        f"zones from faulted zone {isolation.faulted_zone_id}"
                    ),
                )
            )

        post_states = dict(states)
        for switch_name in open_switches:
            post_states[switch_name] = False

        tree_after_isolation = self._graph.build_zone_tree(post_states)
        energized_before = frozenset(tree_after_isolation.reachable)
        fault_buses = frozenset(bus.lower() for bus in isolation.isolated_fault_buses)

        # -------- Stage 2: tie-switch back-feed candidates ----------------- #
        tie_choices: list[str] = []
        for bus1, bus2, name, is_tie, default_closed in self._graph.switch_edges():
            if not is_tie or post_states.get(name, default_closed):
                continue
            zone1 = self._graph.zone_of(bus1)
            zone2 = self._graph.zone_of(bus2)
            zone1_energized = zone1 in energized_before
            zone2_energized = zone2 in energized_before
            if zone1_energized == zone2_energized:
                continue
            de_energized_zone = zone2 if zone1_energized else zone1
            if de_energized_zone == isolation.faulted_zone_id:
                continue
            tie_choices.append(name)
        tie_choices.sort()

        ranked: list[_Candidate] = []
        for subset in self._candidate_subsets(tie_choices):
            candidate = self._evaluate_candidate(
                post_states, subset, energized_before, fault_buses
            )
            if candidate is not None:
                ranked.append(candidate)
        ranked.sort(key=lambda item: (-item.score, len(item.ties), self._tie_rank(item.ties)))

        # -------- dual verification with guaranteed engine restoration ----- #
        saved_switches = self._engine.get_switch_states()
        saved_fault = self._engine.active_fault
        selected: _Candidate | None = None
        try:
            # The faulted zone is isolated from the energised subgraph, so the
            # verification solve evaluates the restored network without the fault.
            if saved_fault is not None:
                self._engine.clear_fault()
            for candidate in ranked:
                merged = dict(saved_switches)
                merged.update(candidate.states)
                if self._power_flow_ok(merged, candidate.energized_nodes):
                    selected = candidate
                    break
        finally:
            for name, closed in saved_switches.items():
                self._engine.set_switch_state(name, closed)
            if saved_fault is not None:
                self._engine.inject_fault(
                    saved_fault["bus"],
                    saved_fault["fault_type"],
                    phases=list(saved_fault["phases"]),
                    r_ohm=float(saved_fault["r_ohm"]),
                )
            else:
                self._engine.clear_fault()
            with contextlib.suppress(OpenDSSConvergenceError):
                # switches and fault are restored; next caller solve re-converges
                self._engine.solve(advance_step=False)

        switching_sequence = list(isolation_steps)
        restored_kw = 0.0
        radiality_verified = False
        powerflow_verified = False
        if selected is not None:
            radiality_verified = True
            powerflow_verified = True
            restored_kw = selected.restored_kw
            for tie in selected.ties:
                switching_sequence.append(
                    SwitchingStep(
                        order=len(switching_sequence) + 1,
                        switch_name=tie,
                        action="CLOSE",
                        rationale=(
                            "Close tie switch to back-feed de-energised healthy zone(s) "
                            f"{', '.join(selected.restored_zones)} from an adjacent energised zone"
                        ),
                    )
                )

        return FlisrPlanEvent(
            timestamp_utc=frame.timestamp_utc,
            sim_step=frame.sim_step,
            feeder_id=frame.feeder_id,
            fault_detected=True,
            fault_type=detection.fault_type,
            suspected_section=isolation.faulted_zone_id,
            affected_buses=isolation.isolated_fault_buses,
            unserved_kw=isolation.unserved_kw,
            switching_sequence=switching_sequence,
            restored_kw=float(restored_kw),
            radiality_verified=radiality_verified,
            powerflow_verified=powerflow_verified,
            solve_time_ms=(time.perf_counter() - started) * 1000.0,
        )


class FlisrCoordinator:
    """End-to-end Module 2 facade: detect -> locate -> plan restoration."""

    def __init__(
        self,
        engine: OpenDSSEngine,
        config: FlisrConfig | None = None,
        *,
        base_snapshot: PowerFlowSnapshot | None = None,
    ) -> None:
        self._engine = engine
        self._config = config if config is not None else FlisrConfig()

        registered = {name.lower() for name in engine.get_switch_states()}
        for tie in self._config.tie_switches:
            full_name = tie.name.lower() if "." in tie.name else f"line.{tie.name.lower()}"
            if full_name in registered:
                continue
            engine.add_tie_switch(
                tie.name,
                tie.bus1,
                tie.bus2,
                phases=tie.phases,
                r_ohm=tie.r_ohm,
                x_ohm=tie.x_ohm,
            )

        self._graph = FeederTopologyGraph(engine)
        base = base_snapshot if base_snapshot is not None else engine.solve(advance_step=False)
        self._base_snapshot = base
        self._detector = FaultDetector(self._config, base)
        self._locator = FaultZoneLocator(self._graph)
        self._restorer = FlisrRestorer(engine, self._graph, self._config)

    @property
    def config(self) -> FlisrConfig:
        return self._config

    @property
    def base_snapshot(self) -> PowerFlowSnapshot:
        """Converged base-case snapshot captured when the coordinator was created."""
        return self._base_snapshot

    @property
    def graph(self) -> FeederTopologyGraph:
        return self._graph

    @property
    def detector(self) -> FaultDetector:
        return self._detector

    @property
    def locator(self) -> FaultZoneLocator:
        return self._locator

    @property
    def restorer(self) -> FlisrRestorer:
        return self._restorer

    def process(
        self,
        frame: TelemetryFrame,
        state_estimate: StateEstimateResult | None = None,
    ) -> FlisrPlanEvent:
        """Detect, localise and plan restoration for one telemetry frame."""
        started = time.perf_counter()
        detection = self._detector.detect(frame, state_estimate)
        if not detection.fault_detected:
            return FlisrPlanEvent(
                timestamp_utc=frame.timestamp_utc,
                sim_step=frame.sim_step,
                feeder_id=frame.feeder_id,
                fault_detected=False,
                fault_type=FaultType.NONE,
                solve_time_ms=(time.perf_counter() - started) * 1000.0,
            )

        isolation = self._locator.locate(detection, switch_states=frame.switch_states)
        plan = self._restorer.plan_restoration(frame, detection, isolation)
        total_ms = (time.perf_counter() - started) * 1000.0
        return plan.model_copy(update={"solve_time_ms": total_ms})
