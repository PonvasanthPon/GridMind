"""Three-phase network model for the Module 4 state estimator.

Builds the ordered ``(bus, phase)`` node space and the sparse electrical graph
Laplacian from an :class:`~gridmind.simulation.opendss_engine.OpenDSSEngine`
base case.  The Laplacian encodes true three-phase radial topology - including
single- and two-phase laterals - and is rebuilt whenever switch states change so
FLISR switching never leaves a stale electrical prior behind.
"""

from typing import Any

import numpy as np
import scipy.sparse as sp

from gridmind.simulation.opendss_engine import OpenDSSEngine, PowerFlowSnapshot, TopologyEdge

Array = np.ndarray[Any, Any]

_NODE_VOLTAGE_FALLBACK_PU = 1.0
_SWITCH_WEIGHT = 1.0


class ThreePhaseNetworkModel:
    """Immutable view of one feeder's base operating point and topology."""

    def __init__(self, engine: OpenDSSEngine, snapshot: PowerFlowSnapshot | None = None) -> None:
        base = snapshot if snapshot is not None else engine.solve(advance_step=False)

        nodes: list[tuple[str, int]] = []
        voltages: list[float] = []
        angles: list[float] = []
        for bus_id, phases in base.bus_voltages_pu.items():
            bus_angles = base.bus_voltage_angles_deg.get(bus_id, {})
            for phase in sorted(phases):
                nodes.append((bus_id.lower(), int(phase)))
                voltages.append(float(phases[phase]))
                angles.append(float(bus_angles.get(phase, 0.0)))

        self._nodes = tuple(nodes)
        self._node_index = {node: index for index, node in enumerate(self._nodes)}
        self._v_ref = np.asarray(voltages, dtype=np.float64)
        self._theta_ref = np.asarray(angles, dtype=np.float64)
        self._p_sub_base_kw = float(base.substation_p_kw)
        self._source_bus = engine.source_bus.lower()
        self._edges = tuple(engine.get_topology_edges())

        source_voltage = {
            phase: float(base.bus_voltages_pu[self._source_bus][phase])
            for phase in base.bus_voltages_pu.get(self._source_bus, {})
        }
        source_angle = {
            phase: float(base.bus_voltage_angles_deg.get(self._source_bus, {}).get(phase, 0.0))
            for phase in base.bus_voltages_pu.get(self._source_bus, {})
        }
        self._source_voltage_ref = np.asarray(
            [source_voltage.get(phase, _NODE_VOLTAGE_FALLBACK_PU) for _bus, phase in self._nodes],
            dtype=np.float64,
        )
        self._source_angle_ref = np.asarray(
            [source_angle.get(phase, 0.0) for _bus, phase in self._nodes], dtype=np.float64
        )

        line_amps = [
            edge.norm_amps
            for edge in self._edges
            if edge.element_type == "line" and not edge.is_switch and edge.norm_amps > 0.0
        ]
        self._reference_amps = max(line_amps) if line_amps else 1.0

        bus_phases: dict[str, list[int]] = {}
        for bus_id, phase in self._nodes:
            bus_phases.setdefault(bus_id, []).append(phase)
        self._bus_ids = tuple(bus_phases)
        self._bus_phases = {
            bus_id: tuple(sorted(phases)) for bus_id, phases in bus_phases.items()
        }
        transformer_buses: set[str] = set()
        for edge in self._edges:
            if edge.element_type != "transformer":
                continue
            bus1 = edge.bus1.lower()
            bus2 = edge.bus2.lower()
            if bus2 != self._source_bus and bus2 in self._bus_phases:
                transformer_buses.add(bus2)
            elif bus1 != self._source_bus and bus1 in self._bus_phases:
                transformer_buses.add(bus1)
        self._transformer_buses = frozenset(transformer_buses)

    # ------------------------------ properties ----------------------------- #
    @property
    def nodes(self) -> tuple[tuple[str, int], ...]:
        return self._nodes

    @property
    def buses(self) -> tuple[str, ...]:
        return self._bus_ids

    @property
    def bus_phases(self) -> dict[str, tuple[int, ...]]:
        return dict(self._bus_phases)

    @property
    def transformer_buses(self) -> frozenset[str]:
        return self._transformer_buses

    @property
    def switch_edges(self) -> tuple[TopologyEdge, ...]:
        return tuple(edge for edge in self._edges if edge.is_switch)

    @property
    def line_edges(self) -> tuple[TopologyEdge, ...]:
        return tuple(
            edge
            for edge in self._edges
            if edge.element_type == "line" and not edge.is_switch
        )

    @property
    def node_index(self) -> dict[tuple[str, int], int]:
        return dict(self._node_index)

    @property
    def node_count(self) -> int:
        return len(self._nodes)

    @property
    def v_ref(self) -> Array:
        return self._v_ref

    @property
    def theta_ref(self) -> Array:
        return self._theta_ref

    @property
    def source_voltage_ref(self) -> Array:
        """Base-case source-bus voltage on the matching phase, per node."""
        return self._source_voltage_ref

    @property
    def source_angle_ref(self) -> Array:
        return self._source_angle_ref

    @property
    def p_sub_base_kw(self) -> float:
        return self._p_sub_base_kw

    @property
    def source_bus(self) -> str:
        return self._source_bus

    @property
    def edges(self) -> tuple[TopologyEdge, ...]:
        return self._edges

    # ------------------------------- topology ------------------------------ #
    def _edge_weight(self, edge: TopologyEdge) -> float:
        """Conductance-like weight: switches/transformers couple most strongly."""
        if edge.is_switch or edge.element_type == "transformer":
            return _SWITCH_WEIGHT
        if edge.norm_amps <= 0.0:
            return _SWITCH_WEIGHT
        return float(edge.norm_amps) / self._reference_amps

    def laplacian(self, switch_states: dict[str, bool] | None = None) -> sp.csr_matrix:
        """Sparse three-phase electrical graph Laplacian ``L = D - A``.

        Open switches are omitted entirely, so an opened sectionalizer removes
        the electrical coupling between its two buses.
        """
        rows: list[int] = []
        columns: list[int] = []
        weights: list[float] = []

        for edge in self._edges:
            closed = (
                switch_states.get(edge.element_name, edge.is_closed)
                if switch_states is not None
                else edge.is_closed
            )
            if not closed:
                continue
            weight = self._edge_weight(edge)
            bus1 = edge.bus1.lower()
            bus2 = edge.bus2.lower()
            for phase in edge.phases:
                first = self._node_index.get((bus1, phase))
                second = self._node_index.get((bus2, phase))
                if first is None or second is None or first == second:
                    continue
                rows.extend((first, second))
                columns.extend((second, first))
                weights.extend((weight, weight))

        adjacency = sp.csr_matrix(
            (weights, (rows, columns)), shape=(self.node_count, self.node_count)
        )
        degree = np.asarray(adjacency.sum(axis=1)).ravel()
        return (sp.diags(degree) - adjacency).tocsr()
