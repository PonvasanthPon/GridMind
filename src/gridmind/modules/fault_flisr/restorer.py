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
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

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
    CustomerImpactSummary,
    FaultType,
    FlisrCandidateEvaluation,
    FlisrPlanEvent,
    ProtectionSafetyReport,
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
    def _power_flow_metrics(
        self, states: Mapping[str, bool], energized_nodes: frozenset[str]
    ) -> tuple[
        bool,
        float | None,
        float | None,
        float | None,
        str | None,
    ]:
        """Apply a candidate switching state and measure OpenDSS safety metrics."""
        for name, closed in states.items():
            self._engine.set_switch_state(name, closed)
        try:
            snapshot = self._engine.solve(advance_step=False)
        except OpenDSSConvergenceError:
            return False, None, None, None, "OpenDSS power flow did not converge"

        limits = self._config.powerflow_limits
        voltages = {
            bus.lower(): phases for bus, phases in snapshot.bus_voltages_pu.items()
        }
        min_voltage: float | None = None
        max_voltage: float | None = None
        for bus in sorted(energized_nodes):
            phases = voltages.get(bus.lower())
            if phases is None:
                return (
                    False,
                    min_voltage,
                    max_voltage,
                    None,
                    f"OpenDSS missing voltage at energized bus {bus}",
                )
            bus_values = list(phases.values())
            bus_min = min(bus_values)
            bus_max = max(bus_values)
            min_voltage = bus_min if min_voltage is None else min(min_voltage, bus_min)
            max_voltage = bus_max if max_voltage is None else max(max_voltage, bus_max)

        max_loading_pct = max(
            (
                float(metrics.load_factor_k) * 100.0
                for metrics in snapshot.transformer_metrics.values()
            ),
            default=0.0,
        )
        violations: list[str] = []
        if min_voltage is not None and min_voltage < limits.v_min_pu:
            violations.append(
                "OpenDSS voltage violation: "
                f"Vmin={min_voltage:.3f} p.u. < {limits.v_min_pu:.2f} p.u. "
                "(reverse-fed regulator/reg4)"
            )
        if max_voltage is not None and max_voltage > limits.v_max_pu:
            violations.append(
                "OpenDSS voltage violation: "
                f"Vmax={max_voltage:.3f} p.u. > {limits.v_max_pu:.2f} p.u."
            )
        if max_loading_pct > limits.max_loading_pct:
            violations.append(
                "OpenDSS transformer loading violation: "
                f"max loading {max_loading_pct:.1f}% > {limits.max_loading_pct:.1f}%"
            )
        if violations:
            return (
                False,
                min_voltage,
                max_voltage,
                max_loading_pct,
                "; ".join(violations),
            )
        return True, min_voltage, max_voltage, max_loading_pct, None

    def _power_flow_ok(self, states: Mapping[str, bool], energized_nodes: frozenset[str]) -> bool:
        ok, _vmin, _vmax, _loading, _reason = self._power_flow_metrics(
            states, energized_nodes
        )
        return ok

    def _qualified_tie_name(self, raw_name: str) -> str:
        return raw_name if "." in raw_name else f"Line.{raw_name}"

    @staticmethod
    def _customers_for_bus(load_kw: float, config: object) -> int:
        if load_kw <= 0.0:
            return 0
        impact = getattr(config, "customer_impact", None)
        if impact is None:
            return max(1, round(load_kw / 10.0))
        customers = load_kw / 10.0 * float(impact.customers_per_10kw)
        return max(
            int(impact.min_customers_per_active_load_bus),
            round(customers),
        )

    def _bus_tier(self, bus: str, load_kw: float) -> str:
        impact = self._config.customer_impact
        if bus.lower() in set(impact.critical_bus_ids):
            return "CRITICAL"
        if load_kw >= impact.commercial_load_threshold_kw:
            return "COMMERCIAL"
        return "RESIDENTIAL"

    def _customer_impact(
        self,
        isolation: FaultZoneIsolation,
        selected: _Candidate | None,
    ) -> CustomerImpactSummary:
        impact = self._config.customer_impact
        affected_buses = set(isolation.isolated_fault_buses) | set(
            isolation.downstream_healthy_buses
        )
        restored_buses: set[str] = set()
        if selected is not None:
            for zone_id in selected.restored_zones:
                restored_buses.update(self._graph.zone(zone_id).buses)
        restored_buses &= affected_buses
        critical = set(impact.critical_bus_ids)

        def count_customers(buses: set[str]) -> int:
            return sum(
                self._customers_for_bus(self._graph.load_kw(bus), self._config)
                for bus in buses
            )

        def count_critical(buses: set[str]) -> int:
            return sum(
                1
                for bus in buses
                if bus.lower() in critical and self._graph.load_kw(bus) > 0.0
            )

        affected_customers = count_customers(affected_buses)
        restored_customers = count_customers(restored_buses)
        isolated_customers = max(0, affected_customers - restored_customers)
        total_customers = sum(
            self._customers_for_bus(self._graph.load_kw(str(bus)), self._config)
            for bus in self._graph.graph.nodes
        )
        minutes_saved = restored_customers * max(
            0.0,
            impact.manual_restoration_assumed_min - impact.flisr_switching_assumed_min,
        ) / max(total_customers, 1)
        return CustomerImpactSummary(
            affected_customers=affected_customers,
            restored_customers=restored_customers,
            isolated_customers=isolated_customers,
            critical_loads_affected=count_critical(affected_buses),
            critical_loads_restored=count_critical(restored_buses),
            manual_restoration_assumed_min=impact.manual_restoration_assumed_min,
            flisr_switching_assumed_min=impact.flisr_switching_assumed_min,
            estimated_saidi_minutes_saved=float(minutes_saved),
        )

    def _protection_safety(
        self,
        *,
        isolation: FaultZoneIsolation,
        switching_sequence: Sequence[SwitchingStep],
        open_switches: Sequence[str],
        radiality_verified: bool,
        powerflow_verified: bool,
    ) -> ProtectionSafetyReport:
        ordered = sorted(switching_sequence, key=lambda step: step.order)
        opened = [step for step in ordered if step.action == "OPEN"]
        closed = [step for step in ordered if step.action == "CLOSE"]
        required_open = set(open_switches)
        fault_zone_fully_isolated = bool(
            isolation.upstream_switch is not None
            and required_open
            and required_open.issubset({step.switch_name for step in opened})
        )
        open_before_close_ordered = bool(
            opened
            and (
                not closed
                or max(step.order for step in opened) < min(step.order for step in closed)
            )
        )
        radiality_tree_verified = bool(radiality_verified)
        opendss_limits_verified = bool(powerflow_verified)
        all_passed = all(
            (
                fault_zone_fully_isolated,
                open_before_close_ordered,
                radiality_tree_verified,
                opendss_limits_verified,
            )
        )
        notes = (
            f"Faulted zone {isolation.faulted_zone_id} isolated via "
            f"{', '.join(sorted(required_open)) or 'no boundary switch'}",
            f"OPEN-before-CLOSE order verified for {len(opened)} OPEN / "
            f"{len(closed)} CLOSE steps",
            f"Radiality tree verified={radiality_tree_verified}",
            f"OpenDSS voltage/loading limits verified={opendss_limits_verified}",
        )
        return ProtectionSafetyReport(
            fault_zone_fully_isolated=fault_zone_fully_isolated,
            open_before_close_ordered=open_before_close_ordered,
            radiality_tree_verified=radiality_tree_verified,
            opendss_limits_verified=opendss_limits_verified,
            all_checks_passed=all_passed,
            notes=notes,
        )

    def _audit_candidates(
        self,
        *,
        post_states: Mapping[str, bool],
        energized_before: frozenset[str],
        fault_buses: frozenset[str],
        faulted_zone_id: str,
        selected: _Candidate | None,
        isolation_steps_count: int,
    ) -> tuple[FlisrCandidateEvaluation, ...]:
        evaluations: list[FlisrCandidateEvaluation] = []
        for tie in self._config.tie_switches:
            qualified = self._qualified_tie_name(tie.name)
            tie_states = dict(post_states)
            tie_states[qualified] = True
            endpoint_zones = {
                self._graph.zone_of(tie.bus1.lower()),
                self._graph.zone_of(tie.bus2.lower()),
            }
            isolation_passed = bool(
                tie.phases >= 3 and faulted_zone_id not in endpoint_zones
            )
            radiality_passed, energized_nodes = self._radial_check(
                tie_states, fault_buses
            )
            _score_value, restored_kw, _restored_zones = self._score(
                tie_states, energized_before, (qualified,)
            )
            powerflow_passed = False
            min_voltage: float | None = None
            max_voltage: float | None = None
            max_loading: float | None = None
            rejection_reason: str | None = None
            if not isolation_passed:
                rejection_reason = (
                    "Single-phase tie fails 3-phase isolation/restoration check"
                    if tie.phases < 3
                    else f"Tie connects to isolated faulted zone {faulted_zone_id}"
                )
            elif not radiality_passed:
                rejection_reason = (
                    "Radiality check failed: candidate forms a loop or fails to "
                    "remain disjoint from the faulted zone"
                )
            else:
                (
                    powerflow_passed,
                    min_voltage,
                    max_voltage,
                    max_loading,
                    pf_reason,
                ) = self._power_flow_metrics(tie_states, energized_nodes)
                if not powerflow_passed:
                    rejection_reason = pf_reason or "OpenDSS limit verification failed"
            if not (isolation_passed and radiality_passed):
                restored_kw = 0.0
            is_selected = bool(
                selected is not None and qualified in selected.ties
            )
            if rejection_reason is None and not is_selected:
                selected_kw = selected.restored_kw if selected is not None else 0.0
                rejection_reason = (
                    "Not selected: lower weighted restoration score "
                    f"(restored {restored_kw:.1f} kW vs selected plan "
                    f"{selected_kw:.1f} kW)"
                )
            evaluations.append(
                FlisrCandidateEvaluation(
                    tie_switch_name=qualified,
                    from_bus=tie.bus1,
                    to_bus=tie.bus2,
                    isolation_passed=isolation_passed,
                    radiality_passed=bool(radiality_passed),
                    powerflow_passed=bool(powerflow_passed),
                    min_voltage_pu=min_voltage,
                    max_voltage_pu=max_voltage,
                    max_loading_pct=max_loading,
                    restored_kw=float(restored_kw),
                    switching_steps_count=int(
                        isolation_steps_count + (1 if isolation_passed else 0)
                    ),
                    selected=is_selected,
                    rejection_reason=rejection_reason,
                )
            )
        return tuple(evaluations)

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
                onnx_fault_confidence=detection.onnx_fault_confidence,
            )

        if isolation is None:
            isolation = self._locator.locate(detection, switch_states=states)

        candidate_locations = self._locator.rank_fault_location_candidates(
            detection,
            isolation,
            switch_states=states,
            top_k=self._config.fault_localization.top_candidates,
        )
        if isolation.upstream_switch is None:
            # Fault inside the source zone: no downstream switch can clear it.
            empty_safety = self._protection_safety(
                isolation=isolation,
                switching_sequence=[],
                open_switches=[],
                radiality_verified=False,
                powerflow_verified=False,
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
                switching_sequence=[],
                restored_kw=0.0,
                radiality_verified=False,
                powerflow_verified=False,
                solve_time_ms=(time.perf_counter() - started) * 1000.0,
                candidate_fault_locations=candidate_locations,
                customer_impact=self._customer_impact(isolation, None),
                candidate_plans_evaluated=(),
                protection_safety=empty_safety,
                onnx_fault_confidence=detection.onnx_fault_confidence,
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
        evaluations: tuple[FlisrCandidateEvaluation, ...] = ()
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
            evaluations = self._audit_candidates(
                post_states=post_states,
                energized_before=energized_before,
                fault_buses=fault_buses,
                faulted_zone_id=isolation.faulted_zone_id,
                selected=selected,
                isolation_steps_count=len(isolation_steps),
            )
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

        protection_safety = self._protection_safety(
            isolation=isolation,
            switching_sequence=switching_sequence,
            open_switches=open_switches,
            radiality_verified=radiality_verified,
            powerflow_verified=powerflow_verified,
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
            candidate_fault_locations=candidate_locations,
            customer_impact=self._customer_impact(isolation, selected),
            candidate_plans_evaluated=evaluations,
            protection_safety=protection_safety,
            onnx_fault_confidence=detection.onnx_fault_confidence,
        )


class FlisrCoordinator:
    """End-to-end Module 2 facade: detect -> locate -> plan restoration."""

    def __init__(
        self,
        engine: OpenDSSEngine,
        config: FlisrConfig | None = None,
        *,
        base_snapshot: PowerFlowSnapshot | None = None,
        plugin_host: object | None = None,
        project_root: Path | None = None,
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
        from gridmind.edge_runtime.onnx_plugin_host import OnnxPluginHost

        host = plugin_host if isinstance(plugin_host, OnnxPluginHost) else None
        self._detector = FaultDetector(
            self._config,
            base,
            plugin_host=host,
            project_root=project_root,
        )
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

    @property
    def last_classification(self) -> object | None:
        return self._detector.last_classification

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
                onnx_fault_confidence=detection.onnx_fault_confidence,
            )

        isolation = self._locator.locate(detection, switch_states=frame.switch_states)
        plan = self._restorer.plan_restoration(frame, detection, isolation)
        total_ms = (time.perf_counter() - started) * 1000.0
        return plan.model_copy(update={"solve_time_ms": total_ms})
