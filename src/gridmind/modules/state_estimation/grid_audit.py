"""Deterministic six-category distribution-grid visibility and constraint audit.

This module owns the bespoke power-systems auditing layer of Module 4:

* ANSI C84.1 voltage warning/violation detection (including blind-spot buses);
* NEMA phase-unbalance hotspot ranking and Fortescue V2/V1 detail;
* transformer / line thermal loading constraint checks;
* reverse active power flow detection on the source-rooted radial tree;
* ranked bad-data localization from the WLS normalized residuals;
* switch-state topology consistency checking that separates a coherent
  unreported switch mismatch from a single bad sensor.

It is physics/measurement logic only - no proprietary Ecrio SDK code is used.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import networkx as nx
import numpy as np

from gridmind.modules.state_estimation.estimator import (
    StateEstimationConfig,
    load_state_estimation_config,
)
from gridmind.modules.state_estimation.metrics import (
    ansi_status,
    compute_vuf_and_sequence,
)
from gridmind.modules.state_estimation.network_model import ThreePhaseNetworkModel
from gridmind.schemas import (
    BusObservabilityEntry,
    FeederObservabilityMap,
    GridConstraintAudit,
    LoadingConstraintRecord,
    PhaseImbalanceHotspot,
    ReversePowerFlowBranch,
    StateEstimateResult,
    TelemetryFrame,
    TopologyCheckResult,
    TopologyMismatchCandidate,
    VoltageViolationRecord,
)
from gridmind.simulation.opendss_engine import PowerFlowSnapshot, TopologyEdge

Array = np.ndarray[Any, Any]
_PHASE_LETTER_TO_INT = {"A": 1, "B": 2, "C": 3}


def _short_key(name: str) -> str:
    lowered = name.strip().lower()
    for prefix in ("line.", "switch.", "transformer."):
        if lowered.startswith(prefix):
            return lowered[len(prefix) :]
    return lowered


def _edge_lookup(edges: Sequence[TopologyEdge]) -> dict[str, TopologyEdge]:
    lookup: dict[str, TopologyEdge] = {}
    for edge in edges:
        lookup[edge.element_name.lower()] = edge
        lookup[_short_key(edge.element_name)] = edge
    return lookup


def _switch_lookup(states: Mapping[str, bool]) -> dict[str, bool]:
    lookup: dict[str, bool] = {}
    for name, closed in states.items():
        lookup[name.lower()] = bool(closed)
        lookup[_short_key(name)] = bool(closed)
    return lookup


def _mean(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    return sum(float(value) for value in values) / len(values)


def _bus_average_voltage(
    estimate: StateEstimateResult, bus_id: str
) -> float:
    phases = estimate.estimated_voltages_pu.get(bus_id)
    if not phases:
        return 0.0
    return _mean(list(phases.values()))


def _bus_phase_voltages(
    estimate: StateEstimateResult, bus_id: str
) -> dict[int, float]:
    return {
        int(phase): float(value)
        for phase, value in estimate.estimated_voltages_pu.get(bus_id, {}).items()
    }


def _bus_phase_angles(
    estimate: StateEstimateResult, bus_id: str
) -> dict[int, float]:
    return {
        int(phase): float(value)
        for phase, value in estimate.estimated_angles_deg.get(bus_id, {}).items()
    }


def _rooted_depths(
    graph: nx.Graph, root: str
) -> dict[str, int]:
    depths: dict[str, int] = {}
    if root not in graph:
        return depths
    queue: deque[tuple[str, int]] = deque([(root, 0)])
    depths[root] = 0
    while queue:
        node, depth = queue.popleft()
        for neighbor in graph.neighbors(node):
            key = str(neighbor)
            if key in depths:
                continue
            depths[key] = depth + 1
            queue.append((key, depth + 1))
    return depths


def _downstream_component(
    graph: nx.Graph,
    *,
    source_bus: str,
    from_bus: str,
    to_bus: str,
) -> set[str]:
    if not graph.has_edge(from_bus, to_bus):
        return set()
    graph.remove_edge(from_bus, to_bus)
    try:
        if from_bus in graph and source_bus in graph:
            reachable_from_source = _reachable(graph, source_bus)
        else:
            reachable_from_source = set()
        from_component = _reachable(graph, from_bus) if from_bus in graph else set()
        to_component = _reachable(graph, to_bus) if to_bus in graph else set()
        if to_bus not in reachable_from_source:
            candidate = _reachable(graph, to_bus)
            # Prefer the component on the to_bus side when it is separated.
            if candidate:
                return candidate
        if from_bus not in reachable_from_source:
            return from_component
        if len(to_component) < len(from_component):
            return to_component
        return set()
    finally:
        graph.add_edge(from_bus, to_bus)


def _reachable(graph: nx.Graph, start: str) -> set[str]:
    if start not in graph:
        return set()
    seen: set[str] = {start}
    queue: deque[str] = deque([start])
    while queue:
        node = queue.popleft()
        for neighbor in graph.neighbors(node):
            key = str(neighbor)
            if key in seen:
                continue
            seen.add(key)
            queue.append(key)
    return seen


class TopologyConsistencyChecker:
    """Compare assumed switch configuration with telemetry and residuals."""

    def __init__(
        self,
        network: ThreePhaseNetworkModel,
        config: StateEstimationConfig | None = None,
    ) -> None:
        self._network = network
        self._config = config if config is not None else StateEstimationConfig()

    @property
    def network(self) -> ThreePhaseNetworkModel:
        return self._network

    @property
    def config(self) -> StateEstimationConfig:
        return self._config

    def _assumed_graph(self) -> nx.Graph:
        graph: nx.Graph = nx.Graph()
        for bus in self._network.buses:
            graph.add_node(bus)
        for edge in self._network.edges:
            bus1 = edge.bus1.lower()
            bus2 = edge.bus2.lower()
            if bus1 not in self._network.bus_phases or bus2 not in self._network.bus_phases:
                continue
            if edge.is_switch:
                if edge.normally_open:
                    continue
                if not edge.is_closed:
                    continue
            graph.add_edge(bus1, bus2, name=edge.element_name, is_switch=edge.is_switch)
        return graph

    @staticmethod
    def _measurement_residuals(
        estimate: StateEstimateResult, frame: TelemetryFrame
    ) -> tuple[dict[str, float], dict[str, float]]:
        residuals: dict[str, float] = {}
        measured_mean: dict[str, float] = {}
        for raw_bus_id, measurement in frame.bus_measurements.items():
            if not measurement.observed or not measurement.phase_voltages_pu:
                continue
            bus_id = raw_bus_id.lower()
            estimated = estimate.estimated_voltages_pu.get(bus_id)
            if not estimated:
                continue
            phase_residuals: list[float] = []
            measured_values: list[float] = []
            for phase, value in measurement.phase_voltages_pu.items():
                phase_int = int(phase)
                if phase_int not in estimated:
                    continue
                phase_residuals.append(abs(float(value) - float(estimated[phase_int])))
                measured_values.append(float(value))
            if phase_residuals:
                residuals[bus_id] = max(phase_residuals)
                measured_mean[bus_id] = _mean(measured_values)
        return residuals, measured_mean

    def detect_topology_mismatch(
        self,
        estimate: StateEstimateResult,
        frame: TelemetryFrame,
    ) -> TopologyCheckResult:
        """Return ranked switch-state mismatch candidates and consistency flag."""
        config = self._config
        network = self._network
        source_bus = network.source_bus
        graph = self._assumed_graph()
        depths = _rooted_depths(graph, source_bus)
        residuals, measured_mean = self._measurement_residuals(estimate, frame)
        reported_states = _switch_lookup(frame.switch_states)
        zone_threshold = config.zone_residual_threshold_pu
        delta_threshold = config.topology_delta_v_threshold_pu

        candidates: list[TopologyMismatchCandidate] = []
        max_delta = 0.0
        max_zone_ratio = 0.0
        for edge in network.switch_edges:
            bus1 = edge.bus1.lower()
            bus2 = edge.bus2.lower()
            if bus1 not in network.bus_phases or bus2 not in network.bus_phases:
                continue
            assumed_closed = bool(edge.is_closed) and not bool(edge.normally_open)
            assumed_state: Any = "CLOSED" if assumed_closed else "OPEN"
            v1 = _bus_phase_voltages(estimate, bus1)
            v2 = _bus_phase_voltages(estimate, bus2)
            common = sorted(set(v1) & set(v2))
            delta_v = (
                max(abs(v1[phase] - v2[phase]) for phase in common)
                if common
                else 0.0
            )
            max_delta = max(max_delta, delta_v)

            downstream_buses: set[str] = set()
            if assumed_closed:
                downstream_buses = _downstream_component(
                    graph,
                    source_bus=source_bus,
                    from_bus=bus1,
                    to_bus=bus2,
                )
                if not downstream_buses:
                    # Fall back to whichever endpoint is deeper in the tree.
                    if depths.get(bus2, 0) >= depths.get(bus1, 0):
                        downstream_buses = {bus2}
                    else:
                        downstream_buses = {bus1}
            observed_downstream = [
                bus for bus in sorted(downstream_buses) if bus in residuals
            ]
            coherent_buses = [
                bus
                for bus in observed_downstream
                if residuals[bus] > zone_threshold
            ]
            if observed_downstream:
                zone_ratio = len(coherent_buses) / len(observed_downstream)
            else:
                zone_ratio = 0.0
            max_zone_ratio = max(max_zone_ratio, zone_ratio)

            reported_closed = reported_states.get(edge.element_name.lower())
            if reported_closed is None:
                reported_closed = reported_states.get(_short_key(edge.element_name))
            reported_mismatch = False
            if reported_closed is not None and not edge.normally_open:
                reported_mismatch = bool(reported_closed) != assumed_closed

            evidence_parts: list[str] = []
            confidence = 0.0
            inferred_state: Any = assumed_state

            if assumed_closed:
                if reported_mismatch:
                    confidence = max(confidence, 0.95)
                    evidence_parts.append(
                        "SCADA reports switch OPEN while topology assumes CLOSED"
                    )
                if delta_v > delta_threshold:
                    scaled = min(1.0, (delta_v - delta_threshold) / 0.12)
                    confidence = max(confidence, min(0.92, 0.35 + 0.57 * scaled))
                    evidence_parts.append(
                        f"closed-switch voltage delta {delta_v:.4f} p.u. "
                        f"exceeds {delta_threshold:.3f} p.u."
                    )
                low_voltage_count = sum(
                    1
                    for bus in observed_downstream
                    if measured_mean.get(bus, 1.0) < 0.50
                )
                if observed_downstream and low_voltage_count >= max(
                    1, (len(observed_downstream) + 1) // 2
                ):
                    confidence = max(confidence, 0.86)
                    evidence_parts.append(
                        f"{low_voltage_count}/{len(observed_downstream)} downstream "
                        "measured buses de-energised (<0.50 p.u.)"
                    )
                if (
                    len(observed_downstream) >= 2
                    and len(coherent_buses) >= 2
                    and zone_ratio >= 0.50
                ):
                    zone_score = 0.55 + 0.45 * zone_ratio
                    confidence = max(confidence, min(0.98, zone_score))
                    evidence_parts.append(
                        f"coherent downstream residual zone {zone_ratio:.2f} "
                        f"({len(coherent_buses)}/{len(observed_downstream)} buses "
                        f"> {zone_threshold:.3f} p.u.)"
                    )
                if confidence >= config.topology_confidence_threshold:
                    inferred_state = "OPEN"
            else:
                # Normally-open tie: raw DSS switch state is a dangling-bus
                # modelling artefact, so only an explicit altered SCADA state
                # or a tightly equalised measured boundary is treated as closed.
                if reported_mismatch:
                    confidence = max(confidence, 0.95)
                    evidence_parts.append(
                        "SCADA reports tie CLOSED while topology assumes OPEN"
                    )
                elif (
                    bus1 in residuals
                    and bus2 in residuals
                    and delta_v <= 0.005
                    and residuals[bus1] > zone_threshold
                    and residuals[bus2] > zone_threshold
                ):
                    confidence = max(confidence, 0.60)
                    evidence_parts.append(
                        "both tie endpoints measured with equal voltage and "
                        "coherent residuals despite assumed open"
                    )
                if confidence >= config.topology_confidence_threshold:
                    inferred_state = "CLOSED"

            if confidence >= config.topology_confidence_threshold:
                candidates.append(
                    TopologyMismatchCandidate(
                        switch_id=edge.element_name,
                        from_bus=bus1,
                        to_bus=bus2,
                        assumed_state=assumed_state,
                        inferred_state=inferred_state,
                        delta_v_pu=float(delta_v),
                        confidence=float(min(1.0, max(0.0, confidence))),
                        evidence="; ".join(evidence_parts)
                        or "coherent topology mismatch evidence",
                    )
                )

        candidates.sort(key=lambda item: (-item.confidence, item.switch_id))
        return TopologyCheckResult(
            topology_consistent=len(candidates) == 0,
            topology_candidates=tuple(candidates),
            max_switch_delta_v_pu=float(max_delta),
            coherent_zone_residual_ratio=float(min(1.0, max(0.0, max_zone_ratio))),
        )


class GridConstraintAuditor:
    """Audit reconstructed WLS state and branch/transformer telemetry."""

    def __init__(
        self,
        network: ThreePhaseNetworkModel,
        config: StateEstimationConfig | None = None,
    ) -> None:
        if config is None:
            candidate = Path(__file__).resolve().parents[4] / "configs" / "state_estimation.yaml"
            config = (
                load_state_estimation_config(candidate)
                if candidate.is_file()
                else StateEstimationConfig()
            )
        self._network = network
        self._config = config
        self._topology_checker = TopologyConsistencyChecker(network, config)

    @property
    def network(self) -> ThreePhaseNetworkModel:
        return self._network

    @property
    def config(self) -> StateEstimationConfig:
        return self._config

    @property
    def topology_checker(self) -> TopologyConsistencyChecker:
        return self._topology_checker

    def _fallback_observability_map(
        self, estimate: StateEstimateResult, frame: TelemetryFrame
    ) -> FeederObservabilityMap:
        direct_buses = {
            bus.lower()
            for bus, measurement in frame.bus_measurements.items()
            if measurement.observed
        }
        entries: list[BusObservabilityEntry] = []
        for bus_id in self._network.buses:
            phases = self._network.bus_phases[bus_id]
            direct = bus_id in direct_buses
            voltages = _bus_phase_voltages(estimate, bus_id)
            angles = _bus_phase_angles(estimate, bus_id)
            if len(phases) == 3:
                vuf_pct, seq_ratio = compute_vuf_and_sequence(voltages, angles)
            else:
                vuf_pct, seq_ratio = 0.0, 0.0
            worst = "NORMAL"
            for value in voltages.values():
                status = ansi_status(
                    value,
                    range_a_min_pu=self._config.ansi_range_a_min_pu,
                    range_a_max_pu=self._config.ansi_range_a_max_pu,
                    range_b_min_pu=self._config.ansi_range_b_min_pu,
                    range_b_max_pu=self._config.ansi_range_b_max_pu,
                )
                if status == "RANGE_B_VIOLATION" or (
                    status == "RANGE_A_WARN" and worst == "NORMAL"
                ):
                    worst = status
            tier: Any = "DIRECT_SENSOR" if direct else "PSEUDO_ESTIMATED"
            source: Any = "SMART_METER_AMI" if direct else "PSEUDO_MEASUREMENT"
            status_literal: Any = worst
            entries.append(
                BusObservabilityEntry(
                    bus_id=bus_id,
                    phases_present=["ABC"[phase - 1] for phase in phases],
                    observability_tier=tier,
                    sensor_source=source,
                    estimated_v_pu={
                        "ABC"[phase - 1]: float(voltages.get(phase, 1.0))
                        for phase in phases
                    },
                    posterior_sigma_pu=0.0,
                    ansi_status=status_literal,
                    vuf_pct=float(vuf_pct),
                    v2_v1_ratio=float(seq_ratio),
                )
            )
        direct_entries = [
            entry for entry in entries if entry.observability_tier == "DIRECT_SENSOR"
        ]
        pseudo_entries = [
            entry
            for entry in entries
            if entry.observability_tier == "PSEUDO_ESTIMATED"
        ]
        total = len(entries)
        return FeederObservabilityMap(
            feeder_id=estimate.feeder_id,
            sim_step=estimate.sim_step,
            timestamp_utc=estimate.timestamp_utc,
            total_buses=total,
            direct_sensor_buses=len(direct_entries),
            pseudo_estimated_buses=len(pseudo_entries),
            direct_observability_pct=(100.0 * len(direct_entries) / total if total else 0.0),
            mean_posterior_sigma_direct_pu=0.0,
            mean_posterior_sigma_pseudo_pu=0.0,
            chi_square_j=0.0,
            degrees_of_freedom=1,
            chi_square_threshold=0.0,
            chi_square_passed=True,
            buses=tuple(entries),
        )

    def audit(
        self,
        estimate: StateEstimateResult,
        frame: TelemetryFrame,
        *,
        snapshot: PowerFlowSnapshot | None = None,
        branch_power_kw: Mapping[str, float | Sequence[float]] | None = None,
    ) -> GridConstraintAudit:
        """Run all six visibility/constraint categories on one estimate."""
        config = self._config
        observability = estimate.observability_map or self._fallback_observability_map(
            estimate, frame
        )
        voltage_violations: list[VoltageViolationRecord] = []
        for bus in observability.buses:
            for letter, voltage in sorted(bus.estimated_v_pu.items()):
                status = ansi_status(
                    voltage,
                    range_a_min_pu=config.ansi_range_a_min_pu,
                    range_a_max_pu=config.ansi_range_a_max_pu,
                    range_b_min_pu=config.ansi_range_b_min_pu,
                    range_b_max_pu=config.ansi_range_b_max_pu,
                )
                if status in ("RANGE_A_WARN", "RANGE_B_VIOLATION"):
                    status_literal: Any = status
                    tier_literal: Any = bus.observability_tier
                    voltage_violations.append(
                        VoltageViolationRecord(
                            bus_id=bus.bus_id,
                            phase=_PHASE_LETTER_TO_INT[letter],
                            voltage_pu=float(voltage),
                            ansi_status=status_literal,
                            observability_tier=tier_literal,
                        )
                    )
        total_voltage_violations = len(voltage_violations)
        unmetered_violations = sum(
            1
            for record in voltage_violations
            if record.observability_tier == "PSEUDO_ESTIMATED"
        )

        three_phase = [
            bus
            for bus in observability.buses
            if len(bus.phases_present) == 3
        ]
        three_phase.sort(
            key=lambda item: (-item.vuf_pct, -item.v2_v1_ratio, item.bus_id)
        )
        hotspots: list[PhaseImbalanceHotspot] = []
        for rank, bus in enumerate(three_phase, start=1):
            exceeds_warning = bus.vuf_pct > config.vuf_warning_pct
            exceeds_critical = bus.vuf_pct > config.vuf_critical_pct
            severity: Any = (
                "CRITICAL"
                if exceeds_critical
                else ("WARNING" if exceeds_warning else "NORMAL")
            )
            hotspots.append(
                PhaseImbalanceHotspot(
                    rank=rank,
                    bus_id=bus.bus_id,
                    vuf_pct=float(bus.vuf_pct),
                    v2_v1_ratio=float(bus.v2_v1_ratio),
                    severity=severity,
                    exceeds_warning=exceeds_warning,
                    exceeds_critical=exceeds_critical,
                )
            )
        flag_hotspots = [
            item
            for item in hotspots
            if item.severity in ("WARNING", "CRITICAL")
        ]

        loading_records: list[LoadingConstraintRecord] = []
        max_loading_pct = 0.0
        for asset_id, reading in sorted(frame.transformers.items()):
            rated = max(float(reading.rated_kva), 1e-9)
            loading_pct = (
                float(reading.load_factor_k) * 100.0
                if reading.load_factor_k > 0.0
                else float(reading.load_kva) / rated * 100.0
            )
            max_loading_pct = max(max_loading_pct, loading_pct)
            status = (
                "OVERLOAD"
                if loading_pct >= config.loading_overload_pct
                else (
                    "EMERGING_CONSTRAINT"
                    if loading_pct >= config.loading_emerging_pct
                    else "NORMAL"
                )
            )
            xfmr_status_literal: Any = status
            loading_records.append(
                LoadingConstraintRecord(
                    element_id=asset_id,
                    element_type="transformer",
                    loading_pct=float(loading_pct),
                    status=xfmr_status_literal,
                    rated_value=rated,
                    measured_value=float(reading.load_kva),
                )
            )
        edge_by_key = _edge_lookup(self._network.line_edges)
        for branch_name, currents in sorted(frame.branch_currents_a.items()):
            edge = edge_by_key.get(branch_name.lower()) or edge_by_key.get(
                _short_key(branch_name)
            )
            if edge is None or edge.norm_amps <= 0.0 or not currents:
                continue
            max_phase_index = max(
                range(len(currents)), key=lambda index: float(currents[index])
            )
            max_current = float(currents[max_phase_index])
            loading_pct = max_current / float(edge.norm_amps) * 100.0
            max_loading_pct = max(max_loading_pct, loading_pct)
            status = (
                "OVERLOAD"
                if loading_pct >= config.loading_overload_pct
                else (
                    "EMERGING_CONSTRAINT"
                    if loading_pct >= config.loading_emerging_pct
                    else "NORMAL"
                )
            )
            line_status_literal: Any = status
            loading_records.append(
                LoadingConstraintRecord(
                    element_id=edge.element_name,
                    element_type="line",
                    loading_pct=float(loading_pct),
                    status=line_status_literal,
                    rated_value=float(edge.norm_amps),
                    measured_value=max_current,
                    phase=int(max_phase_index + 1),
                )
            )
        emerging_constraints = tuple(
            record
            for record in sorted(
                loading_records, key=lambda item: (-item.loading_pct, item.element_id)
            )
            if record.status != "NORMAL"
        )

        reverse_branches = self._detect_reverse_flows(
            estimate,
            snapshot=snapshot,
            branch_power_kw=branch_power_kw,
        )
        max_reverse_flow_kw = max(
            (item.p_reverse_kw for item in reverse_branches), default=0.0
        )

        topology_result = self._topology_checker.detect_topology_mismatch(
            estimate, frame
        )

        bad_candidates = tuple(estimate.bad_data_candidates)
        max_lnr = float(estimate.max_normalized_residual)
        lnr_exceed_count = sum(
            1
            for candidate in bad_candidates
            if candidate.normalized_residual > config.lnr_exceed_threshold
        )
        chi_square_j = float(observability.chi_square_j)
        chi_threshold = float(observability.chi_square_threshold)
        chi_ratio = chi_square_j / max(chi_threshold, 1e-6)
        max_vuf = max((bus.vuf_pct for bus in observability.buses), default=0.0)
        max_seq = max(
            (bus.v2_v1_ratio for bus in observability.buses), default=0.0
        )

        voltage_values = [
            float(voltage)
            for bus in observability.buses
            for voltage in bus.estimated_v_pu.values()
        ]
        v_min = min(voltage_values) if voltage_values else 0.0
        v_max = max(voltage_values) if voltage_values else 0.0
        audit = GridConstraintAudit(
            feeder_id=estimate.feeder_id,
            sim_step=estimate.sim_step,
            total_voltage_violations=total_voltage_violations,
            unmetered_voltage_violations_caught=unmetered_violations,
            voltage_violations=tuple(voltage_violations),
            top_unbalanced_buses=tuple(hotspots[:5]),
            phase_imbalance_hotspots=tuple(flag_hotspots),
            emerging_constraints=emerging_constraints,
            reverse_power_flow_branches=tuple(reverse_branches),
            bad_data_candidates=bad_candidates,
            topology_consistent=topology_result.topology_consistent,
            topology_candidates=topology_result.topology_candidates,
            max_loading_pct=float(max_loading_pct),
            max_vuf_pct=float(max_vuf),
            max_v2_v1_ratio=float(max_seq),
            max_reverse_flow_kw=float(max_reverse_flow_kw),
            max_lnr=max_lnr,
            lnr_exceed_count=int(lnr_exceed_count),
            chi_square_j=chi_square_j,
            chi_square_threshold=chi_threshold,
            chi_square_ratio=float(chi_ratio),
            max_switch_delta_v_pu=float(topology_result.max_switch_delta_v_pu),
            coherent_zone_residual_ratio=float(
                topology_result.coherent_zone_residual_ratio
            ),
            direct_observability_pct=float(observability.direct_observability_pct),
            unmetered_violation_count=unmetered_violations,
            feature_vector=(
                float(v_min),
                float(v_max),
                float(max(0.0, v_max - v_min)),
                float(max_vuf),
                float(max_seq),
                max_lnr,
                float(lnr_exceed_count),
                float(chi_ratio),
                float(topology_result.max_switch_delta_v_pu),
                float(topology_result.coherent_zone_residual_ratio),
                float(max_reverse_flow_kw),
                float(max_loading_pct),
                float(observability.direct_observability_pct),
                float(unmetered_violations),
            ),
        )
        return audit

    def _detect_reverse_flows(
        self,
        estimate: StateEstimateResult,
        *,
        snapshot: PowerFlowSnapshot | None,
        branch_power_kw: Mapping[str, float | Sequence[float]] | None,
    ) -> list[ReversePowerFlowBranch]:
        config = self._config
        power_map: Mapping[str, float | Sequence[float]] | None = branch_power_kw
        if power_map is None and snapshot is not None and snapshot.branch_powers_kw:
            power_map = snapshot.branch_powers_kw
        if not power_map:
            return []
        edge_by_key = _edge_lookup(self._network.line_edges)
        graph = nx.Graph()
        for bus in self._network.buses:
            graph.add_node(bus)
        for edge in self._network.edges:
            bus1 = edge.bus1.lower()
            bus2 = edge.bus2.lower()
            if bus1 not in self._network.bus_phases or bus2 not in self._network.bus_phases:
                continue
            if edge.is_switch and (edge.normally_open or not edge.is_closed):
                continue
            graph.add_edge(bus1, bus2)
        depths = _rooted_depths(graph, self._network.source_bus)
        reverse: list[ReversePowerFlowBranch] = []
        for branch_name, raw_value in sorted(power_map.items()):
            matched_edge = edge_by_key.get(branch_name.lower()) or edge_by_key.get(
                _short_key(branch_name)
            )
            if matched_edge is None:
                continue
            if isinstance(raw_value, (int, float)):
                terminal_power = float(raw_value)
            else:
                terminal_power = sum(float(item) for item in raw_value)
            bus1 = matched_edge.bus1.lower()
            bus2 = matched_edge.bus2.lower()
            if depths.get(bus1, 0) <= depths.get(bus2, 0):
                from_bus, to_bus = bus1, bus2
                p_from_to = terminal_power
            else:
                from_bus, to_bus = bus2, bus1
                p_from_to = -terminal_power
            if p_from_to >= -config.reverse_flow_threshold_kw:
                continue
            p_reverse = -p_from_to
            upstream_v = _bus_average_voltage(estimate, from_bus)
            downstream_v = _bus_average_voltage(estimate, to_bus)
            reverse.append(
                ReversePowerFlowBranch(
                    branch_name=matched_edge.element_name,
                    from_bus=from_bus,
                    to_bus=to_bus,
                    p_from_to_kw=float(p_from_to),
                    p_reverse_kw=float(p_reverse),
                    downstream_voltage_pu=float(downstream_v),
                    upstream_voltage_pu=float(upstream_v),
                    local_voltage_rise_pu=float(downstream_v - upstream_v),
                )
            )
        reverse.sort(key=lambda item: (-item.p_reverse_kw, item.branch_name))
        return reverse


def extract_grid_anomaly_feature_vector(audit: GridConstraintAudit) -> Array:
    """Return the canonical ``(1, 14)`` float32 anomaly feature batch."""
    if len(audit.feature_vector) == 14:
        return np.asarray([audit.feature_vector], dtype=np.float32)
    raise ValueError(
        f"GridConstraintAudit.feature_vector must have 14 entries, "
        f"got {len(audit.feature_vector)}"
    )


def empty_constraint_audit(
    *, feeder_id: str = "", sim_step: int = 0
) -> GridConstraintAudit:
    """Deterministic zero audit used before any telemetry is processed."""
    return GridConstraintAudit(
        feeder_id=feeder_id,
        sim_step=sim_step,
        feature_vector=(0.0,) * 14,
    )

